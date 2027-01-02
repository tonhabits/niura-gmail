import contextlib
import io
import json
import logging
import os
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from niura_gmail import app as app_mod
from niura_gmail import desktop
from niura_gmail.app import build_parser
from niura_gmail.config import Config


class DesktopTests(unittest.TestCase):
    def test_icon_path_resolves_embedded_assets(self):
        icon = desktop._icon_path()
        self.assertIsNotNone(icon)
        self.assertEqual(icon.name, "icon-256.png")
        self.assertTrue(icon.is_file())
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(desktop._icon_path(Path(tmp)))

    def test_desktop_subcommand_registered(self):
        args = build_parser().parse_args(["desktop"])
        self.assertEqual(args.command, "desktop")

    def test_version_flag(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as cm:
                desktop.main(["--version"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("niura-gmail-desktop", out.getvalue())

    def test_check_reports_icon_and_panel_without_opening_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            env = {
                "NIURA_HOME": tmp,
                "NIURA_LISTEN": "127.0.0.1:%d" % port,
                "NIURA_TRANSPORT": "mock",
                "NIURA_OAUTH_TOKEN": str(Path(tmp) / "absent-token.json"),
            }
            out = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False):
                with contextlib.redirect_stdout(out):
                    code = desktop.main(["--home", tmp, "--check"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["version"], desktop.__version__)
            self.assertTrue(payload["icon"].endswith("docs/assets/icon-256.png"))
            self.assertTrue(payload["panel"].endswith("/panel"))
            self.assertIn("daemon_running", payload)
            self.assertTrue(Path(payload["log"]).parent.is_dir())


    def test_header_subtitle_shows_desktop_and_daemon_versions(self):
        sub = desktop._header_subtitle({"version": "9.9.9", "transport": "gmail_api"})
        self.assertEqual(sub, "desktop v%s · daemon v9.9.9 · gmail_api" % desktop.__version__)
        zero = desktop._header_subtitle({"version": "9.9.9", "transport": "gmail_api", "pending": 0, "draining": False})
        self.assertEqual(zero, sub)
        pending = desktop._header_subtitle({"version": "9.9.9", "transport": "gmail_api", "pending": 3})
        self.assertEqual(pending, sub + " · pending 3")
        draining = desktop._header_subtitle({"version": "9.9.9", "transport": "gmail_api", "draining": True})
        self.assertEqual(draining, sub + " · draining")
        both = desktop._header_subtitle({"version": "9.9.9", "transport": "gmail_api", "pending": 5, "draining": True})
        self.assertEqual(both, sub + " · pending 5 · draining")
        offline = desktop._header_subtitle(None)
        self.assertIn("daemon voffline", offline)
        self.assertIn("desktop v%s" % desktop.__version__, offline)
        self.assertNotIn("pending", offline)
        self.assertNotIn("draining", offline)

    def test_logs_tail_includes_desktop_and_daemon_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            logs = home / "logs"
            logs.mkdir(parents=True)
            (logs / "desktop.log").write_text("desktop-line-1\n", encoding="utf-8")
            (logs / "daemon.log").write_text("daemon-line-1\n", encoding="utf-8")
            config = Config.load(home=home, env={"NIURA_HOME": tmp, "NIURA_TRANSPORT": "mock"})
            text = desktop._logs_tail(config, logs / "desktop.log")
            self.assertIn("=== desktop.log", text)
            self.assertIn("desktop-line-1", text)
            self.assertIn("=== daemon.log", text)
            self.assertIn("daemon-line-1", text)

    def test_diagnostics_text_includes_state_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "NIURA_HOME": tmp,
                "NIURA_TRANSPORT": "mock",
                "NIURA_API_TOKEN": "tok-secret-should-not-appear",
                "NIURA_WEBAPP_TOKEN": "webapp-secret-should-not-appear",
                "NIURA_ROUTER_WEBHOOK": "https://hook.example/secret-path",
            }
            config = Config.load(home=Path(tmp), env=env)
            log_path = Path(tmp) / "logs" / "desktop.log"
            status_payload = {
                "spool_encrypted": True,
                "version": "9.9.9",
                "transport": "gmail_api",
                "draining": False,
                "queue": {"pending": 3, "by_status": {"failed": 2}},
                "worker": {"tick_age_s": 0.412, "last_tick_duration_s": 0.007, "draining": True},
            }
            with mock.patch.object(desktop, "_daemon_alive", return_value={"version": "9.9.9", "transport": "gmail_api"}):
                with mock.patch.object(desktop, "_http", side_effect=[status_payload, None]):
                    text = desktop._diagnostics_text(config, log_path)
            self.assertIn("desktop_version=%s" % desktop.__version__, text)
            self.assertIn("daemon_version=9.9.9", text)
            self.assertIn("transport=gmail_api", text)
            self.assertIn("spool_encrypted=true", text)
            self.assertIn("queue_pending=3", text)
            self.assertIn("queue_failed=2", text)
            self.assertIn("draining=false", text)
            self.assertIn("worker_tick_age_s=0.412", text)
            self.assertIn("worker_last_tick_duration_s=0.007", text)
            self.assertIn("worker_draining=true", text)
            self.assertIn("home=%s" % config.home, text)
            self.assertIn("log=%s" % log_path, text)
            self.assertNotIn("tok-secret-should-not-appear", text)
            self.assertNotIn("webapp-secret-should-not-appear", text)
            self.assertNotIn("secret-path", text)
            with mock.patch.object(desktop, "_daemon_alive", return_value=None):
                with mock.patch.object(desktop, "_http", side_effect=[None, {"spool_encrypted": False}]):
                    offline = desktop._diagnostics_text(config, log_path)
            self.assertIn("daemon_version=offline", offline)
            self.assertIn("transport=unknown", offline)
            self.assertIn("spool_encrypted=false", offline)
            self.assertIn("queue_pending=unknown", offline)
            self.assertIn("queue_failed=unknown", offline)
            self.assertIn("draining=unknown", offline)
            self.assertIn("worker_tick_age_s=unknown", offline)
            self.assertIn("worker_last_tick_duration_s=unknown", offline)
            self.assertIn("worker_draining=unknown", offline)
            with mock.patch.object(desktop, "_daemon_alive", return_value=None):
                with mock.patch.object(desktop, "_http", return_value=None):
                    unknown = desktop._diagnostics_text(config, log_path)
            self.assertIn("spool_encrypted=unknown", unknown)
            self.assertIn("worker_last_tick_duration_s=unknown", unknown)
            self.assertIn("queue_failed=unknown", unknown)

    def test_copy_diagnostics_button_registered_in_header(self):
        source = Path(desktop.__file__).read_text(encoding="utf-8")
        self.assertIn('("Copy diagnostics", on_copy_diagnostics_clicked', source)
        self.assertIn("action copy_diagnostics", source)

    def test_restart_daemon_requires_live_pid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            env = {"NIURA_HOME": tmp, "NIURA_LISTEN": "127.0.0.1:%d" % port, "NIURA_TRANSPORT": "mock"}
            config = Config.load(home=Path(tmp), env=env)
            result = desktop._restart_daemon(config, logging.getLogger("test_desktop"), timeout=2.0)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "no_pid_file")

    def test_restart_daemon_restarts_isolated_daemon(self):
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            env = {
                "NIURA_HOME": tmp,
                "NIURA_LISTEN": "127.0.0.1:%d" % port,
                "NIURA_TRANSPORT": "mock",
                "NIURA_TICK_SECONDS": "1",
                "NIURA_OAUTH_TOKEN": str(Path(tmp) / "absent-token.json"),
                "NIURA_MAIL_ENV": str(Path(tmp) / "absent.env"),
            }
            started = False
            try:
                with mock.patch.dict(os.environ, env, clear=False):
                    config = Config.load(home=Path(tmp), env=env)
                    code, res = app_mod._start_daemon(config, wait=10.0)
                    self.assertEqual(code, 0, res)
                    started = True
                    old_pid = res["pid"]
                    result = desktop._restart_daemon(config, logging.getLogger("test_desktop"), timeout=10.0)
                    self.assertTrue(result["ok"], result)
                    self.assertEqual(result["version"], desktop.__version__)
                    self.assertNotEqual(result["pid"], old_pid)
                    with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=3) as resp:
                        health = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(health["ok"])
                    self.assertEqual(health["version"], desktop.__version__)
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        stop_code = app_mod.main(["--home", tmp, "stop"])
                    self.assertEqual(stop_code, 0)
                    started = False
            finally:
                if started:
                    with mock.patch.dict(os.environ, env, clear=False):
                        with contextlib.redirect_stdout(io.StringIO()):
                            app_mod.main(["--home", tmp, "stop"])


    def test_versions_summary_switch_rollback_keep_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"NIURA_HOME": tmp, "NIURA_TRANSPORT": "mock"}
            config = Config.load(home=Path(tmp), env=env)
            vd = config.home / "versions"
            (vd / "1.0.0").mkdir(parents=True)
            (vd / "1.1.0").mkdir(parents=True)
            app_mod._set_current(config, "1.0.0")
            data_file = config.home / "user-data.txt"
            data_file.write_bytes(b"user-data-must-survive")
            summary = desktop._versions_summary(config)
            self.assertEqual(summary["current"], "1.0.0")
            self.assertEqual([v["version"] for v in summary["versions"]], ["1.0.0", "1.1.0"])
            self.assertTrue(summary["versions"][0]["current"])
            self.assertFalse(summary["versions"][1]["current"])
            self.assertEqual(summary["data_dir"], str(config.home))
            logger = logging.getLogger("test_desktop")
            res = desktop._switch_version(config, "1.1.0", logger)
            self.assertTrue(res["ok"])
            self.assertEqual(res["current"], "1.1.0")
            self.assertEqual(app_mod._current_version(config), "1.1.0")
            self.assertEqual(data_file.read_bytes(), b"user-data-must-survive")
            summary = desktop._versions_summary(config)
            self.assertEqual(summary["current"], "1.1.0")
            self.assertTrue(summary["versions"][1]["current"])
            res = desktop._rollback_version(config, logger)
            self.assertTrue(res["ok"])
            self.assertEqual(res["current"], "1.0.0")
            self.assertEqual(app_mod._current_version(config), "1.0.0")
            self.assertEqual(data_file.read_bytes(), b"user-data-must-survive")
            bad = desktop._switch_version(config, "9.9.9", logger)
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error"], "version_not_installed")
            (vd / "1.1.0").rmdir()
            summary = desktop._versions_summary(config)
            self.assertEqual([v["version"] for v in summary["versions"]], ["1.0.0"])
            no_prev = desktop._rollback_version(config, logger)
            self.assertFalse(no_prev["ok"])
            self.assertEqual(no_prev["error"], "no_previous_version")


if __name__ == "__main__":
    unittest.main()
