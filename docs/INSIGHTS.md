# Niura Gmail — INSIGHTS (ringan, berkala)

Catatan riset ringan: kebutuhan nyata developer/konsumen + tren yang bisa diverifikasi, lalu implikasinya untuk roadmap Niura Gmail. Diperbarui berkala; setiap klaim menyertakan sumber dan tanggal akses.

_Terakhir diperbarui: 2026-12-31 (UTC)._

## 1. Dua lapis limit Gmail yang sering tertukar

- **Limit mailbox (harian)**: akun Gmail consumer dibatasi ~500 email terkirim/hari atau 500 penerima per email; batas ini dipakai bersama oleh web, SMTP, dan Gmail API. Workspace punya angka lebih tinggi (mis. 2.000/hari untuk SMTP) dan limit rolling 24 jam. Lewat batas → `429 Too many requests` (bisa beberapa jam). Sumber: Gmail Help "Limits for sending & getting mail" (support.google.com/mail/answer/22839), ringkasan limit SMTP/API 2026.
- **Limit kuota API (per menit)**: `users.messages.send` dan `drafts.send` = 100 unit; `messages.get` = 20 unit (60 untuk format penuh); `messages.list` = 5; batas per user per project 6.000 unit/menit (project 1.200.000 unit/menit). Lewat kuota → `403 User rate limit exceeded` + exponential backoff. Sumber: Google for Developers Gmail API usage limits (diperbarui Des 2026), dirangkum sendinglimits.com/gmail-api dan swarmhit.com/blog/gmail-sending-limits.
- **Implikasi untuk Niura**: dua kelas error ini harus dibedakan — `429` = kuota harian mailbox (defer ke reset 08:00 UTC, jangan buang attempt), `403` = rate limit per menit (backoff eksponensial pendek lalu lanjut). Niura sudah memetakan `quota` vs retryable dan melaporkan penghitung `provider_errors` (`rate_limit_403`, `quota_exceeded`) di `/v1/status` + panel; profil limit Workspace tersedia via `NIURA_QUOTA_PROFILE=workspace` (default 2.000/hari, `NIURA_DAILY_LIMIT` eksplisit menang) dan dilaporkan di `/v1/info` `limits.quota_profile` + `/v1/uptime`.

## 2. Email sebagai kanal approval agent (human-in-the-loop)

- Pola yang makin umum: agent/automation mengirim "kartu keputusan" (laporan + opsi bernomor + rekomendasi) lewat email, manusia membalas singkat (`Pilihan: N` / `Isi sendiri: ...`), lalu balasan diparse dan diteruskan ke router automation. Niura sudah mengimplementasikan siklus ini end-to-end: kartu HTML + opsi, label `Niura/Request`, thread Gmail native, poller inbound (`Pilihan: N`, `Kartu: <id>`, `Tambahan opsional:`), dan webhook router.
- **Kebutuhan yang terlihat dari pemakaian nyata** (operasi harian 9 thread, ~100–120 turn/hari): (a) throttling per pengirim agar kotak masuk owner tidak banjir — `owner-mail.py` memakai 1 email/2 jam per sender + guard 85/hari; (b) digest saat antrean melebihi sisa kuota; (c) idempotensi (`dedupe_key`) karena retry automation; (d) pemisahan tegas antara metadata antrean dan konten (ZDR).
- **Implikasi**: pertahankan format balasan sederhana (1 baris) karena itu yang benar-benar dibalas manusia; parsimoni `Pilihan: N` yang tahan kutipan balasan email (`>`) sudah ditangani inbound parser; berikutnya pertimbangkan dukungan balasan berupa tombol/URL sekali-klik untuk klien yang memblokir balasan teks. Contoh integrasi agent framework + alur kartu ada di `docs/APP.md` dan `docs/API.md`.

## 3. Privasi & kepatuhan: ZDR sebagai pembeda

- Untuk gateway email yang dioperasikan sendiri, pengguna peduli pada: (a) tidak ada konten tersimpan setelah kirim; (b) audit hanya metadata; (c) kredensial tidak pernah muncul di log/DB/API.
- Niura: spool `0600` di-shred (zero-fill + fsync + unlink) setelah kirim/gagal, `audit.log` whitelist field metadata, SQLite tanpa kolom konten, orphan spool sweep ber-TTL (v1.3.0), `audit-zdr.sh` memeriksa semuanya.
- **Celah yang tersisa** (dari roadmap v2.0): enkripsi spool at-rest opsional dengan kunci operator — **selesai v1.57.0** (`NIURA_SPOOL_KEY_FILE`, AES-256-CTR + HMAC-SHA256 encrypt-then-MAC, nonce deterministik, `.enc`, tamper → `spool_decrypt_failed` + shred, `doctor spool_encryption`, metrik `niura_spool_encrypted`); retensi audit berbasis waktu sudah tersedia via `NIURA_AUDIT_RETENTION_DAYS` (hanya backup `.N`, default 0 nonaktif) dan didokumentasikan di `docs/OPERATIONS.md` + `docs/ZDR.md`; audit berkala (`ops/audit-zdr.sh`) memeriksa mode file (termasuk `spool.key`), secret scan repo/log/journal, dan skema SQLite metadata saja — hasil terbaru di `docs/audit-zdr.md`.

## 4. Distribusi & adopsi komunitas

- Repo publik Apache-2.0 tanpa dependensi (Python stdlib + SQLite) adalah keunggulan adopsi: cukup `git clone` atau satu berkas Docker. v1.3.0 menambahkan `Dockerfile` (non-root + healthcheck), `docker-compose.yml` (read-only rootfs, `cap_drop: ALL`, `no-new-privileges`, 256 MB), `examples/prometheus-scrape.yml`, `examples/grafana-dashboard.json`, dan `packaging/windows/install-task.ps1`.
- **Implikasi**: image GHCR (`ghcr.io/tonhabits/niura-gmail:<version>` + `:latest`) dan `install.sh` satu baris sudah terbit sejak v1.8.0; langkah adopsi berikutnya yang murah — formula Homebrew dan attestation provenance. Untuk operator: `niura-gmail doctor --json` + `GET /v1/uptime` memudahkan cek cepat transport/kuota/inbound di dashboard.

## 5. Determinisme & rantai pasok

- Build reproducible (`SOURCE_DATE_EPOCH`, artefak Linux/Windows byte-identik, ID/MIME deterministik) memudahkan audit rilis komunitas: siapa pun bisa membangun ulang dari tag yang sama dan membandingkan sha256.
- **Implikasi**: pertahankan `ops/determinism_test.py` dan `ops/verify_release.py` di CI setiap PR (sudah ada di `.github/workflows/ops-checks.yml`); tambahkan attestation/provenance (mis. `actions/attest-build-provenance`) saat rilis berikutnya bila diinginkan.

## Prioritas berbasis bukti (ringan)

| Prioritas | Item | Alasan |
| --- | --- | --- |
| Selesai | Penghitung `provider_errors` + profil Workspace (`NIURA_QUOTA_PROFILE`) + `/v1/uptime` | Dua lapis limit Gmail berbeda penanganannya (§1) |
| Selesai (v1.57.0) | Opsi enkripsi spool at-rest dengan kunci operator (`NIURA_SPOOL_KEY_FILE`, AES-256-CTR + HMAC-SHA256) | Celah ZDR yang tersisa (§3) |
| Selesai | Image GHCR + `install.sh` Linux + audit ZDR berkala | Menurunkan friksi adopsi (§4) |
| P2 | Formula Homebrew + provenance/attestation rilis | Melanjutkan determinisme ke rantai pasok (§5) |

## Sumber

- Gmail Help — Limits for sending & getting mail: https://support.google.com/mail/answer/22839?hl=en (akses 2026-12-30)
- Gmail API usage limits (Google for Developers, per Des 2026) — dirangkum di https://sendinglimits.com/gmail-api/ dan https://www.swarmhit.com/blog/gmail-sending-limits (akses 2026-12-30)
- Gmail sending limits per day: SMTP and API — https://minket.com/guides/gmail-sending-limits (2026-12-12, akses 2026-12-30)
- Dokumen internal repo: `docs/ROADMAP.md`, `docs/ZDR.md`, `docs/UPTIME.md`, `docs/DETERMINISM.md`, `CHANGELOG.md`.

## 6. Gmail API & MCP 2026 (tambahan builder, 2026-12-30)

- **Biaya unit per format**: `messages.get` = 20 unit (metadata/minimal) vs 60 (full/raw); `threads.get` = 40/120; `drafts.get` = 20/60; `history.list` = 2; `batchModify` = 50; `watch` = 100. Poller inbound saat ini memakai `messages.list` + `messages.get` full untuk tiap unread (20 unread ≈ 1.205 unit/menit, ~20% batas 6.000/menit/user). Kandidat optimasi: `history.list` + `format=metadata` dulu untuk kandidat balasan. Sumber: Google for Developers "Gmail API and MCP server quotas".
- **Gmail MCP server GA (24 Nov 2026)** dan 7 tool baru GA (26 Nov 2026): `create_filter`, `forward`, `list_filters`, `reply`, `send_message`, `update_draft`, `update_label`; 1 Des 2026 `RAW` messageFormat dibatasi untuk pesan berattachment (pakai `PLAIN_TEXT`/`FULL_CONTENT`). Tier Standard gratis (MCP 5.000 request/hari/project), Scaled Tier berbayar mulai 1 Apr 2027.
- **Kebijakan agen AI (mulai 1 Feb 2027)**: external AI agent yang mengambil data Workspace wajib lewat Workspace MCP server atau `gwscli`; pemanggil REST langsung dibatasi kuota Standard Tier. Niura memakai OAuth client sendiri (self-hosted/internal) — catat kompatibilitas ini di `docs/GMAIL-API.md` sebelum Feb 2027.
- **Threading**: MIME keluar Niura belum mengisi `In-Reply-To`/`References`; Gmail tetap mengelompokkan lewat `threadId`, tetapi klien lain dan balasan owner lebih andal bila header itu terisi (kandidat v1.4, effort rendah, perlu simpan root Message-ID di `outbound_refs`).
- **Filter native**: `create_filter`/`list_filters` bisa menggantikan pemindaian inbox untuk aturan label/arsip, tetapi butuh scope tambahan di luar `gmail.modify` (harus opt-in saat onboarding OAuth).

| Prioritas tambahan | Item | Alasan |
| --- | --- | --- |
| P1 | `In-Reply-To`/`References` deterministik saat `thread_id` ada | Threading & parsing balasan lebih andal (effort rendah) |
| P2 | Incremental sync `history.list` + `format=metadata` sebelum `get` full | Menekan kuota poll & latensi |
| P3 | Catatan kompatibilitas MCP/`gwscli` + jembatan opsional | Kebijakan Workspace AI berlaku 1 Feb 2027 |

Sumber tambahan:
- Gmail API release notes: https://developers.google.com/workspace/gmail/release-notes (akses 2026-12-30)
- Gmail API and MCP server quotas: https://developers.google.com/workspace/gmail/api/guides/quotas (akses 2026-12-30)

## 7. Catatan lapangan operasi 30 Des 2026 (terukur di produksi, 09:10 UTC)

Data nyata dari operasi self-hosted Niura Gmail di satu mesin (9–10 thread agent, ~100–120 turn/hari):

- **Jejak sumber daya kecil**: daemon v1.3.3 RSS ~35 MB, 4 file descriptor, `queue.db` ~52 KB, `audit.log` ~8 KB, spool 0 file setelah kirim; app 3,7 MB. Cocok untuk VPS kecil/edge.
- **Kirim nyata via Gmail API**: 5 email terkirim (3 request + 2 summary) + 1 balasan owner diparse dan diteruskan ke router webhook (HTTP 202) dalam ~3 jam; kuota hari `2026-12-29` terpakai 5/480 lalu reset 0/480 pada 08:00 UTC — reset kuota harian bekerja sesuai jadwal.
- **Biaya poller inbound**: query `is:unread -label:Niura/Sent` mengembalikan 20 pesan unread di kotak masuk owner pada tiap poll 60 dtk; dengan `messages.list` (5 unit) + 20× `messages.get` full (60 unit) ≈ **1.205 unit/menit** ≈ 20% batas 6.000 unit/menit/user. Ini menguatkan prioritas P2 di §6: `history.list` + `format=metadata` untuk kandidat balasan sebelum `get` penuh, dan/atau memperpanjang `NIURA_POLL_SECONDS` saat sepi.
- **Uptime dengan akuntansi maintenance**: 7 restart rilis dalam 9 jam (OAuth, 6× deploy v1.2.1→v1.3.3) semuanya lewat `ops/deploy.sh` maintenance-aware; probe healthcheck per menit tidak pernah gagal di jendela restart → SLA non-maintenance 100,00000%, raw 99,95% (17 dtk raw downtime hanya dari redeploy manual v1.2.0 sebelum flag dipakai, tercatat sebagai maintenance window retroaktif). Pola ini layak ditiru aplikasi self-hosted lain: flag maintenance + dua angka uptime.
- **ZDR di lapangan**: marker konten uji tidak pernah muncul di `audit.log`, `queue.db`, journal, atau spool setelah kirim; orphan spool sweep ber-TTL (v1.3.0) membersihkan file yatim pada tick pertama saat diuji; audit `inbound` hanya metadata (`event_id`, `status`, `http_status`, `transport`).
- **Tekanan disk bukan dari Niura**: pemakaian Niura <100 MB total; tekanan `/data` (sempat 984 MiB free) berasal dari cache build Rust bersama (`/data/cargo-target` ~6,8 GB) dan worktree build aktif — pelajaran: gateway email sebaiknya dipisah dari volume build atau memakai kuota disk sendiri.
- **Balasan owner**: satu balasan `Pilihan: 1` cukup untuk menggerakkan siklus penuh (parse → resolve `event_id` via `outbound_refs` → webhook router → mark read → audit). Menandai pesan read hanya setelah webhook 2xx terbukti penting: saat router gagal (500), pesan tetap unread untuk retry berikutnya.

## 7. Update implementasi (v1.4.0–v1.6.0, 2026-12-30)

- **v1.4.0**: `In-Reply-To`/`References` deterministik untuk follow-up `thread_id` sudah terbit dan terbukti live di Gmail (outbound_refs `rfc_message_id`/`references_header`); poll metadata-first (20 unit) + filter kandidat menurunkan biaya poll dari ~1.205 ke ~640 unit untuk 20 unread.
- **v1.5.0**: incremental sync `history.list` (`messageAdded`, 2 unit) dengan state `historyId` di SQLite sudah live; balasan owner nyata tertangkap via history → router 202.
- **v1.6.0**: klasifikasi `403` rate-limit (retryable backoff) vs `429` mailbox quota (defer reset) + metrik `niura_provider_errors_total`; retensi audit berbasis waktu `NIURA_AUDIT_RETENTION_DAYS`.
- **Sisa peluang**: profil limit Workspace di `/v1/info`, enkripsi spool at-rest (butuh kunci operator; stdlib belum punya AEAD — pertimbangkan dependensi opsional atau `openssl` eksternal), publikasi GHCR/Homebrew, multi-akun.

## 8. Desktop app & visual documentation (tambahan builder, 2027-01-02)

- **Standar desktop Linux**: entri aplikasi mengikuti freedesktop Desktop Entry Specification — `Type=Application`, `Exec=`, `Icon=`, `Terminal=false`, `StartupWMClass` agar window manager mencocokkan jendela dengan entri; ikon dipasang di tema hicolor (`~/.local/share/icons/hicolor/<size>/apps/niura-gmail.png|svg`) dan entri di `~/.local/share/applications/niura-gmail.desktop`. Sumber: freedesktop Desktop Entry Specification (specifications.freedesktop.org/desktop-entry-spec/latest) dan Icon Theme Specification (specifications.freedesktop.org/icon-theme-spec/latest), akses 2027-01-02.
- **Jendela native tanpa dependensi pip**: WebKitGTK 4.1 lewat PyGObject (`gi.repository.WebKit2`) memberi WebView native di GTK3 dengan Python sistem; jika GTK/WebKit2 tidak terpasang, fallback ke mode aplikasi browser (`msedge --app=URL --window-size=1280,900` di Windows; `xdg-open` di Linux) dan tetap menulis log + dialog error. Ini menjaga janji "Python stdlib" untuk inti daemon/CLI tanpa memaksa pengguna memasang Electron/Chromium. Sumber: WebKitGTK (webkitgtk.org), akses 2027-01-02.
- **Windows tanpa konsol**: dokumen Python Windows menyediakan `pythonw.exe` untuk menjalankan skrip `.pyw` tanpa jendela konsol; double-click `niura-gmail-app.pyw` memakai asosiasi `.pyw` → `pythonw`. Fallback Edge `--app=` memberi jendela tanpa address bar bila WebView2 tidak dipakai. Sumber: Python docs "Using Python on Windows" (docs.python.org/3/using/windows.html), akses 2027-01-02.
- **Kualitas pengalaman yang dirasakan user** (arahan owner 15:38 UTC): dobel-klik harus langsung membuka produk, bukan terminal; kegagalan harus terlihat (log `$NIURA_HOME/logs/desktop.log` + dialog), bukan crash senyap; ikon harus konsisten di app, favicon/panel, README, dan arsip rilis. Panel tetap read-only + auto-refresh 10 dtk + export JSON; desktop app menyuntik token API lokal dari config agar operator tidak perlu menyalin token.
- **Dokumentasi visual README**: README menampilkan ikon, GIF pipeline (`demo.gif` 298 KB ≤5 MB), diagram animasi SVG (`flow.svg`), screenshot terminal live (`status-terminal.png`), screenshot panel (`panel.png`), dan klip WebM pendek (`demo.webm` 18 KB) — semua di `docs/assets/` dan ikut ter-embed di arsip Linux + Windows sehingga bisa diverifikasi dari rilis, bukan hanya dari repo.
- **Implikasi berikutnya**: (a) guided `niura-gmail quickstart` satu perintah (Q13) untuk menutup onboarding <5 menit — **selesai v1.54.0** (cek Python/home, start daemon, panel URL + sample card siap kirim, `--json`/`--no-start`); (b) panel alert banners dengan perintah copy-ready — **selesai v1.55.0** (banner severity + hint + Copy); (c) desktop header bar native — **selesai v1.56.0** (Reload, Copy URL, Logs dialog, Restart daemon dengan konfirmasi + versi/transport di subtitle); (d) smoke GUI desktop sudah masuk CI `desktop-smoke` + release smoke `--require-desktop-gui` agar regresi desktop tertangkap sebelum rilis.

## 9. ZDR operator experience (v1.61.0–v1.62.0, 2027-01-02)

- **Riset praktik enkripsi at-rest**: panduan operasional umum (mis. dokumentasi enkripsi disk/secret store) menekankan tiga hal yang mudah terlewat saat rollout: kunci dibuat dengan sumber acak kriptografis, permission ketat sejak file dibuat (bukan setelahnya), dan langkah verifikasi pasca-aktivasi yang eksplisit. Karena itu v1.62.0 menambahkan `niura-gmail spool-key init` yang membuat file dengan `O_CREAT|O_EXCL` mode `0600` + `fsync`, memvalidasi kunci dengan loader yang sama (`spool_crypto.load_key`), menolak menimpa kunci lama, dan mencetak `NIURA_SPOOL_KEY_FILE=...` + perintah `restart --wait` / `doctor --brief`.
- **Bukti lebih kuat dari unit test**: v1.61.0 memindahkan bukti ZDR P1 ke arsip rilis (`release_smoke.py linux_encrypted_spool_e2e`) dan chaos test (`resilience_test.py E_encrypted_spool_tamper`), sehingga operator melihat enkripsi + tamper → shred terbukti pada artefak yang benar-benar diunduh, bukan hanya di repo.
- **Status tanpa bocor (v1.65.0)**: `niura-gmail spool-key status [--json]` memeriksa file kunci (path, mode, ukuran, validitas `load_key`) dan status `spool_encrypted` daemon/direct tanpa pernah mencetak kunci; `invalid` (file hilang/rusak) exit 1, `configured_not_active` mengingatkan restart. Pola "inspect, never print secret" ini penting untuk tooling operator agar diagnosa bisa dibagikan tanpa membocorkan kunci.
- **Sisa peluang**: rotasi kunci multi-key envelope, tampilan first-run checklist di panel.
