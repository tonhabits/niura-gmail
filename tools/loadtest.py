#!/usr/bin/env python3
"""Load test: simulate 1,000-2,000 events/day bursts at up to 100 events/min.

Runs fully in-process against a real NiuraService with a mock transport and an
in-memory clock, so it never sends real email and writes only to a temp dir.

Examples:
  python3 tools/loadtest.py --events 1500 --rate 100
  python3 tools/loadtest.py --events 2000 --rate 100 --batch-max 8 --reserve 60 --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from niura_gmail.config import Config
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport


class SimClock:
    def __init__(self, start: float):
        self.t = start

    def __call__(self) -> float:
        return self.t


def choose_kind(i: int, mix: str) -> str:
    if mix == "requests":
        return "request"
    if mix == "summaries":
        return "summary"
    if mix == "reports":
        return "report"
    return ("request", "report", "summary")[i % 3]


def sample_payload(i: int, kind: str) -> Dict[str, Any]:
    return {
        "sender": "Capy Agent · loadtest-%d" % (i % 5),
        "kind": kind,
        "title": "Load test card %d" % i,
        "context": "### Laporan\n- baris %d\n- verifikasi throughput" % i,
        "options": [
            {"title": "Opsi A", "detail": "detail A", "recommend": True},
            {"title": "Opsi B", "detail": "detail B"},
        ],
        "recommendation": "Opsi A",
        "dedupe_key": "loadtest-%d" % i,
    }


def run_loadtest(
    events: int = 1000,
    rate: float = 100.0,
    daily_limit: int = 480,
    batch_max: int = 8,
    batch_reserve: int = 60,
    mix: str = "mixed",
    force_batch: bool = False,
    extra_kinds: Optional[List[str]] = None,
) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        env = {
            "NIURA_HOME": tmp,
            "NIURA_MAIL_ENV": os.path.join(tmp, "none.env"),
            "NIURA_TRANSPORT": "mock",
            "NIURA_DAILY_LIMIT": str(daily_limit),
            "NIURA_BATCH_MAX": str(batch_max),
            "NIURA_BATCH_RESERVE": str(batch_reserve),
            "NIURA_FORCE_BATCH": "true" if force_batch else "false",
        }
        config = Config.load(home=Path(tmp), env=env)
        transport = MockTransport()
        clock = SimClock(time.time())
        svc = NiuraService(config, transport=transport, clock=clock)

        # Quota resets 08:00 UTC; start just after a reset so all events land in one quota day.
        base = clock.t
        interval = 60.0 / rate if rate > 0 else 0.0
        accepted = 0
        duplicates = 0
        enq_latencies: List[float] = []
        t_wall0 = time.perf_counter()
        for i in range(events):
            clock.t = base + i * interval
            start = time.perf_counter()
            res = svc.enqueue(sample_payload(i, choose_kind(i, mix)))
            enq_latencies.append(time.perf_counter() - start)
            if res.get("duplicate"):
                duplicates += 1
            else:
                accepted += 1

        # Flush ticks every simulated minute (60 ticks per virtual hour).
        flush_latencies: List[float] = []
        sent_events = 0
        sent_emails = 0
        digest_emails = 0
        failed = 0
        deferred = 0
        peak_quota_used = 0
        for tick in range(events + 5):
            clock.t = base + tick * max(interval, 1.0)
            start = time.perf_counter()
            out = svc.process_once()
            flush_latencies.append(time.perf_counter() - start)
            sent_events += out.get("sent_events", 0)
            sent_emails += out.get("sent_emails", 0)
            digest_emails += out.get("digest_emails", 0)
            failed += out.get("failed", 0)
            deferred += out.get("deferred", 0)
            status = svc.status()
            peak_quota_used = max(peak_quota_used, int(status["quota"]["used"]))
            if status["queue"]["pending"] == 0:
                # Advance past potential quota reset windows to finish remaining events.
                clock.t += 24 * 3600
                out2 = svc.process_once()
                sent_events += out2.get("sent_events", 0)
                sent_emails += out2.get("sent_emails", 0)
                digest_emails += out2.get("digest_emails", 0)
                failed += out2.get("failed", 0)
                deferred += out2.get("deferred", 0)
                peak_quota_used = max(peak_quota_used, int(svc.status()["quota"]["used"]))
                if svc.status()["queue"]["pending"] == 0:
                    break
        wall = time.perf_counter() - t_wall0

        final = svc.status()
        total_events = accepted
        emails_per_event = (sent_emails / sent_events) if sent_events else 0.0
        result = {
            "events": events,
            "accepted": accepted,
            "duplicates": duplicates,
            "rate_per_min": rate,
            "sent_events": sent_events,
            "sent_emails": sent_emails,
            "digest_emails": digest_emails,
            "failed": failed,
            "deferred": deferred,
            "pending_after": final["queue"]["pending"],
            "quota_used": final["quota"]["used"],
            "quota_peak_used": peak_quota_used,
            "quota_limit": daily_limit,
            "batching_savings_ratio": round(1 - emails_per_event, 4) if sent_events else 0.0,
            "wall_seconds": round(wall, 3),
            "enqueue_p50_ms": round(percentile(enq_latencies, 50) * 1000, 3),
            "enqueue_p95_ms": round(percentile(enq_latencies, 95) * 1000, 3),
            "enqueue_max_ms": round(max(enq_latencies) * 1000, 3) if enq_latencies else 0.0,
            "flush_p95_ms": round(percentile(flush_latencies, 95) * 1000, 3),
            "spool_files_after": final["spool_files"],
            "ok": final["queue"]["pending"] == 0 and failed == 0 and final["spool_files"] == 0,
        }
        return result


def percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((pct / 100.0) * (len(ordered) - 1)))
    return ordered[max(0, min(idx, len(ordered) - 1))]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Niura Gmail load test (mock transport, temp dir)")
    ap.add_argument("--events", type=int, default=1000)
    ap.add_argument("--rate", type=float, default=100.0, help="events per minute")
    ap.add_argument("--daily-limit", type=int, default=480)
    ap.add_argument("--batch-max", type=int, default=8)
    ap.add_argument("--reserve", type=int, default=60)
    ap.add_argument("--mix", default="mixed", choices=["mixed", "requests", "summaries", "reports"])
    ap.add_argument("--force-batch", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    result = run_loadtest(
        events=args.events,
        rate=args.rate,
        daily_limit=args.daily_limit,
        batch_max=args.batch_max,
        batch_reserve=args.reserve,
        mix=args.mix,
        force_batch=args.force_batch,
    )
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
