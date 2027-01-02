# Roadmap

Niura Gmail is built in small, testable increments. Dates are targets, not promises; every release ships Linux + Windows archives with SHA-256 checksums.

## Shipped

### v1.53.0 — app desktop sejati + ikon + dokumentasi visual + QUALITY (2027-01-02)

- Produk utama (pengalaman user): `niura-gmail-desktop` jendela native GTK3/WebKit2 tanpa konsol, auto-start daemon, token lokal tersuntik, log `$NIURA_HOME/logs/desktop.log`, dialog error; `niura-gmail-app.pyw` untuk Windows (pythonw); fallback app-style browser.
- Ikon terintegrasi: route `/favicon.ico|/favicon.svg|/favicon.png|/assets/icon-*`, logo panel, ikon jendela GTK, `.desktop` `Exec=niura-gmail-desktop` + `Icon=niura-gmail`, `install.sh` pasang ikon hicolor + entri aplikasi + wrapper desktop.
- README visual: `docs/assets/flow.svg`, `status-terminal.png`, `panel.png`, `demo.gif`, `demo.webm`, ikon; `docs/QUALITY.md` Q10/Q11/Q12 PASS; `docs/INSIGHTS.md` catatan domain desktop.
- Verifikasi: `ops/desktop_smoke.py` di CI + release smoke (`--require-desktop-gui`), arsip Linux/Windows memuat ikon/desktop/QUALITY/semua aset visual.

### v1.54.0 — guided quickstart + refresh visual README (2027-01-02)

- Produk utama (onboarding Q13): `niura-gmail quickstart [--json|--no-start]` cek Python/home, start daemon, cetak panel URL + sample card siap kirim (tidak mengirim otomatis); refactor `_start_daemon()`; 2 tes baru.
- Visual: `panel.png` live v1.53.0 (logo + favicon), `status-terminal.png` v1.53.0, `desktop-app.png` (jendela GTK/WebKit2 nyata) ditampilkan di README Visual tour + diwajibkan di arsip rilis; `docs/QUALITY.md` Q13 PASS + evidence.

### v1.55.0 — panel alert banners copy-ready (2027-01-02)

- Produk utama (panel polish): banner alert penuh-lebar per alert aktif dengan severity, hint tindakan, perintah copy-ready + tombol Copy (clipboard + fallback), semua kode alert dipetakan; tes `test_panel_alert_banners_copy_ready`; `docs/QUALITY.md` item 5 CLOSED.

### v1.56.0 — desktop header bar actions + version subtitle (2027-01-02)

- Produk utama (desktop UX): header bar native dengan Reload, Copy URL, Logs (dialog tail desktop+daemon), Restart (konfirmasi; pid file check; update subtitle + reload), subtitle versi desktop/daemon/transport; helper `_restart_daemon()` dites dengan daemon mock terisolasi; 4 tes baru (total 229); screenshot desktop-app.png diperbarui.

### v1.57.0 — optional at-rest spool encryption (ZDR P1) (2027-01-02)

- Produk utama (ZDR P1): `NIURA_SPOOL_KEY_FILE` opsional; AES-256-CTR + HMAC-SHA256 encrypt-then-MAC pure stdlib (vektor FIPS-197), nonce deterministik, file `.enc`, plaintext `.json` backward-compatible; tamper → event failed `spool_decrypt_failed` + shred.
- Operasional: `doctor spool_encryption`, metrik `niura_spool_encrypted`, `audit-zdr.sh` cek `spool.key`, release smoke wajib `spool_crypto.py`; 8 tes baru (total 237); docs ZDR/OPERATIONS/API/QUALITY/INSIGHTS/README.

### v1.58.0 — desktop Versions dialog (version manager UX) (2027-01-02)

- Produk utama (desktop UX): tombol Versions di header bar → dialog daftar versi terpasang/current + versi daemon + data dir, Switch per versi, Rollback; data aman di `$NIURA_HOME`; helper `_versions_summary`/`_switch_version`/`_rollback_version` + tes data-safety; screenshot header diperbarui.

### v1.59.0 — spool_encrypted visibility everywhere (2027-01-02)

- Produk utama (observabilitas): `spool_encrypted` di `/v1/status`, `/v1/info`, `/v1/uptime`; `encrypted` di `/v1/spool`; `spool_encrypted=false|true` di `status --brief` + `uptime --brief`; badge at-rest encryption di panel ZDR spool card; tes API/CLI/panel + docs.

### v1.86.0 — desktop header pending + draining status (2027-01-03)

- Produk utama (desktop app): subtitle header `_header_subtitle` menambah `· pending N` bila `health.pending > 0` dan `· draining` bila `health.draining` true (dari `/healthz`); baris normal/offline tidak berubah; tes desktop diperluas (total 296); docs APP/USER-GUIDE/QUALITY.

### v1.85.0 — release smoke linux_cli_brief_e2e (2027-01-03)

- Produk utama (bukti rilis end-to-end): check baru `linux_cli_brief_e2e` di `ops/release_smoke.py` — daemon segar dari arsip (mock, tick 1 dtk), tunggu `worker.last_tick_duration_s` non-null, `bin/niura-gmail-ctl --url ... status --brief --fail-on-alert` dan `uptime --brief --fail-on-alert` → rc 0, satu baris memuat `version=1.85.0`, `spool_encrypted=false`, `draining=false`, `alerts=none`, `last_tick_duration_s=0.002`/`0.001`; daemon exit 0 tanpa traceback; total 18 check smoke; docs OPERATIONS/QUALITY.

### v1.84.0 — release smoke linux_cli_drain_e2e (2027-01-03)

- Produk utama (bukti rilis end-to-end): check baru `linux_cli_drain_e2e` di `ops/release_smoke.py` — `bin/niura-gmail-ctl --url ... drain --wait 10 --interval 0.1` terhadap daemon segar dari arsip → rc 0, JSON `{ok:true, draining:true, stopped:true, waited_s:0.104}`, daemon exit 0, log API drain + stopped, tanpa traceback; total 17 check smoke; docs OPERATIONS/QUALITY.

### v1.83.0 — CLI brief drain + tick duration (2027-01-03)

- Produk utama (observabilitas CLI): `status --brief` dan `uptime --brief` menambah `draining=false|true` + `last_tick_duration_s=<x.xxx>` (`-` bila belum ada tick) di akhir baris; tes CLI diperluas (total 296); docs QUALITY/ROADMAP/CHANGELOG.

### v1.82.1 — hotfix flaky drain CLI test (2027-01-03)

- Hotfix: tes `test_cli.HttpCliTests` (`test_drain_trigger_only`, `test_drain_accepts_url_after_subcommand`, `test_drain_timeout_exits_2`) kini menunggu efek callback drain (`wait_calls`) setelah `202` — memperbaiki flake di workflow `Release` v1.82.0 (job `test` gagal, `build-release` ter-skip, tidak ada GitHub Release v1.82.0). Perilaku produk tidak berubah; 296 tes.

### v1.82.0 — release smoke linux_panel_dryrun_e2e (2027-01-02)

- Produk utama (bukti rilis end-to-end): check baru `linux_panel_dryrun_e2e` di `ops/release_smoke.py` — daemon segar dari arsip rilis (`NIURA_DAILY_LIMIT=1` → 1 sent + 1 deferred), `/panel` memuat tombol Dry-run replay/cleanup + `#dryRunOut` + `dryRun`/`dryRunText`, file orphan 21 B ditanam, `POST /v1/replay {dry_run:true}` → `would_replay` event deferred + `replayed: []`, `POST /v1/spool/cleanup {dry_run:true, grace_seconds:0}` → `would_shred:1`, `would_free_bytes:21`, `orphaned_removed:0`, sha256 `audit.log` identik, orphan tetap ada, antrean/spool tidak berubah; docs OPERATIONS/QUALITY.

### v1.81.0 — desktop diagnostics v2 (2027-01-02)

- Produk utama (desktop app diagnosa operator): **Copy diagnostics** kini memuat `queue_pending`, `queue_failed`, `draining`, `worker_tick_age_s`, `worker_last_tick_duration_s`, `worker_draining` dari `/v1/status` (fallback `unknown` saat offline; helper `_diag_bool`/`_diag_num`), tooltip diperbarui; tes desktop diperluas (total 296); docs APP/USER-GUIDE/QUALITY.

### v1.80.0 — load test worker tick duration stats (2027-01-02)

- Produk utama (observabilitas performa worker): `ops/load_test.py` men-sample `worker.last_tick_duration_s` dari `/v1/status` selama skenario (`--tick-sample-interval`, default 0,25 dtk) dan melaporkan `worker_tick {samples, max_s, p95_s, mean_s, interval_s}` via `tick_stats()`; 3 tes baru `tests/test_load_test.py` (total 296); bukti 300 event/burst 50: 50 sampel, max/p95/mean 0,003 dtk, 300 sent, ZDR pass; docs LOAD_TEST/QUALITY.

### v1.79.0 — panel Dry-run preview buttons (2027-01-02)

- Sekunder (operator UX aman): tombol **Dry-run replay** dan **Dry-run cleanup** di toolbar `/panel` — memanggil `POST /v1/replay`/`POST /v1/spool/cleanup` dengan `dry_run: true` (kontrak v1.71/v1.72), merangkum hasil manusiawi di `#dryRunOut` (`would replay N, skipped M (alasan)` / `would shred N orphan file(s), free B B (grace Gs)` + `— no changes made`), tanpa mengubah antrean/spool/audit; 1 tes baru (total 293); docs APP/USER-GUIDE/QUALITY.

### v1.78.0 — panel First-run checklist card (2027-01-02)

- Sekunder (onboarding UX): kartu First-run checklist di `/panel` (daemon, transport, worker + `last_tick_duration_s`, spool encryption, quickstart) dengan perintah copy-ready + tombol Copy; 1 tes baru (total 292); docs APP/USER-GUIDE/QUALITY.

### v1.77.0 — release smoke linux_api_drain_e2e (2027-01-02)

- Produk utama (reliabilitas/SLA): `ops/release_smoke.py` check `linux_api_drain_e2e` — daemon dari arsip rilis: healthz drain fields + `last_tick_duration_s`, `POST /v1/drain` 202 `{ok, draining:true}`, exit 0, log API drain + stopped, tanpa traceback; docs OPERATIONS/QUALITY.

### v1.76.0 — worker tick duration observability (2027-01-02)

- Produk utama (observabilitas): `worker.last_tick_duration_s` di `/v1/status`, `/v1/uptime`, `/healthz` + metrik `niura_worker_last_tick_duration_seconds`; `ops/live_sweep.py` mengunci kontrak baru; CLI `drain --url` setelah subcommand; 2 tes baru (total 291); docs API/OPERATIONS/QUALITY.

### v1.75.0 — niura-gmail-ctl drain CLI wrapper (2027-01-02)

- Produk utama (kontrol operator CLI): `niura-gmail-ctl drain [--wait 15] [--interval 0.2]` memanggil `POST /v1/drain` lalu polling `/healthz` sampai daemon berhenti; output `{ok, draining, stopped, waited_s}`; exit 0 stopped / 2 timeout atau unreachable / 1 rejected; `--wait 0` trigger-only; 5 tes baru (total 289); docs README/OPERATIONS/API/QUALITY.

### v1.74.0 — ops/live_sweep.py read-only endpoint sweep (2027-01-02)

- Produk utama (disiplin bukti): `ops/live_sweep.py` — 11 endpoint JSON + `/metrics` + `/panel` + 7 ikon + konsistensi versi = 21 check, `--expect-version`, `--json`, exit 0/1, read-only; 5 tes baru (total 284); docs README/OPERATIONS/QUALITY.

### v1.73.0 — POST /v1/drain API trigger (2027-01-02)

- Produk utama (reliabilitas/SLA): `POST /v1/drain` memicu graceful drain yang sama dengan SIGTERM lewat API (202 `{ok, draining:true}`, log `drain requested via API`, `/healthz` `draining:true` selama menunggu tick in-flight, lalu exit 0); idempoten, auth token, 503 tanpa callback; 4 tes baru (total 279) termasuk proses nyata; docs README/API/OPERATIONS/QUALITY.

### v1.72.0 — replay --dry-run preview (2027-01-02)

- Produk utama (kontrol operator aman): `niura-gmail-ctl replay --dry-run` + `POST /v1/replay {"dry_run": true}` melaporkan `would_replay`/`skipped` tanpa mengubah antrean/audit/flush; validasi boolean → 400; respons normal `dry_run:false`; 5 tes baru (total 275); docs README/API/OPERATIONS/QUALITY.

### v1.71.0 — spool cleanup --dry-run preview (2027-01-02)

- Produk utama (ZDR safety): `niura-gmail spool cleanup --dry-run` dan `POST /v1/spool/cleanup {"dry_run": true}` melaporkan `would_shred`/`would_free_bytes` tanpa menghapus file/audit; validasi boolean → 400; cleanup normal `dry_run:false`; 4 tes baru (total 270); docs OPERATIONS/API/USER-GUIDE/QUALITY/README.

### v1.70.0 — Windows quickstart --desktop via pythonw.exe (2027-01-02)

- Produk utama (desktop app sejati): `quickstart --desktop` memilih `pythonw.exe` di Windows (helper `_desktop_launch_command`, fallback `sys.executable`) agar tidak ada jendela konsol; JSON `desktop.interpreter`; 4 tes baru (total 266) dengan mock Windows; docs README/APP/USER-GUIDE/QUALITY.

### v1.69.0 — graceful drain on stop/restart (2027-01-02)

- Produk utama (reliabilitas/SLA): SIGTERM/SIGINT menghentikan tick baru dan menunggu tick worker in-flight selesai hingga `NIURA_DRAIN_SECONDS` (default 8 dtk, 0–120) sebelum shutdown; server tetap melayani `/healthz` (`draining`, `worker.in_flight`) selama drain; `/v1/status` + `/v1/uptime` + metrik `niura_worker_in_flight`/`niura_worker_draining`; 11 tes baru `tests/test_drain.py` (total 262) termasuk proses nyata SIGTERM → exit 0; docs OPERATIONS/API/QUALITY/README.

### v1.68.0 — desktop Copy diagnostics button (2027-01-02)

- Produk utama (desktop UX): tombol Copy diagnostics di header bar menyalin ringkasan (desktop/daemon version, transport, spool_encrypted, home, log, panel) ke clipboard tanpa token/rahasia + feedback subtitle + log `action copy_diagnostics`; helper `_diagnostics_text` fallback offline/unknown; 2 tes baru (total 251); screenshot `desktop-app.png` di-refresh menampilkan tombol; docs APP/USER-GUIDE/QUALITY/README.

### v1.67.0 — spool crypto performance (T-table AES + key schedule cache) (2027-01-02)

- Produk utama: `spool_crypto.py` AES-256-CTR T-table + word-level + `lru_cache` round keys/derived keys; ciphertext byte-identik (vektor referensi SHA-256 + FIPS-197 PASS); micro encrypt 20,97→5,94 ms/op, decrypt 24,90→6,01 ms/op; load test terenkripsi 300/50: burst wall 5,09→3,00 dtk, p50 1098,7→795,1 ms, p95 2488,7→1592,8 ms, max 4385,6→1611,0 ms, 300/300 202, sent 300, spool 0, ZDR pass; `load_test.py phase2.http_codes`; tes 249; docs LOAD_TEST/ZDR/QUALITY/README.

### v1.66.0 — encrypted load test with NIURA_SPOOL_KEY_FILE (2027-01-02)

- Produk utama: `ops/load_test.py --spool-key` (kunci 0600 terisolasi) + report `encryption {configured, spool_encrypted, spool_extensions, spool_magic_ok, pass}`; `zdr.pass` menuntut `spool_encrypted=true` + sisa `.enc` magic `NIURAENC1`; bukti 300 event/burst 50: 50/50 202, 300 sent, 0 failed/deferred, spool 0, ZDR pass, marker bersih; catatan CPU AES pure-Python jujur; docs LOAD_TEST/ZDR/OPERATIONS/QUALITY/README.

### v1.65.0 — spool-key status (ZDR operator tooling) (2027-01-02)

- Produk utama: `niura-gmail spool-key status [--json]` melaporkan `state` (disabled/enabled/configured_not_active/invalid), detail file kunci (path/mode/bytes/valid/key_bytes/mode_ok/error) dan status daemon (`spool_encrypted`, reachable/direct) tanpa mencetak kunci; exit 1 untuk invalid; `Config.load(validate_spool_key=False)` khusus status; 3 tes baru `SpoolKeyTests` (total 248); docs ZDR/APP/USER-GUIDE/OPERATIONS/QUALITY/INSIGHTS/README.

### v1.64.0 — encrypted spool tamper end-to-end in release smoke (2027-01-02)

- Produk utama (bukti ZDR P1 tamper dari arsip rilis): `ops/release_smoke.py` check `linux_encrypted_spool_tamper_e2e` — 2 event `.enc` → tamper 1 byte → restart mock → 1 failed `spool_decrypt_failed` + shred, 1 sent, spool kosong, `spool_encrypted=true`, audit bebas marker, stop bersih; docs ZDR/OPERATIONS/RESILIENCE/QUALITY/README.

### v1.63.0 — Windows shortcut installer + zip packaging evidence (2027-01-02)

- Produk utama (desktop Windows): `packaging/windows/install-shortcut.ps1` membuat shortcut Desktop/Start Menu `Niura Gmail.lnk` → `niura-gmail-app.pyw` via `pythonw.exe` (fallback `pyw.exe -3`/asosiasi `.pyw`), ikon `docs\assets\icon.ico`, opsi `-AppDir`/`-PythonW`/`-Name`/`-NoDesktop`/`-NoStartMenu`/`-Remove`, validasi aset hilang; `release_smoke.py` check `windows_shortcut_script` (token skrip + magic ICO + launcher `.pyw`); `WindowsPackagingTests` 2 tes (total 245); docs README/USER-GUIDE/APP/OPERATIONS/QUALITY; fix flake `ops/desktop_smoke.py` (terima `panel load committed:` + timeout 20 dtk).

### v1.62.0 — spool-key init helper (ZDR operator tooling) (2027-01-02)

- Produk utama: `niura-gmail spool-key init [--path FILE] [--json]` membuat kunci enkripsi spool 0600 (64 hex, `ssl.RAND_bytes(32)`, atomik `O_EXCL`+`fsync`, validasi `load_key`), menolak menimpa kunci lama (`key_exists`), tidak mencetak kunci, memberi `env_line` + langkah restart/doctor; tes `SpoolKeyTests` (total 243); docs ZDR/APP/USER-GUIDE/OPERATIONS/QUALITY/INSIGHTS/README.

### v1.61.0 — encrypted spool end-to-end evidence from release archive (2027-01-02)

- Produk utama (bukti ZDR P1): `ops/release_smoke.py` skenario `linux_encrypted_spool_e2e` pada daemon hasil ekstraksi arsip dengan `NIURA_SPOOL_KEY_FILE`: `.enc` + magic `NIURAENC1`, ciphertext tanpa marker, `/v1/status`/`/v1/info` `spool_encrypted=true`, `/v1/spool encrypted=true`, doctor `spool_encryption` ok enabled, restart mock → terkirim, spool kosong, audit bersih.
- Ketahanan: `ops/resilience_test.py` skenario `E_encrypted_spool_tamper` (tamper 1 byte → `failed` `spool_decrypt_failed` + shred, 2 sisanya terkirim, spool kosong, audit bersih; 5/5 PASS); docs ZDR/OPERATIONS/RESILIENCE/QUALITY/README.

### v1.60.0 — quickstart --desktop + visual refresh v1.59.0 (2027-01-02)

- Produk utama (onboarding Q13): `niura-gmail quickstart --desktop` meluncurkan `niura-gmail-desktop` detached setelah setup/daemon siap (POSIX `start_new_session`, Windows `DETACHED_PROCESS`); JSON `desktop {requested, available, launched, pid, command, error}`; tanpa display di Linux → `desktop_launch_failed` / `no_display` exit 1; sample card tetap tidak pernah terkirim otomatis; 2 tes baru (total 241).
- Visual: `docs/assets/panel.png` + `docs/assets/status-terminal.png` di-refresh dari produksi live v1.59.0 (at-rest encryption row, `spool_encrypted=false`); README + docs/APP/USER-GUIDE/QUALITY diperbarui.

### v1.0.0 — Gmail-native core (2026-12-30)

- Python stdlib + SQLite WAL daemon (`niura-gmaild`) on `127.0.0.1:8790`.
- Priority queue (`request` > `report` > `summary`), idempotent `dedupe_key`, statuses `queued`/`sent`/`failed`/`deferred`.
- Quota governor (480/day default, reset 08:00 UTC), defer-to-reset, provider quota detection.
- Digest batching with per-card anchors and `Kartu: <id>` reply routing.
- ZDR spool (0600, zero-fill + unlink after send/fail), metadata-only audit log.
- Gmail API OAuth transport (`users.messages.send`, `threadId`, labels `Niura/Request|Summary|Daily`) + Apps Script fallback.
- Inbound reply poller (`Pilihan: N` / `Isi sendiri: ...` → router webhook).
- CLI (`enqueue`, `mail`, `status`, `flush`, `quota`, `replay`, `poll`, `doctor`), load test, release tooling, 112 unit tests.

### v1.1.0 — Hardening & observability

- Spool capacity limits (`NIURA_MAX_SPOOL_FILES`, `NIURA_MAX_SPOOL_BYTES`) with `429 spool_full` and `spool_high` alert.
- Audit log rotation (`NIURA_AUDIT_MAX_BYTES`, `NIURA_AUDIT_BACKUPS`), 0600 backups.
- Alerts endpoint `GET /v1/alerts` and alert flags in `/healthz`, `/v1/status`, `/metrics` (`niura_alert_state`), daemon transition logs.
- Observability metrics: pending gauge, oldest pending age, spool bytes, last tick / last sent timestamps, daemon start time.
- Operations docs, roadmap, integration examples, `tools/switch_owner_mail.py` safe adapter switcher (never edits `owner-mail.py`).

### v1.2.0 — Deterministic app (2026-12-30)

- `bin/niura-gmail` (alias `bin/niura-gmail-app`): `start|stop|restart|status|panel|daemon`, native OAuth (`oauth start|status|logout`), version manager (`versions list|install|switch|reinstall|rollback|remove`), ZDR spool control (`spool status|purge`), labels, delegated queue commands.
- Determinism: SHA-256 event/batch IDs, deterministic MIME (Date/Message-ID/boundary/base64), audit timestamps from injected clock, stable ordering, no RNG in routing/IDs/output (sole exception: `spool-key init` generates the operator key with `ssl.RAND_bytes`), reproducible release builds via `SOURCE_DATE_EPOCH` (gzip/tar/zip fixed metadata).
- Gmail extras: `Niura/*` label listing, threads via `thread_key`, drafts (`draft: true`), outbound reply routing refs (`outbound_refs` + poller `event_id`).
- Local HTML panel at `/panel` with alerts, labels, spool controls, flush/replay/purge.
- Docs: `docs/APP.md`, `docs/USER-GUIDE.md`, updated API/README/CHANGELOG; 163 unit tests; verified by `ops/determinism_test.py`, `ops/app_lifecycle_test.py`, `ops/verify_release.py`.

### v1.2.1 — Packaging & observability polish (2026-12-30)

- Real end-to-end Gmail API send verified via daemon (event sent, `Niura/Summary` label applied, ZDR spool empty, audit metadata-only).
- `GET /v1/info` runtime summary, `niura_transport_info` + `niura_spool_oldest_file_seconds` metrics, OAuth `token_uri` support.
- Release archives include latest ops docs/scripts (maintenance-aware deploy, LimitCORE unit fix).

### v1.3.0 — ZDR orphan cleanup & distribution (2026-12-30)

- Automatic orphan spool sweep + `POST /v1/spool/cleanup` + `niura-gmail spool cleanup` + panel button.
- Digest threading for shared `thread_key`; `/v1/info` feature/limit additions.
- Dockerfile + docker-compose, Prometheus scrape snippet, Grafana dashboard, Windows Scheduled Task installer.

### v1.3.1 — Inbound reply e2e & insights (2026-12-30)

- Verified owner reply end-to-end: Gmail thread reply → poller parse → `event_id` resolution → router webhook 202 → mark read → metadata-only audit.
- Default poll query broadened to all unread replies (`is:unread -label:Niura/Sent`); single-line marker matching prevents card templates from being parsed as replies.
- `inbound.last_poll` in `/v1/status`, inbound audit entries, CLI poll resolver; `docs/INSIGHTS.md` research note.

### v1.4.0 — Deterministic threading headers & poll quota optimization (2026-12-30)

- Deterministic `In-Reply-To`/`References` MIME headers for follow-ups in an existing Gmail thread (stored as `rfc_message_id`/`references_header` in `outbound_refs`, header-token sanitized).
- Inbound poll metadata-first: `format=metadata` (20 units) before full fetch (60 units), candidate filter (`Re:`/`Fwd:` subject or non-owner sender), counters in `/v1/status`; env `NIURA_POLL_METADATA_FIRST`.
- 186 stdlib tests; 7 new threading/metadata tests.

### v1.5.0 — Incremental history sync (2026-12-30)

- Inbound poller uses Gmail `history.list` (`messageAdded`, 2 units) from a persisted `historyId` after the first list poll; 404 falls back to `messages.list` and refreshes state; source (`list`/`history`) exposed in `/v1/status`.
- `NIURA_POLL_HISTORY_SYNC` env (default true); 193 stdlib tests (7 new history sync tests).

### v1.6.0 — Audit retention & provider error classification (2026-12-30)

- Time-based audit retention: `NIURA_AUDIT_RETENTION_DAYS` prunes rotated `audit.log.N` backups older than N days on startup and after rotation/log writes (active log never deleted; default 0 = off).
- Gmail error mapping split: `403` rate limit → retryable `rate_limit_403` (short exponential backoff), `429`/daily limit → `QuotaExceededError` (defer to reset); `/metrics` adds `niura_provider_errors_total{kind="rate_limit_403"|"quota_exceeded"}`.
- 196 stdlib tests (3 new); INSIGHTS updated with implementation status.

### v1.7.0 — Resilience re-verification & status counters (2026-12-30)

- `/v1/status` exposes `provider_errors` (`rate_limit_403`, `quota_exceeded`) alongside `/metrics`.
- Re-ran resilience (kill -9, spool limit, audit rotation, deferred restart), load (300 events burst 50, ZDR pass), and `ops/audit-zdr.sh` (all PASS) on v1.6/v1.7 code; evidence recorded in `docs/RESILIENCE.md` + `docs/audit-zdr.md`.
- 197 stdlib tests.

### v1.8.0 — Community distribution (2026-12-30)

- `install.sh` one-line Linux installer: resolves latest (or `NIURA_VERSION`), verifies SHA-256, installs via the deterministic version manager (`--force`), writes `niura-gmail`/`niura-gmaild`/`niura-gmail-ctl` launchers to `~/.local/bin` (default `NIURA_HOME=~/.niura-gmail`).
- `.github/workflows/ghcr.yml` publishes `ghcr.io/tonhabits/niura-gmail:<version>` + `:latest` on every `v*` tag; README/USER-GUIDE quickstart for installer + container image; `install.sh` bundled in release archives and checked by `ops/release_smoke.py`.
- 197 stdlib tests.

### v1.9.0 — Multi-account profiles & native filter notes (2026-12-31)

- Account profiles: `NIURA_PROFILE` resolves `NIURA_HOME` to `$NIURA_PROFILES_DIR/<profile>` (default `~/.niura-gmail/profiles/<profile>`), explicit `NIURA_HOME` wins; `niura-gmail profiles create|list`, `--profile` on app/daemon/ctl; `/v1/status` reports `profile`.
- `docs/GMAIL-API.md` native filter notes (`gmail.settings.basic` optional, example criteria); docs APP/USER-GUIDE/README multi-account; 199 stdlib tests.

### v1.10.0 — Final validation 2026-12-31 (2026-12-31)

- Full end-of-month/deadline validation re-run on v1.9.0 production code: 199 unit tests, determinism, verify_release, release_smoke from downloaded archives, app_lifecycle, resilience, load/ZDR, audit-zdr, oauth --check, uptime (SLA 100%, raw 99.98398%, 0 non-maintenance downtime, watchdog 0). Evidence in `docs/audit-zdr.md` + `docs/RESILIENCE.md`.

### v1.11.0 — Workspace quota profile & panel observability (2026-12-31)

- `NIURA_QUOTA_PROFILE=consumer|workspace` (default `consumer`): workspace profile defaults `NIURA_DAILY_LIMIT` to 2000/day; explicit `NIURA_DAILY_LIMIT` always wins; invalid profile rejected; `/v1/info` reports `limits.quota_profile`.
- Local panel shows quota profile and provider error counters (403 rate-limit / quota exceeded) alongside existing cards.

### v1.12.0 — Monitor endpoint & panel details (2026-12-31)

- Read-only `GET /v1/uptime` untuk monitor: versi, uptime, transport, profil akun, pending/failed, kuota + profil, alert, provider error, status inbound poll terakhir.
- Panel menampilkan profil akun, sumber/error inbound poll, dan profil kuota.

### v1.13.0 — Audit ZDR berkala & polish docs komunitas (2026-12-31)

- Audit ZDR/keamanan berkala pada produksi v1.12.0: `ops/audit-zdr.sh` PASS (mode 0700/0600, 0 spool, secret scan repo/log/journal bersih, SQLite metadata saja); hasil dicatat di `docs/audit-zdr.md`.
- `docs/INSIGHTS.md` diperbarui (profil Workspace, `/v1/uptime`, GHCR/install.sh, celah ZDR tersisa); `docs/USER-GUIDE.md` troubleshooting 403 vs 429, `/v1/uptime`, `audit-zdr.sh`.

### v1.14.0 — Panel quota history & audit metadata (2026-12-31)

- `GET /v1/quota/history?limit=7` (riwayat pemakaian kuota harian, maks 90 hari) dan `GET /v1/audit?limit=50` (metadata audit terbaru, tanpa konten).
- Panel menampilkan kartu Quota history dan Recent audit (metadata only) tanpa framework eksternal.

### v1.15.0 — Agent integration client & Compose quickstart (2026-12-31)

- `examples/client.py`: klien Python stdlib (`NiuraClient` + CLI status/uptime/flush/send/wait) dan pola tool wrapper function-calling untuk agent framework di `examples/README.md`.
- Quickstart Docker Compose (read-only rootfs, secrets read-only, `/v1/uptime`) di README/USER-GUIDE/examples; test `tests/test_examples.py`.

### v1.16.0 — Panel auto-refresh & JSON export (2026-12-31)

- Panel: pilihan auto-refresh (off/10s/30s/60s, tersimpan di localStorage) dan tombol Export status / uptime / audit yang mengunduh JSON.
- Test panel HTML diperbarui; docs API/README/ROADMAP.

### v1.17.0 — CLI uptime/audit & event/audit filters (2026-12-31)

- CLI `niura-gmail-ctl uptime` (`--direct`) dan `audit --limit --action` (`--direct`).
- Filter `?kind=` di `GET /v1/events` dan `?action=` di `GET /v1/audit`; validasi kind/status; test API/CLI.

### v1.18.0 — CLI events & panel filters (2026-12-31)

- CLI `niura-gmail-ctl events --status --kind --limit [--direct]` (HTTP + direct).
- Panel Recent events punya filter status/kind + tombol Apply + penghitung `shown`; test CLI/panel.

### v1.19.0 — Verifikasi pasca-deadline & audit ZDR berkala (2026-12-31)

- Audit ZDR, resilience (kill -9, spool limit, rotasi audit, quota deferred), load 300/burst 50 (300 sent, 0 failed, spool 0, ZDR pass, p95 988 ms), oauth --check, uptime (SLA 100%, raw 99,99003%, watchdog 0, probes 2890) dijalankan pada produksi v1.18.0; bukti di docs/audit-zdr.md + docs/RESILIENCE.md.

### v1.20.0 — Dokumentasi pemeliharaan pasca-deadline (2027-01-01)

- `docs/OPERATIONS.md`: bagian post-deadline/long-running maintenance (monitor `/v1/uptime`/`healthz`, audit ZDR mingguan, resilience/load/oauth/uptime berkala, retensi audit, profil kuota, panel).
- `docs/USER-GUIDE.md`: ringkasan monitoring `/v1/uptime` + rujukan rutinitas pemeliharaan.

### v1.21.0 — Worker error visibility & graceful shutdown (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `QueueWorker` mencatat exception tick ke service (`record_worker_error`), `/v1/status` `worker` memuat `errors_total`, `last_error`, `last_error_at`, dan `/metrics` mengekspor `niura_worker_errors_total`; shutdown daemon join `InboundWorker` (timeout 2 dtk) setelah worker join agar berhenti rapi.
- Test worker errors di status + metrics; docs API/ROADMAP.

### v1.22.0 — Alert worker_errors & worker summary in uptime (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): alert `worker_errors` (warning) saat `QueueWorker` exception dalam 15 menit terakhir; `/v1/uptime` memuat `worker` (`errors_total`, `last_error`, `last_error_at`); `niura_alert_state{code="worker_errors"}` di `/metrics`; test window 900 dtk.

### v1.23.0 — Doctor checks uptime/worker & CLI status --brief (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl doctor` membaca `/v1/uptime` dan melaporkan check `worker` (errors_total/last_error) + `uptime` (transport_ready/pending/failed/alerts); `status --brief` mencetak ringkasan satu baris (version, transport, pending/failed, quota, alerts, worker_errors).

### v1.24.0 — CLI flush --wait --timeout (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl flush --wait --timeout N [--interval S]` melakukan flush lalu polling `/v1/status` (HTTP) atau loop `process_once` (direct) sampai pending 0 / timeout; output `waited`, `pending`, `failed`, `timed_out`, `flush`.

### v1.25.0 — Alert worker_stalled & worker tick age metric (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): alert critical `worker_stalled` bila tick terakhir worker lebih tua dari `max(60 dtk, 10 * NIURA_TICK_SECONDS)` setelah tick pertama; metrik `niura_worker_last_tick_age_seconds` + `niura_alert_state{code="worker_stalled"}`; test window/ambang.

### v1.26.0 — CLI replay --wait --timeout (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl replay --wait --timeout N [--interval S]` me-replay event failed/deferred, memicu flush, lalu polling sampai pending 0 / timeout; output `waited`, `pending`, `failed`, `timed_out`, `replay`, `flush`.

### v1.27.0 — CLI enqueue --wait --timeout (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl enqueue`/`mail --wait --timeout N [--interval S]` — enqueue, flush, lalu polling sampai event `sent`/`failed` atau timeout; output `event_id`, `status`, `attempts`, `last_error`, `pending`, `timed_out`, `enqueue`.

### v1.28.0 — Konsistensi output replay --direct --wait (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `replay --direct --wait` kini menyertakan kunci `flush` (hasil `process_once` terakhir), menyamakan kontrak dengan mode HTTP dan dokumentasi; test assertion `flush`.

### v1.29.0 — Worker tick age & stalled flag in /v1/uptime + doctor (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/v1/uptime` `worker` memuat `tick_age_s` dan `stalled`; check `worker` di doctor memberi warn bila stalled (`tick_age_s` + `errors_total`); test assertion uptime + alert window.

### v1.30.0 — status --brief includes worker_stalled + tick_age_s (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl status --brief` (HTTP dan `--direct`) menampilkan `worker_stalled` dan `tick_age_s` dari `/v1/uptime`; test assertion + docs.

### v1.31.0 — Worker tick age/stalled in /v1/status (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/v1/status` `worker` memuat `tick_age_s` + `stalled`; helper bersama `_worker_tick_age`/`_worker_stalled` dipakai status, uptime, alerts, metrics; `status --brief` tidak lagi memanggil `/v1/uptime` terpisah.

### v1.32.0 — CLI --fail-on-timeout pada mode --wait (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-timeout` untuk `flush`, `enqueue`/`mail`, dan `replay` dengan `--wait`; exit code 2 saat `timed_out=true`, exit 0 saat tuntas (default lama tetap 0); test + docs.

### v1.33.0 — CLI status --fail-on-alert (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-alert` pada `status`/`status --brief` (HTTP + `--direct`); exit code 3 saat `alerts` non-empty, 0 saat bersih; test + docs.

### v1.34.0 — CLI --fail-on-failed (exit 4) (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-failed` untuk `flush`, `enqueue`/`mail`, `replay` mode `--wait`; exit code 4 saat ada event `failed` (timeout exit 2 tetap prioritas), 0 saat bersih; test + docs.

### v1.35.0 — /healthz memuat ringkasan worker (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/healthz` menambahkan `worker` {`errors_total`, `tick_age_s`, `stalled`} via helper bersama; test + docs.

### v1.36.0 — CLI doctor --brief (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl doctor --brief` satu baris ringkasan `ok/checks/ok/info/warn/fail/warn_names/fail_names`; test + docs.

### v1.37.0 — CLI doctor --fail-on-warn (exit 5) (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `doctor --fail-on-warn` exit 5 saat ada check warn tanpa fail (fail tetap 1, bersih 0); test + docs.

### v1.38.0 — CLI brief mode untuk quota & uptime (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `quota --brief` dan `uptime --brief` satu baris (HTTP + `--direct`); test + docs.

### v1.39.0 — /v1/quota + quota --brief menyertakan profile (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): field `profile` ditambahkan ke `/v1/quota` dan output `quota` direct/HTTP; `quota --brief` menampilkan `profile=consumer|workspace`; test + docs.

### v1.40.0 — /v1/status quota.profile + status --brief quota_profile (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/v1/status` quota menyertakan `profile`; `status --brief` menampilkan `quota_profile=...`; test + docs.

### v1.41.0 — quota_profile di uptime --brief + /healthz (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `uptime --brief` menampilkan `quota_profile=...`; `/healthz` memuat `quota_profile`; test + docs.

### v1.42.0 — quota_day di status --brief + uptime --brief (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `quota_day=YYYY-MM-DD` ditampilkan di `status --brief` dan `uptime --brief`; test + docs.

### v1.43.0 — CLI uptime --fail-on-alert (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `uptime --fail-on-alert` exit 3 saat alerts non-empty (HTTP + `--direct`); test + docs.

### v1.44.0 — metrik info Prometheus build + quota profile (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/metrics` menambahkan `niura_build_info{version}` dan `niura_quota_profile_info{profile}`; test + docs.

### v1.45.0 — gauge niura_worker_stalled di /metrics (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/metrics` menambahkan gauge `niura_worker_stalled` (1/0); test + docs.

### v1.46.0 — gauge niura_inbound_last_poll_errors di /metrics (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/metrics` menambahkan gauge `niura_inbound_last_poll_errors`; test + docs.

### v1.47.0 — gauge niura_inbound_last_poll_age_seconds di /metrics (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/metrics` menambahkan gauge `niura_inbound_last_poll_age_seconds`; test + docs.

### v1.48.0 — inbound.last_poll_age_s di /v1/uptime (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/v1/uptime` inbound menambahkan `last_poll_age_s`; test + docs.

### v1.49.0 — check inbound di doctor (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `doctor` menambahkan check `inbound` (warn bila `last_poll_errors > 0`, ok/info selain itu); test + docs.

### v1.50.0 — check quota di doctor (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `doctor` menambahkan check `quota` (warn bila exhausted, ok dengan remaining/limit/profile/day); test + docs.

### v1.51.0 — ringkasan inbound di /healthz (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/healthz` menambahkan `inbound` {`last_poll_errors`, `last_poll_age_s`}; test + docs.

### v1.52.1 — hotfix /v1/info 500 (2027-01-01)
- Perbaikan `info()`: inisialisasi `now = float(self.clock())` sehingga `GET /v1/info` kembali 200 dan memuat `inbound.last_poll_errors` + `inbound.last_poll_age_s`.
- Tes regresi `test_info_endpoint` mengassert field inbound tersebut.

### v1.52.0 — inbound errors/age di /v1/status + status --brief (2027-01-01)

- Produk utama (daemon/CLI/reliabilitas): `/v1/status` & `/v1/info` inbound memuat `last_poll_errors`/`last_poll_age_s`; `status --brief` menampilkan `inbound_errors`/`inbound_age_s`; test + docs.

## Next

### v2.0 — Scale & polish

- Webhook inbound parity for Gmail push notifications (users.watch + Pub/Sub optional).
- Multi-recipient / multi-account profiles.
- Prometheus exporter examples + Grafana dashboard JSON.
- Small read-only web dashboard (single static HTML, no framework).
- Plugin examples for popular agent frameworks and CI systems.

### v2.0 — Scale & polish

- Optional encrypted spool at rest (operator-supplied key) for stricter ZDR.
- Crash-safe orphan spool cleaner with explicit TTL policy.
- Threading-aware digest mode (per-thread Gmail threads).
- Packaging: Homebrew formula, Windows scheduled task installer, Docker image.

## Contributing

Pick an item, open an issue with the template, and keep the stdlib-only constraint. See [CONTRIBUTING.md](../CONTRIBUTING.md).
