# API reference

Base URL: `http://127.0.0.1:8790` (configurable via `NIURA_HOST`/`NIURA_PORT`).
Auth: `Authorization: Bearer <NIURA_API_TOKEN>` on every endpoint except `GET /healthz` (when a token is configured).

All JSON responses include `"ok": true|false`. Errors use `{"ok": false, "error": "<code>", "message": "<detail>"}`.

## POST /v1/send

Enqueue a card. `202 Accepted` when created, `200 OK` on a dedupe hit.

| Field | Type | Notes |
| --- | --- | --- |
| `sender` | string (required, ≤200) | Shown as the "from name". |
| `kind` | `request` \| `summary` \| `report` | Required. Sets the default priority. |
| `title` | string ≤300 | Part of the default subject. |
| `subject` | string ≤400 | Overrides the default subject. |
| `context` / `body` | string | Markdown-ish report body (LAPORAN). |
| `html` | string | Raw HTML body (overrides rendering when no options/recommendation/extra). |
| `text` | string | Raw plain-text body. |
| `options` | list of string or `{title, detail, recommend, tag}` | Option cards (≤10). |
| `recommendation` | string ≤4000 | Recommendation line. |
| `extra` | string | Extra markdown appended at the bottom. |
| `priority` | int 0–1000 | Defaults: request 30, report 20, summary 10. |
| `dedupe_key` | string ≤200 | Idempotency key; empty string is treated as absent. |
| `thread_key` | string ≤200 | Reuse the Gmail `threadId` of the last message sent with this key. |
| `draft` | bool | Create a Gmail draft (`users.drafts.create`) instead of sending; no quota consumed. |

Response:

```json
{"ok": true, "id": "evt_1a2b3c4d5e6f7a8b", "status": "queued", "dedupe_key": "turn-1", "duplicate": false, "priority": 30}
```

Validation failures return `400 {"ok": false, "error": "validation_error", "message": "..."}`.
Payloads over 2 MiB return `400`; HTTP bodies over 4 MiB return `413 {"error": "payload_too_large"}`.

## POST /v1/flush

Process due events immediately. Body `{"max_batches": 10}` is optional (`max_batches >= 1`).

Response:

```json
{"ok": true, "sent_emails": 1, "sent_events": 3, "digest_emails": 1, "deferred": 0, "failed": 0, "batches": 1, "transport": "apps_script"}
```

## POST /v1/drain

Triggers the same graceful drain as `SIGTERM`: stops scheduling new worker ticks, sets `draining`, keeps serving `/healthz` (`"draining": true`) while it waits up to `NIURA_DRAIN_SECONDS` for an in-flight tick to finish, then shuts down the HTTP server and exits 0. Body is optional/ignored. Requires the API token when configured.

Response `202`:

```json
{"ok": true, "draining": true}
```

Returns `503 {"ok": false, "error": "drain_unavailable"}` when the server was created without a drain callback (embedded/standalone servers). CLI wrapper: `niura-gmail-ctl drain --wait 15` calls this endpoint and waits for the daemon to stop (`{ok, draining, stopped, waited_s}`; exit 0 stopped, 2 timeout/unreachable, 1 rejected).

## POST /v1/replay

Requeue non-sent events whose spool payload still exists.

Body: `{"ids": ["evt_…"]}` and/or `{"statuses": ["failed", "deferred"]}` (default: both). Optional `"dry_run": true` (boolean, otherwise `400 validation_error`) previews the action without changing event rows or writing audit entries.

Response:

```json
{"ok": true, "dry_run": false, "replayed": ["evt_…"], "would_replay": [], "skipped": [{"id": "evt_…", "reason": "payload_shredded"}]}
```

Dry run:

```json
{"ok": true, "dry_run": true, "replayed": [], "would_replay": ["evt_…"], "skipped": [{"id": "evt_…", "reason": "already_sent"}]}
```

Skip reasons: `already_sent`, `payload_shredded`.

## GET /v1/status

```json
{
  "ok": true,
  "service": "niura-gmaild",
  "version": "0.1.0",
  "uptime_s": 12.5,
  "transport": "apps_script",
  "transport_ready": true,
  "queue": {
    "by_status": {"queued": 0, "sent": 12, "failed": 0, "deferred": 0},
    "by_kind": {"request": {"queued": 0, "sent": 4, "failed": 0, "deferred": 0}, "...": {}},
    "pending": 0,
    "total": 12
  },
  "quota": {"day": "2026-12-30", "limit": 480, "used": 12, "remaining": 468, "exhausted": false, "reset_at": "2026-12-31T08:00:00Z", "reset_epoch": 1798704000.0, "profile": "consumer"},
  "batch": {"max": 8, "reserve": 60, "force": false},
  "inbound": {"router_configured": true, "last_poll_errors": 0, "last_poll_age_s": 120.5, "last_poll": {"at": "2026-12-30T00:00:06Z", "checked": 20, "parsed": 1, "forwarded": 1, "skipped": 19, "errors": 0, "metadata_fetches": 20, "full_fetches": 1, "source": "history", "last_item": {"message_id": "1a2c…", "event_id": "evt_…", "forwarded": true, "webhook_status": 202}}},
  "worker": {"last_tick": "2026-12-30T00:00:05Z", "last_result": {"sent_emails": 1, "...": 0}, "errors_total": 0, "last_error": null, "last_error_at": null, "tick_age_s": 4.2, "stalled": false, "in_flight": false, "draining": false, "last_tick_duration_s": 0.042},
  "provider_errors": {"rate_limit_403": 0, "quota_exceeded": 0},
  "spool_files": 0,
  "spool_bytes": 0,
  "spool_encrypted": false,
  "time": "2026-12-30T00:00:05Z"
}
```

## GET /v1/events

Query: `status` (optional: `queued|sent|failed|deferred`), `kind` (optional: `request|summary|report`), `limit` (1–500, default 100). Returns metadata only — never subject/body/options.

```json
{"ok": true, "count": 1, "events": [{"id": "evt_…", "dedupe_key": null, "kind": "request", "priority": 30, "status": "sent", "payload_sha256": "…", "payload_size": 412, "payload_available": false, "attempts": 1, "created_at": "…", "updated_at": "…", "next_attempt_at": null, "sent_at": "…", "transport": "apps_script", "last_error": null, "batch_id": null}]}
```

## GET /v1/quota

```json
{"ok": true, "quota": {"day": "2026-12-30", "limit": 480, "used": 12, "remaining": 468, "exhausted": false, "reset_at": "2026-12-31T08:00:00Z", "reset_epoch": 1798704000.0, "profile": "consumer"}}
```

## GET /v1/quota/history

Riwayat pemakaian kuota per hari (maks 90 hari terakhir, default 7). `limit` opsional 1–90.

```json
{"ok": true, "days": [{"day": "2026-12-30", "limit": 480, "used": 3, "remaining": 477, "exhausted": false}], "limit": 480, "profile": "consumer"}
```

## GET /v1/audit

Metadata audit terbaru dari `audit.log` (hanya field whitelist, tanpa konten email). `limit` opsional 1–500, default 50; `action` opsional memfilter aksi (mis. `sent`, `shred`, `inbound`); urutan lama → baru; respons memuat `action` filter.

```json
{"ok": true, "entries": [{"ts": "2026-12-31T06:25:32Z", "action": "sent", "event_id": "evt_…", "status": "sent"}], "limit": 50}
```

## GET /v1/uptime

Ringkasan read-only untuk monitor uptime/dashboard: versi, uptime daemon, transport, profil akun & profil kuota, antrean, kuota, alert, provider error, status enkripsi spool (`spool_encrypted`), dan status inbound poll terakhir. Tidak memuat payload atau secret.

```json
{"ok": true, "service": "niura-gmaild", "version": "1.12.0", "uptime_s": 120.5, "transport": "gmail_api", "transport_ready": true, "spool_encrypted": false, "profile": null, "pending": 0, "failed": 0, "quota": {"profile": "consumer", "limit": 480, "remaining": 468, "day": "2026-12-30", "exhausted": false}, "alerts": [], "alert_count": 0, "provider_errors": {"rate_limit_403": 0, "quota_exceeded": 0}, "worker": {"errors_total": 0, "last_error": null, "last_error_at": null, "tick_age_s": 4.2, "stalled": false}, "inbound": {"last_poll_source": "history", "last_poll_errors": 0, "last_poll_at": "2026-12-30T05:45:00Z", "last_poll_age_s": 120.5}, "time": "2026-12-30T05:47:00Z"}
```

## GET /v1/info

Safe runtime summary (no secrets): version, transport, `spool_encrypted`, limits (quota, batch, retries, spool, audit incl. `audit_retention_days`, stall), feature flags, inbound/oauth configured booleans.

```json
{"ok": true, "service": "niura-gmaild", "version": "1.7.0", "transport": "gmail_api", "transport_ready": true, "spool_encrypted": false, "limits": {"daily_limit": 480, "quota_profile": "consumer", "...": 0}, "features": {"gmail_api": true, "drafts": true, "...": true}, "inbound": {"router_configured": true, "last_poll": null, "last_poll_errors": 0, "last_poll_age_s": null}, "oauth_configured": true}
```

## GET /v1/alerts

```json
{"ok": true, "alerts": [{"code": "queue_stalled", "severity": "critical", "message": "3 pending events older than 600s"}]}
```

Alert codes: `quota_exhausted` (info), `transport_unconfigured` (warning), `queue_stalled` (critical), `spool_high` (warning), `recent_failures` (warning), `worker_errors` (warning, worker tick exceptions within the last 15 minutes), `worker_stalled` (critical, last worker tick older than `max(60s, 10 * NIURA_TICK_SECONDS)`).

## GET /v1/labels

```json
{"ok": true, "transport": "gmail_api", "labels": [{"name": "Niura/Request", "present": true}, {"name": "Niura/Summary", "present": true}, {"name": "Niura/Daily", "present": true}]}
```

## GET /v1/spool

```json
{"ok": true, "files": 0, "bytes": 0, "max_files": 5000, "max_bytes": 134217728, "encrypted": false}
```

## POST /v1/spool/cleanup

Shreds unreferenced spool files older than the grace period (default `NIURA_ORPHAN_GRACE_SECONDS`, 300 s). Body `{"grace_seconds": 0}` overrides grace for this call. Optional `"dry_run": true` (boolean, otherwise `400 validation_error`) previews the action without deleting files or writing audit entries.

```json
{"ok": true, "dry_run": false, "orphaned_removed": 1, "bytes_freed": 412, "spool_files": 0}
```

Dry run:

```json
{"ok": true, "dry_run": true, "would_shred": 1, "would_free_bytes": 412, "orphaned_removed": 0, "bytes_freed": 0, "spool_files": 1, "grace_seconds": 60.0}
```

## POST /v1/spool/purge

Shreds all pending spool payloads; queued/deferred events become `failed` with `last_error: "spool_purged"`.

```json
{"ok": true, "purged_events": 2, "purged_files": 2, "orphan_files": 0, "spool_files": 0}
```

## GET /panel

Self-contained static HTML panel (no external assets; favicon/logo served by the daemon). `/` serves the same page. Icon routes (no auth, read from `docs/assets/`): `GET /favicon.ico`, `GET /favicon.svg`, `GET /favicon.png`, `GET /assets/icon-256.png`, `GET /assets/icon-512.png`, `GET /assets/icon.svg`, `GET /assets/icon.ico`. Cards: health & transport (incl. akun profil, inbound poll, provider errors), quota (incl. profil kuota), queue, alerts, labels, spool, quota history, recent audit, events. Auto-refresh dapat dipilih (off/10s/30s/60s, tersimpan di localStorage), tombol Export status/uptime/audit mengunduh JSON, tabel Recent events punya filter status/kind (`?status=&kind=`), dan alert aktif tampil sebagai banner penuh-lebar dengan perintah copy-ready + tombol Copy (clipboard + fallback).

## GET /healthz

Always unauthenticated. `200`:

```json
{"ok": true, "service": "niura-gmaild", "version": "1.35.0", "uptime_s": 12.5, "transport": "apps_script", "pending": 0, "failed": 0, "quota_remaining": 468, "quota_day": "2026-12-30", "quota_profile": "consumer", "draining": false, "worker": {"errors_total": 0, "tick_age_s": 3.2, "stalled": false, "in_flight": false, "draining": false, "last_tick_duration_s": 0.042}, "inbound": {"last_poll_errors": 0, "last_poll_age_s": 42.0}, "alerts": []}
```

`503 {"ok": false, "service": "niura-gmaild", "error": "unavailable"}` when storage access fails.

## GET /metrics

Prometheus text format:

- `niura_provider_errors_total{kind="rate_limit_403"|"quota_exceeded"}` (in-memory counters since daemon start)
- `niura_queue_events{kind,status}`
- `niura_events_total`
- `niura_quota_used`, `niura_quota_limit`, `niura_quota_remaining`, `niura_quota_exhausted`
- `niura_build_info{version}`, `niura_quota_profile_info{profile}`
- `niura_worker_errors_total`, `niura_worker_last_tick_age_seconds`, `niura_worker_stalled`, `niura_worker_in_flight`, `niura_worker_draining`, `niura_worker_last_tick_duration_seconds`
- `niura_inbound_last_poll_errors`, `niura_inbound_last_poll_age_seconds`
- `niura_spool_encrypted` (1 = at-rest spool encryption aktif via `NIURA_SPOOL_KEY_FILE`, 0 = plaintext 0600)
- `niura_spool_files`, `niura_uptime_seconds`
- `niura_http_requests_total{method,endpoint,code}`
- `niura_daemon_start_time_seconds`, `niura_queue_pending`, `niura_queue_oldest_pending_seconds`, `niura_spool_bytes`, `niura_last_tick_timestamp_seconds`, `niura_last_sent_timestamp_seconds`, `niura_alert_state{code}`

## Error codes

| HTTP | `error` | Meaning |
| --- | --- | --- |
| 400 | `validation_error` | Invalid payload/query. |
| 400 | `invalid_json` | Body is not a JSON object. |
| 400 | `invalid_content_length` | Non-numeric `Content-Length`. |
| 401 | `unauthorized` | Missing/invalid bearer token. |
| 404 | `not_found` | Unknown route. |
| 413 | `payload_too_large` | `Content-Length` over 4 MiB. |
| 429 | `spool_full` | ZDR spool file/byte limit reached; retry after delivery drains. |
| 500 | `internal_error` | Unexpected server fault. |
| 503 | `unavailable` | `/healthz` storage failure. |
