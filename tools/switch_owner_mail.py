#!/usr/bin/env python3
"""Safe switcher: route owner-mail.py callers to niura-gmaild without touching
the live ~/.capy/bin/owner-mail.py.

Modes:
  enable   write ~/.capy/niura/owner-mail-via-niura (0600 JSON marker) and
           install ~/.capy/bin/owner-mail-niura wrapper pointing at the repo/app
  disable  remove the marker and (only if installed by this tool) the wrapper
  status   show marker state, daemon health and active transport

The original owner-mail.py is never modified. Rollback is `disable` (or simply
calling owner-mail.py directly as before).
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

MARKER_NAME = "owner-mail-via-niura"
WRAPPER_NAME = "owner-mail-niura"


def _home(arg: Optional[str]) -> Path:
    if arg:
        return Path(os.path.expanduser(arg))
    return Path(os.path.expanduser(os.environ.get("NIURA_HOME") or "~/.capy/niura"))


def marker_path(home: Path) -> Path:
    return home / MARKER_NAME


def wrapper_path(bin_dir: Optional[str] = None) -> Path:
    if bin_dir:
        return Path(os.path.expanduser(bin_dir)) / WRAPPER_NAME
    return Path(os.path.expanduser("~/.capy/bin")) / WRAPPER_NAME


def _write_private(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchmod(fd, mode)
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)


def enable(home: Path, repo: Path, url: str, bin_dir: Optional[str] = None) -> Dict[str, Any]:
    home.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(home, 0o700)
    except OSError:
        pass
    adapter = repo / "bin" / "owner-mail-niura"
    if not adapter.is_file():
        raise FileNotFoundError("adapter not found: %s" % adapter)
    marker = {
        "via": "niura",
        "url": url,
        "adapter": str(adapter),
        "enabled_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    _write_private(marker_path(home), json.dumps(marker, indent=2) + "\n", 0o600)
    wrapper = wrapper_path(bin_dir)
    script = (
        "#!/usr/bin/env bash\n"
        "# Installed by niura-gmail tools/switch_owner_mail.py (safe rollback: disable)\n"
        "set -euo pipefail\n"
        'exec python3 "%s" "$@"\n' % adapter
    )
    _write_private(wrapper, script, 0o755)
    return {"ok": True, "action": "enable", "marker": str(marker_path(home)), "wrapper": str(wrapper), "url": url}


def disable(home: Path, bin_dir: Optional[str] = None) -> Dict[str, Any]:
    removed: List[str] = []
    mp = marker_path(home)
    if mp.exists():
        mp.unlink()
        removed.append(str(mp))
    wp = wrapper_path(bin_dir)
    if wp.exists():
        try:
            content = wp.read_text(encoding="utf-8")
        except OSError:
            content = ""
        if "switch_owner_mail.py" in content:
            wp.unlink()
            removed.append(str(wp))
    return {"ok": True, "action": "disable", "removed": removed}


def status(home: Path, bin_dir: Optional[str] = None) -> Dict[str, Any]:
    mp = marker_path(home)
    info: Dict[str, Any] = {
        "ok": True,
        "marker": str(mp),
        "marker_present": mp.exists(),
        "wrapper": str(wrapper_path(bin_dir)),
        "wrapper_present": wrapper_path(bin_dir).exists(),
    }
    url = "http://127.0.0.1:8790"
    if mp.exists():
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            url = data.get("url") or url
            info["marker_mode"] = oct(stat.S_IMODE(os.stat(mp).st_mode))
        except (OSError, ValueError):
            info["marker_valid"] = False
    info["daemon_url"] = url
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/healthz", timeout=1.5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        info["daemon_ok"] = bool(health.get("ok"))
        info["transport"] = health.get("transport")
        info["version"] = health.get("version")
    except Exception as exc:
        info["daemon_ok"] = False
        info["daemon_error"] = type(exc).__name__
    return info


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Switch owner-mail callers to niura-gmaild safely")
    ap.add_argument("mode", choices=["enable", "disable", "status"])
    ap.add_argument("--home", default=None, help="NIURA_HOME (default ~/.capy/niura)")
    ap.add_argument("--url", default="http://127.0.0.1:8790")
    ap.add_argument("--bin-dir", default=None, help="where to install owner-mail-niura wrapper")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    args = ap.parse_args(argv)
    home = _home(args.home)
    if args.mode == "enable":
        result = enable(home, Path(args.repo), args.url, args.bin_dir)
    elif args.mode == "disable":
        result = disable(home, args.bin_dir)
    else:
        result = status(home, args.bin_dir)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
