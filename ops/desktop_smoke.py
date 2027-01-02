#!/usr/bin/env python3
"""Smoke-test the real desktop app under Xvfb.

Starts ``bin/niura-gmail-desktop`` from a release tree (or repo) with an
isolated NIURA_HOME and mock transport, waits for the native GTK/WebKit2
window to load the local panel, verifies the daemon + panel + favicon respond,
keeps the process alive for at least ``--hold`` seconds (default 8), then
cleans up. Exit 0 only when every check passes.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DEFAULT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http(url: str, timeout: float = 2.0) -> tuple[int, bytes, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return int(resp.status), resp.read(), resp.headers.get("Content-Type", "")
    except Exception:
        return 0, b"", ""


def _python_has_webkit(python: str) -> bool:
    code = (
        "import gi\n"
        "gi.require_version('Gtk','3.0')\n"
        "for v in ('4.1','4.0'):\n"
        "    try:\n"
        "        gi.require_version('WebKit2', v)\n"
        "        from gi.repository import WebKit2\n"
        "        break\n"
        "    except Exception:\n"
        "        continue\n"
        "else:\n"
        "    raise SystemExit(1)\n"
    )
    try:
        proc = subprocess.run([python, "-c", code], capture_output=True, timeout=15)
        return proc.returncode == 0
    except Exception:
        return False


def find_gui_python(explicit: Optional[str] = None) -> Optional[str]:
    candidates: List[str] = []
    if explicit:
        candidates.append(explicit)
    for candidate in ("/usr/bin/python3", sys.executable, "python3"):
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    for candidate in candidates:
        if _python_has_webkit(candidate):
            return candidate
    return None


def _tail(path: Path, limit: int = 1600) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return ""


def _stop_process_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass
        try:
            proc.wait(timeout=3)
        except Exception:
            pass


def run(root: Path, python: str, hold: float, timeout: float, verbose: bool = True) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    if not (root / "bin" / "niura-gmail-desktop").is_file():
        raise SystemExit("desktop launcher missing: %s" % (root / "bin" / "niura-gmail-desktop"))
    port = _free_port()
    tmp = Path(tempfile.mkdtemp(prefix="niura-desktop-smoke-"))
    home = tmp / "home"
    home.mkdir()
    log_path = tmp / "desktop-run.log"
    env = dict(os.environ)
    env.update(
        {
            "NIURA_HOME": str(home),
            "NIURA_LISTEN": "127.0.0.1:%d" % port,
            "NIURA_TRANSPORT": "mock",
            "NIURA_TICK_SECONDS": "1",
            "NIURA_OAUTH_TOKEN": str(tmp / "absent-token.json"),
            "NIURA_MAIL_ENV": str(tmp / "absent-mail.env"),
            "WEBKIT_DISABLE_COMPOSITING_MODE": "1",
            "PYTHONUNBUFFERED": "1",
        }
    )
    cmd = [
        "xvfb-run",
        "-a",
        python,
        str(root / "bin" / "niura-gmail-desktop"),
        "--home",
        str(home),
    ]
    started = time.time()
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, cwd=str(root), env=env, stdout=log_fh, stderr=subprocess.STDOUT, start_new_session=True)
    base = "http://127.0.0.1:%d" % port
    desktop_log = home / "logs" / "desktop.log"
    loaded = False
    health_ok = False
    panel_ok = False
    icon_ok = False
    favicon_ok = False
    version = ""
    try:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            if not loaded:
                text = _tail(desktop_log, 4000)
                if ("panel loaded:" in text or "panel load committed:" in text) and "icon=None" not in text:
                    loaded = True
            code, body, _ctype = _http(base + "/healthz", timeout=1.0)
            if code == 200:
                try:
                    payload = json.loads(body.decode("utf-8"))
                except Exception:
                    payload = {}
                if payload.get("ok") is True:
                    health_ok = True
                    version = str(payload.get("version") or "")
            code_p, body_p, _ = _http(base + "/panel", timeout=1.0)
            if code_p == 200 and b"/assets/icon-256.png" in body_p and b'rel="icon"' in body_p:
                panel_ok = True
            code_f, body_f, ctype_f = _http(base + "/favicon.ico", timeout=1.0)
            if code_f == 200 and ctype_f.startswith("image/") and len(body_f) > 100:
                favicon_ok = True
            if loaded and health_ok and panel_ok and favicon_ok:
                break
            time.sleep(0.25)
        while time.time() - started < hold and proc.poll() is None:
            time.sleep(0.2)
        alive = proc.poll() is None
        desktop_text = _tail(desktop_log, 4000)
        icon_ok = loaded and "icon=None" not in desktop_text
        checks = [
            {"check": "desktop_process_alive", "ok": bool(alive and (time.time() - started) >= hold), "elapsed_s": round(time.time() - started, 2)},
            {"check": "desktop_daemon_health", "ok": health_ok, "version": version},
            {"check": "desktop_panel_loaded", "ok": loaded},
            {"check": "desktop_panel_http", "ok": panel_ok},
            {"check": "desktop_favicon", "ok": favicon_ok},
            {"check": "desktop_icon_embedded", "ok": icon_ok},
        ]
        failed = [c for c in checks if not c["ok"]]
        result = {"ok": not failed, "checks": checks, "desktop_log": desktop_text[-1200:], "run_log": _tail(log_path)}
        if verbose:
            for c in checks:
                print(("PASS " if c["ok"] else "FAIL ") + c["check"])
            if failed:
                print("desktop.log tail:\n" + result["desktop_log"])
                print("run log tail:\n" + result["run_log"])
        return result
    finally:
        _stop_process_group(proc)
        try:
            log_fh.close()
        except Exception:
            pass
        try:
            subprocess.run(
                [python, str(root / "bin" / "niura-gmail"), "--home", str(home), "stop", "--wait", "4"],
                cwd=str(root),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        except Exception:
            pass
        try:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test the Niura Gmail desktop app under Xvfb")
    parser.add_argument("--root", default=str(ROOT_DEFAULT))
    parser.add_argument("--python", default=None, help="Python interpreter with Gtk3 + WebKit2 GI bindings")
    parser.add_argument("--hold", type=float, default=8.0)
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args(argv)
    if not (Path("/usr/bin/xvfb-run").is_file() or __import__("shutil").which("xvfb-run")):
        print("FAIL xvfb-run not available")
        return 1
    python = find_gui_python(args.python)
    if not python:
        print("FAIL no Python interpreter with Gtk3 + WebKit2 GI bindings")
        return 1
    result = run(Path(args.root).resolve(), python, args.hold, args.timeout)
    print(json.dumps({"ok": result["ok"], "checks": result["checks"]}, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
