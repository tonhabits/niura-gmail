#!/usr/bin/env python3
"""Smoke-test the actual release archives (not a local build).

Linux tar.gz:
  * extract into a temp dir;
  * check required runtime files exist;
  * run ``bin/niura-gmaild --version``, ``bin/niura-gmail --version`` and
    ``bin/niura-gmail-ctl --version`` from the extracted tree;
  * start the extracted daemon on an ephemeral port with an isolated
    NIURA_HOME and mock transport, verify /healthz + /v1/status, enqueue one
    event, confirm it is sent and the ZDR spool is empty, then stop it with
    SIGTERM and check the exit code and stderr;
  * API drain e2e (POST /v1/drain -> 202, clean exit 0), panel dry-run e2e
    (/panel has the Dry-run replay/cleanup buttons, POST /v1/replay and
    /v1/spool/cleanup with dry_run:true report would_replay/would_shred
    without touching queue, spool files or audit.log), and CLI drain e2e
    (bin/niura-gmail-ctl --url ... drain --wait 10 -> rc 0, JSON stopped:true,
    daemon exit 0, API drain + stopped in the log, no traceback), and CLI
    brief e2e (status/uptime --brief --fail-on-alert -> rc 0, one line with
    version, spool_encrypted=false, draining=false, alerts=none and a numeric
    last_tick_duration_s).

Windows zip:
  * inspect entries: all Python modules, launchers, docs, ops scripts and
    packaging assets must be present and non-empty.

Exit code 0 only when every check passes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List

REQUIRED_LINUX = [
    "bin/niura-gmaild",
    "bin/niura-gmail",
    "bin/niura-gmail-ctl",
    "bin/niura-gmail-desktop",
    "niura-gmail-app.pyw",
    "niura_gmail/__init__.py",
    "niura_gmail/daemon.py",
    "niura_gmail/app.py",
    "niura_gmail/desktop.py",
    "niura_gmail/spool_crypto.py",
    "docs/APP.md",
    "docs/INSIGHTS.md",
    "docs/QUALITY.md",
    "docs/assets/icon.svg",
    "docs/assets/icon-256.png",
    "docs/assets/icon-512.png",
    "docs/assets/icon.ico",
    "docs/assets/demo.gif",
    "docs/assets/demo.webm",
    "docs/assets/flow.svg",
    "docs/assets/desktop-app.png",
    "docs/assets/desktop-versions.png",
    "docs/assets/panel-alert.png",
    "docs/assets/panel.png",
    "docs/assets/status-terminal.png",
    "packaging/linux/niura-gmail.desktop",
    "ops/deploy.sh",
    "ops/desktop_smoke.py",
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
    "install.sh",
]
REQUIRED_WINDOWS = REQUIRED_LINUX + [
    "packaging/windows/install-task.ps1",
    "packaging/windows/install-shortcut.ps1",
    "niura_gmail/inbound.py",
    "niura_gmail/gmail_api.py",
]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_json(url: str, timeout: float = 2.0, body: Dict[str, Any] | None = None) -> Dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _version_cmd(root: Path, args: List[str], expected: str, checks: List[Dict[str, Any]]) -> None:
    cmd = [sys.executable] + args
    proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=20)
    out = (proc.stdout or "").strip()
    ok = proc.returncode == 0 and expected in out
    checks.append({"check": "version:" + args[0], "ok": ok, "rc": proc.returncode, "output": out[:120]})
    if not ok:
        raise SystemExit("version check failed: %s rc=%s out=%r err=%r" % (args, proc.returncode, out, (proc.stderr or "")[:200]))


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
        return subprocess.run([python, "-c", code], capture_output=True, timeout=15).returncode == 0
    except Exception:
        return False


def test_linux_tamper(root: Path, env_base: Dict[str, str], tmp: str, version: str, checks: List[Dict[str, Any]]) -> None:
    tamper_home = Path(tmp) / "tamper-home"
    tamper_home.mkdir(mode=0o700)
    key_path = Path(tmp) / "tamper.key"
    key_path.write_text("6b" * 32 + "\n", encoding="utf-8")
    key_path.chmod(0o600)
    port = _free_port()
    env = dict(env_base)
    env.update(
        {
            "NIURA_HOME": str(tamper_home),
            "NIURA_LISTEN": "127.0.0.1:%d" % port,
            "NIURA_TRANSPORT": "none",
            "NIURA_SPOOL_KEY_FILE": str(key_path),
            "NIURA_TICK_SECONDS": "30",
            "NIURA_BACKOFF_BASE": "1",
        }
    )
    base = "http://127.0.0.1:%d" % port
    log_path = Path(tmp) / "tamper-daemon.log"

    def start(transport: str) -> tuple:
        e = dict(env)
        e["NIURA_TRANSPORT"] = transport
        if transport == "mock":
            e["NIURA_TICK_SECONDS"] = "1"
        fh = open(log_path, "a", encoding="utf-8")
        pr = subprocess.Popen(
            [sys.executable, "bin/niura-gmaild"],
            cwd=str(root),
            env=e,
            stdout=fh,
            stderr=subprocess.STDOUT,
        )
        healthy = False
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if pr.poll() is not None:
                break
            try:
                h = _http_json(base + "/healthz", timeout=1.0)
                if h.get("ok") is True:
                    healthy = True
                    break
            except Exception:
                time.sleep(0.25)
        return pr, fh, healthy

    def stop(pr, fh) -> int:
        pr.send_signal(signal.SIGTERM)
        try:
            code = pr.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pr.kill()
            code = pr.wait(timeout=5)
        fh.close()
        return code

    proc, fh, up = start("none")
    detail: Dict[str, Any] = {"up": up}
    ok = False
    if up:
        markers = ["TAMPER-E2E-MARKER-%s-A" % version, "TAMPER-E2E-MARKER-%s-B" % version]
        enq_ok = True
        for i, marker in enumerate(markers):
            r = _http_json(
                base + "/v1/send",
                body={
                    "sender": "Smoke Test",
                    "kind": "summary",
                    "title": marker,
                    "context": "secret " + marker,
                    "dedupe_key": "release-smoke-tamper-%s-%d" % (version, i),
                },
            )
            enq_ok = enq_ok and bool(r.get("ok"))
        spool_dir = tamper_home / "spool"
        files: List[str] = []
        deadline = time.time() + 3.0
        while time.time() < deadline:
            files = sorted(p.name for p in spool_dir.iterdir() if p.is_file()) if spool_dir.is_dir() else []
            if len(files) == 2:
                break
            time.sleep(0.1)
        enc_files = [n for n in files if n.endswith(".enc")]
        magic_ok = bool(enc_files) and all((spool_dir / n).read_bytes().startswith(b"NIURAENC1") for n in enc_files)
        raw_clean = bool(enc_files) and all(m.encode() not in (spool_dir / n).read_bytes() for n in enc_files for m in markers)
        rc1 = stop(proc, fh)
        tampered = False
        if enc_files:
            target = spool_dir / enc_files[0]
            blob = bytearray(target.read_bytes())
            blob[-1] ^= 0xFF
            target.write_bytes(bytes(blob))
            tampered = True
        proc2, fh2, up2 = start("mock")
        drained = False
        st2: Dict[str, Any] = {}
        deadline = time.time() + 12.0
        while up2 and time.time() < deadline:
            st2 = _http_json(base + "/v1/status", timeout=1.5)
            by = st2.get("queue", {}).get("by_status", {})
            if st2.get("spool_files") == 0 and by.get("sent", 0) >= 1 and by.get("failed", 0) >= 1:
                drained = True
                break
            time.sleep(0.25)
        events = _http_json(base + "/v1/events?limit=100", timeout=2.0) if up2 else {}
        failed = [e for e in events.get("events", []) if e.get("status") == "failed"]
        sent = [e for e in events.get("events", []) if e.get("status") == "sent"]
        failed_error = failed[0].get("last_error") if failed else None
        rc2 = stop(proc2, fh2)
        audit_path = tamper_home / "audit.log"
        audit_text = audit_path.read_text(encoding="utf-8", errors="replace") if audit_path.is_file() else ""
        spool_left = sorted(p.name for p in spool_dir.iterdir()) if spool_dir.is_dir() else []
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        audit_clean = all(m not in audit_text for m in markers)
        ok = all(
            [
                up,
                enq_ok,
                len(files) == 2 and len(enc_files) == 2,
                magic_ok,
                raw_clean,
                tampered,
                up2,
                drained,
                len(failed) == 1,
                failed_error == "spool_decrypt_failed",
                len(sent) == 1,
                st2.get("spool_encrypted") is True,
                st2.get("spool_files") == 0,
                len(spool_left) == 0,
                audit_clean,
                rc1 == 0,
                rc2 == 0,
                "Traceback" not in log_text,
            ]
        )
        detail = {
            "up": up,
            "spool_files_before": len(files),
            "enc_files": len(enc_files),
            "magic_ok": magic_ok,
            "ciphertext_clean": raw_clean,
            "tampered": tampered,
            "drained": drained,
            "failed": len(failed),
            "failed_error": failed_error,
            "sent": len(sent),
            "spool_encrypted": st2.get("spool_encrypted"),
            "spool_left": spool_left,
            "audit_clean": audit_clean,
            "rc_stop": [rc1, rc2],
            "traceback": "Traceback" in log_text,
        }
    else:
        proc.kill()
        fh.close()
    checks.append({"check": "linux_encrypted_spool_tamper_e2e", "ok": ok, **detail})
    if not ok:
        raise SystemExit("encrypted spool tamper end-to-end check failed: %r" % detail)


def test_linux_api_drain_e2e(root: Path, tmp: str, env: Dict[str, str], version: str, checks: List[Dict[str, Any]]) -> None:
    drain_home = Path(tmp) / "drain-home"
    drain_home.mkdir(mode=0o700)
    drain_port = _free_port()
    drain_env = dict(env)
    drain_env.update(
        {
            "NIURA_HOME": str(drain_home),
            "NIURA_LISTEN": "127.0.0.1:%d" % drain_port,
            "NIURA_TRANSPORT": "mock",
            "NIURA_TICK_SECONDS": "1",
            "NIURA_DRAIN_SECONDS": "3",
            "NIURA_POLL_SECONDS": "60",
        }
    )
    log_path = Path(tmp) / "api-drain-daemon.log"
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "bin/niura-gmaild"],
        cwd=str(root),
        env=drain_env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    base = "http://127.0.0.1:%d" % drain_port
    detail: Dict[str, Any] = {"version": version}
    ok = False
    try:
        health: Dict[str, Any] = {}
        up = False
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                health = _http_json(base + "/healthz", timeout=1.0)
                if health.get("ok") is True:
                    up = True
                    break
            except Exception:
                time.sleep(0.2)
        detail["healthz_version"] = health.get("version")
        if not up or health.get("version") != version:
            raise RuntimeError("daemon failed health check: %r" % health)
        worker = health.get("worker") or {}
        detail["healthz_draining"] = health.get("draining")
        detail["healthz_in_flight"] = worker.get("in_flight")
        detail["healthz_last_tick_duration_s"] = worker.get("last_tick_duration_s")
        tick_deadline = time.time() + 5.0
        while worker.get("last_tick_duration_s") is None and time.time() < tick_deadline:
            time.sleep(0.2)
            health = _http_json(base + "/healthz", timeout=1.0)
            worker = health.get("worker") or {}
        detail["healthz_last_tick_duration_s"] = worker.get("last_tick_duration_s")
        req = urllib.request.Request(
            base + "/v1/drain",
            data=b"{}",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            drain_status = resp.status
            drain_body = json.loads(resp.read().decode("utf-8"))
        detail["drain_http"] = drain_status
        detail["drain_body"] = drain_body
        try:
            rc = proc.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait(timeout=5.0)
            detail["timeout"] = True
        log_fh.close()
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        detail["rc"] = rc
        detail["api_log"] = "drain requested via API, shutting down" in log_text
        detail["stopped_log"] = "niura-gmaild stopped" in log_text
        detail["traceback"] = "Traceback" in log_text
        ok = (
            drain_status == 202
            and drain_body == {"ok": True, "draining": True}
            and health.get("draining") is False
            and worker.get("in_flight") is False
            and worker.get("draining") is False
            and worker.get("last_tick_duration_s") is not None
            and rc == 0
            and detail["api_log"]
            and detail["stopped_log"]
            and not detail["traceback"]
        )
    except Exception as exc:
        detail["error"] = type(exc).__name__
        detail["message"] = str(exc)[:200]
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
        if not log_fh.closed:
            log_fh.close()
    checks.append({"check": "linux_api_drain_e2e", "ok": ok, **detail})
    if not ok:
        raise SystemExit("API drain end-to-end check failed: %r" % detail)


def test_linux_panel_dryrun_e2e(root: Path, tmp: str, env: Dict[str, str], version: str, checks: List[Dict[str, Any]]) -> None:
    home = Path(tmp) / "dryrun-home"
    home.mkdir(mode=0o700)
    port = _free_port()
    dry_env = dict(env)
    dry_env.update(
        {
            "NIURA_HOME": str(home),
            "NIURA_LISTEN": "127.0.0.1:%d" % port,
            "NIURA_TRANSPORT": "mock",
            "NIURA_TICK_SECONDS": "30",
            "NIURA_POLL_SECONDS": "60",
            "NIURA_DAILY_LIMIT": "1",
            "NIURA_BATCH_RESERVE": "0",
        }
    )
    log_path = Path(tmp) / "panel-dryrun-daemon.log"
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "bin/niura-gmaild"],
        cwd=str(root),
        env=dry_env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    base = "http://127.0.0.1:%d" % port
    detail: Dict[str, Any] = {"version": version}
    ok = False
    try:
        health: Dict[str, Any] = {}
        up = False
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                health = _http_json(base + "/healthz", timeout=1.0)
                if health.get("ok") is True:
                    up = True
                    break
            except Exception:
                time.sleep(0.2)
        if not up or health.get("version") != version:
            raise RuntimeError("daemon failed health check: %r" % health)
        first = _http_json(
            base + "/v1/send",
            body={
                "sender": "Smoke Test",
                "kind": "summary",
                "title": "Dry-run panel first",
                "context": "smoke",
                "dedupe_key": "release-smoke-dryrun-a-%s" % version,
            },
        )
        sent_deadline = time.time() + 8.0
        st_wait: Dict[str, Any] = {}
        while time.time() < sent_deadline:
            st_wait = _http_json(base + "/v1/status", timeout=2.0)
            if st_wait.get("queue", {}).get("by_status", {}).get("sent", 0) >= 1:
                break
            time.sleep(0.1)
        second = _http_json(
            base + "/v1/send",
            body={
                "sender": "Smoke Test",
                "kind": "summary",
                "title": "Dry-run panel second",
                "context": "smoke",
                "dedupe_key": "release-smoke-dryrun-b-%s" % version,
            },
        )
        event_id = second.get("id")
        detail["first_event_id"] = first.get("id")
        detail["event_id"] = event_id
        deferred_deadline = time.time() + 8.0
        st_wait = {}
        while time.time() < deferred_deadline:
            st_wait = _http_json(base + "/v1/status", timeout=2.0)
            if st_wait.get("queue", {}).get("by_status", {}).get("deferred", 0) >= 1:
                break
            time.sleep(0.1)
        detail["wait_queue"] = st_wait.get("queue", {}).get("by_status")
        orphan = home / "spool" / "orphan-dryrun.bin"
        orphan_bytes = b"orphan-dryrun-payload"
        orphan.write_bytes(orphan_bytes)
        audit_path = home / "audit.log"

        def _audit_hash() -> str | None:
            if not audit_path.is_file():
                return None
            return hashlib.sha256(audit_path.read_bytes()).hexdigest()

        audit_before = _audit_hash()
        with urllib.request.urlopen(base + "/panel", timeout=3.0) as resp:
            panel_code = resp.status
            panel_text = resp.read().decode("utf-8", errors="replace")
        tokens = [
            'id="dryRunOut"',
            "function dryRunText(label, r)",
            "async function dryRun(path, body, label)",
            "Dry-run replay",
            "Dry-run cleanup",
            "Object.assign({dry_run: true}",
            "would_replay",
            "would_shred",
            "no changes made",
        ]
        missing = [t for t in tokens if t not in panel_text]
        detail["panel_code"] = panel_code
        detail["panel_missing_tokens"] = missing
        st_before = _http_json(base + "/v1/status", timeout=2.0)
        replay = _http_json(base + "/v1/replay", body={"statuses": ["failed", "deferred"], "dry_run": True})
        cleanup = _http_json(base + "/v1/spool/cleanup", body={"dry_run": True, "grace_seconds": 0})
        st_after = _http_json(base + "/v1/status", timeout=2.0)
        audit_after = _audit_hash()
        detail["replay"] = replay
        detail["cleanup"] = cleanup
        detail["audit_unchanged"] = audit_before is not None and audit_before == audit_after
        detail["orphan_kept"] = orphan.is_file() and orphan.read_bytes() == orphan_bytes
        detail["queue_unchanged"] = st_before.get("queue", {}).get("by_status") == st_after.get("queue", {}).get("by_status")
        detail["spool_files_unchanged"] = st_before.get("spool_files") == st_after.get("spool_files")
        ok = (
            panel_code == 200
            and not missing
            and replay.get("ok") is True
            and replay.get("dry_run") is True
            and replay.get("would_replay") == [event_id]
            and replay.get("replayed") == []
            and cleanup.get("ok") is True
            and cleanup.get("dry_run") is True
            and cleanup.get("would_shred") == 1
            and cleanup.get("would_free_bytes") == len(orphan_bytes)
            and cleanup.get("orphaned_removed") == 0
            and detail["audit_unchanged"]
            and detail["orphan_kept"]
            and detail["queue_unchanged"]
            and detail["spool_files_unchanged"]
            and st_before.get("queue", {}).get("by_status", {}).get("deferred") == 1
            and st_before.get("queue", {}).get("by_status", {}).get("sent") == 1
        )
    except Exception as exc:
        detail["error"] = type(exc).__name__
        detail["message"] = str(exc)[:200]
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if not log_fh.closed:
            log_fh.close()
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
        detail["traceback"] = "Traceback" in log_text
        detail["rc"] = proc.returncode
        if detail["traceback"]:
            ok = False
    checks.append({"check": "linux_panel_dryrun_e2e", "ok": ok, **detail})
    if not ok:
        raise SystemExit("panel dry-run end-to-end check failed: %r" % detail)


def test_linux_cli_drain_e2e(root: Path, tmp: str, env: Dict[str, str], version: str, checks: List[Dict[str, Any]]) -> None:
    home = Path(tmp) / "cli-drain-home"
    home.mkdir(mode=0o700)
    port = _free_port()
    cli_env = dict(env)
    cli_env.update(
        {
            "NIURA_HOME": str(home),
            "NIURA_LISTEN": "127.0.0.1:%d" % port,
            "NIURA_TRANSPORT": "mock",
            "NIURA_TICK_SECONDS": "1",
            "NIURA_DRAIN_SECONDS": "3",
            "NIURA_POLL_SECONDS": "60",
        }
    )
    log_path = Path(tmp) / "cli-drain-daemon.log"
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "bin/niura-gmaild"],
        cwd=str(root),
        env=cli_env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    base = "http://127.0.0.1:%d" % port
    detail: Dict[str, Any] = {"version": version}
    ok = False
    try:
        health: Dict[str, Any] = {}
        up = False
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                health = _http_json(base + "/healthz", timeout=1.0)
                if health.get("ok") is True:
                    up = True
                    break
            except Exception:
                time.sleep(0.2)
        if not up or health.get("version") != version:
            raise RuntimeError("daemon failed health check: %r" % health)
        cli = subprocess.run(
            [sys.executable, "bin/niura-gmail-ctl", "--url", base, "drain", "--wait", "10", "--interval", "0.1"],
            cwd=str(root),
            env=cli_env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        detail["ctl_rc"] = cli.returncode
        try:
            payload = json.loads((cli.stdout or "").strip()) if (cli.stdout or "").strip() else {}
        except Exception:
            payload = {"raw": (cli.stdout or "")[-200:]}
        detail["ctl_payload"] = payload
        detail["ctl_stderr"] = (cli.stderr or "")[-200:]
        try:
            rc = proc.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait(timeout=5.0)
            detail["timeout"] = True
        log_fh.close()
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        detail["rc"] = rc
        detail["api_log"] = "drain requested via API, shutting down" in log_text
        detail["stopped_log"] = "niura-gmaild stopped" in log_text
        detail["traceback"] = "Traceback" in log_text
        ok = (
            cli.returncode == 0
            and payload.get("ok") is True
            and payload.get("draining") is True
            and payload.get("stopped") is True
            and isinstance(payload.get("waited_s"), (int, float))
            and payload.get("waited_s") >= 0.0
            and rc == 0
            and detail["api_log"]
            and detail["stopped_log"]
            and not detail["traceback"]
        )
    except Exception as exc:
        detail["error"] = type(exc).__name__
        detail["message"] = str(exc)[:200]
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
        if not log_fh.closed:
            log_fh.close()
    checks.append({"check": "linux_cli_drain_e2e", "ok": ok, **detail})
    if not ok:
        raise SystemExit("CLI drain end-to-end check failed: %r" % detail)


def test_linux_cli_brief_e2e(root: Path, tmp: str, env: Dict[str, str], version: str, checks: List[Dict[str, Any]]) -> None:
    home = Path(tmp) / "cli-brief-home"
    home.mkdir(mode=0o700)
    port = _free_port()
    cli_env = dict(env)
    cli_env.update(
        {
            "NIURA_HOME": str(home),
            "NIURA_LISTEN": "127.0.0.1:%d" % port,
            "NIURA_TRANSPORT": "mock",
            "NIURA_TICK_SECONDS": "1",
            "NIURA_DRAIN_SECONDS": "3",
            "NIURA_POLL_SECONDS": "60",
        }
    )
    log_path = Path(tmp) / "cli-brief-daemon.log"
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "bin/niura-gmaild"],
        cwd=str(root),
        env=cli_env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    base = "http://127.0.0.1:%d" % port
    detail: Dict[str, Any] = {"version": version}
    ok = False
    try:
        health: Dict[str, Any] = {}
        up = False
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                health = _http_json(base + "/healthz", timeout=1.0)
                if health.get("ok") is True:
                    up = True
                    break
            except Exception:
                time.sleep(0.2)
        if not up or health.get("version") != version:
            raise RuntimeError("daemon failed health check: %r" % health)
        tick_deadline = time.time() + 6.0
        while time.time() < tick_deadline:
            health = _http_json(base + "/healthz", timeout=1.0)
            if ((health.get("worker") or {}).get("last_tick_duration_s")) is not None:
                break
            time.sleep(0.2)
        detail["last_tick_duration_s"] = (health.get("worker") or {}).get("last_tick_duration_s")
        briefs: Dict[str, Dict[str, Any]] = {}
        for name in ("status", "uptime"):
            cli = subprocess.run(
                [sys.executable, "bin/niura-gmail-ctl", "--url", base, name, "--brief", "--fail-on-alert"],
                cwd=str(root),
                env=cli_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            line = (cli.stdout or "").strip()
            briefs[name] = {
                "rc": cli.returncode,
                "line": line,
                "stderr": (cli.stderr or "")[-200:],
                "single_line": "\n" not in line,
            }
        detail["briefs"] = briefs
        proc.send_signal(signal.SIGTERM)
        try:
            rc = proc.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait(timeout=5.0)
            detail["timeout"] = True
        log_fh.close()
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        detail["rc"] = rc
        detail["traceback"] = "Traceback" in log_text

        def _brief_ok(name: str) -> bool:
            b = briefs.get(name) or {}
            line = b.get("line") or ""
            parts = line.split()
            return (
                b.get("rc") == 0
                and b.get("single_line") is True
                and ("version=%s" % version) in parts
                and "spool_encrypted=false" in parts
                and "draining=false" in parts
                and "alerts=none" in parts
                and any(p.startswith("last_tick_duration_s=") and p != "last_tick_duration_s=-" for p in parts)
            )

        detail["status_ok"] = _brief_ok("status")
        detail["uptime_ok"] = _brief_ok("uptime")
        ok = (
            detail["last_tick_duration_s"] is not None
            and detail["status_ok"]
            and detail["uptime_ok"]
            and rc == 0
            and not detail["traceback"]
        )
    except Exception as exc:
        detail["error"] = type(exc).__name__
        detail["message"] = str(exc)[:200]
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
        if not log_fh.closed:
            log_fh.close()
    checks.append({"check": "linux_cli_brief_e2e", "ok": ok, **detail})
    if not ok:
        raise SystemExit("CLI brief end-to-end check failed: %r" % detail)


def test_linux(archive: Path, version: str, checks: List[Dict[str, Any]], require_gui: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="niura-smoke-") as tmp:
        root = Path(tmp) / "app"
        root.mkdir()
        with tarfile.open(archive, "r:gz") as tf:
            members = tf.getmembers()
            tops = {m.name.split("/", 1)[0] for m in members if m.name.strip("./")}
            strip = len(tops) == 1 and all("/" in m.name for m in members if m.isfile())
            for member in members:
                name = member.name.lstrip("./")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise SystemExit("unsafe archive member: %s" % member.name)
                if strip:
                    member.name = name.split("/", 1)[1] if "/" in name else ""
                    if not member.name:
                        continue
                tf.extract(member, root, filter="data")
        missing = [p for p in REQUIRED_LINUX if not (root / p).is_file()]
        checks.append({"check": "linux_entries", "ok": not missing, "missing": missing})
        if missing:
            raise SystemExit("linux archive missing files: %s" % missing)
        _version_cmd(root, ["bin/niura-gmaild", "--version"], version, checks)
        _version_cmd(root, ["bin/niura-gmail", "--version"], version, checks)
        _version_cmd(root, ["bin/niura-gmail-ctl", "--version"], version, checks)

        port = _free_port()
        home = Path(tmp) / "home"
        env = dict(os.environ)
        env.update(
            {
                "NIURA_HOME": str(home),
                "NIURA_LISTEN": "127.0.0.1:%d" % port,
                "NIURA_TRANSPORT": "mock",
                "NIURA_TICK_SECONDS": "1",
                "NIURA_OAUTH_TOKEN": str(Path(tmp) / "absent-token.json"),
                "NIURA_MAIL_ENV": str(Path(tmp) / "absent-mail.env"),
                "PYTHONUNBUFFERED": "1",
            }
        )
        log_path = Path(tmp) / "daemon.log"
        log_fh = open(log_path, "w", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "bin/niura-gmaild"],
            cwd=str(root),
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )
        base = "http://127.0.0.1:%d" % port
        up = False
        health: Dict[str, Any] = {}
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                health = _http_json(base + "/healthz", timeout=1.0)
                if health.get("ok") is True or health.get("status") == "up":
                    up = True
                    break
            except Exception:
                time.sleep(0.25)
        checks.append(
            {
                "check": "linux_daemon_health",
                "ok": bool(up) and health.get("version") == version,
                "version": health.get("version"),
                "rc": proc.poll(),
            }
        )
        if not up or health.get("version") != version:
            log_fh.close()
            if proc.poll() is None:
                proc.kill()
            raise SystemExit("extracted daemon failed health check: %r log=%s" % (health, log_path.read_text()[-400:]))
        try:
            with urllib.request.urlopen(base + "/panel", timeout=2.0) as resp:
                panel_body = resp.read()
                panel_code = resp.status
            with urllib.request.urlopen(base + "/favicon.ico", timeout=2.0) as resp:
                fav_body = resp.read()
                fav_code = resp.status
                fav_type = resp.headers.get("Content-Type", "")
            panel_icon_ok = (
                panel_code == 200
                and b"/assets/icon-256.png" in panel_body
                and b'rel="icon"' in panel_body
                and fav_code == 200
                and fav_type.startswith("image/")
                and len(fav_body) > 100
            )
            checks.append({"check": "linux_panel_icon", "ok": panel_icon_ok, "panel_code": panel_code, "favicon_code": fav_code, "favicon_type": fav_type})
            if not panel_icon_ok:
                raise SystemExit("panel/favicon icon check failed")
        except SystemExit:
            raise
        except Exception as exc:
            checks.append({"check": "linux_panel_icon", "ok": False, "error": type(exc).__name__})
            raise SystemExit("panel/favicon icon check failed: %s" % type(exc).__name__)

        enq = _http_json(
            base + "/v1/send",
            body={
                "sender": "Smoke Test",
                "kind": "summary",
                "title": "Release smoke",
                "context": "smoke",
                "dedupe_key": "release-smoke-%s" % version,
            },
        )
        sent = False
        status: Dict[str, Any] = {}
        deadline = time.time() + 10.0
        while time.time() < deadline:
            status = _http_json(base + "/v1/status", timeout=1.5)
            if status.get("queue", {}).get("by_status", {}).get("sent", 0) >= 1 and status.get("spool_files") == 0:
                sent = True
                break
            time.sleep(0.25)
        if not sent and status.get("queue", {}).get("by_status", {}).get("sent", 0) >= 1:
            sent = True
        checks.append(
            {
                "check": "linux_daemon_send",
                "ok": bool(enq.get("ok")) and sent and status.get("spool_files") == 0,
                "event": enq.get("id"),
                "sent": status.get("queue", {}).get("by_status", {}).get("sent"),
                "spool_files": status.get("spool_files"),
                "transport": status.get("transport"),
            }
        )
        if not sent or status.get("spool_files") != 0:
            raise SystemExit("extracted daemon send check failed: %r" % status)

        proc.send_signal(signal.SIGTERM)
        try:
            rc = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait(timeout=5)
        log_fh.close()
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        ok_stop = rc == 0 and "Traceback" not in log_text
        checks.append({"check": "linux_daemon_stop", "ok": ok_stop, "rc": rc, "traceback": "Traceback" in log_text})
        if not ok_stop:
            raise SystemExit("extracted daemon stop failed rc=%s log=%s" % (rc, log_text[-400:]))

        test_linux_api_drain_e2e(root, tmp, env, version, checks)
        test_linux_panel_dryrun_e2e(root, tmp, env, version, checks)
        test_linux_cli_drain_e2e(root, tmp, env, version, checks)
        test_linux_cli_brief_e2e(root, tmp, env, version, checks)

        enc_home = Path(tmp) / "enc-home"
        enc_home.mkdir(mode=0o700)
        key_path = Path(tmp) / "spool.key"
        key_path.write_text("5a" * 32 + "\n", encoding="utf-8")
        key_path.chmod(0o600)
        enc_port = _free_port()
        enc_env = dict(env)
        enc_env.update(
            {
                "NIURA_HOME": str(enc_home),
                "NIURA_LISTEN": "127.0.0.1:%d" % enc_port,
                "NIURA_TRANSPORT": "none",
                "NIURA_SPOOL_KEY_FILE": str(key_path),
                "NIURA_TICK_SECONDS": "30",
                "NIURA_BACKOFF_BASE": "1",
            }
        )
        marker = "ENCRYPTED-SPOOL-MARKER-%s" % version
        enc_log_path = Path(tmp) / "enc-daemon.log"
        enc_base = "http://127.0.0.1:%d" % enc_port
        enc_detail: Dict[str, Any] = {}
        enc_ok = False

        def enc_start(transport: str) -> tuple:
            e = dict(enc_env)
            e["NIURA_TRANSPORT"] = transport
            if transport == "mock":
                e["NIURA_TICK_SECONDS"] = "1"
            fh = open(enc_log_path, "a", encoding="utf-8")
            pr = subprocess.Popen(
                [sys.executable, "bin/niura-gmaild"],
                cwd=str(root),
                env=e,
                stdout=fh,
                stderr=subprocess.STDOUT,
            )
            healthy = False
            deadline = time.time() + 12.0
            while time.time() < deadline:
                if pr.poll() is not None:
                    break
                try:
                    h = _http_json(enc_base + "/healthz", timeout=1.0)
                    if h.get("ok") is True:
                        healthy = True
                        break
                except Exception:
                    time.sleep(0.25)
            return pr, fh, healthy

        def enc_stop(pr, fh) -> int:
            pr.send_signal(signal.SIGTERM)
            try:
                code = pr.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pr.kill()
                code = pr.wait(timeout=5)
            fh.close()
            return code

        enc_proc, enc_fh, enc_up = enc_start("none")
        enc_detail["up"] = enc_up
        if enc_up:
            enq = _http_json(
                enc_base + "/v1/send",
                body={
                    "sender": "Smoke Test",
                    "kind": "summary",
                    "title": marker,
                    "context": "secret " + marker,
                    "dedupe_key": "release-smoke-enc-%s" % version,
                },
            )
            st = _http_json(enc_base + "/v1/status", timeout=1.5)
            info = _http_json(enc_base + "/v1/info", timeout=1.5)
            spool_info = _http_json(enc_base + "/v1/spool", timeout=1.5)
            spool_dir = enc_home / "spool"
            files = sorted(p.name for p in spool_dir.iterdir() if p.is_file()) if spool_dir.is_dir() else []
            enc_files = [n for n in files if n.endswith(".enc")]
            blob = (spool_dir / enc_files[0]).read_bytes() if len(enc_files) == 1 else b""
            magic_ok = blob.startswith(b"NIURAENC1")
            cipher_clean = bool(blob) and marker.encode() not in blob and b'"title"' not in blob
            doctor = subprocess.run(
                [sys.executable, "bin/niura-gmail-ctl", "--home", str(enc_home), "doctor", "--json"],
                cwd=str(root),
                env=enc_env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            try:
                doc = json.loads(doctor.stdout)
            except Exception:
                doc = {}
            doc_enc = {c["name"]: c for c in doc.get("checks", [])}.get("spool_encryption", {})
            rc1 = enc_stop(enc_proc, enc_fh)
            enc_proc2, enc_fh2, up2 = enc_start("mock")
            sent2 = False
            st2: Dict[str, Any] = {}
            deadline = time.time() + 12.0
            while up2 and time.time() < deadline:
                st2 = _http_json(enc_base + "/v1/status", timeout=1.5)
                if st2.get("queue", {}).get("by_status", {}).get("sent", 0) >= 1 and st2.get("spool_files") == 0:
                    sent2 = True
                    break
                time.sleep(0.25)
            rc2 = enc_stop(enc_proc2, enc_fh2)
            log_text2 = enc_log_path.read_text(encoding="utf-8", errors="replace")
            audit_path = enc_home / "audit.log"
            audit_text = audit_path.read_text(encoding="utf-8", errors="replace") if audit_path.is_file() else ""
            spool_left = sorted(p.name for p in spool_dir.iterdir()) if spool_dir.is_dir() else []
            enc_ok = all(
                [
                    bool(enq.get("ok")),
                    st.get("spool_encrypted") is True,
                    info.get("spool_encrypted") is True,
                    spool_info.get("encrypted") is True,
                    len(enc_files) == 1 and len(files) == 1,
                    magic_ok,
                    cipher_clean,
                    doc_enc.get("status") == "ok" and "enabled" in str(doc_enc.get("detail", "")),
                    rc1 == 0,
                    up2,
                    sent2,
                    st2.get("spool_encrypted") is True,
                    st2.get("spool_files") == 0,
                    len(spool_left) == 0,
                    marker not in audit_text,
                    rc2 == 0 and "Traceback" not in log_text2,
                ]
            )
            enc_detail = {
                "spool_encrypted": st.get("spool_encrypted"),
                "spool_files": len(files),
                "enc_file": enc_files[0] if enc_files else None,
                "magic_ok": magic_ok,
                "ciphertext_clean": cipher_clean,
                "doctor_spool_encryption": doc_enc.get("status"),
                "sent_after_restart": st2.get("queue", {}).get("by_status", {}).get("sent"),
                "spool_left": spool_left,
                "audit_clean": marker not in audit_text,
                "rc_stop": [rc1, rc2],
            }
        else:
            enc_proc.kill()
            enc_fh.close()
        checks.append({"check": "linux_encrypted_spool_e2e", "ok": enc_ok, **enc_detail})
        if not enc_ok:
            raise SystemExit("encrypted spool end-to-end check failed: %r" % enc_detail)

        test_linux_tamper(root, env, tmp, version, checks)

        gui_python = None
        for candidate in ("/usr/bin/python3", sys.executable):
            if candidate and _python_has_webkit(candidate):
                gui_python = candidate
                break
        if shutil.which("xvfb-run") and gui_python:
            smoke = subprocess.run(
                [sys.executable, str(root / "ops" / "desktop_smoke.py"), "--root", str(root), "--python", gui_python],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=90,
            )
            out = (smoke.stdout or "").strip().splitlines()
            desktop_ok = smoke.returncode == 0
            checks.append({"check": "linux_desktop_gui_smoke", "ok": desktop_ok, "summary": out[-1][:400] if out else ""})
            if not desktop_ok:
                raise SystemExit("desktop GUI smoke failed: %s %s" % (" | ".join(out[-8:]), (smoke.stderr or "")[-400:]))
        else:
            reason = "xvfb-run missing" if not shutil.which("xvfb-run") else "no python with Gtk3 + WebKit2"
            checks.append({"check": "linux_desktop_gui_smoke", "ok": not require_gui, "skipped": True, "reason": reason})
            if require_gui:
                raise SystemExit("desktop GUI smoke required but unavailable: %s" % reason)


def test_windows(archive: Path, version: str, checks: List[Dict[str, Any]]) -> None:
    with zipfile.ZipFile(archive) as zf:
        raw_names = zf.namelist()
        tops = {n.split("/", 1)[0] for n in raw_names if n.strip("/")}
        strip = len(tops) == 1 and all("/" in n for n in raw_names if not n.endswith("/"))
        prefix = (next(iter(tops)) + "/") if strip else ""
        names = {n[len(prefix):] if prefix and n.startswith(prefix) else n for n in raw_names}
        missing = [p for p in REQUIRED_WINDOWS if p not in names]
        empty = [p for p in REQUIRED_WINDOWS if p in names and zf.getinfo(prefix + p).file_size == 0]
        checks.append({"check": "windows_entries", "ok": not missing and not empty, "missing": missing, "empty": empty})
        if missing or empty:
            raise SystemExit("windows archive incomplete: missing=%s empty=%s" % (missing, empty))
        init = zf.read(prefix + "niura_gmail/__init__.py").decode("utf-8")
        has_version = ('__version__ = "%s"' % version) in init
        checks.append({"check": "windows_version", "ok": has_version, "expected": version})
        if not has_version:
            raise SystemExit("windows archive version mismatch")
        shortcut = zf.read(prefix + "packaging/windows/install-shortcut.ps1").decode("utf-8", errors="replace")
        pyw = zf.read(prefix + "niura-gmail-app.pyw").decode("utf-8", errors="replace")
        ico = zf.read(prefix + "docs/assets/icon.ico")
        shortcut_tokens = ["niura-gmail-app.pyw", "icon.ico", "WScript.Shell", "pythonw", "pyw.exe", "-Remove", "IconLocation", ".lnk"]
        missing_tokens = [t for t in shortcut_tokens if t not in shortcut]
        ico_ok = len(ico) > 1000 and ico[:4] == b"\x00\x00\x01\x00"
        pyw_ok = "niura_gmail.desktop" in pyw and "pythonw" in pyw
        shortcut_ok = not missing_tokens and ico_ok and pyw_ok
        checks.append(
            {
                "check": "windows_shortcut_script",
                "ok": shortcut_ok,
                "missing_tokens": missing_tokens,
                "ico_bytes": len(ico),
                "ico_magic_ok": ico_ok,
                "pyw_ok": pyw_ok,
            }
        )
        if not shortcut_ok:
            raise SystemExit("windows shortcut packaging check failed: %r" % {"missing_tokens": missing_tokens, "ico_ok": ico_ok, "pyw_ok": pyw_ok})


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Smoke-test release archives")
    ap.add_argument("--linux-archive", required=True)
    ap.add_argument("--windows-archive", required=True)
    ap.add_argument("--version", default="")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--require-desktop-gui", action="store_true")
    args = ap.parse_args(argv)
    linux = Path(args.linux_archive)
    windows = Path(args.windows_archive)
    version = args.version.strip()
    if not version:
        name = linux.name
        if name.startswith("niura-gmail-") and "-linux-" in name:
            version = name[len("niura-gmail-"):name.index("-linux-")]
    checks: List[Dict[str, Any]] = []
    try:
        test_linux(linux, version, checks, require_gui=args.require_desktop_gui)
        test_windows(windows, version, checks)
    except SystemExit as exc:
        report = {"ok": False, "version": version, "checks": checks, "error": str(exc)}
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else "FAIL %s" % exc)
        return 1
    report = {"ok": True, "version": version, "checks": checks}
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        for c in checks:
            print("[%s] %s" % ("PASS" if c.get("ok") else "FAIL", c.get("check")))
        print("release smoke: PASS (v%s)" % version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
