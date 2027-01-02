import json
import os
import time
import stat
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from niura_gmail.audit import AuditLog
from niura_gmail.server import make_server
from niura_gmail.service import CapacityError, NiuraService
from niura_gmail.transport import (
    MockTransport,
    PermanentTransportError,
    QuotaExceededError,
    TransportError,
    UnconfiguredTransport,
)

from _helpers import FakeClock, TempDirTestCase, make_config


class CapacityTests(TempDirTestCase):
    def test_spool_files_limit_raises_capacity_error(self):
        cfg = make_config(self.tmpdir, NIURA_MAX_SPOOL_FILES="2")
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "a", "context": "x"})
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "b", "context": "x"})
        with self.assertRaises(CapacityError):
            svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "c", "context": "x"})
        self.assertEqual(svc.spool.count(), 2)

    def test_spool_bytes_limit(self):
        cfg = make_config(self.tmpdir, NIURA_MAX_SPOOL_BYTES="1024")
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(1798621200.0))
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "a", "context": "x" * 800})
        with self.assertRaises(CapacityError):
            svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "b", "context": "x" * 800})

    def test_spool_limit_frees_after_send(self):
        cfg = make_config(self.tmpdir, NIURA_MAX_SPOOL_FILES="1")
        clock = FakeClock(1798621200.0)
        transport = MockTransport()
        svc = NiuraService(cfg, transport=transport, clock=clock)
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "a", "context": "x"})
        svc.process_once()
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "b", "context": "x"})
        self.assertEqual(svc.spool.count(), 1)


class OrphanCleanupTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.transport = MockTransport()
        self.config = make_config(self.tmpdir, NIURA_ORPHAN_GRACE_SECONDS="10", NIURA_ORPHAN_SWEEP_SECONDS="0")
        self.clock = FakeClock(time.time())
        self.svc = NiuraService(self.config, transport=self.transport, clock=self.clock)

    def test_orphan_removed_referenced_kept(self):
        kept = self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "real", "context": "x"})
        self.svc.spool.write("evt_orphan", {"secret": "orphan"})
        self.assertEqual(self.svc.spool.count(), 2)
        self.clock.advance(20)
        out = self.svc.cleanup_orphans()
        self.assertEqual(out["orphaned_removed"], 1)
        self.assertGreater(out["bytes_freed"], 0)
        self.assertEqual(out["spool_files"], 1)
        self.assertTrue(self.svc.spool.exists(kept["id"] + ".json"))
        self.assertFalse(self.svc.spool.exists("evt_orphan.json"))
        audit = Path(self.config.audit_log).read_text(encoding="utf-8")
        self.assertIn("orphan_cleanup", audit)

    def test_orphan_within_grace_kept(self):
        self.svc.spool.write("evt_fresh", {"x": 1})
        self.clock.advance(1)
        out = self.svc.cleanup_orphans()
        self.assertEqual(out["orphaned_removed"], 0)
        self.assertEqual(self.svc.spool.count(), 1)
        self.clock.advance(30)
        out2 = self.svc.cleanup_orphans()
        self.assertEqual(out2["orphaned_removed"], 1)

    def test_grace_override_zero(self):
        self.svc.spool.write("evt_now", {"x": 1})
        out = self.svc.cleanup_orphans(grace_seconds=0)
        self.assertEqual(out["orphaned_removed"], 1)

    def test_automatic_sweep_on_tick(self):
        cfg = make_config(self.tmpdir, NIURA_ORPHAN_GRACE_SECONDS="0", NIURA_ORPHAN_SWEEP_SECONDS="60")
        svc = NiuraService(cfg, transport=self.transport, clock=self.clock)
        svc.spool.write("evt_auto", {"x": 1})
        svc.process_once()
        self.assertEqual(svc.spool.count(), 0)

    def test_dry_run_reports_without_deleting(self):
        kept = self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "real", "context": "x"})
        self.svc.spool.write("evt_orphan_dry", {"secret": "orphan"})
        self.clock.advance(20)
        out = self.svc.cleanup_orphans(dry_run=True)
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["would_shred"], 1)
        self.assertGreater(out["would_free_bytes"], 0)
        self.assertEqual(out["orphaned_removed"], 0)
        self.assertEqual(out["bytes_freed"], 0)
        self.assertEqual(out["spool_files"], 2)
        self.assertEqual(out["grace_seconds"], 10.0)
        self.assertTrue(self.svc.spool.exists("evt_orphan_dry.json"))
        self.assertTrue(self.svc.spool.exists(kept["id"] + ".json"))
        audit = Path(self.config.audit_log).read_text(encoding="utf-8") if Path(self.config.audit_log).exists() else ""
        self.assertNotIn("orphan_cleanup", audit)
        real = self.svc.cleanup_orphans()
        self.assertFalse(real["dry_run"])
        self.assertEqual(real["orphaned_removed"], 1)
        self.assertEqual(real["spool_files"], 1)

    def test_dry_run_respects_grace_and_referenced(self):
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "real", "context": "x"})
        self.svc.spool.write("evt_fresh_dry", {"x": 1})
        self.clock.advance(1)
        out = self.svc.cleanup_orphans(dry_run=True)
        self.assertEqual(out["would_shred"], 0)
        self.assertEqual(out["would_free_bytes"], 0)
        self.assertEqual(out["spool_files"], 2)
        out2 = self.svc.cleanup_orphans(dry_run=True, grace_seconds=0)
        self.assertEqual(out2["would_shred"], 1)
        self.assertTrue(self.svc.spool.exists("evt_fresh_dry.json"))

    def test_cleanup_api_dry_run(self):
        import threading as _threading
        import urllib.error as _urllib_error
        import urllib.request as _urllib

        from niura_gmail.server import make_server

        self.svc.spool.write("evt_api_dry", {"x": 1})
        server = make_server(self.config, self.svc, port=0)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = _threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            req = _urllib.Request(
                base + "/v1/spool/cleanup",
                data=b'{"grace_seconds": 0, "dry_run": true}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _urllib.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertTrue(data["dry_run"])
            self.assertEqual(data["would_shred"], 1)
            self.assertEqual(data["orphaned_removed"], 0)
            self.assertEqual(data["spool_files"], 1)
            self.assertTrue(self.svc.spool.exists("evt_api_dry.json"))
            bad = _urllib.Request(
                base + "/v1/spool/cleanup",
                data=b'{"dry_run": "yes"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(_urllib_error.HTTPError) as ctx:
                _urllib.urlopen(bad, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
            self.assertEqual(json.loads(ctx.exception.read().decode("utf-8"))["error"], "validation_error")
            req2 = _urllib.Request(
                base + "/v1/spool/cleanup",
                data=b'{"grace_seconds": 0}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _urllib.urlopen(req2, timeout=5) as resp:
                data2 = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(data2["dry_run"])
            self.assertEqual(data2["orphaned_removed"], 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_cleanup_api(self):
        import threading as _threading
        import urllib.request as _urllib

        from niura_gmail.server import make_server

        self.svc.spool.write("evt_api_orphan", {"x": 1})
        server = make_server(self.config, self.svc, port=0)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = _threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            req = _urllib.Request(
                base + "/v1/spool/cleanup",
                data=b'{"grace_seconds": 0}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _urllib.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["orphaned_removed"], 1)
            self.assertEqual(data["spool_files"], 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class AuditRotationTests(TempDirTestCase):
    def test_rotation_creates_backups_and_limits_count(self):
        path = Path(self.tmpdir) / "audit.log"
        audit = AuditLog(path, max_bytes=300, backups=2)
        for i in range(50):
            audit.log("sent", event_id="evt_%d" % i, sha256="a" * 8, size=10, status="sent")
        self.assertTrue(path.exists())
        self.assertTrue(Path(str(path) + ".1").exists())
        self.assertTrue(Path(str(path) + ".2").exists())
        self.assertFalse(Path(str(path) + ".3").exists())
        for p in (path, Path(str(path) + ".1"), Path(str(path) + ".2")):
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
            self.assertLessEqual(p.stat().st_size, 320)
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        self.assertTrue(lines)
        self.assertEqual(json.loads(lines[-1])["action"], "sent")

    def test_unlimited_by_default(self):
        path = Path(self.tmpdir) / "audit.log"
        audit = AuditLog(path)
        for i in range(20):
            audit.log("sent", event_id="evt_%d" % i)
        self.assertFalse(Path(str(path) + ".1").exists())


class AlertTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.clock = FakeClock(1798621200.0)
        self.transport = MockTransport()
        self.config = make_config(self.tmpdir, NIURA_STALL_SECONDS="60")
        self.svc = NiuraService(self.config, transport=self.transport, clock=self.clock)

    def codes(self):
        return {a["code"] for a in self.svc.alerts()}

    def test_no_alerts_when_healthy(self):
        self.assertEqual(self.codes(), set())

    def test_transport_unconfigured_alert(self):
        svc = NiuraService(self.config, transport=UnconfiguredTransport(), clock=self.clock)
        codes = {a["code"] for a in svc.alerts()}
        self.assertIn("transport_unconfigured", codes)
        self.assertIn('niura_alert_state{code="transport_unconfigured"} 1', svc.metrics())
        self.assertIn("transport_unconfigured", svc.healthz()["alerts"])

    def test_queue_stalled_alert(self):
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"})
        self.assertNotIn("queue_stalled", self.codes())
        self.clock.advance(120)
        self.assertIn("queue_stalled", self.codes())
        self.assertIn('niura_alert_state{code="queue_stalled"} 1', self.svc.metrics())
        self.svc.process_once()
        self.assertNotIn("queue_stalled", self.codes())

    def test_quota_exhausted_alert(self):
        self.svc.quota.record_sent(self.clock(), 480)
        self.assertIn("quota_exhausted", self.codes())
        self.clock.advance(120)
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"})
        self.clock.advance(120)
        self.assertNotIn("queue_stalled", self.codes())

    def test_worker_stalled_alert_and_tick_age_metric(self):
        self.svc.process_once()
        self.assertNotIn("worker_stalled", self.codes())
        self.assertFalse(self.svc.uptime()["worker"]["stalled"])
        self.clock.advance(61)
        self.assertIn("worker_stalled", self.codes())
        self.assertTrue(self.svc.uptime()["worker"]["stalled"])
        self.assertEqual(self.svc.uptime()["worker"]["tick_age_s"], 61.0)
        self.assertTrue(self.svc.status()["worker"]["stalled"])
        self.assertEqual(self.svc.status()["worker"]["tick_age_s"], 61.0)
        self.assertIn('niura_alert_state{code="worker_stalled"} 1', self.svc.metrics())
        self.assertIn("niura_worker_last_tick_age_seconds 61.000", self.svc.metrics())
        self.assertIn("niura_worker_stalled 1", self.svc.metrics())
        self.svc.process_once()
        self.assertNotIn("worker_stalled", self.codes())
        self.assertIn("niura_worker_stalled 0", self.svc.metrics())

    def test_recent_failures_alert(self):
        self.transport.script.append(PermanentTransportError("bad", code="http_400"))
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"})
        self.svc.process_once()
        self.assertIn("recent_failures", self.codes())
        self.clock.advance(3700)
        self.assertNotIn("recent_failures", self.codes())

    def test_worker_errors_visible_in_status_and_metrics(self):
        worker = self.svc.status()["worker"]
        self.assertEqual(worker["errors_total"], 0)
        self.assertIsNone(worker["last_error"])
        self.svc.record_worker_error("Boom")
        worker = self.svc.status()["worker"]
        self.assertEqual(worker["errors_total"], 1)
        self.assertEqual(worker["last_error"], "Boom")
        self.assertIsNotNone(worker["last_error_at"])
        self.assertIn("worker_errors", self.codes())
        self.assertIn('niura_alert_state{code="worker_errors"} 1', self.svc.metrics())
        self.assertIn("niura_worker_errors_total 1", self.svc.metrics())
        self.assertEqual(self.svc.uptime()["worker"]["errors_total"], 1)
        self.assertEqual(self.svc.uptime()["worker"]["last_error"], "Boom")
        self.clock.advance(901)
        self.assertNotIn("worker_errors", self.codes())

    def test_status_provider_errors_default_zero(self):
        self.assertEqual(self.svc.status()["provider_errors"], {"rate_limit_403": 0, "quota_exceeded": 0})

    def test_status_includes_alerts_and_spool_bytes(self):
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"})
        status = self.svc.status()
        self.assertIn("alerts", status)
        self.assertIsInstance(status["alerts"], list)
        self.assertGreater(status["spool_bytes"], 0)
        self.assertIsNotNone(status["oldest_pending_at"])

    def test_info_and_transport_metrics(self):
        info = self.svc.info()
        self.assertEqual(info["service"], "niura-gmaild")
        self.assertTrue(info["features"]["deterministic_ids"])
        self.assertTrue(info["features"]["drafts"])
        self.assertEqual(info["limits"]["daily_limit"], 480)
        self.assertEqual(info["limits"]["quota_profile"], "consumer")
        metrics = self.svc.metrics()
        self.assertIn('niura_transport_info{transport="mock"} 1', metrics)
        self.assertIn("niura_spool_oldest_file_seconds 0.000", metrics)
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"})
        self.clock.advance(45)
        self.assertIn("niura_spool_oldest_file_seconds 45.000", self.svc.metrics())

    def test_metrics_observability_series(self):
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"})
        metrics = self.svc.metrics()
        for needle in (
            "niura_daemon_start_time_seconds",
            "niura_queue_pending 1",
            "niura_queue_oldest_pending_seconds",
            "niura_last_sent_timestamp_seconds",
            "niura_last_tick_timestamp_seconds",
            "niura_spool_bytes",
            'niura_alert_state{code="quota_exhausted"} 0',
            'niura_provider_errors_total{kind="rate_limit_403"} 0',
            'niura_provider_errors_total{kind="quota_exceeded"} 0',
        ):
            self.assertIn(needle, metrics)

    def test_provider_error_counters_increment(self):
        transport = MockTransport(
            script=[
                TransportError("rate", code="rate_limit_403", retryable=True),
                QuotaExceededError("mailbox quota"),
            ]
        )
        svc = NiuraService(make_config(self.tmpdir), transport=transport, clock=FakeClock(1798621200.0))
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "a", "context": "x"})
        svc.process_once()
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "b", "context": "y"})
        svc.process_once()
        metrics = svc.metrics()
        self.assertIn('niura_provider_errors_total{kind="rate_limit_403"} 1', metrics)
        self.assertIn('niura_provider_errors_total{kind="quota_exceeded"} 1', metrics)
        status = svc.status()
        self.assertEqual(status["provider_errors"], {"rate_limit_403": 1, "quota_exceeded": 1})


class AlertsApiTests(TempDirTestCase):
    def test_alerts_endpoint_and_429_on_full_spool(self):
        config = make_config(self.tmpdir, NIURA_MAX_SPOOL_FILES="1", NIURA_STALL_SECONDS="60")
        service = NiuraService(config, transport=MockTransport())
        server = make_server(config, service, port=0)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        try:
            body = json.dumps({"sender": "Capy Agent", "kind": "summary", "title": "a", "context": "x"}).encode()
            req = urllib.request.Request(base + "/v1/send", data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 202)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 429)
            err_body = json.loads(ctx.exception.read().decode())
            self.assertEqual(err_body["error"], "spool_full")
            ctx.exception.close()
            with urllib.request.urlopen(base + "/v1/alerts", timeout=5) as resp:
                data = json.loads(resp.read().decode())
            self.assertTrue(data["ok"])
            self.assertIsInstance(data["alerts"], list)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
