# Uji ketahanan Niura Gmail (30 Des 2026)

`ops/resilience_test.py` menjalankan lima skenario chaos terkendali di home
sementara (transport `mock`/`none`, port terpisah, tidak menyentuh produksi).
Hasil pada v1.1.0: **PASS** semua (skenario E ditambahkan v1.61.0).

```bash
python3 ops/resilience_test.py          # cetak ringkas
python3 ops/resilience_test.py --json   # JSON lengkap
```

## Skenario & hasil

| Skenario | Langkah | Hasil v1.1.0 |
| --- | --- | --- |
| A — `kill -9` saat antrean berisi | 15 event masuk (transport `none`, antrean 15), `SIGKILL` daemon, restart dengan transport `mock` | **PASS** — 15/15 terkirim setelah restart, 0 event hilang, spool 0 file |
| B — batas spool + restart | `NIURA_MAX_SPOOL_FILES=2`, transport `none`: event 1–2 `202`, event ke-3 `429 spool_full`; restart → tetap `429`; transport `mock` → antrean habis | **PASS** — kode `[202, 202, 429]`, alert `spool_high` + `transport_unconfigured`, spool 0 file setelah drain |
| C — rotasi audit log | `NIURA_AUDIT_MAX_BYTES=1024`, 12 event | **PASS** — `audit.log`, `.1`, `.2`, `.3` semua mode `0600` |
| D — kuota habis + restart | `NIURA_DAILY_LIMIT=1`, 3 event → 1 email terkirim (batching/digest bisa membawa 1–2 event), sisanya deferred; restart | **PASS** — kuota email terpakai ≤ 1, total 3 event utuh, status antrean identik sebelum/sesudah restart |
| E — spool terenkripsi + tamper (v1.61.0) | `NIURA_SPOOL_KEY_FILE` 0600, transport `none`: 3 event → 3 file `.enc` ciphertext tanpa marker; 1 file di-tamper 1 byte; restart transport `mock` | **PASS** — 1 event `failed` `last_error=spool_decrypt_failed` + file di-shred, 2 event terkirim, spool 0 file, audit bebas plaintext |

Bukti tamper yang sama juga dijalankan dari arsip rilis sejak v1.64.0:
`ops/release_smoke.py` check `linux_encrypted_spool_tamper_e2e` pada daemon
hasil ekstraksi (2 event `.enc` → tamper 1 byte → 1 `failed`
`spool_decrypt_failed` + shred, 1 `sent`, spool kosong, audit bersih).

## Pelajaran operasional

- Event yang sudah di-`deferred` (mis. karena kuota/transport error) disimpan di
  SQLite + spool dan **selamat dari restart**; `next_attempt_at` tetap dihormati
  (backoff), jadi setelah restart event akan dicoba lagi saat jatuh tempo.
- Batas spool menolak event baru dengan `429 spool_full` tanpa merusak antrean
  yang ada; setelah transport pulih, antrean kembali normal.
- `audit.log` dirotasi dengan aman (file lama `.1..n`, mode `0600`).
- Uji ini tidak menyentuh layanan systemd produksi; watchdog systemd/healthcheck
  (`niura-healthcheck.py`, restart setelah 2 kegagalan berturut-turut) tetap
  melindungi daemon di instabox.

## Verifikasi ulang v1.7.0 (2026-12-30)

- `python3 ops/resilience_test.py` → **PASS**: A kill -9 mid-queue (15 queued → 15 sent setelah restart, spool 0), B spool limit + restart (202,202,429 → 429 setelah restart, alert `spool_high`, spool 0 setelah drain), C rotasi audit (audit.log + .1–.3 semua 0600), D quota deferred lintas restart (1 sent, 2 deferred tetap).
- `python3 ops/load_test.py --events 300 --burst 50 --port 8798` → burst 50 event 1,51 dtk (33,1 enqueue/s; p50 397 ms, p95 720 ms, max 894 ms; semua HTTP 202), antrean 300 sent / 0 failed / 0 deferred, spool 0, RSS ~41 MB, **ZDR pass=true** (marker tidak ada di audit/DB/daemon log).
- `bash ops/audit-zdr.sh` → **PASS** semua pemeriksaan (mode 0700/0600 dir, token, client_secret, gmail-access, router.env, spool; secret scan repo/log/journal bersih; skema SQLite metadata saja; spool tersisa 0).

## Validasi akhir bulan 2026-12-31 (v1.10.0)

- `ops/resilience_test.py` → PASS semua skenario (A 15/15 sent spool 0; B 429 + restart + spool 0; C audit `.1`–`.3` 0600; D 1 sent/2 deferred lintas restart).
- `ops/load_test.py --events 300 --burst 50` → 300 sent, 0 failed, 0 deferred, spool 0, ZDR pass, burst 50 dalam 1,615 dtk (31,0 enq/s, p95 883 ms, HTTP 202 semua).
- `ops/audit-zdr.sh` → PASS; SLA uptime 100% non-maintenance (raw 99,98398%, 17 dtk maintenance lama, watchdog 0).


## Verifikasi pasca-deadline 2026-12-31 (produksi v1.18.0, rilis v1.19.0)

- `ops/resilience_test.py` PASS: kill -9 mid-queue 15/15 sent spool 0; spool limit 202,202,429 → 429 setelah restart + alert `spool_high` + spool 0; rotasi audit 0600 (4 file); quota deferred lintas restart.
- `ops/load_test.py --events 300 --burst 50` PASS: 300 sent / 0 failed / 0 deferred, spool 0, ZDR pass, burst 50 dalam 1,607 dtk (31,1 enq/s), p95 988,3 ms, semua HTTP 202.
- `ops/audit-zdr.sh` PASS; `ops/oauth_e2e.py --check` ok (daemon v1.18.0, `gmail_api`); uptime SLA non-maintenance 100%, raw 99,99003%, watchdog 0, probes_ok 2890.
