#!/usr/bin/env python3
"""Dependency-free Python client for niura-gmaild (agent framework friendly).

Usage:
  python3 examples/client.py status
  python3 examples/client.py uptime
  python3 examples/client.py flush
  python3 examples/client.py send --kind request --title "Pick next step" --body "### Report" \
      --option "Option A:do A" --option "Option B:do B" --recommendation "Option A"
  python3 examples/client.py wait --timeout 60

Uses only the Python standard library. Token comes from --token or NIURA_API_TOKEN.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional


class NiuraClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8790", token: str = "", timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise SystemExit("request failed (%d): %s" % (exc.code, detail))

    def status(self) -> Dict[str, Any]:
        return self._request("GET", "/v1/status")

    def uptime(self) -> Dict[str, Any]:
        return self._request("GET", "/v1/uptime")

    def flush(self, max_batches: int = 10) -> Dict[str, Any]:
        return self._request("POST", "/v1/flush", {"max_batches": max_batches})

    def send(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/v1/send", payload)

    def wait(self, timeout: float = 60.0, interval: float = 2.0, max_pending: int = 0) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout
        last: Dict[str, Any] = {}
        while True:
            last = self.status()
            if int(last.get("queue", {}).get("pending", 0)) <= max_pending:
                return last
            if time.monotonic() >= deadline:
                return last
            time.sleep(interval)


def build_card(args: argparse.Namespace) -> Dict[str, Any]:
    options: List[Dict[str, Any]] = []
    for i, raw in enumerate(args.option or []):
        title, _, detail = raw.partition(":")
        options.append({"title": title.strip(), "detail": detail.strip(), "recommend": i == 0})
    payload: Dict[str, Any] = {
        "sender": args.sender,
        "kind": args.kind,
        "title": args.title,
        "context": args.body,
    }
    if options:
        payload["options"] = options
    if args.recommendation:
        payload["recommendation"] = args.recommendation
    if args.dedupe_key:
        payload["dedupe_key"] = args.dedupe_key
    return payload


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Dependency-free client for niura-gmaild")
    ap.add_argument("--url", default=os.environ.get("NIURA_URL", "http://127.0.0.1:8790"))
    ap.add_argument("--token", default=os.environ.get("NIURA_API_TOKEN", ""))
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("uptime")
    p_flush = sub.add_parser("flush")
    p_flush.add_argument("--max-batches", type=int, default=10)
    p_send = sub.add_parser("send")
    p_send.add_argument("--sender", default="Capy Agent · example")
    p_send.add_argument("--kind", default="request", choices=["request", "summary", "report"])
    p_send.add_argument("--title", required=True)
    p_send.add_argument("--body", default="")
    p_send.add_argument("--option", action="append", help="'Title:detail' (repeatable, first is recommended)")
    p_send.add_argument("--recommendation", default="")
    p_send.add_argument("--dedupe-key", default="")
    p_wait = sub.add_parser("wait")
    p_wait.add_argument("--timeout", type=float, default=60.0)
    p_wait.add_argument("--interval", type=float, default=2.0)
    p_wait.add_argument("--max-pending", type=int, default=0)
    args = ap.parse_args(argv)
    client = NiuraClient(args.url, args.token)
    if args.command == "status":
        out = client.status()
    elif args.command == "uptime":
        out = client.uptime()
    elif args.command == "flush":
        out = client.flush(args.max_batches)
    elif args.command == "send":
        out = client.send(build_card(args))
    else:
        out = client.wait(args.timeout, args.interval, args.max_pending)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
