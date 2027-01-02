# Operations guide

## Service layout

| Path | Purpose |
| --- | --- |
| `NIURA_HOME` (default `~/.capy/niura`, 0700) | State directory |
| `queue.db` (+ `-wal`, `-shm`) | SQLite WAL queue metadata (0600) |
| `spool/` (0700) | Temporary ZDR payload files (0600), shredded after delivery/failure |
| `audit.log` (+ `.1`, `.2`, …) | Metadata-only JSONL audit log (0600), rotated by size |
| `config.env` (optional, 0600) | Key=value config; env vars override it |
| `webapp_token` / `api_token` (optional, 0600) | Single-value secret files |

Run as a systemd user unit (`ops/systemd/niura-gmaild.service`) or directly with
`python3 bin/niura-gmaild`. Loopback only by default.

## Health & alerts

- `GET /healthz` — liveness: `ok`, version, uptime, transport, pending/failed counts, quota remaining/day/profile, worker summary (`errors_total`, `tick_age_s`, `stalled`), inbound summary (`last_poll_errors`, `last_poll_age_s`), alert codes.
- `GET /v1/alerts` — structured alert list (`code`, `severity`, `message`).
- `GET /v1/status` — queue by status/kind, quota snapshot, batch settings, worker last tick/result/errors, spool files/bytes, alerts. `niura-gmail-ctl status --brief` prints a one-line summary including `quota_profile`, `quota_day`, `worker_errors`, `worker_stalled`, `tick_age_s`, `inbound_errors`, and `inbound_age_s`. Add `--fail-on-alert` to exit 3 when `alerts` is non-empty (0 when clear), for HTTP and `--direct`.
- `niura-gmail-ctl quota --brief` prints one line (`quota=remaining/limit used=... day=... profile=... exhausted=...`); `niura-gmail-ctl uptime --brief` prints one line (version, uptime_s, transport readiness, pending/failed, quota, alerts, worker errors/stalled/tick age). Add `--fail-on-alert` to exit 3 when `alerts` is non-empty.
- `niura-gmail-ctl doctor` also checks `/v1/uptime` (`uptime` check: transport_ready/pending/failed/alerts), worker health (`worker` check: `stalled`/`tick_age_s`/`errors_total`), inbound poll health (`inbound` check: `last_poll_errors`/`last_poll_age_s`), and quota (`quota` check: exhausted/remaining/limit/profile/day). `doctor --brief` prints a one-line summary (`ok`, counts, `warn_names`, `fail_names`) for cron/logs. Add `--fail-on-warn` to exit 5 when any check is `warn` (fail still exits 1).
- `niura-gmail-ctl flush --wait --timeout 60` flushes then polls until pending is 0 (or timeout), reporting `pending`, `failed`, `timed_out`, and the initial flush result; works with HTTP and `--direct`. Add `--fail-on-timeout` to exit 2 when `timed_out=true` and `--fail-on-failed` to exit 4 when any event is `failed`.
- `niura-gmail-ctl replay --wait --timeout 60` replays failed/deferred events, triggers a flush, then polls until pending is 0 (or timeout), reporting `pending`, `failed`, `timed_out`, `replay`, and `flush`; works with HTTP and `--direct`; `--fail-on-timeout` exits 2 when `timed_out=true`; `--fail-on-failed` exits 4 when any event is `failed`. Add `--dry-run` to preview without changing the queue: reports `{dry_run: true, would_replay, replayed: [], skipped}` and skips `--wait`/flush; event rows and audit are untouched.
- `niura-gmail-ctl enqueue --wait --timeout 60` (also `mail`) enqueues, triggers a flush, then polls until the event is `sent`/`failed` or timeout, reporting `event_id`, `status`, `attempts`, `last_error`, `pending`, `timed_out`, and `enqueue`; works with HTTP and `--direct`; `--fail-on-timeout` exits 2 when `timed_out=true`; `--fail-on-failed` exits 4 when any event is `failed`.
- `GET /metrics` — Prometheus text: queue gauges, quota, `niura_build_info{version}`, `niura_quota_profile_info{profile}`, `niura_worker_errors_total`, `niura_worker_last_tick_age_seconds`, `niura_worker_stalled`, `niura_worker_in_flight`, `niura_worker_draining`, `niura_worker_last_tick_duration_seconds`, `niura_inbound_last_poll_errors`, `niura_inbound_last_poll_age_seconds`, spool, uptime, daemon start time, oldest pending age, last tick/sent timestamps, `niura_alert_state{code=...}`, HTTP request counters.

### Alert codes

| Code | Severity | Trigger | Action |
| --- | --- | --- | --- |
| `quota_exhausted` | info | Budget used or provider reported quota exhaustion | Expected under heavy traffic; queue defers to 08:00 UTC reset. Check `digest_emails` ratio; set `NIURA_QUOTA_PROFILE=workspace` (default 2000/day) or raise `NIURA_DAILY_LIMIT` only up to your Gmail plan limit. |
| `transport_unconfigured` | warning | No usable transport (missing OAuth token and Apps Script credentials, or transport init error) | Configure `~/.capy/gmail-oauth-token.json` or `NIURA_WEBAPP_URL` + `NIURA_WEBAPP_TOKEN`; run `niura-gmail-ctl doctor`. |
| `queue_stalled` | critical | Pending events older than `NIURA_STALL_SECONDS` (600) while quota is available and not exhausted | Check daemon logs, transport reachability, and `GET /v1/events?status=deferred`; `niura-gmail-ctl flush` to retry now. |
| `spool_high` | warning | Spool above 90% of `NIURA_MAX_SPOOL_FILES` or `NIURA_MAX_SPOOL_BYTES` | Investigate stalled delivery or raise limits (disk budget); new sends return `429 spool_full` once full. |
| `recent_failures` | warning | Events marked `failed` in the last hour | Inspect `last_error` via `/v1/events?status=failed`; fix transport/payload then `niura-gmail-ctl replay --status failed` while spools remain. `spool_decrypt_failed` means an encrypted spool file failed its HMAC check (tampered/corrupted) and was shredded; re-enqueue the card if needed. |
| `worker_errors` | warning | `QueueWorker` tick exception in the last 15 minutes (`worker.errors_total` > 0) | Inspect `worker.last_error` in `/v1/status` or `/metrics` `niura_worker_errors_total`; check storage/disk/transport health; the worker keeps retrying on the next tick. |
| `worker_stalled` | critical | Last worker tick older than `max(60s, 10 * NIURA_TICK_SECONDS)` | Worker thread is hung or blocked; check daemon logs, disk/storage latency, and restart the unit if ticks do not resume. Metric: `niura_worker_last_tick_age_seconds`. |

Daemon logs alert transitions (`alerts raised` / `alerts cleared`) without content.

## Post-deadline / long-running maintenance

Once the gateway is live, run a light periodic routine (no content is ever stored):

- **Monitor**: `GET /v1/uptime` (compact JSON for dashboards: version, uptime, transport readiness, account/quota profile, pending/failed, quota, alert codes, provider errors, last inbound poll including `last_poll_age_s`) and `GET /healthz` for liveness. `niura-gmail-ctl uptime` wraps the same summary.
- **Weekly audit**: `bash ops/audit-zdr.sh` checks directory/file modes (0700/0600), leftover spool files, secret scan of repo/log/journal, git-tracked credentials, and metadata-only SQLite schema; record results in `docs/audit-zdr.md`.
- **Periodic verification**: `python3 ops/live_sweep.py --expect-version <X.Y.Z>` (read-only sweep of every documented GET endpoint + icons + `/metrics` + version consistency across 5 sources; `--json` for machines, exit 0/1), `python3 ops/resilience_test.py`, `python3 ops/load_test.py --events 300 --burst 50 --port 8798` (add `--spool-key` to exercise encrypted spool + ZDR checks), `python3 ops/oauth_e2e.py --check`, `python3 ops/uptime-report.py`; evidence goes to `docs/RESILIENCE.md` + `docs/audit-zdr.md`.
- **Audit retention**: set `NIURA_AUDIT_RETENTION_DAYS` (e.g. 30) to prune rotated `.N` backups; the active `audit.log` is never deleted. `NIURA_AUDIT_MAX_BYTES`/`NIURA_AUDIT_BACKUPS` bound disk use.
- **Quota profile**: consumer default 480/day; Workspace `NIURA_QUOTA_PROFILE=workspace` (2000/day) or explicit `NIURA_DAILY_LIMIT`; `/v1/info` `limits.quota_profile` confirms what the daemon loaded.
- **Panel**: `/panel` shows quota history and recent metadata audit; auto-refresh is selectable and Export buttons download status/uptime/audit JSON.

## Capacity limits

- `NIURA_MAX_SPOOL_FILES` (default 5000) and `NIURA_MAX_SPOOL_BYTES` (default 128 MiB): enqueue returns HTTP `429 {"error":"spool_full"}` when exceeded. Slots free automatically after send/fail shred.
- `NIURA_SPOOL_KEY_FILE` (default empty = plaintext 0600 spool): optional at-rest spool encryption (AES-256-CTR + HMAC-SHA256 encrypt-then-MAC, key file 0600 ≥32 bytes / 64 hex). Files are written as `.enc`; plaintext `.json` files remain readable during migration; tampered payloads fail with `spool_decrypt_failed` and are shredded. See [ZDR.md](ZDR.md). `niura-gmail spool-key init [--path FILE]` generates a fresh 0600 key (64 hex, never prints it, refuses to overwrite existing files) and prints the `NIURA_SPOOL_KEY_FILE=...` line plus restart/doctor steps; `niura-gmail spool-key status [--json]` reports key path/mode/validity and daemon `spool_encrypted` state (`state=disabled|enabled|configured_not_active|invalid`, exit 1 on invalid) without printing the key. `niura-gmail-ctl doctor` reports the `spool_encryption` check; `GET /metrics` exposes `niura_spool_encrypted`.
- Payload cap: 2 MiB validated; HTTP body cap 4 MiB (`413`).
- `NIURA_MAX_ATTEMPTS` (5), `NIURA_BACKOFF_BASE` (30 s), `NIURA_BACKOFF_MAX` (3600 s).

## Graceful drain on stop/restart

On `SIGTERM`/`SIGINT` (including `niura-gmail stop` and `restart`), the daemon stops
scheduling new worker ticks, marks itself draining, and keeps the HTTP API answering
while it waits up to `NIURA_DRAIN_SECONDS` (default 8 s, 0–120, `0` disables) for an
in-flight worker tick to finish. Only then does it shut down the HTTP server and exit 0.

- Logs: `received signal 15, draining and shutting down`, then `draining worker (in_flight=true timeout=8.0s)`, `drain complete: in-flight tick finished`, or `drain timeout after 8.0s with a tick still in flight`; final `niura-gmaild stopped`.
- API trigger: `curl -sS -X POST http://127.0.0.1:8790/v1/drain -H 'Content-Type: application/json' -d '{}'` returns `202 {"ok":true,"draining":true}` and logs `drain requested via API, shutting down`; useful in containers/PID 1 where no signal is delivered or from remote tooling. Repeated calls are idempotent while the daemon is still reachable.
- CLI trigger: `niura-gmail-ctl drain --wait 15 [--interval 0.2]` sends `POST /v1/drain` and polls `/healthz` until the daemon stops, printing `{ok, draining, stopped, waited_s}`; exit 0 when stopped, exit 2 on timeout (daemon still alive) or unreachable, exit 1 when the endpoint rejects (`drain_unavailable`, auth). `--wait 0` triggers only and returns immediately.
- Observability while draining: `GET /healthz` returns `"draining": true` and `"worker": {..., "in_flight": true, "draining": true}`; `/v1/status` and `/v1/uptime` expose `worker.in_flight` and `worker.draining`; `/metrics` adds `niura_worker_in_flight` and `niura_worker_draining`.
- `niura-gmail stop --wait` defaults to 10 s (> 8 s drain). If the drain window exceeds the stop wait, stop force-kills the process and reports `"forced": true`; pass `--wait 20` when using slow transports.

## Audit log rotation

- `NIURA_AUDIT_MAX_BYTES` (default 1 MiB, 0 disables rotation) and `NIURA_AUDIT_BACKUPS` (default 3).
- `NIURA_AUDIT_RETENTION_DAYS` (default 0 = disabled): rotated audit backups (`audit.log.N`) older than N days are deleted on startup and after each rotation/log write; the active `audit.log` is never deleted.
- When the next line would exceed the limit, `audit.log` rotates to `audit.log.1`, older backups shift up to `.N`, and a fresh 0600 file is opened. If `NIURA_AUDIT_BACKUPS=0` the file is truncated in place.
- Rotation never touches the spool; only metadata lives in the audit log.

## Orphan spool cleanup

Spool files are normally shredded on send/fail, but a crash between spool write
and DB insert can leave an unreferenced file. The daemon sweeps orphans every
`NIURA_ORPHAN_SWEEP_SECONDS` (default 60 s, 0 disables) on worker ticks,
shredding files older than `NIURA_ORPHAN_GRACE_SECONDS` (default 300 s) and
auditing `shred` with `reason=orphan_cleanup`. Manual run:

```bash
niura-gmail spool cleanup            # uses grace from config
niura-gmail spool cleanup --grace 0  # immediate
niura-gmail spool cleanup --dry-run --grace 0   # preview only: reports would_shred / would_free_bytes, deletes nothing, no audit entry
curl -sS -X POST http://127.0.0.1:8790/v1/spool/cleanup -H 'Content-Type: application/json' -d '{"grace_seconds": 60}'
curl -sS -X POST http://127.0.0.1:8790/v1/spool/cleanup -H 'Content-Type: application/json' -d '{"grace_seconds": 60, "dry_run": true}'
```

## Docker

```bash
docker compose up -d --build
# state lives in the niura-data volume at /data/niura; put 0600 config.env /
# token.json / router.env there (or mount as read-only secrets).
```

The image runs as non-root (uid 10001), read-only rootfs, 256 MiB memory limit,
healthcheck against `/healthz`. Expose only to loopback (`127.0.0.1:8790`).

## Monitoring examples

- `examples/prometheus-scrape.yml` — scrape snippet for `/metrics`.
- `examples/grafana-dashboard.json` — dashboard for queue, quota, alerts, pending/oldest age, spool, uptime.
- `packaging/windows/install-task.ps1` — Windows Scheduled Task installer (logon trigger, restart on failure).

## ZDR verification

```bash
niura-gmail-ctl doctor --json
ops/audit-zdr.sh          # if present in your checkout
```

Expected: `NIURA_HOME` 0700, spool dir 0700, spool files 0600, `queue.db`/`audit.log` 0600, zero spool files after flush, audit entries limited to metadata fields (`ts`, `action`, `event_id`, `kind`, `priority`, `sha256`, `size`, `status`, `transport`, `error_code`, `batch_id`, `reason`, `day`, `used`, `limit`, `http_status`).

## Transport switching

1. **Apps Script fallback** — set `NIURA_WEBAPP_URL` + `NIURA_WEBAPP_TOKEN` (or `~/.capy/mail.env` `GMAIL_WEBAPP_URL` + `webapp_token` file).
2. **Gmail API primary** — put `{client_id, client_secret, refresh_token}` in `~/.capy/gmail-oauth-token.json` (0600) or point `NIURA_OAUTH_TOKEN` at it. `NIURA_TRANSPORT=auto` prefers Gmail API when the token exists.
3. `niura-gmail-ctl doctor` shows the active transport and warns on mock/unconfigured.

## Upgrading (maintenance-aware)

Use the deploy script, which writes the maintenance flag, waits for `/healthz` OK, removes the flag, and probes once afterwards:

```bash
ops/deploy.sh            # fetch main, sync app, maintenance flag, restart, wait /healthz, probe
niura-gmail-ctl doctor
```

Manual equivalent when `ops/deploy.sh` is not usable:

```bash
touch ~/.capy/autoloop/niura-maintenance.flag
systemctl --user restart niura-gmaild.service
# wait until GET /healthz returns ok, then:
rm -f ~/.capy/autoloop/niura-maintenance.flag
```

Queue rows and spool files survive restarts; deferred events are picked up at their next attempt time. Probes taken while the flag is present (stale flags >600 s ignored) count as planned maintenance in `ops/uptime-report.py`, not as downtime; see [UPTIME.md](UPTIME.md).

## Release verification checklist

Run from a clean checkout of the release tag:

```bash
python3 -m unittest discover -s tests                       # unit tests (hermetic, no network)
python3 ops/determinism_test.py --build --run --events 30   # byte-identical builds + runs
python3 ops/verify_release.py --version <X.Y.Z> --download  # assets, sha256, contents, binary --version
python3 ops/release_smoke.py \
  --linux-archive niura-gmail-<X.Y.Z>-linux-x86_64.tar.gz \
  --windows-archive niura-gmail-<X.Y.Z>-windows-x86_64.zip --version <X.Y.Z>   # smoke from downloaded release archives
python3 ops/app_lifecycle_test.py --archive2 <tar.gz>       # install A/B (--force), start/stop/switch, data kept
bash ops/audit-zdr.sh                                       # secret scan + ZDR/audit schema checks
```

`ops/release_smoke.py` always tests the downloaded archives, not a local build: it extracts the Linux tarball, checks required files, runs `--version` for `niura-gmaild`, `niura-gmail`, and `niura-gmail-ctl`, starts the extracted daemon on an ephemeral port with an isolated `NIURA_HOME` and mock transport, verifies `/healthz`, sends one event, confirms the ZDR spool is empty, stops it with SIGTERM (rc 0, no traceback), then runs the **API drain end-to-end** check (`linux_api_drain_e2e`: fresh isolated daemon from the extracted archive — `/healthz` shows `draining:false`, `worker.in_flight:false`, `worker.draining:false`, `last_tick_duration_s` non-null after the first tick; `POST /v1/drain` → HTTP 202 `{"ok":true,"draining":true}`; process exits 0; log contains `drain requested via API, shutting down` + `niura-gmaild stopped`, no traceback), then the **panel dry-run end-to-end** check (`linux_panel_dryrun_e2e`: fresh isolated daemon from the extracted archive with `NIURA_DAILY_LIMIT=1` — one event sent, second event deferred; `/panel` 200 and contains `#dryRunOut`, `dryRunText`, `dryRun`, `Dry-run replay`, `Dry-run cleanup`, `Object.assign({dry_run: true}`, `would_replay`, `would_shred`, `no changes made`; an orphan spool file is planted; `POST /v1/replay {statuses:["failed","deferred"], dry_run:true}` → `would_replay` = the deferred event, `replayed: []`; `POST /v1/spool/cleanup {dry_run:true, grace_seconds:0}` → `would_shred: 1`, `would_free_bytes` = orphan size, `orphaned_removed: 0`; `audit.log` sha256 identical before/after, orphan file still present, queue by_status and `spool_files` unchanged, clean exit 0 without traceback), then the **CLI drain end-to-end** check (`linux_cli_drain_e2e`: fresh isolated daemon from the extracted archive with `NIURA_DRAIN_SECONDS=3`; `bin/niura-gmail-ctl --url http://127.0.0.1:PORT drain --wait 10 --interval 0.1` → rc 0 and JSON `{ok:true, draining:true, stopped:true, waited_s>=0}`; daemon exits 0; log contains `drain requested via API, shutting down` + `niura-gmaild stopped`; no traceback), then the **CLI brief end-to-end** check (`linux_cli_brief_e2e`: fresh isolated daemon from the extracted archive with `NIURA_TICK_SECONDS=1`; waits for `worker.last_tick_duration_s` non-null; runs `bin/niura-gmail-ctl --url http://127.0.0.1:PORT status --brief --fail-on-alert` and `uptime --brief --fail-on-alert` → rc 0, single-line output containing `version=<v>`, `spool_encrypted=false`, `draining=false`, `alerts=none`, and `last_tick_duration_s=<numeric>` (not `-`); daemon exits 0 without traceback), then the **encrypted spool end-to-end** check (`NIURA_SPOOL_KEY_FILE` 0600: `.enc` + `NIURAENC1` magic, ciphertext without plaintext marker, `spool_encrypted=true` in `/v1/status` + `/v1/info`, `encrypted=true` in `/v1/spool`, `doctor spool_encryption` enabled, restart with mock transport drains it and leaves audit clean), the **encrypted spool tamper** check (`linux_encrypted_spool_tamper_e2e`: 2 `.enc` events, 1 byte tamper → restart mock → 1 failed `spool_decrypt_failed` + shred, 1 sent, spool empty, audit clean), and checks the Windows zip contains every required module/launcher/doc/ops/packaging file with the matching version plus `windows_shortcut_script` (`install-shortcut.ps1` tokens, ICO magic, `niura-gmail-app.pyw` launcher). Both the `Release` and `Ops checks` workflows run it.

Post-deploy live check: `python3 ops/live_sweep.py --expect-version <X.Y.Z>` must print `live sweep: PASS (21/21 passed, version=<X.Y.Z>)` (HTTP 200 + required JSON keys + `draining`/`worker.in_flight`/`worker.draining` + Prometheus headers + icons + version match across `/healthz`, `/v1/info`, `/v1/status`, `/v1/uptime`, `/metrics`). It is strictly read-only (GET only; never calls `/v1/drain`).

Optional: `python3 ops/resilience_test.py` (controlled chaos: kill -9, 429 spool + restart, audit rotation, deferred across restart, encrypted spool + tamper → `spool_decrypt_failed` + shred) and `python3 ops/oauth_e2e.py --check` (live token + profile check, no email sent).

## Safe owner-mail switch

```bash
python3 tools/switch_owner_mail.py status
python3 tools/switch_owner_mail.py enable    # marker ~/.capy/niura/owner-mail-via-niura (0600) + ~/.capy/bin/owner-mail-niura
python3 tools/switch_owner_mail.py disable   # rollback; owner-mail.py is never modified
```
