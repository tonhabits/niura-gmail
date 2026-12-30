import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from email import message_from_bytes
from pathlib import Path

from niura_gmail.gmail_api import (
    GmailApiClient,
    GmailApiError,
    GmailApiTransport,
    build_mailme,
    extract_text_from_message,
    load_oauth_token,
)
from niura_gmail.transport import (
    PermanentTransportError,
    QuotaExceededError,
    TransportError,
    load_transport,
)

from _helpers import FakeClock, TempDirTestCase, make_config


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def http_error(status, body):
    import io

    return urllib.error.HTTPError(
        "https://example", status, "err", hdrs={}, fp=io.BytesIO(body.encode("utf-8"))
    )


class FakeRouter:
    def __init__(self):
        self.calls = []
        self.handlers = []

    def __call__(self, req, timeout=None):
        method = req.get_method()
        url = req.full_url
        data = req.data.decode("utf-8") if req.data else ""
        self.calls.append((method, url, data, dict(req.header_items())))
        if not self.handlers:
            raise urllib.error.URLError("no handler")
        handler = self.handlers.pop(0)
        if callable(handler):
            return handler(method, url, data, req)
        return handler


class HelperTests(TempDirTestCase):
    def test_load_oauth_token(self):
        path = Path(self.tmpdir) / "tok.json"
        path.write_text(json.dumps({"client_id": "a", "client_secret": "b", "refresh_token": "c"}), encoding="utf-8")
        tok = load_oauth_token(path)
        self.assertEqual(tok["refresh_token"], "c")
        bad = Path(self.tmpdir) / "bad.json"
        bad.write_text(json.dumps({"client_id": "a", "client_secret": "b"}), encoding="utf-8")
        import unittest

        with self.assertRaises(ValueError):
            load_oauth_token(bad)

    def test_build_mailme_is_valid_mime(self):
        raw = build_mailme(
            sender="Capy Agent · niura",
            subject="Pilih langkah",
            html="<p>Halo</p>",
            text="Halo",
            to="opensukini16575@gmail.com",
            from_email="me@example.com",
        )
        padded = raw + "=" * (-len(raw) % 4)
        msg = message_from_bytes(base64.urlsafe_b64decode(padded))
        self.assertEqual(msg["Subject"], "Pilih langkah")
        self.assertEqual(msg["To"], "opensukini16575@gmail.com")
        from email.header import decode_header, make_header

        decoded_from = str(make_header(decode_header(msg["From"])))
        self.assertIn("Capy Agent", decoded_from)
        self.assertIn("me@example.com", decoded_from)
        self.assertTrue(msg["Message-ID"])
        self.assertTrue(msg.get_content_type().startswith("multipart/alternative"))
        parts = {p.get_content_type(): p.get_payload(decode=True).decode() for p in msg.get_payload()}
        self.assertEqual(parts["text/plain"].strip(), "Halo")
        self.assertEqual(parts["text/html"].strip(), "<p>Halo</p>")

    def test_build_mailme_threading_headers(self):
        raw = build_mailme(
            sender="Capy Agent",
            subject="Re: thread",
            html="<p>hi</p>",
            text="hi",
            to="owner@example.com",
            from_email="owner@example.com",
            thread_id="t1",
            timestamp=1767225600,
            in_reply_to="<niura-abc@niura-gmail.local>",
            references="<niura-root@niura-gmail.local> <niura-abc@niura-gmail.local>",
        )
        padded = raw + "=" * (-len(raw) % 4)
        msg = message_from_bytes(base64.urlsafe_b64decode(padded))
        self.assertEqual(msg["In-Reply-To"], "<niura-abc@niura-gmail.local>")
        self.assertEqual(
            msg["References"],
            "<niura-root@niura-gmail.local> <niura-abc@niura-gmail.local>",
        )
        raw_plain = build_mailme(
            sender="Capy Agent", subject="s", html="", text="t", timestamp=1767225600,
            in_reply_to="<x>\r\nBcc: evil@example.com>", references="<a>\n<x>",
        )
        msg2 = message_from_bytes(base64.urlsafe_b64decode(raw_plain + "=" * (-len(raw_plain) % 4)))
        self.assertNotIn("Bcc", str(msg2["In-Reply-To"]))
        self.assertEqual(msg2["References"], "<a> <x>")

    def test_extract_text_plain_and_html_fallback(self):
        plain = {
            "payload": {
                "mimeType": "multipart/alternative",
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"Pilihan: 2").decode()}},
                    {"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(b"<p>Pilihan: 3</p>").decode()}},
                ],
            },
            "snippet": "",
        }
        self.assertEqual(extract_text_from_message(plain), "Pilihan: 2")
        html_only = {
            "payload": {
                "mimeType": "text/html",
                "body": {"data": base64.urlsafe_b64encode(b"<p>Isi sendiri: buat X</p>").decode()},
            },
            "snippet": "",
        }
        self.assertIn("Isi sendiri: buat X", extract_text_from_message(html_only))
        self.assertEqual(extract_text_from_message({"payload": {}, "snippet": "snippet text"}), "snippet text")


class GmailClientTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.token_path = Path(self.tmpdir) / "gmail-oauth-token.json"
        self.token_path.write_text(
            json.dumps({"client_id": "cid", "client_secret": "csec", "refresh_token": "rtok"}),
            encoding="utf-8",
        )
        self.router = FakeRouter()
        self.clock = FakeClock(1000.0)
        self.client = GmailApiClient(self.token_path, urlopen=self.router, now=self.clock)

    def token_response(self):
        return FakeResponse(200, {"access_token": "at-1", "expires_in": 3600})

    def test_access_token_uses_token_uri_from_file(self):
        custom = Path(self.tmpdir) / "custom-token.json"
        custom.write_text(
            json.dumps(
                {
                    "client_id": "cid",
                    "client_secret": "csec",
                    "refresh_token": "rtok",
                    "token_uri": "https://oauth2.example/token",
                }
            ),
            encoding="utf-8",
        )
        client = GmailApiClient(custom, urlopen=self.router, now=self.clock)
        self.router.handlers.append(FakeResponse(200, {"access_token": "at-x", "expires_in": 3600}))
        self.assertEqual(client.access_token(), "at-x")
        self.assertEqual(self.router.calls[0][1], "https://oauth2.example/token")

    def test_access_token_caches_and_redacts(self):
        self.router.handlers.append(self.token_response())
        self.assertEqual(self.client.access_token(), "at-1")
        self.clock.advance(10)
        self.assertEqual(self.client.access_token(), "at-1")
        self.assertEqual(len(self.router.calls), 1)
        self.assertNotIn("csec", repr(self.client))
        self.assertNotIn("rtok", repr(self.client))
        self.assertNotIn("at-1", repr(self.client))

    def test_send_message_applies_label_creates_when_missing(self):
        self.router.handlers.append(self.token_response())
        self.router.handlers.append(FakeResponse(200, {"emailAddress": "owner@gmail.com"}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1", "threadId": "t1"}))
        self.router.handlers.append(FakeResponse(200, {"labels": [{"id": "L1", "name": "INBOX"}]}))
        self.router.handlers.append(FakeResponse(200, {"id": "L9", "name": "Niura/Request"}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1"}))
        res = self.client.send_message(
            sender="Capy Agent · test", subject="Subj", html="<b>h</b>", text="t", kind="request"
        )
        self.assertEqual(res["id"], "m1")
        self.assertEqual(res["threadId"], "t1")
        self.assertEqual(res["label"], "Niura/Request")
        urls = [(c[0], c[1]) for c in self.router.calls]
        self.assertTrue(urls[0][1].startswith("https://oauth2.googleapis.com/token"))
        self.assertTrue(urls[1][1].endswith("/profile"))
        self.assertIn("/messages/send", urls[2][1])
        send_body = json.loads(self.router.calls[2][2])
        self.assertIn("raw", send_body)
        self.assertIn("/labels", urls[3][1])
        self.assertEqual(urls[4][0], "POST")
        self.assertIn("Niura/Request", json.loads(self.router.calls[4][2])["name"])
        self.assertIn("/messages/m1/modify", urls[5][1])
        self.assertEqual(json.loads(self.router.calls[5][2]), {"addLabelIds": ["L9"]})

    def test_existing_label_is_reused(self):
        self.router.handlers.append(self.token_response())
        self.router.handlers.append(FakeResponse(200, {"emailAddress": "owner@gmail.com"}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1", "threadId": "t1"}))
        self.router.handlers.append(FakeResponse(200, {"labels": [{"id": "L2", "name": "Niura/Summary"}]}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1"}))
        res = self.client.send_message("s", "sub", "h", "t", kind="summary")
        self.assertEqual(res["label"], "Niura/Summary")
        self.assertEqual(json.loads(self.router.calls[4][2]), {"addLabelIds": ["L2"]})

    def test_thread_id_passed(self):
        self.router.handlers.append(self.token_response())
        self.router.handlers.append(FakeResponse(200, {"emailAddress": "owner@gmail.com"}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1", "threadId": "t9"}))
        self.router.handlers.append(FakeResponse(200, {"labels": [{"id": "L2", "name": "Niura/Daily"}]}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1"}))
        self.client.send_message("s", "sub", "h", "t", kind="report", thread_id="t9")
        self.assertEqual(json.loads(self.router.calls[2][2])["threadId"], "t9")
        self.assertEqual(json.loads(self.router.calls[4][2]), {"addLabelIds": ["L2"]})

    def test_401_refreshes_token_once(self):
        self.router.handlers.append(self.token_response())
        self.router.handlers.append(http_error(401, '{"error":"invalid"}'))
        self.router.handlers.append(FakeResponse(200, {"access_token": "at-2", "expires_in": 3600}))
        self.router.handlers.append(FakeResponse(200, {"emailAddress": "owner@gmail.com"}))
        self.assertEqual(self.client.profile()["emailAddress"], "owner@gmail.com")
        self.assertEqual(self.router.calls[0][2].count("refresh_token=rtok"), 1)

    def test_list_get_mark_read(self):
        self.router.handlers.append(self.token_response())
        self.router.handlers.append(FakeResponse(200, {"messages": [{"id": "a"}, {"id": "b"}]}))
        self.router.handlers.append(FakeResponse(200, {"id": "a", "threadId": "t"}))
        self.router.handlers.append(FakeResponse(200, {"id": "a"}))
        self.assertEqual(len(self.client.list_messages("is:unread q=x")), 2)
        self.assertIn("q=is%3Aunread+q%3Dx", self.router.calls[1][1])
        self.assertEqual(self.client.get_message("a")["id"], "a")
        self.client.mark_read("a")
        self.assertEqual(json.loads(self.router.calls[3][2]), {"removeLabelIds": ["UNREAD"]})


class GmailTransportTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.token_path = Path(self.tmpdir) / "tok.json"
        self.token_path.write_text(
            json.dumps({"client_id": "c", "client_secret": "s", "refresh_token": "r"}), encoding="utf-8"
        )
        self.router = FakeRouter()
        self.client = GmailApiClient(self.token_path, urlopen=self.router)
        self.transport = GmailApiTransport(self.client)

    def test_success_maps_result(self):
        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(FakeResponse(200, {"emailAddress": "o@gmail.com"}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1", "threadId": "t1"}))
        self.router.handlers.append(FakeResponse(200, {"labels": [{"id": "L1", "name": "Niura/Request"}]}))
        self.router.handlers.append(FakeResponse(200, {"id": "m1"}))
        res = self.transport.send("s", "h", "t", "Capy Agent", kind="request")
        self.assertEqual(res["transport"], "gmail_api")
        self.assertEqual(res["message_id"], "m1")
        self.assertEqual(self.transport.last_thread_id, "t1")

    def test_error_mapping(self):
        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(http_error(403, '{"error":{"message":"User-rate limit exceeded. quota"}}'))
        with self.assertRaises(TransportError) as ctx_403:
            self.transport.send("s", "h", "t", "x")
        self.assertTrue(ctx_403.exception.retryable)
        self.assertEqual(ctx_403.exception.code, "rate_limit_403")

        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(http_error(429, '{"error":{"message":"Too many requests"}}'))
        with self.assertRaises(QuotaExceededError):
            self.transport.send("s", "h", "t", "x")

        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(http_error(403, '{"error":{"message":"Daily Limit Exceeded"}}'))
        with self.assertRaises(QuotaExceededError):
            self.transport.send("s", "h", "t", "x")

        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(http_error(400, '{"error":{"message":"Invalid recipient"}}'))
        with self.assertRaises(PermanentTransportError):
            self.transport.send("s", "h", "t", "x")

        self.router.handlers.append(FakeResponse(200, {"access_token": "a", "expires_in": 3600}))
        self.router.handlers.append(http_error(503, '{"error":"unavailable"}'))
        with self.assertRaises(TransportError) as ctx:
            self.transport.send("s", "h", "t", "x")
        self.assertTrue(ctx.exception.retryable)

        self.router.handlers.append(FakeResponse(200, {"access_token": "a2", "expires_in": 3600}))
        self.router.handlers.append(lambda *a: (_ for _ in ()).throw(urllib.error.URLError("down")))
        with self.assertRaises(TransportError) as ctx2:
            self.transport.send("s", "h", "t", "x")
        self.assertEqual(ctx2.exception.code, "network_error")

    def test_load_transport_prefers_gmail_api_when_token_exists(self):
        cfg = make_config(self.tmpdir, NIURA_OAUTH_TOKEN=str(self.token_path), NIURA_TRANSPORT="auto")
        t = load_transport(cfg)
        self.assertEqual(t.name, "gmail_api")
        cfg2 = make_config(
            self.tmpdir,
            NIURA_OAUTH_TOKEN=str(Path(self.tmpdir) / "missing.json"),
            NIURA_WEBAPP_URL="https://script.example/exec",
            NIURA_WEBAPP_TOKEN="tok",
            NIURA_TRANSPORT="auto",
        )
        self.assertEqual(load_transport(cfg2).name, "apps_script")
        cfg3 = make_config(
            self.tmpdir,
            NIURA_OAUTH_TOKEN=str(Path(self.tmpdir) / "missing.json"),
            NIURA_TRANSPORT="gmail_api",
        )
        self.assertEqual(load_transport(cfg3).code, "gmail_api_unconfigured")

    def test_invalid_token_file_is_permanent_error(self):
        bad = Path(self.tmpdir) / "bad.json"
        bad.write_text('{"client_id": "a"}', encoding="utf-8")
        client = GmailApiClient(bad, urlopen=self.router)
        t = GmailApiTransport(client)
        with self.assertRaises(PermanentTransportError) as ctx:
            t.send("s", "h", "t", "x")
        self.assertEqual(ctx.exception.code, "oauth_token_invalid")


if __name__ == "__main__":
    import unittest

    unittest.main()
