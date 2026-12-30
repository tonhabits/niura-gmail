"""Delivery transports.

Phase 1 ships the Apps Script web app fallback (same protocol as
owner-mail.py) plus an in-memory mock transport for tests and smoke checks.
The Gmail API OAuth transport is added in Phase 2 behind the same interface.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from .config import Config

QUOTA_HINTS = ("too many", "quota", "daily", "limit", "häufig", "rate limit", "exceeded")


class TransportError(Exception):
    def __init__(self, message: str, *, code: str = "transport_error", retryable: bool = True):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class QuotaExceededError(TransportError):
    def __init__(self, message: str = "provider quota exceeded"):
        super().__init__(message, code="provider_quota_exceeded", retryable=True)


class PermanentTransportError(TransportError):
    def __init__(self, message: str, *, code: str = "permanent_error"):
        super().__init__(message, code=code, retryable=False)


def is_quota_message(text: str) -> bool:
    low = (text or "").lower()
    return any(hint in low for hint in QUOTA_HINTS)


class AppsScriptTransport:
    name = "apps_script"

    def __init__(self, url: str, token: str, timeout: float = 45.0):
        self.url = url
        self._token = token
        self.timeout = timeout

    def __repr__(self) -> str:
        return "AppsScriptTransport(url=%r, token=<redacted>)" % self.url

    def send(self, subject: str, html: str, text: str, sender: str, **_: Any) -> Dict[str, Any]:
        payload = {
            "token": self._token,
            "subject": subject,
            "html": html,
            "text": text,
            "fromName": sender,
        }
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = resp.status
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                detail = ""
            if exc.code == 429 or exc.code >= 500:
                raise TransportError("http_%d" % exc.code, code="http_%d" % exc.code, retryable=True)
            if is_quota_message(detail):
                raise QuotaExceededError(detail[:160])
            raise PermanentTransportError("http_%d" % exc.code, code="http_%d" % exc.code)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError(
                "network:%s" % type(exc).__name__, code="network_error", retryable=True
            )

        detail = body[:200]
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("ok") is False:
            message = str(parsed.get("error") or parsed.get("message") or parsed)[:200]
            if is_quota_message(message):
                raise QuotaExceededError(message[:160])
            raise PermanentTransportError(message, code="service_error")
        return {"transport": self.name, "http_status": status, "detail": detail[:120]}


class MockTransport:
    name = "mock"

    def __init__(self, script: Optional[List[Any]] = None):
        self.sent: List[Dict[str, Any]] = []
        self.drafts: List[Dict[str, Any]] = []
        self.script: List[Any] = list(script or [])
        self.kinds: List[str] = []
        self._threads: Dict[str, str] = {}
        self._msg_seq = 0

    def _next_result(self, **kwargs: Any) -> Dict[str, Any]:
        thread_key = kwargs.get("thread_key") or ""
        thread_id = kwargs.get("thread_id")
        if not thread_id and thread_key:
            thread_id = self._threads.get(thread_key)
        if not thread_id:
            thread_id = "t-%d" % (self._msg_seq + 1)
        self._msg_seq += 1
        message_id = "m-%d" % self._msg_seq
        return {"transport": self.name, "message_id": message_id, "thread_id": thread_id, "label": "Niura/Mock"}

    def send(
        self,
        subject: str,
        html: str,
        text: str,
        sender: str,
        kind: str = "summary",
        thread_id: Optional[str] = None,
        draft: bool = False,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        action = self.script.pop(0) if self.script else None
        if isinstance(action, BaseException):
            raise action
        if callable(action):
            action = action(subject=subject, html=html, text=text, sender=sender)
            if isinstance(action, BaseException):
                raise action
        result = self._next_result(thread_id=thread_id, thread_key=kwargs.get("thread_key"))
        result["rfc_message_id"] = "<mock-%s@niura-gmail.local>" % result["message_id"]
        entry = {
            "subject": subject,
            "html": html,
            "text": text,
            "sender": sender,
            "kind": kind,
            "thread_id": result["thread_id"],
            "message_id": result["message_id"],
            "rfc_message_id": result["rfc_message_id"],
            "in_reply_to": kwargs.get("in_reply_to"),
            "references": kwargs.get("references"),
        }
        if draft:
            entry["draft"] = True
            entry["message_id"] = result["message_id"]
            self.drafts.append(entry)
            result["draft"] = True
        else:
            self.sent.append(entry)
            self.kinds.append(kind)
        return result

    def create_draft(
        self,
        subject: str,
        html: str,
        text: str,
        sender: str,
        kind: str = "summary",
        thread_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        return self.send(
            subject=subject,
            html=html,
            text=text,
            sender=sender,
            kind=kind,
            thread_id=thread_id,
            draft=True,
            **kwargs,
        )


class UnconfiguredTransport:
    name = "unconfigured"

    def __init__(self, code: str = "transport_unconfigured", detail: str = ""):
        self.code = code
        self.detail = detail

    def send(self, subject: str, html: str, text: str, sender: str, **_: Any) -> Dict[str, Any]:
        raise TransportError(self.detail or self.code, code=self.code, retryable=True)


def load_transport(config: Config) -> Any:
    mode = (config.transport or "auto").lower()
    if mode == "mock":
        return MockTransport()
    if mode == "apps_script":
        if not config.apps_script_configured:
            return UnconfiguredTransport("apps_script_unconfigured", "webapp url/token missing")
        return AppsScriptTransport(config.webapp_url, config.webapp_token)
    if mode in ("auto", "gmail_api"):
        client = _gmail_client(config)
        if client is not None:
            from .gmail_api import GmailApiTransport

            return GmailApiTransport(client)
        if mode == "gmail_api":
            return UnconfiguredTransport(
                "gmail_api_unconfigured",
                "OAuth token file missing (run ~/.capy/bin/gmail_oauth.py consent)",
            )
        if config.apps_script_configured:
            return AppsScriptTransport(config.webapp_url, config.webapp_token)
        return UnconfiguredTransport()
    if mode == "none":
        return UnconfiguredTransport()
    raise ValueError("unknown transport mode: %s" % mode)


def _gmail_client(config: Config):
    from pathlib import Path

    from .gmail_api import GmailApiClient

    raw = getattr(config, "oauth_token_path", "") or ""
    if not raw:
        return None
    client = GmailApiClient(Path(raw).expanduser())
    return client if client.configured else None
