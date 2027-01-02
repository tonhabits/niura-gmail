#!/usr/bin/env python3
"""Read-only live sweep of every documented Niura Gmail GET endpoint.

Checks HTTP 200, JSON shape/key fields, version consistency across
/healthz, /v1/info, /v1/status, /v1/uptime and /metrics, plus /panel and
icon assets. Never mutates state.

Usage:
  python3 ops/live_sweep.py
  python3 ops/live_sweep.py --base-url http://127.0.0.1:8790 --expect-version 1.74.0
  python3 ops/live_sweep.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

JSON_ENDPOINTS: List[Dict[str, Any]] = [
    {"path": "/healthz", "keys": ["ok", "service", "version", "draining", "worker"], "worker_keys": ["in_flight", "draining", "last_tick_duration_s"]},
    {"path": "/v1/info", "keys": ["ok", "version", "transport", "transport_ready", "spool_encrypted"]},
    {"path": "/v1/status", "keys": ["ok", "version", "transport", "worker", "queue", "alerts"], "worker_keys": ["in_flight", "draining", "last_tick_duration_s"]},
    {"path": "/v1/uptime", "keys": ["ok", "version", "worker", "alerts"], "worker_keys": ["in_flight", "draining", "last_tick_duration_s"]},
    {"path": "/v1/alerts", "keys": ["ok", "alerts"]},
    {"path": "/v1/quota", "keys": ["ok", "quota"]},
    {"path": "/v1/quota/history", "keys": ["ok", "days"]},
    {"path": "/v1/spool", "keys": ["ok", "files", "bytes", "encrypted"]},
    {"path": "/v1/events?limit=5", "keys": ["ok", "events"]},
    {"path": "/v1/audit?limit=5", "keys": ["ok", "entries"]},
    {"path": "/v1/labels", "keys": ["ok", "labels"]},
]
METRICS_PATH = "/metrics"
PANEL_PATH = "/panel"
ASSET_PATHS = [
    "/favicon.ico",
    "/favicon.svg",
    "/favicon.png",
    "/assets/icon-256.png",
    "/assets/icon-512.png",
    "/assets/icon.svg",
    "/assets/icon.ico",
]
VERSION_PATHS = ("/healthz", "/v1/info", "/v1/status", "/v1/uptime")
BUILD_INFO_RE = re.compile(r'niura_build_info\{version="([^"]+)"\}\s+1')


def _get(url: str, token: str, timeout: float) -> Dict[str, Any]:
    headers = {"Accept": "*/*"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return {
                "status": resp.status,
                "content_type": resp.headers.get("Content-Type", ""),
                "body": body,
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:
            body = b""
        return {"status": exc.code, "content_type": exc.headers.get("Content-Type", "") if exc.headers else "", "body": body, "error": None}
    except Exception as exc:
        return {"status": None, "content_type": "", "body": b"", "error": type(exc).__name__}


def sweep(
    base_url: str,
    token: str = "",
    timeout: float = 5.0,
    expect_version: Optional[str] = None,
) -> Dict[str, Any]:
    base = base_url.rstrip("/")
    checks: List[Dict[str, Any]] = []
    versions: Dict[str, str] = {}

    for spec in JSON_ENDPOINTS:
        path = spec["path"]
        res = _get(base + path, token, timeout)
        check: Dict[str, Any] = {
            "path": path,
            "status": res["status"],
            "ok": False,
            "detail": "",
        }
        if res["error"] is not None:
            check["detail"] = res["error"]
            checks.append(check)
            continue
        if res["status"] != 200:
            check["detail"] = "http_%s" % res["status"]
            checks.append(check)
            continue
        try:
            data = json.loads(res["body"].decode("utf-8"))
        except Exception:
            check["detail"] = "invalid_json"
            checks.append(check)
            continue
        if not isinstance(data, dict):
            check["detail"] = "json_not_object"
            checks.append(check)
            continue
        missing = [key for key in spec["keys"] if key not in data]
        worker_keys = spec.get("worker_keys") or []
        if worker_keys:
            worker = data.get("worker")
            if not isinstance(worker, dict):
                missing.append("worker{}")
            else:
                missing.extend("worker." + key for key in worker_keys if key not in worker)
        if missing:
            check["detail"] = "missing:" + ",".join(missing)
            checks.append(check)
            continue
        if data.get("ok") is not True:
            check["detail"] = "ok_not_true"
            checks.append(check)
            continue
        check["ok"] = True
        if "version" in data:
            versions[path] = str(data["version"])
            check["detail"] = "version=%s" % data["version"]
        else:
            check["detail"] = "ok"
        checks.append(check)

    res = _get(base + METRICS_PATH, token, timeout)
    metrics_check: Dict[str, Any] = {"path": METRICS_PATH, "status": res["status"], "ok": False, "detail": ""}
    if res["error"] is not None:
        metrics_check["detail"] = res["error"]
    elif res["status"] != 200:
        metrics_check["detail"] = "http_%s" % res["status"]
    else:
        text = res["body"].decode("utf-8", "replace")
        missing = []
        match = BUILD_INFO_RE.search(text)
        if not match:
            missing.append("niura_build_info")
        for metric in ("niura_worker_in_flight", "niura_worker_draining", "niura_worker_last_tick_duration_seconds", "niura_spool_files"):
            if metric not in text:
                missing.append(metric)
        if "# HELP " not in text or "# TYPE " not in text:
            missing.append("prometheus_headers")
        if missing:
            metrics_check["detail"] = "missing:" + ",".join(missing)
        else:
            versions[METRICS_PATH] = match.group(1)
            metrics_check["ok"] = True
            metrics_check["detail"] = "version=%s" % match.group(1)
    checks.append(metrics_check)

    res = _get(base + PANEL_PATH, token, timeout)
    panel_check: Dict[str, Any] = {"path": PANEL_PATH, "status": res["status"], "ok": False, "detail": ""}
    if res["error"] is not None:
        panel_check["detail"] = res["error"]
    elif res["status"] != 200:
        panel_check["detail"] = "http_%s" % res["status"]
    else:
        text = res["body"].decode("utf-8", "replace")
        if "Niura Gmail" in text and "text/html" in res["content_type"]:
            panel_check["ok"] = True
            panel_check["detail"] = "html"
        elif "Niura Gmail" not in text:
            panel_check["detail"] = "missing_title"
        else:
            panel_check["detail"] = "content_type=%s" % res["content_type"]
    checks.append(panel_check)

    for path in ASSET_PATHS:
        res = _get(base + path, token, timeout)
        asset_check: Dict[str, Any] = {"path": path, "status": res["status"], "ok": False, "detail": "", "bytes": len(res["body"])}
        if res["error"] is not None:
            asset_check["detail"] = res["error"]
        elif res["status"] != 200:
            asset_check["detail"] = "http_%s" % res["status"]
        elif not res["body"]:
            asset_check["detail"] = "empty_body"
        elif not res["content_type"].startswith("image/"):
            asset_check["detail"] = "content_type=%s" % res["content_type"]
        else:
            asset_check["ok"] = True
            asset_check["detail"] = "%s %d B" % (res["content_type"].split(";")[0], len(res["body"]))
        checks.append(asset_check)

    distinct = sorted(set(versions.values()))
    version_check: Dict[str, Any] = {"path": "(version)", "status": None, "ok": False, "detail": ""}
    if not versions:
        version_check["detail"] = "no_version_reported"
    elif len(distinct) != 1:
        version_check["detail"] = "version_mismatch:" + ",".join(distinct)
    elif expect_version is not None and distinct[0] != expect_version:
        version_check["detail"] = "found=%s expect=%s" % (distinct[0], expect_version)
    else:
        version_check["ok"] = True
        version_check["detail"] = "version=%s (%d sources)" % (distinct[0], len(versions))
    checks.append(version_check)

    failed = [c for c in checks if not c["ok"]]
    return {
        "ok": not failed,
        "base_url": base,
        "version": distinct[0] if len(distinct) == 1 else None,
        "versions": versions,
        "expect_version": expect_version,
        "passed": len(checks) - len(failed),
        "failed": len(failed),
        "total": len(checks),
        "checks": checks,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only live sweep of documented Niura Gmail GET endpoints")
    parser.add_argument("--base-url", default=os.environ.get("NIURA_URL", "http://127.0.0.1:8790"))
    parser.add_argument("--token", default=os.environ.get("NIURA_API_TOKEN", ""))
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--expect-version", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    result = sweep(args.base_url, token=args.token, timeout=max(0.1, args.timeout), expect_version=args.expect_version)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        for check in result["checks"]:
            if check["status"] is None and check["path"].startswith("("):
                print("[%s] CHECK %s %s" % ("PASS" if check["ok"] else "FAIL", check["path"], check["detail"]))
                continue
            code = check["status"] if check["status"] is not None else "ERR"
            print("[%s] GET %s %s %s" % ("PASS" if check["ok"] else "FAIL", check["path"], code, check["detail"]))
        print(
            "live sweep: %s (%d/%d passed, version=%s)"
            % ("PASS" if result["ok"] else "FAIL", result["passed"], result["total"], result["version"])
        )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
