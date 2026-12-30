# Architecture

## Components

```
niura_gmail/
  config.py     Config loading (env, 0600 config.env, 0600 token files; secrets redacted)
  db.py         SQLite WAL schema + secure file permissions
  spool.py      Temporary ZDR payload spool (write / read / shred)
  audit.py      Metadata-only audit log (whitelisted fields)
  quota.py      Quota day math + daily send budget
  render.py     Card + digest HTML/plain renderer
  transport.py  Apps Script transport, mock, unconfigured + error taxonomy
  service.py    Queue core: enqueue, schedule, deliver, retry, replay, metrics
  server.py     HTTP API on ThreadingHTTPServer
  daemon.py     Daemon: HTTP server + background worker thread
  cli.py        niura-gmail-ctl
bin/            Standalone launchers (no install required)
tests/          stdlib unittest suite (mock transport; no network)
```

## Event state machine

```mermaid
stateDiagram-v2
    [*] --> queued: POST /v1/send
    queued --> sent: transport ok
    queued --> deferred: retryable error / quota
    queued --> failed: permanent error / max attempts / spool missing
    deferred --> queued: replay
    deferred --> sent: due after backoff or quota reset
    deferred --> deferred: retryable error again
    deferred --> failed: max attempts reached
    sent --> sent: dedupe hit returns existing id
    failed --> queued: replay (only if payload still spooled)
```

Statuses are `queued`, `sent`, `failed`, `deferred`. A dedupe hit never creates a second row; it returns `{id, status, duplicate: true}`.

## Scheduler loop

1. Snapshot quota for the current quota day.
2. If the day is exhausted or `remaining <= 0`, defer all due events to the next reset (`08:00 UTC`) and stop.
3. Fetch due events (`status IN (queued, deferred)` and `next_attempt_at <= now`) ordered by `priority DESC, created_at ASC, rowid ASC`.
4. Decide batching mode:
   - pressure mode is latched at the start of a tick when `force_batch` is set or the initial due queue exceeds the initial remaining budget;
   - otherwise batching applies when `remaining <= NIURA_BATCH_RESERVE`.
5. Single-card mode sends the head event. Batch mode takes up to `NIURA_BATCH_MAX` events of the same kind (the head's kind, i.e. the highest-priority lane first).
6. Deliver, then update rows, audit, and shred spools accordingly.

## Failure taxonomy

| Exception | Retryable | Behaviour |
| --- | --- | --- |
| `QuotaExceededError` | yes (at reset) | Mark day exhausted; defer events to reset without incrementing attempts. |
| `PermanentTransportError` | no | Fail immediately, shred spool. |
| `TransportError` (network, HTTP 429/5xx) | yes | Increment attempts; defer with exponential backoff; fail after `NIURA_MAX_ATTEMPTS`. |
| Unexpected exception | yes | Treated as `unexpected_transport_error`, retryable. |
| Missing spool file | no | Fail with `spool_missing`. |

Provider quota is detected in `ok:false` payloads, HTTP 4xx bodies, and error text containing `too many`, `quota`, `daily`, `limit`, `rate limit`, `exceeded`, or `häufig`.

## ZDR lifecycle

```mermaid
sequenceDiagram
    participant C as Client
    participant S as niura-gmaild
    participant D as SQLite (metadata)
    participant P as Spool 0600
    participant T as Transport
    C->>S: POST /v1/send
    S->>P: write payload (0600)
    S->>D: insert metadata + sha256 + size
    S->>T: render + send
    T-->>S: ok
    S->>P: zero-fill, fsync, unlink
    S->>D: status=sent, spool_name=NULL
    S->>S: audit (metadata only)
```

`AuditLog.log()` accepts arbitrary keyword arguments but only persists keys in `ALLOWED_FIELDS` (`event_id`, `kind`, `priority`, `sha256`, `size`, `status`, `transport`, `error_code`, `batch_id`, `count`, `reason`, `day`, `used`, `limit`, `http_status`), so content never reaches the audit log even by mistake.

## Digest format

A digest email contains:

- header card with count, sender, and a table of contents linking to `#niura-card-<event_id>`;
- one card per event, each wrapped in `<div id="niura-card-<event_id>" data-niura-card="<event_id>">`;
- per-card reply actions whose `mailto:` body includes `Kartu: <event_id>` so the inbound poller can route the owner's reply back to the right thread.

Single-card emails follow the `Capy request` card format exactly (label, sender line, title, LAPORAN body, option cards, `⭐ rekomendasi` marker, automatic "Isi sendiri" card, recommendation line, reply button).

## Security model

- Bind to loopback by default; `NIURA_API_TOKEN` gates every endpoint but `/healthz`.
- `hmac.compare_digest` for bearer token comparison.
- Body size capped at 4 MiB at HTTP and 2 MiB at payload level; request bodies rejected before reading when `Content-Length` exceeds the cap.
- All user text is HTML-escaped; inline markdown supports only `**bold**`, `` `code` ``, and `[text](https://…)`.
- State directory `0700`; spool/db/audit/token files `0600`.
- Secrets are `repr=False` fields and never included in responses, logs, or audit entries.
