import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from niura_gmail.cli import main as cli_main
from niura_gmail.config import Config
from niura_gmail.server import make_server
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport, QuotaExceededError

from _helpers import TempDirTestCase, make_config

REPO_ROOT = Path(__file__).resolve().parent.parent


class CliTestBase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.env = {
            "NIURA_HOME": self.tmpdir,
            "NIURA_MAIL_ENV": str(Path(self.tmpdir) / "absent.env"),
            "NIURA_TRANSPORT": "mock",
            "NIURA_PORT": "18799",
        }
        self._patch = mock.patch.dict(os.environ, self.env, clear=False)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        super().tearDown()

    def run_cli(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli_main(argv)
        return code, out.getvalue(), err.getvalue()

    def write_options(self):
        path = Path(self.tmpdir) / "opts.json"
        path.write_text(
            json.dumps(
                [
                    {"title": "OAuth Gmail API", "detail": "transport utama", "recommend": True},
                    {"title": "Load test", "detail": "1.000 event"},
                ]
            ),
            encoding="utf-8",
        )
        return str(path)


class DirectCliTests(CliTestBase):
    def test_enqueue_status_quota_flush_doctor(self):
        opts = self.write_options()
        code, out, err = self.run_cli(
            [
                "enqueue",
                "--direct",
                "--sender",
                "Capy Agent · niura-gmail-core(1)",
                "--kind",
                "request",
                "--title",
                "Pilih langkah",
                "--body",
                "### Laporan\n- selesai",
                "--options-json",
                opts,
                "--recommendation",
                "OAuth Gmail API",
                "--dedupe-key",
                "turn-1",
            ]
        )
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertTrue(res["ok"])
        self.assertFalse(res["duplicate"])
        self.assertEqual(res["status"], "queued")
        event_id = res["id"]

        code_dup, out_dup, _ = self.run_cli(
            ["enqueue", "--direct", "--kind", "request", "--title", "Pilih langkah", "--body", "x", "--dedupe-key", "turn-1"]
        )
        self.assertEqual(code_dup, 0)
        self.assertTrue(json.loads(out_dup)["duplicate"])

        code_s, out_s, _ = self.run_cli(["status", "--direct"])
        self.assertEqual(code_s, 0)
        status = json.loads(out_s)
        self.assertEqual(status["queue"]["by_status"]["queued"], 1)
        self.assertEqual(status["transport"], "mock")

        code_q, out_q, _ = self.run_cli(["quota", "--direct"])
        self.assertEqual(code_q, 0)
        quota = json.loads(out_q)
        self.assertEqual(quota["limit"], 480)
        self.assertEqual(quota["used"], 0)

        code_f, out_f, _ = self.run_cli(["flush", "--direct"])
        self.assertEqual(code_f, 0)
        flush = json.loads(out_f)
        self.assertEqual(flush["sent_events"], 1)
        self.assertEqual(flush["sent_emails"], 1)

        code_s2, out_s2, _ = self.run_cli(["status", "--direct"])
        self.assertEqual(json.loads(out_s2)["queue"]["by_status"]["sent"], 1)
        code_sb, out_sb, err_sb = self.run_cli(["status", "--direct", "--brief"])
        self.assertEqual(code_sb, 0, err_sb)
        self.assertIn("version=", out_sb)
        self.assertIn("worker_errors=", out_sb)
        self.assertIn("worker_stalled=false", out_sb)
        self.assertIn("tick_age_s=", out_sb)
        self.assertIn("pending=0", out_sb)
        self.assertIn("quota_profile=consumer", out_sb)
        self.assertIn("quota_day=20", out_sb)
        self.assertIn("inbound_errors=0", out_sb)
        self.assertIn("inbound_age_s=", out_sb)
        self.assertIn("spool_encrypted=false", out_sb)
        self.assertIn("draining=false", out_sb)
        self.assertIn("last_tick_duration_s=", out_sb)

        code_d, out_d, err_d = self.run_cli(["doctor", "--json"])
        self.assertEqual(code_d, 0, out_d + err_d)
        report = json.loads(out_d)
        self.assertTrue(report["ok"])
        by_name = {c["name"]: c for c in report["checks"]}
        self.assertEqual(by_name["database"]["status"], "ok")
        self.assertEqual(by_name["spool_dir"]["status"], "ok")
        self.assertEqual(by_name["transport"]["status"], "warn")
        self.assertEqual(by_name["daemon"]["status"], "warn")
        self.assertEqual(by_name["worker"]["status"], "info")
        self.assertEqual(by_name["uptime"]["status"], "info")

        code_dh, out_dh, _ = self.run_cli(["doctor"])
        self.assertEqual(code_dh, 0)
        self.assertIn("[ok] database:", out_dh)
        self.assertIn("doctor: OK", out_dh)

        # events metadata via service status not exposing content
        cfg = make_config(self.tmpdir)
        svc = NiuraService(cfg, transport=MockTransport())
        events = svc.events(status="sent")
        self.assertEqual(events["events"][0]["id"], event_id)
        self.assertNotIn("Pilih langkah", json.dumps(events))

    def test_direct_uptime_and_audit_commands(self):
        code, out, err = self.run_cli(["uptime", "--direct"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertIn("quota", data)
        code, out, err = self.run_cli(["audit", "--direct", "--limit", "5", "--action", "enqueue"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["action"], "enqueue")
        code, out, err = self.run_cli(["events", "--direct", "--kind", "request", "--limit", "5"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertIn("events", data)
        self.assertTrue(all(e.get("kind") == "request" for e in data["events"]))

    def test_flush_wait_direct(self):
        code, out, err = self.run_cli(
            [
                "enqueue",
                "--direct",
                "--sender",
                "Capy Agent",
                "--kind",
                "summary",
                "--title",
                "wait test",
                "--body",
                "### Done",
            ]
        )
        self.assertEqual(code, 0, err + out)
        code, out, err = self.run_cli(["flush", "--direct", "--wait", "--timeout", "5", "--interval", "0.05"])
        self.assertEqual(code, 0, err + out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["waited"])
        self.assertEqual(data["pending"], 0)
        self.assertEqual(data["failed"], 0)
        self.assertFalse(data["timed_out"])
        self.assertEqual(data["flush"]["sent_events"], 1)

    def test_flush_wait_fail_on_timeout(self):
        code, out, err = self.run_cli(
            [
                "enqueue",
                "--direct",
                "--sender",
                "Capy Agent",
                "--kind",
                "summary",
                "--title",
                "timeout test",
                "--body",
                "### Done",
            ]
        )
        self.assertEqual(code, 0, err + out)
        with mock.patch.object(
            NiuraService, "process_once", return_value={"sent_events": 0, "sent_emails": 0}
        ):
            code, out, err = self.run_cli(
                ["flush", "--direct", "--wait", "--timeout", "0.05", "--interval", "0.01", "--fail-on-timeout"]
            )
            self.assertEqual(code, 2, err + out)
            data = json.loads(out)
            self.assertTrue(data["timed_out"])
            self.assertGreater(data["pending"], 0)
            code, out, err = self.run_cli(
                ["enqueue", "--direct", "--wait", "--timeout", "0.05", "--interval", "0.01", "--fail-on-timeout",
                 "--sender", "Capy Agent", "--kind", "summary", "--title", "timeout enqueue", "--body", "### Done"]
            )
            self.assertEqual(code, 2, err + out)
            data = json.loads(out)
            self.assertTrue(data["timed_out"])
            self.assertEqual(data["status"], "queued")

    def test_wait_fail_on_failed(self):
        with mock.patch.object(NiuraService, "process_once", return_value={"sent_events": 0, "sent_emails": 0}), \
                mock.patch.object(NiuraService, "status", return_value={"queue": {"pending": 0, "by_status": {"failed": 1}}}):
            code, out, err = self.run_cli(
                ["flush", "--direct", "--wait", "--timeout", "0.05", "--interval", "0.01", "--fail-on-failed"]
            )
            self.assertEqual(code, 4, err + out)
            data = json.loads(out)
            self.assertEqual(data["failed"], 1)
        with mock.patch("niura_gmail.cli._event_state_direct", return_value={"status": "failed", "attempts": 1, "last_error": "boom"}):
            code, out, err = self.run_cli(
                ["enqueue", "--direct", "--wait", "--timeout", "0.05", "--interval", "0.01", "--fail-on-failed",
                 "--sender", "Capy Agent", "--kind", "summary", "--title", "failed enqueue", "--body", "### Done"]
            )
            self.assertEqual(code, 4, err + out)
            data = json.loads(out)
            self.assertEqual(data["status"], "failed")

    def test_status_fail_on_alert(self):
        status = {
            "version": "1.33.0",
            "transport": "mock",
            "transport_ready": True,
            "queue": {"pending": 0, "by_status": {"failed": 0}},
            "quota": {"remaining": 480, "limit": 480},
            "alerts": [{"code": "worker_stalled"}],
            "worker": {"errors_total": 0, "stalled": True, "tick_age_s": 99.0},
        }
        with mock.patch.object(NiuraService, "status", return_value=status):
            code, out, err = self.run_cli(["status", "--direct", "--brief", "--fail-on-alert"])
            self.assertEqual(code, 3, err + out)
            self.assertIn("alerts=worker_stalled", out)
            code, out, err = self.run_cli(["status", "--direct", "--brief"])
            self.assertEqual(code, 0, err + out)
        status["alerts"] = []
        with mock.patch.object(NiuraService, "status", return_value=status):
            code, out, err = self.run_cli(["status", "--direct", "--brief", "--fail-on-alert"])
            self.assertEqual(code, 0, err + out)
            self.assertIn("draining=false", out)
            self.assertIn("last_tick_duration_s=-", out)
        status["worker"] = {"errors_total": 0, "stalled": False, "tick_age_s": 0.5, "draining": True, "last_tick_duration_s": 0.012}
        with mock.patch.object(NiuraService, "status", return_value=status):
            code, out, err = self.run_cli(["status", "--direct", "--brief"])
            self.assertEqual(code, 0, err + out)
            self.assertIn("draining=true", out)
            self.assertIn("last_tick_duration_s=0.012", out)

    def test_doctor_fail_on_warn(self):
        checks_clean = {"ok": True, "checks": [{"name": "a", "status": "ok", "detail": "x"}]}
        checks_warn = {"ok": True, "checks": [{"name": "a", "status": "ok", "detail": "x"}, {"name": "b", "status": "warn", "detail": "y"}]}
        checks_fail = {"ok": False, "checks": [{"name": "b", "status": "warn", "detail": "y"}, {"name": "c", "status": "fail", "detail": "z"}]}
        with mock.patch("niura_gmail.cli.run_doctor", return_value=checks_warn):
            code, out, err = self.run_cli(["doctor", "--brief", "--fail-on-warn"])
            self.assertEqual(code, 5, err + out)
            self.assertIn("warn=1", out)
        with mock.patch("niura_gmail.cli.run_doctor", return_value=checks_fail):
            code, out, err = self.run_cli(["doctor", "--brief", "--fail-on-warn"])
            self.assertEqual(code, 1, err + out)
        with mock.patch("niura_gmail.cli.run_doctor", return_value=checks_clean):
            code, out, err = self.run_cli(["doctor", "--brief", "--fail-on-warn"])
            self.assertEqual(code, 0, err + out)
        with mock.patch("niura_gmail.cli.run_doctor", return_value=checks_warn):
            code, out, err = self.run_cli(["doctor", "--brief"])
            self.assertEqual(code, 0, err + out)

    def test_quota_and_uptime_brief(self):
        code, out, err = self.run_cli(["quota", "--direct", "--brief"])
        self.assertEqual(code, 0, err + out)
        line = out.strip()
        self.assertTrue(line.startswith("quota="), line)
        self.assertIn(" day=", line)
        self.assertIn(" profile=consumer", line)
        self.assertIn(" exhausted=false", line)
        self.assertNotIn("\n", line)
        code, out, err = self.run_cli(["uptime", "--direct", "--brief"])
        self.assertEqual(code, 0, err + out)
        line = out.strip()
        self.assertTrue(line.startswith("version="), line)
        self.assertIn(" uptime_s=", line)
        self.assertIn(" quota_profile=consumer", line)
        self.assertIn(" quota_day=20", line)
        self.assertIn(" worker_errors=", line)
        self.assertIn(" worker_stalled=false", line)
        self.assertIn(" tick_age_s=", line)
        self.assertIn(" spool_encrypted=false", line)
        self.assertIn(" draining=false", line)
        self.assertIn(" last_tick_duration_s=", line)
        self.assertNotIn("\n", line)

    def test_uptime_fail_on_alert(self):
        payload = {
            "version": "1.43.0",
            "uptime_s": 1.0,
            "transport": "mock",
            "transport_ready": False,
            "pending": 0,
            "failed": 0,
            "quota": {"remaining": 480, "limit": 480, "profile": "consumer", "day": "2027-01-01"},
            "alerts": ["worker_stalled"],
            "worker": {"errors_total": 0, "tick_age_s": 99.0, "stalled": True},
        }
        with mock.patch.object(NiuraService, "uptime", return_value=payload):
            code, out, err = self.run_cli(["uptime", "--direct", "--brief", "--fail-on-alert"])
            self.assertEqual(code, 3, err + out)
            self.assertIn("alerts=worker_stalled", out)
            code, out, err = self.run_cli(["uptime", "--direct", "--brief"])
            self.assertEqual(code, 0, err + out)
        payload["alerts"] = []
        with mock.patch.object(NiuraService, "uptime", return_value=payload):
            code, out, err = self.run_cli(["uptime", "--direct", "--brief", "--fail-on-alert"])
            self.assertEqual(code, 0, err + out)

    def test_doctor_inbound_check(self):
        def fake(config, base_url, method, endpoint, body=None, timeout=10.0):
            if endpoint == "/healthz":
                return 200, {"ok": True, "version": "test"}
            if endpoint == "/v1/uptime":
                return 200, {
                    "ok": True,
                    "worker": {"errors_total": 0, "stalled": False, "tick_age_s": 1.0},
                    "pending": 0,
                    "failed": 0,
                    "alerts": [],
                    "transport_ready": True,
                    "inbound": {"last_poll_errors": 2, "last_poll_age_s": 5.0},
                    "quota": {"remaining": 480, "limit": 480, "profile": "consumer", "day": "2027-01-01", "exhausted": False},
                }
            return 404, {"ok": False}

        with mock.patch("niura_gmail.cli._http_request", side_effect=fake):
            code, out, err = self.run_cli(["doctor", "--json"])
        self.assertEqual(code, 0, err + out)
        report = json.loads(out)
        by_name = {c["name"]: c for c in report["checks"]}
        self.assertEqual(by_name["inbound"]["status"], "warn")
        self.assertIn("last_poll_errors=2", by_name["inbound"]["detail"])
        self.assertEqual(by_name["quota"]["status"], "ok")
        self.assertIn("quota=480/480 profile=consumer day=2027-01-01", by_name["quota"]["detail"])

        def fake_exhausted(config, base_url, method, endpoint, body=None, timeout=10.0):
            if endpoint == "/healthz":
                return 200, {"ok": True, "version": "test"}
            if endpoint == "/v1/uptime":
                return 200, {
                    "ok": True,
                    "worker": {"errors_total": 0, "stalled": False, "tick_age_s": 1.0},
                    "pending": 0,
                    "failed": 0,
                    "alerts": [],
                    "transport_ready": True,
                    "inbound": {"last_poll_errors": 0, "last_poll_age_s": 1.0},
                    "quota": {"remaining": 0, "limit": 480, "profile": "consumer", "day": "2027-01-01", "exhausted": True},
                }
            return 404, {"ok": False}

        with mock.patch("niura_gmail.cli._http_request", side_effect=fake_exhausted):
            code, out, err = self.run_cli(["doctor", "--json"])
        self.assertEqual(code, 0, err + out)
        by_name = {c["name"]: c for c in json.loads(out)["checks"]}
        self.assertEqual(by_name["quota"]["status"], "warn")
        self.assertIn("exhausted", by_name["quota"]["detail"])

    def test_doctor_brief(self):
        code, out, err = self.run_cli(["doctor", "--brief"])
        self.assertEqual(code, 0, err + out)
        line = out.strip()
        self.assertTrue(line.startswith("ok=true checks="), line)
        self.assertIn(" warn=", line)
        self.assertIn(" fail=0", line)
        self.assertIn("fail_names=none", line)
        self.assertNotIn("\n", line)

    def test_enqueue_wait_direct(self):
        code, out, err = self.run_cli(
            [
                "enqueue",
                "--direct",
                "--wait",
                "--timeout",
                "5",
                "--interval",
                "0.05",
                "--sender",
                "Capy Agent",
                "--kind",
                "summary",
                "--title",
                "enqueue wait",
                "--body",
                "### Done",
            ]
        )
        self.assertEqual(code, 0, err + out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["waited"])
        self.assertEqual(data["status"], "sent")
        self.assertEqual(data["pending"], 0)
        self.assertFalse(data["timed_out"])
        self.assertIn("enqueue", data)

    def test_replay_wait_direct(self):
        code, out, err = self.run_cli(["replay", "--direct", "--wait", "--timeout", "5", "--interval", "0.05"])
        self.assertEqual(code, 0, err + out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["waited"])
        self.assertEqual(data["pending"], 0)
        self.assertEqual(data["failed"], 0)
        self.assertFalse(data["timed_out"])
        self.assertIn("replay", data)
        self.assertIn("flush", data)

    def test_replay_dry_run_direct(self):
        code, out, err = self.run_cli(
            [
                "enqueue",
                "--direct",
                "--sender",
                "Capy Agent",
                "--kind",
                "summary",
                "--title",
                "dry run",
                "--body",
                "x",
            ]
        )
        self.assertEqual(code, 0, err + out)
        event_id = json.loads(out)["id"]
        code2, out2, err2 = self.run_cli(["replay", "--direct", "--dry-run", "--id", event_id])
        self.assertEqual(code2, 0, err2 + out2)
        data = json.loads(out2)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["would_replay"], [event_id])
        self.assertEqual(data["replayed"], [])
        self.assertNotIn("waited", data)

    def test_enqueue_validation_error(self):
        code, out, err = self.run_cli(["enqueue", "--direct", "--kind", "summary", "--title", "", "--sender", "Capy Agent"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_enqueue_missing_options_file(self):
        code, out, err = self.run_cli(
            ["enqueue", "--direct", "--title", "X", "--body", "y", "--options-json", str(Path(self.tmpdir) / "nope.json")]
        )
        self.assertEqual(code, 2)
        self.assertIn("options-json", err)

    def test_enqueue_body_file(self):
        body = Path(self.tmpdir) / "report.md"
        body.write_text("### Laporan\nIsi laporan", encoding="utf-8")
        code, out, _ = self.run_cli(
            ["enqueue", "--direct", "--kind", "report", "--title", "Harian", "--body-file", str(body)]
        )
        self.assertEqual(code, 0)
        res = json.loads(out)
        self.assertEqual(res["priority"], 20)


class HttpCliTests(CliTestBase):
    def setUp(self):
        super().setUp()
        self.transport = MockTransport()
        self.config = make_config(self.tmpdir)
        self.service = NiuraService(self.config, transport=self.transport)
        self.server = make_server(self.config, self.service, port=0)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        super().tearDown()

    def wait_calls(self, calls, n=1, timeout=2.0):
        deadline = time.time() + timeout
        while len(calls) < n and time.time() < deadline:
            time.sleep(0.01)
        return calls

    def test_http_enqueue_status_flush_quota_replay(self):
        opts = self.write_options()
        code, out, err = self.run_cli(
            [
                "--url",
                self.base,
                "enqueue",
                "--sender",
                "Capy Agent · niura",
                "--kind",
                "request",
                "--title",
                "Via HTTP",
                "--body",
                "Laporan",
                "--options-json",
                opts,
                "--dedupe-key",
                "http-1",
            ]
        )
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "queued")

        code_s, out_s, _ = self.run_cli(["--url", self.base, "status"])
        self.assertEqual(code_s, 0)
        self.assertEqual(json.loads(out_s)["queue"]["pending"], 1)

        code_q, out_q, _ = self.run_cli(["--url", self.base, "quota"])
        self.assertEqual(code_q, 0)
        self.assertEqual(json.loads(out_q)["limit"], 480)

        code_f, out_f, _ = self.run_cli(["--url", self.base, "flush", "--max-batches", "5"])
        self.assertEqual(code_f, 0)
        flush = json.loads(out_f)
        self.assertEqual(flush["sent_events"], 1)
        self.assertEqual(len(self.transport.sent), 1)

        code_r, out_r, _ = self.run_cli(["--url", self.base, "replay"])
        self.assertEqual(code_r, 0)
        self.assertEqual(json.loads(out_r)["replayed"], [])

    def test_http_replay_dry_run(self):
        self.transport.script.append(QuotaExceededError("quota"))
        code, out, err = self.run_cli(
            [
                "--url",
                self.base,
                "enqueue",
                "--sender",
                "Capy Agent",
                "--kind",
                "summary",
                "--title",
                "dry run http",
                "--body",
                "x",
            ]
        )
        self.assertEqual(code, 0, err + out)
        event_id = json.loads(out)["id"]
        self.run_cli(["--url", self.base, "flush"])
        code2, out2, err2 = self.run_cli(["--url", self.base, "replay", "--dry-run"])
        self.assertEqual(code2, 0, err2 + out2)
        data = json.loads(out2)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["would_replay"], [event_id])
        self.assertEqual(data["replayed"], [])
        status = self.service.status()
        self.assertEqual(status["queue"]["by_status"]["deferred"], 1)

    def test_drain_stops_server(self):
        def callback():
            def later():
                self.server.shutdown()
                self.server.server_close()

            threading.Thread(target=later, daemon=True).start()

        self.server.drain_callback = callback
        code, out, err = self.run_cli(["--url", self.base, "drain", "--wait", "5", "--interval", "0.05"])
        self.assertEqual(code, 0, err + out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["draining"])
        self.assertTrue(data["stopped"])
        self.assertGreaterEqual(data["waited_s"], 0.0)

    def test_drain_timeout_exits_2(self):
        calls = []
        self.server.drain_callback = lambda: calls.append(1)
        code, out, err = self.run_cli(["--url", self.base, "drain", "--wait", "0.3", "--interval", "0.05"])
        self.assertEqual(code, 2, err + out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["draining"])
        self.assertFalse(data["stopped"])
        self.wait_calls(calls)
        self.assertEqual(calls, [1])

    def test_drain_trigger_only(self):
        calls = []
        self.server.drain_callback = lambda: calls.append(1)
        code, out, err = self.run_cli(["--url", self.base, "drain", "--wait", "0"])
        self.assertEqual(code, 0, err + out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertFalse(data["stopped"])
        self.assertEqual(data["waited_s"], 0.0)
        self.wait_calls(calls)
        self.assertEqual(calls, [1])

    def test_drain_accepts_url_after_subcommand(self):
        calls = []
        self.server.drain_callback = lambda: calls.append(1)
        code, out, err = self.run_cli(["drain", "--url", self.base, "--wait", "0"])
        self.assertEqual(code, 0, err + out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.wait_calls(calls)
        self.assertEqual(calls, [1])

    def test_drain_unavailable_returns_1(self):
        code, out, err = self.run_cli(["--url", self.base, "drain"])
        self.assertEqual(code, 1, err + out)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"], "drain_unavailable")

    def test_drain_unreachable_returns_2(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        code, out, err = self.run_cli(["--url", "http://127.0.0.1:%d" % port, "drain", "--wait", "0.5"])
        self.assertEqual(code, 2)
        self.assertIn("daemon unreachable", err)

    def test_http_error_propagated(self):
        code, out, err = self.run_cli(
            ["--url", self.base, "enqueue", "--kind", "request", "--sender", "", "--title", "Bad"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["error"], "validation_error")

    def test_unreachable_daemon_returns_2(self):
        code, out, err = self.run_cli(["--url", "http://127.0.0.1:1", "status"])
        self.assertEqual(code, 2)
        self.assertIn("unreachable", err)


class LauncherScriptTests(unittest.TestCase):
    def test_bin_scripts_executable_and_version(self):
        ctl = REPO_ROOT / "bin" / "niura-gmail-ctl"
        daemon = REPO_ROOT / "bin" / "niura-gmaild"
        self.assertTrue(os.access(ctl, os.X_OK))
        self.assertTrue(os.access(daemon, os.X_OK))
        for script in (ctl, daemon):
            proc = subprocess.run(
                [sys.executable, str(script), "--version"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            from niura_gmail import __version__ as pkg_version
            self.assertIn(pkg_version, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
