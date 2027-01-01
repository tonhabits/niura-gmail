"""Niura Gmail desktop app: native window (GTK/WebKit2) with no console.

Double-click launches the app, starts the local daemon when needed, embeds the
local panel in a desktop window, and keeps a clear log at ``$NIURA_HOME/logs/desktop.log``.
When GTK/WebKit2 is unavailable it falls back to an app-style browser window
(Edge ``--app`` on Windows) and shows an explicit dialog + log on failure.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from .app import _base_url, _daemon_alive, _log_dir
from .config import Config, env_for_profile

ROOT = Path(__file__).resolve().parent.parent
ICON_CANDIDATES = (
    "docs/assets/icon-256.png",
    "docs/assets/icon-512.png",
    "docs/assets/icon.svg",
    "docs/assets/icon.ico",
)


def _icon_path(root: Optional[Path] = None) -> Optional[Path]:
    base = Path(root) if root is not None else ROOT
    for rel in ICON_CANDIDATES:
        path = base / rel
        if path.is_file():
            return path
    return None


def _setup_logging(config: Config) -> tuple[logging.Logger, Path]:
    log_dir = _log_dir(config)
    log_path = log_dir / "desktop.log"
    logger = logging.getLogger("niura_gmail.desktop")
    logger.setLevel(logging.INFO)
    for handler in list(logger.handlers):
        if getattr(handler, "_niura_desktop", False):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    try:
        fh = logging.FileHandler(str(log_path), encoding="utf-8")
        fh.setFormatter(formatter)
        fh._niura_desktop = True  # type: ignore[attr-defined]
        logger.addHandler(fh)
        try:
            os.chmod(log_path, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(formatter)
        sh._niura_desktop = True  # type: ignore[attr-defined]
        logger.addHandler(sh)
    logger.propagate = False
    return logger, log_path


def _daemon_tail(config: Config, limit: int = 800) -> str:
    path = _log_dir(config) / "daemon.log"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-limit:].strip()


def _ensure_daemon(config: Config, logger: logging.Logger, timeout: float = 12.0) -> Optional[Dict[str, Any]]:
    health = _daemon_alive(config)
    if health:
        logger.info("daemon already running version=%s", health.get("version"))
        return health
    cmd = [
        sys.executable,
        "-m",
        "niura_gmail.app",
        "--home",
        str(config.home),
        "start",
        "--wait",
        str(timeout),
    ]
    logger.info("starting daemon: %s", " ".join(cmd))
    start_log = _log_dir(config) / "desktop-daemon-start.log"
    rc: Optional[int] = None
    try:
        with open(start_log, "w", encoding="utf-8") as fh:
            proc = subprocess.run(
                cmd,
                cwd=str(ROOT),
                stdout=fh,
                stderr=subprocess.STDOUT,
                timeout=timeout + 10.0,
            )
            rc = proc.returncode
    except Exception as exc:
        logger.error("daemon start command failed: %s: %s", type(exc).__name__, str(exc)[:200])
        return None
    deadline = time.time() + timeout
    while time.time() < deadline:
        health = _daemon_alive(config)
        if health:
            logger.info("daemon started version=%s", health.get("version"))
            return health
        time.sleep(0.2)
    logger.error("daemon did not become healthy rc=%s start_log=%s", rc, start_log)
    return None


def _load_gtk_webkit():
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gtk
    except Exception as exc:
        return None, None, None, None, "gtk_unavailable: %s" % str(exc)[:160]
    webkit = None
    webkit_error = ""
    for version in ("4.1", "4.0"):
        try:
            gi.require_version("WebKit2", version)
            from gi.repository import WebKit2 as webkit  # type: ignore[no-redef]

            break
        except Exception as exc:
            webkit = None
            webkit_error = str(exc)[:160]
    return Gtk, Gdk, None, webkit, webkit_error


def _show_error(title: str, message: str, logger: logging.Logger) -> None:
    logger.error("%s: %s", title, message)
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
        except Exception:
            pass
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        dialog = Gtk.MessageDialog(
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=title,
        )
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()
        return
    except Exception:
        pass
    for cmd in (
        ["zenity", "--error", "--title", title, "--text", message],
        ["kdialog", "--error", message, "--title", title],
    ):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, timeout=20)
                return
            except Exception:
                pass


def _find_edge() -> Optional[str]:
    for name in ("msedge", "msedge.exe", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def _open_browser(url: str, logger: logging.Logger) -> bool:
    logger.info("opening panel in app-style browser: %s", url)
    try:
        if os.name == "nt":
            edge = _find_edge()
            if edge:
                subprocess.Popen(
                    [edge, "--app=" + url, "--window-size=1280,900"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                logger.info("opened Edge app window: %s", edge)
                return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception as exc:
        logger.warning("browser launcher failed: %s: %s", type(exc).__name__, str(exc)[:160])
    try:
        return bool(webbrowser.open(url))
    except Exception as exc:
        logger.error("webbrowser fallback failed: %s: %s", type(exc).__name__, str(exc)[:160])
        return False


def _run_gtk(
    config: Config,
    logger: logging.Logger,
    log_path: Path,
    icon: Optional[Path],
    panel_url: str,
) -> Optional[int]:
    Gtk, Gdk, _GLib, WebKit2, webkit_error = _load_gtk_webkit()
    if Gtk is None or WebKit2 is None:
        logger.warning("GTK/WebKit2 unavailable (%s); using browser fallback", webkit_error or "no gtk")
        return None
    win = Gtk.Window(title="Niura Gmail")
    win.set_default_size(1280, 900)
    try:
        win.set_wmclass("niura-gmail-desktop", "Niura Gmail")
    except Exception:
        pass
    try:
        win.set_position(Gtk.WindowPosition.CENTER)
    except Exception:
        pass
    if icon is not None:
        try:
            win.set_icon_from_file(str(icon))
        except Exception as exc:
            logger.warning("window icon failed: %s: %s", type(exc).__name__, str(exc)[:120])
    web = WebKit2.WebView()
    try:
        settings = web.get_settings()
        settings.set_enable_javascript(True)
        settings.set_enable_developer_extras(False)
    except Exception as exc:
        logger.warning("webview settings failed: %s", type(exc).__name__)
    if config.api_token:
        try:
            ucm = web.get_user_content_manager()
            script = WebKit2.UserScript.new(
                "try{localStorage.setItem('niura_token', %s);}catch(e){}" % json.dumps(config.api_token),
                WebKit2.UserContentInjectedFrames.TOP_FRAME,
                WebKit2.UserScriptInjectionTime.START,
                None,
                None,
            )
            ucm.add_script(script)
        except Exception as exc:
            logger.warning("token injection failed: %s", type(exc).__name__)

    def on_load_changed(widget, event) -> None:
        try:
            if event == WebKit2.LoadEvent.FINISHED:
                logger.info("panel loaded: %s", widget.get_uri())
            elif event == WebKit2.LoadEvent.COMMITTED:
                logger.info("panel load committed: %s", widget.get_uri())
        except Exception:
            logger.info("panel load event: %s", event)

    def on_terminated(widget, reason) -> None:
        logger.error("web process terminated: %s", reason)
        _show_error(
            "Niura Gmail",
            "Panel renderer berhenti (%s). Log: %s" % (reason, log_path),
            logger,
        )

    def on_key(widget, event) -> bool:
        try:
            keyval = event.keyval
            state = event.state & Gtk.accelerator_get_default_mod_mask()
            if keyval == Gdk.KEY_F5 or (keyval == Gdk.KEY_r and state == Gdk.ModifierType.CONTROL_MASK):
                web.reload()
                return True
            if keyval == Gdk.KEY_q and state == Gdk.ModifierType.CONTROL_MASK:
                win.close()
                return True
        except Exception:
            pass
        return False

    try:
        web.connect("load-changed", on_load_changed)
        web.connect("web-process-terminated", on_terminated)
    except Exception as exc:
        logger.warning("webview signal connect failed: %s", type(exc).__name__)

    def on_delete(widget, event) -> bool:
        logger.info("desktop window closed")
        try:
            Gtk.main_quit()
        except Exception:
            pass
        return False

    win.connect("key-press-event", on_key)
    win.connect("delete-event", on_delete)
    win.add(web)
    win.show_all()
    logger.info("desktop window opening url=%s icon=%s", panel_url, icon)
    web.load_uri(panel_url)
    Gtk.main()
    return 0


def run(config: Config, logger: Optional[logging.Logger] = None, log_path: Optional[Path] = None) -> int:
    if logger is None or log_path is None:
        logger, log_path = _setup_logging(config)
    icon = _icon_path()
    if icon is None:
        logger.warning("icon assets not found under docs/assets (window icon skipped)")
    health = _ensure_daemon(config, logger)
    if not health:
        message = "Daemon Niura Gmail gagal start.\nLog: %s" % (_log_dir(config) / "daemon.log")
        tail = _daemon_tail(config)
        if tail:
            message += "\n\n" + tail
        _show_error("Niura Gmail — gagal start", message, logger)
        return 1
    panel_url = _base_url(config) + "/panel"
    logger.info(
        "desktop app v%s daemon=%s url=%s icon=%s",
        __version__,
        health.get("version"),
        panel_url,
        icon,
    )
    try:
        code = _run_gtk(config, logger, log_path, icon, panel_url)
    except Exception as exc:
        logger.exception("GTK desktop window failed: %s", type(exc).__name__)
        code = None
    if code is not None:
        return code
    if _open_browser(panel_url, logger):
        return 0
    _show_error(
        "Niura Gmail",
        "Tidak bisa membuka jendela desktop (GTK/WebKit2 tidak tersedia) dan browser gagal dibuka.\nLog: %s" % log_path,
        logger,
    )
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="niura-gmail-desktop", description="Niura Gmail desktop app")
    parser.add_argument("--home", default=None, help="NIURA_HOME override")
    parser.add_argument("--profile", default=None, help="account profile name")
    parser.add_argument("--version", action="version", version="niura-gmail-desktop " + __version__)
    parser.add_argument("--check", action="store_true", help="print desktop diagnostics JSON and exit")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    logger: Optional[logging.Logger] = None
    try:
        config = Config.load(home=args.home, env=env_for_profile(args.profile))
    except ValueError as exc:
        _show_error("Niura Gmail", "Konfigurasi tidak valid: %s" % exc, logging.getLogger("niura_gmail.desktop"))
        return 2
    logger, log_path = _setup_logging(config)
    if args.check:
        icon = _icon_path()
        health = _daemon_alive(config)
        print(
            json.dumps(
                {
                    "ok": True,
                    "version": __version__,
                    "home": str(config.home),
                    "panel": _base_url(config) + "/panel",
                    "daemon_running": bool(health),
                    "daemon_version": (health or {}).get("version"),
                    "icon": str(icon) if icon is not None else None,
                    "log": str(log_path),
                },
                sort_keys=True,
            )
        )
        return 0
    try:
        return run(config, logger, log_path)
    except Exception as exc:
        logger.exception("desktop app crashed: %s", type(exc).__name__)
        _show_error(
            "Niura Gmail — error",
            "Aplikasi desktop mengalami error: %s: %s\nLog: %s" % (type(exc).__name__, str(exc)[:300], log_path),
            logger,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
