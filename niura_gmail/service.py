"""Core queue service: idempotent enqueue, priority scheduling, quota-aware
digest batching, retry/backoff and ZDR spool lifecycle.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__
from .audit import AuditLog
from .config import Config
from .db import Database
from .quota import QuotaGovernor, next_reset
from .render import norm_option, render_digest, render_email
from .spool import Spool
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


def new_event_id() -> str:
    return "evt_" + uuid.uuid4().hex[:16]


def new_batch_id() -> str:
    return "bat_" + uuid.uuid4().hex[:12]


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


class NiuraService:
    def __init__(self, config: Config, transport: Any = None, clock: Any = None):
        self.config = config
        self.config.validate()
        self.db = Database(config.db_path)
        self.spool = Spool(config.spool_dir)
        self.audit = AuditLog(
            config.audit_log,
            max_bytes=config.audit_max_bytes,
            backups=config.audit_backups,
        )
        self.quota = QuotaGovernor(self.db, config.daily_limit, config.reset_utc_hour)
        self.clock = clock or time.time
        self._db_lock = threading.RLock()
        self._process_lock = threading.Lock()
        self._started_at = float(self.clock())
        self._last_tick: Optional[float] = None
        self._last_result: Optional[Dict[str, Any]] = None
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
            incoming_bytes = len(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            )
            if (
                self.spool.count() >= self.config.max_spool_files
                or self.spool.total_bytes() + incoming_bytes > self.config.max_spool_bytes
            ):
                raise CapacityError("spool limit reached")
            event_id = new_event_id()
            sha256, size, spool_name = self.spool.write(event_id, payload)
            try:
                with self.db.connect() as conn:
                    conn.execute(
                        "INSERT INTO events (id, dedupe_key, kind, priority, status, payload_sha256, "
                        "payload_size, spool_name, created_at, updated_at, attempts) "
                        "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, 0)",
                        (event_id, dedupe_key, payload["kind"], priority, sha256, size, spool_name, now, now),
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
            if ev.get("spool_name") and self.spool.exists(ev["spool_name"]):
                try:
                    payload = self.spool.read(ev["spool_name"])
                except Exception:
                    payload = None
            if not isinstance(payload, dict):
                self._fail_event(ev, now, "spool_missing")
                failed += 1
                continue
            loaded.append((ev, payload))
        if not loaded:
            return {"outcome": "failed", "failed": failed}

        is_digest = len(loaded) > 1
        batch_id = new_batch_id() if is_digest else None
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
        if not is_digest:
            batch_mode_label = str(loaded[0][1].get("kind") or "summary")
        try:
            self._transport.send(
                subject=subject,
                html=html_body,
                text=plain,
                sender=sender,
                kind=batch_mode_label,
            )
        except QuotaExceededError:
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
            return self._handle_retryable(loaded, now, exc.code, batch_id, failed)
        except Exception as exc:
            return self._handle_retryable(
                loaded, now, "unexpected_transport_error", batch_id, failed
            )

        self.quota.record_sent(now, 1)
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
                },
            )
            self.audit.log(
                "sent",
                event_id=ev["id"],
                kind=ev["kind"],
                priority=ev["priority"],
                sha256=ev["payload_sha256"],
                size=ev["payload_size"],
                status="sent",
                transport=self.transport_name,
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
                        return {"replayed": [], "skipped": []}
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
        return {"replayed": replayed, "skipped": skipped}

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
        return out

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
            },
            "queue": {
                "by_status": by_status,
                "by_kind": by_kind,
                "pending": by_status["queued"] + by_status["deferred"],
                "total": total,
            },
            "quota": snap.to_dict(),
            "batch": {
                "max": self.config.batch_max,
                "reserve": self.config.batch_reserve,
                "force": self.config.force_batch,
            },
            "worker": {
                "last_tick": _iso(self._last_tick),
                "last_result": self._last_result,
            },
            "spool_files": self.spool.count(),
            "spool_bytes": self.spool.total_bytes(),
            "alerts": self.alerts(now),
            "oldest_pending_at": _iso(oldest),
            "last_sent_at": _iso(self._last_sent_at()),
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
            "alerts": [a["code"] for a in self.alerts(now)],
        }

    def metrics(self, now: Optional[float] = None) -> str:
        now = float(self.clock()) if now is None else float(now)
        snap = self.quota.snapshot(now)
        by_status, by_kind, total = self._queue_counts()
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
            ]
        )
        active_alerts = {a["code"] for a in self.alerts(now)}
        for code in ("quota_exhausted", "transport_unconfigured", "queue_stalled", "spool_high", "recent_failures"):
            lines.append('niura_alert_state{code="%s"} %d' % (code, 1 if code in active_alerts else 0))
        return "\n".join(lines) + "\n"

    def events(self, status: Optional[str] = None, limit: int = 100) -> Dict[str, Any]:
        if status is not None and status not in VALID_STATUSES:
            raise ValidationError("unknown status: %s" % status)
        try:
            limit_i = int(limit)
        except (TypeError, ValueError):
            raise ValidationError("limit must be an integer")
        limit_i = max(1, min(limit_i, 500))
        sql = (
            "SELECT id, dedupe_key, kind, priority, status, payload_sha256, payload_size, "
            "spool_name, created_at, updated_at, attempts, next_attempt_at, sent_at, transport, "
            "last_error, batch_id FROM events"
        )
        params: List[Any] = []
        if status is not None:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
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
                }
            )
        return {"events": items, "count": len(items)}
