# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [Unreleased]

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

[Unreleased]: https://github.com/tonhabits/niura-gmail/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/tonhabits/niura-gmail/releases/tag/v0.1.0
