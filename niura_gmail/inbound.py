"""Inbound poller: read owner replies from Gmail, parse the decision, and POST
to the reply-router webhook (Capy automation / HOME-9).

Reply formats understood (case-insensitive, quoting ``>`` stripped):

* ``Pilihan: 2``            -> selected option number
* ``Isi sendiri: ...``      -> free-form instruction
* ``Kartu: evt_abc...``     -> digest card routing (optional)
* ``Tambahan opsional: ...`` -> extra note (optional)
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parseaddr
from typing import Any, Dict, List, Optional, Tuple

from .gmail_api import GmailApiClient, extract_text_from_message

DEFAULT_QUERY = "is:unread -label:Niura/Sent"
REPLY_QUERY = "label:Niura/Request is:unread"


def clean_reply_text(text: str) -> str:
    lines: List[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith(">"):
            continue
        if re.match(r"^On .+wrote:$", line, re.IGNORECASE):
            break
        lines.append(raw)
    return "\n".join(lines)


def parse_reply(text: str) -> Optional[Dict[str, Any]]:
    """Parse an owner reply. Returns None when no decision marker is found."""
    body = clean_reply_text(text)
    choice: Optional[int] = None
    custom: Optional[str] = None
    card: Optional[str] = None
    extra: Optional[str] = None

    m_card = re.search(r"^[ \t]*Kartu[ \t]*:[ \t]*(\S+)", body, re.IGNORECASE | re.MULTILINE)
    if m_card:
        card = m_card.group(1).strip()
    m_choice = re.search(r"^[ \t]*Pilihan[ \t]*:[ \t]*(\d+)\b", body, re.IGNORECASE | re.MULTILINE)
    if m_choice:
        choice = int(m_choice.group(1))
    m_custom = re.search(r"^[ \t]*Isi sendiri[ \t]*:[ \t]*(.*)$", body, re.IGNORECASE | re.MULTILINE)
    if m_custom:
        custom = m_custom.group(1).strip()
    m_extra = re.search(r"^[ \t]*Tambahan opsional[ \t]*:[ \t]*(.*)$", body, re.IGNORECASE | re.MULTILINE)
    if m_extra:
        extra = m_extra.group(1).strip()
    if choice is None and not custom:
        return None
    return {
        "pilihan": choice,
        "isi_sendiri": custom if custom else None,
        "kartu": card,
        "tambahan": extra if extra else None,
    }


def build_router_payload(
    sender: str,
    subject: str,
    body: str,
    parsed: Dict[str, Any],
    message_id: str = "",
    thread_id: str = "",
    received_at: Optional[str] = None,
    event_id: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "source": "niura-gmail",
        "type": "reply",
        "sender": sender,
        "subject": subject,
        "body": body,
        "pilihan": parsed.get("pilihan"),
        "isi_sendiri": parsed.get("isi_sendiri"),
        "kartu": parsed.get("kartu"),
        "tambahan": parsed.get("tambahan"),
        "event_id": event_id,
        "message_id": message_id,
        "thread_id": thread_id,
        "received_at": received_at
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def post_json(url: str, payload: Dict[str, Any], timeout: float = 20.0) -> Tuple[int, str]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", "replace")[:300]
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            detail = ""
        return int(exc.code), detail


class InboundPoller:
    """Polls Gmail for unread owner replies and forwards parsed decisions."""

    def __init__(
        self,
        client: GmailApiClient,
        webhook_url: str = "",
        query: str = "",
        poster: Any = post_json,
        max_per_poll: int = 20,
        resolver: Any = None,
        audit: Any = None,
        metadata_first: bool = True,
        history_sync: bool = True,
        history_get: Any = None,
        history_set: Any = None,
    ):
        self.client = client
        self.webhook_url = webhook_url
        self.query = query or DEFAULT_QUERY
        self.poster = poster
        self.max_per_poll = max_per_poll
        self.resolver = resolver
        self.audit = audit
        self.metadata_first = bool(metadata_first)
        self.history_sync = bool(history_sync)
        self.history_get = history_get
        self.history_set = history_set

    def _headers(self, message: Dict[str, Any]) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for h in (message.get("payload") or {}).get("headers") or []:
            out[str(h.get("name") or "").lower()] = str(h.get("value") or "")
        return out

    def poll_once(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "checked": 0,
            "parsed": 0,
            "forwarded": 0,
            "skipped": 0,
            "errors": 0,
            "metadata_fetches": 0,
            "full_fetches": 0,
            "source": "list",
            "items": [],
        }
        listed = None
        new_history_id = ""
        start_history_id = ""
        if self.history_sync and callable(self.history_get) and callable(self.history_set):
            try:
                start_history_id = str(self.history_get() or "")
            except Exception:
                start_history_id = ""
        if start_history_id and hasattr(self.client, "list_history"):
            try:
                hist = self.client.list_history(start_history_id)
                listed = [{"id": mid} for mid in (hist.get("message_ids") or [])]
                result["source"] = "history"
                new_history_id = str(hist.get("historyId") or "")
            except Exception as exc:
                status = getattr(exc, "status", 0)
                if status == 404:
                    listed = None
                    start_history_id = ""
                else:
                    result["errors"] += 1
                    result["error"] = type(exc).__name__
                    return result
        if listed is None:
            try:
                listed = self.client.list_messages(self.query, max_results=self.max_per_poll)
            except Exception as exc:
                result["errors"] += 1
                result["error"] = type(exc).__name__
                return result
        owner_email = self._owner_email() if self.metadata_first else ""
        for ref in listed:
            mid = str(ref.get("id") or "")
            if not mid:
                continue
            result["checked"] += 1
            message = None
            if self.metadata_first:
                meta = self._fetch(mid, "metadata", result)
                if meta is _FETCH_ERROR:
                    result["errors"] += 1
                    continue
                if meta is not None:
                    if not self._is_candidate(self._headers(meta), owner_email):
                        result["skipped"] += 1
                        continue
                    message = self._fetch(mid, "full", result)
                    if message is _FETCH_ERROR:
                        result["errors"] += 1
                        continue
                    if message is None:
                        message = meta
                else:
                    message = self._fetch(mid, "full", result)
                    if message is _FETCH_ERROR or message is None:
                        result["errors"] += 1
                        continue
            else:
                message = self._fetch(mid, "full", result)
                if message is _FETCH_ERROR or message is None:
                    result["errors"] += 1
                    continue
            headers = self._headers(message)
            body = extract_text_from_message(message)
            parsed = parse_reply(body)
            if parsed is None:
                result["skipped"] += 1
                continue
            result["parsed"] += 1
            thread_id = str(message.get("threadId") or "")
            event_id = None
            if self.resolver is not None:
                try:
                    event_id = self.resolver(
                        message_id=mid, thread_id=thread_id, kartu=parsed.get("kartu")
                    )
                except Exception:
                    event_id = None
            payload = build_router_payload(
                sender=headers.get("from", ""),
                subject=headers.get("subject", ""),
                body=body,
                parsed=parsed,
                message_id=mid,
                thread_id=thread_id,
                received_at=_iso_from_ms(message.get("internalDate")),
                event_id=event_id,
            )
            item = {
                "message_id": mid,
                "pilihan": parsed.get("pilihan"),
                "isi_sendiri": parsed.get("isi_sendiri"),
                "kartu": parsed.get("kartu"),
                "event_id": event_id,
                "forwarded": False,
            }
            if self.webhook_url:
                try:
                    status, detail = self.poster(self.webhook_url, payload)
                    item["webhook_status"] = status
                    if 200 <= status < 300:
                        result["forwarded"] += 1
                        item["forwarded"] = True
                        self._audit("inbound", event_id=event_id, kind="reply", status="forwarded", http_status=status, transport="router_webhook")
                        self._mark_read(mid)
                    else:
                        item["webhook_detail"] = detail[:120]
                        item["webhook_error"] = "http_%d" % status
                        result["errors"] += 1
                        self._audit("inbound", event_id=event_id, kind="reply", status="error", http_status=status, transport="router_webhook")
                except Exception as exc:
                    item["webhook_error"] = type(exc).__name__
                    result["errors"] += 1
            else:
                item["webhook_error"] = "webhook_not_configured"
            result["items"].append(item)
        if self.history_sync and callable(self.history_set) and result["errors"] == 0:
            if not new_history_id:
                try:
                    prof = self.client.profile()
                    if isinstance(prof, dict):
                        new_history_id = str(prof.get("historyId") or "")
                except Exception:
                    new_history_id = ""
            if new_history_id:
                try:
                    self.history_set(new_history_id)
                except Exception:
                    pass
        return result

    def _owner_email(self) -> str:
        prof = getattr(self.client, "profile", None)
        if not callable(prof):
            return ""
        try:
            data = prof()
        except Exception:
            return ""
        if isinstance(data, dict):
            return str(data.get("emailAddress") or "").strip().lower()
        return ""

    def _fetch(self, message_id: str, fmt: str, result: Dict[str, Any]) -> Any:
        try:
            if fmt == "metadata":
                result["metadata_fetches"] += 1
            else:
                result["full_fetches"] += 1
            try:
                return self.client.get_message(message_id, format=fmt)
            except TypeError:
                if fmt == "metadata":
                    return None
                return self.client.get_message(message_id)
        except Exception:
            return _FETCH_ERROR

    def _is_candidate(self, headers: Dict[str, str], owner_email: str) -> bool:
        subject = str(headers.get("subject") or "").strip().lower()
        if subject.startswith("re:") or subject.startswith("fwd:"):
            return True
        sender_addr = parseaddr(str(headers.get("from") or ""))[1].strip().lower()
        if owner_email and sender_addr and sender_addr != owner_email:
            return True
        if not owner_email:
            return True
        return False

    def _audit(self, action: str, **fields: Any) -> None:
        if self.audit is None:
            return
        try:
            log = getattr(self.audit, "log", None)
            if callable(log):
                log(action, **fields)
            elif callable(self.audit):
                self.audit(action, **fields)
        except Exception:
            pass

    def _mark_read(self, message_id: str) -> None:
        try:
            self.client.mark_read(message_id)
        except Exception:
            pass


_FETCH_ERROR = object()


def _iso_from_ms(value: Any) -> Optional[str]:
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
