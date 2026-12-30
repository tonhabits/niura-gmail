#!/usr/bin/env python3
"""Rekap uptime harian Niura Gmail dari log probe per menit.

Membaca ~/.capy/autoloop/niura-uptime.log (format key=value) dan menulis
ringkasan per hari UTC (JSON + Markdown opsional).

Contoh:
  python3 ops/uptime-daily.py                     # cetak JSON semua hari
  python3 ops/uptime-daily.py --date 2026-12-30   # satu hari
  python3 ops/uptime-daily.py --markdown          # cetak tabel Markdown
  python3 ops/uptime-daily.py --out-dir DIR       # tulis JSON per hari ke DIR
"""
import argparse
import json
import os
import re
import sys
from collections import OrderedDict

LOG_PATH = os.path.expanduser(os.environ.get("NIURA_UPTIME_LOG", "~/.capy/autoloop/niura-uptime.log"))
STATE_PATH = os.path.expanduser(os.environ.get("NIURA_UPTIME_STATE", "~/.capy/autoloop/niura-uptime.json"))
KV = re.compile(r"(\w+)=([^\s]+)")


def parse_log(path):
    days = OrderedDict()
    last_seen = 0
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return days
    for line in lines:
        line = line.strip()
        if not line or " " not in line:
            continue
        ts, rest = line.split(" ", 1)
        day = ts[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            continue
        if rest.startswith("WATCHDOG") or rest.startswith("DISK_ALERT"):
            d = days.setdefault(day, new_day(day))
            if rest.startswith("WATCHDOG"):
                d["watchdog_restarts"] += 1
            else:
                d["disk_alerts"] += 1
            continue
        kv = dict(KV.findall(rest))
        d = days.setdefault(day, new_day(day))
        d["probes_total"] += 1
        status = kv.get("status", "unknown")
        try:
            cur_dt = int(str(kv.get("downtime", "0")).rstrip("s") or 0)
        except ValueError:
            cur_dt = 0
        if cur_dt > last_seen:
            d["downtime_seconds"] += cur_dt - last_seen
            last_seen = cur_dt
        if status == "up":
            d["probes_up"] += 1
            d["last_up"] = ts
            if not d["first_up"]:
                d["first_up"] = ts
        elif status == "down":
            d["probes_down"] += 1
            d["last_down"] = ts
        elif status.startswith("maintenance"):
            d["probes_maintenance"] += 1
        else:
            d["probes_pending"] += 1
        try:
            cur_total = int(str(kv.get("downtime_total", kv.get("downtime", "0"))).rstrip("s") or 0)
        except ValueError:
            cur_total = 0
        d["downtime_seconds_total"] = max(d.get("downtime_seconds_total", 0), cur_total)
        if "uptime" in kv and kv["uptime"] != "n/a":
            try:
                d["reported_uptime_pct"] = float(kv["uptime"].rstrip("%"))
            except ValueError:
                pass
        if "uptime_total" in kv and kv["uptime_total"] != "n/a":
            try:
                d["reported_uptime_total_pct"] = float(kv["uptime_total"].rstrip("%"))
            except ValueError:
                pass
        if "maintenance" in kv:
            try:
                d["maintenance_seconds"] = int(kv["maintenance"].rstrip("s") or 0)
            except ValueError:
                pass
        if "quota_remaining" in kv:
            try:
                d["last_quota_remaining"] = int(kv["quota_remaining"])
            except ValueError:
                pass
        if "transport" in kv:
            d["transport"] = kv["transport"]
        d["last_probe"] = ts
    for d in days.values():
        live = d["probes_up"] + d["probes_down"]
        d["probe_uptime_pct"] = round(100.0 * d["probes_up"] / live, 4) if live else None
    return days


def new_day(day):
    return {
        "date": day,
        "probes_total": 0,
        "probes_up": 0,
        "probes_down": 0,
        "probes_pending": 0,
        "probes_maintenance": 0,
        "first_up": None,
        "last_up": None,
        "last_down": None,
        "downtime_seconds": 0,
        "downtime_seconds_total": 0,
        "watchdog_restarts": 0,
        "disk_alerts": 0,
        "reported_uptime_pct": None,
        "reported_uptime_total_pct": None,
        "maintenance_seconds": 0,
        "probe_uptime_pct": None,
        "last_quota_remaining": None,
        "transport": None,
        "last_probe": None,
    }


def main():
    ap = argparse.ArgumentParser(description="Rekap uptime harian Niura Gmail")
    ap.add_argument("--log", default=LOG_PATH)
    ap.add_argument("--date", default=None, help="filter satu hari UTC (YYYY-MM-DD)")
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--out-dir", default=None, help="tulis JSON per hari ke direktori ini")
    args = ap.parse_args()
    days = parse_log(args.log)
    if args.date:
        days = OrderedDict((k, v) for k, v in days.items() if k == args.date)
    if args.out_dir:
        os.makedirs(args.out_dir, exist_ok=True)
        for day, data in days.items():
            with open(os.path.join(args.out_dir, "niura-uptime-%s.json" % day), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
    if args.markdown:
        print("| Tanggal (UTC) | Probe | Up | Down | Maint | Pending | Uptime probe | Uptime SLA | Uptime total | Downtime total (dtk) | Maintenance (dtk) | Watchdog | Quota sisa | Transport |")
        print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for day, d in days.items():
            up = ("%.4f%%" % d["probe_uptime_pct"]) if d["probe_uptime_pct"] is not None else "n/a"
            sla = ("%.5f%%" % d["reported_uptime_pct"]) if d["reported_uptime_pct"] is not None else "n/a"
            tot = ("%.5f%%" % d["reported_uptime_total_pct"]) if d["reported_uptime_total_pct"] is not None else "n/a"
            print("| %s | %d | %d | %d | %d | %d | %s | %s | %s | %d | %d | %d | %s | %s |" % (
                day, d["probes_total"], d["probes_up"], d["probes_down"], d.get("probes_maintenance", 0), d["probes_pending"],
                up, sla, tot, d.get("downtime_seconds_total", d["downtime_seconds"]), d.get("maintenance_seconds", 0), d["watchdog_restarts"],
                d["last_quota_remaining"] if d["last_quota_remaining"] is not None else "-",
                d["transport"] or "-"))
    else:
        print(json.dumps(days, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
