import http.client
import json
import threading
import unittest
import urllib.error
import urllib.request

from niura_gmail.server import make_server
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport, QuotaExceededError

from _helpers import TempDirTestCase, make_config


def http_raw(base, path, headers=None):
    req = urllib.request.Request(base + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8"), dict(exc.headers)


def http_json(base, method, path, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Accept": "application/json"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"raw": raw}
        return exc.code, parsed, dict(exc.headers)


class ApiTestBase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.transport = MockTransport()
        self.wake = threading.Event()
        self.config = make_config(self.tmpdir)
        self.service = NiuraService(self.config, transport=self.transport)
        self.server = make_server(self.config, self.service, wake_event=self.wake, port=0)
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

    def sample(self, **overrides):
        data = {
            "sender": "Capy Agent · niura-gmail-core(1)",
            "kind": "request",
            "title": "Pilih langkah",
            "context": "### Laporan\n- selesai",
            "options": [
                {"title": "Opsi A", "detail": "detail A", "recommend": True},
                {"title": "Opsi B", "detail": "detail B"},
            ],
            "recommendation": "Opsi A",
        }
        data.update(overrides)
        return data


class ApiFlowTests(ApiTestBase):
    def test_info_endpoint(self):
        code, body, _ = http_json(self.base, "GET", "/v1/info")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["service"], "niura-gmaild")
        self.assertEqual(body["transport"], "mock")
        self.assertIn("limits", body)
        self.assertIn("audit_retention_days", body["limits"])
        self.assertIn("features", body)
        self.assertEqual(body["inbound"]["last_poll_errors"], 0)
        self.assertIn("last_poll_age_s", body["inbound"])
        self.assertFalse(body["spool_encrypted"])
        self.assertNotIn("token", json.dumps(body).lower())

    def test_quota_history_and_audit_endpoints(self):
        code, body, _ = http_json(self.base, "GET", "/v1/quota/history?limit=7")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertIsInstance(body["days"], list)
        self.assertEqual(body["profile"], "consumer")
        self.assertEqual(body["limit"], 480)
        code, body, _ = http_json(self.base, "GET", "/v1/audit?limit=5")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertIsInstance(body["entries"], list)
        code, body, _ = http_json(self.base, "GET", "/v1/audit?limit=5&action=enqueue")
        self.assertEqual(code, 200)
        self.assertEqual(body["action"], "enqueue")
        self.assertTrue(all(e.get("action") == "enqueue" for e in body["entries"]))
        code, body, _ = http_json(self.base, "GET", "/v1/events?kind=request")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        code_bad, body_bad, _ = http_json(self.base, "GET", "/v1/events?kind=bogus")
        self.assertEqual(code_bad, 400)
        self.assertEqual(body_bad["error"], "validation_error")

    def test_uptime_endpoint(self):
        code, body, _ = http_json(self.base, "GET", "/v1/uptime")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["service"], "niura-gmaild")
        self.assertEqual(body["transport"], "mock")
        self.assertEqual(body["quota"]["profile"], "consumer")
        self.assertEqual(body["quota"]["limit"], 480)
        self.assertEqual(body["alert_count"], len(body["alerts"]))
        self.assertIn("last_poll_source", body["inbound"])
        self.assertIn("last_poll_age_s", body["inbound"])
        self.assertFalse(body["spool_encrypted"])
        self.assertEqual(body["worker"]["errors_total"], 0)
        self.assertIsNone(body["worker"]["last_error"])
        self.assertIn("tick_age_s", body["worker"])
        self.assertFalse(body["worker"]["stalled"])
        code_s, st, _ = http_json(self.base, "GET", "/v1/status")
        self.assertEqual(code_s, 200)
        self.assertIn("tick_age_s", st["worker"])
        self.assertFalse(st["worker"]["stalled"])
        self.assertEqual(st["quota"]["profile"], "consumer")
        self.assertEqual(st["inbound"]["last_poll_errors"], 0)
        self.assertIn("last_poll_age_s", st["inbound"])
        self.assertFalse(st["spool_encrypted"])

    def test_healthz(self):
        code, body, _ = http_json(self.base, "GET", "/healthz")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["service"], "niura-gmaild")
        self.assertEqual(body["transport"], "mock")
        self.assertEqual(body["quota_remaining"], 480)
        self.assertEqual(body["quota_profile"], "consumer")
        self.assertIn("worker", body)
        self.assertEqual(body["worker"]["errors_total"], 0)
        self.assertFalse(body["worker"]["stalled"])
        self.assertIn("tick_age_s", body["worker"])
        self.assertEqual(body["inbound"]["last_poll_errors"], 0)
        self.assertIn("last_poll_age_s", body["inbound"])

    def test_panel_icon_assets(self):
        code, body, _ = http_raw(self.base, "/panel")
        self.assertEqual(code, 200)
        self.assertIn('rel="icon"', body)
        self.assertIn('/assets/icon-256.png', body)
        self.assertIn("favicon.ico", body)
        for path, prefix in (
            ("/favicon.ico", "image/"),
            ("/favicon.svg", "image/svg+xml"),
            ("/assets/icon-256.png", "image/png"),
            ("/assets/icon-512.png", "image/png"),
        ):
            with urllib.request.urlopen(self.base + path, timeout=5) as resp:
                data = resp.read()
                self.assertEqual(resp.status, 200)
                self.assertTrue(resp.headers.get("Content-Type", "").startswith(prefix))
                self.assertGreater(len(data), 100)
        with urllib.request.urlopen(self.base + "/favicon.svg", timeout=5) as resp:
            self.assertIn(b"<svg", resp.read())

    def test_panel_first_run_checklist_copy_ready(self):
        code, html, _ = http_raw(self.base, "/panel")
        self.assertEqual(code, 200)
        self.assertIn("First-run checklist", html)
        self.assertIn('id="firstRun"', html)
        self.assertIn("function renderFirstRun(st)", html)
        self.assertIn("renderFirstRun(st);", html)
        self.assertIn("function firstRunRow(", html)
        for token in (
            "1. Daemon up",
            "2. Transport ready",
            "3. Worker healthy",
            "4. Spool encryption",
            "niura-gmail quickstart --desktop",
            "niura-gmail spool-key init",
            "niura-gmail-ctl doctor --brief --fail-on-warn",
            "niura-gmail oauth start --client-json client_secret.json",
        ):
            self.assertIn(token, html)
        self.assertIn("data-cmd=\"' + esc(command) + '\"", html)
        self.assertIn("firstRunRow(true, '1. Daemon up'", html)
        self.assertIn("last_tick_duration_s", html)
        self.assertIn("onclick=\"copyCmd(this)\"", html)

    def test_panel_dry_run_buttons_preview_without_mutation(self):
        code, html, _ = http_raw(self.base, "/panel")
        self.assertEqual(code, 200)
        self.assertIn('id="dryRunOut"', html)
        self.assertIn("function dryRunText(label, r)", html)
        self.assertIn("async function dryRun(path, body, label)", html)
        self.assertIn("dryRun('/v1/replay', {statuses: ['failed','deferred']}, 'replay')", html)
        self.assertIn("dryRun('/v1/spool/cleanup', {}, 'spool cleanup')", html)
        self.assertIn("Object.assign({dry_run: true}, body || {})", html)
        self.assertIn("' — no changes made'", html)
        self.assertIn("would_replay", html)
        self.assertIn("would_shred", html)
        self.assertIn("would_free_bytes", html)
        self.assertIn("r.skipped", html)
        code_r, body_r, _ = http_json(self.base, "POST", "/v1/replay", {"statuses": ["failed", "deferred"], "dry_run": True})
        self.assertEqual(code_r, 200)
        self.assertTrue(body_r["dry_run"])
        self.assertIn("would_replay", body_r)
        code_c, body_c, _ = http_json(self.base, "POST", "/v1/spool/cleanup", {"dry_run": True})
        self.assertEqual(code_c, 200)
        self.assertTrue(body_c["dry_run"])
        self.assertIn("would_shred", body_c)
        self.assertEqual(body_c["orphaned_removed"], 0)

    def test_panel_spool_encryption_status(self):
        code, body, _ = http_raw(self.base, "/panel")
        self.assertEqual(code, 200)
        self.assertIn("at-rest encryption", body)
        self.assertIn("spool_encrypted", body)
        self.assertIn("plaintext 0600", body)
        self.assertIn("encrypted", body)
        code, sp, _ = http_json(self.base, "GET", "/v1/spool")
        self.assertEqual(code, 200)
        self.assertFalse(sp["encrypted"])

    def test_panel_alert_banners_copy_ready(self):
        code, body, _ = http_raw(self.base, "/panel")
        self.assertEqual(code, 200)
        self.assertIn('id="banners"', body)
        self.assertIn("function alertBanner", body)
        self.assertIn("function copyCmd", body)
        self.assertIn("navigator.clipboard", body)
        self.assertIn("data-cmd=", body)
        expected = {
            "quota_exhausted": "niura-gmail-ctl quota --brief",
            "transport_unconfigured": "niura-gmail oauth start --client-json client_secret.json",
            "queue_stalled": "niura-gmail-ctl flush --wait --timeout 60",
            "spool_high": "niura-gmail-ctl spool cleanup --grace 0",
            "recent_failures": "niura-gmail-ctl replay --status failed --wait --timeout 60",
            "worker_errors": "niura-gmail-ctl doctor --brief --fail-on-warn",
            "worker_stalled": "niura-gmail status",
        }
        for alert_code, command in expected.items():
            self.assertIn(alert_code + ":", body)
            self.assertIn(command, body)

    def test_send_dedupe_flush_and_status(self):
        code, body, _ = http_json(self.base, "POST", "/v1/send", self.sample(dedupe_key="req-1"))
        self.assertEqual(code, 202)
        self.assertTrue(body["ok"])
        self.assertFalse(body["duplicate"])
        self.assertEqual(body["status"], "queued")
        event_id = body["id"]
        self.assertTrue(self.wake.is_set())

        code2, body2, _ = http_json(self.base, "POST", "/v1/send", self.sample(dedupe_key="req-1"))
        self.assertEqual(code2, 200)
        self.assertTrue(body2["duplicate"])
        self.assertEqual(body2["id"], event_id)

        code_s, status, _ = http_json(self.base, "GET", "/v1/status")
        self.assertEqual(code_s, 200)
        self.assertEqual(status["queue"]["by_status"]["queued"], 1)
        self.assertEqual(status["queue"]["pending"], 1)
        self.assertEqual(status["quota"]["limit"], 480)

        code_f, flush, _ = http_json(self.base, "POST", "/v1/flush", {})
        self.assertEqual(code_f, 200)
        self.assertEqual(flush["sent_events"], 1)
        self.assertEqual(flush["sent_emails"], 1)
        self.assertEqual(len(self.transport.sent), 1)
        self.assertIn("Pilihan", self.transport.sent[0]["html"])
        self.assertEqual(self.service.spool.count(), 0)

        code_e, events, _ = http_json(self.base, "GET", "/v1/events?status=sent&limit=10")
        self.assertEqual(code_e, 200)
        self.assertEqual(events["count"], 1)
        self.assertEqual(events["events"][0]["id"], event_id)
        self.assertNotIn("title", events["events"][0])

        code_q, quota, _ = http_json(self.base, "GET", "/v1/quota")
        self.assertEqual(code_q, 200)
        self.assertEqual(quota["quota"]["used"], 1)
        self.assertEqual(quota["quota"]["remaining"], 479)
        self.assertEqual(quota["quota"]["profile"], "consumer")

        code_m, text, headers = http_raw(self.base, "/metrics")
        self.assertEqual(code_m, 200)
        self.assertIn("text/plain", headers.get("Content-Type", ""))
        self.assertIn("niura_quota_used 1", text)
        self.assertIn('niura_build_info{version="', text)
        self.assertIn('niura_quota_profile_info{profile="consumer"} 1', text)
        self.assertIn("niura_queue_events", text)
        self.assertIn("niura_http_requests_total", text)
        self.assertIn('endpoint="/v1/send"', text)

    def test_validation_errors(self):
        code, body, _ = http_json(self.base, "POST", "/v1/send", {"kind": "request", "sender": "", "title": "x"})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "validation_error")
        code2, body2, _ = http_json(self.base, "POST", "/v1/send", {"kind": "bogus", "sender": "a", "title": "x"})
        self.assertEqual(code2, 400)
        code3, body3, _ = http_json(self.base, "POST", "/v1/flush", {"max_batches": 0})
        self.assertEqual(code3, 400)
        code4, body4, _ = http_json(self.base, "POST", "/v1/replay", {"ids": "notalist"})
        self.assertEqual(code4, 400)
        code5, body5, _ = http_json(self.base, "GET", "/v1/events?status=nope")
        self.assertEqual(code5, 400)
        code6, body6, _ = http_json(self.base, "GET", "/v1/nope")
        self.assertEqual(code6, 404)

    def test_invalid_json_and_non_object(self):
        req = urllib.request.Request(
            self.base + "/v1/send",
            data=b"{not-json",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()

        req2 = urllib.request.Request(
            self.base + "/v1/send",
            data=b"[1,2,3]",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(req2, timeout=5)
        self.assertEqual(ctx2.exception.code, 400)
        ctx2.exception.close()

    def test_payload_too_large_rejected_before_body_read(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        try:
            conn.putrequest("POST", "/v1/send")
            conn.putheader("Content-Length", str(10 * 1024 * 1024))
            conn.putheader("Content-Type", "application/json")
            conn.endheaders()
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(resp.status, 413)
            self.assertEqual(body["error"], "payload_too_large")
        finally:
            conn.close()

    def test_replay_endpoint(self):
        self.transport.script.append(QuotaExceededError("daily quota"))
        code, body, _ = http_json(self.base, "POST", "/v1/send", self.sample(dedupe_key="q1"))
        self.assertEqual(code, 202)
        http_json(self.base, "POST", "/v1/flush", {})
        code2, body2, _ = http_json(self.base, "POST", "/v1/replay", {"ids": [body["id"]]})
        self.assertEqual(code2, 200)
        self.assertEqual(body2["replayed"], [body["id"]])
        _, status, _ = http_json(self.base, "GET", "/v1/status")
        self.assertEqual(status["queue"]["by_status"]["queued"], 1)

    def test_replay_dry_run_endpoint(self):
        self.transport.script.append(QuotaExceededError("daily quota"))
        code, body, _ = http_json(self.base, "POST", "/v1/send", self.sample(dedupe_key="dry1"))
        self.assertEqual(code, 202)
        http_json(self.base, "POST", "/v1/flush", {})
        code_d, body_d, _ = http_json(self.base, "POST", "/v1/replay", {"ids": [body["id"]], "dry_run": True})
        self.assertEqual(code_d, 200)
        self.assertTrue(body_d["dry_run"])
        self.assertEqual(body_d["would_replay"], [body["id"]])
        self.assertEqual(body_d["replayed"], [])
        _, status, _ = http_json(self.base, "GET", "/v1/status")
        self.assertEqual(status["queue"]["by_status"]["deferred"], 1)
        self.assertEqual(status["queue"]["by_status"]["queued"], 0)
        code_bad, body_bad, _ = http_json(self.base, "POST", "/v1/replay", {"dry_run": "yes"})
        self.assertEqual(code_bad, 400)
        self.assertEqual(body_bad["error"], "validation_error")
        code_r, body_r, _ = http_json(self.base, "POST", "/v1/replay", {"ids": [body["id"]]})
        self.assertEqual(code_r, 200)
        self.assertFalse(body_r["dry_run"])
        self.assertEqual(body_r["replayed"], [body["id"]])
        _, status2, _ = http_json(self.base, "GET", "/v1/status")
        self.assertEqual(status2["queue"]["by_status"]["queued"], 1)

    def test_digest_through_api(self):
        self.config.force_batch = True
        self.config.batch_max = 2
        for i in range(3):
            code, _, _ = http_json(
                self.base, "POST", "/v1/send", self.sample(kind="summary", title="S%d" % i, options=[])
            )
            self.assertEqual(code, 202)
        code, flush, _ = http_json(self.base, "POST", "/v1/flush", {})
        self.assertEqual(code, 200)
        self.assertEqual(flush["digest_emails"], 1)
        self.assertEqual(flush["sent_emails"], 2)
        self.assertEqual(flush["sent_events"], 3)
        self.assertIn("digest — 2 kartu", self.transport.sent[0]["subject"])
        self.assertIn("summary — S2", self.transport.sent[1]["subject"])

    def test_healthz_failure_returns_503(self):
        def broken(now=None):
            raise RuntimeError("db down")

        self.service.healthz = broken  # type: ignore[assignment]
        code, body, _ = http_json(self.base, "GET", "/healthz")
        self.assertEqual(code, 503)
        self.assertFalse(body["ok"])


class ApiAuthTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.config = make_config(self.tmpdir, NIURA_API_TOKEN="secret-api-token")
        self.service = NiuraService(self.config, transport=MockTransport())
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

    def test_healthz_open_but_api_requires_bearer(self):
        code, body, _ = http_json(self.base, "GET", "/healthz")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])

        code2, body2, _ = http_json(self.base, "GET", "/v1/status")
        self.assertEqual(code2, 401)
        self.assertEqual(body2["error"], "unauthorized")

        code3, body3, _ = http_json(
            self.base,
            "POST",
            "/v1/send",
            {"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"},
        )
        self.assertEqual(code3, 401)

        auth = {"Authorization": "Bearer secret-api-token"}
        code4, body4, _ = http_json(self.base, "GET", "/v1/status", headers=auth)
        self.assertEqual(code4, 200)
        self.assertTrue(body4["ok"])

        code5, body5, _ = http_json(
            self.base,
            "POST",
            "/v1/send",
            {"sender": "Capy Agent", "kind": "summary", "title": "x", "context": "y"},
            headers=auth,
        )
        self.assertEqual(code5, 202)
        self.assertTrue(body5["ok"])

        code6, _, _ = http_raw(self.base, "/metrics")
        self.assertEqual(code6, 401)
        code7, _, _ = http_raw(self.base, "/metrics", headers=auth)
        self.assertEqual(code7, 200)


if __name__ == "__main__":
    unittest.main()
