"""Quota governor: daily send budget with reset at 08:00 UTC (midnight Pacific)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from .db import Database


def quota_day(now: float, reset_hour: int = 8) -> str:
    dt = datetime.fromtimestamp(now, tz=timezone.utc) - timedelta(hours=reset_hour)
    return dt.strftime("%Y-%m-%d")


def next_reset(now: float, reset_hour: int = 8) -> float:
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    candidate = dt.replace(hour=reset_hour, minute=0, second=0, microsecond=0)
    if dt >= candidate:
        candidate = candidate + timedelta(days=1)
    return candidate.timestamp()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class QuotaSnapshot:
    day: str
    limit: int
    used: int
    remaining: int
    exhausted: bool
    reset_at: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "day": self.day,
            "limit": self.limit,
            "used": self.used,
            "remaining": self.remaining,
            "exhausted": self.exhausted,
            "reset_at": _iso(self.reset_at),
            "reset_epoch": self.reset_at,
        }


class QuotaGovernor:
    def __init__(self, db: Database, daily_limit: int = 480, reset_hour: int = 8):
        self.db = db
        self.daily_limit = daily_limit
        self.reset_hour = reset_hour

    def snapshot(self, now: float) -> QuotaSnapshot:
        day = quota_day(now, self.reset_hour)
        used = 0
        exhausted = False
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT used, exhausted FROM quota_usage WHERE day = ?", (day,)
            ).fetchone()
            if row is not None:
                used = int(row["used"])
                exhausted = bool(row["exhausted"])
        remaining = max(0, self.daily_limit - used)
        return QuotaSnapshot(
            day=day,
            limit=self.daily_limit,
            used=used,
            remaining=remaining,
            exhausted=exhausted,
            reset_at=next_reset(now, self.reset_hour),
        )

    def history(self, limit: int = 7) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 90))
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT day, used, exhausted FROM quota_usage ORDER BY day DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            used = int(row["used"])
            out.append(
                {
                    "day": row["day"],
                    "limit": self.daily_limit,
                    "used": used,
                    "remaining": max(0, self.daily_limit - used),
                    "exhausted": bool(row["exhausted"]),
                }
            )
        return out

    def record_sent(self, now: float, count: int = 1) -> QuotaSnapshot:
        day = quota_day(now, self.reset_hour)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO quota_usage (day, used, exhausted) VALUES (?, ?, 0) "
                "ON CONFLICT(day) DO UPDATE SET used = used + excluded.used",
                (day, count),
            )
        return self.snapshot(now)

    def mark_exhausted(self, now: float) -> QuotaSnapshot:
        day = quota_day(now, self.reset_hour)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO quota_usage (day, used, exhausted) VALUES (?, 0, 1) "
                "ON CONFLICT(day) DO UPDATE SET exhausted = 1",
                (day,),
            )
        return self.snapshot(now)
