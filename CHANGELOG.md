# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [Unreleased]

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

[Unreleased]: https://github.com/tonhabits/niura-gmail/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v1.0.0
[0.1.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v0.1.0
