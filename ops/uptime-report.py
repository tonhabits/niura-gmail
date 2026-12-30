#!/usr/bin/env python3
"""Ringkasan uptime Niura Gmail dari ~/.capy/autoloop/niura-uptime.json."""
import json
import os
import sys
from datetime import datetime, timezone

STATE = os.path.expanduser(os.environ.get("NIURA_UPTIME_STATE", "~/.capy/autoloop/niura-uptime.json"))


def main():
    try:
        with open(STATE, encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        print("state belum ada: %s" % STATE)
        return 2
    since = st.get("since")
    elapsed = st.get("elapsed_seconds", 0)
    downtime = st.get("downtime_seconds", 0)
    uptime = st.get("uptime_pct")
    budget = round(elapsed * 0.0001, 1) if elapsed else 0
    out = {
        "status": st.get("last_status"),
        "since": since,
        "elapsed_hours": round(elapsed / 3600.0, 3) if elapsed else 0,
        "uptime_pct": uptime,
        "downtime_seconds": downtime,
        "downtime_events": len(st.get("downtime_events", [])),
        "budget_99_99_downtime_seconds": budget,
        "meets_99_99": (uptime is not None and uptime >= 99.99),
        "probes_total": st.get("probes_total"),
        "probes_ok": st.get("probes_ok"),
        "probes_fail": st.get("probes_fail"),
        "probe_success_pct": st.get("probe_success_pct"),
        "watchdog_restarts": st.get("watchdog_restarts", 0),
        "last_probe": st.get("last_probe"),
        "last_ok": st.get("last_ok"),
        "last_error": st.get("last_error", ""),
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
