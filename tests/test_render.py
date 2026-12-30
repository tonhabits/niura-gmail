import unittest

from niura_gmail.render import norm_option, render_digest, render_email, subject_for


class RenderTests(unittest.TestCase):
    def test_request_card_matches_owner_mail_style(self):
        payload = {
            "sender": "Capy Agent · niura-gmail-core(1)",
            "kind": "request",
            "title": "Pilih langkah berikutnya",
            "context": "### Laporan\n- Selesai: antrean\n- Sisa: OAuth",
            "options": [
                {"title": "OAuth Gmail API", "detail": "Implementasi transport utama", "recommend": True},
                {"title": "Load test", "detail": "Uji 1.000 event"},
            ],
            "recommendation": "Opsi 1 — OAuth",
        }
        subject, html_body, plain = render_email(payload, "evt_abc123")
        self.assertEqual(subject, "[Capy Agent · niura-gmail-core(1)] request — Pilih langkah berikutnya")
        self.assertIn("🫘 Capy request", html_body)
        self.assertIn("Laporan", html_body)
        self.assertIn("Pilihan</div>", html_body)
        self.assertIn("1. OAuth Gmail API", html_body)
        self.assertIn("⭐ rekomendasi", html_body)
        self.assertIn("Implementasi transport utama", html_body)
        self.assertIn("3. Isi sendiri", html_body)
        self.assertIn("Isi sendiri", html_body)
        self.assertIn("Rekomendasi:</strong> Opsi 1", html_body)
        self.assertIn("Pilihan%3A+1.", html_body)
        self.assertIn("mailto:opensukini16575@gmail.com", html_body)
        self.assertIn("Pilihan:", plain)
        self.assertIn("1. OAuth Gmail API (rekomendasi)", plain)
        self.assertIn("3. Isi sendiri", plain)
        self.assertIn("Laporan", plain)

    def test_report_label_and_subject(self):
        payload = {"sender": "Capy Agent · niura", "kind": "report", "title": "Harian", "context": "isi"}
        subject, html_body, _ = render_email(payload, "evt_r1")
        self.assertEqual(subject, "[Capy Agent · niura] report — Harian")
        self.assertIn("📊 Laporan harian", html_body)
        self.assertNotIn("Pilihan</div>", html_body)

    def test_freepi_label(self):
        payload = {"sender": "Freepi CLI · red-bean-1", "kind": "request", "title": "X", "context": "y"}
        _, html_body, _ = render_email(payload, "evt_f1")
        self.assertIn("🫘 Freepi request", html_body)

    def test_html_override(self):
        payload = {
            "sender": "Capy Agent",
            "kind": "summary",
            "title": "Raw",
            "html": "<p>custom html</p>",
            "text": "custom text",
        }
        subject, html_body, plain = render_email(payload, "evt_raw")
        self.assertEqual(html_body, "<p>custom html</p>")
        self.assertEqual(plain, "custom text")
        self.assertIn("summary — Raw", subject)

    def test_subject_defaults(self):
        self.assertEqual(
            subject_for({"sender": "Capy Agent", "kind": "request", "title": ""}),
            "[Capy Agent] request — butuh keputusan",
        )
        self.assertEqual(
            subject_for({"sender": "Capy Agent", "kind": "summary", "title": "A", "subject": "Custom"}),
            "Custom",
        )

    def test_norm_option(self):
        opt = norm_option("Kerjakan X (rekomendasi) — detail")
        self.assertTrue(opt["recommend"])
        self.assertEqual(opt["title"], "Kerjakan X")
        self.assertEqual(opt["detail"], "detail")
        self.assertTrue(norm_option("Rekomendasi — kerjakan X")["recommend"])
        opt2 = norm_option({"title": "A (rekomendasi)", "detail": "B", "tag": "fast"})
        self.assertTrue(opt2["recommend"])
        self.assertEqual(opt2["title"], "A")
        self.assertEqual(opt2["tag"], "fast")
        opt3 = norm_option("Plain — detail")
        self.assertEqual(opt3["title"], "Plain")
        self.assertEqual(opt3["detail"], "detail")

    def test_digest_has_anchor_per_card_and_toc(self):
        loaded = [
            ("evt_aaa", {"sender": "Capy Agent · a", "kind": "summary", "title": "Kartu A", "context": "isi A",
                         "options": [{"title": "Lanjut", "detail": "detail"}]}),
            ("evt_bbb", {"sender": "Capy Agent · a", "kind": "summary", "title": "Kartu B", "context": "isi B"}),
            ("evt_ccc", {"sender": "Capy Agent · a", "kind": "summary", "title": "Kartu C", "context": "isi C"}),
        ]
        subject, html_body, plain = render_digest(loaded)
        self.assertEqual(subject, "[Capy Agent · a] digest — 3 kartu")
        self.assertIn("Niura digest", html_body)
        for evt in ("evt_aaa", "evt_bbb", "evt_ccc"):
            self.assertIn('id="niura-card-%s"' % evt, html_body)
            self.assertIn('href="#niura-card-%s"' % evt, html_body)
            self.assertIn("data-niura-card=\"%s\"" % evt, html_body)
            self.assertIn("Kartu: %s" % evt, plain)
        self.assertIn("Kartu%3A+evt_aaa", html_body)
        self.assertIn("Kartu A", html_body)
        self.assertIn("Isi sendiri", html_body)
        self.assertIn("=== Kartu 1 · evt_aaa · summary ===", plain)

    def test_markdown_escaping(self):
        payload = {
            "sender": "Capy Agent",
            "kind": "summary",
            "title": "<script>alert(1)</script>",
            "context": "<b>raw</b> **bold** `code` [link](https://example.com)",
        }
        _, html_body, _ = render_email(payload, "evt_x")
        self.assertNotIn("<script>", html_body)
        self.assertIn("&lt;script&gt;", html_body)
        self.assertIn("&lt;b&gt;raw&lt;/b&gt;", html_body)
        self.assertIn("<strong>bold</strong>", html_body)
        self.assertIn('href="https://example.com"', html_body)


if __name__ == "__main__":
    unittest.main()
