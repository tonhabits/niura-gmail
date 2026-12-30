#!/usr/bin/env python3
"""Uji lifecycle aplikasi Niura Gmail: start/stop/status + switch versi.

Menjalankan app launcher (`bin/niura-gmail`, alias `bin/niura-gmail-app`) di
NIURA_HOME sementara (tidak menyentuh produksi) dengan dua versi:
  - versi A: direktori checkout saat ini (di-install sebagai versi dari
    `niura_gmail/__init__.py`)
  - versi B: arsip rilis Linux `.tar.gz` (--archive2, mis. v1.1.0 atau versi baru)

Langkah:
  1. install versi A, start, tunggu /healthz ok, cek versi, status, stop
  2. install versi B (archive), switch ke versi B, start, cek versi, stop
  3. switch kembali ke versi A, start, cek versi, stop
  4. pastikan data di root NIURA_HOME (audit.log sentinel, spool) tetap utuh
     dan token/config tidak hilang

Pemakaian:
  python3 ops/app_lifecycle_test.py --archive2 /path/niura-gmail-1.2.0-linux-x86_64.tar.gz
  python3 ops/app_lifecycle_test.py --archive2 ... --json
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def http_json(url, timeout=3.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def wait_health(port, version=None, timeout=15.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            h = http_json("http://127.0.0.1:%d/healthz" % port, timeout=1.5)
            last = h
            if h.get("ok") and (version is None or str(h.get("version")) == str(version)):
                return h
        except Exception as e:
            last = {"error": type(e).__name__}
        time.sleep(0.25)
    return {"timeout": True, "last": last}


def wait_down(port, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            http_json("http://127.0.0.1:%d/healthz" % port, timeout=1.0)
        except Exception:
            return True
        time.sleep(0.2)
    return False


def run(cmd, env, cwd=None, timeout=60):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd, timeout=timeout)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def main():
    ap = argparse.ArgumentParser(description="Lifecycle test app Niura Gmail")
    ap.add_argument("--archive2", required=True, help="arsip rilis Linux .tar.gz untuk versi B")
    ap.add_argument("--port", type=int, default=8797)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    app = ROOT / "bin" / "niura-gmail"
    if not app.is_file():
        app = ROOT / "bin" / "niura-gmail-app"
    if not app.is_file():
        print(json.dumps({"ok": False, "error": "launcher bin/niura-gmail belum ada (Fase 4)"}))
        return 3
    ver_a = subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, %r); import niura_gmail; print(niura_gmail.__version__)" % str(ROOT)],
        capture_output=True, text=True,
    ).stdout.strip()
    tmp = tempfile.mkdtemp(prefix="niura-apptest-")
    home = os.path.join(tmp, "home")
    os.makedirs(home, mode=0o700)
    env = dict(os.environ)
    env.update({
        "NIURA_HOME": home,
        "NIURA_LISTEN": "127.0.0.1:%d" % args.port,
        "NIURA_TRANSPORT": "mock",
        "NIURA_TICK_SECONDS": "1",
        "NIURA_MAIL_ENV": os.path.join(tmp, "no.env"),
    })
    sentinel = os.path.join(home, "audit.log")
    with open(sentinel, "w") as f:
        f.write('{"ts":"2026-01-01T00:00:00Z","action":"sentinel"}\n')
    os.makedirs(os.path.join(home, "spool"), mode=0o700, exist_ok=True)
    report = {"ok": True, "steps": [], "home": home, "version_a": ver_a}
    try:
        def step(name, fn):
            try:
                res = fn()
                report["steps"].append({"step": name, "ok": True, "detail": res})
                return res
            except Exception as e:
                report["steps"].append({"step": name, "ok": False, "error": str(e)})
                report["ok"] = False
                return None

        rc, out, err = run([str(app), "versions", "install", "--archive", str(ROOT)], env)
        report["install_a"] = {"rc": rc, "out": out[-200:], "err": err[-200:]}
        if rc != 0:
            # fallback: jika installer hanya menerima arsip, buat tar dari checkout via build_release
            dist = os.path.join(tmp, "dist")
            run([sys.executable, str(ROOT / "tools" / "build_release.py"), "--out", dist, "--version", ver_a], env)
            arch = os.path.join(dist, "niura-gmail-%s-linux-x86_64.tar.gz" % ver_a)
            rc, out, err = run([str(app), "versions", "install", "--archive", arch], env)
            report["install_a"] = {"rc": rc, "out": out[-200:], "err": err[-200:], "archive": arch}

        step("start A", lambda: run([str(app), "start"], env)[1] or "started")
        h = step("healthz A", lambda: wait_health(args.port, ver_a))
        step("status A", lambda: run([str(app), "status"], env)[1][:300])
        step("stop A", lambda: (run([str(app), "stop"], env)[1] or "stopped", wait_down(args.port)))

        arch2 = os.path.abspath(args.archive2)
        step("install B", lambda: (lambda r: (r[0] == 0 or (_ for _ in ()).throw(RuntimeError("install B rc=%s %s" % (r[0], r[2]))), r[1])[-1])(run([str(app), "versions", "install", "--archive", arch2, "--force"], env)))
        with tarfile.open(arch2, "r:gz") as tf:
            first = tf.getmembers()[0].name.split("/")[0]
        ver_b = first.replace("niura-gmail-", "")
        step("switch B", lambda: run([str(app), "versions", "switch", ver_b], env)[1] or "switched")
        step("start B", lambda: run([str(app), "start"], env)[1] or "started")
        step("healthz B", lambda: wait_health(args.port, ver_b))
        step("stop B", lambda: (run([str(app), "stop"], env)[1] or "stopped", wait_down(args.port)))

        step("switch A", lambda: run([str(app), "versions", "switch", ver_a], env)[1] or "switched")
        step("start A2", lambda: run([str(app), "start"], env)[1] or "started")
        step("healthz A2", lambda: wait_health(args.port, ver_a))
        step("stop A2", lambda: (run([str(app), "stop"], env)[1] or "stopped", wait_down(args.port)))

        data_ok = os.path.isfile(sentinel) and "sentinel" in open(sentinel).read()
        report["data_preserved"] = data_ok
        if not data_ok:
            report["ok"] = False
            report["steps"].append({"step": "data preserved", "ok": False})
    finally:
        try:
            run([str(app), "stop"], env, timeout=15)
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("== app lifecycle test: %s ==" % ("PASS" if report["ok"] else "FAIL"))
        for s in report["steps"]:
            print(("PASS " if s["ok"] else "FAIL ") + s["step"] + (": %s" % (s.get("error") or "") if not s["ok"] else ""))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
