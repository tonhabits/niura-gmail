"""niura-gmail-ctl: CLI for enqueue, status, flush, quota, replay, doctor."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .audit import AuditLog
from .config import Config, env_for_profile
from .db import Database, meta_get, meta_set
from .service import NiuraService, ValidationError
from .spool import Spool
from .transport import load_transport


def _connect_host(host: str) -> str:
    if host in ("0.0.0.0", "::", ""):
        return "127.0.0.1"
    return host


def _base_url(config: Config, url_override: Optional[str]) -> str:
    if url_override:
        return url_override.rstrip("/")
    env_url = os.environ.get("NIURA_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    return "http://%s:%d" % (_connect_host(config.host), config.port)


def _http_request(
    config: Config,
    base_url: str,
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 90.0,
) -> Tuple[int, Dict[str, Any]]:
    url = base_url + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if config.api_token:
        headers["Authorization"] = "Bearer " + config.api_token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            code = resp.status
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = {"ok": False, "error": "http_%d" % exc.code, "message": body[:200]}
        return exc.code, parsed
    try:
        parsed = json.loads(body)
    except ValueError:
        return code, {"ok": True, "raw": body}
    if not isinstance(parsed, dict):
        return code, {"ok": True, "result": parsed}
    return code, parsed


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _read_text_arg(path_or_inline: Optional[str], body: Optional[str] = None) -> str:
    if body:
        return body
    if not path_or_inline:
        return ""
    if path_or_inline == "-":
        return sys.stdin.read()
    return Path(path_or_inline).read_text(encoding="utf-8")


def build_payload_from_args(args: argparse.Namespace) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "sender": args.sender,
        "kind": args.kind,
        "title": args.title or "",
    }
    if args.subject:
        payload["subject"] = args.subject
    context = _read_text_arg(args.body_file, args.body)
    if context:
        payload["context"] = context
    if args.options_json:
        try:
            payload["options"] = json.loads(Path(args.options_json).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValidationError("cannot read options-json: %s" % type(exc).__name__)
    elif args.options_file:
        options: List[str] = []
        for line in Path(args.options_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                options.append(re.sub(r"^\d+\.\s*", "", line))
        payload["options"] = options
    if args.recommendation:
        payload["recommendation"] = args.recommendation
    if args.extra_file:
        payload["extra"] = Path(args.extra_file).read_text(encoding="utf-8")
    if args.priority is not None:
        payload["priority"] = args.priority
    if args.dedupe_key:
        payload["dedupe_key"] = args.dedupe_key
    if getattr(args, "thread_key", None):
        payload["thread_key"] = args.thread_key
    if getattr(args, "draft", False):
        payload["draft"] = True
    return payload


def _event_state_direct(service: NiuraService, event_id: str) -> Dict[str, Any]:
    with service.db.connect() as conn:
        row = conn.execute(
            "SELECT status, attempts, last_error FROM events WHERE id = ?", (event_id,)
        ).fetchone()
    if row is None:
        return {"status": "unknown", "attempts": 0, "last_error": None}
    return {"status": row["status"], "attempts": int(row["attempts"]), "last_error": row["last_error"]}


def cmd_enqueue(args: argparse.Namespace, config: Config, base_url: str) -> int:
    try:
        payload = build_payload_from_args(args)
    except (OSError, ValidationError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    wait = bool(getattr(args, "wait", False))
    timeout = max(0.0, float(getattr(args, "timeout", 60.0)))
    interval = max(0.01, float(getattr(args, "interval", 2.0)))
    if args.direct:
        service = NiuraService(config)
        try:
            result = service.enqueue(payload)
        except ValidationError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        if not wait:
            _print_json({"ok": True, **result})
            return 0
        event_id = result["id"]
        deadline = time.monotonic() + timeout
        state: Dict[str, Any] = {}
        pending = 0
        while True:
            service.process_once()
            state = _event_state_direct(service, event_id)
            pending = int(service.status()["queue"]["pending"])
            if state["status"] in ("sent", "failed") or time.monotonic() >= deadline:
                break
            time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
        timed_out = state["status"] not in ("sent", "failed")
        _print_json(
            {
                "ok": True,
                "waited": True,
                "event_id": event_id,
                "status": state["status"],
                "attempts": state["attempts"],
                "last_error": state["last_error"],
                "pending": pending,
                "timed_out": timed_out,
                "enqueue": result,
            }
        )
        return _wait_exit_code(args, timed_out, state["status"] == "failed")
    code, result = _http_request(config, base_url, "POST", "/v1/send", payload)
    if not wait or code >= 400:
        _print_json(result)
        return 0 if code < 400 else 1
    event_id = result.get("id", "")
    _code_f, _flush_result = _http_request(config, base_url, "POST", "/v1/flush", {}, timeout=120.0)
    deadline = time.monotonic() + timeout
    state = {"status": "unknown", "attempts": 0, "last_error": None}
    pending = 0
    while True:
        code_s, status = _http_request(config, base_url, "GET", "/v1/status", timeout=10.0)
        if code_s < 400:
            pending = int(status.get("queue", {}).get("pending", 0))
        code_e, events = _http_request(config, base_url, "GET", "/v1/events?limit=500", timeout=10.0)
        if code_e < 400:
            for item in events.get("events", []):
                if item.get("id") == event_id:
                    state = {
                        "status": item.get("status", "unknown"),
                        "attempts": int(item.get("attempts", 0)),
                        "last_error": item.get("last_error"),
                    }
                    break
        if state["status"] in ("sent", "failed") or time.monotonic() >= deadline:
            break
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
    timed_out = state["status"] not in ("sent", "failed")
    _print_json(
        {
            "ok": True,
            "waited": True,
            "event_id": event_id,
            "status": state["status"],
            "attempts": state["attempts"],
            "last_error": state["last_error"],
            "pending": pending,
            "timed_out": timed_out,
            "enqueue": result,
        }
    )
    return _wait_exit_code(args, timed_out, state["status"] == "failed")


def _print_status_brief(status: Dict[str, Any]) -> None:
    quota = status.get("quota") or {}
    worker = status.get("worker") or {}
    inbound = status.get("inbound") or {}
    alerts = [a.get("code") for a in (status.get("alerts") or []) if isinstance(a, dict)]
    tick_age = worker.get("tick_age_s")
    inbound_age = inbound.get("last_poll_age_s")
    last_tick = worker.get("last_tick_duration_s")
    draining = status.get("draining") if status.get("draining") is not None else worker.get("draining")
    print(
        "version=%s transport=%s transport_ready=%s pending=%s failed=%s quota=%s/%s quota_profile=%s quota_day=%s alerts=%s "
        "worker_errors=%s worker_stalled=%s tick_age_s=%s inbound_errors=%s inbound_age_s=%s spool_encrypted=%s "
        "draining=%s last_tick_duration_s=%s"
        % (
            status.get("version", "?"),
            status.get("transport", "?"),
            "true" if status.get("transport_ready") else "false",
            status.get("queue", {}).get("pending", "?"),
            status.get("queue", {}).get("by_status", {}).get("failed", "?"),
            quota.get("remaining", "?"),
            quota.get("limit", "?"),
            quota.get("profile", "-"),
            quota.get("day", "?"),
            ",".join(str(a) for a in alerts) if alerts else "none",
            worker.get("errors_total", 0),
            "true" if worker.get("stalled") else "false",
            "%.3f" % tick_age if isinstance(tick_age, (int, float)) else "-",
            inbound.get("last_poll_errors", 0),
            "%.3f" % inbound_age if isinstance(inbound_age, (int, float)) else "-",
            "true" if status.get("spool_encrypted") else "false",
            "true" if draining else "false",
            "%.3f" % last_tick if isinstance(last_tick, (int, float)) and not isinstance(last_tick, bool) else "-",
        )
    )


def _wait_exit_code(args: argparse.Namespace, timed_out: bool, failed: bool) -> int:
    if timed_out and getattr(args, "fail_on_timeout", False):
        return 2
    if failed and getattr(args, "fail_on_failed", False):
        return 4
    return 0


def cmd_status(args: argparse.Namespace, config: Config, base_url: str) -> int:
    if args.direct:
        service = NiuraService(config)
        status = {"ok": True, **service.status()}
        if getattr(args, "brief", False):
            _print_status_brief(status)
        else:
            _print_json(status)
        if getattr(args, "fail_on_alert", False) and status.get("alerts"):
            return 3
        return 0
    code, result = _http_request(config, base_url, "GET", "/v1/status")
    if code < 400 and getattr(args, "brief", False):
        _print_status_brief(result)
    else:
        _print_json(result)
    if code >= 400:
        return 1
    if getattr(args, "fail_on_alert", False) and result.get("alerts"):
        return 3
    return 0


def _print_quota_brief(quota: Dict[str, Any]) -> None:
    print(
        "quota=%s/%s used=%s day=%s profile=%s exhausted=%s"
        % (
            quota.get("remaining", "?"),
            quota.get("limit", "?"),
            quota.get("used", "?"),
            quota.get("day", "?"),
            quota.get("profile", "-"),
            "true" if quota.get("exhausted") else "false",
        )
    )


def _print_uptime_brief(uptime: Dict[str, Any]) -> None:
    quota = uptime.get("quota") or {}
    worker = uptime.get("worker") or {}
    alerts = uptime.get("alerts") or []
    tick_age = worker.get("tick_age_s")
    last_tick = worker.get("last_tick_duration_s")
    draining = uptime.get("draining") if uptime.get("draining") is not None else worker.get("draining")
    print(
        "version=%s uptime_s=%s transport=%s transport_ready=%s pending=%s failed=%s quota=%s/%s quota_profile=%s quota_day=%s "
        "alerts=%s worker_errors=%s worker_stalled=%s tick_age_s=%s spool_encrypted=%s draining=%s last_tick_duration_s=%s"
        % (
            uptime.get("version", "?"),
            uptime.get("uptime_s", "?"),
            uptime.get("transport", "?"),
            "true" if uptime.get("transport_ready") else "false",
            uptime.get("pending", "?"),
            uptime.get("failed", "?"),
            quota.get("remaining", "?"),
            quota.get("limit", "?"),
            quota.get("profile", "-"),
            quota.get("day", "?"),
            ",".join(str(a) for a in alerts) if alerts else "none",
            worker.get("errors_total", 0),
            "true" if worker.get("stalled") else "false",
            "%.3f" % tick_age if isinstance(tick_age, (int, float)) else "-",
            "true" if uptime.get("spool_encrypted") else "false",
            "true" if draining else "false",
            "%.3f" % last_tick if isinstance(last_tick, (int, float)) and not isinstance(last_tick, bool) else "-",
        )
    )


def cmd_uptime(args: argparse.Namespace, config: Config, base_url: str) -> int:
    if args.direct:
        result = {"ok": True, **NiuraService(config).uptime()}
        if getattr(args, "brief", False):
            _print_uptime_brief(result)
        else:
            _print_json(result)
        if getattr(args, "fail_on_alert", False) and result.get("alerts"):
            return 3
        return 0
    code, result = _http_request(config, base_url, "GET", "/v1/uptime")
    if code < 400 and getattr(args, "brief", False):
        _print_uptime_brief(result)
    else:
        _print_json(result)
    if code >= 400:
        return 1
    if getattr(args, "fail_on_alert", False) and result.get("alerts"):
        return 3
    return 0


def cmd_audit(args: argparse.Namespace, config: Config, base_url: str) -> int:
    if args.direct:
        _print_json({"ok": True, **NiuraService(config).audit_tail(args.limit, action=args.action)})
        return 0
    query = "?limit=%d" % args.limit
    if args.action:
        query += "&action=" + urllib.parse.quote(args.action, safe="")
    code, result = _http_request(config, base_url, "GET", "/v1/audit" + query)
    _print_json(result)
    return 0 if code < 400 else 1


def cmd_events(args: argparse.Namespace, config: Config, base_url: str) -> int:
    if args.direct:
        _print_json({"ok": True, **NiuraService(config).events(status=args.status, limit=args.limit, kind=args.kind)})
        return 0
    params: Dict[str, str] = {"limit": str(args.limit)}
    if args.status:
        params["status"] = args.status
    if args.kind:
        params["kind"] = args.kind
    code, result = _http_request(config, base_url, "GET", "/v1/events?" + urllib.parse.urlencode(params))
    _print_json(result)
    return 0 if code < 400 else 1


def cmd_quota(args: argparse.Namespace, config: Config, base_url: str) -> int:
    if args.direct:
        service = NiuraService(config)
        quota = service.quota.snapshot(service.clock()).to_dict()
        quota["profile"] = config.quota_profile
        if getattr(args, "brief", False):
            _print_quota_brief(quota)
        else:
            _print_json(quota)
        return 0
    code, result = _http_request(config, base_url, "GET", "/v1/quota")
    if code < 400:
        quota = result.get("quota", result)
        if getattr(args, "brief", False):
            _print_quota_brief(quota)
        else:
            _print_json(quota)
        return 0
    _print_json(result)
    return 1


def cmd_flush(args: argparse.Namespace, config: Config, base_url: str) -> int:
    wait = bool(getattr(args, "wait", False))
    timeout = max(0.0, float(getattr(args, "timeout", 60.0)))
    interval = max(0.01, float(getattr(args, "interval", 2.0)))
    if args.direct:
        service = NiuraService(config)
        if wait:
            deadline = time.monotonic() + timeout
            last: Dict[str, Any] = {}
            status: Dict[str, Any] = {}
            while True:
                last = service.process_once(max_batches=args.max_batches)
                status = service.status()
                pending = int(status["queue"]["pending"])
                if pending == 0 or time.monotonic() >= deadline:
                    break
                time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
            timed_out = pending != 0
            _print_json(
                {
                    "ok": True,
                    "waited": True,
                    "pending": pending,
                    "failed": status["queue"]["by_status"]["failed"],
                    "timed_out": timed_out,
                    "flush": last,
                }
            )
            return _wait_exit_code(args, timed_out, status["queue"]["by_status"]["failed"] > 0)
        result = service.process_once(max_batches=args.max_batches)
        _print_json({"ok": True, **result})
        return 0
    body: Dict[str, Any] = {}
    if args.max_batches is not None:
        body["max_batches"] = args.max_batches
    code, result = _http_request(config, base_url, "POST", "/v1/flush", body, timeout=120.0)
    if not wait or code >= 400:
        _print_json(result)
        return 0 if code < 400 else 1
    deadline = time.monotonic() + timeout
    status: Dict[str, Any] = {}
    while True:
        code_s, status = _http_request(config, base_url, "GET", "/v1/status", timeout=10.0)
        if code_s >= 400:
            _print_json(status)
            return 1
        pending = int(status.get("queue", {}).get("pending", 0))
        if pending == 0 or time.monotonic() >= deadline:
            break
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
    timed_out = pending != 0
    _print_json(
        {
            "ok": True,
            "waited": True,
            "pending": pending,
            "failed": status.get("queue", {}).get("by_status", {}).get("failed", 0),
            "timed_out": timed_out,
            "flush": result,
        }
    )
    return _wait_exit_code(args, timed_out, status.get("queue", {}).get("by_status", {}).get("failed", 0) > 0)


def cmd_replay(args: argparse.Namespace, config: Config, base_url: str) -> int:
    ids = args.id or None
    statuses = args.status or None
    dry_run = bool(getattr(args, "dry_run", False))
    wait = bool(getattr(args, "wait", False)) and not dry_run
    timeout = max(0.0, float(getattr(args, "timeout", 60.0)))
    interval = max(0.01, float(getattr(args, "interval", 2.0)))
    if args.direct:
        service = NiuraService(config)
        if dry_run:
            result = service.replay(ids=ids, statuses=statuses, dry_run=True)
            _print_json({"ok": True, **result})
            return 0
        if wait:
            result = service.replay(ids=ids, statuses=statuses)
            deadline = time.monotonic() + timeout
            status: Dict[str, Any] = {}
            flush_result: Dict[str, Any] = {}
            while True:
                flush_result = service.process_once()
                status = service.status()
                pending = int(status["queue"]["pending"])
                if pending == 0 or time.monotonic() >= deadline:
                    break
                time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
            timed_out = pending != 0
            _print_json(
                {
                    "ok": True,
                    "waited": True,
                    "pending": pending,
                    "failed": status["queue"]["by_status"]["failed"],
                    "timed_out": timed_out,
                    "replay": result,
                    "flush": flush_result,
                }
            )
            return _wait_exit_code(args, timed_out, status["queue"]["by_status"]["failed"] > 0)
        result = service.replay(ids=ids, statuses=statuses)
        _print_json({"ok": True, **result})
        return 0
    body: Dict[str, Any] = {"ids": ids, "statuses": statuses}
    if dry_run:
        body["dry_run"] = True
    code, result = _http_request(config, base_url, "POST", "/v1/replay", body)
    if not wait or code >= 400:
        _print_json(result)
        return 0 if code < 400 else 1
    _code_f, flush_result = _http_request(config, base_url, "POST", "/v1/flush", {}, timeout=120.0)
    deadline = time.monotonic() + timeout
    status: Dict[str, Any] = {}
    while True:
        code_s, status = _http_request(config, base_url, "GET", "/v1/status", timeout=10.0)
        if code_s >= 400:
            _print_json(status)
            return 1
        pending = int(status.get("queue", {}).get("pending", 0))
        if pending == 0 or time.monotonic() >= deadline:
            break
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
    timed_out = pending != 0
    _print_json(
        {
            "ok": True,
            "waited": True,
            "pending": pending,
            "failed": status.get("queue", {}).get("by_status", {}).get("failed", 0),
            "timed_out": timed_out,
            "replay": result,
            "flush": flush_result,
        }
    )
    return _wait_exit_code(args, timed_out, status.get("queue", {}).get("by_status", {}).get("failed", 0) > 0)


def cmd_drain(args: argparse.Namespace, config: Config, base_url: str) -> int:
    wait = max(0.0, float(getattr(args, "wait", 15.0)))
    interval = max(0.01, float(getattr(args, "interval", 0.2)))
    code, result = _http_request(config, base_url, "POST", "/v1/drain", {}, timeout=10.0)
    if code >= 400 or not isinstance(result, dict) or not result.get("ok"):
        _print_json(result if isinstance(result, dict) else {"ok": False, "error": "drain_failed"})
        return 1
    if wait <= 0:
        _print_json({"ok": True, "draining": True, "stopped": False, "waited_s": 0.0})
        return 0
    started = time.monotonic()
    deadline = started + wait
    stopped = False
    while time.monotonic() < deadline:
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
        try:
            req = urllib.request.Request(base_url + "/healthz", headers={"Accept": "application/json"}, method="GET")
            with urllib.request.urlopen(req, timeout=min(2.0, max(0.2, interval * 5))) as resp:
                resp.read()
        except urllib.error.HTTPError:
            continue
        except Exception:
            stopped = True
            break
    waited = round(time.monotonic() - started, 3)
    _print_json({"ok": True, "draining": True, "stopped": stopped, "waited_s": waited})
    return 0 if stopped else 2


def run_doctor(config: Config, base_url: str) -> Dict[str, Any]:
    checks: List[Dict[str, str]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    if sys.version_info >= (3, 9):
        add("python", "ok", "%d.%d.%d" % sys.version_info[:3])
    else:
        add("python", "fail", "%d.%d.%d (need >= 3.9)" % sys.version_info[:3])

    try:
        config.home.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(os.stat(str(config.home)).st_mode)
        if not os.access(str(config.home), os.W_OK):
            add("home_dir", "fail", "not writable: %s" % config.home)
        elif mode & 0o077:
            add("home_dir", "warn", "%s mode=%04o (expected 0700)" % (config.home, mode))
        else:
            add("home_dir", "ok", "%s mode=%04o" % (config.home, mode))
    except OSError as exc:
        add("home_dir", "fail", type(exc).__name__)

    if config.config_env and config.config_env.exists():
        mode = stat.S_IMODE(os.stat(str(config.config_env)).st_mode)
        if mode & 0o077:
            add("config_env", "warn", "mode=%04o (expected 0600)" % mode)
        else:
            add("config_env", "ok", "mode=%04o" % mode)
    else:
        add("config_env", "info", "not present (env vars / token files only)")

    try:
        db = Database(config.db_path)
        with db.connect() as conn:
            count = int(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
        add("database", "ok", "sqlite WAL, %d events" % count)
    except Exception as exc:
        add("database", "fail", type(exc).__name__)

    try:
        spool = Spool(config.spool_dir)
        mode = stat.S_IMODE(os.stat(str(spool.dir)).st_mode)
        files = spool.count()
        add(
            "spool_dir",
            "ok" if mode == 0o700 else "warn",
            "%s mode=%04o files=%d" % (spool.dir, mode, files),
        )
    except Exception as exc:
        add("spool_dir", "fail", type(exc).__name__)

    try:
        if config.spool_key_file:
            key_path = Path(config.spool_key_file).expanduser()
            mode = stat.S_IMODE(os.stat(str(key_path)).st_mode)
            config.spool_key()
            add(
                "spool_encryption",
                "ok" if mode == 0o600 else "warn",
                "enabled key=%s mode=%04o" % (key_path.name, mode),
            )
        else:
            add("spool_encryption", "info", "disabled (plaintext spool 0600)")
    except Exception as exc:
        add("spool_encryption", "fail", type(exc).__name__)

    try:
        audit = AuditLog(config.audit_log)
        mode = stat.S_IMODE(os.stat(str(audit.path)).st_mode)
        add(
            "audit_log",
            "ok" if mode == 0o600 else "warn",
            "%s mode=%04o" % (audit.path, mode),
        )
    except Exception as exc:
        add("audit_log", "fail", type(exc).__name__)

    try:
        transport = load_transport(config)
        name = getattr(transport, "name", "unknown")
        if name in ("apps_script", "gmail_api"):
            add("transport", "ok", name)
        elif name == "mock":
            add("transport", "warn", "mock transport does not deliver real email")
        else:
            add(
                "transport",
                "warn",
                "no transport configured (set NIURA_WEBAPP_URL + NIURA_WEBAPP_TOKEN "
                "in env or ~/.capy/niura/config.env)",
            )
    except Exception as exc:
        add("transport", "fail", type(exc).__name__)

    try:
        code, result = _http_request(config, base_url, "GET", "/healthz", timeout=1.5)
        if code == 200 and result.get("ok"):
            add("daemon", "ok", "%s (v%s)" % (base_url, result.get("version", "?")))
        else:
            add("daemon", "warn", "unhealthy response http_%d" % code)
    except (urllib.error.URLError, OSError, TimeoutError):
        add("daemon", "warn", "not reachable at %s (not running)" % base_url)

    try:
        code, up = _http_request(config, base_url, "GET", "/v1/uptime", timeout=1.5)
        if code == 200 and up.get("ok"):
            worker = up.get("worker") or {}
            errors_total = int(worker.get("errors_total", 0))
            stalled = bool(worker.get("stalled"))
            if stalled:
                add("worker", "warn", "stalled tick_age_s=%s errors_total=%d" % (worker.get("tick_age_s"), errors_total))
            elif errors_total:
                add("worker", "warn", "errors_total=%d last_error=%s" % (errors_total, worker.get("last_error")))
            else:
                add("worker", "ok", "errors_total=0 stalled=false")
            pending = int(up.get("pending", 0))
            failed = int(up.get("failed", 0))
            alerts = up.get("alerts") or []
            ready = bool(up.get("transport_ready"))
            if ready and pending == 0 and failed == 0 and not alerts:
                add("uptime", "ok", "transport_ready=true pending=0 failed=0 alerts=0")
            else:
                add(
                    "uptime",
                    "warn",
                    "transport_ready=%s pending=%d failed=%d alerts=%s"
                    % ("true" if ready else "false", pending, failed, ",".join(str(a) for a in alerts) if alerts else "none"),
                )
            inbound = up.get("inbound") or {}
            in_errors = int(inbound.get("last_poll_errors", 0) or 0)
            in_age = inbound.get("last_poll_age_s")
            if in_errors:
                add("inbound", "warn", "last_poll_errors=%d last_poll_age_s=%s" % (in_errors, in_age))
            elif in_age is None:
                add("inbound", "info", "no inbound poll recorded")
            else:
                add("inbound", "ok", "last_poll_errors=0 last_poll_age_s=%s" % in_age)
            quota = up.get("quota") or {}
            quota_detail = "quota=%s/%s profile=%s day=%s" % (
                quota.get("remaining", "?"),
                quota.get("limit", "?"),
                quota.get("profile", "?"),
                quota.get("day", "?"),
            )
            if quota.get("exhausted"):
                add("quota", "warn", "exhausted " + quota_detail)
            else:
                add("quota", "ok", quota_detail)
        else:
            add("worker", "info", "endpoint unavailable http_%d" % code)
            add("uptime", "info", "endpoint unavailable http_%d" % code)
            add("inbound", "info", "endpoint unavailable http_%d" % code)
            add("quota", "info", "endpoint unavailable http_%d" % code)
    except (urllib.error.URLError, OSError, TimeoutError):
        add("worker", "info", "daemon not reachable at %s" % base_url)
        add("uptime", "info", "daemon not reachable at %s" % base_url)
        add("inbound", "info", "daemon not reachable at %s" % base_url)
        add("quota", "info", "daemon not reachable at %s" % base_url)

    try:
        usage = shutil.disk_usage(str(config.home))
        free_mb = usage.free // (1024 * 1024)
        add("disk", "ok" if free_mb >= 200 else "warn", "%d MiB free" % free_mb)
    except OSError as exc:
        add("disk", "warn", type(exc).__name__)

    ok = all(c["status"] != "fail" for c in checks)
    return {"ok": ok, "checks": checks}


def _print_doctor_brief(report: Dict[str, Any]) -> None:
    checks = report.get("checks", [])
    counts = {"ok": 0, "info": 0, "warn": 0, "fail": 0}
    for check in checks:
        status = check.get("status")
        if status in counts:
            counts[status] += 1
    warn_names = [c.get("name", "?") for c in checks if c.get("status") == "warn"]
    fail_names = [c.get("name", "?") for c in checks if c.get("status") == "fail"]
    print(
        "ok=%s checks=%d ok=%d info=%d warn=%d fail=%d warn_names=%s fail_names=%s"
        % (
            "true" if report.get("ok") else "false",
            len(checks),
            counts["ok"],
            counts["info"],
            counts["warn"],
            counts["fail"],
            ",".join(warn_names) if warn_names else "none",
            ",".join(fail_names) if fail_names else "none",
        )
    )


def cmd_doctor(args: argparse.Namespace, config: Config, base_url: str) -> int:
    report = run_doctor(config, base_url)
    if args.json:
        _print_json(report)
    elif getattr(args, "brief", False):
        _print_doctor_brief(report)
    else:
        for check in report["checks"]:
            print("[%s] %s: %s" % (check["status"], check["name"], check["detail"]))
        print("doctor: %s" % ("OK" if report["ok"] else "FAILED"))
    if not report["ok"]:
        return 1
    if getattr(args, "fail_on_warn", False) and any(c.get("status") == "warn" for c in report["checks"]):
        return 5
    return 0


def cmd_poll(args: argparse.Namespace, config: Config, base_url: str) -> int:
    from .gmail_api import GmailApiClient
    from .inbound import InboundPoller
    from .service import resolve_outbound_event

    client = GmailApiClient(Path(config.oauth_token_path).expanduser())
    if not client.configured:
        print(
            "error: OAuth token not found at %s (run gmail_oauth.py consent)"
            % config.oauth_token_path,
            file=sys.stderr,
        )
        return 2
    db = Database(config.db_path)
    resolver = lambda message_id=None, thread_id=None, kartu=None: resolve_outbound_event(
        db, message_id=message_id, thread_id=thread_id, kartu=kartu
    )
    audit = AuditLog(
        config.audit_log,
        max_bytes=config.audit_max_bytes,
        backups=config.audit_backups,
        retention_days=config.audit_retention_days,
    )
    poller = InboundPoller(
        client,
        webhook_url=args.webhook or config.router_webhook,
        query=config.poll_query,
        resolver=resolver,
        audit=audit,
        metadata_first=config.poll_metadata_first,
        history_sync=config.poll_history_sync,
        history_get=lambda: meta_get(db, "inbound_history_id"),
        history_set=lambda value: meta_set(db, "inbound_history_id", value),
    )
    result = poller.poll_once()
    _print_json({"ok": result.get("errors", 0) == 0, **result})
    return 0 if result.get("errors", 0) == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="niura-gmail-ctl",
        description="Control CLI for the Niura Gmail gateway",
    )
    parser.add_argument("--url", default=None, help="daemon base URL (default from NIURA_URL or config)")
    parser.add_argument("--home", default=None, help="NIURA_HOME override")
    parser.add_argument("--profile", default=None, help="account profile name (home under NIURA_PROFILES_DIR)")
    parser.add_argument("--version", action="version", version="niura-gmail-ctl " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_enq = sub.add_parser("enqueue", help="enqueue an email card event")
    p_enq.add_argument("--sender", default="Capy Agent")
    p_enq.add_argument("--kind", default="summary", choices=["request", "summary", "report"])
    p_enq.add_argument("--title", default="")
    p_enq.add_argument("--subject", default="")
    p_enq.add_argument("--body-file", "--report-file", dest="body_file", default=None)
    p_enq.add_argument("--body", default="")
    p_enq.add_argument("--options-json", default=None)
    p_enq.add_argument("--options-file", default=None)
    p_enq.add_argument("--recommendation", default="")
    p_enq.add_argument("--extra-file", default=None)
    p_enq.add_argument("--priority", type=int, default=None)
    p_enq.add_argument("--dedupe-key", default=None)
    p_enq.add_argument("--thread-key", default=None, help="reuse Gmail thread by key")
    p_enq.add_argument("--draft", action="store_true", help="create a Gmail draft instead of sending")
    p_enq.add_argument("--direct", action="store_true", help="write directly to local SQLite/spool")
    p_enq.add_argument("--wait", action="store_true", help="flush and wait until the event is sent/failed or timeout")
    p_enq.add_argument("--timeout", type=float, default=60.0, help="seconds to wait with --wait")
    p_enq.add_argument("--interval", type=float, default=2.0, help="poll interval seconds with --wait")
    p_enq.add_argument("--fail-on-timeout", action="store_true", help="exit 2 when --wait times out")
    p_enq.add_argument("--fail-on-failed", action="store_true", help="exit 4 when --wait ends with failed events")

    p_mail = sub.add_parser("mail", help="owner-mail.py compatible card enqueue")
    p_mail.add_argument("--sender", default="Capy Agent")
    p_mail.add_argument("--kind", default="request", choices=["request", "summary", "report"])
    p_mail.add_argument("--title", default="")
    p_mail.add_argument("--subject", default="")
    p_mail.add_argument("--body-file", "--report-file", dest="body_file", default=None)
    p_mail.add_argument("--body", default="")
    p_mail.add_argument("--options-json", default=None)
    p_mail.add_argument("--options-file", default=None)
    p_mail.add_argument("--recommendation", default="")
    p_mail.add_argument("--extra-file", default=None)
    p_mail.add_argument("--priority", type=int, default=None)
    p_mail.add_argument("--dedupe-key", default=None)
    p_mail.add_argument("--thread-key", default=None)
    p_mail.add_argument("--draft", action="store_true")
    p_mail.add_argument("--direct", action="store_true")
    p_mail.add_argument("--wait", action="store_true", help="flush and wait until the event is sent/failed or timeout")
    p_mail.add_argument("--timeout", type=float, default=60.0, help="seconds to wait with --wait")
    p_mail.add_argument("--interval", type=float, default=2.0, help="poll interval seconds with --wait")
    p_mail.add_argument("--fail-on-timeout", action="store_true", help="exit 2 when --wait times out")
    p_mail.add_argument("--fail-on-failed", action="store_true", help="exit 4 when --wait ends with failed events")

    p_poll = sub.add_parser("poll", help="poll Gmail for owner replies and forward to router webhook")
    p_poll.add_argument("--webhook", default=None, help="override NIURA_ROUTER_WEBHOOK")

    p_status = sub.add_parser("status", help="show queue, quota and transport status")
    p_status.add_argument("--direct", action="store_true")
    p_status.add_argument("--brief", action="store_true", help="one-line status summary")
    p_status.add_argument("--fail-on-alert", action="store_true", help="exit 3 when alerts are present")

    p_flush = sub.add_parser("flush", help="process due queue events now")
    p_flush.add_argument("--max-batches", type=int, default=None)
    p_flush.add_argument("--direct", action="store_true")
    p_flush.add_argument("--wait", action="store_true", help="wait until pending queue is empty or timeout")
    p_flush.add_argument("--timeout", type=float, default=60.0, help="seconds to wait with --wait")
    p_flush.add_argument("--interval", type=float, default=2.0, help="poll interval seconds with --wait")
    p_flush.add_argument("--fail-on-timeout", action="store_true", help="exit 2 when --wait times out")
    p_flush.add_argument("--fail-on-failed", action="store_true", help="exit 4 when --wait ends with failed events")

    p_quota = sub.add_parser("quota", help="show quota usage for the current quota day")
    p_quota.add_argument("--direct", action="store_true")
    p_quota.add_argument("--brief", action="store_true", help="one-line quota summary")

    p_uptime = sub.add_parser("uptime", help="show compact monitor summary (/v1/uptime)")
    p_uptime.add_argument("--direct", action="store_true")
    p_uptime.add_argument("--brief", action="store_true", help="one-line uptime summary")
    p_uptime.add_argument("--fail-on-alert", action="store_true", help="exit 3 when alerts are present")

    p_audit = sub.add_parser("audit", help="show recent metadata-only audit entries")
    p_audit.add_argument("--limit", type=int, default=50)
    p_audit.add_argument("--action", default=None, help="filter by audit action (e.g. sent, shred, inbound)")
    p_audit.add_argument("--direct", action="store_true")

    p_events = sub.add_parser("events", help="list metadata-only events with optional filters")
    p_events.add_argument("--status", default=None, choices=["queued", "sent", "failed", "deferred"])
    p_events.add_argument("--kind", default=None, choices=["request", "summary", "report"])
    p_events.add_argument("--limit", type=int, default=100)
    p_events.add_argument("--direct", action="store_true")

    p_replay = sub.add_parser("replay", help="requeue failed/deferred events that still have payloads")
    p_replay.add_argument("--id", action="append", default=None, help="event id (repeatable)")
    p_replay.add_argument("--status", action="append", default=None, help="status filter (repeatable)")
    p_replay.add_argument("--dry-run", action="store_true", help="report what would be requeued without changing the queue")
    p_replay.add_argument("--direct", action="store_true")
    p_replay.add_argument("--wait", action="store_true", help="wait until pending queue is empty or timeout")
    p_replay.add_argument("--timeout", type=float, default=60.0, help="seconds to wait with --wait")
    p_replay.add_argument("--interval", type=float, default=2.0, help="poll interval seconds with --wait")
    p_replay.add_argument("--fail-on-timeout", action="store_true", help="exit 2 when --wait times out")
    p_replay.add_argument("--fail-on-failed", action="store_true", help="exit 4 when --wait ends with failed events")

    p_drain = sub.add_parser("drain", help="gracefully drain the daemon via POST /v1/drain and wait for it to stop")
    p_drain.add_argument("--url", default=argparse.SUPPRESS, help="daemon base URL (also accepted before the subcommand)")
    p_drain.add_argument("--wait", type=float, default=15.0, help="seconds to wait for the daemon to stop (0 = trigger only)")
    p_drain.add_argument("--interval", type=float, default=0.2, help="poll interval seconds")

    p_doctor = sub.add_parser("doctor", help="run configuration and health checks")
    p_doctor.add_argument("--json", action="store_true")
    p_doctor.add_argument("--brief", action="store_true", help="one-line doctor summary")
    p_doctor.add_argument("--fail-on-warn", action="store_true", help="exit 5 when any check is warn (and none fail)")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = Config.load(home=args.home, env=env_for_profile(args.profile))
    except ValueError as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return 2
    base_url = _base_url(config, args.url)

    handlers = {
        "enqueue": cmd_enqueue,
        "mail": cmd_enqueue,
        "poll": cmd_poll,
        "status": cmd_status,
        "flush": cmd_flush,
        "quota": cmd_quota,
        "uptime": cmd_uptime,
        "audit": cmd_audit,
        "events": cmd_events,
        "replay": cmd_replay,
        "drain": cmd_drain,
        "doctor": cmd_doctor,
    }
    try:
        return handlers[args.command](args, config, base_url)
    except (urllib.error.URLError, OSError) as exc:
        print(
            "error: daemon unreachable at %s (%s); start niura-gmaild or use --direct"
            % (base_url, type(exc).__name__),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
