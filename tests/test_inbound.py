import base64
import unittest
from pathlib import Path

from niura_gmail.inbound import (
    InboundPoller,
    build_router_payload,
    clean_reply_text,
    parse_reply,
)
from niura_gmail.gmail_api import GmailApiClient

from _helpers import FakeClock, TempDirTestCase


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
    def __init__(self, messages):
        self.messages = messages
        self.read = []

    def list_messages(self, query, max_results=20):
        self.query = query
        return [{"id": mid} for mid in self.messages]

    def get_message(self, message_id):
        return self.messages[message_id]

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
        self.assertEqual(client.read, [])
        self.assertEqual(result["items"][0]["webhook_status"], 500)

    def test_errors_counted_when_listing_fails(self):
        class Broken:
            def list_messages(self, *a, **k):
                raise RuntimeError("no token")

        poller = InboundPoller(Broken(), webhook_url="x")
        result = poller.poll_once()
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["error"], "RuntimeError")


if __name__ == "__main__":
    unittest.main()
