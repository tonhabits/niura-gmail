import contextlib
import io
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from niura_gmail import desktop
from niura_gmail.app import build_parser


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


if __name__ == "__main__":
    unittest.main()
