"""niura-gmail — deterministic self-managing application CLI.

One app to start/stop/status the daemon, connect Gmail via native OAuth,
manage installed versions (install/switch/reinstall/rollback), inspect labels,
manage the ZDR spool (and generate its optional encryption key), open the local
panel, and enqueue/flush/replay cards.

Determinism: routing/IDs/outputs use no RNG (identifiers are SHA-256 derived,
JSON has sorted keys, version state is plain files under NIURA_HOME); the only
non-deterministic step is `spool-key init`, which generates a fresh encryption
key with ssl.RAND_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .config import Config, env_for_profile, normalize_profile, profiles_root
from .service import NiuraService

ROOT = Path(__file__).resolve().parent.parent


def _print(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def _connect_host(host: str) -> str:
    return "127.0.0.1" if host in ("0.0.0.0", "::", "") else host


def _base_url(config: Config) -> str:
    env_url = os.environ.get("NIURA_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    return "http://%s:%d" % (_connect_host(config.host), config.port)


def _http(config: Config, method: str, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
    url = _base_url(config) + path
    data = json.dumps(body, sort_keys=True).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if config.api_token:
        headers["Authorization"] = "Bearer " + config.api_token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", "replace")
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"ok": False, "error": "http_%d" % exc.code}
        parsed["_http_status"] = exc.code
        return parsed
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return None


def _run_dir(config: Config) -> Path:
    d = config.home / "run"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _log_dir(config: Config) -> Path:
    d = config.home / "logs"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _pid_path(config: Config) -> Path:
    return _run_dir(config) / "niura-gmaild.pid"


def _read_pid(config: Config) -> Optional[int]:
    try:
        raw = _pid_path(config).read_text(encoding="utf-8").strip()
        return int(raw)
    except (OSError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _write_pid(config: Config, pid: int) -> None:
    path = _pid_path(config)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, ("%d\n" % pid).encode("ascii"))
    finally:
        os.close(fd)


def _daemon_alive(config: Config) -> Optional[Dict[str, Any]]:
    health = _http(config, "GET", "/healthz", timeout=1.5)
    if health and health.get("ok"):
        return health
    return None


def _start_daemon(
    config: Config,
    host: Optional[str] = None,
    port: Optional[int] = None,
    transport: Optional[str] = None,
    wait: float = 10.0,
) -> Tuple[int, Dict[str, Any]]:
    existing = _daemon_alive(config)
    pid = _read_pid(config)
    if existing:
        return 0, {
            "ok": True,
            "already_running": True,
            "pid": pid if (pid and _pid_alive(pid)) else None,
            "url": _base_url(config),
            "version": existing.get("version"),
            "transport": existing.get("transport"),
        }
    host = host or config.host
    port = port if port is not None else config.port
    log_path = _log_dir(config) / "daemon.log"
    log_fd = os.open(str(log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.fchmod(log_fd, 0o600)
    except OSError:
        pass
    env = dict(os.environ)
    env["NIURA_HOME"] = str(config.home)
    env.setdefault("PYTHONUNBUFFERED", "1")
    cmd = [
        sys.executable,
        "-m",
        "niura_gmail.daemon",
        "--home",
        str(config.home),
        "--host",
        host,
        "--port",
        str(port),
    ]
    if transport:
        cmd.extend(["--transport", transport])
    popen_kwargs: Dict[str, Any] = {
        "stdout": log_fd,
        "stderr": log_fd,
        "stdin": subprocess.DEVNULL,
        "cwd": str(ROOT),
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        popen_kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    finally:
        os.close(log_fd)
    _write_pid(config, proc.pid)
    deadline = time.time() + float(wait)
    health = None
    while time.time() < deadline:
        health = _daemon_alive(config)
        if health:
            break
        if proc.poll() is not None:
            break
        time.sleep(0.15)
    if not health:
        return 1, {"ok": False, "error": "start_failed", "pid": proc.pid, "log": str(log_path)}
    return 0, {
        "ok": True,
        "started": True,
        "pid": proc.pid,
        "url": _base_url(config),
        "version": health.get("version"),
        "transport": health.get("transport"),
        "log": str(log_path),
    }


def cmd_start(args: argparse.Namespace, config: Config) -> int:
    code, result = _start_daemon(
        config,
        host=args.host,
        port=args.port,
        transport=args.transport,
        wait=float(args.wait),
    )
    _print(result)
    return code


def cmd_stop(args: argparse.Namespace, config: Config) -> int:
    pid = _read_pid(config)
    if not pid or not _pid_alive(pid):
        path = _pid_path(config)
        if path.exists():
            path.unlink()
        _print({"ok": True, "running": False})
        return 0
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.time() + float(args.wait)
    while time.time() < deadline and _pid_alive(pid):
        time.sleep(0.15)
    forced = False
    if _pid_alive(pid):
        forced = True
        try:
            if os.name == "nt":
                os.kill(pid, signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        time.sleep(0.2)
    path = _pid_path(config)
    if path.exists():
        path.unlink()
    _print({"ok": not _pid_alive(pid), "stopped": True, "pid": pid, "forced": forced})
    return 0


def cmd_restart(args: argparse.Namespace, config: Config) -> int:
    cmd_stop(args, config)
    return cmd_start(args, config)


def cmd_status(args: argparse.Namespace, config: Config) -> int:
    pid = _read_pid(config)
    health = _daemon_alive(config)
    running = bool(health)
    out: Dict[str, Any] = {
        "ok": True,
        "running": running,
        "pid": pid if (pid and _pid_alive(pid)) else None,
        "stale_pid": bool(pid and not _pid_alive(pid)),
        "url": _base_url(config),
        "panel": _base_url(config) + "/panel",
        "version": __version__,
    }
    if health:
        out["health"] = health
        status = _http(config, "GET", "/v1/status", timeout=2.0)
        if status:
            out["transport"] = status.get("transport")
            out["quota"] = status.get("quota")
            out["queue"] = status.get("queue")
            out["alerts"] = status.get("alerts")
            out["spool_files"] = status.get("spool_files")
            out["spool_bytes"] = status.get("spool_bytes")
    _print(out)
    return 0


def cmd_daemon(args: argparse.Namespace, config: Config) -> int:
    from . import daemon

    if args.host:
        config.host = args.host
    if args.port is not None:
        config.port = args.port
    if args.transport:
        config.transport = args.transport.lower()
    config.validate()
    return daemon.run(config)


def cmd_panel(args: argparse.Namespace, config: Config) -> int:
    if not _daemon_alive(config):
        if args.start:
            start_args = argparse.Namespace(host=None, port=None, transport=None, wait=10.0)
            code = cmd_start(start_args, config)
            if code != 0:
                return code
        else:
            _print({"ok": False, "error": "daemon_not_running", "hint": "run: niura-gmail start"})
            return 1
    _print({"ok": True, "panel": _base_url(config) + "/panel", "url": _base_url(config)})
    return 0


def cmd_desktop(args: argparse.Namespace, config: Config) -> int:
    from .desktop import run

    return run(config)


def _home_writable(config: Config) -> Tuple[bool, str]:
    home = config.home
    try:
        existed = home.exists()
        home.mkdir(parents=True, exist_ok=True)
        if not existed:
            try:
                os.chmod(home, 0o700)
            except OSError:
                pass
        fd, path = tempfile.mkstemp(prefix=".quickstart-", dir=str(home))
        os.close(fd)
        os.unlink(path)
        return True, ""
    except OSError as exc:
        return False, "%s: %s" % (type(exc).__name__, str(exc)[:120])


def _desktop_launch_command(home: str) -> List[str]:
    executable = sys.executable
    if os.name == "nt" and executable:
        candidate = Path(executable).with_name("pythonw.exe")
        if candidate.is_file():
            executable = str(candidate)
    return [executable, "-m", "niura_gmail.desktop", "--home", home]


def cmd_quickstart(args: argparse.Namespace, config: Config) -> int:
    python_version = "%d.%d.%d" % sys.version_info[:3]
    python_ok = sys.version_info >= (3, 9)
    home_ok, home_err = _home_writable(config)
    checks: List[Dict[str, Any]] = [
        {"name": "python", "ok": python_ok, "detail": python_version + (" (>=3.9)" if python_ok else " (need >=3.9)")},
        {"name": "home", "ok": home_ok, "detail": str(config.home) + ("" if home_ok else " (%s)" % home_err)},
    ]
    daemon: Dict[str, Any] = {"running": False, "started": False}
    existing = _daemon_alive(config)
    if existing:
        pid = _read_pid(config)
        daemon = {
            "running": True,
            "started": False,
            "pid": pid if (pid and _pid_alive(pid)) else None,
            "version": existing.get("version"),
            "transport": existing.get("transport"),
        }
        checks.append({"name": "daemon", "ok": True, "detail": "already running v%s" % existing.get("version")})
    elif args.no_start:
        checks.append({"name": "daemon", "ok": True, "detail": "not running (--no-start)"})
    else:
        code, res = _start_daemon(config, wait=float(args.wait))
        if code == 0 and res.get("ok"):
            daemon = {
                "running": True,
                "started": bool(res.get("started")),
                "pid": res.get("pid"),
                "version": res.get("version"),
                "transport": res.get("transport"),
                "log": res.get("log"),
            }
            checks.append({"name": "daemon", "ok": True, "detail": "started v%s" % res.get("version")})
        else:
            daemon = {"running": False, "started": False, "error": res.get("error", "start_failed"), "log": res.get("log")}
            checks.append({"name": "daemon", "ok": False, "detail": "start failed: %s" % res.get("error", "start_failed")})
    panel_url = _base_url(config) + "/panel"
    sample_commands = [
        'niura-gmail-ctl enqueue --sender "Niura Gmail" --kind request --title "Hello from Niura" --body "Quickstart sample card" --dedupe-key quickstart-hello',
        "niura-gmail-ctl flush",
    ]
    sample_card = {
        "sender": "Niura Gmail",
        "kind": "request",
        "title": "Hello from Niura",
        "body": "Quickstart sample card",
        "dedupe_key": "quickstart-hello",
        "commands": sample_commands,
    }
    ok = python_ok and home_ok and all(bool(c["ok"]) for c in checks)
    desktop_launcher = ROOT / "bin" / "niura-gmail-desktop"
    desktop_available = desktop_launcher.is_file() or bool(shutil.which("niura-gmail-desktop"))
    desktop_info: Dict[str, Any] = {
        "requested": bool(getattr(args, "desktop", False)),
        "available": desktop_available,
        "launched": False,
    }
    if desktop_info["requested"] and ok:
        has_display = os.name == "nt" or sys.platform == "darwin" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if not has_display:
            desktop_info["error"] = "no_display"
            ok = False
        else:
            desktop_cmd = _desktop_launch_command(str(config.home))
            desktop_info["interpreter"] = os.path.basename(desktop_cmd[0])
            popen_kwargs: Dict[str, Any] = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "stdin": subprocess.DEVNULL,
                "cwd": str(ROOT),
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
            else:
                popen_kwargs["start_new_session"] = True
            try:
                desktop_proc = subprocess.Popen(desktop_cmd, **popen_kwargs)
                desktop_info["launched"] = True
                desktop_info["pid"] = desktop_proc.pid
                desktop_info["command"] = "niura-gmail-desktop --home %s" % config.home
            except Exception as exc:
                desktop_info["error"] = type(exc).__name__
                ok = False
    result: Dict[str, Any] = {
        "ok": ok,
        "version": __version__,
        "python": python_version,
        "home": str(config.home),
        "home_writable": home_ok,
        "daemon": daemon,
        "panel": panel_url,
        "desktop_command": "niura-gmail-desktop",
        "desktop": desktop_info,
        "sample_card": sample_card,
        "checks": checks,
        "docs": ["README.md", "docs/USER-GUIDE.md", "docs/APP.md"],
    }
    if not ok:
        if not python_ok:
            result["error"] = "python_too_old"
        elif not home_ok:
            result["error"] = "home_not_writable"
        elif not all(bool(c["ok"]) for c in checks):
            result["error"] = "daemon_start_failed"
        else:
            result["error"] = "desktop_launch_failed"
    if args.json:
        _print(result)
        return 0 if ok else 1
    print("Niura Gmail quickstart — v%s" % __version__)
    for check in checks:
        print("  [%s] %s: %s" % ("ok" if check["ok"] else "FAIL", check["name"], check["detail"]))
    print("  panel: %s" % panel_url)
    print("  desktop app: niura-gmail-desktop (native window, no console)")
    if desktop_info["requested"]:
        if desktop_info["launched"]:
            print("  desktop: launched pid=%s" % desktop_info.get("pid"))
        else:
            print("  desktop: launch failed (%s)" % desktop_info.get("error", "unknown"))
    print("  sample card (ready to send):")
    for command in sample_commands:
        print("    " + command)
    print("  docs: README.md · docs/USER-GUIDE.md · docs/APP.md")
    if not ok:
        print("Quickstart incomplete: %s" % result.get("error"))
        return 1
    print("Quickstart ready.")
    return 0


def cmd_oauth(args: argparse.Namespace, config: Config) -> int:
    from . import oauth

    token_path = Path(config.oauth_token_path).expanduser()
    if args.oauth_action == "start":
        if not args.client_json:
            _print({"ok": False, "error": "client_json_required"})
            return 2
        try:
            result = oauth.run_consent(
                Path(args.client_json),
                token_path,
                port=args.port,
                manual=args.manual,
                open_browser=not args.no_browser,
                timeout=args.timeout,
            )
        except Exception as exc:
            _print({"ok": False, "error": type(exc).__name__, "message": str(exc)[:200]})
            return 1
        _print(result)
        return 0
    if args.oauth_action == "status":
        result = oauth.token_status(token_path, check_remote=args.remote)
        _print(result)
        return 0 if result.get("ok") else 1
    if args.oauth_action == "logout":
        _print(oauth.logout(token_path))
        return 0
    _print({"ok": False, "error": "unknown_oauth_action"})
    return 2


def _versions_dir(config: Config) -> Path:
    d = config.home / "versions"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _current_version(config: Config) -> Optional[str]:
    vd = _versions_dir(config)
    link = vd / "current"
    if link.is_symlink():
        target = os.readlink(str(link))
        name = Path(target).name
        if name:
            return name
    pointer = vd / "current.json"
    try:
        data = json.loads(pointer.read_text(encoding="utf-8"))
        return str(data.get("version") or "") or None
    except (OSError, ValueError):
        return None


def _set_current(config: Config, version: str) -> None:
    vd = _versions_dir(config)
    target = vd / version
    if not target.is_dir():
        raise FileNotFoundError("version not installed: %s" % version)
    pointer = vd / "current.json"
    pointer.write_text(json.dumps({"version": version}, sort_keys=True) + "\n", encoding="utf-8")
    link = vd / "current"
    tmp_link = vd / ".current.tmp"
    try:
        if tmp_link.is_symlink() or tmp_link.exists():
            tmp_link.unlink()
        os.symlink(version, str(tmp_link))
        os.replace(str(tmp_link), str(link))
    except OSError:
        pass
    history_path = vd / "history.json"
    history: List[str] = []
    try:
        history = list(json.loads(history_path.read_text(encoding="utf-8")).get("history") or [])
    except (OSError, ValueError):
        history = []
    if not history or history[-1] != version:
        history.append(version)
    history = history[-20:]
    history_path.write_text(json.dumps({"history": history}, sort_keys=True) + "\n", encoding="utf-8")


def _version_key(name: str) -> Tuple[int, ...]:
    parts = re.findall(r"\d+", name)
    return tuple(int(p) for p in parts) if parts else (0,)


def _safe_extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for member in sorted(zf.namelist(), key=lambda s: s):
                if member.endswith("/"):
                    continue
                target = (dest / member).resolve()
                if not str(target).startswith(str(dest.resolve()) + os.sep):
                    raise ValueError("unsafe archive member: %s" % member)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                info = zf.getinfo(member)
                mode = (info.external_attr >> 16) & 0o777
                if mode:
                    os.chmod(target, mode | stat.S_IRUSR | stat.S_IWUSR)
    else:
        with tarfile.open(archive, "r:*") as tf:
            for member in sorted(tf.getmembers(), key=lambda m: m.name):
                if not member.isfile():
                    continue
                target = (dest / member.name).resolve()
                if not str(target).startswith(str(dest.resolve()) + os.sep):
                    raise ValueError("unsafe archive member: %s" % member.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(target, (member.mode & 0o777) | stat.S_IRUSR | stat.S_IWUSR)


TREE_IGNORE = ("__pycache__", ".git", ".pytest_cache", "dist", "build", ".staging")
RELEASE_DIRS = ("niura_gmail", "bin", "docs", "tools", "ops", "examples", "packaging")
RELEASE_FILES = (
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CODE_OF_CONDUCT.md",
    "LICENSE",
    "pyproject.toml",
    ".gitignore",
    "Dockerfile",
    "docker-compose.yml",
    "install.sh",
    "niura-gmail-app.pyw",
)


def _copy_release_tree(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in RELEASE_FILES:
        f = src / name
        if f.is_file():
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
    for d in RELEASE_DIRS:
        base = src / d
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(src)
            if any(part in TREE_IGNORE for part in rel.parts):
                continue
            if path.name.endswith((".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".log")):
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            try:
                os.chmod(target, 0o755 if (rel.parts[0] == "bin" or path.suffix in (".sh", ".py")) else 0o644)
            except OSError:
                pass


def _tree_manifest(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        rel_parts = path.relative_to(root).parts
        if any(part in TREE_IGNORE for part in rel_parts):
            continue
        if not path.is_file():
            continue
        if path.parent == root and path.name == "version.json":
            continue
        if path.name.endswith((".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".log")):
            continue
        h.update(path.relative_to(root).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _detect_version(root: Path) -> str:
    init = root / "niura_gmail" / "__init__.py"
    try:
        text = init.read_text(encoding="utf-8")
        m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
        if m:
            return m.group(1)
    except OSError:
        pass
    return "unknown"


def cmd_versions(args: argparse.Namespace, config: Config) -> int:
    vd = _versions_dir(config)
    action = args.versions_action
    if action == "list":
        installed = sorted([p.name for p in vd.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")], key=_version_key)
        current = _current_version(config)
        _print(
            {
                "ok": True,
                "versions_dir": str(vd),
                "current": current,
                "versions": [{"version": v, "path": str(vd / v), "current": v == current} for v in installed],
                "data_dir": str(config.home),
            }
        )
        return 0
    if action in ("install", "reinstall"):
        if not args.archive:
            _print({"ok": False, "error": "archive_required"})
            return 2
        archive = Path(args.archive).expanduser()
        if not archive.exists():
            _print({"ok": False, "error": "archive_not_found", "path": str(archive)})
            return 2
        staging = vd / ".staging"
        if staging.exists():
            shutil.rmtree(staging)
        detected = None
        if archive.is_dir():
            detected = _detect_version(archive)
            version_hint = args.version or detected or "unknown"
            root = staging / ("niura-gmail-%s" % version_hint)
            _copy_release_tree(archive, root)
            roots = [root]
        else:
            try:
                _safe_extract(archive, staging)
            except (ValueError, tarfile.TarError, zipfile.BadZipFile, OSError) as exc:
                shutil.rmtree(staging, ignore_errors=True)
                _print({"ok": False, "error": "unsafe_archive", "message": type(exc).__name__})
                return 2
            roots = [p for p in staging.iterdir() if p.is_dir()]
        app_root = roots[0] if len(roots) == 1 else staging
        if len(roots) == 1:
            m = re.match(r"^niura-gmail-(.+)$", roots[0].name)
            if m:
                detected = m.group(1)
        version = args.version or detected or _detect_version(app_root)
        if not re.match(r"^[A-Za-z0-9._+-]+$", version):
            shutil.rmtree(staging)
            _print({"ok": False, "error": "invalid_version", "version": version})
            return 2
        target = vd / version
        existed = target.exists()
        if existed and action == "install" and not args.force:
            same = _tree_manifest(app_root) == _tree_manifest(target)
            shutil.rmtree(staging)
            if same:
                _print(
                    {
                        "ok": True,
                        "action": "install",
                        "version": version,
                        "path": str(target),
                        "already_installed": True,
                        "current": _current_version(config),
                    }
                )
                return 0
            _print({"ok": False, "error": "version_exists", "version": version, "hint": "use reinstall or switch"})
            return 1
        if existed:
            shutil.rmtree(target)
        shutil.move(str(app_root), str(target))
        if staging.exists():
            shutil.rmtree(staging)
        manifest = target / "version.json"
        manifest.write_text(json.dumps({"version": version, "archive": archive.name}, sort_keys=True) + "\n", encoding="utf-8")
        previous = _current_version(config)
        switched = False
        if previous is None or args.activate:
            _set_current(config, version)
            switched = True
        _print(
            {
                "ok": True,
                "action": action,
                "version": version,
                "path": str(target),
                "replaced": existed,
                "current": _current_version(config),
                "switched": switched,
                "data_dir": str(config.home),
            }
        )
        return 0
    if action == "switch":
        if not args.version:
            _print({"ok": False, "error": "version_required"})
            return 2
        try:
            _set_current(config, args.version)
        except FileNotFoundError:
            _print({"ok": False, "error": "version_not_installed", "version": args.version})
            return 1
        _print({"ok": True, "action": "switch", "current": args.version, "data_dir": str(config.home)})
        return 0
    if action == "rollback":
        history_path = vd / "history.json"
        try:
            history = list(json.loads(history_path.read_text(encoding="utf-8")).get("history") or [])
        except (OSError, ValueError):
            history = []
        current = _current_version(config)
        previous = None
        for candidate in reversed(history):
            if candidate != current and (vd / candidate).is_dir():
                previous = candidate
                break
        if not previous:
            _print({"ok": False, "error": "no_previous_version"})
            return 1
        _set_current(config, previous)
        _print({"ok": True, "action": "rollback", "current": previous, "data_dir": str(config.home)})
        return 0
    if action == "remove":
        if not args.version:
            _print({"ok": False, "error": "version_required"})
            return 2
        if args.version == _current_version(config):
            _print({"ok": False, "error": "cannot_remove_current"})
            return 1
        target = vd / args.version
        if not target.is_dir():
            _print({"ok": False, "error": "version_not_installed"})
            return 1
        shutil.rmtree(target)
        _print({"ok": True, "action": "remove", "version": args.version})
        return 0
    _print({"ok": False, "error": "unknown_versions_action"})
    return 2


def cmd_spool(args: argparse.Namespace, config: Config) -> int:
    if args.spool_action == "purge":
        result = _http(config, "POST", "/v1/spool/purge", {}, timeout=30.0)
        if result is not None and result.get("ok"):
            _print(result)
            return 0
        svc = NiuraService(config)
        _print({"ok": True, **svc.purge_spool()})
        return 0
    if args.spool_action == "cleanup":
        body = {}
        if getattr(args, "grace", None) is not None:
            body["grace_seconds"] = args.grace
        dry_run = bool(getattr(args, "dry_run", False))
        if dry_run:
            body["dry_run"] = True
        result = _http(config, "POST", "/v1/spool/cleanup", body, timeout=30.0)
        if result is not None and result.get("ok"):
            _print(result)
            return 0
        svc = NiuraService(config)
        _print({"ok": True, **svc.cleanup_orphans(grace_seconds=getattr(args, "grace", None), dry_run=dry_run)})
        return 0
    result = _http(config, "GET", "/v1/spool", timeout=3.0)
    if result is not None and result.get("ok"):
        _print(result)
        return 0
    svc = NiuraService(config)
    _print({"ok": True, **svc.spool_status()})
    return 0


def _spool_key_status(args: argparse.Namespace, config: Config) -> int:
    home = Path(config.home).expanduser()
    configured = (config.spool_key_file or "").strip()
    file_info: Dict[str, Any] = {"configured": bool(configured), "path": None, "exists": False, "valid": False}
    if configured:
        path = Path(configured).expanduser().resolve()
        file_info["path"] = str(path)
        if path.exists():
            st = path.stat()
            file_info.update({"exists": True, "mode": oct(stat.S_IMODE(st.st_mode)), "bytes": st.st_size})
            try:
                from .spool_crypto import load_key

                key = load_key(path)
                file_info["valid"] = True
                file_info["key_bytes"] = len(key)
                file_info["mode_ok"] = stat.S_IMODE(st.st_mode) == 0o600
            except ValueError as exc:
                file_info["error"] = str(exc)
        else:
            file_info["error"] = "key_file_missing"
    daemon_info: Dict[str, Any] = {"reachable": False}
    status_res = _http(config, "GET", "/v1/status", timeout=3.0)
    if status_res is not None and status_res.get("ok"):
        daemon_info = {
            "reachable": True,
            "version": status_res.get("version"),
            "transport": status_res.get("transport"),
            "spool_encrypted": status_res.get("spool_encrypted"),
        }
    elif file_info.get("valid") or not configured:
        try:
            svc = NiuraService(config)
            direct = svc.status()
            daemon_info = {
                "reachable": False,
                "source": "direct",
                "version": direct.get("version"),
                "spool_encrypted": direct.get("spool_encrypted"),
            }
        except Exception as exc:
            daemon_info["error"] = type(exc).__name__
    if not configured:
        state = "disabled"
    elif not file_info["valid"]:
        state = "invalid"
    elif daemon_info.get("spool_encrypted") is True:
        state = "enabled"
    else:
        state = "configured_not_active"
    ok = state != "invalid"
    result = {
        "ok": ok,
        "action": "spool_key_status",
        "state": state,
        "home": str(home),
        "file": file_info,
        "daemon": daemon_info,
    }
    if getattr(args, "json", False):
        _print(result)
        return 0 if ok else 1
    if not configured:
        print("spool key: disabled (NIURA_SPOOL_KEY_FILE not set; plaintext spool 0600)")
    elif not file_info["exists"]:
        print("spool key: MISSING at %s" % file_info["path"])
    elif not file_info["valid"]:
        print("spool key: INVALID at %s (%s)" % (file_info["path"], file_info.get("error", "unknown")))
    else:
        print(
            "spool key: %s (mode %s, %d bytes, valid%s)"
            % (file_info["path"], file_info.get("mode"), file_info.get("bytes", 0), "" if file_info.get("mode_ok") else ", WARNING mode is not 0600")
        )
    if daemon_info.get("reachable"):
        print(
            "daemon: reachable version=%s spool_encrypted=%s"
            % (daemon_info.get("version"), "true" if daemon_info.get("spool_encrypted") else "false")
        )
    elif "spool_encrypted" in daemon_info:
        print(
            "daemon: unreachable (direct read) spool_encrypted=%s"
            % ("true" if daemon_info.get("spool_encrypted") else "false")
        )
    else:
        print("daemon: unreachable")
    print("state: %s" % state)
    return 0 if ok else 1


def cmd_spool_key(args: argparse.Namespace, config: Config) -> int:
    action = getattr(args, "spool_key_action", "")
    if action == "status":
        return _spool_key_status(args, config)
    if action != "init":
        _print({"ok": False, "error": "unknown_spool_key_action"})
        return 2
    home = Path(config.home).expanduser()
    target = Path(args.path).expanduser().resolve() if getattr(args, "path", None) else (home / "spool.key").resolve()
    if os.path.lexists(str(target)):
        _print(
            {
                "ok": False,
                "error": "key_exists",
                "path": str(target),
                "message": "refusing to overwrite existing spool key; choose another --path or remove it explicitly",
            }
        )
        return 1
    created_parent = False
    try:
        if not target.parent.exists():
            target.parent.mkdir(parents=True, mode=0o700)
            created_parent = True
            try:
                os.chmod(target.parent, 0o700)
            except OSError:
                pass
        key_hex = ssl.RAND_bytes(32).hex()
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, (key_hex + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(target, 0o600)
        from .spool_crypto import load_key

        load_key(target)
    except FileExistsError:
        _print({"ok": False, "error": "key_exists", "path": str(target)})
        return 1
    except Exception as exc:
        _print({"ok": False, "error": "key_write_failed", "path": str(target), "message": type(exc).__name__})
        return 1
    mode = oct(stat.S_IMODE(os.stat(target).st_mode))
    env_line = "NIURA_SPOOL_KEY_FILE=%s" % target
    result = {
        "ok": True,
        "action": "spool_key_init",
        "created": True,
        "path": str(target),
        "mode": mode,
        "bytes": len(key_hex) + 1,
        "parent_created": created_parent,
        "env_line": env_line,
        "next": [
            "append env_line to %s (mode 0600)" % (home / "config.env"),
            "niura-gmail restart --wait",
            "niura-gmail-ctl doctor --brief",
        ],
    }
    if getattr(args, "json", False):
        _print(result)
        return 0
    print("created spool key: %s (mode %s)" % (target, mode))
    print("add to config.env: %s" % env_line)
    print("then: niura-gmail restart --wait && niura-gmail-ctl doctor --brief")
    return 0


def cmd_labels(args: argparse.Namespace, config: Config) -> int:
    result = _http(config, "GET", "/v1/labels", timeout=10.0)
    if result is not None:
        _print(result)
        return 0 if result.get("ok") else 1
    svc = NiuraService(config)
    _print({"ok": True, **svc.labels()})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="niura-gmail", description="Niura Gmail deterministic app")
    parser.add_argument("--home", default=None, help="NIURA_HOME override")
    parser.add_argument("--profile", default=None, help="account profile name (home under NIURA_PROFILES_DIR)")
    parser.add_argument("--version", action="version", version="niura-gmail " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="start the daemon in the background")
    p_start.add_argument("--host", default=None)
    p_start.add_argument("--port", type=int, default=None)
    p_start.add_argument("--transport", default=None)
    p_start.add_argument("--wait", type=float, default=10.0)

    p_stop = sub.add_parser("stop", help="stop the background daemon")
    p_stop.add_argument("--wait", type=float, default=10.0)

    p_restart = sub.add_parser("restart", help="restart the daemon")
    p_restart.add_argument("--host", default=None)
    p_restart.add_argument("--port", type=int, default=None)
    p_restart.add_argument("--transport", default=None)
    p_restart.add_argument("--wait", type=float, default=10.0)

    sub.add_parser("status", help="show daemon, queue, quota and alerts")

    p_daemon = sub.add_parser("daemon", help="run the daemon in the foreground")
    p_daemon.add_argument("--host", default=None)
    p_daemon.add_argument("--port", type=int, default=None)
    p_daemon.add_argument("--transport", default=None)

    p_panel = sub.add_parser("panel", help="print the local panel URL (optionally start daemon)")
    p_panel.add_argument("--start", action="store_true")

    sub.add_parser("desktop", help="open the native desktop app window (no console)")

    p_qs = sub.add_parser("quickstart", help="check setup, start daemon, print panel URL + ready sample card")
    p_qs.add_argument("--no-start", action="store_true", help="skip starting the daemon")
    p_qs.add_argument("--wait", type=float, default=10.0, help="seconds to wait for daemon startup")
    p_qs.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p_qs.add_argument("--desktop", action="store_true", help="open the native desktop window after setup")

    p_oauth = sub.add_parser("oauth", help="connect Gmail via native OAuth (Desktop flow)")
    oauth_sub = p_oauth.add_subparsers(dest="oauth_action", required=True)
    p_os = oauth_sub.add_parser("start", help="run consent flow and write token file")
    p_os.add_argument("--client-json", required=True, help="Google OAuth Desktop client JSON")
    p_os.add_argument("--port", type=int, default=8791)
    p_os.add_argument("--manual", action="store_true", help="paste redirect URL instead of loopback")
    p_os.add_argument("--no-browser", action="store_true")
    p_os.add_argument("--timeout", type=float, default=300.0)
    p_ostat = oauth_sub.add_parser("status", help="show token status")
    p_ostat.add_argument("--remote", action="store_true", help="verify against Gmail profile API")
    oauth_sub.add_parser("logout", help="remove the token file")

    p_ver = sub.add_parser("versions", help="manage installed app versions")
    ver_sub = p_ver.add_subparsers(dest="versions_action", required=True)
    ver_sub.add_parser("list", help="list installed versions")
    for name in ("install", "reinstall"):
        p_vi = ver_sub.add_parser(name, help="%s a version from a release archive" % name)
        p_vi.add_argument("--archive", required=True)
        p_vi.add_argument("--version", default=None)
        p_vi.add_argument("--activate", action="store_true")
        p_vi.add_argument("--force", action="store_true")
    p_vs = ver_sub.add_parser("switch", help="switch current version")
    p_vs.add_argument("version")
    ver_sub.add_parser("rollback", help="rollback to previous version")
    p_vr = ver_sub.add_parser("remove", help="remove an installed version")
    p_vr.add_argument("version")

    p_sk = sub.add_parser("spool-key", help="manage the optional ZDR spool encryption key")
    sk_sub = p_sk.add_subparsers(dest="spool_key_action", required=True)
    p_ski = sk_sub.add_parser("init", help="generate a new 0600 spool key (never overwrites)")
    p_ski.add_argument("--path", default=None, help="key file path (default $NIURA_HOME/spool.key)")
    p_ski.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p_sks = sk_sub.add_parser("status", help="show key file + daemon encryption state (never prints the key)")
    p_sks.add_argument("--json", action="store_true", help="print machine-readable JSON")

    p_spool = sub.add_parser("spool", help="inspect or purge the ZDR spool")
    spool_sub = p_spool.add_subparsers(dest="spool_action", required=True)
    spool_sub.add_parser("status", help="show spool files/bytes and limits")
    spool_sub.add_parser("purge", help="shred all pending spool payloads")
    p_sc = spool_sub.add_parser("cleanup", help="shred orphaned spool files older than grace")
    p_sc.add_argument("--grace", type=float, default=None, help="grace seconds (default config)")
    p_sc.add_argument("--dry-run", action="store_true", help="report what would be shredded without deleting anything")

    sub.add_parser("labels", help="show Niura/* Gmail label status")

    p_profiles = sub.add_parser("profiles", help="list/create account profiles")
    prof_sub = p_profiles.add_subparsers(dest="profiles_action", required=True)
    prof_sub.add_parser("list", help="list profiles and their NIURA_HOME paths")
    p_pc = prof_sub.add_parser("create", help="create a profile directory (0700)")
    p_pc.add_argument("name")
    return parser


DELEGATED = {
    "enqueue": "enqueue",
    "mail": "mail",
    "flush": "flush",
    "quota": "quota",
    "replay": "replay",
    "poll": "poll",
    "doctor": "doctor",
}


def _cmd_profiles(args: argparse.Namespace) -> int:
    root = profiles_root()
    action = args.profiles_action
    if action == "list":
        root.mkdir(parents=True, exist_ok=True)
        items = []
        for child in sorted(root.iterdir(), key=lambda p: p.name):
            if child.is_dir() and not child.name.startswith(".") and child.name != "current":
                items.append({"name": child.name, "home": str(child)})
        _print({"ok": True, "profiles_root": str(root), "profiles": items})
        return 0
    if action == "create":
        try:
            name = normalize_profile(args.name)
        except ValueError as exc:
            _print({"ok": False, "error": "invalid_profile", "message": str(exc)})
            return 2
        home = root / name
        home.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, 0o700)
            os.chmod(home, 0o700)
        except OSError:
            pass
        _print({"ok": True, "action": "profile_create", "name": name, "home": str(home)})
        return 0
    _print({"ok": False, "error": "unknown_profiles_action"})
    return 2


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in DELEGATED:
        from .cli import main as cli_main

        return cli_main(argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "command", "") == "profiles":
        return _cmd_profiles(args)
    spool_key_status = getattr(args, "command", "") == "spool-key" and getattr(args, "spool_key_action", "") == "status"
    try:
        config = Config.load(
            home=args.home,
            env=env_for_profile(getattr(args, "profile", None)),
            validate_spool_key=not spool_key_status,
        )
    except ValueError as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return 2
    handlers = {
        "start": cmd_start,
        "stop": cmd_stop,
        "restart": cmd_restart,
        "status": cmd_status,
        "daemon": cmd_daemon,
        "panel": cmd_panel,
        "desktop": cmd_desktop,
        "quickstart": cmd_quickstart,
        "oauth": cmd_oauth,
        "versions": cmd_versions,
        "spool": cmd_spool,
        "spool-key": cmd_spool_key,
        "labels": cmd_labels,
    }
    return handlers[args.command](args, config)


if __name__ == "__main__":
    raise SystemExit(main())
