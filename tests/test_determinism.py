import gzip
import hashlib
import io
import sqlite3
import sys
import tarfile
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from niura_gmail.gmail_api import build_mailme
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport

from _helpers import FakeClock, TempDirTestCase, make_config

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS = REPO_ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import build_release  # noqa: E402

BASE = datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc).timestamp()


def run_scenario(root: str):
    clock = FakeClock(BASE)
    transport = MockTransport()
    cfg = make_config(
        root,
        NIURA_DAILY_LIMIT="6",
        NIURA_BATCH_MAX="3",
        NIURA_BATCH_RESERVE="2",
        NIURA_FORCE_BATCH="true",
    )
    svc = NiuraService(cfg, transport=transport, clock=clock)
    for i in range(10):
        clock.t = BASE + i * 10
        svc.enqueue(
            {
                "sender": "Capy Agent · det",
                "kind": ("request", "report", "summary")[i % 3],
                "title": "Card %d" % i,
                "context": "### Report\n- line %d" % i,
                "options": [
                    {"title": "A", "detail": "do A", "recommend": True},
                    {"title": "B", "detail": "do B"},
                ],
                "recommendation": "A",
                "dedupe_key": "det-%d" % i,
                "thread_key": "thread-%d" % (i % 2),
            }
        )
    clock.t = BASE + 200
    svc.process_once()
    clock.t = BASE + 300
    svc.process_once()
    conn = sqlite3.connect(cfg.db_path)
    try:
        events = conn.execute(
            "SELECT id, dedupe_key, kind, priority, status, payload_sha256, payload_size, "
            "created_at, updated_at, attempts, next_attempt_at, sent_at, transport, last_error, "
            "batch_id, thread_id, thread_key, draft FROM events ORDER BY id"
        ).fetchall()
        quota = conn.execute("SELECT day, used, exhausted FROM quota_usage ORDER BY day").fetchall()
        refs = conn.execute(
            "SELECT message_id, event_id, thread_id, kind, created_at FROM outbound_refs ORDER BY message_id"
        ).fetchall()
    finally:
        conn.close()
    return {
        "events": events,
        "quota": quota,
        "refs": refs,
        "sent": transport.sent,
        "audit": Path(cfg.audit_log).read_bytes(),
        "listing": svc.events(limit=100),
    }


class DeterminismTests(TempDirTestCase):
    def test_two_runs_byte_identical(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            res_a = run_scenario(a)
            res_b = run_scenario(b)
        self.assertEqual(res_a["events"], res_b["events"])
        self.assertEqual(res_a["quota"], res_b["quota"])
        self.assertEqual(res_a["refs"], res_b["refs"])
        self.assertEqual(res_a["sent"], res_b["sent"])
        self.assertEqual(res_a["audit"], res_b["audit"])
        self.assertEqual(res_a["listing"], res_b["listing"])
        self.assertGreater(len(res_a["sent"]), 0)
        self.assertGreater(len(res_a["events"]), 0)
        for ev in res_a["events"]:
            self.assertTrue(ev[0].startswith("evt_"))

    def test_event_ids_are_content_hashes(self):
        cfg = make_config(self.tmpdir)
        svc = NiuraService(cfg, transport=MockTransport(), clock=FakeClock(BASE))
        payload = {"sender": "Capy Agent", "kind": "summary", "title": "T", "context": "body"}
        a = svc.enqueue(payload)
        b = svc.enqueue(payload)
        self.assertTrue(a["id"].startswith("evt_"))
        self.assertEqual(b["id"], a["id"] + "-2")
        c = svc.enqueue(dict(payload, title="T2"))
        self.assertNotEqual(c["id"], a["id"])

    def test_digest_batch_ids_are_deterministic(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            res_a = run_scenario(a)
            res_b = run_scenario(b)
        batch_ids_a = sorted({ev[14] for ev in res_a["events"] if ev[14]})
        batch_ids_b = sorted({ev[14] for ev in res_b["events"] if ev[14]})
        self.assertEqual(batch_ids_a, batch_ids_b)
        self.assertTrue(all(b.startswith("bat_") for b in batch_ids_a))

    def test_mime_build_is_deterministic(self):
        kwargs = dict(
            sender="Capy Agent · det",
            subject="Pilih",
            html="<p>hi</p>",
            text="hi",
            to="opensukini16575@gmail.com",
            from_email="owner@gmail.com",
            thread_id="t1",
            timestamp=1767225600,
        )
        raw1 = build_mailme(**kwargs)
        raw2 = build_mailme(**kwargs)
        self.assertEqual(raw1, raw2)
        self.assertNotEqual(raw1, build_mailme(**dict(kwargs, timestamp=1767225601)))
        decoded = __import__("base64").urlsafe_b64decode(raw1 + "=" * (-len(raw1) % 4))
        self.assertIn(b"Message-ID: <niura-", decoded)
        self.assertIn(b"@niura-gmail.local>", decoded)
        self.assertIn(b"Date: Thu, 01 Jan 2026 00:00:00 +0000", decoded)
        self.assertIn(b'boundary="niura-', decoded)
        threaded = dict(kwargs, in_reply_to="<niura-root@niura-gmail.local>", references="<niura-root@niura-gmail.local>")
        raw3 = build_mailme(**threaded)
        raw4 = build_mailme(**threaded)
        self.assertEqual(raw3, raw4)
        decoded3 = __import__("base64").urlsafe_b64decode(raw3 + "=" * (-len(raw3) % 4))
        self.assertIn(b"In-Reply-To: <niura-root@niura-gmail.local>", decoded3)
        self.assertIn(b"References: <niura-root@niura-gmail.local>", decoded3)

    def test_no_rng_in_app_source(self):
        forbidden = ("uuid", "random", "secrets.", "os.urandom", "make_msgid", "token_hex", "time_ns")
        offenders = []
        for path in sorted((REPO_ROOT / "niura_gmail").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                if needle in text:
                    offenders.append("%s:%s" % (path.name, needle))
        self.assertEqual(offenders, [])


class ReproducibleBuildTests(TempDirTestCase):
    def test_two_builds_byte_identical_with_fixed_epoch(self):
        epoch = 1767225600
        out_a = Path(self.tmpdir) / "a"
        out_b = Path(self.tmpdir) / "b"
        built_a = build_release.build(version="9.9.9", out_dir=out_a, epoch=epoch)
        built_b = build_release.build(version="9.9.9", out_dir=out_b, epoch=epoch)
        self.assertEqual([p.name for p in built_a], [p.name for p in built_b])
        for pa, pb in zip(built_a, built_b):
            self.assertEqual(pa.read_bytes(), pb.read_bytes(), pa.name)
            self.assertEqual(build_release.sha256_file(pa), build_release.sha256_file(pb))
        tar_path = out_a / "niura-gmail-9.9.9-linux-x86_64.tar.gz"
        raw = tar_path.read_bytes()
        self.assertEqual(int.from_bytes(raw[4:8], "little"), epoch)
        with tarfile.open(tar_path, "r:gz") as tf:
            members = tf.getmembers()
        self.assertTrue(members)
        self.assertEqual([m.name for m in members], sorted(m.name for m in members))
        for m in members:
            self.assertEqual(m.mtime, epoch)
            self.assertEqual((m.uid, m.gid, m.uname, m.gname), (0, 0, "", ""))
        names = [m.name for m in members]
        self.assertIn("niura-gmail-9.9.9/bin/niura-gmail", names)
        self.assertIn("niura-gmail-9.9.9/niura_gmail/app.py", names)
        zip_path = out_a / "niura-gmail-9.9.9-windows-x86_64.zip"
        with zipfile.ZipFile(zip_path) as zf:
            infos = zf.infolist()
        self.assertEqual([i.filename for i in infos], sorted(i.filename for i in infos))
        for info in infos:
            self.assertEqual(info.date_time, (2026, 1, 1, 0, 0, 0))

    def test_different_epoch_changes_archive_bytes(self):
        out = Path(self.tmpdir)
        a = build_release.build(version="9.9.9", out_dir=out / "a", epoch=1767225600)
        b = build_release.build(version="9.9.9", out_dir=out / "b", epoch=1767225601)
        self.assertNotEqual(a[0].read_bytes(), b[0].read_bytes())


if __name__ == "__main__":
    unittest.main()
