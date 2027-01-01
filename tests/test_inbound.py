import base64
import unittest
from pathlib import Path

from niura_gmail.inbound import (
    DEFAULT_QUERY,
    InboundPoller,
    build_router_payload,
    clean_reply_text,
    parse_reply,
)
from niura_gmail.gmail_api import GmailApiClient

from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport

from _helpers import FakeClock, TempDirTestCase, make_config


class ParseReplyTests(unittest.TestCase):
    def test_choice_number(self):
        p = parse_reply("Pilihan: 2\nTambahan opsional: kerjakan cepat")
        self.assertEqual(p["pilihan"], 2)
        self.assertIsNone(p["isi_sendiri"])
        self.assertEqual(p["tambahan"], "kerjakan cepat")

    def test_choice_with_option_text(self):
        p = parse_reply("Pilihan: 1. OAuth Gmail API\nTambahan opsional: ")
        self.assertEqual(p["pilihan"], 1)

    def test_custom_answer(self):
        p = parse_reply("Isi sendiri: bikin rilis Windows dulu\nKartu: evt_abc123")
        self.assertIsNone(p["pilihan"])
        self.assertEqual(p["isi_sendiri"], "bikin rilis Windows dulu")
        self.assertEqual(p["kartu"], "evt_abc123")

    def test_card_line_detected(self):
        p = parse_reply("Kartu: evt_9\nPilihan: 3")
        self.assertEqual(p["kartu"], "evt_9")
        self.assertEqual(p["pilihan"], 3)

    def test_unrelated_mail_returns_none(self):
        self.assertIsNone(parse_reply("Halo, ini hanya FYI."))
        self.assertIsNone(parse_reply(""))

    def test_quoted_lines_ignored(self):
        text = "Pilihan: 2\n\n> Pilihan: 4\n> Isi sendiri: old"
        p = parse_reply(text)
        self.assertEqual(p["pilihan"], 2)
        self.assertIsNone(p["isi_sendiri"])

    def test_clean_reply_stops_at_wrote_line(self):
        text = "Pilihan: 1\nOn Mon, Jan 1, 2027 X wrote:\nPilihan: 3"
        cleaned = clean_reply_text(text)
        self.assertIn("Pilihan: 1", cleaned)
        self.assertNotIn("Pilihan: 3", cleaned)

    def test_card_template_heading_not_parsed(self):
        card = "Capy Agent — butuh keputusan\n\nJudul\n\nLAPORAN:\nIsi\n\nPilihan:\n1. Opsi satu (rekomendasi)\n2. Opsi dua\n3. Isi sendiri — balas email ini\n\nBalas email ini dengan pilihan (contoh: Pilihan: 2) + tambahan opsional."
        self.assertIsNone(parse_reply(card))
        self.assertIsNone(parse_reply("Pilihan: \nTambahan opsional: "))

    def test_marker_with_trailing_newline_and_number_next_line_ignored(self):
        self.assertIsNone(parse_reply("Pilihan:\n2\n"))
        self.assertEqual(parse_reply("Pilihan: 2\n1. next")["pilihan"], 2)

    def test_case_insensitive(self):
        self.assertEqual(parse_reply("pilihan : 4")["pilihan"], 4)
        self.assertEqual(parse_reply("ISI SENDIRI: x")["isi_sendiri"], "x")


class RouterPayloadTests(unittest.TestCase):
    def test_payload_shape(self):
        parsed = {"pilihan": 1, "isi_sendiri": None, "kartu": "evt_1", "tambahan": None}
        payload = build_router_payload(
            sender="owner@gmail.com",
            subject="Re: [Capy Agent] request — X",
            body="Pilihan: 1",
            parsed=parsed,
            message_id="m1",
            thread_id="t1",
            received_at="2026-12-30T01:00:00Z",
        )
        self.assertEqual(payload["source"], "niura-gmail")
        self.assertEqual(payload["pilihan"], 1)
        self.assertEqual(payload["kartu"], "evt_1")
        self.assertEqual(payload["received_at"], "2026-12-30T01:00:00Z")


class FakeGmailClient:
    def __init__(self, messages, owner="owner@gmail.com", profile_ok=True):
        self.messages = messages
        self.owner = owner
        self.profile_ok = profile_ok
        self.read = []
        self.calls = []

    def profile(self):
        if not self.profile_ok:
            raise RuntimeError("profile unavailable")
        return {"emailAddress": self.owner}

    def list_messages(self, query, max_results=20):
        self.query = query
        return [{"id": mid} for mid in self.messages]

    def get_message(self, message_id, format="full"):
        self.calls.append((message_id, format))
        msg = self.messages[message_id]
        if format == "metadata":
            return {
                "id": msg.get("id"),
                "threadId": msg.get("threadId"),
                "internalDate": msg.get("internalDate"),
                "payload": {"headers": (msg.get("payload") or {}).get("headers") or []},
            }
        return msg

    def mark_read(self, message_id):
        self.read.append(message_id)


def _msg(text, subject="Re: [Capy Agent] request — X", sender="owner@gmail.com", internal="1798600000000"):
    def b64(s):
        return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")

    return {
        "id": "m",
        "threadId": "t1",
        "internalDate": internal,
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "Subject", "value": subject},
            ],
            "mimeType": "text/plain",
            "body": {"data": b64(text)},
        },
        "snippet": text[:20],
    }


class PollerTests(TempDirTestCase):
    def test_poll_forwards_and_marks_read(self):
        messages = {
            "m1": _msg("Pilihan: 2\nTambahan opsional: cepat"),
            "m2": _msg("Halo ini FYI"),
        }
        client = FakeGmailClient(messages)
        posted = []

        def poster(url, payload):
            posted.append((url, payload))
            return 200, '{"ok":true}'

        poller = InboundPoller(client, webhook_url="https://hooks.example/router", poster=poster)
        result = poller.poll_once()
        self.assertEqual(result["checked"], 2)
        self.assertEqual(result["parsed"], 1)
        self.assertEqual(result["forwarded"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(client.read, ["m1"])
        self.assertEqual(posted[0][1]["pilihan"], 2)
        self.assertEqual(posted[0][1]["tambahan"], "cepat")
        self.assertEqual(posted[0][1]["source"], "niura-gmail")

    def test_no_webhook_does_not_mark_read(self):
        client = FakeGmailClient({"m1": _msg("Pilihan: 1")})
        poller = InboundPoller(client, webhook_url="")
        result = poller.poll_once()
        self.assertEqual(result["parsed"], 1)
        self.assertEqual(result["forwarded"], 0)
        self.assertEqual(client.read, [])
        self.assertEqual(result["items"][0]["webhook_error"], "webhook_not_configured")

    def test_webhook_failure_keeps_unread(self):
        client = FakeGmailClient({"m1": _msg("Isi sendiri: lanjut")})

        def poster(url, payload):
            return 500, "boom"

        poller = InboundPoller(client, webhook_url="https://hooks.example", poster=poster)
        result = poller.poll_once()
        self.assertEqual(result["forwarded"], 0)
        self.assertEqual(result["errors"], 1)
        self.assertEqual(client.read, [])
        self.assertEqual(result["items"][0]["webhook_status"], 500)
        self.assertEqual(result["items"][0]["webhook_error"], "http_500")

    def test_errors_counted_when_listing_fails(self):
        class Broken:
            def list_messages(self, *a, **k):
                raise RuntimeError("no token")

        poller = InboundPoller(Broken(), webhook_url="x")
        result = poller.poll_once()
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["error"], "RuntimeError")


class PollerHardeningTests(TempDirTestCase):
    def test_default_query_matches_any_unread_reply(self):
        self.assertEqual(DEFAULT_QUERY, "is:unread -label:Niura/Sent")
        poller = InboundPoller(object())
        self.assertEqual(poller.query, DEFAULT_QUERY)

    def test_audit_records_metadata_only(self):
        events = []
        client = FakeGmailClient({"m1": _msg("Pilihan: 2\nTambahan opsional: rahasia")})
        poller = InboundPoller(
            client,
            webhook_url="https://hooks.example/router",
            poster=lambda url, payload: (202, "{}"),
            audit=lambda action, **fields: events.append((action, fields)),
            resolver=lambda **kw: "evt_resolved",
        )
        result = poller.poll_once()
        self.assertEqual(result["forwarded"], 1)
        self.assertEqual(len(events), 1)
        action, fields = events[0]
        self.assertEqual(action, "inbound")
        self.assertEqual(fields["event_id"], "evt_resolved")
        self.assertEqual(fields["status"], "forwarded")
        self.assertEqual(fields["http_status"], 202)
        blob = repr(events)
        self.assertNotIn("rahasia", blob)
        self.assertNotIn("Pilihan", blob)

    def test_audit_records_error_status(self):
        events = []
        client = FakeGmailClient({"m1": _msg("Pilihan: 1")})
        poller = InboundPoller(
            client,
            webhook_url="https://hooks.example/router",
            poster=lambda url, payload: (500, "boom"),
            audit=lambda action, **fields: events.append((action, fields)),
        )
        result = poller.poll_once()
        self.assertEqual(result["errors"], 1)
        self.assertEqual(events[0][1]["status"], "error")
        self.assertEqual(events[0][1]["http_status"], 500)

    def test_service_status_exposes_last_poll_without_content(self):
        config = make_config(self.tmpdir)
        svc = NiuraService(config, transport=MockTransport(), clock=FakeClock(1798621200.0))
        svc.record_inbound_result(
            {
                "checked": 2,
                "parsed": 1,
                "forwarded": 1,
                "skipped": 1,
                "errors": 0,
                "items": [
                    {
                        "message_id": "m1",
                        "pilihan": 1,
                        "isi_sendiri": "rahasia owner",
                        "event_id": "evt_1",
                        "forwarded": True,
                        "webhook_status": 202,
                    }
                ],
            }
        )
        status = svc.status()
        last = status["inbound"]["last_poll"]
        self.assertEqual(last["forwarded"], 1)
        self.assertEqual(last["last_item"]["event_id"], "evt_1")
        self.assertEqual(last["last_item"]["webhook_status"], 202)
        self.assertNotIn("rahasia owner", repr(status))
        self.assertNotIn("isi_sendiri", repr(status))
        self.assertIn("niura_inbound_last_poll_errors 0", svc.metrics())
        self.assertIn("niura_inbound_last_poll_age_seconds 0.000", svc.metrics())
        self.assertEqual(svc.uptime()["inbound"]["last_poll_age_s"], 0.0)
        svc.clock.advance(12)
        self.assertIn("niura_inbound_last_poll_age_seconds 12.000", svc.metrics())
        self.assertEqual(svc.uptime()["inbound"]["last_poll_age_s"], 12.0)
        svc.record_inbound_result({"checked": 1, "parsed": 0, "forwarded": 0, "skipped": 0, "errors": 2})
        self.assertIn("niura_inbound_last_poll_errors 2", svc.metrics())
        self.assertIn("niura_inbound_last_poll_age_seconds 0.000", svc.metrics())
        self.assertEqual(svc.healthz()["inbound"]["last_poll_errors"], 2)
        self.assertEqual(svc.healthz()["inbound"]["last_poll_age_s"], 0.0)
        self.assertEqual(svc.status()["inbound"]["last_poll_errors"], 2)
        self.assertEqual(svc.status()["inbound"]["last_poll_age_s"], 0.0)


class MetadataFirstPollTests(TempDirTestCase):
    def test_cards_skip_full_fetch_and_reply_parses(self):
        card = _msg(
            "Capy Agent — butuh keputusan\n\nJudul\n\nPilihan:\n1. Opsi satu\n2. Opsi dua",
            subject="[Capy Agent] request — Judul",
            sender="Capy Agent <owner@gmail.com>",
        )
        reply = _msg("Pilihan: 2\nTambahan opsional: cepat", subject="Re: [Capy Agent] request — Judul")
        client = FakeGmailClient({"m-card": card, "m-reply": reply})
        posted = []
        poller = InboundPoller(
            client,
            webhook_url="https://hooks.example/router",
            poster=lambda url, payload: (posted.append(payload) or (202, "{}")),
        )
        result = poller.poll_once()
        self.assertEqual(result["checked"], 2)
        self.assertEqual(result["parsed"], 1)
        self.assertEqual(result["forwarded"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["metadata_fetches"], 2)
        self.assertEqual(result["full_fetches"], 1)
        self.assertEqual(client.calls, [("m-card", "metadata"), ("m-reply", "metadata"), ("m-reply", "full")])
        self.assertEqual(posted[0]["pilihan"], 2)
        self.assertEqual(client.read, ["m-reply"])

    def test_non_owner_sender_is_candidate_without_re_prefix(self):
        external = _msg("Pilihan: 1", subject="Balasan keputusan", sender="Owner <owner2@example.com>")
        client = FakeGmailClient({"m1": external})
        poller = InboundPoller(client, webhook_url="https://hooks.example", poster=lambda u, p: (202, "{}"))
        result = poller.poll_once()
        self.assertEqual(result["parsed"], 1)
        self.assertEqual(result["full_fetches"], 1)

    def test_metadata_first_disabled_fetches_full_for_all(self):
        card = _msg("Pilihan:\n1. Opsi", subject="[Capy Agent] request — Judul", sender="Capy Agent <owner@gmail.com>")
        client = FakeGmailClient({"m1": card})
        poller = InboundPoller(
            client, webhook_url="", metadata_first=False
        )
        result = poller.poll_once()
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["metadata_fetches"], 0)
        self.assertEqual(result["full_fetches"], 1)
        self.assertEqual(client.calls, [("m1", "full")])

    def test_profile_failure_falls_back_to_full_check(self):
        reply = _msg("Pilihan: 1", subject="Tanpa prefix", sender="owner@gmail.com")
        client = FakeGmailClient({"m1": reply}, profile_ok=False)
        poller = InboundPoller(client, webhook_url="https://hooks.example", poster=lambda u, p: (202, "{}"))
        result = poller.poll_once()
        self.assertEqual(result["parsed"], 1)
        self.assertEqual(result["full_fetches"], 1)

    def test_service_status_includes_fetch_counters(self):
        config = make_config(self.tmpdir)
        svc = NiuraService(config, transport=MockTransport(), clock=FakeClock(1798621200.0))
        svc.record_inbound_result(
            {
                "checked": 3,
                "parsed": 1,
                "forwarded": 1,
                "skipped": 2,
                "errors": 0,
                "metadata_fetches": 3,
                "full_fetches": 1,
                "items": [],
            }
        )
        last = svc.status()["inbound"]["last_poll"]
        self.assertEqual(last["metadata_fetches"], 3)
        self.assertEqual(last["full_fetches"], 1)


class FakeHistoryClient(FakeGmailClient):
    def __init__(self, messages, history_id="100", history=None, error=None, next_history_id="105", list_ids=None, **kw):
        super().__init__(messages, **kw)
        self.list_ids = list(list_ids) if list_ids is not None else list(messages.keys())
        self.history_id = history_id
        self.history = history or {}
        self.error = error
        self.next_history_id = next_history_id
        self.history_calls = []
        self.list_calls = 0

    def profile(self):
        prof = super().profile()
        prof["historyId"] = self.history_id
        return prof

    def list_messages(self, query, max_results=20):
        self.list_calls += 1
        self.query = query
        return [{"id": mid} for mid in self.list_ids]

    def list_history(self, start_history_id, max_results=100, max_pages=5):
        self.history_calls.append(start_history_id)
        if self.error is not None:
            raise self.error
        return {"historyId": self.next_history_id, "message_ids": list(self.history.get(start_history_id, []))}


class HistorySyncTests(TempDirTestCase):
    def _poller(self, client, store, **kw):
        posted = []
        poller = InboundPoller(
            client,
            webhook_url="https://hooks.example/router",
            poster=lambda url, payload: (posted.append(payload) or (202, "{}")),
            history_get=lambda: store.get("id"),
            history_set=lambda value: store.__setitem__("id", value),
            **kw,
        )
        return poller, posted

    def test_first_poll_uses_list_then_history_incremental(self):
        first = _msg("Pilihan: 1", subject="Re: kartu")
        second = _msg("Pilihan: 2", subject="Re: kartu dua")
        third = _msg("Pilihan: 3", subject="Re: kartu tiga")
        new = _msg("Pilihan: 4", subject="Re: kartu baru")
        client = FakeHistoryClient(
            {"m1": first, "m2": second, "m3": third, "m4": new},
            history={"100": ["m4"]},
            list_ids=["m1", "m2", "m3"],
        )
        store = {}
        poller, posted = self._poller(client, store)
        r1 = poller.poll_once()
        self.assertEqual(r1["source"], "list")
        self.assertEqual(r1["parsed"], 3)
        self.assertEqual(client.list_calls, 1)
        self.assertEqual(client.history_calls, [])
        self.assertEqual(store["id"], "100")
        r2 = poller.poll_once()
        self.assertEqual(r2["source"], "history")
        self.assertEqual(r2["checked"], 1)
        self.assertEqual(r2["parsed"], 1)
        self.assertEqual(r2["forwarded"], 1)
        self.assertEqual(client.list_calls, 1)
        self.assertEqual(client.history_calls, ["100"])
        self.assertEqual(store["id"], "105")
        self.assertEqual([p["pilihan"] for p in posted], [1, 2, 3, 4])

    def test_history_empty_advances_without_list(self):
        client = FakeHistoryClient({}, history={}, next_history_id="200")
        store = {"id": "150"}
        poller, _ = self._poller(client, store)
        r = poller.poll_once()
        self.assertEqual(r["source"], "history")
        self.assertEqual(r["checked"], 0)
        self.assertEqual(r["errors"], 0)
        self.assertEqual(client.list_calls, 0)
        self.assertEqual(store["id"], "200")

    def test_history_404_falls_back_to_list(self):
        from niura_gmail.gmail_api import GmailApiError

        msg = _msg("Pilihan: 1")
        client = FakeHistoryClient({"m1": msg}, history_id="300", error=GmailApiError("expired", 404, ""))
        store = {"id": "1"}
        poller, _ = self._poller(client, store)
        r = poller.poll_once()
        self.assertEqual(r["source"], "list")
        self.assertEqual(r["parsed"], 1)
        self.assertEqual(client.list_calls, 1)
        self.assertEqual(store["id"], "300")

    def test_history_other_error_counts_and_keeps_state(self):
        from niura_gmail.gmail_api import GmailApiError

        client = FakeHistoryClient({}, error=GmailApiError("boom", 500, ""))
        store = {"id": "1"}
        poller, _ = self._poller(client, store)
        r = poller.poll_once()
        self.assertEqual(r["errors"], 1)
        self.assertEqual(r["error"], "GmailApiError")
        self.assertEqual(client.list_calls, 0)
        self.assertEqual(store["id"], "1")

    def test_history_disabled_uses_list(self):
        client = FakeHistoryClient({}, history={"100": ["m2"]})
        store = {"id": "100"}
        poller, _ = self._poller(client, store, history_sync=False)
        r = poller.poll_once()
        self.assertEqual(r["source"], "list")
        self.assertEqual(client.list_calls, 1)
        self.assertEqual(client.history_calls, [])

    def test_status_last_poll_records_source(self):
        config = make_config(self.tmpdir)
        svc = NiuraService(config, transport=MockTransport(), clock=FakeClock(1798621200.0))
        svc.record_inbound_result(
            {"checked": 0, "parsed": 0, "forwarded": 0, "skipped": 0, "errors": 0, "source": "history", "items": []}
        )
        self.assertEqual(svc.status()["inbound"]["last_poll"]["source"], "history")


if __name__ == "__main__":
    unittest.main()
