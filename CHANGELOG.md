# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.3.1] - 2026-12-30

### Added

- `docs/INSIGHTS.md`: riset ringan tren Gmail API/MCP & kebutuhan ZDR, dipetakan ke kandidat fitur roadmap.
- Audit metadata-only untuk balasan inbound (`action=inbound`, `status=forwarded|error`, `http_status`, `event_id`; tanpa isi email).
- `GET /v1/status` → `inbound.last_poll` (checked/parsed/forwarded/skipped/errors + last_item) untuk observabilitas poller.
- `niura-gmail-ctl poll` kini me-resolve `event_id` dari `outbound_refs` dan menulis audit seperti worker daemon.

### Fixed

- Poller inbound memeriksa semua balasan unread (default query `is:unread -label:Niura/Sent`), termasuk balasan ke kartu yang dikirim `owner-mail.py` tanpa label `Niura/*`.
- Marker balasan (`Pilihan: N`, `Isi sendiri: ...`, `Kartu: ...`, `Tambahan opsional: ...`) hanya cocok dalam satu baris sehingga template kartu (`Pilihan:` diikuti daftar bernomor) tidak lagi salah ter-parse sebagai balasan owner.
- Verifikasi live end-to-end: balasan owner di thread Gmail nyata ter-parse (pilihan 1), `event_id` ter-resolve, forward ke router webhook 202, pesan ditandai read, audit metadata-only; kartu sendiri di-skip.

### Added

- `ops/load_test.py`: HTTP-level load test (burst 100, 1.500 event/hari, skenario consumer/force-batch/Workspace) + ZDR marker check.
- `docs/LOAD_TEST.md` dan `docs/audit-zdr.md`: laporan beban & audit ZDR/keamanan v1.0.0.
- `ops/uptime-daily.py`: rekap uptime per hari UTC (probe ok/down/pending, downtime, watchdog, quota, transport).
- `ops/niura-healthcheck.py`: `disk_free_mb` / `disk_alert` (<2048 MiB, `NIURA_DISK_ALERT_MB`) dan log `DISK_ALERT`.
- `ops/niura-gmaild-run.sh` + unit systemd: baca `NIURA_ROUTER_WEBHOOK` dari `~/.capy/niura/router.env` (0600) hanya bila env kosong (`EnvironmentFile=-...`); `ops/deploy.sh` membuat template 0600.
- `docs/oauth-setup.md`: alur alternatif `~/.capy/bin/gmail_oauth.py` (kompatibel token `~/.capy/niura/token.json`).
- `ops/determinism_test.py` + `docs/DETERMINISM.md`: uji build/runs byte-identik (SOURCE_DATE_EPOCH, ID deterministik, audit clock).
- `ops/verify_release.py`: verifikasi paket rilis Linux/Windows (sha256, isi, mode, secret scan, `--version`).
- `ops/oauth_e2e.py`: tes OAuth end-to-end (check token/profil + kirim nyata bermarker + cek ZDR/label).
- `ops/app_lifecycle_test.py`: uji start/stop/status + switch versi app di home sementara.
- `ops/resilience_test.py` + `docs/RESILIENCE.md`: chaos terkendali (kill -9 saat antrean, 429 spool + restart, rotasi audit, deferred lintas restart).
- `ops/niura-healthcheck.py` + `ops/deploy.sh` + `docs/UPTIME.md`: maintenance flag (`niura-maintenance.flag`), window maintenance retroaktif (`niura-maintenance-windows.json`), dua angka uptime (SLA non-maintenance & total raw); deploy menunggu `/healthz` OK sebelum menghapus flag.
- `ops/uptime-report.py` / `ops/uptime-daily.py`: laporkan `uptime_pct` (SLA), `uptime_pct_total` (raw), downtime total, maintenance seconds.
- `docs/OPERATIONS.md`: bagian upgrade maintenance-aware (`ops/deploy.sh` + flag) dan checklist verifikasi rilis; README: jumlah tes (166) dan endpoint `GET /v1/info`.

### Changed

- Issue template duplikat (`.md`) dihapus; formulir `.yml` tetap.
- Unit systemd: `NIURA_OAUTH_TOKEN=%h/.capy/niura/token.json` + `LimitCORE=0` (koreksi dari `LimitCore`).
- `ops/audit-zdr.sh`: cek skema SQLite via Python bila CLI `sqlite3` tidak ada; cek mode 0600 `gmail-access.json` dan `router.env`.

## [1.0.0] - 2026-12-30

### Added

- **Gmail API OAuth transport** (primary): refresh-token auth from `~/.capy/gmail-oauth-token.json` (or `NIURA_OAUTH_TOKEN`), `users.messages.send` with RFC 2822 multipart MIME, native threads (`threadId`), and labels `Niura/Request`, `Niura/Summary`, `Niura/Daily` applied via `users.messages.modify` (labels auto-created). Access tokens cached in memory only; error mapping to retryable/permanent/quota classes.
- **Inbound reply poller** (`niura-gmail-ctl poll`, daemon background worker): reads unread Gmail replies, parses `Pilihan: N` / `Isi sendiri: ...` / `Kartu: <id>` / `Tambahan opsional: ...`, forwards JSON to the router webhook (`NIURA_ROUTER_WEBHOOK`) and marks processed mails as read only after a 2xx response.
- **owner-mail.py adapter**: `bin/owner-mail-niura` (and `niura-gmail-ctl mail`) accepts the same flags and enqueues into `niura-gmaild`.
- **Load test** (`tools/loadtest.py`): 1,000–2,000 events/day at up to 100 events/min in-process with mock transport; reports throughput, batching savings, p95 latencies, ZDR spool cleanup.
- **Release tooling** (`tools/build_release.py`): builds Linux `.tar.gz` + Windows `.zip` + `.sha256`; GitHub release workflow on `v*` tags.
- Config: `NIURA_OAUTH_TOKEN`, `NIURA_ROUTER_WEBHOOK`, `NIURA_POLL_SECONDS`, `NIURA_POLL_QUERY`.
- Transport selection in `auto` mode now prefers Gmail API when a valid token file exists, then Apps Script, then unconfigured.

## [0.1.0] - 2026-12-30

### Added

- `niura-gmaild` daemon: stdlib-only HTTP API on `127.0.0.1:8790` with background queue worker.
- Endpoints: `POST /v1/send`, `POST /v1/flush`, `POST /v1/replay`, `GET /v1/status`, `GET /v1/events`, `GET /v1/quota`, `GET /healthz`, `GET /metrics`.
- SQLite (WAL) priority queue: `request` (30) > `report` (20) > `summary` (10), FIFO per lane, statuses `queued`/`sent`/`failed`/`deferred`, idempotent `dedupe_key`.
- Quota governor: per-day budget (default 480), reset at 08:00 UTC, provider quota-exhaustion detection, defer-to-reset without burning attempts.
- Digest batching: same-kind cards merged into one anchored email (TOC + `#niura-card-<id>` anchors + `Kartu: <id>` reply routing) under quota pressure or explicit force mode.
- Retry with exponential backoff (`30s … 3600s`, 5 attempts) and immediate failure on permanent errors.
- ZDR: `0600` temporary spool, zero-fill + `fsync` + unlink after send/fail, metadata-only audit log (SHA-256, size, status, time, whitelisted fields).
- Card renderer compatible with the `Capy request` style (options, recommendation, automatic "Isi sendiri" card, reply button).
- Apps Script web-app transport (Phase 1 fallback) with error taxonomy; mock transport for tests.
- `niura-gmail-ctl` CLI: `enqueue`, `status`, `flush`, `quota`, `replay`, `doctor` (HTTP or `--direct`).
- Optional bearer-token auth (`NIURA_API_TOKEN`), body-size caps, HTML escaping.
- 85 stdlib unit tests, architecture + API docs, community files (CONTRIBUTING, SECURITY, CODE_OF_CONDUCT), issue/PR templates, CI workflow.

[Unreleased]: https://github.com/tonhabits/niura-gmail/compare/v1.3.0...HEAD
[1.3.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v1.3.0
[1.2.1]: https://github.com/tonhabits/niura-gmail/releases/tag/v1.2.1
[1.2.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v1.2.0
[1.1.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v1.1.0
[1.0.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v1.0.0
[0.1.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v0.1.0
