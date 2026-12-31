"""Metadata-only audit log (JSON lines, 0600).

Only whitelisted metadata fields are written. Email content (subject, title,
body, options, sender) is never persisted here.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ALLOWED_FIELDS = frozenset(
    {
        "event_id",
        "kind",
        "priority",
        "sha256",
        "size",
        "status",
        "transport",
        "error_code",
        "batch_id",
        "count",
        "reason",
        "day",
        "used",
        "limit",
        "http_status",
    }
)


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AuditLog:
    def __init__(self, path: Path, max_bytes: int = 0, backups: int = 3, clock=None, retention_days: int = 0):
        self.path = Path(path)
        self._clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max(0, int(max_bytes))
        self.backups = max(0, int(backups))
        self.retention_days = max(0, int(retention_days))
        self._lock = threading.Lock()
        self._ensure()
        self._prune_old_backups()

    def _ensure(self) -> None:
        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)

    def log(self, action: str, **fields: Any) -> None:
        ts = self._clock() if self._clock is not None else None
        entry: Dict[str, Any] = {
            "ts": _utc_iso(ts) if ts is not None else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "action": action,
        }
        for key, value in fields.items():
            if key in ALLOWED_FIELDS and value is not None:
                entry[key] = value
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        data = line.encode("utf-8")
        with self._lock:
            self._rotate_if_needed(len(data))
            self._prune_old_backups()
            fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)

    def _rotate_if_needed(self, incoming: int) -> None:
        if self.max_bytes <= 0:
            return
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size + incoming <= self.max_bytes:
            return
        if self.backups <= 0:
            try:
                with open(self.path, "r+b") as fh:
                    fh.truncate(0)
            except OSError:
                pass
            return
        for i in range(self.backups, 1, -1):
            src = Path(str(self.path) + ".%d" % (i - 1))
            dst = Path(str(self.path) + ".%d" % i)
            if src.exists():
                os.replace(str(src), str(dst))
        first = Path(str(self.path) + ".1")
        os.replace(str(self.path), str(first))
        self._ensure()

    def _prune_old_backups(self) -> None:
        if self.retention_days <= 0:
            return
        now = float(self._clock()) if self._clock is not None else time.time()
        cutoff = now - self.retention_days * 86400.0
        try:
            candidates = list(self.path.parent.glob(self.path.name + ".*"))
        except OSError:
            return
        for candidate in candidates:
            suffix = candidate.name[len(self.path.name) + 1:]
            if not suffix.isdigit():
                continue
            try:
                if candidate.stat().st_mtime < cutoff:
                    candidate.unlink()
            except OSError:
                continue

    def tail(self, limit: int = 50, action: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                lines = fh.readlines()
        except OSError:
            return []
        if action is None:
            lines = lines[-limit:]
        out: List[Dict[str, Any]] = []
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if action is not None and entry.get("action") != action:
                continue
            out.append(entry)
            if len(out) >= limit:
                break
        out.reverse()
        return out
