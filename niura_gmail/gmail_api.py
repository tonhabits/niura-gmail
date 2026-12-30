"""Gmail API (OAuth 2.0) client and transport — Phase 2 primary transport.

Uses only the standard library. Token file format (compatible with
``~/.capy/bin/gmail_oauth.py``): ``{client_id, client_secret, refresh_token}``.
Access tokens are cached in memory and never written to disk or logs.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from email.header import Header
from datetime import datetime, timezone
from email.utils import format_datetime, formataddr
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import __version__
from .transport import (
    PermanentTransportError,
    QuotaExceededError,
    TransportError,
    is_quota_message,
)

OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

LABEL_NAMES = {
    "request": "Niura/Request",
    "summary": "Niura/Summary",
    "report": "Niura/Daily",
}
TO_OWNER = "opensukini16575@gmail.com"


class GmailApiError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


def load_oauth_token(path: Path) -> Dict[str, str]:
    """Read the OAuth token JSON; raises OSError/ValueError on failure."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("token file must be a JSON object")
    for key in ("client_id", "client_secret", "refresh_token"):
        if not str(data.get(key) or "").strip():
            raise ValueError("token file missing %s" % key)
    result = {
        "client_id": str(data["client_id"]),
        "client_secret": str(data["client_secret"]),
        "refresh_token": str(data["refresh_token"]),
    }
    if data.get("token_uri"):
        result["token_uri"] = str(data["token_uri"])
    return result


def _mailme_digest(
    sender: str,
    subject: str,
    html: str,
    text: str,
    to: str,
    from_email: str,
    thread_id: Optional[str],
    timestamp: float,
) -> str:
    material = "|".join(
        [sender, to, from_email, subject, html, text, thread_id or "", str(int(timestamp))]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def message_id_for(
    sender: str,
    subject: str,
    html: str,
    text: str,
    to: str = TO_OWNER,
    from_email: str = "",
    thread_id: Optional[str] = None,
    timestamp: Optional[float] = None,
) -> str:
    ts = int(timestamp) if timestamp is not None else int(time.time())
    digest = _mailme_digest(sender, subject, html, text, to, from_email, thread_id, ts)
    return "<niura-%s@niura-gmail.local>" % digest[:32]


def _clean_msgid_header(value: Optional[str], single: bool = False) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    tokens = [tok for tok in text.split() if tok.startswith("<") and tok.endswith(">") and len(tok) > 2]
    if single:
        tokens = tokens[:1]
    return " ".join(tokens)


def build_mailme(
    sender: str,
    subject: str,
    html: str,
    text: str,
    to: str = TO_OWNER,
    from_email: str = "",
    thread_id: Optional[str] = None,
    timestamp: Optional[float] = None,
    in_reply_to: Optional[str] = None,
    references: Optional[str] = None,
) -> str:
    """Return a base64url RFC 2822 message for Gmail ``messages.send``.

    Fully deterministic: Date, Message-ID, MIME boundary and base64 bodies are
    derived from the inputs and the supplied timestamp (no nondeterministic
    Message-ID or MIME boundary), so identical inputs produce byte-identical
    MIME output. When ``in_reply_to``/``references`` are supplied (for thread
    follow-ups) they are emitted as standard threading headers.
    """
    ts = int(timestamp) if timestamp is not None else int(time.time())
    digest = _mailme_digest(sender, subject, html, text, to, from_email, thread_id, ts)
    boundary = "niura-" + digest[:24]
    from_value = formataddr((str(Header(sender, "utf-8")), from_email)) if from_email else formataddr((str(Header(sender, "utf-8")), ""))
    headers = [
        "From: %s" % from_value,
        "To: %s" % to,
        "Subject: %s" % (subject if all(ord(c) < 128 for c in subject) else Header(subject, "utf-8").encode()),
        "Date: %s" % format_datetime(datetime.fromtimestamp(ts, tz=timezone.utc)),
        "Message-ID: <niura-%s@niura-gmail.local>" % digest[:32],
        "X-Niura-Gateway: niura-gmaild/" + __version__,
        "MIME-Version: 1.0",
    ]
    irt = _clean_msgid_header(in_reply_to, single=True)
    refs = _clean_msgid_header(references)
    if irt:
        headers.insert(5, "In-Reply-To: %s" % irt)
    if refs:
        headers.insert(6, "References: %s" % refs)
    text_b64 = base64.encodebytes((text or "").encode("utf-8")).decode("ascii")
    if html:
        html_b64 = base64.encodebytes(html.encode("utf-8")).decode("ascii")
        lines = headers + [
            'Content-Type: multipart/alternative; boundary="%s"' % boundary,
            "",
            "--" + boundary,
            'Content-Type: text/plain; charset="utf-8"',
            "Content-Transfer-Encoding: base64",
            "",
            text_b64.rstrip("\n"),
            "--" + boundary,
            'Content-Type: text/html; charset="utf-8"',
            "Content-Transfer-Encoding: base64",
            "",
            html_b64.rstrip("\n"),
            "--" + boundary + "--",
            "",
        ]
    else:
        lines = headers + [
            'Content-Type: text/plain; charset="utf-8"',
            "Content-Transfer-Encoding: base64",
            "",
            text_b64.rstrip("\n"),
            "",
        ]
    raw = "\r\n".join(lines).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_b64url(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def extract_text_from_message(message: Dict[str, Any]) -> str:
    """Extract the plain-text body from a Gmail API full message resource."""
    payload = message.get("payload") or {}
    parts: List[Dict[str, Any]] = [payload]

    def walk(node: Dict[str, Any]) -> None:
        for child in node.get("parts") or []:
            parts.append(child)
            walk(child)

    walk(payload)
    plain: List[str] = []
    html: List[str] = []
    for part in parts:
        mime = part.get("mimeType") or ""
        body_data = (part.get("body") or {}).get("data")
        if not body_data:
            continue
        try:
            text = _decode_b64url(body_data).decode("utf-8", "replace")
        except Exception:
            continue
        if mime == "text/plain":
            plain.append(text)
        elif mime == "text/html":
            html.append(text)
    if plain:
        return "\n".join(plain)
    if html:
        import re

        return re.sub(r"<[^>]+>", " ", "\n".join(html))
    return message.get("snippet", "")


class GmailApiClient:
    """Minimal Gmail API client with refresh-token auth."""

    def __init__(
        self,
        token_path: Path,
        *,
        urlopen: Callable[..., Any] = urllib.request.urlopen,
        now: Callable[[], float] = time.time,
        timeout: float = 30.0,
    ):
        self.token_path = Path(token_path)
        self._urlopen = urlopen
        self._now = now
        self.timeout = timeout
        self._token: Optional[Dict[str, str]] = None
        self._access: str = ""
        self._access_exp: float = 0.0
        self._profile: Optional[Dict[str, str]] = None
        self._label_cache: Dict[str, str] = {}

    def __repr__(self) -> str:
        return "GmailApiClient(token_path=%r, authenticated=%s)" % (
            str(self.token_path),
            bool(self._token),
        )

    @property
    def configured(self) -> bool:
        return self.token_path.is_file()

    def _load(self) -> Dict[str, str]:
        if self._token is None:
            self._token = load_oauth_token(self.token_path)
        return self._token

    def _http(self, req: urllib.request.Request) -> Tuple[int, str]:
        try:
            with self._urlopen(req, timeout=self.timeout) as resp:
                return int(getattr(resp, "status", 200)), resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:
                body = ""
            return int(exc.code), body
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GmailApiError("network:%s" % type(exc).__name__)

    def access_token(self) -> str:
        if self._access and self._now() < self._access_exp - 60:
            return self._access
        token = self._load()
        form = urllib.parse.urlencode(
            {
                "client_id": token["client_id"],
                "client_secret": token["client_secret"],
                "refresh_token": token["refresh_token"],
                "grant_type": "refresh_token",
            }
        ).encode("utf-8")
        token_uri = str(token.get("token_uri") or OAUTH_TOKEN_URL)
        req = urllib.request.Request(
            token_uri,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        status, body = self._http(req)
        if status != 200:
            raise GmailApiError("oauth_token_http_%d" % status, status, body[:200])
        try:
            parsed = json.loads(body)
        except ValueError:
            raise GmailApiError("oauth_token_invalid_json", status)
        access = parsed.get("access_token")
        if not access:
            raise GmailApiError("oauth_token_missing_access", status)
        self._access = access
        self._access_exp = self._now() + float(parsed.get("expires_in", 3600))
        return self._access

    def _api(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        query: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        url = GMAIL_API_BASE + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "Authorization": "Bearer " + self.access_token(),
                    "Content-Type": "application/json",
                },
                method=method,
            )
            status, raw = self._http(req)
            if status == 401 and attempt == 0:
                self._access = ""
                self._access_exp = 0.0
                continue
            if status >= 400:
                raise GmailApiError("gmail_api_http_%d" % status, status, raw[:300])
            if not raw:
                return {}
            try:
                parsed = json.loads(raw)
            except ValueError:
                raise GmailApiError("gmail_api_invalid_json", status)
            return parsed if isinstance(parsed, dict) else {"result": parsed}
        raise GmailApiError("gmail_api_unauthorized", 401)

    def profile(self) -> Dict[str, str]:
        if self._profile is None:
            prof = self._api("GET", "/profile")
            self._profile = {
                "emailAddress": str(prof.get("emailAddress") or ""),
                "messagesTotal": int(prof.get("messagesTotal") or 0),
                "threadsTotal": int(prof.get("threadsTotal") or 0),
                "historyId": str(prof.get("historyId") or ""),
            }
        return self._profile

    def ensure_label(self, name: str) -> str:
        if name in self._label_cache:
            return self._label_cache[name]
        labels = self._api("GET", "/labels").get("labels") or []
        for label in labels:
            if label.get("name") == name:
                self._label_cache[name] = str(label["id"])
                return self._label_cache[name]
        created = self._api(
            "POST",
            "/labels",
            {
                "name": name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        self._label_cache[name] = str(created["id"])
        return self._label_cache[name]

    def send_message(
        self,
        sender: str,
        subject: str,
        html: str,
        text: str,
        kind: str = "summary",
        thread_id: Optional[str] = None,
        to: str = TO_OWNER,
        now: Optional[float] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
    ) -> Dict[str, Any]:
        prof = self.profile()
        ts = self._now() if now is None else now
        from_email = prof.get("emailAddress", "")
        raw = build_mailme(
            sender=sender,
            subject=subject,
            html=html,
            text=text,
            to=to,
            from_email=from_email,
            thread_id=thread_id,
            timestamp=ts,
            in_reply_to=in_reply_to,
            references=references,
        )
        body: Dict[str, Any] = {"raw": raw}
        if thread_id:
            body["threadId"] = thread_id
        sent = self._api("POST", "/messages/send", body)
        message_id = str(sent.get("id") or "")
        thread = str(sent.get("threadId") or thread_id or "")
        label_name = LABEL_NAMES.get(kind, LABEL_NAMES["summary"])
        label_id = self.ensure_label(label_name)
        if message_id:
            self._api("POST", "/messages/%s/modify" % message_id, {"addLabelIds": [label_id]})
        return {
            "id": message_id,
            "threadId": thread,
            "label": label_name,
            "rfc_message_id": message_id_for(sender, subject, html, text, to, from_email, thread_id, ts),
        }

    def create_draft(
        self,
        sender: str,
        subject: str,
        html: str,
        text: str,
        kind: str = "summary",
        thread_id: Optional[str] = None,
        to: str = TO_OWNER,
        now: Optional[float] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
    ) -> Dict[str, Any]:
        prof = self.profile()
        ts = self._now() if now is None else now
        from_email = prof.get("emailAddress", "")
        raw = build_mailme(
            sender=sender,
            subject=subject,
            html=html,
            text=text,
            to=to,
            from_email=from_email,
            thread_id=thread_id,
            timestamp=ts,
            in_reply_to=in_reply_to,
            references=references,
        )
        message: Dict[str, Any] = {"raw": raw}
        if thread_id:
            message["threadId"] = thread_id
        created = self._api("POST", "/drafts", {"message": message})
        msg = created.get("message") or {}
        message_id = str(msg.get("id") or "")
        thread = str(msg.get("threadId") or thread_id or "")
        label_name = LABEL_NAMES.get(kind, LABEL_NAMES["summary"])
        label_id = self.ensure_label(label_name)
        if message_id:
            try:
                self._api("POST", "/messages/%s/modify" % message_id, {"addLabelIds": [label_id]})
            except GmailApiError:
                pass
        return {
            "id": message_id,
            "threadId": thread,
            "label": label_name,
            "draftId": str(created.get("id") or ""),
            "draft": True,
            "rfc_message_id": message_id_for(sender, subject, html, text, to, from_email, thread_id, ts),
        }

    def list_labels(self) -> List[Dict[str, str]]:
        labels = self._api("GET", "/labels").get("labels") or []
        out: List[Dict[str, str]] = []
        for label in labels:
            name = str(label.get("name") or "")
            lid = str(label.get("id") or "")
            if lid:
                self._label_cache[name] = lid
            out.append({"id": lid, "name": name})
        return sorted(out, key=lambda x: (x["name"], x["id"]))

    def list_messages(self, query: str, max_results: int = 20) -> List[Dict[str, str]]:
        res = self._api(
            "GET",
            "/messages",
            query={"q": query, "maxResults": str(max_results)},
        )
        return list(res.get("messages") or [])

    def list_history(self, start_history_id: str, max_results: int = 100, max_pages: int = 5) -> Dict[str, Any]:
        """Incremental messageAdded sync (2 quota units per page).

        Returns ``{"historyId": <latest>, "message_ids": [...]}`` preserving
        first-seen order; raises GmailApiError(404) when the start id expired.
        """
        message_ids: List[str] = []
        seen = set()
        page_token = ""
        latest = str(start_history_id)
        for _ in range(max(1, int(max_pages))):
            query: Dict[str, str] = {
                "startHistoryId": str(start_history_id),
                "historyTypes": "messageAdded",
                "maxResults": str(max(1, int(max_results))),
            }
            if page_token:
                query["pageToken"] = page_token
            res = self._api("GET", "/history", query=query)
            latest = str(res.get("historyId") or latest)
            for entry in res.get("history") or []:
                for msg in entry.get("messages") or []:
                    mid = str(msg.get("id") or "")
                    if mid and mid not in seen:
                        seen.add(mid)
                        message_ids.append(mid)
            page_token = str(res.get("nextPageToken") or "")
            if not page_token:
                break
        return {"historyId": latest, "message_ids": message_ids}

    def get_message(self, message_id: str, format: str = "full") -> Dict[str, Any]:
        fmt = format if format in ("full", "metadata", "minimal", "raw") else "full"
        return self._api("GET", "/messages/%s" % message_id, query={"format": fmt})

    def mark_read(self, message_id: str) -> None:
        self._api("POST", "/messages/%s/modify" % message_id, {"removeLabelIds": ["UNREAD"]})


def _message_headers(message: Dict[str, Any]) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    for h in (message.get("payload") or {}).get("headers") or []:
        name = str(h.get("name") or "").lower()
        if name:
            headers[name] = str(h.get("value") or "")
    return headers


class GmailApiTransport:
    name = "gmail_api"

    def __init__(self, client: GmailApiClient, to: str = TO_OWNER):
        self.client = client
        self.to = to
        self.last_thread_id: Optional[str] = None

    def __repr__(self) -> str:
        return "GmailApiTransport(client=%r)" % (self.client,)

    def _map_error(self, exc: GmailApiError) -> TransportError:
        text = exc.body or str(exc)
        low = text.lower()
        if exc.status == 0:
            return TransportError("network_error", code="network_error", retryable=True)
        if exc.status == 429:
            return QuotaExceededError(text[:160])
        if exc.status == 403 and ("rate limit" in low or "ratelimit" in low):
            return TransportError("rate_limit_403", code="rate_limit_403", retryable=True)
        if exc.status >= 500:
            return TransportError("http_%d" % exc.status, code="http_%d" % exc.status, retryable=True)
        if is_quota_message(text):
            return QuotaExceededError(text[:160])
        return PermanentTransportError("http_%d" % exc.status, code="http_%d" % exc.status)

    def create_draft(
        self,
        subject: str,
        html: str,
        text: str,
        sender: str,
        kind: str = "summary",
        thread_id: Optional[str] = None,
        now: Optional[float] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        **_: Any,
    ) -> Dict[str, Any]:
        try:
            result = self.client.create_draft(
                sender=sender,
                subject=subject,
                html=html,
                text=text,
                kind=kind,
                thread_id=thread_id,
                to=self.to,
                now=now,
                in_reply_to=in_reply_to,
                references=references,
            )
        except GmailApiError as exc:
            raise self._map_error(exc)
        except ValueError:
            raise PermanentTransportError("oauth_token_invalid", code="oauth_token_invalid")
        except OSError:
            raise TransportError("network_error", code="network_error", retryable=True)
        return {
            "transport": self.name,
            "message_id": result.get("id"),
            "thread_id": result.get("threadId"),
            "label": result.get("label"),
            "draft_id": result.get("draftId"),
            "draft": True,
            "rfc_message_id": result.get("rfc_message_id"),
            "in_reply_to": in_reply_to,
            "references": references,
        }

    def send(
        self,
        subject: str,
        html: str,
        text: str,
        sender: str,
        kind: str = "summary",
        thread_id: Optional[str] = None,
        draft: bool = False,
        now: Optional[float] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        **_: Any,
    ) -> Dict[str, Any]:
        try:
            if draft:
                result = self.client.create_draft(
                    sender=sender,
                    subject=subject,
                    html=html,
                    text=text,
                    kind=kind,
                    thread_id=thread_id,
                    to=self.to,
                    now=now,
                    in_reply_to=in_reply_to,
                    references=references,
                )
            else:
                result = self.client.send_message(
                    sender=sender,
                    subject=subject,
                    html=html,
                    text=text,
                    kind=kind,
                    thread_id=thread_id,
                    to=self.to,
                    now=now,
                    in_reply_to=in_reply_to,
                    references=references,
                )
        except GmailApiError as exc:
            raise self._map_error(exc)
        except ValueError:
            raise PermanentTransportError("oauth_token_invalid", code="oauth_token_invalid")
        except OSError:
            raise TransportError("network_error", code="network_error", retryable=True)
        self.last_thread_id = result.get("threadId")
        return {
            "transport": self.name,
            "message_id": result.get("id"),
            "thread_id": result.get("threadId"),
            "label": result.get("label"),
            "draft": bool(result.get("draft")),
            "rfc_message_id": result.get("rfc_message_id"),
            "in_reply_to": in_reply_to,
            "references": references,
        }


def make_gmail_api_client(config: Any) -> Optional[GmailApiClient]:
    path = getattr(config, "oauth_token_path", None)
    if not path:
        return None
    client = GmailApiClient(Path(path))
    return client if client.configured else None
