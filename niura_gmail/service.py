"""Core queue service: idempotent enqueue, priority scheduling, quota-aware
digest batching, retry/backoff and ZDR spool lifecycle.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__
from .audit import AuditLog
from .config import Config
from .db import Database
from .quota import QuotaGovernor, next_reset
from .render import norm_option, render_digest, render_email
from .spool import Spool
from .spool_crypto import SpoolDecryptError
from .transport import (
    PermanentTransportError,
    QuotaExceededError,
    TransportError,
    UnconfiguredTransport,
    load_transport,
)

VALID_KINDS = ("request", "summary", "report")
VALID_STATUSES = ("queued", "sent", "failed", "deferred")
KIND_PRIORITY = {"request": 30, "report": 20, "summary": 10}
MAX_PAYLOAD_BYTES = 2 * 1024 * 1024
MAX_OPTIONS = 10


class ValidationError(ValueError):
    pass


class CapacityError(Exception):
    """Raised when the ZDR spool is full and new events must be rejected."""

    code = "spool_full"


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def deterministic_event_base(payload: Dict[str, Any], dedupe_key: Optional[str]) -> str:
    material = canonical_json(payload) + "|" + (dedupe_key or "")
    return "evt_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def deterministic_batch_id(events: Sequence[Dict[str, Any]]) -> str:
    material = "|".join(str(ev["id"]) for ev in events)
    return "bat_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def new_event_id() -> str:
    return "evt_" + hashlib.sha256(b"").hexdigest()[:16]


def new_batch_id() -> str:
    return "bat_" + hashlib.sha256(b"").hexdigest()[:12]


def _require_str(value: Any, name: str, max_len: int, required: bool = False) -> str:
    if value is None:
        if required:
            raise ValidationError("%s is required" % name)
        return ""
    if not isinstance(value, str):
        raise ValidationError("%s must be a string" % name)
    if len(value) > max_len:
        raise ValidationError("%s is too long (max %d)" % (name, max_len))
    if required and not value.strip():
        raise ValidationError("%s is required" % name)
    return value


def resolve_outbound_event(
    db: Database,
    message_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    kartu: Optional[str] = None,
) -> Optional[str]:
    with db.connect() as conn:
        if kartu:
            row = conn.execute("SELECT id FROM events WHERE id = ?", (kartu,)).fetchone()
            if row is not None:
                return str(row["id"])
            row = conn.execute(
                "SELECT event_id FROM outbound_refs WHERE message_id = ? OR message_id LIKE ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (kartu, kartu + ":%"),
            ).fetchone()
            if row is not None:
                return str(row["event_id"])
        if message_id:
            row = conn.execute(
                "SELECT event_id FROM outbound_refs WHERE message_id = ? OR message_id LIKE ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (message_id, message_id + ":%"),
            ).fetchone()
            if row is not None:
                return str(row["event_id"])
        if thread_id:
            row = conn.execute(
                "SELECT event_id FROM outbound_refs WHERE thread_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
            if row is not None:
                return str(row["event_id"])
    return None


class NiuraService:
    def __init__(self, config: Config, transport: Any = None, clock: Any = None):
        self.config = config
        self.config.validate()
        self.clock = clock or time.time
        self.db = Database(config.db_path)
        self.spool = Spool(config.spool_dir, key=config.spool_key() if config.spool_key_file else None)
        self.audit = AuditLog(
            config.audit_log,
            max_bytes=config.audit_max_bytes,
            backups=config.audit_backups,
            clock=self.clock,
            retention_days=config.audit_retention_days,
        )
        self.quota = QuotaGovernor(self.db, config.daily_limit, config.reset_utc_hour)
        self._db_lock = threading.RLock()
        self._process_lock = threading.Lock()
        self._started_at = float(self.clock())
        self._last_tick: Optional[float] = None
        self._last_result: Optional[Dict[str, Any]] = None
        self._worker_in_flight = False
        self._draining = False
        self._last_tick_duration: Optional[float] = None
        self._worker_errors = 0
        self._last_worker_error: Optional[str] = None
        self._last_worker_error_at: Optional[float] = None
        self._last_orphan_sweep: Optional[float] = None
        self._inbound_last: Optional[Dict[str, Any]] = None
        self._inbound_last_epoch: Optional[float] = None
        self._provider_errors: Dict[str, int] = {"rate_limit_403": 0, "quota_exceeded": 0}
        self._transport_error: Optional[str] = None
        if transport is not None:
            self._transport = transport
        else:
            try:
                self._transport = load_transport(config)
            except Exception as exc:
                self._transport_error = type(exc).__name__
                self._transport = UnconfiguredTransport("transport_init_error", type(exc).__name__)

    @property
    def transport_name(self) -> str:
        return str(getattr(self._transport, "name", "unknown"))

    def _validate_payload(self, data: Any) -> Tuple[Dict[str, Any], int, Optional[str]]:
        if not isinstance(data, dict):
            raise ValidationError("payload must be a JSON object")
        kind = str(data.get("kind") or "").strip().lower()
        if kind not in VALID_KINDS:
            raise ValidationError("kind must be one of: request, summary, report")
        sender = _require_str(data.get("sender"), "sender", 200, required=True).strip()
        title = _require_str(data.get("title"), "title", 300).strip()
        subject = _require_str(data.get("subject"), "subject", 400).strip()
        context = data.get("context")
        if context is None:
            context = data.get("body")
        context = _require_str(context, "context", MAX_PAYLOAD_BYTES)
        html_body = _require_str(data.get("html"), "html", MAX_PAYLOAD_BYTES)
        text_body = _require_str(data.get("text"), "text", MAX_PAYLOAD_BYTES)
        recommendation = _require_str(data.get("recommendation"), "recommendation", 4000)
        extra = _require_str(data.get("extra"), "extra", MAX_PAYLOAD_BYTES)
        thread_key = _require_str(data.get("thread_key"), "thread_key", 200).strip()
        draft_raw = data.get("draft", False)
        if not isinstance(draft_raw, bool):
            raise ValidationError("draft must be a boolean")
        draft = draft_raw
        if not (title or html_body or context or text_body):
            raise ValidationError("title or context/html/text is required")

        raw_options = data.get("options")
        options: List[Dict[str, Any]] = []
        if raw_options is not None:
            if not isinstance(raw_options, list):
                raise ValidationError("options must be a list")
            if len(raw_options) > MAX_OPTIONS:
                raise ValidationError("options is too long (max %d)" % MAX_OPTIONS)
            for idx, item in enumerate(raw_options):
                if not isinstance(item, (str, dict)):
                    raise ValidationError("options[%d] must be a string or object" % idx)
                opt = norm_option(item)
                if not opt["title"]:
                    raise ValidationError("options[%d].title is required" % idx)
                options.append(opt)

        dedupe_raw = data.get("dedupe_key")
        dedupe_key: Optional[str] = None
        if dedupe_raw is not None:
            if not isinstance(dedupe_raw, str):
                raise ValidationError("dedupe_key must be a string")
            dedupe_key = dedupe_raw.strip() or None
            if dedupe_key is not None and len(dedupe_key) > 200:
                raise ValidationError("dedupe_key is too long (max 200)")

        priority_raw = data.get("priority")
        if priority_raw is None:
            priority = KIND_PRIORITY[kind]
        else:
            if isinstance(priority_raw, bool) or not isinstance(priority_raw, int):
                raise ValidationError("priority must be an integer")
            if not (0 <= priority_raw <= 1000):
                raise ValidationError("priority must be between 0 and 1000")
            priority = priority_raw

        payload: Dict[str, Any] = {
            "sender": sender,
            "kind": kind,
            "title": title,
            "subject": subject,
            "context": context,
            "html": html_body,
            "text": text_body,
            "options": options,
            "recommendation": recommendation,
            "extra": extra,
            "thread_key": thread_key,
            "draft": draft,
        }
        size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        if size > MAX_PAYLOAD_BYTES:
            raise ValidationError("payload is too large (max %d bytes)" % MAX_PAYLOAD_BYTES)
        return payload, priority, dedupe_key

    def enqueue(self, data: Any, now: Optional[float] = None) -> Dict[str, Any]:
        now = float(self.clock()) if now is None else float(now)
        payload, priority, dedupe_key = self._validate_payload(data)
        with self._db_lock:
            if dedupe_key is not None:
                existing = self._find_by_dedupe(dedupe_key)
                if existing is not None:
                    return {
                        "id": existing["id"],
                        "status": existing["status"],
                        "dedupe_key": dedupe_key,
                        "duplicate": True,
                    }
            base_id = deterministic_event_base(payload, dedupe_key)
            event_id = base_id
            with self.db.connect() as conn:
                existing_ids = {
                    row["id"]
                    for row in conn.execute(
                        "SELECT id FROM events WHERE id = ? OR id LIKE ?", (base_id, base_id + "-%")
                    ).fetchall()
                }
            suffix = 2
            while event_id in existing_ids:
                event_id = "%s-%d" % (base_id, suffix)
                suffix += 1
            incoming_bytes = len(
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            )
            if (
                self.spool.count() >= self.config.max_spool_files
                or self.spool.total_bytes() + incoming_bytes > self.config.max_spool_bytes
            ):
                raise CapacityError("spool limit reached")
            sha256, size, spool_name = self.spool.write(event_id, payload)
            try:
                with self.db.connect() as conn:
                    conn.execute(
                        "INSERT INTO events (id, dedupe_key, kind, priority, status, payload_sha256, "
                        "payload_size, spool_name, created_at, updated_at, attempts, thread_key, draft) "
                        "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, 0, ?, ?)",
                        (
                            event_id,
                            dedupe_key,
                            payload["kind"],
                            priority,
                            sha256,
                            size,
                            spool_name,
                            now,
                            now,
                            payload.get("thread_key") or None,
                            1 if payload.get("draft") else 0,
                        ),
                    )
            except Exception as exc:
                self.spool.shred(spool_name)
                if exc.__class__.__name__ == "IntegrityError" and dedupe_key is not None:
                    existing = self._find_by_dedupe(dedupe_key)
                    if existing is not None:
                        return {
                            "id": existing["id"],
                            "status": existing["status"],
                            "dedupe_key": dedupe_key,
                            "duplicate": True,
                        }
                raise
        self.audit.log(
            "enqueue",
            event_id=event_id,
            kind=payload["kind"],
            priority=priority,
            sha256=sha256,
            size=size,
            status="queued",
        )
        return {
            "id": event_id,
            "status": "queued",
            "dedupe_key": dedupe_key,
            "duplicate": False,
            "priority": priority,
        }

    def _find_by_dedupe(self, dedupe_key: str) -> Optional[Dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, status FROM events WHERE dedupe_key = ?", (dedupe_key,)
            ).fetchone()
        return dict(row) if row is not None else None

    def _fetch_due(self, now: float) -> List[Dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE status IN ('queued', 'deferred') "
                "AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
                "ORDER BY priority DESC, created_at ASC, rowid ASC",
                (now,),
            ).fetchall()
        return [dict(r) for r in rows]

    def _next_batch_group(self, due: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if due[0].get("draft"):
            return [due[0]]
        kind = due[0]["kind"]
        same_kind = [ev for ev in due if ev["kind"] == kind]
        return list(same_kind[: self.config.batch_max])

    def _update_event(self, event_id: str, fields: Dict[str, Any]) -> None:
        allowed = {
            "status",
            "attempts",
            "next_attempt_at",
            "sent_at",
            "transport",
            "last_error",
            "batch_id",
            "spool_name",
            "updated_at",
            "thread_id",
        }
        keys = [k for k in fields if k in allowed]
        sql = "UPDATE events SET %s WHERE id = ?" % ", ".join("%s = ?" % k for k in keys)
        params = [fields[k] for k in keys] + [event_id]
        with self._db_lock:
            with self.db.connect() as conn:
                conn.execute(sql, params)

    def _fail_event(
        self,
        ev: Dict[str, Any],
        now: float,
        error_code: str,
        attempts: Optional[int] = None,
        batch_id: Optional[str] = None,
    ) -> None:
        attempts = ev["attempts"] + 1 if attempts is None else attempts
        self._update_event(
            ev["id"],
            {
                "status": "failed",
                "attempts": attempts,
                "updated_at": now,
                "next_attempt_at": None,
                "last_error": error_code,
                "batch_id": batch_id if batch_id is not None else ev.get("batch_id"),
                "spool_name": None,
            },
        )
        self.audit.log(
            "failed",
            event_id=ev["id"],
            kind=ev["kind"],
            priority=ev["priority"],
            sha256=ev["payload_sha256"],
            size=ev["payload_size"],
            status="failed",
            transport=self.transport_name,
            error_code=error_code,
            batch_id=batch_id,
        )
        if ev.get("spool_name") and self.spool.shred(ev["spool_name"]):
            self.audit.log(
                "shred",
                event_id=ev["id"],
                sha256=ev["payload_sha256"],
                size=ev["payload_size"],
                status="failed",
                reason="failed",
                batch_id=batch_id,
            )

    def _defer_event(
        self,
        ev: Dict[str, Any],
        now: float,
        until: float,
        error_code: str,
        attempts: Optional[int] = None,
        batch_id: Optional[str] = None,
    ) -> None:
        attempts = ev["attempts"] if attempts is None else attempts
        self._update_event(
            ev["id"],
            {
                "status": "deferred",
                "attempts": attempts,
                "updated_at": now,
                "next_attempt_at": until,
                "last_error": error_code,
                "batch_id": batch_id if batch_id is not None else ev.get("batch_id"),
            },
        )
        self.audit.log(
            "deferred",
            event_id=ev["id"],
            kind=ev["kind"],
            priority=ev["priority"],
            sha256=ev["payload_sha256"],
            size=ev["payload_size"],
            status="deferred",
            transport=self.transport_name,
            error_code=error_code,
            batch_id=batch_id,
        )

    def _defer_due_to_quota(self, now: float, until: float, error_code: str) -> int:
        with self._db_lock:
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT id, kind, priority, payload_sha256, payload_size, attempts, spool_name, batch_id "
                    "FROM events WHERE status IN ('queued', 'deferred') "
                    "AND (next_attempt_at IS NULL OR next_attempt_at <= ?)",
                    (now,),
                ).fetchall()
                for row in rows:
                    conn.execute(
                        "UPDATE events SET status = 'deferred', updated_at = ?, next_attempt_at = ?, "
                        "last_error = ? WHERE id = ?",
                        (now, until, error_code, row["id"]),
                    )
        for row in rows:
            self.audit.log(
                "deferred",
                event_id=row["id"],
                kind=row["kind"],
                priority=row["priority"],
                sha256=row["payload_sha256"],
                size=row["payload_size"],
                status="deferred",
                transport=self.transport_name,
                error_code=error_code,
                batch_id=row["batch_id"],
            )
        return len(rows)

    def _handle_retryable(
        self,
        loaded: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]],
        now: float,
        error_code: str,
        batch_id: Optional[str],
        failed_before: int,
    ) -> Dict[str, Any]:
        deferred = 0
        newly_failed = 0
        for ev, _ in loaded:
            attempts = ev["attempts"] + 1
            if attempts >= self.config.max_attempts:
                self._fail_event(ev, now, error_code, attempts=attempts, batch_id=batch_id)
                newly_failed += 1
            else:
                delay = min(
                    self.config.backoff_max,
                    self.config.backoff_base * (2 ** (attempts - 1)),
                )
                self._defer_event(
                    ev, now, now + delay, error_code, attempts=attempts, batch_id=batch_id
                )
                deferred += 1
        return {
            "outcome": "retry",
            "deferred": deferred,
            "failed": failed_before + newly_failed,
        }

    def _deliver(self, events: Sequence[Dict[str, Any]], now: float) -> Dict[str, Any]:
        loaded: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        failed = 0
        for ev in events:
            payload = None
            error_code = "spool_missing"
            if ev.get("spool_name") and self.spool.exists(ev["spool_name"]):
                try:
                    payload = self.spool.read(ev["spool_name"])
                except SpoolDecryptError:
                    payload = None
                    error_code = "spool_decrypt_failed"
                except Exception:
                    payload = None
            if not isinstance(payload, dict):
                if error_code == "spool_decrypt_failed" and ev.get("spool_name"):
                    self.spool.shred(ev["spool_name"])
                self._fail_event(ev, now, error_code)
                failed += 1
                continue
            loaded.append((ev, payload))
        if not loaded:
            return {"outcome": "failed", "failed": failed}

        is_digest = len(loaded) > 1
        batch_id = deterministic_batch_id([ev for ev, _ in loaded]) if is_digest else None
        try:
            if is_digest:
                subject, html_body, plain = render_digest(
                    [(ev["id"], payload) for ev, payload in loaded], now
                )
                sender = str(loaded[0][1].get("sender") or "Niura Gmail")
            else:
                ev, payload = loaded[0]
                subject, html_body, plain = render_email(payload, ev["id"], now)
                sender = str(payload.get("sender") or "Capy Agent")
        except Exception:
            for ev, _ in loaded:
                self._fail_event(ev, now, "render_error", batch_id=batch_id)
                failed += 1
            return {"outcome": "failed", "failed": failed}

        batch_mode_label = "summary"
        resolved_thread_id = None
        draft_mode = False
        shared_thread_key = None
        if not is_digest:
            first_payload = loaded[0][1]
            batch_mode_label = str(first_payload.get("kind") or "summary")
            thread_key = str(first_payload.get("thread_key") or "").strip()
            if thread_key:
                resolved_thread_id = self._lookup_thread_id(thread_key)
            draft_mode = bool(first_payload.get("draft")) and hasattr(self._transport, "create_draft")
        else:
            keys = {str(p.get("thread_key") or "").strip() for _, p in loaded}
            if len(keys) == 1:
                only_key = next(iter(keys))
                if only_key:
                    shared_thread_key = only_key
                    resolved_thread_id = self._lookup_thread_id(only_key)
        in_reply_to = None
        references_header = None
        if resolved_thread_id and not draft_mode:
            prior = self._lookup_thread_ref(resolved_thread_id)
            if prior and prior.get("rfc_message_id"):
                in_reply_to = str(prior["rfc_message_id"])
                references_header = ((prior.get("references_header") or "") + " " + in_reply_to).strip()
        try:
            if draft_mode:
                transport_info = self._transport.create_draft(
                    subject=subject,
                    html=html_body,
                    text=plain,
                    sender=sender,
                    kind=batch_mode_label,
                    thread_id=resolved_thread_id,
                    now=now,
                    in_reply_to=in_reply_to,
                    references=references_header,
                )
            else:
                transport_info = self._transport.send(
                    subject=subject,
                    html=html_body,
                    text=plain,
                    sender=sender,
                    kind=batch_mode_label,
                    thread_id=resolved_thread_id,
                    thread_key=shared_thread_key
                    if is_digest
                    else (str(loaded[0][1].get("thread_key") or "").strip() or None),
                    draft=bool(not is_digest and loaded[0][1].get("draft")),
                    now=now,
                    in_reply_to=in_reply_to,
                    references=references_header,
                )
        except QuotaExceededError:
            self._provider_errors["quota_exceeded"] += 1
            self.quota.mark_exhausted(now)
            until = next_reset(now, self.config.reset_utc_hour)
            for ev, _ in loaded:
                self._defer_event(
                    ev,
                    now,
                    until,
                    "provider_quota_exceeded",
                    attempts=ev["attempts"],
                    batch_id=batch_id,
                )
            return {"outcome": "quota", "deferred": len(loaded), "failed": failed}
        except PermanentTransportError as exc:
            for ev, _ in loaded:
                self._fail_event(ev, now, exc.code, batch_id=batch_id)
                failed += 1
            return {"outcome": "failed", "failed": failed}
        except TransportError as exc:
            if exc.code == "rate_limit_403":
                self._provider_errors["rate_limit_403"] += 1
            return self._handle_retryable(loaded, now, exc.code, batch_id, failed)
        except Exception as exc:
            return self._handle_retryable(
                loaded, now, "unexpected_transport_error", batch_id, failed
            )

        info = transport_info if isinstance(transport_info, dict) else {}
        thread_id = str(info.get("thread_id") or resolved_thread_id or "")
        message_id = str(info.get("message_id") or "")
        is_draft = bool(info.get("draft")) or draft_mode
        self.quota.record_sent(now, 0 if is_draft else 1)
        audit_transport = self.transport_name + (":draft" if is_draft else "")
        for ev, _ in loaded:
            self._update_event(
                ev["id"],
                {
                    "status": "sent",
                    "attempts": ev["attempts"] + 1,
                    "updated_at": now,
                    "next_attempt_at": None,
                    "sent_at": now,
                    "transport": self.transport_name,
                    "last_error": None,
                    "batch_id": batch_id,
                    "spool_name": None,
                    "thread_id": thread_id or None,
                },
            )
            if message_id:
                ref_key = message_id if len(loaded) == 1 else "%s:%s" % (message_id, ev["id"])
                rfc_value = None if is_draft else info.get("rfc_message_id")
                refs_value = None if is_draft else references_header
                with self._db_lock:
                    with self.db.connect() as conn:
                        conn.execute(
                            "INSERT OR REPLACE INTO outbound_refs "
                            "(message_id, event_id, thread_id, kind, created_at, rfc_message_id, references_header) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (ref_key, ev["id"], thread_id or None, ev["kind"], now, rfc_value, refs_value),
                        )
            self.audit.log(
                "sent",
                event_id=ev["id"],
                kind=ev["kind"],
                priority=ev["priority"],
                sha256=ev["payload_sha256"],
                size=ev["payload_size"],
                status="sent",
                transport=audit_transport,
                batch_id=batch_id,
            )
            if ev.get("spool_name") and self.spool.shred(ev["spool_name"]):
                self.audit.log(
                    "shred",
                    event_id=ev["id"],
                    sha256=ev["payload_sha256"],
                    size=ev["payload_size"],
                    status="sent",
                    reason="sent",
                    batch_id=batch_id,
                )
        return {
            "outcome": "sent",
            "sent_emails": 1,
            "sent_events": len(loaded),
            "digest_emails": 1 if is_digest else 0,
            "failed": failed,
        }

    def process_once(
        self, now: Optional[float] = None, max_batches: Optional[int] = None
    ) -> Dict[str, Any]:
        with self._process_lock:
            now = float(self.clock()) if now is None else float(now)
            if (
                self.config.orphan_sweep_seconds > 0
                and (
                    self._last_orphan_sweep is None
                    or now - self._last_orphan_sweep >= self.config.orphan_sweep_seconds
                )
            ):
                self._last_orphan_sweep = now
                try:
                    self.cleanup_orphans(now=now)
                except Exception:
                    pass
            result: Dict[str, Any] = {
                "sent_emails": 0,
                "sent_events": 0,
                "digest_emails": 0,
                "deferred": 0,
                "failed": 0,
                "batches": 0,
                "transport": self.transport_name,
            }
            batches = 0
            initial_snap = self.quota.snapshot(now)
            initial_due = self._fetch_due(now)
            pressure_mode = self.config.force_batch or len(initial_due) > initial_snap.remaining
            while max_batches is None or batches < max_batches:
                snap = self.quota.snapshot(now)
                if snap.exhausted or snap.remaining <= 0:
                    n = self._defer_due_to_quota(now, snap.reset_at, "quota_exhausted")
                    result["deferred"] += n
                    break
                due = self._fetch_due(now)
                if not due:
                    break
                batch_mode = pressure_mode or snap.remaining <= self.config.batch_reserve
                group = self._next_batch_group(due) if batch_mode else [due[0]]
                batches += 1
                outcome = self._deliver(group, now)
                result["sent_emails"] += outcome.get("sent_emails", 0)
                result["sent_events"] += outcome.get("sent_events", 0)
                result["digest_emails"] += outcome.get("digest_emails", 0)
                result["deferred"] += outcome.get("deferred", 0)
                result["failed"] += outcome.get("failed", 0)
                if outcome["outcome"] == "quota":
                    snap2 = self.quota.snapshot(now)
                    n = self._defer_due_to_quota(now, snap2.reset_at, "quota_exhausted")
                    result["deferred"] += n
                    break
            result["batches"] = batches
            self._last_tick = now
            self._last_result = dict(result)
            return result

    def replay(
        self,
        ids: Optional[Sequence[str]] = None,
        statuses: Optional[Sequence[str]] = None,
        now: Optional[float] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        now = float(self.clock()) if now is None else float(now)
        if statuses is None:
            statuses = ["failed", "deferred"]
        wanted_statuses = [s for s in statuses if s in VALID_STATUSES]
        with self._db_lock:
            with self.db.connect() as conn:
                if ids:
                    placeholders = ",".join("?" for _ in ids)
                    rows = conn.execute(
                        "SELECT id, kind, priority, status, payload_sha256, payload_size, spool_name "
                        "FROM events WHERE id IN (%s)" % placeholders,
                        list(ids),
                    ).fetchall()
                else:
                    if not wanted_statuses:
                        return {"dry_run": bool(dry_run), "replayed": [], "would_replay": [], "skipped": []}
                    placeholders = ",".join("?" for _ in wanted_statuses)
                    rows = conn.execute(
                        "SELECT id, kind, priority, status, payload_sha256, payload_size, spool_name "
                        "FROM events WHERE status IN (%s)" % placeholders,
                        wanted_statuses,
                    ).fetchall()
            replayed: List[str] = []
            skipped: List[Dict[str, str]] = []
            for row in rows:
                if row["status"] == "sent":
                    skipped.append({"id": row["id"], "reason": "already_sent"})
                    continue
                if not row["spool_name"] or not self.spool.exists(row["spool_name"]):
                    skipped.append({"id": row["id"], "reason": "payload_shredded"})
                    if dry_run:
                        continue
                    self.audit.log(
                        "replay_skipped",
                        event_id=row["id"],
                        kind=row["kind"],
                        sha256=row["payload_sha256"],
                        size=row["payload_size"],
                        status=row["status"],
                        reason="payload_shredded",
                    )
                    continue
                if dry_run:
                    replayed.append(row["id"])
                    continue
                self._update_event(
                    row["id"],
                    {
                        "status": "queued",
                        "attempts": 0,
                        "updated_at": now,
                        "next_attempt_at": None,
                        "last_error": None,
                    },
                )
                replayed.append(row["id"])
                self.audit.log(
                    "replay",
                    event_id=row["id"],
                    kind=row["kind"],
                    priority=row["priority"],
                    sha256=row["payload_sha256"],
                    size=row["payload_size"],
                    status="queued",
                )
        if dry_run:
            return {"dry_run": True, "replayed": [], "would_replay": replayed, "skipped": skipped}
        return {"dry_run": False, "replayed": replayed, "would_replay": [], "skipped": skipped}

    def _lookup_thread_ref(self, thread_id: str) -> Optional[Dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT rfc_message_id, references_header FROM outbound_refs "
                "WHERE thread_id = ? AND rfc_message_id IS NOT NULL AND rfc_message_id != '' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def _lookup_thread_id(self, thread_key: str) -> Optional[str]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT thread_id FROM events WHERE thread_key = ? AND thread_id IS NOT NULL "
                "AND thread_id != '' ORDER BY sent_at DESC, rowid DESC LIMIT 1",
                (thread_key,),
            ).fetchone()
        if row is None or not row["thread_id"]:
            return None
        return str(row["thread_id"])

    def record_inbound_result(self, result: Dict[str, Any], now: Optional[float] = None) -> None:
        now = float(self.clock()) if now is None else float(now)
        last_item: Optional[Dict[str, Any]] = None
        for item in result.get("items") or []:
            if item.get("forwarded"):
                last_item = {
                    "message_id": item.get("message_id"),
                    "event_id": item.get("event_id"),
                    "forwarded": True,
                    "webhook_status": item.get("webhook_status"),
                }
        if last_item is None and result.get("items"):
            item = result["items"][-1]
            last_item = {
                "message_id": item.get("message_id"),
                "event_id": item.get("event_id"),
                "forwarded": bool(item.get("forwarded")),
                "webhook_status": item.get("webhook_status"),
            }
        self._inbound_last_epoch = now
        self._inbound_last = {
            "at": _iso(now),
            "checked": int(result.get("checked", 0)),
            "parsed": int(result.get("parsed", 0)),
            "forwarded": int(result.get("forwarded", 0)),
            "skipped": int(result.get("skipped", 0)),
            "errors": int(result.get("errors", 0)),
            "metadata_fetches": int(result.get("metadata_fetches", 0)),
            "full_fetches": int(result.get("full_fetches", 0)),
            "source": result.get("source"),
            "last_item": last_item,
        }

    def resolve_outbound_ref(
        self,
        message_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        kartu: Optional[str] = None,
    ) -> Optional[str]:
        return resolve_outbound_event(self.db, message_id=message_id, thread_id=thread_id, kartu=kartu)


    def purge_spool(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = float(self.clock()) if now is None else float(now)
        with self._db_lock:
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT id, kind, priority, status, payload_sha256, payload_size, spool_name "
                    "FROM events WHERE spool_name IS NOT NULL AND status IN ('queued', 'deferred')"
                ).fetchall()
            purged = 0
            for row in rows:
                if row["spool_name"] and self.spool.shred(row["spool_name"]):
                    purged += 1
                self._update_event(
                    row["id"],
                    {
                        "status": "failed",
                        "updated_at": now,
                        "next_attempt_at": None,
                        "last_error": "spool_purged",
                        "spool_name": None,
                    },
                )
                self.audit.log(
                    "failed",
                    event_id=row["id"],
                    kind=row["kind"],
                    priority=row["priority"],
                    sha256=row["payload_sha256"],
                    size=row["payload_size"],
                    status="failed",
                    transport=self.transport_name,
                    error_code="spool_purged",
                )
                self.audit.log(
                    "shred",
                    event_id=row["id"],
                    sha256=row["payload_sha256"],
                    size=row["payload_size"],
                    status="failed",
                    reason="spool_purged",
                )
            referenced = set()
            with self.db.connect() as conn:
                for row in conn.execute("SELECT spool_name FROM events WHERE spool_name IS NOT NULL").fetchall():
                    referenced.add(row["spool_name"])
            orphans = 0
            for name in self.spool.files():
                if name not in referenced:
                    if self.spool.shred(name):
                        orphans += 1
                        self.audit.log("shred", size=0, status="orphan", reason="spool_purged")
        return {"purged_events": len(rows), "purged_files": purged, "orphan_files": orphans, "spool_files": self.spool.count()}

    def labels(self) -> Dict[str, Any]:
        from .gmail_api import LABEL_NAMES

        names = list(LABEL_NAMES.values())
        client = getattr(self._transport, "client", None)
        if client is not None and hasattr(client, "list_labels"):
            try:
                remote = client.list_labels()
                present = {str(l.get("name")) for l in remote if str(l.get("name", "")).startswith("Niura/")}
                return {
                    "transport": self.transport_name,
                    "labels": [{"name": n, "present": n in present} for n in names],
                    "remote": remote,
                }
            except Exception as exc:
                return {"transport": self.transport_name, "labels": [{"name": n, "present": False} for n in names], "error": type(exc).__name__}
        return {
            "transport": self.transport_name,
            "labels": [{"name": n, "present": self.transport_name in ("apps_script", "mock")} for n in names],
            "error": None if self.transport_name in ("apps_script", "mock") else "transport_unconfigured",
        }

    def cleanup_orphans(
        self,
        now: Optional[float] = None,
        grace_seconds: Optional[float] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        now = float(self.clock()) if now is None else float(now)
        grace = self.config.orphan_grace_seconds if grace_seconds is None else float(grace_seconds)
        with self._db_lock:
            with self.db.connect() as conn:
                referenced = {
                    row["spool_name"]
                    for row in conn.execute("SELECT spool_name FROM events WHERE spool_name IS NOT NULL").fetchall()
                }
            removed = 0
            bytes_freed = 0
            would_shred = 0
            would_free_bytes = 0
            for name, size, mtime in self.spool.entries():
                if name in referenced:
                    continue
                if grace > 0 and (now - mtime) < grace:
                    continue
                if dry_run:
                    would_shred += 1
                    would_free_bytes += size
                    continue
                if self.spool.shred(name):
                    removed += 1
                    bytes_freed += size
                    self.audit.log(
                        "shred",
                        size=size,
                        status="orphan",
                        reason="orphan_cleanup",
                    )
        if dry_run:
            return {
                "dry_run": True,
                "would_shred": would_shred,
                "would_free_bytes": would_free_bytes,
                "orphaned_removed": 0,
                "bytes_freed": 0,
                "spool_files": self.spool.count(),
                "grace_seconds": grace,
            }
        return {
            "dry_run": False,
            "orphaned_removed": removed,
            "bytes_freed": bytes_freed,
            "spool_files": self.spool.count(),
        }

    def spool_status(self) -> Dict[str, Any]:
        return {
            "files": self.spool.count(),
            "bytes": self.spool.total_bytes(),
            "max_files": self.config.max_spool_files,
            "max_bytes": self.config.max_spool_bytes,
            "encrypted": self.spool.encrypted,
        }

    def info(self) -> Dict[str, Any]:
        now = float(self.clock())
        return {
            "service": "niura-gmaild",
            "version": __version__,
            "transport": self.transport_name,
            "transport_ready": self.transport_name not in ("unconfigured", "mock")
            and not self._transport_error,
            "spool_encrypted": self.spool.encrypted,
            "limits": {
                "daily_limit": self.config.daily_limit,
                "quota_profile": self.config.quota_profile,
                "reset_utc_hour": self.config.reset_utc_hour,
                "batch_max": self.config.batch_max,
                "batch_reserve": self.config.batch_reserve,
                "max_attempts": self.config.max_attempts,
                "backoff_base": self.config.backoff_base,
                "backoff_max": self.config.backoff_max,
                "max_spool_files": self.config.max_spool_files,
                "max_spool_bytes": self.config.max_spool_bytes,
                "audit_max_bytes": self.config.audit_max_bytes,
                "audit_backups": self.config.audit_backups,
                "audit_retention_days": self.config.audit_retention_days,
                "stall_seconds": self.config.stall_seconds,
                "orphan_grace_seconds": self.config.orphan_grace_seconds,
                "orphan_sweep_seconds": self.config.orphan_sweep_seconds,
            },
            "features": {
                "gmail_api": True,
                "apps_script_fallback": True,
                "labels": ["Niura/Request", "Niura/Summary", "Niura/Daily"],
                "threads": True,
                "drafts": True,
                "inbound_poller": True,
                "panel": True,
                "deterministic_ids": True,
                "zdr_spool_purge": True,
                "zdr_orphan_cleanup": True,
                "digest_threads": True,
            },
            "inbound": {
                "router_configured": bool(self.config.router_webhook),
                "last_poll": self._inbound_last,
                "last_poll_errors": int((self._inbound_last or {}).get("errors", 0) or 0),
                "last_poll_age_s": round(max(0.0, now - self._inbound_last_epoch), 3)
                if self._inbound_last_epoch is not None
                else None,
            },
            "profile": self.config.profile or None,
            "oauth_configured": bool(getattr(self.config, "oauth_token_path", "") and Path(self.config.oauth_token_path).expanduser().is_file()),
        }

    def _queue_counts(self) -> Tuple[Dict[str, int], Dict[str, Dict[str, int]], int]:
        by_status = {s: 0 for s in VALID_STATUSES}
        by_kind = {k: {s: 0 for s in VALID_STATUSES} for k in VALID_KINDS}
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT kind, status, COUNT(*) AS n FROM events GROUP BY kind, status"
            ).fetchall()
        total = 0
        for row in rows:
            kind, status, n = row["kind"], row["status"], int(row["n"])
            if status in by_status:
                by_status[status] += n
            if kind in by_kind and status in VALID_STATUSES:
                by_kind[kind][status] += n
            total += n
        return by_status, by_kind, total

    def _oldest_pending(self) -> Optional[float]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT MIN(created_at) AS oldest FROM events WHERE status IN ('queued', 'deferred')"
            ).fetchone()
        if row is None or row["oldest"] is None:
            return None
        return float(row["oldest"])

    def _last_sent_at(self) -> Optional[float]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT MAX(sent_at) AS last FROM events WHERE status = 'sent'").fetchone()
        if row is None or row["last"] is None:
            return None
        return float(row["last"])

    def alerts(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = float(self.clock()) if now is None else float(now)
        snap = self.quota.snapshot(now)
        by_status, _, _ = self._queue_counts()
        out: List[Dict[str, Any]] = []
        pending = by_status["queued"] + by_status["deferred"]
        oldest = self._oldest_pending()
        if snap.exhausted:
            out.append(
                {
                    "code": "quota_exhausted",
                    "severity": "info",
                    "message": "provider quota exhausted; queue deferred to next reset",
                }
            )
        elif snap.remaining == 0:
            out.append(
                {
                    "code": "quota_exhausted",
                    "severity": "info",
                    "message": "daily quota budget used; queue deferred to next reset",
                }
            )
        if self.transport_name in ("unconfigured", "gmail_api_unconfigured", "apps_script_unconfigured") or self._transport_error:
            out.append(
                {
                    "code": "transport_unconfigured",
                    "severity": "warning",
                    "message": "no delivery transport configured; events stay queued",
                }
            )
        if pending and oldest is not None:
            age = max(0.0, now - oldest)
            stalled = age > self.config.stall_seconds
            if stalled and not snap.exhausted and snap.remaining > 0:
                out.append(
                    {
                        "code": "queue_stalled",
                        "severity": "critical",
                        "message": "%d pending events older than %ds" % (pending, int(self.config.stall_seconds)),
                    }
                )
        if self.spool.count() >= self.config.max_spool_files * 0.9 or self.spool.total_bytes() >= self.config.max_spool_bytes * 0.9:
            out.append(
                {
                    "code": "spool_high",
                    "severity": "warning",
                    "message": "spool is above 90% of its limit",
                }
            )
        if by_status["failed"] and self._last_failure_within(now, 3600):
            out.append(
                {
                    "code": "recent_failures",
                    "severity": "warning",
                    "message": "events failed permanently in the last hour",
                }
            )
        if (
            self._worker_errors
            and self._last_worker_error_at is not None
            and now - self._last_worker_error_at <= 900
        ):
            out.append(
                {
                    "code": "worker_errors",
                    "severity": "warning",
                    "message": "worker tick exceptions in the last 15 minutes (%d total)" % self._worker_errors,
                }
            )
        if self._worker_stalled(now):
            stale_after = max(60.0, self.config.tick_seconds * 10.0)
            out.append(
                {
                    "code": "worker_stalled",
                    "severity": "critical",
                    "message": "worker last tick older than %ds" % int(stale_after),
                }
            )
        return out

    def _worker_tick_age(self, now: float) -> Optional[float]:
        if self._last_tick is None:
            return None
        return round(max(0.0, now - self._last_tick), 3)

    def _worker_stalled(self, now: float) -> bool:
        if self._last_tick is None:
            return False
        return (now - self._last_tick) > max(60.0, self.config.tick_seconds * 10.0)

    def _last_failure_within(self, now: float, window: float) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT MAX(updated_at) AS last FROM events WHERE status = 'failed'"
            ).fetchone()
        return row is not None and row["last"] is not None and now - float(row["last"]) <= window

    def status(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = float(self.clock()) if now is None else float(now)
        snap = self.quota.snapshot(now)
        by_status, by_kind, total = self._queue_counts()
        oldest = self._oldest_pending()
        return {
            "service": "niura-gmaild",
            "version": __version__,
            "uptime_s": round(max(0.0, now - self._started_at), 3),
            "transport": self.transport_name,
            "transport_ready": self.transport_name not in ("unconfigured", "mock")
            and not self._transport_error,
            "inbound": {
                "router_configured": bool(self.config.router_webhook),
                "last_poll": self._inbound_last,
                "last_poll_errors": int((self._inbound_last or {}).get("errors", 0) or 0),
                "last_poll_age_s": round(max(0.0, now - self._inbound_last_epoch), 3)
                if self._inbound_last_epoch is not None
                else None,
            },
            "profile": self.config.profile or None,
            "queue": {
                "by_status": by_status,
                "by_kind": by_kind,
                "pending": by_status["queued"] + by_status["deferred"],
                "total": total,
            },
            "quota": {**snap.to_dict(), "profile": self.config.quota_profile},
            "batch": {
                "max": self.config.batch_max,
                "reserve": self.config.batch_reserve,
                "force": self.config.force_batch,
            },
            "worker": {
                "last_tick": _iso(self._last_tick),
                "last_result": self._last_result,
                "errors_total": self._worker_errors,
                "last_error": self._last_worker_error,
                "last_error_at": _iso(self._last_worker_error_at),
                "tick_age_s": self._worker_tick_age(now),
                "stalled": self._worker_stalled(now),
                "in_flight": self._worker_in_flight,
                "draining": self._draining,
                "last_tick_duration_s": self._last_tick_duration,
            },
            "provider_errors": dict(self._provider_errors),
            "spool_files": self.spool.count(),
            "spool_bytes": self.spool.total_bytes(),
            "spool_encrypted": self.spool.encrypted,
            "spool_limits": {"max_files": self.config.max_spool_files, "max_bytes": self.config.max_spool_bytes},
            "alerts": self.alerts(now),
            "oldest_pending_at": _iso(oldest),
            "last_sent_at": _iso(self._last_sent_at()),
            "time": _iso(now),
        }

    def quota_history(self, limit: int = 7) -> Dict[str, Any]:
        return {
            "days": self.quota.history(limit),
            "limit": self.config.daily_limit,
            "profile": self.config.quota_profile,
        }

    def audit_tail(self, limit: int = 50, action: Optional[str] = None) -> Dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        action_filter = action.strip() if isinstance(action, str) and action.strip() else None
        return {"entries": self.audit.tail(limit, action=action_filter), "limit": limit, "action": action_filter}

    def record_worker_error(self, error_name: str) -> None:
        self._worker_errors += 1
        self._last_worker_error = str(error_name)
        self._last_worker_error_at = float(self.clock())

    def worker_tick_started(self) -> None:
        self._worker_in_flight = True

    def record_worker_tick_duration(self, seconds: float) -> None:
        self._last_tick_duration = round(max(0.0, float(seconds)), 3)

    def worker_tick_finished(self) -> None:
        self._worker_in_flight = False

    def set_draining(self, draining: bool) -> None:
        self._draining = bool(draining)

    def uptime(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = float(self.clock()) if now is None else float(now)
        snap = self.quota.snapshot(now)
        by_status, _, _ = self._queue_counts()
        alerts = self.alerts(now)
        last_poll = self._inbound_last or {}
        return {
            "service": "niura-gmaild",
            "version": __version__,
            "uptime_s": round(max(0.0, now - self._started_at), 3),
            "transport": self.transport_name,
            "transport_ready": self.transport_name not in ("unconfigured", "mock")
            and not self._transport_error,
            "spool_encrypted": self.spool.encrypted,
            "profile": self.config.profile or None,
            "pending": by_status["queued"] + by_status["deferred"],
            "failed": by_status["failed"],
            "quota": {
                "profile": self.config.quota_profile,
                "limit": snap.limit,
                "remaining": snap.remaining,
                "day": snap.day,
                "exhausted": snap.exhausted,
            },
            "alerts": [a["code"] for a in alerts],
            "alert_count": len(alerts),
            "provider_errors": dict(self._provider_errors),
            "worker": {
                "errors_total": self._worker_errors,
                "last_error": self._last_worker_error,
                "last_error_at": _iso(self._last_worker_error_at),
                "tick_age_s": self._worker_tick_age(now),
                "stalled": self._worker_stalled(now),
                "in_flight": self._worker_in_flight,
                "draining": self._draining,
                "last_tick_duration_s": self._last_tick_duration,
            },
            "inbound": {
                "last_poll_source": last_poll.get("source"),
                "last_poll_errors": last_poll.get("errors", 0),
                "last_poll_at": last_poll.get("at"),
                "last_poll_age_s": round(max(0.0, now - self._inbound_last_epoch), 3)
                if self._inbound_last_epoch is not None
                else None,
            },
            "time": _iso(now),
        }

    def healthz(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = float(self.clock()) if now is None else float(now)
        snap = self.quota.snapshot(now)
        by_status, _, _ = self._queue_counts()
        return {
            "ok": True,
            "service": "niura-gmaild",
            "version": __version__,
            "uptime_s": round(max(0.0, now - self._started_at), 3),
            "transport": self.transport_name,
            "pending": by_status["queued"] + by_status["deferred"],
            "failed": by_status["failed"],
            "quota_remaining": snap.remaining,
            "quota_day": snap.day,
            "quota_profile": self.config.quota_profile,
            "draining": self._draining,
            "worker": {
                "errors_total": self._worker_errors,
                "tick_age_s": self._worker_tick_age(now),
                "stalled": self._worker_stalled(now),
                "in_flight": self._worker_in_flight,
                "draining": self._draining,
                "last_tick_duration_s": self._last_tick_duration,
            },
            "inbound": {
                "last_poll_errors": int((self._inbound_last or {}).get("errors", 0) or 0),
                "last_poll_age_s": round(max(0.0, now - self._inbound_last_epoch), 3)
                if self._inbound_last_epoch is not None
                else None,
            },
            "alerts": [a["code"] for a in self.alerts(now)],
        }

    def metrics(self, now: Optional[float] = None) -> str:
        now = float(self.clock()) if now is None else float(now)
        snap = self.quota.snapshot(now)
        by_status, by_kind, total = self._queue_counts()
        oldest_pending = self._oldest_pending()
        lines: List[str] = [
            "# HELP niura_queue_events Events by status and kind",
            "# TYPE niura_queue_events gauge",
        ]
        for kind in VALID_KINDS:
            for status in VALID_STATUSES:
                lines.append(
                    'niura_queue_events{kind="%s",status="%s"} %d'
                    % (kind, status, by_kind[kind][status])
                )
        lines.extend(
            [
                "# HELP niura_events_total Total events stored (metadata only)",
                "# TYPE niura_events_total counter",
                "niura_events_total %d" % total,
                "# HELP niura_quota_used Emails sent in current quota day",
                "# TYPE niura_quota_used gauge",
                "niura_quota_used %d" % snap.used,
                "# HELP niura_quota_limit Daily email quota limit",
                "# TYPE niura_quota_limit gauge",
                "niura_quota_limit %d" % snap.limit,
                "# HELP niura_quota_remaining Remaining email quota",
                "# TYPE niura_quota_remaining gauge",
                "niura_quota_remaining %d" % snap.remaining,
                "# HELP niura_quota_exhausted Whether provider reported quota exhaustion",
                "# TYPE niura_quota_exhausted gauge",
                "niura_quota_exhausted %d" % (1 if snap.exhausted else 0),
                "# HELP niura_build_info Build version information",
                "# TYPE niura_build_info gauge",
                'niura_build_info{version="%s"} 1' % __version__,
                "# HELP niura_quota_profile_info Configured quota profile",
                "# TYPE niura_quota_profile_info gauge",
                'niura_quota_profile_info{profile="%s"} 1' % self.config.quota_profile,
                "# HELP niura_spool_files Temporary spool payload files pending shred",
                "# TYPE niura_spool_files gauge",
                "niura_spool_files %d" % self.spool.count(),
                "# HELP niura_uptime_seconds Service uptime in seconds",
                "# TYPE niura_uptime_seconds gauge",
                "niura_uptime_seconds %.3f" % max(0.0, now - self._started_at),
                "# HELP niura_daemon_start_time_seconds Unix time the daemon started",
                "# TYPE niura_daemon_start_time_seconds gauge",
                "niura_daemon_start_time_seconds %.3f" % self._started_at,
                "# HELP niura_queue_pending Pending events (queued + deferred)",
                "# TYPE niura_queue_pending gauge",
                "niura_queue_pending %d" % (by_status["queued"] + by_status["deferred"]),
                "# HELP niura_spool_bytes Bytes currently held in the ZDR spool",
                "# TYPE niura_spool_bytes gauge",
                "niura_spool_bytes %d" % self.spool.total_bytes(),
                "# HELP niura_spool_encrypted Whether the ZDR spool is encrypted at rest (1) or plaintext 0600 (0)",
                "# TYPE niura_spool_encrypted gauge",
                "niura_spool_encrypted %d" % (1 if self.spool.encrypted else 0),
                "# HELP niura_transport_info Active delivery transport",
                "# TYPE niura_transport_info gauge",
                'niura_transport_info{transport="%s"} 1' % self.transport_name,
                "# HELP niura_spool_oldest_file_seconds Age of the oldest pending spooled event (0 when empty)",
                "# TYPE niura_spool_oldest_file_seconds gauge",
                "niura_spool_oldest_file_seconds %.3f"
                % (max(0.0, now - oldest_pending) if oldest_pending is not None else 0.0),
            ]
        )
        oldest = self._oldest_pending()
        if oldest is not None:
            lines.append("niura_queue_oldest_pending_seconds %.3f" % max(0.0, now - oldest))
        else:
            lines.append("niura_queue_oldest_pending_seconds 0")
        last_sent = self._last_sent_at()
        lines.extend(
            [
                "niura_last_sent_timestamp_seconds %.3f" % (last_sent if last_sent is not None else 0.0),
                "niura_last_tick_timestamp_seconds %.3f" % (self._last_tick if self._last_tick is not None else 0.0),
                "# HELP niura_provider_errors_total Provider error counters by kind",
                "# TYPE niura_provider_errors_total counter",
                'niura_provider_errors_total{kind="rate_limit_403"} %d' % self._provider_errors["rate_limit_403"],
                'niura_provider_errors_total{kind="quota_exceeded"} %d' % self._provider_errors["quota_exceeded"],
                "# HELP niura_worker_errors_total Worker tick exceptions",
                "# TYPE niura_worker_errors_total counter",
                "niura_worker_errors_total %d" % self._worker_errors,
                "# HELP niura_worker_last_tick_age_seconds Seconds since the worker last completed a tick",
                "# TYPE niura_worker_last_tick_age_seconds gauge",
                "niura_worker_last_tick_age_seconds %.3f" % (self._worker_tick_age(now) or 0.0),
                "# HELP niura_worker_stalled Whether the queue worker is stalled",
                "# TYPE niura_worker_stalled gauge",
                "niura_worker_stalled %d" % (1 if self._worker_stalled(now) else 0),
                "# HELP niura_worker_in_flight Whether a worker tick is currently running",
                "# TYPE niura_worker_in_flight gauge",
                "niura_worker_in_flight %d" % (1 if self._worker_in_flight else 0),
                "# HELP niura_worker_draining Whether the daemon is draining before shutdown",
                "# TYPE niura_worker_draining gauge",
                "niura_worker_draining %d" % (1 if self._draining else 0),
                "# HELP niura_worker_last_tick_duration_seconds Duration of the last completed worker tick",
                "# TYPE niura_worker_last_tick_duration_seconds gauge",
                "niura_worker_last_tick_duration_seconds %.3f"
                % (self._last_tick_duration if self._last_tick_duration is not None else 0.0),
                "# HELP niura_inbound_last_poll_errors Errors reported by the last inbound poll",
                "# TYPE niura_inbound_last_poll_errors gauge",
                "niura_inbound_last_poll_errors %d" % int((self._inbound_last or {}).get("errors", 0) or 0),
                "# HELP niura_inbound_last_poll_age_seconds Seconds since the last inbound poll",
                "# TYPE niura_inbound_last_poll_age_seconds gauge",
                "niura_inbound_last_poll_age_seconds %.3f"
                % (max(0.0, now - self._inbound_last_epoch) if self._inbound_last_epoch is not None else 0.0),
            ]
        )
        active_alerts = {a["code"] for a in self.alerts(now)}
        for code in ("quota_exhausted", "transport_unconfigured", "queue_stalled", "spool_high", "recent_failures", "worker_errors", "worker_stalled"):
            lines.append('niura_alert_state{code="%s"} %d' % (code, 1 if code in active_alerts else 0))
        return "\n".join(lines) + "\n"

    def events(self, status: Optional[str] = None, limit: int = 100, kind: Optional[str] = None) -> Dict[str, Any]:
        if status is not None and status not in VALID_STATUSES:
            raise ValidationError("unknown status: %s" % status)
        if kind is not None and kind not in VALID_KINDS:
            raise ValidationError("unknown kind: %s" % kind)
        try:
            limit_i = int(limit)
        except (TypeError, ValueError):
            raise ValidationError("limit must be an integer")
        limit_i = max(1, min(limit_i, 500))
        sql = (
            "SELECT id, dedupe_key, kind, priority, status, payload_sha256, payload_size, "
            "spool_name, created_at, updated_at, attempts, next_attempt_at, sent_at, transport, "
            "last_error, batch_id, thread_id, thread_key, draft FROM events"
        )
        params: List[Any] = []
        clauses: List[str] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(limit_i)
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        items = []
        for row in rows:
            items.append(
                {
                    "id": row["id"],
                    "dedupe_key": row["dedupe_key"],
                    "kind": row["kind"],
                    "priority": row["priority"],
                    "status": row["status"],
                    "payload_sha256": row["payload_sha256"],
                    "payload_size": row["payload_size"],
                    "payload_available": self.spool.exists(row["spool_name"]),
                    "attempts": row["attempts"],
                    "created_at": _iso(row["created_at"]),
                    "updated_at": _iso(row["updated_at"]),
                    "next_attempt_at": _iso(row["next_attempt_at"]),
                    "sent_at": _iso(row["sent_at"]),
                    "transport": row["transport"],
                    "last_error": row["last_error"],
                    "batch_id": row["batch_id"],
                    "thread_id": row["thread_id"],
                    "thread_key": row["thread_key"],
                    "draft": bool(row["draft"]),
                }
            )
        return {"events": items, "count": len(items)}
