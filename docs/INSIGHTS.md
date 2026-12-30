# Insights — riset ringan tren & kebutuhan Gmail-native

Riset ringan berkala (kira-kira tiap 3–4 turn) agar roadmap Niura Gmail mengikuti
perubahan nyata Gmail API dan kebutuhan pengguna. Tidak mengganggu deadline;
setiap temuan dicatat dengan sumber dan dipetakan ke kandidat fitur konkret.

_Update terakhir: 2026-12-30 (turn NCR-1 v1.3.1)._

## Sumber yang dibaca

- Gmail API release notes — https://developers.google.com/workspace/gmail/release-notes
  (Des 1, Nov 26, Nov 24, Nov 10 2026).
- Gmail API & MCP server quotas — https://developers.google.com/workspace/gmail/api/guides/quotas
  (Mei 2026, tier Standard/Scaled, biaya unit per method).
- Ringkasan industri: gelombang agent email & self-hosted privacy/ZDR
  (AgentMail/AgentID, self-hosted AI agent builders 2026) — sinyal kualitatif, bukan angka pasar.

## Temuan kunci

1. **Biaya kuota Gmail API berbeda tajam per format.** `messages.send` = 100 unit,
   `messages.list` = 5, `messages.get` = 20 (metadata/minimal) vs 60 (full/raw),
   `threads.get` = 40/120, `history.list` = 2, `batchModify` = 50, `watch` = 100;
   batas per user 6.000 unit/menit, per project 1.200.000 unit/menit.
   Poller inbound saat ini memanggil `messages.list` + `messages.get` full untuk
   tiap pesan unread: 20 pesan unread = ±1.205 unit/menit (≈20% batas user),
   dan bisa membengkak bila inbox ramai. `history.list` (2 unit) + `format=metadata`
   dulu untuk menyaring kandidat balasan adalah optimasi kuota paling murah.
2. **Gmail MCP server GA (24 Nov 2026) + 7 tool baru (26 Nov 2026):**
   `create_filter`, `forward`, `list_filters`, `reply`, `send_message`,
   `update_draft`, `update_label`; 1 Des 2026 `RAW` messageFormat dibatasi untuk
   pesan berattachment (pakai `PLAIN_TEXT`/`FULL_CONTENT`). Tier Standard gratis
   (MCP 5.000 request/hari/project), Scaled Tier berbayar mulai 1 Apr 2027.
   **Mulai 1 Feb 2027** external AI agent yang mengambil data Workspace wajib lewat
   MCP server Workspace atau `gwscli`; pemanggil REST langsung dibatasi kuota
   Standard Tier. Niura memakai OAuth client sendiri (internal/self-hosted owner),
   tetapi tetap perlu catatan kompatibilitas & opsi jembatan MCP/gwscli.
3. **Threading butuh header standar, bukan hanya `threadId`.** Saat ini MIME
   keluar deterministik memakai `Message-ID` sendiri tanpa `In-Reply-To`/`References`;
   Gmail tetap mengelompokkan lewat parameter `threadId`, tapi klien email lain
   (dan balasan owner) lebih andal bila header tersebut terisi.
4. **Permintaan ZDR & self-hosted tetap naik.** Produk agent email 2026 menonjolkan
   identitas inbox per agent, persetujuan manusia (approval card), dan retensi nol;
   Niura sudah unggul di audit metadata-only + spool ZDR, celah berikutnya adalah
   enkripsi spool at-rest opsional dan retensi/rotasi kunci.
5. **Filter/routing native kini tersedia via MCP `create_filter`/`list_filters`.**
   Bisa dipakai untuk aturan label otomatis (mis. `Niura/*`, arsip kartu sendiri)
   tanpa poller memindai seluruh inbox — tetapi butuh scope tambahan di luar
   `gmail.modify` saat ini, jadi harus opt-in di onboarding OAuth.

## Kandidat fitur (dipetakan ke roadmap)

| Kandidat | Nilai | Effort | Risiko | Catatan |
| --- | --- | --- | --- | --- |
| Incremental sync `history.list` + `format=metadata` sebelum `get` full | Kuota poll turun drastis, latensi balasan lebih baik | Sedang | Butuh state `historyId` & fallback saat 404 | Prioritaskan setelah deadline |
| `In-Reply-To`/`References` deterministik saat `thread_id` ada | Threading rapi di klien non-Gmail, balasan owner lebih mudah di-parse | Rendah | Butuh simpan root Message-ID di `outbound_refs` | Kandidat cepat v1.4 |
| Dukungan `reply`/`forward` Gmail MCP & catatan kompatibilitas Feb 2027 | Siap kebijakan AI Workspace, opsi integrasi MCP | Sedang | Di luar inti stdlib; dokumentasi + adapter opsional | Riset lanjutan |
| Enkripsi spool at-rest opsional (kunci operator, rotasi) | Memperkuat ZDR untuk operator ketat | Sedang | Manajemen kunci & kompatibilitas mundur | Sesuai roadmap v2.0 |
| Multi-akun/multi-profil + filter native | Satu daemon melayani beberapa inbox | Tinggi | Kompleksitas konfigurasi & kuota | Setelah v1.4 |
| Panel: grafik riwayat kuota/uptime + kontrol versi | Pengalaman self-hosted lebih lengkap | Rendah–sedang | Tetap tanpa framework eksternal | Nice-to-have |

## Rekomendasi

- **Sekarang (sampai deadline 31 Des 23:59 UTC):** stabilkan inbound & rilis;
  jangan menambah perubahan besar. Cukup dokumentasikan temuan ini.
- **Turn berikutnya (v1.4):** `In-Reply-To`/`References` deterministik (effort rendah,
  dampak langsung ke balasan owner) lalu incremental sync `history.list` untuk
  menekan kuota poll.
- **Sebelum Feb 2027:** tinjau ulang kebijakan MCP/`gwscli` dan siapkan catatan
  kompatibilitas di `docs/GMAIL-API.md`.

## Catatan proses

- Riset dilakukan dengan `web_search`/`web_fetch` ke dokumentasi resmi Google dan
  sumber industri; klaim angka kuota diambil dari tabel resmi, bukan estimasi.
- Perbarui file ini di tempat (tanpa salinan `-v2`) setiap 3–4 turn; jaga tetap
  ringan (< ~100 baris) agar tidak mengganggu pekerjaan inti.
