#!/usr/bin/env python3
"""Niura Gmail uptime probe + watchdog.

Dijalankan tiap menit oleh systemd user timer `niura-healthcheck.timer`.

- Probe GET http://127.0.0.1:8790/healthz (timeout 3 dtk)
- Catat uptime/downtime ke ~/.capy/autoloop/niura-uptime.json
- Tulis log satu baris per probe ke ~/.capy/autoloop/niura-uptime.log
- Watchdog: setelah 2 kegagalan berturut-turut, restart `niura-gmaild.service`
  (maks 1 restart per 120 dtk agar tidak restart-loop).

Maintenance terjadwal:
- Jika file `~/.capy/autoloop/niura-maintenance.flag` ada (ditulis deploy.sh
  sebelum restart, dihapus setelah /healthz ok; dianggap kedaluwarsa setelah
  600 dtk), probe dicatat sebagai maintenance: kegagalan tidak dihitung
  downtime SLA, melainkan `maintenance_downtime_seconds`.
- Window maintenance retroaktif dapat ditambahkan lewat
  `~/.capy/autoloop/niura-maintenance-windows.json` (list {start, end, reason}).

Dua angka uptime dilaporkan:
- `uptime_pct` (SLA 99,99%): downtime non-maintenance / waktu efektif
  (total waktu dikurangi window maintenance).
- `uptime_pct_total` (raw): semua kegagalan termasuk maintenance.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HEALTH_URL = os.environ.get("NIURA_HEALTH_URL", "http://127.0.0.1:8790/healthz")
STATE_PATH = os.path.expanduser(os.environ.get("NIURA_UPTIME_STATE", "~/.capy/autoloop/niura-uptime.json"))
LOG_PATH = os.path.expanduser(os.environ.get("NIURA_UPTIME_LOG", "~/.capy/autoloop/niura-uptime.log"))
MAINT_FLAG = os.path.expanduser(os.environ.get("NIURA_MAINTENANCE_FLAG", "~/.capy/autoloop/niura-maintenance.flag"))
MAINT_WINDOWS = os.path.expanduser(os.environ.get("NIURA_MAINTENANCE_WINDOWS", "~/.capy/autoloop/niura-maintenance-windows.json"))
SERVICE = os.environ.get("NIURA_SERVICE", "niura-gmaild.service")
FAIL_THRESHOLD = 2
RESTART_COOLDOWN = 120
MAINT_FLAG_STALE = 600
TIMEOUT = 3.0
ISO = "%Y-%m-%dT%H:%M:%SZ"
DISK_ALERT_MB = int(os.environ.get("NIURA_DISK_ALERT_MB", "2048"))
DISK_PATH = os.environ.get("NIURA_DISK_PATH", os.path.expanduser("~/.capy/niura"))


def now_iso(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time(), timezone.utc).strftime(ISO)


def parse_iso(s):
    return datetime.strptime(s, ISO).replace(tzinfo=timezone.utc).timestamp()


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(st):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2)
        f.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STATE_PATH)


def log(line):
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 2_000_000:
            with open(LOG_PATH, "rb") as f:
                f.seek(-1_000_000, os.SEEK_END)
                tail = f.read()
            with open(LOG_PATH, "wb") as f:
                f.write(tail)
    except OSError:
        pass
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def probe():
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(HEALTH_URL, headers={"User-Agent": "niura-healthcheck/1"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            code = resp.status
            body = resp.read(65536).decode("utf-8", "replace")
        ms = int((time.monotonic() - t0) * 1000)
        if code != 200:
            return False, code, ms, None, "http %s" % code
        try:
            payload = json.loads(body)
        except Exception:
            payload = {"raw": body[:200]}
        return True, code, ms, payload, ""
    except urllib.error.HTTPError as e:
        return False, e.code, int((time.monotonic() - t0) * 1000), None, "http %s" % e.code
    except Exception as e:
        return False, None, int((time.monotonic() - t0) * 1000), None, "%s: %s" % (type(e).__name__, e)


def service_active():
    try:
        r = subprocess.run(
            ["systemctl", "--user", "is-active", SERVICE],
            capture_output=True, text=True, timeout=5,
        )
        return r.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def restart_service():
    try:
        r = subprocess.run(
            ["systemctl", "--user", "restart", SERVICE],
            capture_output=True, text=True, timeout=20,
        )
        msg = (r.stderr or r.stdout or "").strip().replace("\n", " ")[:200]
        return r.returncode == 0, msg
    except Exception as e:
        return False, str(e)


def maintenance_flag_active(now):
    """Return reason string if flag exists and is not stale, else None."""
    try:
        st = os.stat(MAINT_FLAG)
    except OSError:
        return None
    if now - st.st_mtime > MAINT_FLAG_STALE:
        return None
    try:
        with open(MAINT_FLAG, encoding="utf-8") as f:
            reason = f.read().strip().splitlines()[0][:160]
    except Exception:
        reason = ""
    return reason or "planned maintenance"


def load_external_windows():
    try:
        with open(MAINT_WINDOWS, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = data.get("windows", [])
        out = []
        for w in data if isinstance(data, list) else []:
            if isinstance(w, dict) and w.get("start") and w.get("end"):
                out.append({
                    "start": w["start"], "end": w["end"],
                    "reason": str(w.get("reason", "planned maintenance"))[:160],
                    "source": "external",
                })
        return out
    except Exception:
        return []


def merge_windows(st):
    wins = list(st.get("maintenance_windows", []))
    seen = {(w.get("start"), w.get("end")) for w in wins}
    for w in load_external_windows():
        key = (w["start"], w["end"])
        if key not in seen:
            wins.append(w)
            seen.add(key)
    wins.sort(key=lambda w: w.get("start", ""))
    st["maintenance_windows"] = wins[-50:]


def window_duration(w, since_ts, now):
    try:
        s = max(parse_iso(w["start"]), since_ts)
        e = min(parse_iso(w["end"]), now)
        return max(0.0, e - s)
    except Exception:
        return 0.0


def _overlap(a_start, a_end, windows, since_ts, now):
    total = 0.0
    for w in windows:
        try:
            ws = max(parse_iso(w["start"]), since_ts, a_start)
            we = min(parse_iso(w["end"]), now, a_end)
        except Exception:
            continue
        if we > ws:
            total += we - ws
    return total


def compute_uptime(st, now):
    if not st.get("since"):
        return
    since_ts = parse_iso(st["since"])
    elapsed = max(1, int(now - since_ts))
    st["elapsed_seconds"] = elapsed

    windows = list(st.get("maintenance_windows", []))
    if st.get("maintenance_open"):
        mo = st["maintenance_open"]
        windows.append({"start": mo["start"], "end": now_iso(now), "reason": mo.get("reason", "")})
    excluded = 0.0
    for w in windows:
        excluded += window_duration(w, since_ts, now)
    excluded = min(excluded, float(elapsed))

    # Kumpulkan interval kegagalan: (start, end, kind) kind = down|maint
    intervals = []
    for ev in st.get("downtime_events", []):
        try:
            intervals.append((parse_iso(ev["start"]), parse_iso(ev["end"]), "down"))
        except Exception:
            continue
    for ev in st.get("maintenance_events", []):
        try:
            intervals.append((parse_iso(ev["start"]), parse_iso(ev["end"]), "maint"))
        except Exception:
            continue
    if st.get("down_since"):
        intervals.append((parse_iso(st["down_since"]), now, "down"))
    if st.get("maint_down_since"):
        intervals.append((parse_iso(st["maint_down_since"]), now, "maint"))

    raw_dt = 0.0
    sla_dt = 0.0
    maint_dt = 0.0
    for a, b, kind in intervals:
        length = max(0.0, min(b, now) - max(a, since_ts))
        if length <= 0:
            continue
        raw_dt += length
        if kind == "maint":
            maint_dt += length
        else:
            ov = _overlap(a, b, windows, since_ts, now)
            sla_dt += max(0.0, length - ov)

    raw_dt = min(raw_dt, float(elapsed))
    sla_elapsed = max(1.0, elapsed - excluded)
    sla_dt = min(max(0.0, sla_dt), sla_elapsed)

    st["downtime_seconds"] = int(round(sla_dt))
    st["downtime_seconds_total"] = int(round(raw_dt))
    st["maintenance_seconds"] = int(round(excluded))
    st["maintenance_downtime_seconds"] = int(round(maint_dt))
    st["uptime_pct"] = round(100.0 * (sla_elapsed - sla_dt) / sla_elapsed, 5)
    st["uptime_pct_total"] = round(100.0 * (elapsed - raw_dt) / elapsed, 5)
    st["probe_success_pct"] = round(100.0 * st["probes_ok"] / max(1, st["probes_total"]), 4)


def main():
    ts = now_iso()
    now = time.time()
    st = load_state()
    for k, default in (
        ("probes_total", 0), ("probes_ok", 0), ("probes_fail", 0),
        ("consecutive_failures", 0), ("downtime_seconds_closed", 0),
        ("downtime_events", []), ("watchdog_restarts", 0),
        ("maintenance_probes", 0), ("maintenance_failures", 0),
        ("maintenance_downtime_closed", 0), ("maintenance_events", []),
        ("maintenance_windows", []), ("maintenance_open", None),
        ("maint_down_since", None),
    ):
        st.setdefault(k, default)
    merge_windows(st)

    ok, code, ms, health, err = probe()
    active = service_active()
    maint_reason = maintenance_flag_active(now)
    st["probes_total"] += 1
    st["service_state"] = active

    if maint_reason is not None:
        # Planned maintenance window: failures are not SLA downtime.
        st["maintenance_probes"] += 1
        if not st.get("maintenance_open"):
            st["maintenance_open"] = {"start": ts, "reason": maint_reason}
        if ok:
            st["probes_ok"] += 1
            st["last_ok"] = ts
            st["last_error"] = ""
            st["last_health"] = health
            st["last_status"] = "maintenance_up"
            if st.get("maint_down_since"):
                dur = max(0, int(now - parse_iso(st["maint_down_since"])))
                st["maintenance_events"].append({
                    "start": st["maint_down_since"], "end": ts, "seconds": dur,
                    "reason": maint_reason,
                })
                st["maintenance_events"] = st["maintenance_events"][-50:]
                st["maintenance_downtime_closed"] += dur
                st["maint_down_since"] = None
        else:
            st["probes_fail"] += 1
            st["maintenance_failures"] += 1
            st["last_error"] = err
            st["last_status"] = "maintenance_down"
            if not st.get("maint_down_since"):
                st["maint_down_since"] = ts
    else:
        # Close any open maintenance window.
        if st.get("maintenance_open"):
            mo = st["maintenance_open"]
            st["maintenance_windows"].append({
                "start": mo["start"], "end": ts,
                "reason": mo.get("reason", "planned maintenance"), "source": "flag",
            })
            st["maintenance_windows"] = st["maintenance_windows"][-50:]
            st["maintenance_open"] = None
            log("%s MAINTENANCE_END start=%s reason=%s" % (ts, mo["start"], mo.get("reason", "")))
        if st.get("maint_down_since"):
            dur = max(0, int(now - parse_iso(st["maint_down_since"])))
            st["maintenance_events"].append({
                "start": st["maint_down_since"], "end": ts, "seconds": dur,
                "reason": "maintenance flag cleared",
            })
            st["maintenance_events"] = st["maintenance_events"][-50:]
            st["maintenance_downtime_closed"] += dur
            st["maint_down_since"] = None

        if ok:
            if not st.get("since"):
                st["since"] = ts
                st["first_ok_at"] = ts
            if st.get("down_since"):
                dur = max(0, int(now - parse_iso(st["down_since"])))
                st["downtime_events"].append({
                    "start": st["down_since"],
                    "end": ts,
                    "seconds": dur,
                    "last_error": st.get("last_error", ""),
                })
                st["downtime_events"] = st["downtime_events"][-50:]
                st["downtime_seconds_closed"] += dur
                st["down_since"] = None
            st["last_status"] = "up"
            st["last_ok"] = ts
            st["consecutive_failures"] = 0
            st["last_error"] = ""
            st["probes_ok"] += 1
            st["last_health"] = health
        else:
            st["probes_fail"] += 1
            st["consecutive_failures"] += 1
            st["last_error"] = err
            if st.get("since"):
                if not st.get("down_since"):
                    st["down_since"] = ts
                st["last_status"] = "down"
                last_restart = st.get("last_watchdog_epoch", 0)
                if st["consecutive_failures"] >= FAIL_THRESHOLD and (now - last_restart) >= RESTART_COOLDOWN:
                    okr, msg = restart_service()
                    st["watchdog_restarts"] += 1
                    st["last_watchdog_restart"] = ts
                    st["last_watchdog_epoch"] = now
                    st["last_watchdog_result"] = msg or "ok"
                    log("%s WATCHDOG restart %s ok=%s %s" % (ts, SERVICE, okr, msg))
            else:
                st["last_status"] = "pending_deploy"

    st["last_probe"] = ts
    st["last_http_code"] = code
    st["last_latency_ms"] = ms
    st["updated_at"] = ts
    if maint_reason is not None:
        st["last_maintenance_reason"] = maint_reason

    compute_uptime(st, now)

    try:
        du = shutil.disk_usage(DISK_PATH)
        free_mb = du.free // (1024 * 1024)
        st["disk_free_mb"] = free_mb
        st["disk_alert"] = free_mb < DISK_ALERT_MB
        if st["disk_alert"]:
            log("%s DISK_ALERT free_mb=%d threshold_mb=%d path=%s" % (ts, free_mb, DISK_ALERT_MB, DISK_PATH))
    except OSError:
        st["disk_free_mb"] = None
        st["disk_alert"] = False

    save_state(st)

    q = ""
    if isinstance(health, dict):
        for key in ("queue", "queue_depth", "quota_remaining", "transport"):
            if key in health:
                q += " %s=%s" % (key, health[key])
    log(
        "%s status=%s code=%s ms=%d svc=%s failures=%d uptime=%s uptime_total=%s downtime=%ss "
        "downtime_total=%ss maintenance=%ss%s"
        % (
            ts, st["last_status"], code, ms, active, st["consecutive_failures"],
            ("%.5f%%" % st["uptime_pct"]) if "uptime_pct" in st else "n/a",
            ("%.5f%%" % st["uptime_pct_total"]) if "uptime_pct_total" in st else "n/a",
            st.get("downtime_seconds", 0),
            st.get("downtime_seconds_total", 0),
            st.get("maintenance_seconds", 0),
            q,
        )
    )
    print(json.dumps({
        "status": st["last_status"],
        "uptime_pct": st.get("uptime_pct"),
        "uptime_pct_total": st.get("uptime_pct_total"),
        "downtime_seconds": st.get("downtime_seconds"),
        "downtime_seconds_total": st.get("downtime_seconds_total"),
        "maintenance_seconds": st.get("maintenance_seconds"),
        "consecutive_failures": st["consecutive_failures"],
        "service_state": active,
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
