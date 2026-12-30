#!/usr/bin/env python3
"""Minimal integration example: enqueue a Niura card via the local HTTP API.

Usage:
  python3 examples/send_card.py --title "Pick the next step" \
      --body "### Report\n- done\n- next" --option "Option A:do A" --option "Option B:do B"

Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from typing import Any, Dict, List


def enqueue(base_url: str, payload: Dict[str, Any], token: str = "") -> Dict[str, Any]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/send",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise SystemExit("enqueue failed (%d): %s" % (exc.code, detail))


def build_payload(args: argparse.Namespace) -> Dict[str, Any]:
    options: List[Dict[str, Any]] = []
    for i, raw in enumerate(args.option or []):
        if ":" in raw:
            title, detail = raw.split(":", 1)
        else:
            title, detail = raw, ""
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


def main() -> int:
    ap = argparse.ArgumentParser(description="Enqueue a card into niura-gmaild")
    ap.add_argument("--url", default="http://127.0.0.1:8790")
    ap.add_argument("--token", default="")
    ap.add_argument("--sender", default="Capy Agent · example")
    ap.add_argument("--kind", default="request", choices=["request", "summary", "report"])
    ap.add_argument("--title", required=True)
    ap.add_argument("--body", default="")
    ap.add_argument("--option", action="append", help="'Title:detail' (repeatable, first is recommended)")
    ap.add_argument("--recommendation", default="")
    ap.add_argument("--dedupe-key", default="")
    args = ap.parse_args()
    result = enqueue(args.url, build_payload(args), args.token)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
