"""Graceful drain on daemon shutdown."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

from niura_gmail import daemon
from niura_gmail.daemon import QueueWorker, _wait_for_drain
from niura_gmail.server import make_server
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport

from _helpers import FakeClock, TempDirTestCase, make_config


class _FakeWorker:
    def __init__(self, in_flight: bool = True):
        self.in_flight = in_flight


class DrainConfigTests(TempDirTestCase):
    def test_defaults_and_env_override(self):
        cfg = make_config(self.tmpdir)
        self.assertEqual(cfg.drain_seconds, 8.0)
        cfg2 = make_config(self.tmpdir, NIURA_DRAIN_SECONDS="2.5")
        self.assertEqual(cfg2.drain_seconds, 2.5)

    def test_validation(self):
        for bad in ("-1", "121"):
            with self.assertRaises(ValueError):
                make_config(self.tmpdir, NIURA_DRAIN_SECONDS=bad).validate()
        cfg = make_config(self.tmpdir, NIURA_DRAIN_SECONDS="0")
        cfg.validate()
        cfg = make_config(self.tmpdir, NIURA_DRAIN_SECONDS="120")
        cfg.validate()


class DrainStateTests(TempDirTestCase):
    def test_status_healthz_metrics_expose_drain_state(self):
        cfg = make_config(self.tmpdir)
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        status = svc.status()
        self.assertFalse(status["worker"]["in_flight"])
        self.assertFalse(status["worker"]["draining"])
        health = svc.healthz()
        self.assertFalse(health["draining"])
        self.assertFalse(health["worker"]["in_flight"])
        self.assertIn("niura_worker_in_flight 0", svc.metrics())
        self.assertIn("niura_worker_draining 0", svc.metrics())

        svc.worker_tick_started()
        svc.set_draining(True)
        health = svc.healthz()
        self.assertTrue(health["draining"])
        self.assertTrue(health["worker"]["in_flight"])
        self.assertTrue(health["worker"]["draining"])
        self.assertTrue(svc.status()["worker"]["draining"])
        self.assertTrue(svc.uptime()["worker"]["in_flight"])
        self.assertIn("niura_worker_in_flight 1", svc.metrics())
        self.assertIn("niura_worker_draining 1", svc.metrics())

        svc.worker_tick_finished()
        svc.set_draining(False)
        self.assertFalse(svc.healthz()["draining"])
        self.assertFalse(svc.status()["worker"]["in_flight"])

    def test_tick_duration_exposed_in_status_healthz_uptime_metrics(self):
        cfg = make_config(self.tmpdir)
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        self.assertIsNone(svc.status()["worker"]["last_tick_duration_s"])
        self.assertIsNone(svc.healthz()["worker"]["last_tick_duration_s"])
        self.assertIsNone(svc.uptime()["worker"]["last_tick_duration_s"])
        self.assertIn("niura_worker_last_tick_duration_seconds 0.000", svc.metrics())
        svc.record_worker_tick_duration(0.12345)
        self.assertEqual(svc.status()["worker"]["last_tick_duration_s"], 0.123)
        self.assertEqual(svc.healthz()["worker"]["last_tick_duration_s"], 0.123)
        self.assertEqual(svc.uptime()["worker"]["last_tick_duration_s"], 0.123)
        self.assertIn("niura_worker_last_tick_duration_seconds 0.123", svc.metrics())
        svc.record_worker_tick_duration(-1.0)
        self.assertEqual(svc.status()["worker"]["last_tick_duration_s"], 0.0)
        self.assertIn("niura_worker_last_tick_duration_seconds 0.000", svc.metrics())

    def test_queue_worker_marks_in_flight_during_tick(self):
        started = threading.Event()
        release = threading.Event()

        class SlowService:
            def __init__(self):
                self.flags = []

            def alerts(self):
                return []

            def process_once(self):
                started.set()
                release.wait(2.0)
                return {"sent_events": 0, "sent_emails": 0, "digest_emails": 0, "deferred": 0, "failed": 0}

            def worker_tick_started(self):
                self.flags.append("started")

            def record_worker_tick_duration(self, seconds):
                self.flags.append("duration")

            def worker_tick_finished(self):
                self.flags.append("finished")

            def record_worker_error(self, name):
                self.flags.append("error:" + name)

        svc = SlowService()
        wake = threading.Event()
        stop = threading.Event()
        worker = QueueWorker(svc, wake, stop, 0.05)
        worker.start()
        self.assertTrue(started.wait(2.0))
        self.assertTrue(worker.in_flight)
        self.assertEqual(svc.flags, ["started"])
        release.set()
        deadline = time.monotonic() + 2.0
        while worker.in_flight and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(worker.in_flight)
        self.assertEqual(svc.flags, ["started", "duration", "finished"])
        stop.set()
        wake.set()
        worker.join(timeout=2.0)
        self.assertFalse(worker.is_alive())


class WaitForDrainTests(unittest.TestCase):
    def test_returns_true_when_tick_finishes_before_timeout(self):
        worker = _FakeWorker(True)

        def finish():
            time.sleep(0.15)
            worker.in_flight = False

        threading.Thread(target=finish, daemon=True).start()
        t0 = time.monotonic()
        self.assertTrue(_wait_for_drain(worker, 3.0, poll=0.01))
        self.assertGreaterEqual(time.monotonic() - t0, 0.1)

    def test_returns_false_on_timeout(self):
        worker = _FakeWorker(True)
        t0 = time.monotonic()
        self.assertFalse(_wait_for_drain(worker, 0.2, poll=0.01))
        self.assertLess(time.monotonic() - t0, 3.0)

    def test_returns_immediately_when_idle(self):
        worker = _FakeWorker(False)
        t0 = time.monotonic()
        self.assertTrue(_wait_for_drain(worker, 5.0, poll=0.01))
        self.assertLess(time.monotonic() - t0, 0.1)


class DrainShutdownTests(unittest.TestCase):
    def test_shutdown_waits_for_inflight_tick(self):
        class FakeServer:
            def __init__(self):
                self.shutdown_event = threading.Event()
                self.shutdown_calls = 0

            def shutdown(self):
                self.shutdown_calls += 1
                self.shutdown_event.set()

        worker = _FakeWorker(True)
        server = FakeServer()
        thread = threading.Thread(target=daemon._drain_then_shutdown, args=(worker, server, 2.0), daemon=True)
        thread.start()
        time.sleep(0.15)
        self.assertFalse(server.shutdown_event.is_set())
        worker.in_flight = False
        self.assertTrue(server.shutdown_event.wait(5.0))
        thread.join(timeout=5.0)
        self.assertEqual(server.shutdown_calls, 1)

    def test_drain_timeout_still_shuts_down(self):
        class FakeServer:
            def __init__(self):
                self.shutdown_event = threading.Event()

            def shutdown(self):
                self.shutdown_event.set()

        worker = _FakeWorker(True)
        server = FakeServer()
        t0 = time.monotonic()
        daemon._drain_then_shutdown(worker, server, 0.2)
        elapsed = time.monotonic() - t0
        self.assertTrue(server.shutdown_event.is_set())
        self.assertGreaterEqual(elapsed, 0.1)
        self.assertLess(elapsed, 3.0)

    def test_zero_drain_shuts_down_immediately(self):
        class FakeServer:
            def __init__(self):
                self.shutdown_event = threading.Event()

            def shutdown(self):
                self.shutdown_event.set()

        worker = _FakeWorker(True)
        server = FakeServer()
        t0 = time.monotonic()
        daemon._drain_then_shutdown(worker, server, 0.0)
        self.assertTrue(server.shutdown_event.is_set())
        self.assertLess(time.monotonic() - t0, 0.1)


class DrainApiTests(TempDirTestCase):
    def _post(self, url, payload=b"{}", headers=None):
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        return urllib.request.urlopen(req, timeout=5)

    def test_api_drain_invokes_callback_and_healthz_shows_draining(self):
        cfg = make_config(self.tmpdir, NIURA_TICK_SECONDS="5", NIURA_POLL_SECONDS="60")
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        calls = []
        server = make_server(cfg, svc, port=0, drain_callback=lambda: (calls.append(1), svc.set_draining(True)))
        base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            with self._post(base + "/v1/drain") as resp:
                self.assertEqual(resp.status, 202)
                data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data, {"ok": True, "draining": True})
            deadline = time.monotonic() + 1.0
            while not calls and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(calls, [1])
            with urllib.request.urlopen(base + "/healthz", timeout=5) as resp:
                health = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(health["draining"])
            self.assertTrue(health["worker"]["draining"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_api_drain_unavailable_without_callback(self):
        cfg = make_config(self.tmpdir)
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        server = make_server(cfg, svc, port=0)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._post(base + "/v1/drain")
            self.assertEqual(ctx.exception.code, 503)
            body = json.loads(ctx.exception.read().decode("utf-8"))
            self.assertEqual(body["error"], "drain_unavailable")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_api_drain_requires_auth_when_token_configured(self):
        cfg = make_config(self.tmpdir, NIURA_API_TOKEN="test-token")
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        calls = []
        server = make_server(cfg, svc, port=0, drain_callback=lambda: calls.append(1))
        base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._post(base + "/v1/drain")
            self.assertEqual(ctx.exception.code, 401)
            self.assertEqual(calls, [])
            with self._post(base + "/v1/drain", headers={"Authorization": "Bearer test-token"}) as resp:
                self.assertEqual(resp.status, 202)
            deadline = time.monotonic() + 1.0
            while not calls and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(calls, [1])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class DaemonDrainProcessTests(TempDirTestCase):
    def test_daemon_process_sigterm_drains_and_exits_zero(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        home = os.path.join(self.tmpdir, "home")
        os.makedirs(home, mode=0o700, exist_ok=True)
        log_path = os.path.join(self.tmpdir, "daemon.log")
        env = dict(os.environ)
        env.update(
            {
                "NIURA_HOME": home,
                "NIURA_PORT": str(port),
                "NIURA_TRANSPORT": "mock",
                "NIURA_TICK_SECONDS": "1",
                "NIURA_DRAIN_SECONDS": "3",
                "NIURA_POLL_SECONDS": "60",
                "NIURA_OAUTH_TOKEN": os.path.join(self.tmpdir, "absent-oauth.json"),
                "NIURA_MAIL_ENV": os.path.join(self.tmpdir, "absent-mail.env"),
                "NIURA_LISTEN": "127.0.0.1:%d" % port,
            }
        )
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = repo
        with open(log_path, "wb") as log_file:
            proc = subprocess.Popen(
                [sys.executable, "-m", "niura_gmail.daemon", "--home", home, "--port", str(port), "--transport", "mock"],
                cwd=repo,
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
        try:
            deadline = time.monotonic() + 10.0
            healthy = False
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=1.0) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    if data.get("ok"):
                        healthy = True
                        break
                except OSError:
                    pass
                if proc.poll() is not None:
                    break
                time.sleep(0.1)
            self.assertTrue(healthy, "daemon did not start")
            proc.send_signal(signal.SIGTERM)
            rc = proc.wait(timeout=10.0)
            self.assertEqual(rc, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)
        with open(log_path, encoding="utf-8", errors="replace") as handle:
            log_text = handle.read()
        self.assertIn("draining and shutting down", log_text)
        self.assertIn("niura-gmaild stopped", log_text)

    def test_daemon_process_api_drain_exits_zero(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        home = os.path.join(self.tmpdir, "home")
        os.makedirs(home, mode=0o700, exist_ok=True)
        log_path = os.path.join(self.tmpdir, "daemon-api-drain.log")
        env = dict(os.environ)
        env.update(
            {
                "NIURA_HOME": home,
                "NIURA_PORT": str(port),
                "NIURA_TRANSPORT": "mock",
                "NIURA_TICK_SECONDS": "1",
                "NIURA_DRAIN_SECONDS": "3",
                "NIURA_POLL_SECONDS": "60",
                "NIURA_OAUTH_TOKEN": os.path.join(self.tmpdir, "absent-oauth.json"),
                "NIURA_MAIL_ENV": os.path.join(self.tmpdir, "absent-mail.env"),
                "NIURA_LISTEN": "127.0.0.1:%d" % port,
            }
        )
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = repo
        with open(log_path, "wb") as log_file:
            proc = subprocess.Popen(
                [sys.executable, "-m", "niura_gmail.daemon", "--home", home, "--port", str(port), "--transport", "mock"],
                cwd=repo,
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
        try:
            deadline = time.monotonic() + 10.0
            healthy = False
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=1.0) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    if data.get("ok"):
                        healthy = True
                        break
                except OSError:
                    pass
                if proc.poll() is not None:
                    break
                time.sleep(0.1)
            self.assertTrue(healthy, "daemon did not start")
            req = urllib.request.Request(
                "http://127.0.0.1:%d/v1/drain" % port,
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 202)
                body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(body, {"ok": True, "draining": True})
            rc = proc.wait(timeout=10.0)
            self.assertEqual(rc, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)
        with open(log_path, encoding="utf-8", errors="replace") as handle:
            log_text = handle.read()
        self.assertIn("drain requested via API, shutting down", log_text)
        self.assertIn("niura-gmaild stopped", log_text)


if __name__ == "__main__":
    unittest.main()
