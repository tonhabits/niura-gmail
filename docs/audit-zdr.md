# Laporan audit ZDR & keamanan — Niura Gmail v1.0.0

Tanggal audit: **2026-12-30 00:26 UTC** · Host: instabox-tesoci (`/data/home`) ·
Auditor: NCR-2 `niura-gmail-ops(1)` · Repo: `tonhabits/niura-gmail` @ `f496a80` (v1.0.0)

## Ringkasan

**PASS** — tidak ada konten email yang tersisa di disk/log setelah event terkirim; tidak
ada secret nyata di repo, log, maupun journal; permission file benar; database hanya
menyimpan metadata.

## Bukti 1 — Audit ZDR bermarker (3 skenario, 4.500 event)

Penanda unik `ZDR-PROBE-<6 byte acak>` ditulis ke `text` setiap event (1.500 event per
skenario: consumer 480/hari default, consumer + `force-batch`, Workspace 2.000/hari).
Setelah pengiriman (`status=sent`), diperiksa:

| Cek | Hasil |
| --- | --- |
| Marker di `audit.log` | tidak ada (false) |
| Marker di `queue.db` / `-wal` / `-shm` | tidak ada (false) |
| Marker di log stderr daemon | tidak ada (false) |
| File spool setelah drain (semua event `sent`) | 0 file |
| Kolom tabel `events` | 16 kolom metadata: `id, dedupe_key, kind, priority, status, payload_sha256, payload_size, spool_name, created_at, updated_at, attempts, next_attempt_at, sent_at, transport, last_error, batch_id` — **tidak ada kolom konten** |

Pada skenario consumer tanpa paksa batch, 616 event berstatus `deferred` (menunggu jendela
kuota) masih memiliki file spool — ini benar: konten hanya dipertahankan selama belum
terkirim, lalu di-shred (zero-fill + `fsync` + `unlink`) pada saat `sent` atau `failed
permanen`.

Verifikasi kode: `niura_gmail/spool.py` (`write` 0600, `shred` overwrite → fsync →
unlink), `niura_gmail/service.py` `_deliver` (panggil `shred` setelah `audit.log("sent")`
lalu `spool_name=None`), `niura_gmail/audit.py` (`ALLOWED_FIELDS` whitelist metadata).

Test suite: **112 test lulus** (`python3 -m unittest discover -s tests`), termasuk
`tests/test_spool_audit.py` (shred menimpa byte sebelum unlink; audit menolak field
konten; secret tidak muncul di repr/env).

## Bukti 2 — Audit keamanan state produksi (`ops/audit-zdr.sh`)

```
PASS  dir ~/.capy/niura 0700 — mode=700
PASS  spool dir 0700 — mode=700
PASS  file spool 0600 — semua 0600
INFO  file spool tersisa: 0
PASS  secret scan repo — tidak ada token/client_secret nyata
PASS  kredensial tidak ter-track git — bersih
PASS  secret scan log — tidak ada token di log
PASS  secret scan journal niura-gmaild — tidak ada token di journal
PASS  skema SQLite queue.db tanpa kolom konten mentah — metadata saja
== hasil: PASS ==
```

- File di `~/.capy/niura/`: `audit.log` (0600, 0 byte saat audit), `queue.db` (0600),
  `spool/` (0700, kosong), `webapp_token` (0600, token Apps Script — tidak pernah di
  repo/log), `app/` (deploy clone v1.0.0).
- `events` di `queue.db` produksi: 0 baris (belum ada pengiriman produksi; menunggu OAuth).
- Pola secret yang dipindai: `GOCSPX-…`, `ya29.…`, refresh token Google (`1//0…`),
  `refresh_token = …`; hasil: nol temuan di repo, `~/.capy/autoloop/niura-uptime.log`,
  `owner-mail.log`, dan `journalctl --user -u niura-gmaild`.

## Bukti 3 — Isolasi & hardening (systemd user)

`niura-gmaild.service` (active, v1.0.0, PID di `127.0.0.1:8790`):
`NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectControlGroups=yes`,
`ProtectKernelTunables/Modules/Logs=yes`, `RestrictNamespaces/Realtime/SUIDSGID=yes`,
`LockPersonality=yes`, `PrivateTmp=yes`, `UMask=0077`, `MemoryMax=256M`,
`MemoryHigh=192M`, `TasksMax=64`, `ReadWritePaths=%h/.capy/niura` (hanya home Niura yang
bisa ditulis). Memori terukur 15–46 MB. Bind loopback `127.0.0.1:8790`.

Kredensial OAuth diarahkan ke `~/.capy/niura/token.json` lewat
`Environment=NIURA_OAUTH_TOKEN=%h/.capy/niura/token.json` pada unit (konsisten dengan
aturan "kredensial hanya di `~/.capy/niura/` (0600)").

## Catatan & batas kejujuran

- Audit marker dilakukan dengan transport `mock` (jalur kode ZDR sama: spool → deliver →
  shred). Pengiriman email nyata via Gmail API belum dijalankan karena token OAuth
  owner belum ada di perangkat; setelah OAuth aktif, audit marker ulang:
  `ops/audit-zdr.sh --marker "ZDR-PROBE-…"` + `journalctl`.
- `spool.shred` menulis nol (zero-fill), bukan byte acak — dokumentasi ZDR menyebut
  "zero-fill" (bukan "acak"); pada SSD dengan wear-leveling ini mitigasi, bukan jaminan
  forensik fisik. Enkripsi disk/LUKS direkomendasikan bila perlu jaminan fisik.
- Kelemahan yang diakui: bila proses crash tepat setelah `POST /v1/send` sebelum
  `sent`, file spool tetap ada sampai ditangani; antrean `deferred` menyimpan payload
  sampai terkirim (memang diperlukan untuk replay).
- Salinan email di akun Gmail/Google pemilik tetap ada sesuai kebijakan Google (di luar
  kendali Niura).

## Rekomendasi lanjut

1. Setelah owner menyelesaikan OAuth: jalankan audit marker ulang dengan pengiriman
   nyata (1 email) dan perbarui tabel bukti ini.
2. Pertimbangkan pembersih spool TTL (mis. file > 24 jam milik event `failed`/`deferred`
   yang kedaluwarsa) bila antrean pernah menumpuk lama.
3. Tambahkan `LimitCore=0` di unit systemd untuk mencegah core dump memuat konten.

## Re-audit v1.2.0 (30 Des 2026 01:26 UTC)

- **Kode:** `main` = v1.2.0 (`6ba981b` + PR ops #12–#15); **163 unit test lulus** (termasuk `tests/test_determinism.py`, `tests/test_app.py`, `tests/test_gmail_extras.py`).
- **ZDR deterministik:** ID event/batch diturunkan dari hash konten (bukan `uuid4`), Message-ID dari hash konten, audit timestamp mengikuti clock yang diinjeksi; `ops/determinism_test.py --build --run --events 30` **PASS** (dua run identik: email HTML, baris DB, audit.log byte-identik; spool 0 file setelah kirim).
- **ZDR smoke v1.2.0:** `ops/load_test.py --events 100 --burst 50 --force-batch` (transport mock, home sementara) → marker `ZDR-PROBE-*` tidak ada di audit.log/DB/log daemon, spool 0 file; RSS 34 MB.
- **Audit produksi `ops/audit-zdr.sh`:** PASS — `~/.capy/niura` 0700; `router.env` 0600; spool 0700/0600 kosong; tidak ada secret nyata di repo/log/journal; skema SQLite metadata-only (16 kolom).
- **Hardening baru v1.1.0+:** batas spool (`NIURA_MAX_SPOOL_FILES=5000`, `NIURA_MAX_SPOOL_BYTES=128 MiB`, HTTP `429 spool_full`), rotasi `audit.log` (`.1..3` 0600), `LimitCORE=0`, `NIURA_OAUTH_TOKEN=~/.capy/niura/token.json`, `EnvironmentFile=-~/.capy/niura/router.env`.
- **Ketahanan:** `ops/resilience_test.py` PASS (kill -9 saat antrean 15 event → 15/15 terkirim; 429 spool + restart; rotasi audit; deferred lintas restart).
- **Belum teruji dengan email nyata:** pengiriman Gmail API nyata menunggu token OAuth owner; setelah token masuk jalankan `ops/oauth_e2e.py --check --send` (marker unik + cek label + cek ZDR).

## Uji kirim nyata OAuth Gmail API (30 Des 2026 01:32 UTC)

Token OAuth owner masuk ke `~/.capy/niura/token.json` (0600, `client_secret.json` 0600);
daemon v1.2.0 otomatis memakai transport `gmail_api`.

- `ops/oauth_e2e.py --check`: **PASS** — akun `opensukini16575@gmail.com`, scope
  `gmail.modify` + `gmail.send`, token mode 600, daemon `transport=gmail_api`.
- `ops/oauth_e2e.py --send`: **PASS** — event `evt_f491a4f3ffa632d5` (`dedupe_key`
  oauth-e2e, marker `OAUTH-E2E-B905103D`) → `status=sent`, `transport=gmail_api`,
  flush `sent_emails=1, failed=0, deferred=0` (4,3 dtk total).
- **Gmail:** pesan ditemukan di akun owner (`id=1a2c4941fa026112`) dengan label
  `Niura/Summary` (Label_1), `INBOX`, `UNREAD`, `SENT` — label native Gmail bekerja.
- **ZDR nyata:** marker `OAUTH-E2E-B905103D` **tidak ada** di `audit.log`, `queue.db`
  (termasuk WAL/SHM), maupun `spool/`; audit hanya mencatat metadata
  (`enqueue` → `sent` transport `gmail_api` → `shred` reason `sent`, sha256 + size 299).
  Spool 0 file setelah kirim.
- Satu-satunya salinan konten email ada di akun Gmail owner (tujuan pengiriman) —
  sesuai definisi ZDR Niura.

## Re-audit v1.7.0 (2026-12-30)

- `bash ops/audit-zdr.sh` → **PASS** pada produksi v1.6.0/v1.7.0: `~/.capy/niura` 0700, token.json/client_secret.json/gmail-access.json/router.env 0600, spool 0700 file 0600, 0 file spool tersisa, secret scan repo/log/journal bersih, tidak ada kredensial ter-track git, skema `queue.db` metadata saja.
- `python3 ops/resilience_test.py` → **PASS** (kill -9 mid-queue, spool 429 + restart, rotasi audit 0600, quota deferred lintas restart).
- `python3 ops/load_test.py --events 300 --burst 50` → **PASS** (300 sent, 0 failed, spool 0, ZDR marker bersih).
- Retensi audit opsional `NIURA_AUDIT_RETENTION_DAYS` hanya menghapus backup `.N` lama, bukan `audit.log` aktif (default 0 = nonaktif); `audit-zdr.sh` tetap memeriksa mode 0600 seluruh backup.

## Validasi akhir bulan 2026-12-31 (v1.10.0, produksi v1.9.0)

Checklist lengkap dijalankan ulang pada 31 Des 2026 05:40–05:42 UTC terhadap kode v1.9.0 (produksi) sebelum rilis v1.10.0:

- Unit test: `python3 -m unittest discover -s tests` → **199 OK** (stdlib, hermetik).
- OAuth/transport: `python3 ops/oauth_e2e.py --check` → **ok**, scope `gmail.send` + `gmail.modify`, token valid, `daemon_transport=gmail_api`, `daemon_ok=true`, daemon v1.9.0.
- Resilience: `python3 ops/resilience_test.py` → **PASS** (A kill -9 mid-queue 15/15 sent spool 0; B spool limit 202,202,429 → 429 setelah restart + alert `spool_high` + spool 0; C rotasi audit `.1`–`.3` 0600; D quota deferred lintas restart 1 sent/2 deferred).
- Load/ZDR: `python3 ops/load_test.py --events 300 --burst 50 --port 8798` → burst 50 dalam 1,615 dtk (31,0 enqueue/s; p95 883 ms; semua HTTP 202), antrean **300 sent / 0 failed / 0 deferred**, spool 0, **ZDR pass=true**.
- Audit ZDR produksi: `bash ops/audit-zdr.sh` → **PASS** (dir 0700, token/client_secret/gmail-access/router.env 0600, spool 0700/0600, 0 file spool, secret scan repo/log/journal bersih, tidak ada kredensial ter-track git, skema `queue.db` metadata saja).
- Uptime: `python3 ops/uptime-report.py` → **SLA non-maintenance 100,0%** (`uptime_pct`), raw `uptime_pct_total` 99,98398%, `downtime_seconds` 0, `downtime_seconds_total` 17 dtk (maintenance window v1.2.0), `maintenance_seconds` 25 dtk, `watchdog_restarts` 0, probes_ok 1804 / probes_fail 17 (semua dalam maintenance), probe terakhir 2026-12-31T05:41:00Z.
- Live produksi: `/v1/status` v1.9.0, transport `gmail_api`, queue queued 0 / sent 8 / failed 0 / deferred 0, kuota sisa 477/480, alerts [], `inbound.last_poll` source `history`, checked 1, skipped 1, metadata_fetches 1, full_fetches 0, errors 0.
- Kesimpulan: tidak ada temuan blocking; rilis v1.10.0 membawa dokumentasi bukti validasi ini + smoke arsip unduhan.


## Audit ZDR berkala 2026-12-31 (v1.13.0, produksi v1.12.0)

Audit dijalankan ulang 31 Des 2026 09:54 UTC pada produksi v1.12.0:

- `bash ops/audit-zdr.sh` → **PASS**: `~/.capy/niura` 0700; `token.json`, `client_secret.json`, `gmail-access.json`, `router.env` 0600; spool dir 0700 file 0600; 0 file spool tersisa; secret scan repo/log/journal bersih; tidak ada kredensial ter-track git; skema `queue.db` metadata saja.
- Retensi audit: `NIURA_AUDIT_RETENTION_DAYS` (default 0 = nonaktif) hanya menghapus backup `.N` lama, `audit.log` aktif tidak dihapus; backup tetap 0600.
- Live: `/healthz` up v1.12.0 transport `gmail_api` pending 0 failed 0 kuota 477/480 alerts []; `/v1/uptime` quota profile consumer limit 480 provider_errors 0/0 inbound source history errors 0; `/panel` memuat account profile + inbound poll.
- Kesimpulan: tidak ada temuan; audit berkala + polish dokumentasi komunitas dirilis sebagai v1.13.0.


## Audit ZDR berkala & verifikasi pasca-deadline 2026-12-31 (v1.19.0, produksi v1.18.0)

Dijalankan 31 Des 2026 23:35–23:40 UTC pada produksi v1.18.0:

- `bash ops/audit-zdr.sh` → **PASS** (dir 0700; token/client_secret/gmail-access/router.env 0600; spool 0700/0600 + 0 file; secret scan repo/log/journal bersih; tidak ada kredensial ter-track git; SQLite metadata saja).
- `python3 ops/resilience_test.py` → **PASS**: A kill -9 mid-queue 15/15 sent spool 0; B spool 202,202,429 → 429 restart + alert `spool_high` + spool 0; C rotasi audit `.1`–`.3` 0600; D quota deferred lintas restart (1 sent/2 deferred).
- `python3 ops/load_test.py --events 300 --burst 50 --port 8798` → burst 50 dalam 1,607 dtk (31,1 enq/s, p95 988,3 ms, semua HTTP 202), antrean **300 sent / 0 failed / 0 deferred**, kuota 300/480, spool 0, **ZDR pass=true**.
- `python3 ops/oauth_e2e.py --check` → ok, `daemon_ok=true`, `daemon_version=1.18.0`, transport `gmail_api`.
- Uptime: `uptime_pct` 100,0%, `uptime_pct_total` 99,99003%, downtime non-maintenance 0 dtk, downtime total 17 dtk (maintenance v1.2.0), maintenance 25 dtk, watchdog 0, probes_ok 2890 / probes_fail 17 (semua maintenance), probe terakhir 2026-12-31T23:35:00Z.
- Kesimpulan: tidak ada temuan blocking; bukti dicatat untuk rilis v1.19.0.
