import io
import json
import os
import stat
from contextlib import redirect_stdout
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import switch_owner_mail as sw  # noqa: E402

from _helpers import TempDirTestCase

REPO = Path(__file__).resolve().parent.parent


class SwitchTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.home = Path(self.tmpdir) / "niura"
        self.bindir = Path(self.tmpdir) / "bin"

    def run_cli(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = sw.main(argv)
        return code, json.loads(out.getvalue())

    def test_enable_creates_private_marker_and_wrapper(self):
        code, res = self.run_cli(
            ["enable", "--home", str(self.home), "--bin-dir", str(self.bindir), "--repo", str(REPO), "--url", "http://127.0.0.1:8790"]
        )
        self.assertEqual(code, 0)
        marker = self.home / "owner-mail-via-niura"
        self.assertTrue(marker.exists())
        self.assertEqual(stat.S_IMODE(os.stat(marker).st_mode), 0o600)
        data = json.loads(marker.read_text())
        self.assertEqual(data["via"], "niura")
        wrapper = self.bindir / "owner-mail-niura"
        self.assertTrue(wrapper.exists())
        self.assertTrue(os.access(wrapper, os.X_OK))
        self.assertIn("switch_owner_mail.py", wrapper.read_text())

    def test_disable_removes_marker_and_tool_wrapper_only(self):
        self.run_cli(["enable", "--home", str(self.home), "--bin-dir", str(self.bindir), "--repo", str(REPO)])
        foreign = self.bindir / "owner-mail-niura-foreign"
        foreign.write_text("keep me", encoding="utf-8")
        code, res = self.run_cli(["disable", "--home", str(self.home), "--bin-dir", str(self.bindir)])
        self.assertEqual(code, 0)
        self.assertFalse((self.home / "owner-mail-via-niura").exists())
        self.assertFalse((self.bindir / "owner-mail-niura").exists())
        self.assertTrue(foreign.exists())

    def test_disable_keeps_foreign_wrapper(self):
        self.bindir.mkdir(parents=True)
        wrapper = self.bindir / "owner-mail-niura"
        wrapper.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
        self.run_cli(["disable", "--home", str(self.home), "--bin-dir", str(self.bindir)])
        self.assertTrue(wrapper.exists())

    def test_status_reports_marker_and_daemon_unreachable(self):
        self.run_cli(["enable", "--home", str(self.home), "--bin-dir", str(self.bindir), "--repo", str(REPO), "--url", "http://127.0.0.1:1"])
        code, res = self.run_cli(["status", "--home", str(self.home), "--bin-dir", str(self.bindir)])
        self.assertEqual(code, 0)
        self.assertTrue(res["marker_present"])
        self.assertTrue(res["wrapper_present"])
        self.assertFalse(res["daemon_ok"])
        self.assertEqual(res["marker_mode"], "0o600")

    def test_enable_missing_adapter_fails(self):
        with self.assertRaises(FileNotFoundError):
            sw.enable(self.home, Path(self.tmpdir) / "no-repo", "http://127.0.0.1:8790", str(self.bindir))

    def test_owner_mail_py_is_never_modified(self):
        owner_mail = Path(os.path.expanduser("~/.capy/bin/owner-mail.py"))
        if not owner_mail.exists():
            self.skipTest("owner-mail.py not present on this machine")
        before = owner_mail.read_bytes()
        self.run_cli(["enable", "--home", str(self.home), "--bin-dir", str(self.bindir), "--repo", str(REPO)])
        self.run_cli(["disable", "--home", str(self.home), "--bin-dir", str(self.bindir)])
        self.assertEqual(owner_mail.read_bytes(), before)


if __name__ == "__main__":
    import unittest

    unittest.main()
