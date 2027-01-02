"""Read-only live sweep script."""
from __future__ import annotations

import importlib.util
import io
import json
import socket
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from niura_gmail import __version__ as pkg_version
from niura_gmail.server import make_server
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport

from _helpers import FakeClock, TempDirTestCase, make_config

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("live_sweep", REPO_ROOT / "ops" / "live_sweep.py")
live_sweep = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(live_sweep)


class LiveSweepTests(TempDirTestCase):
    def _start(self, **env):
        cfg = make_config(self.tmpdir, **env)
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        server = make_server(cfg, svc, port=0)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=2)))
        return base

    def test_sweep_passes_against_local_server(self):
        base = self._start()
        result = live_sweep.sweep(base, timeout=5.0)
        self.assertTrue(result["ok"], [c for c in result["checks"] if not c["ok"]])
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["passed"], result["total"])
        self.assertEqual(result["total"], 21)
        self.assertEqual(result["version"], pkg_version)
        paths = [c["path"] for c in result["checks"]]
        for expected in ("/healthz", "/v1/info", "/v1/status", "/v1/uptime", "/v1/alerts", "/v1/quota", "/v1/quota/history", "/v1/spool", "/v1/events?limit=5", "/v1/audit?limit=5", "/v1/labels", "/metrics", "/panel", "/favicon.ico", "/assets/icon.ico", "(version)"):
            self.assertIn(expected, paths)

    def test_sweep_expect_version_mismatch_fails(self):
        base = self._start()
        result = live_sweep.sweep(base, timeout=5.0, expect_version="0.0.0")
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed"], 1)
        bad = [c for c in result["checks"] if not c["ok"]][0]
        self.assertEqual(bad["path"], "(version)")
        self.assertIn("expect=0.0.0", bad["detail"])

    def test_sweep_connection_refused_fails_all_checks(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        result = live_sweep.sweep("http://127.0.0.1:%d" % port, timeout=0.5)
        self.assertFalse(result["ok"])
        self.assertEqual(result["passed"], 0)
        self.assertGreaterEqual(result["failed"], 20)
        self.assertTrue(all(c["detail"] for c in result["checks"]))

    def test_sweep_respects_api_token(self):
        base = self._start(NIURA_API_TOKEN="sweep-token")
        unauth = live_sweep.sweep(base, token="", timeout=5.0)
        self.assertFalse(unauth["ok"])
        status_check = [c for c in unauth["checks"] if c["path"] == "/v1/status"][0]
        self.assertEqual(status_check["status"], 401)
        health_check = [c for c in unauth["checks"] if c["path"] == "/healthz"][0]
        self.assertTrue(health_check["ok"])
        authed = live_sweep.sweep(base, token="sweep-token", timeout=5.0)
        self.assertTrue(authed["ok"], [c for c in authed["checks"] if not c["ok"]])

    def test_cli_json_and_exit_codes(self):
        base = self._start()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = live_sweep.main(["--base-url", base, "--json", "--timeout", "5"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["ok"])
        self.assertEqual(data["version"], pkg_version)
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = live_sweep.main(["--base-url", base, "--json", "--expect-version", "9.9.9", "--timeout", "5"])
        self.assertEqual(rc2, 1)
        self.assertFalse(json.loads(buf2.getvalue())["ok"])
        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            rc3 = live_sweep.main(["--base-url", base, "--timeout", "5"])
        self.assertEqual(rc3, 0)
        self.assertIn("live sweep: PASS (21/21 passed, version=%s)" % pkg_version, buf3.getvalue())


if __name__ == "__main__":
    unittest.main()
