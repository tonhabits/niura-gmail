#!/usr/bin/env python3
"""Uji ketahanan Niura Gmail (chaos terkendali di home sementara).

Skenario (tidak menyentuh produksi, transport mock/none, port terpisah):
  A. kill -9 daemon saat antrean berisi -> restart -> tidak ada event hilang,
     semua terkirim, spool bersih.
  B. batas spool (NIURA_MAX_SPOOL_FILES=2, transport none) -> event ke-3 kena
     429 spool_full; restart daemon -> batas tetap berlaku; transport mock ->
     antrean habis.
  C. rotasi audit log (NIURA_AUDIT_MAX_BYTES kecil) -> audit.log.1 terbentuk 0600.
  D. kuota harian habis (NIURA_DAILY_LIMIT=1) -> event sisa deferred; restart
     daemon -> status deferred tetap ada (tidak hilang).

Pemakaian: python3 ops/resilience_test.py [--json]
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def http(base, path, payload=None, timeout=10.0):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"raw": body[:200]}


def start_daemon(home, port, extra_env=None, transport="mock"):
    env = dict(os.environ)
    env.update({
        "NIURA_HOME": home,
        "NIURA_TRANSPORT": transport,
        "NIURA_TICK_SECONDS": "0.5",
        "NIURA_MAIL_ENV": os.path.join(home, "no-mail.env"),
    })
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    log = open(os.path.join(home, "daemon-test.log"), "ab")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "bin", "niura-gmaild"), "--home", home, "--port", str(port), "--transport", transport],
        env=env, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT,
    )
    base = "http://127.0.0.1:%d" % port
    deadline = time.time() + 12
    while time.time() < deadline:
        try:
            st, h = http(base, "/healthz", timeout=1.5)
            if st == 200 and h.get("ok"):
                return proc, base, log
        except Exception:
            pass
        if proc.poll() is not None:
            raise RuntimeError("daemon exited rc=%s" % proc.returncode)
        time.sleep(0.15)
    raise RuntimeError("daemon tidak sehat")


def stop(proc, log):
    try:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass
    try:
        log.close()
    except Exception:
        pass


def event(i, tag):
    return {
        "sender": "Capy Agent · resilience",
        "kind": "summary",
        "title": "%s event %d" % (tag, i),
        "text": "resilience marker %s-%d" % (tag, i),
        "dedupe_key": "%s-%d-%d" % (tag, i, os.getpid()),
    }


def wait_pending_zero(base, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st, s = http(base, "/v1/status", timeout=5)
        if st == 200 and s.get("queue", {}).get("pending", 0) == 0:
            return True, s
        time.sleep(0.25)
    return False, s


def wait_spool_empty(spool_dir, timeout=5.0):
    deadline = time.time() + timeout
    while True:
        left = len(os.listdir(spool_dir))
        if left == 0 or time.time() >= deadline:
            return left
        time.sleep(0.1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="niura-resilience-")
    report = {"ok": True, "scenarios": {}}
    try:
        # ---------- A: kill -9 saat antrean berisi ----------
        home = os.path.join(tmp, "a", "home")
        os.makedirs(home, mode=0o700)
        proc, base, log = start_daemon(home, 8798, {"NIURA_TICK_SECONDS": "30", "NIURA_BACKOFF_BASE": "1"}, transport="none")
        for i in range(15):
            http(base, "/v1/send", event(i, "kill"))
        time.sleep(0.4)
        _, st_before = http(base, "/v1/status")
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=5)
        log.close()
        proc, base, log = start_daemon(home, 8798, {"NIURA_TICK_SECONDS": "0.5", "NIURA_BACKOFF_BASE": "1"})
        ok, st_after = wait_pending_zero(base, 25)
        _, events = http(base, "/v1/events?limit=500")
        sent = sum(1 for e in events.get("events", []) if e.get("status") == "sent")
        spool_left = wait_spool_empty(os.path.join(home, "spool"))
        stop(proc, log)
        a_ok = ok and sent == 15 and spool_left == 0
        report["scenarios"]["A_kill_mid_queue"] = {
            "ok": a_ok, "queued_before_kill": st_before.get("queue", {}).get("pending"),
            "sent_after_restart": sent, "spool_left": spool_left,
        }
        report["ok"] = report["ok"] and a_ok

        # ---------- B: spool limit 429 + restart ----------
        home = os.path.join(tmp, "b", "home")
        os.makedirs(home, mode=0o700)
        proc, base, log = start_daemon(home, 8798, {"NIURA_MAX_SPOOL_FILES": 2, "NIURA_TICK_SECONDS": "30", "NIURA_BACKOFF_BASE": "1"}, transport="none")
        codes = []
        for i in range(3):
            st, _ = http(base, "/v1/send", event(i, "spool"))
            codes.append(st)
        _, h1 = http(base, "/healthz")
        stop(proc, log)
        proc, base, log = start_daemon(home, 8798, {"NIURA_MAX_SPOOL_FILES": 2, "NIURA_TICK_SECONDS": "0.5", "NIURA_BACKOFF_BASE": "1"}, transport="none")
        st4, _ = http(base, "/v1/send", event(9, "spool"))
        stop(proc, log)
        proc, base, log = start_daemon(home, 8798, {"NIURA_TICK_SECONDS": "0.5", "NIURA_BACKOFF_BASE": "1"}, transport="mock")
        ok, st_after = wait_pending_zero(base, 25)
        spool_left = wait_spool_empty(os.path.join(home, "spool"))
        stop(proc, log)
        b_ok = codes == [202, 202, 429] and st4 == 429 and ok and spool_left == 0
        report["scenarios"]["B_spool_limit_restart"] = {
            "ok": b_ok, "codes_first_3": codes, "code_after_restart": st4,
            "alerts": h1.get("alerts"), "spool_left_after_drain": spool_left,
        }
        report["ok"] = report["ok"] and b_ok

        # ---------- C: rotasi audit log ----------
        home = os.path.join(tmp, "c", "home")
        os.makedirs(home, mode=0o700)
        proc, base, log = start_daemon(home, 8798, {"NIURA_AUDIT_MAX_BYTES": 1024, "NIURA_TICK_SECONDS": "0.5"})
        for i in range(12):
            http(base, "/v1/send", event(i, "audit"))
        wait_pending_zero(base, 15)
        stop(proc, log)
        audit_files = sorted(n for n in os.listdir(home) if n.startswith("audit.log"))
        modes = {n: oct(os.stat(os.path.join(home, n)).st_mode & 0o777) for n in audit_files}
        c_ok = "audit.log.1" in audit_files and all(m == "0o600" for m in modes.values())
        report["scenarios"]["C_audit_rotation"] = {"ok": c_ok, "files": audit_files, "modes": modes}
        report["ok"] = report["ok"] and c_ok

        # ---------- D: deferred quota bertahan setelah restart ----------
        home = os.path.join(tmp, "d", "home")
        os.makedirs(home, mode=0o700)
        proc, base, log = start_daemon(home, 8798, {"NIURA_DAILY_LIMIT": 1, "NIURA_TICK_SECONDS": "0.5"})
        for i in range(3):
            http(base, "/v1/send", event(i, "quota"))
        time.sleep(1.5)
        _, s1 = http(base, "/v1/status")
        stop(proc, log)
        proc, base, log = start_daemon(home, 8798, {"NIURA_DAILY_LIMIT": 1, "NIURA_TICK_SECONDS": "0.5"})
        _, s2 = http(base, "/v1/status")
        stop(proc, log)
        by1 = s1.get("queue", {}).get("by_status", {})
        by2 = s2.get("queue", {}).get("by_status", {})
        # Kuota dihitung per EMAIL (batching/digest bisa membawa beberapa event
        # dalam 1 email), jadi cukup pastikan pemakaian email <= 1, tidak ada event
        # hilang, dan status antrean identik sebelum/sesudah restart.
        used1 = s1.get("quota", {}).get("used", 0)
        total1 = sum(by1.get(k, 0) for k in ("queued", "sent", "failed", "deferred"))
        total2 = sum(by2.get(k, 0) for k in ("queued", "sent", "failed", "deferred"))
        d_ok = used1 <= 1 and total1 == 3 and total2 == 3 and by1 == by2 and by1.get("sent", 0) >= 1
        report["scenarios"]["D_quota_deferred_restart"] = {
            "ok": d_ok, "quota_used": used1, "before_restart": by1, "after_restart": by2,
        }
        report["ok"] = report["ok"] and d_ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("== resilience test: %s ==" % ("PASS" if report["ok"] else "FAIL"))
        for k, v in report["scenarios"].items():
            print(("PASS " if v["ok"] else "FAIL ") + k + ": " + json.dumps({kk: vv for kk, vv in v.items() if kk != "ok"}))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
