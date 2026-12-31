import base64
import json
import threading
import unittest
import urllib.request
from pathlib import Path

from niura_gmail.gmail_api import (
    GmailApiClient,
    GmailApiTransport,
    build_mailme,
)
from niura_gmail.server import make_server
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport, UnconfiguredTransport

from _helpers import FakeClock, TempDirTestCase, make_config
from test_gmail_api import FakeResponse, FakeRouter, http_error

BASE = 1798621200.0


class GmailExtrasTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.token_path = Path(self.tmpdir) / "token.json"
        self.token_path.write_text(
            json.dumps({"client_id": "c", "client_secret": "s", "refresh_token": "r"}), encoding="utf-8"
        )
        self.router = FakeRouter()
        self.client = GmailApiClient(self.token_path, urlopen=self.router)
        self.transport = GmailApiTransport(self.client)

    def test_list_labels_sorted_and_cached(self):
        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(
            FakeResponse(
                200,
                {
                    "labels": [
                        {"id": "L2", "name": "Niura/Summary"},
                        {"id": "L1", "name": "Niura/Request"},
                        {"id": "L3", "name": "INBOX"},
                    ]
                },
            )
        )
        labels = self.client.list_labels()
        self.assertEqual([l["name"] for l in labels], ["INBOX", "Niura/Request", "Niura/Summary"])
        self.assertEqual(self.client.ensure_label("Niura/Request"), "L1")
        self.assertEqual(len(self.router.calls), 2)

    def test_list_history_paginates_and_dedupes(self):
        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(
            FakeResponse(
                200,
                {
                    "historyId": "120",
                    "nextPageToken": "p2",
                    "history": [
                        {"id": "1", "messages": [{"id": "m1"}, {"id": "m2"}]},
                        {"id": "2", "messages": [{"id": "m1"}]},
                    ],
                },
            )
        )
        self.router.handlers.append(
            FakeResponse(200, {"historyId": "125", "history": [{"id": "3", "messages": [{"id": "m3"}]}]})
        )
        res = self.client.list_history("100")
        self.assertEqual(res["message_ids"], ["m1", "m2", "m3"])
        self.assertEqual(res["historyId"], "125")
        self.assertIn("startHistoryId=100", self.router.calls[1][1])
        self.assertIn("historyTypes=messageAdded", self.router.calls[1][1])
        self.assertIn("pageToken=p2", self.router.calls[2][1])

    def test_create_draft_and_transport_draft_flag(self):
        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(FakeResponse(200, {"emailAddress": "owner@gmail.com"}))
        self.router.handlers.append(FakeResponse(200, {"id": "d1", "message": {"id": "m9", "threadId": "t9"}}))
        self.router.handlers.append(FakeResponse(200, {"labels": [{"id": "L1", "name": "Niura/Request"}]}))
        self.router.handlers.append(FakeResponse(200, {"id": "m9"}))
        result = self.transport.send(
            subject="Draft subj", html="<p>h</p>", text="t", sender="Capy Agent", kind="request", draft=True, now=BASE
        )
        self.assertTrue(result["draft"])
        self.assertEqual(result["message_id"], "m9")
        self.assertEqual(result["thread_id"], "t9")
        self.assertTrue(any("/drafts" in c[1] for c in self.router.calls))
        draft_call = [c for c in self.router.calls if "/drafts" in c[1]][0]
        body = json.loads(draft_call[2])
        self.assertIn("raw", body["message"])
        self.assertIn("/messages/m9/modify", [c[1].split("?")[0].rsplit("/users/me", 1)[-1] for c in self.router.calls][-1])

    def test_transport_send_threading_headers_reach_gmail(self):
        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(FakeResponse(200, {"emailAddress": "owner@gmail.com"}))
        self.router.handlers.append(FakeResponse(200, {"id": "m2", "threadId": "t1"}))
        self.router.handlers.append(FakeResponse(200, {"labels": [{"id": "L1", "name": "Niura/Request"}]}))
        self.router.handlers.append(FakeResponse(200, {"id": "m2"}))
        result = self.transport.send(
            subject="Re: subj", html="<p>h</p>", text="t", sender="Capy Agent", kind="request",
            thread_id="t1", now=BASE, in_reply_to="<niura-root@niura-gmail.local>",
            references="<niura-root@niura-gmail.local>",
        )
        self.assertEqual(result["rfc_message_id"], "<niura-" + __import__("hashlib").sha256(
            "|".join(["Capy Agent", "opensukini16575@gmail.com", "owner@gmail.com", "Re: subj", "<p>h</p>", "t", "t1", str(int(BASE))]).encode()
        ).hexdigest()[:32] + "@niura-gmail.local>")
        send_call = [c for c in self.router.calls if "/messages/send" in c[1]][0]
        raw = json.loads(send_call[2])["raw"]
        import base64 as _b64
        decoded = _b64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        self.assertIn(b"In-Reply-To: <niura-root@niura-gmail.local>", decoded)
        self.assertIn(b"References: <niura-root@niura-gmail.local>", decoded)
        self.assertIn(b"Message-ID: " + result["rfc_message_id"].encode(), decoded)

    def test_draft_error_mapping(self):
        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(http_error(400, '{"error":{"message":"invalid draft"}}'))
        from niura_gmail.transport import PermanentTransportError

        with self.assertRaises(PermanentTransportError):
            self.transport.send("s", "h", "t", "x", draft=True)


class ServiceGmailExtrasTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.clock = FakeClock(BASE)
        self.transport = MockTransport()
        self.config = make_config(self.tmpdir)
        self.svc = NiuraService(self.config, transport=self.transport, clock=self.clock)

    def test_thread_key_reuses_thread_and_records_refs(self):
        first = self.svc.enqueue(
            {"sender": "Capy Agent", "kind": "request", "title": "A", "context": "x", "thread_key": "th-1"}
        )
        self.svc.process_once()
        self.clock.advance(5)
        second = self.svc.enqueue(
            {"sender": "Capy Agent", "kind": "summary", "title": "B", "context": "y", "thread_key": "th-1"}
        )
        self.svc.process_once()
        self.assertEqual(len(self.transport.sent), 2)
        t1 = self.transport.sent[0]["thread_id"]
        t2 = self.transport.sent[1]["thread_id"]
        self.assertIsNotNone(t1)
        self.assertEqual(t1, t2)
        events = {e["id"]: e for e in self.svc.events()["events"]}
        self.assertEqual(events[first["id"]]["thread_id"], t1)
        self.assertEqual(events[second["id"]]["thread_id"], t1)
        self.assertEqual(events[first["id"]]["thread_key"], "th-1")
        msg1 = self.transport.sent[0].get("message_id")
        self.assertIsNotNone(msg1)
        self.assertEqual(self.svc.resolve_outbound_ref(message_id=msg1), first["id"])
        self.assertEqual(self.svc.resolve_outbound_ref(kartu=second["id"]), second["id"])
        self.assertEqual(self.svc.resolve_outbound_ref(thread_id=t1), second["id"])
        self.assertIsNone(self.svc.resolve_outbound_ref(message_id="nope", thread_id="nope"))
        rfc1 = self.transport.sent[0]["rfc_message_id"]
        rfc2 = self.transport.sent[1]["rfc_message_id"]
        self.assertIsNone(self.transport.sent[0]["in_reply_to"])
        self.assertIsNone(self.transport.sent[0]["references"])
        self.assertEqual(self.transport.sent[1]["in_reply_to"], rfc1)
        self.assertEqual(self.transport.sent[1]["references"], rfc1)
        self.clock.advance(5)
        third = self.svc.enqueue(
            {"sender": "Capy Agent", "kind": "summary", "title": "C", "context": "z", "thread_key": "th-1"}
        )
        self.svc.process_once()
        rfc3 = self.transport.sent[2]["rfc_message_id"]
        self.assertEqual(self.transport.sent[2]["in_reply_to"], rfc2)
        self.assertEqual(self.transport.sent[2]["references"], rfc1 + " " + rfc2)
        self.assertEqual(self.svc.resolve_outbound_ref(thread_id=t1), third["id"])

    def test_digest_reuses_thread_for_shared_thread_key(self):
        cfg = make_config(
            self.tmpdir,
            NIURA_FORCE_BATCH="true",
            NIURA_BATCH_MAX="2",
            NIURA_DAILY_LIMIT="10",
        )
        transport = MockTransport()
        svc = NiuraService(cfg, transport=transport, clock=self.clock)
        for i in range(4):
            svc.enqueue(
                {
                    "sender": "Capy Agent",
                    "kind": "summary",
                    "title": "T%d" % i,
                    "context": "x",
                    "thread_key": "shared-thread",
                }
            )
        result = svc.process_once()
        self.assertEqual(result["digest_emails"], 2)
        self.assertEqual(len(transport.sent), 2)
        self.assertEqual(transport.sent[0]["thread_id"], transport.sent[1]["thread_id"])
        self.assertIsNotNone(transport.sent[0]["thread_id"])

    def test_draft_does_not_consume_quota_or_send(self):
        res = self.svc.enqueue(
            {"sender": "Capy Agent", "kind": "request", "title": "Draft", "context": "x", "draft": True}
        )
        result = self.svc.process_once()
        self.assertEqual(result["sent_events"], 1)
        self.assertEqual(len(self.transport.sent), 0)
        self.assertEqual(len(self.transport.drafts), 1)
        self.assertEqual(self.svc.quota.snapshot(BASE).used, 0)
        ev = [e for e in self.svc.events()["events"] if e["id"] == res["id"]][0]
        self.assertEqual(ev["status"], "sent")
        self.assertTrue(ev["draft"])
        audit_text = Path(self.config.audit_log).read_text(encoding="utf-8")
        self.assertIn("mock:draft", audit_text)

    def test_purge_spool_marks_failed_and_shreds(self):
        ids = []
        for i in range(2):
            ids.append(
                self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "P%d" % i, "context": "x"})["id"]
            )
        self.assertEqual(self.svc.spool.count(), 2)
        out = self.svc.purge_spool()
        self.assertEqual(out["purged_events"], 2)
        self.assertEqual(out["spool_files"], 0)
        self.assertEqual(self.svc.spool.count(), 0)
        events = {e["id"]: e for e in self.svc.events()["events"]}
        for evt_id in ids:
            self.assertEqual(events[evt_id]["status"], "failed")
            self.assertEqual(events[evt_id]["last_error"], "spool_purged")
            self.assertFalse(events[evt_id]["payload_available"])
        audit = Path(self.config.audit_log).read_text(encoding="utf-8")
        self.assertIn("spool_purged", audit)
        self.assertEqual(self.svc.process_once()["sent_events"], 0)

    def test_labels_static_and_unconfigured(self):
        labels = self.svc.labels()
        self.assertEqual([l["name"] for l in labels["labels"]], ["Niura/Request", "Niura/Summary", "Niura/Daily"])
        self.assertTrue(all(l["present"] for l in labels["labels"]))
        svc2 = NiuraService(self.config, transport=UnconfiguredTransport(), clock=self.clock)
        labels2 = svc2.labels()
        self.assertEqual(labels2["error"], "transport_unconfigured")
        self.assertTrue(all(not l["present"] for l in labels2["labels"]))

    def test_spool_status(self):
        self.svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "S", "context": "x"})
        st = self.svc.spool_status()
        self.assertEqual(st["files"], 1)
        self.assertGreater(st["bytes"], 0)
        self.assertEqual(st["max_files"], self.config.max_spool_files)


class ExtrasApiTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.config = make_config(self.tmpdir)
        self.transport = MockTransport()
        self.service = NiuraService(self.config, transport=self.transport, clock=FakeClock(BASE))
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

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")

    def _post(self, path, body):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_panel_html(self):
        code, html = self._get("/panel")
        self.assertEqual(code, 200)
        self.assertIn("Niura Gmail", html)
        self.assertIn("/v1/status", html)
        self.assertIn("/v1/spool/purge", html)
        self.assertIn("/v1/spool/cleanup", html)
        self.assertIn("autoRefresh", html)
        self.assertIn("exportJson", html)
        self.assertIn("Export audit", html)
        self.assertIn("evStatus", html)
        self.assertIn("evKind", html)
        self.assertIn("refreshEvents", html)
        code2, html2 = self._get("/")
        self.assertEqual(code2, 200)
        self.assertEqual(html, html2)

    def test_labels_spool_and_purge_endpoints(self):
        code, raw = self._get("/v1/labels")
        self.assertEqual(code, 200)
        data = json.loads(raw)
        self.assertEqual(len(data["labels"]), 3)
        code, raw = self._get("/v1/spool")
        self.assertEqual(json.loads(raw)["files"], 0)
        self._post("/v1/send", {"sender": "Capy Agent", "kind": "summary", "title": "A", "context": "x"})
        self._post("/v1/send", {"sender": "Capy Agent", "kind": "summary", "title": "B", "context": "y"})
        code, raw = self._get("/v1/spool")
        self.assertEqual(json.loads(raw)["files"], 2)
        code, purge = self._post("/v1/spool/purge", {})
        self.assertEqual(code, 200)
        self.assertEqual(purge["purged_events"], 2)
        self.assertEqual(purge["spool_files"], 0)

    def test_send_draft_and_thread_key_via_api(self):
        code, res = self._post(
            "/v1/send",
            {"sender": "Capy Agent", "kind": "request", "title": "D", "context": "x", "draft": True, "thread_key": "tk"},
        )
        self.assertEqual(code, 202)
        code, flush = self._post("/v1/flush", {})
        self.assertEqual(flush["sent_events"], 1)
        self.assertEqual(len(self.transport.drafts), 1)
        events = json.loads(self._get("/v1/events")[1])["events"]
        self.assertTrue(events[0]["draft"])
        self.assertEqual(events[0]["thread_key"], "tk")


if __name__ == "__main__":
    unittest.main()
