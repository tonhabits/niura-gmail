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
from .app import (
    _base_url,
    _current_version,
    _daemon_alive,
    _http,
    _log_dir,
    _pid_alive,
    _read_pid,
    _set_current,
    _version_key,
    _versions_dir,
)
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
    try:
        from gi.repository import GLib
    except Exception:
        GLib = None
    return Gtk, Gdk, GLib, webkit, webkit_error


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


def _header_subtitle(health: Optional[Dict[str, Any]]) -> str:
    health = health or {}
    daemon_version = health.get("version") or "offline"
    transport = health.get("transport") or "unknown"
    text = "desktop v%s · daemon v%s · %s" % (__version__, daemon_version, transport)
    pending = health.get("pending")
    if isinstance(pending, int) and not isinstance(pending, bool) and pending > 0:
        text += " · pending %d" % pending
    if health.get("draining") is True:
        text += " · draining"
    return text


def _diag_bool(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return "unknown"


def _diag_num(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "unknown"
    return str(value)


def _diagnostics_text(config: Config, log_path: Path, health: Optional[Dict[str, Any]] = None) -> str:
    health = health or _daemon_alive(config) or {}
    status = _http(config, "GET", "/v1/status", timeout=2.0) or {}
    spool_encrypted = status.get("spool_encrypted")
    if spool_encrypted is None:
        info = _http(config, "GET", "/v1/info", timeout=2.0) or {}
        spool_encrypted = info.get("spool_encrypted")
    if spool_encrypted is True:
        enc_text = "true"
    elif spool_encrypted is False:
        enc_text = "false"
    else:
        enc_text = "unknown"
    queue = status.get("queue") or {}
    by_status = queue.get("by_status") or {}
    worker = status.get("worker") or health.get("worker") or {}
    draining = status.get("draining")
    if draining is None:
        draining = health.get("draining")
    lines = [
        "Niura Gmail diagnostics",
        "desktop_version=%s" % __version__,
        "daemon_version=%s" % (health.get("version") or status.get("version") or "offline"),
        "transport=%s" % (health.get("transport") or status.get("transport") or "unknown"),
        "spool_encrypted=%s" % enc_text,
        "queue_pending=%s" % _diag_num(queue.get("pending")),
        "queue_failed=%s" % _diag_num(by_status.get("failed")),
        "draining=%s" % _diag_bool(draining),
        "worker_tick_age_s=%s" % _diag_num(worker.get("tick_age_s")),
        "worker_last_tick_duration_s=%s" % _diag_num(worker.get("last_tick_duration_s")),
        "worker_draining=%s" % _diag_bool(worker.get("draining")),
        "home=%s" % config.home,
        "log=%s" % log_path,
        "panel=%s" % (_base_url(config) + "/panel"),
    ]
    return "\n".join(lines)


def _logs_tail(config: Config, log_path: Path, limit: int = 4000) -> str:
    parts: List[str] = []
    for title, path in (("desktop.log", log_path), ("daemon.log", _log_dir(config) / "daemon.log")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = "(not found)"
        parts.append("=== %s (%s) ===\n%s" % (title, path, text[-limit:].strip() or "(empty)"))
    return "\n\n".join(parts)


def _versions_summary(config: Config) -> Dict[str, Any]:
    vd = _versions_dir(config)
    current = _current_version(config)
    installed = sorted(
        [p.name for p in vd.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")],
        key=_version_key,
    )
    return {
        "current": current,
        "versions": [
            {"version": v, "path": str(vd / v), "current": v == current}
            for v in installed
        ],
        "data_dir": str(config.home),
    }


def _switch_version(config: Config, version: str, logger: logging.Logger) -> Dict[str, Any]:
    try:
        _set_current(config, version)
    except FileNotFoundError:
        logger.warning("action switch_version failed version=%s error=version_not_installed", version)
        return {"ok": False, "error": "version_not_installed", "version": version}
    logger.info("action switch_version current=%s", version)
    return {"ok": True, "current": version, "data_dir": str(config.home)}


def _rollback_version(config: Config, logger: logging.Logger) -> Dict[str, Any]:
    vd = _versions_dir(config)
    history: List[str] = []
    try:
        history = list(json.loads((vd / "history.json").read_text(encoding="utf-8")).get("history") or [])
    except (OSError, ValueError):
        history = []
    current = _current_version(config)
    previous = None
    for candidate in reversed(history):
        if candidate != current and (vd / candidate).is_dir():
            previous = candidate
            break
    if not previous:
        logger.info("action rollback_version skipped: no_previous_version current=%s", current)
        return {"ok": False, "error": "no_previous_version"}
    _set_current(config, previous)
    logger.info("action rollback_version current=%s", previous)
    return {"ok": True, "current": previous, "data_dir": str(config.home)}


def _restart_daemon(config: Config, logger: logging.Logger, timeout: float = 12.0) -> Dict[str, Any]:
    pid = _read_pid(config)
    if not pid or not _pid_alive(pid):
        logger.warning("restart skipped: no live pid file at %s", config.home / "run" / "niura-gmaild.pid")
        return {
            "ok": False,
            "error": "no_pid_file",
            "message": "Daemon berjalan tanpa pid file (mis. dikelola systemd); restart lewat service manager.",
        }
    cmd = [sys.executable, "-m", "niura_gmail.app", "--home", str(config.home), "restart", "--wait", str(timeout)]
    logger.info("restarting daemon: %s", " ".join(cmd))
    restart_log = _log_dir(config) / "desktop-restart.log"
    rc: Optional[int] = None
    try:
        with open(restart_log, "w", encoding="utf-8") as fh:
            proc = subprocess.run(cmd, cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT, timeout=timeout + 12.0)
            rc = proc.returncode
    except Exception as exc:
        logger.error("restart command failed: %s: %s", type(exc).__name__, str(exc)[:200])
        return {"ok": False, "error": "restart_failed", "log": str(restart_log)}
    deadline = time.time() + timeout
    health = None
    while time.time() < deadline:
        health = _daemon_alive(config)
        if health:
            break
        time.sleep(0.2)
    if not health:
        logger.error("daemon not healthy after restart rc=%s log=%s", rc, restart_log)
        return {"ok": False, "error": "restart_failed", "rc": rc, "log": str(restart_log)}
    logger.info("daemon restarted version=%s pid=%s", health.get("version"), _read_pid(config))
    return {"ok": True, "version": health.get("version"), "transport": health.get("transport"), "pid": _read_pid(config)}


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
    Gtk, Gdk, GLib, WebKit2, webkit_error = _load_gtk_webkit()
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
    health = _daemon_alive(config)
    base_subtitle = _header_subtitle(health)
    header = Gtk.HeaderBar()
    header.set_show_close_button(True)
    header.set_title("Niura Gmail")
    header.set_subtitle(base_subtitle)
    win.set_titlebar(header)

    def flash(message: str) -> None:
        try:
            header.set_subtitle(message)
        except Exception:
            return
        if GLib is not None:
            def restore() -> bool:
                try:
                    header.set_subtitle(base_subtitle)
                except Exception:
                    pass
                return False
            GLib.timeout_add(2600, restore)

    def on_reload_clicked(_button) -> None:
        logger.info("action reload")
        web.reload()
        flash("Reloaded panel")

    def on_copy_url_clicked(_button) -> None:
        try:
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clipboard.set_text(panel_url, -1)
            clipboard.store()
            logger.info("action copy_url url=%s", panel_url)
            flash("Copied panel URL")
        except Exception as exc:
            logger.warning("copy url failed: %s: %s", type(exc).__name__, str(exc)[:120])
            flash("Copy failed — see log")

    def on_copy_diagnostics_clicked(_button) -> None:
        try:
            text = _diagnostics_text(config, log_path)
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clipboard.set_text(text, -1)
            clipboard.store()
            logger.info("action copy_diagnostics lines=%d", len(text.splitlines()))
            flash("Copied diagnostics")
        except Exception as exc:
            logger.warning("copy diagnostics failed: %s: %s", type(exc).__name__, str(exc)[:120])
            flash("Copy failed — see log")

    def on_logs_clicked(_button) -> None:
        logger.info("action logs")
        dialog = Gtk.Dialog(title="Niura Gmail logs", transient_for=win, modal=False)
        dialog.set_default_size(900, 560)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        area = dialog.get_content_area()
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_monospace(True)
        view.get_buffer().set_text(_logs_tail(config, log_path))
        scroller.add(view)
        area.pack_start(scroller, True, True, 0)
        dialog.show_all()
        dialog.connect("response", lambda d, _r: d.destroy())

    def on_restart_clicked(_button) -> None:
        nonlocal base_subtitle
        logger.info("action restart requested")
        confirm = Gtk.MessageDialog(
            transient_for=win,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text="Restart daemon Niura Gmail?",
        )
        confirm.format_secondary_text("Antrean dan data tetap aman; panel akan dimuat ulang setelah daemon sehat.")
        response = confirm.run()
        confirm.destroy()
        if response != Gtk.ResponseType.YES:
            logger.info("action restart cancelled")
            return
        flash("Restarting daemon…")
        result = _restart_daemon(config, logger)
        if result.get("ok"):
            base_subtitle = _header_subtitle({"version": result.get("version"), "transport": result.get("transport")})
            header.set_subtitle(base_subtitle)
            flash("Daemon restarted v%s" % result.get("version"))
            web.reload()
        else:
            flash("Restart failed — see log")
            _show_error(
                "Niura Gmail — restart gagal",
                result.get("message") or "Restart daemon gagal (%s). Log: %s" % (result.get("error"), result.get("log", log_path)),
                logger,
            )

    def on_versions_clicked(_button) -> None:
        logger.info("action versions dialog")
        dialog = Gtk.Dialog(title="Niura Gmail versions", transient_for=win, modal=False)
        dialog.set_default_size(720, 420)
        dialog.add_button("Rollback", 1)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        area = dialog.get_content_area()
        heading = Gtk.Label()
        heading.set_xalign(0)
        heading.set_margin_top(10)
        heading.set_margin_bottom(6)
        status = Gtk.Label()
        status.set_xalign(0)
        status.set_margin_bottom(8)
        listbox = Gtk.ListBox()
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(listbox)
        area.pack_start(heading, False, False, 0)
        area.pack_start(status, False, False, 0)
        area.pack_start(scroller, True, True, 0)

        def render_versions() -> None:
            info = _versions_summary(config)
            health = _daemon_alive(config)
            heading.set_text(
                "Current: v%s · daemon: v%s · data: %s"
                % (
                    info["current"] or "none",
                    (health or {}).get("version") or "offline",
                    info["data_dir"],
                )
            )
            for child in listbox.get_children():
                listbox.remove(child)
            if not info["versions"]:
                empty = Gtk.Label(label="No installed versions yet — install a release archive first (niura-gmail versions install --archive ...).")
                empty.set_xalign(0)
                empty.set_margin_top(8)
                listbox.add(empty)
            for item in info["versions"]:
                row = Gtk.ListBoxRow()
                box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                box.set_margin_top(6)
                box.set_margin_bottom(6)
                box.set_margin_start(8)
                box.set_margin_end(8)
                label = Gtk.Label(label=("● " if item["current"] else "○ ") + "v" + item["version"] + (" (current)" if item["current"] else ""))
                label.set_xalign(0)
                box.pack_start(label, True, True, 0)
                if not item["current"]:
                    switch_button = Gtk.Button(label="Switch")
                    switch_button.set_tooltip_text("Switch current version to v%s (data stays in %s)" % (item["version"], info["data_dir"]))

                    def on_switch(_btn, version=item["version"]) -> None:
                        result = _switch_version(config, version, logger)
                        if result.get("ok"):
                            status.set_text("Switched to v%s — restart daemon to apply (data aman di %s)." % (version, result.get("data_dir")))
                        else:
                            status.set_text("Switch gagal: %s" % result.get("error"))
                        render_versions()

                    switch_button.connect("clicked", on_switch)
                    box.pack_end(switch_button, False, False, 0)
                row.add(box)
                listbox.add(row)

        def on_response(d, response) -> None:
            if response == 1:
                result = _rollback_version(config, logger)
                if result.get("ok"):
                    status.set_text("Rolled back to v%s — restart daemon to apply." % result.get("current"))
                else:
                    status.set_text("Rollback gagal: %s" % result.get("error"))
                render_versions()
                return
            d.destroy()

        dialog.connect("response", on_response)
        render_versions()
        dialog.show_all()

    for label, callback, tooltip in (
        ("Reload", on_reload_clicked, "Reload the panel (F5 / Ctrl+R)"),
        ("Copy URL", on_copy_url_clicked, "Copy the local panel URL to the clipboard"),
        ("Copy diagnostics", on_copy_diagnostics_clicked, "Copy diagnostics summary (versions, transport, spool_encrypted, queue, worker, paths; no secrets)"),
        ("Logs", on_logs_clicked, "View desktop.log and daemon.log"),
        ("Versions", on_versions_clicked, "View/switch/rollback installed app versions (data stays in NIURA_HOME)"),
    ):
        button = Gtk.Button(label=label)
        button.set_tooltip_text(tooltip)
        button.connect("clicked", callback)
        header.pack_start(button)
    restart_button = Gtk.Button(label="Restart")
    restart_button.set_tooltip_text("Restart the local daemon (when managed via pid file)")
    restart_button.connect("clicked", on_restart_clicked)
    header.pack_end(restart_button)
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
