#!/usr/bin/env python3
"""Niura Gmail uptime probe + watchdog.

Dijalankan tiap menit oleh systemd user timer `niura-healthcheck.timer`.

- Probe GET http://127.0.0.1:8790/healthz (timeout 3 dtk)
- Catat uptime/downtime ke ~/.capy/autoloop/niura-uptime.json
- Tulis log satu baris per probe ke ~/.capy/autoloop/niura-uptime.log
- Watchdog: setelah 2 kegagalan berturut-turut, restart `niura-gmaild.service`
  (maks 1 restart per 120 dtk agar tidak restart-loop).

Jam uptime mulai dari probe OK pertama (first_ok_at). Sebelum itu status
`pending_deploy` dan uptime belum dihitung.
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
STATE_PATH = os.path.expanduser("~/.capy/autoloop/niura-uptime.json")
LOG_PATH = os.path.expanduser("~/.capy/autoloop/niura-uptime.log")
SERVICE = os.environ.get("NIURA_SERVICE", "niura-gmaild.service")
FAIL_THRESHOLD = 2
RESTART_COOLDOWN = 120
TIMEOUT = 3.0
ISO = "%Y-%m-%dT%H:%M:%SZ"
DISK_ALERT_MB = int(os.environ.get("NIURA_DISK_ALERT_MB", "2048"))
DISK_PATH = os.environ.get("NIURA_DISK_PATH", os.path.expanduser("~/.capy/niura"))


def now_iso():
    return datetime.now(timezone.utc).strftime(ISO)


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


def main():
    ts = now_iso()
    now = time.time()
    st = load_state()
    for k, default in (
        ("probes_total", 0), ("probes_ok", 0), ("probes_fail", 0),
        ("consecutive_failures", 0), ("downtime_seconds_closed", 0),
        ("downtime_events", []), ("watchdog_restarts", 0),
    ):
        st.setdefault(k, default)

    ok, code, ms, health, err = probe()
    active = service_active()
    st["probes_total"] += 1
    st["service_state"] = active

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

    if st.get("since"):
        elapsed = max(1, int(now - parse_iso(st["since"])))
        downtime = st["downtime_seconds_closed"]
        if st.get("down_since"):
            downtime += max(0, int(now - parse_iso(st["down_since"])))
        downtime = min(downtime, elapsed)
        st["elapsed_seconds"] = elapsed
        st["downtime_seconds"] = downtime
        st["uptime_pct"] = round(100.0 * (elapsed - downtime) / elapsed, 5)
        st["probe_success_pct"] = round(100.0 * st["probes_ok"] / max(1, st["probes_total"]), 4)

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
        "%s status=%s code=%s ms=%d svc=%s failures=%d uptime=%s downtime=%ss%s"
        % (
            ts, st["last_status"], code, ms, active, st["consecutive_failures"],
            ("%.5f%%" % st["uptime_pct"]) if "uptime_pct" in st else "n/a",
            st.get("downtime_seconds", 0), q,
        )
    )
    print(json.dumps({
        "status": st["last_status"],
        "uptime_pct": st.get("uptime_pct"),
        "downtime_seconds": st.get("downtime_seconds"),
        "consecutive_failures": st["consecutive_failures"],
        "service_state": active,
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
