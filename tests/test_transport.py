import json
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from niura_gmail.transport import (
    AppsScriptTransport,
    MockTransport,
    PermanentTransportError,
    QuotaExceededError,
    TransportError,
    UnconfiguredTransport,
    is_quota_message,
    load_transport,
)

from _helpers import TempDirTestCase, make_config


class _CaptureHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        self.server.captured.append(
            {"path": self.path, "headers": dict(self.headers), "body": json.loads(raw.decode())}
        )
        status, body = self.server.responses.pop(0)
        data = json.dumps(body).encode() if isinstance(body, (dict, list)) else str(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class AppsScriptTransportTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _CaptureHandler)
        self.server.captured = []
        self.server.responses = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d/exec" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def test_success_payload_and_redacted_repr(self):
        self.server.responses.append((200, {"ok": True}))
        transport = AppsScriptTransport(self.url, "super-secret-token")
        self.assertNotIn("super-secret-token", repr(transport))
        result = transport.send("Subj", "<p>html</p>", "plain", "Capy Agent · test")
        self.assertEqual(result["transport"], "apps_script")
        self.assertEqual(len(self.server.captured), 1)
        body = self.server.captured[0]["body"]
        self.assertEqual(body["token"], "super-secret-token")
        self.assertEqual(body["subject"], "Subj")
        self.assertEqual(body["html"], "<p>html</p>")
        self.assertEqual(body["text"], "plain")
        self.assertEqual(body["fromName"], "Capy Agent · test")

    def test_ok_false_quota_raises_quota_exceeded(self):
        self.server.responses.append((200, {"ok": False, "error": "Too many emails per day"}))
        transport = AppsScriptTransport(self.url, "tok")
        with self.assertRaises(QuotaExceededError):
            transport.send("s", "h", "t", "n")

    def test_ok_false_other_raises_permanent(self):
        self.server.responses.append((200, {"ok": False, "error": "invalid recipient"}))
        transport = AppsScriptTransport(self.url, "tok")
        with self.assertRaises(PermanentTransportError) as ctx:
            transport.send("s", "h", "t", "n")
        self.assertEqual(ctx.exception.code, "service_error")

    def test_http_500_is_retryable(self):
        self.server.responses.append((500, {"ok": False, "error": "boom"}))
        transport = AppsScriptTransport(self.url, "tok")
        with self.assertRaises(TransportError) as ctx:
            transport.send("s", "h", "t", "n")
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(ctx.exception.code, "http_500")

    def test_http_429_is_retryable(self):
        self.server.responses.append((429, {"error": "slow down"}))
        transport = AppsScriptTransport(self.url, "tok")
        with self.assertRaises(TransportError) as ctx:
            transport.send("s", "h", "t", "n")
        self.assertEqual(ctx.exception.code, "http_429")

    def test_http_400_with_quota_text_raises_quota(self):
        self.server.responses.append((400, {"error": "daily quota exceeded"}))
        transport = AppsScriptTransport(self.url, "tok")
        with self.assertRaises(QuotaExceededError):
            transport.send("s", "h", "t", "n")

    def test_http_400_other_raises_permanent(self):
        self.server.responses.append((400, {"error": "bad request"}))
        transport = AppsScriptTransport(self.url, "tok")
        with self.assertRaises(PermanentTransportError):
            transport.send("s", "h", "t", "n")

    def test_network_error_is_retryable(self):
        transport = AppsScriptTransport("http://127.0.0.1:1/exec", "tok", timeout=0.5)
        with self.assertRaises(TransportError) as ctx:
            transport.send("s", "h", "t", "n")
        self.assertEqual(ctx.exception.code, "network_error")
        self.assertTrue(ctx.exception.retryable)


class TransportLoadingTests(TempDirTestCase):
    def test_auto_without_credentials_is_unconfigured(self):
        cfg = make_config(self.tmpdir, NIURA_TRANSPORT="auto")
        t = load_transport(cfg)
        self.assertIsInstance(t, UnconfiguredTransport)
        self.assertEqual(t.name, "unconfigured")

    def test_auto_with_credentials_uses_apps_script(self):
        cfg = make_config(
            self.tmpdir,
            NIURA_TRANSPORT="auto",
            NIURA_WEBAPP_URL="https://script.example/exec",
            NIURA_WEBAPP_TOKEN="tok",
        )
        t = load_transport(cfg)
        self.assertIsInstance(t, AppsScriptTransport)
        self.assertEqual(t.name, "apps_script")

    def test_mock_and_unknown(self):
        cfg = make_config(self.tmpdir)
        self.assertIsInstance(load_transport(cfg), MockTransport)
        bad = make_config(self.tmpdir, NIURA_TRANSPORT="bogus")
        with self.assertRaises(ValueError):
            load_transport(bad)

    def test_unconfigured_send_is_retryable_error(self):
        t = UnconfiguredTransport()
        with self.assertRaises(TransportError) as ctx:
            t.send("s", "h", "t", "n")
        self.assertEqual(ctx.exception.code, "transport_unconfigured")
        self.assertTrue(ctx.exception.retryable)

    def test_mock_script_consumes_exceptions_then_sends(self):
        m = MockTransport(script=[TransportError("x"), None])
        with self.assertRaises(TransportError):
            m.send("s", "h", "t", "n")
        self.assertEqual(len(m.sent), 0)
        m.send("s2", "h2", "t2", "n2")
        self.assertEqual(len(m.sent), 1)
        self.assertEqual(m.sent[0]["subject"], "s2")

    def test_quota_message_detection(self):
        self.assertTrue(is_quota_message("You have too many emails"))
        self.assertTrue(is_quota_message("QUOTA EXCEEDED"))
        self.assertTrue(is_quota_message("Tägliche Limit häufig"))
        self.assertFalse(is_quota_message("invalid recipient"))


if __name__ == "__main__":
    unittest.main()
