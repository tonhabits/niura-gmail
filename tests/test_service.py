import json
import os
import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path

from niura_gmail.audit import ALLOWED_FIELDS
from niura_gmail.service import NiuraService, ValidationError
from niura_gmail.transport import (
    MockTransport,
    PermanentTransportError,
    QuotaExceededError,
    TransportError,
)

from _helpers import FakeClock, TempDirTestCase, make_config


def ts(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp()


BASE = ts(2026, 12, 30, 9, 0)


def payload(kind="summary", title="Kartu", sender="Capy Agent · test", **extra):
    data = {
        "sender": sender,
        "kind": kind,
        "title": title,
        "context": "isi laporan",
    }
    data.update(extra)
    return data


class ServiceTestBase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.clock = FakeClock(BASE)
        self.transport = MockTransport()
        self.config = make_config(self.tmpdir)
        self.svc = NiuraService(self.config, transport=self.transport, clock=self.clock)

    def db_rows(self, where="", params=()):
        conn = sqlite3.connect(self.config.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM events " + where, params).fetchall()]
        finally:
            conn.close()

    def audit_entries(self):
        path = self.config.audit_log
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class EnqueueTests(ServiceTestBase):
    def test_enqueue_creates_queued_event_and_spool(self):
        res = self.svc.enqueue(payload(dedupe_key="k1"))
        self.assertFalse(res["duplicate"])
        self.assertEqual(res["status"], "queued")
        self.assertEqual(res["priority"], 10)
        rows = self.db_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "queued")
        self.assertTrue(self.svc.spool.exists(rows[0]["spool_name"]))
        audit = self.audit_entries()
        self.assertEqual(audit[-1]["action"], "enqueue")
        self.assertEqual(audit[-1]["event_id"], res["id"])
        self.assertNotIn("title", audit[-1])

    def test_dedupe_key_idempotent(self):
        first = self.svc.enqueue(payload(dedupe_key="same-key"))
        second = self.svc.enqueue(payload(title="Different", dedupe_key="same-key"))
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(self.db_rows()), 1)
        self.assertEqual(self.svc.spool.count(), 1)

    def test_dedupe_after_sent(self):
        first = self.svc.enqueue(payload(dedupe_key="once"))
        self.svc.process_once()
        second = self.svc.enqueue(payload(dedupe_key="once"))
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["status"], "sent")
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(self.transport.sent), 1)

    def test_dedupe_empty_string_treated_as_none(self):
        a = self.svc.enqueue(payload(dedupe_key=""))
        b = self.svc.enqueue(payload(dedupe_key=""))
        self.assertNotEqual(a["id"], b["id"])
        self.assertFalse(b["duplicate"])
        self.assertIsNone(a["dedupe_key"])

    def test_priority_defaults_by_kind(self):
        req = self.svc.enqueue(payload(kind="request", title="R"))
        rep = self.svc.enqueue(payload(kind="report", title="D"))
        summ = self.svc.enqueue(payload(kind="summary", title="S"))
        self.assertEqual(req["priority"], 30)
        self.assertEqual(rep["priority"], 20)
        self.assertEqual(summ["priority"], 10)

    def test_explicit_priority_override(self):
        res = self.svc.enqueue(payload(priority=100))
        self.assertEqual(res["priority"], 100)

    def test_validation_errors(self):
        cases = [
            {},
            payload(kind="unknown"),
            payload(sender=""),
            {"kind": "summary", "sender": "x", "title": ""},
            payload(options="not-a-list"),
            payload(options=[{"detail": "no title"}]),
            payload(priority=True),
            payload(priority=-1),
            payload(dedupe_key=123),
            payload(title="x" * 301),
            payload(context=123),
        ]
        for bad in cases:
            with self.assertRaises(ValidationError, msg=str(bad)[:80]):
                self.svc.enqueue(bad)
        self.assertEqual(self.svc.spool.count(), 0)

    def test_payload_too_large_rejected(self):
        with self.assertRaises(ValidationError):
            self.svc.enqueue(payload(context="x" * (2 * 1024 * 1024 + 10)))


class OrderingAndDeliveryTests(ServiceTestBase):
    def test_priority_order_request_report_summary(self):
        self.svc.enqueue(payload(kind="summary", title="S1"))
        self.svc.enqueue(payload(kind="report", title="D1"))
        self.svc.enqueue(payload(kind="request", title="R1"))
        self.clock.advance(5)
        self.svc.enqueue(payload(kind="summary", title="S2"))
        result = self.svc.process_once()
        self.assertEqual(result["sent_events"], 4)
        subjects = [m["subject"] for m in self.transport.sent]
        self.assertTrue(subjects[0].startswith("[Capy Agent · test] request — R1"))
        self.assertTrue(subjects[1].startswith("[Capy Agent · test] report — D1"))
        self.assertTrue(subjects[2].startswith("[Capy Agent · test] summary — S1"))
        self.assertTrue(subjects[3].startswith("[Capy Agent · test] summary — S2"))

    def test_success_marks_sent_shreds_spool_and_records_quota(self):
        res = self.svc.enqueue(payload(dedupe_key="d1"))
        result = self.svc.process_once()
        self.assertEqual(result["sent_emails"], 1)
        self.assertEqual(result["sent_events"], 1)
        self.assertEqual(len(self.transport.sent), 1)
        self.assertIn("isi laporan", self.transport.sent[0]["html"])
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["attempts"], 1)
        self.assertIsNotNone(row["sent_at"])
        self.assertIsNone(row["spool_name"])
        self.assertEqual(row["transport"], "mock")
        self.assertEqual(self.svc.spool.count(), 0)
        snap = self.svc.quota.snapshot(BASE)
        self.assertEqual(snap.used, 1)
        self.assertEqual(snap.remaining, 479)
        actions = [a["action"] for a in self.audit_entries()]
        self.assertIn("sent", actions)
        self.assertIn("shred", actions)

    def test_status_and_metrics_reflect_queue(self):
        self.svc.enqueue(payload(kind="request", title="A"))
        self.svc.enqueue(payload(kind="summary", title="B"))
        status = self.svc.status()
        self.assertEqual(status["queue"]["by_status"]["queued"], 2)
        self.assertEqual(status["queue"]["by_kind"]["request"]["queued"], 1)
        self.assertEqual(status["quota"]["limit"], 480)
        self.assertEqual(status["transport"], "mock")
        self.assertTrue(self.svc.healthz()["ok"])
        metrics = self.svc.metrics()
        self.assertIn('niura_queue_events{kind="request",status="queued"} 1', metrics)
        self.assertIn("niura_quota_limit 480", metrics)
        self.assertIn("niura_spool_files 2", metrics)

    def test_events_metadata_excludes_content(self):
        res = self.svc.enqueue(payload(title="Rahasia", context="isi rahasia"))
        listing = self.svc.events()
        self.assertEqual(listing["count"], 1)
        item = listing["events"][0]
        self.assertEqual(item["id"], res["id"])
        self.assertTrue(item["payload_available"])
        self.assertNotIn("title", item)
        self.assertNotIn("context", item)
        self.assertNotIn("Rahasia", json.dumps(item))
        with self.assertRaises(ValidationError):
            self.svc.events(status="bogus")

    def test_max_batches_limits_flush(self):
        for i in range(5):
            self.svc.enqueue(payload(title="K%d" % i))
        result = self.svc.process_once(max_batches=2)
        self.assertEqual(result["sent_emails"], 2)
        self.assertEqual(result["batches"], 2)
        self.assertEqual(self.svc.status()["queue"]["by_status"]["queued"], 3)


class QuotaTests(ServiceTestBase):
    def test_quota_limit_defers_until_reset(self):
        self.svc = NiuraService(
            make_config(self.tmpdir, NIURA_DAILY_LIMIT="2", NIURA_BATCH_RESERVE="0", NIURA_BATCH_MAX="1"),
            transport=self.transport,
            clock=self.clock,
        )
        ids = [self.svc.enqueue(payload(title="K%d" % i))["id"] for i in range(3)]
        result = self.svc.process_once()
        self.assertEqual(result["sent_events"], 2)
        self.assertEqual(result["deferred"], 1)
        rows = {r["id"]: r for r in self.db_rows()}
        self.assertEqual(rows[ids[0]]["status"], "sent")
        self.assertEqual(rows[ids[1]]["status"], "sent")
        self.assertEqual(rows[ids[2]]["status"], "deferred")
        self.assertEqual(rows[ids[2]]["last_error"], "quota_exhausted")
        self.assertEqual(rows[ids[2]]["next_attempt_at"], ts(2026, 12, 31, 8, 0))
        self.assertTrue(self.svc.spool.exists(rows[ids[2]]["spool_name"]))
        self.assertEqual(self.svc.spool.count(), 1)
        self.assertEqual(self.svc.quota.snapshot(BASE).used, 2)

        # Not due before reset
        self.clock.t = ts(2026, 12, 31, 7, 59)
        result2 = self.svc.process_once()
        self.assertEqual(result2["sent_events"], 0)
        self.assertEqual(len(self.transport.sent), 2)

        # Due at reset; new quota day
        self.clock.t = ts(2026, 12, 31, 8, 0)
        result3 = self.svc.process_once()
        self.assertEqual(result3["sent_events"], 1)
        self.assertEqual(self.svc.quota.snapshot(self.clock.t).used, 1)
        self.assertEqual(self.svc.quota.snapshot(self.clock.t).day, "2026-12-31")
        self.assertEqual(self.svc.spool.count(), 0)

    def test_provider_quota_exceeded_defers_without_burning_attempts(self):
        self.transport.script.append(QuotaExceededError("too many emails daily"))
        ids = [self.svc.enqueue(payload(title="K%d" % i))["id"] for i in range(2)]
        result = self.svc.process_once()
        self.assertEqual(result["sent_events"], 0)
        self.assertEqual(result["deferred"], 2)
        rows = {r["id"]: r for r in self.db_rows()}
        for evt_id in ids:
            self.assertEqual(rows[evt_id]["status"], "deferred")
            self.assertIn(rows[evt_id]["last_error"], ("provider_quota_exceeded", "quota_exhausted"))
            self.assertEqual(rows[evt_id]["attempts"], 0)
            self.assertEqual(rows[evt_id]["next_attempt_at"], ts(2026, 12, 31, 8, 0))
            self.assertTrue(self.svc.spool.exists(rows[evt_id]["spool_name"]))
        snap = self.svc.quota.snapshot(BASE)
        self.assertTrue(snap.exhausted)
        self.assertEqual(snap.used, 0)

        # Second flush same day sends nothing
        self.clock.advance(60)
        result2 = self.svc.process_once()
        self.assertEqual(result2["sent_events"], 0)
        self.assertEqual(len(self.transport.sent), 0)

        # Next quota day clears exhausted and delivers
        self.clock.t = ts(2026, 12, 31, 8, 0)
        result3 = self.svc.process_once()
        self.assertEqual(result3["sent_events"], 2)
        self.assertFalse(self.svc.quota.snapshot(self.clock.t).exhausted)
        self.assertEqual(self.svc.spool.count(), 0)

    def test_provider_quota_exhaustion_during_batch_defers_rest(self):
        self.svc = NiuraService(
            make_config(self.tmpdir, NIURA_DAILY_LIMIT="5", NIURA_BATCH_RESERVE="0"),
            transport=self.transport,
            clock=self.clock,
        )
        self.transport.script.append(None)
        self.transport.script.append(QuotaExceededError("daily limit"))
        for i in range(3):
            self.svc.enqueue(payload(kind="request", title="R%d" % i))
        result = self.svc.process_once()
        self.assertEqual(result["sent_events"], 1)
        self.assertEqual(result["deferred"], 2)
        statuses = sorted(r["status"] for r in self.db_rows())
        self.assertEqual(statuses, ["deferred", "deferred", "sent"])


class RetryTests(ServiceTestBase):
    def test_retry_backoff_then_success(self):
        self.transport.script.append(TransportError("network down", code="network_error"))
        res = self.svc.enqueue(payload(title="Retry"))
        result = self.svc.process_once()
        self.assertEqual(result["sent_events"], 0)
        self.assertEqual(result["deferred"], 1)
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["status"], "deferred")
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["last_error"], "network_error")
        self.assertEqual(row["next_attempt_at"], BASE + 30)
        self.assertTrue(self.svc.spool.exists(row["spool_name"]))
        self.assertEqual(self.svc.quota.snapshot(BASE).used, 0)

        # Not due yet
        result2 = self.svc.process_once()
        self.assertEqual(result2["sent_events"], 0)
        self.assertEqual(len(self.transport.sent), 0)

        # Due after backoff
        self.clock.t = BASE + 30
        result3 = self.svc.process_once()
        self.assertEqual(result3["sent_events"], 1)
        row2 = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row2["status"], "sent")
        self.assertEqual(row2["attempts"], 2)
        self.assertEqual(self.svc.spool.count(), 0)

    def test_backoff_grows_and_caps(self):
        self.svc = NiuraService(
            make_config(self.tmpdir, NIURA_BACKOFF_BASE="10", NIURA_BACKOFF_MAX="25", NIURA_MAX_ATTEMPTS="5"),
            transport=self.transport,
            clock=self.clock,
        )
        self.transport.script.extend([TransportError("e1"), TransportError("e2"), TransportError("e3")])
        res = self.svc.enqueue(payload(title="Backoff"))
        self.svc.process_once()
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["next_attempt_at"], BASE + 10)
        self.clock.t = BASE + 10
        self.svc.process_once()
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["next_attempt_at"], BASE + 10 + 20)
        self.clock.t = BASE + 30
        self.svc.process_once()
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["next_attempt_at"], BASE + 30 + 25)

    def test_max_attempts_fails_and_shreds(self):
        self.svc = NiuraService(
            make_config(self.tmpdir, NIURA_MAX_ATTEMPTS="2", NIURA_BACKOFF_BASE="10"),
            transport=self.transport,
            clock=self.clock,
        )
        self.transport.script.extend([TransportError("e1"), TransportError("e2")])
        res = self.svc.enqueue(payload(title="Fail"))
        self.svc.process_once()
        self.clock.advance(10)
        result = self.svc.process_once()
        self.assertEqual(result["failed"], 1)
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(row["last_error"], "transport_error")
        self.assertIsNone(row["spool_name"])
        self.assertEqual(self.svc.spool.count(), 0)
        replay = self.svc.replay()
        self.assertEqual(replay["replayed"], [])
        self.assertEqual(replay["skipped"][0]["reason"], "payload_shredded")

    def test_permanent_error_fails_immediately(self):
        self.transport.script.append(PermanentTransportError("bad payload", code="http_400"))
        res = self.svc.enqueue(payload(title="Perm"))
        result = self.svc.process_once()
        self.assertEqual(result["failed"], 1)
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["last_error"], "http_400")
        self.assertEqual(self.svc.spool.count(), 0)
        self.assertEqual(self.svc.quota.snapshot(BASE).used, 0)

    def test_unexpected_transport_exception_is_retryable(self):
        def boom(**kwargs):
            raise RuntimeError("bug")

        self.transport.script.append(boom)
        res = self.svc.enqueue(payload(title="Boom"))
        result = self.svc.process_once()
        self.assertEqual(result["deferred"], 1)
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["last_error"], "unexpected_transport_error")
        self.assertEqual(row["status"], "deferred")

    def test_missing_spool_fails_event(self):
        res = self.svc.enqueue(payload(title="Ghost"))
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        os.unlink(Path(self.config.spool_dir) / row["spool_name"])
        result = self.svc.process_once()
        self.assertEqual(result["failed"], 1)
        row2 = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row2["status"], "failed")
        self.assertEqual(row2["last_error"], "spool_missing")


class BatchingTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.clock = FakeClock(BASE)
        self.transport = MockTransport()

    def test_pressure_batches_same_kind_into_digest(self):
        config = make_config(self.tmpdir, NIURA_DAILY_LIMIT="10", NIURA_BATCH_MAX="4", NIURA_BATCH_RESERVE="1")
        svc = NiuraService(config, transport=self.transport, clock=self.clock)
        ids = []
        for i in range(12):
            ids.append(svc.enqueue(payload(kind="summary", title="S%d" % i))["id"])
        result = svc.process_once()
        self.assertEqual(result["sent_emails"], 3)
        self.assertEqual(result["sent_events"], 12)
        self.assertEqual(result["digest_emails"], 3)
        self.assertEqual(len(self.transport.sent), 3)
        for msg in self.transport.sent:
            self.assertIn("digest — 4 kartu", msg["subject"])
            self.assertEqual(msg["html"].count("data-niura-card="), 4)
            self.assertIn("Niura digest", msg["html"])
        self.assertEqual(svc.quota.snapshot(BASE).used, 3)
        rows = [r for r in svc.events()["events"] if r["id"] in ids]
        self.assertTrue(all(r["status"] == "sent" for r in rows))
        batch_ids = {r["batch_id"] for r in rows}
        self.assertEqual(len(batch_ids), 3)
        self.assertTrue(all(b and b.startswith("bat_") for b in batch_ids))
        self.assertEqual(svc.spool.count(), 0)

    def test_batch_when_remaining_at_or_below_reserve(self):
        config = make_config(self.tmpdir, NIURA_DAILY_LIMIT="8", NIURA_BATCH_MAX="4", NIURA_BATCH_RESERVE="8")
        svc = NiuraService(config, transport=self.transport, clock=self.clock)
        for i in range(3):
            svc.enqueue(payload(kind="summary", title="S%d" % i))
        result = svc.process_once()
        self.assertEqual(result["sent_emails"], 1)
        self.assertEqual(result["sent_events"], 3)
        self.assertEqual(result["digest_emails"], 1)
        self.assertIn("digest — 3 kartu", self.transport.sent[0]["subject"])
        self.assertEqual(svc.quota.snapshot(BASE).used, 1)

    def test_force_batch_config(self):
        config = make_config(self.tmpdir, NIURA_FORCE_BATCH="true", NIURA_BATCH_MAX="2")
        svc = NiuraService(config, transport=self.transport, clock=self.clock)
        svc.enqueue(payload(kind="request", title="R1"))
        svc.enqueue(payload(kind="request", title="R2"))
        result = svc.process_once()
        self.assertEqual(result["digest_emails"], 1)
        self.assertEqual(result["sent_emails"], 1)
        self.assertIn("digest — 2 kartu", self.transport.sent[0]["subject"])
        self.assertIn("isi laporan", self.transport.sent[0]["html"])

    def test_batch_priority_lane_first_then_other_kinds(self):
        config = make_config(self.tmpdir, NIURA_DAILY_LIMIT="3", NIURA_BATCH_MAX="4", NIURA_BATCH_RESERVE="1")
        svc = NiuraService(config, transport=self.transport, clock=self.clock)
        for i in range(6):
            svc.enqueue(payload(kind="summary", title="S%d" % i))
        svc.enqueue(payload(kind="request", title="Urgent"))
        result = svc.process_once()
        self.assertEqual(result["sent_emails"], 3)
        self.assertTrue(self.transport.sent[0]["subject"].endswith("request — Urgent"))
        self.assertIn("digest — 4 kartu", self.transport.sent[1]["subject"])
        self.assertIn("digest — 2 kartu", self.transport.sent[2]["subject"])

    def test_no_batch_when_not_under_pressure(self):
        svc = NiuraService(make_config(self.tmpdir), transport=self.transport, clock=self.clock)
        for i in range(3):
            svc.enqueue(payload(kind="summary", title="S%d" % i))
        result = svc.process_once()
        self.assertEqual(result["sent_emails"], 3)
        self.assertEqual(result["digest_emails"], 0)
        self.assertTrue(all("digest" not in m["subject"] for m in self.transport.sent))


class ReplayTests(ServiceTestBase):
    def test_replay_requeues_deferred_with_payload(self):
        self.transport.script.append(QuotaExceededError("quota"))
        res = self.svc.enqueue(payload(title="Replay me"))
        self.svc.process_once()
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["status"], "deferred")
        replay = self.svc.replay(ids=[res["id"]])
        self.assertEqual(replay["replayed"], [res["id"]])
        row2 = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row2["status"], "queued")
        self.assertEqual(row2["attempts"], 0)
        self.assertIsNone(row2["next_attempt_at"])
        self.assertIsNone(row2["last_error"])
        self.clock.t = ts(2026, 12, 31, 8, 0)
        result = self.svc.process_once()
        self.assertEqual(result["sent_events"], 1)

    def test_replay_skips_sent(self):
        res = self.svc.enqueue(payload())
        self.svc.process_once()
        replay = self.svc.replay(ids=[res["id"]])
        self.assertEqual(replay["replayed"], [])
        self.assertEqual(replay["skipped"][0]["reason"], "already_sent")

    def test_replay_dry_run_reports_without_mutation(self):
        self.transport.script.append(QuotaExceededError("quota"))
        res = self.svc.enqueue(payload(title="Dry run me"))
        self.svc.process_once()
        row = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row["status"], "deferred")
        audit_path = Path(self.svc.config.audit_log)
        before = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        dry = self.svc.replay(ids=[res["id"]], dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["would_replay"], [res["id"]])
        self.assertEqual(dry["replayed"], [])
        self.assertEqual(dry["skipped"], [])
        row2 = self.db_rows("WHERE id = ?", (res["id"],))[0]
        self.assertEqual(row2["status"], "deferred")
        self.assertEqual(row2["attempts"], row["attempts"])
        after = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        self.assertEqual(after, before)
        real = self.svc.replay(ids=[res["id"]])
        self.assertFalse(real["dry_run"])
        self.assertEqual(real["replayed"], [res["id"]])
        self.assertEqual(self.db_rows("WHERE id = ?", (res["id"],))[0]["status"], "queued")

    def test_replay_dry_run_skips_sent_and_shredded(self):
        sent = self.svc.enqueue(payload(title="Already sent"))
        self.svc.process_once()
        self.transport.script.append(QuotaExceededError("quota"))
        deferred = self.svc.enqueue(payload(title="Shredded payload"))
        self.svc.process_once()
        row = self.db_rows("WHERE id = ?", (deferred["id"],))[0]
        self.svc.spool.shred(row["spool_name"])
        audit_path = Path(self.svc.config.audit_log)
        before = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        dry = self.svc.replay(ids=[sent["id"], deferred["id"]], dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["would_replay"], [])
        self.assertEqual(dry["replayed"], [])
        reasons = {item["id"]: item["reason"] for item in dry["skipped"]}
        self.assertEqual(reasons[sent["id"]], "already_sent")
        self.assertEqual(reasons[deferred["id"]], "payload_shredded")
        after = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        self.assertEqual(after, before)
        self.assertEqual(self.db_rows("WHERE id = ?", (deferred["id"],))[0]["status"], "deferred")


class ZdrTests(ServiceTestBase):
    def test_no_content_in_audit_or_database_after_send(self):
        secret_title = "RAHASIA-TITLE-123"
        secret_body = "RAHASIA-BODY-456"
        secret_sender = "Capy Agent · rahasia"
        res = self.svc.enqueue(
            payload(
                kind="request",
                title=secret_title,
                sender=secret_sender,
                context=secret_body,
                options=[{"title": "Opsi-Rahasia-789", "detail": "detail-rahasia"}],
                dedupe_key="dedupe-secret-key",
            )
        )
        self.svc.process_once()
        self.assertEqual(self.svc.spool.count(), 0)
        audit_raw = Path(self.config.audit_log).read_text(encoding="utf-8")
        for secret in (secret_title, secret_body, secret_sender, "Opsi-Rahasia-789", "detail-rahasia"):
            self.assertNotIn(secret, audit_raw)
        for entry in self.audit_entries():
            self.assertLessEqual(set(entry.keys()), ALLOWED_FIELDS | {"ts", "action"})
        conn = sqlite3.connect(self.config.db_path)
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(events)").fetchall()]
            self.assertEqual(
                set(cols),
                {
                    "id", "dedupe_key", "kind", "priority", "status", "payload_sha256",
                    "payload_size", "spool_name", "created_at", "updated_at", "attempts",
                    "next_attempt_at", "sent_at", "transport", "last_error", "batch_id",
                    "thread_id", "thread_key", "draft",
                },
            )
            row = conn.execute("SELECT * FROM events WHERE id = ?", (res["id"],)).fetchone()
            dump = " ".join(str(v) for v in row)
            for secret in (secret_title, secret_body, secret_sender, "Opsi-Rahasia-789"):
                self.assertNotIn(secret, dump)
        finally:
            conn.close()
        self.assertEqual(stat_mode(self.config.db_path), 0o600)
        self.assertEqual(stat_mode(self.config.audit_log), 0o600)

    def test_failed_event_shreds_spool(self):
        self.transport.script.append(PermanentTransportError("bad", code="http_400"))
        self.svc.enqueue(payload(title="Gagal"))
        self.svc.process_once()
        self.assertEqual(self.svc.spool.count(), 0)
        shred_entries = [a for a in self.audit_entries() if a["action"] == "shred"]
        self.assertEqual(len(shred_entries), 1)
        self.assertEqual(shred_entries[0]["reason"], "failed")


def stat_mode(path):
    import stat as stat_mod

    return stat_mod.S_IMODE(os.stat(path).st_mode)


if __name__ == "__main__":
    unittest.main()
