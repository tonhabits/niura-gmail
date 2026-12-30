import unittest
from datetime import datetime, timezone

from niura_gmail.db import Database
from niura_gmail.quota import QuotaGovernor, next_reset, quota_day

from _helpers import TempDirTestCase


def ts(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp()


class QuotaDayTests(unittest.TestCase):
    def test_quota_day_resets_at_0800_utc(self):
        self.assertEqual(quota_day(ts(2026, 12, 30, 7, 59), 8), "2026-12-29")
        self.assertEqual(quota_day(ts(2026, 12, 30, 8, 0), 8), "2026-12-30")
        self.assertEqual(quota_day(ts(2026, 12, 30, 23, 59), 8), "2026-12-30")

    def test_next_reset(self):
        before = next_reset(ts(2026, 12, 30, 7, 0), 8)
        self.assertEqual(before, ts(2026, 12, 30, 8, 0))
        at = next_reset(ts(2026, 12, 30, 8, 0), 8)
        self.assertEqual(at, ts(2026, 12, 31, 8, 0))

    def test_custom_reset_hour(self):
        self.assertEqual(quota_day(ts(2026, 12, 30, 0, 30), 0), "2026-12-30")
        self.assertEqual(quota_day(ts(2026, 12, 29, 23, 30), 0), "2026-12-29")


class QuotaGovernorTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.db = Database(f"{self.tmpdir}/queue.db")
        self.gov = QuotaGovernor(self.db, daily_limit=480, reset_hour=8)

    def test_default_limit_and_snapshot(self):
        now = ts(2026, 12, 30, 9, 0)
        snap = self.gov.snapshot(now)
        self.assertEqual(snap.day, "2026-12-30")
        self.assertEqual(snap.limit, 480)
        self.assertEqual(snap.used, 0)
        self.assertEqual(snap.remaining, 480)
        self.assertFalse(snap.exhausted)
        self.assertEqual(snap.reset_at, ts(2026, 12, 31, 8, 0))

    def test_record_sent_and_rollover(self):
        now = ts(2026, 12, 30, 9, 0)
        self.gov.record_sent(now, 3)
        snap = self.gov.snapshot(now)
        self.assertEqual(snap.used, 3)
        self.assertEqual(snap.remaining, 477)
        after_reset = ts(2026, 12, 31, 8, 0)
        snap2 = self.gov.snapshot(after_reset)
        self.assertEqual(snap2.day, "2026-12-31")
        self.assertEqual(snap2.used, 0)
        self.assertEqual(snap2.remaining, 480)

    def test_mark_exhausted_and_new_day(self):
        now = ts(2026, 12, 30, 12, 0)
        self.gov.record_sent(now, 2)
        self.gov.mark_exhausted(now)
        snap = self.gov.snapshot(now)
        self.assertTrue(snap.exhausted)
        self.assertEqual(snap.used, 2)
        self.assertEqual(snap.remaining, 478)
        next_day = self.gov.snapshot(ts(2026, 12, 31, 8, 0))
        self.assertFalse(next_day.exhausted)
        self.assertEqual(next_day.remaining, 480)

    def test_snapshot_serialization(self):
        now = ts(2026, 12, 30, 9, 0)
        d = self.gov.snapshot(now).to_dict()
        self.assertEqual(d["reset_at"], "2026-12-31T08:00:00Z")
        self.assertEqual(d["day"], "2026-12-30")
        self.assertEqual(d["limit"], 480)

    def test_remaining_never_negative(self):
        now = ts(2026, 12, 30, 9, 0)
        self.gov.record_sent(now, 500)
        self.assertEqual(self.gov.snapshot(now).remaining, 0)


if __name__ == "__main__":
    unittest.main()
