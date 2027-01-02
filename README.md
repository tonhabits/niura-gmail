# Niura Gmail

**Self-hosted, Gmail-native email routing gateway.** Niura Gmail sits between your agents/scripts and the Gmail account you own: it queues every outbound "card", enforces your own daily quota with a precision governor, batches cards into digests under pressure, retries with backoff, and guarantees **ZDR (zero data retention)** — email content never survives on disk after delivery.

- **Zero dependencies.** Python 3.9+ standard library only, SQLite (WAL) for queue metadata.
- **Quota you control.** Daily send budget with reset at 08:00 UTC (midnight Pacific), never exceeding Google's consumer limits (default 480/day).
- **Priority lanes.** `request` (30) > `report` (20) > `summary` (10), FIFO within a lane.
- **Idempotent.** `dedupe_key` makes every enqueue safe to retry.
- **Digest batching.** When the queue exceeds the remaining budget (or the quota day is near exhaustion), several cards are merged into one anchored digest email.
- **ZDR by design.** Payload lives only in a temporary `0600` spool and is overwritten with zeros + unlinked after send; the audit log is metadata only (SHA-256, size, status, time). Optional at-rest spool encryption (`NIURA_SPOOL_KEY_FILE`, AES-256-CTR + HMAC-SHA256 encrypt-then-MAC) is available for queued payloads; its state is visible in `/v1/status` (`spool_encrypted`), `status --brief` (`spool_encrypted=true|false`) and the panel ZDR spool card.
- **Pluggable transports.** Apps Script web-app fallback ships in Phase 1; Gmail API OAuth (`users.messages.send` with native threading + labels) lands in Phase 2.
- **Licensed Apache-2.0.** Contributions welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

<p align="center">
  <img src="docs/assets/icon-256.png" alt="Niura Gmail icon" width="112" height="112">
</p>

![Niura Gmail pipeline animation: enqueue → priority queue → quota governor → Gmail API → ZDR shred](docs/assets/demo.gif)

*Animated overview of a card's path through Niura Gmail (`docs/assets/demo.gif`, 298 KB); short clip: [docs/assets/demo.webm](docs/assets/demo.webm). Icon: [docs/assets/icon.svg](docs/assets/icon.svg) · PNG 256/512 · Windows `.ico` in `docs/assets/`.*

## Visual tour

**Routing flow (animated SVG)** — `docs/assets/flow.svg`:

![Niura Gmail routing flow: agents/scripts → queue + spool → niura-gmaild → Gmail](docs/assets/flow.svg)

**Live status and local panel** — captured from production v1.59.0 (`status/uptime/quota/doctor --brief`, including `spool_encrypted=false`) and the read-only `/panel` (ZDR card shows the `at-rest encryption` badge):

![Niura Gmail live status, uptime, quota and doctor brief output](docs/assets/status-terminal.png)

![Niura Gmail local control panel: health, quota, queue, alerts, labels, ZDR spool, quota history, audit and events](docs/assets/panel.png)

The panel shows active alerts as full-width banners with a severity badge, an action hint, a copy-ready command and a **Copy** button (v1.55.0). Example with a real `quota_exhausted` alert on an isolated mock daemon (`NIURA_DAILY_LIMIT=1`):

![Niura Gmail panel showing a quota_exhausted alert banner with copy-ready command and Copy button](docs/assets/panel-alert.png)

**Native desktop app** — `niura-gmail-desktop` (GTK3/WebKit2 window, no console, embedded icon):

![Niura Gmail desktop app window showing the local panel and app icon](docs/assets/desktop-app.png)

The header bar exposes Reload, Copy URL, Logs, **Versions** (list/switch/rollback installed versions; user data stays in `$NIURA_HOME`) and Restart:

![Niura Gmail Versions dialog listing installed versions with Switch and Rollback buttons](docs/assets/desktop-versions.png)

**Short clip (WebM)** — `docs/assets/demo.webm` (2.2 s, 18 KB):

<video controls muted loop playsinline width="720" src="docs/assets/demo.webm"></video>

[docs/assets/demo.webm](docs/assets/demo.webm) · [docs/assets/demo.gif](docs/assets/demo.gif) · [docs/QUALITY.md](docs/QUALITY.md) — checklist pengalaman inti produk utama + bukti per siklus.

## Deterministic app (`niura-gmail`)

`niura-gmail` is a self-managing deterministic app on top of the daemon:

```bash
./bin/niura-gmail quickstart                  # check setup, start daemon, print panel URL + ready sample card
./bin/niura-gmail quickstart --desktop        # same, then open the native desktop window
./bin/niura-gmail start                       # background daemon + pidfile/log
./bin/niura-gmail status                      # daemon, transport, quota, queue, alerts
./bin/niura-gmail panel --start               # local HTML panel at http://127.0.0.1:8790/panel
./bin/niura-gmail desktop                     # native desktop app window (GTK/WebKit2, no console)
./bin/niura-gmail oauth start --client-json client.json   # native Desktop OAuth -> token.json (0600)
./bin/niura-gmail labels                      # Niura/Request, Niura/Summary, Niura/Daily
./bin/niura-gmail versions list|install|switch|reinstall|rollback
./bin/niura-gmail spool status|purge          # ZDR spool control
./bin/niura-gmail spool-key init              # generate optional 0600 spool encryption key (never overwrites)
./bin/niura-gmail spool-key status            # key file + daemon spool_encrypted state (never prints key)
./bin/niura-gmail stop
```

- **Deterministic**: no RNG in routing/IDs/output (the only runtime key generation is `spool-key init` using `ssl.RAND_bytes`); event IDs = SHA-256 of canonical payload + dedupe key, batch IDs = hash of event IDs, MIME Message-ID/boundary = content hash, stable ordering, audit timestamps from injected clock, reproducible builds (`SOURCE_DATE_EPOCH`).
- **Native Gmail services**: labels `Niura/*`, threads via `thread_key`, drafts (`--draft`), reply routing via `outbound_refs` + inbound poller.
- **Desktop app, no console**: `bin/niura-gmail-desktop` (or the installed **Niura Gmail** application-menu entry) starts the daemon when needed and opens the panel in a native GTK/WebKit2 window with the app icon; the header bar shows desktop/daemon version + transport and offers **Reload**, **Copy URL**, **Copy diagnostics** (versions, transport, `spool_encrypted`, paths — no secrets), **Logs** (tail dialog), **Versions** (list/switch/rollback installed versions; data stays in `$NIURA_HOME`) and **Restart** (with confirmation). Failures are logged to `$NIURA_HOME/logs/desktop.log` and shown in a dialog. On Windows, run `packaging\windows\install-shortcut.ps1 -AppDir <extracted zip>` to create Desktop/Start Menu shortcuts (pythonw, no console, `icon.ico`), or double-click `niura-gmail-app.pyw` directly (runs under `pythonw`) / use the Edge app-window fallback.
- **Self-managing versions**: installed copies under `$NIURA_HOME/versions/<ver>/` with `current` pointer; data (queue, spool, audit, token) stays in `$NIURA_HOME` root.
- **Multi-account profiles**: `niura-gmail profiles create work`, then `niura-gmail --profile work oauth start|start|status` (or `NIURA_PROFILE=work` for daemon/ctl) — each profile has its own isolated `NIURA_HOME` (queue, spool, audit, token, historyId).
- Docs: [docs/APP.md](docs/APP.md), [docs/USER-GUIDE.md](docs/USER-GUIDE.md), [docs/DETERMINISM.md](docs/DETERMINISM.md).

## Quick start

### One-line install (Linux x86_64)

```bash
curl -fsSL https://raw.githubusercontent.com/tonhabits/niura-gmail/main/install.sh -o install.sh
bash install.sh          # verifies SHA-256, installs latest release into ~/.niura-gmail, launchers in ~/.local/bin
# pin a version: NIURA_VERSION=1.8.0 bash install.sh
```

`install.sh` uses the deterministic version manager (`versions install --force`), so upgrades, rollbacks and `versions switch` keep your data (`queue.db`, spool, audit, token) in `$NIURA_HOME`. It also installs the `niura-gmail-desktop` launcher, the `niura-gmail.desktop` application entry, and the `niura-gmail` icons (PNG 256/512 + SVG) into your user icon theme, so double-clicking **Niura Gmail** in the app menu opens the native desktop window without a terminal. Requirements: Python 3.9+ and `curl` or `wget` (the desktop window uses system GTK3/WebKit2 when present; otherwise it falls back to an app-style browser window).

### Container image (GHCR)

```bash
docker pull ghcr.io/tonhabits/niura-gmail:latest
docker run -d --name niura-gmail -p 127.0.0.1:8790:8790 \
  -v niura-data:/data/niura ghcr.io/tonhabits/niura-gmail:latest
```

The image runs as non-root uid 10001, reads `/data/niura` for state/OAuth token, and exposes `/healthz` on port 8790. Images are published on every `v*` release tag by `.github/workflows/ghcr.yml`.

With Compose (read-only rootfs, non-root, `cap_drop: ALL`, 256 MB):

```bash
docker compose up -d --build
curl -s http://127.0.0.1:8790/v1/uptime
```

See `examples/README.md` for the dependency-free Python client (`examples/client.py`) and agent-framework tool wrapper pattern.

### Guided quickstart

```bash
./bin/niura-gmail quickstart          # or: niura-gmail quickstart
./bin/niura-gmail quickstart --json   # machine-readable checks + sample card
./bin/niura-gmail quickstart --no-start
./bin/niura-gmail quickstart --desktop  # also launch the native desktop window (detached)
```

`quickstart` checks Python (≥3.9) and `$NIURA_HOME` writability, starts the daemon when it is not running, prints the panel URL and desktop launcher, and prints a ready-to-send sample card (`niura-gmail-ctl enqueue ... --dedupe-key quickstart-hello` + `niura-gmail-ctl flush`). It never sends the sample automatically. With `--desktop` it also launches `niura-gmail-desktop` detached (JSON reports `desktop: {requested, available, launched, pid, interpreter, error}`); on Windows it prefers `pythonw.exe` next to the running interpreter so no console window appears (fallback `sys.executable`), and on a headless Linux host it exits 1 with `desktop_launch_failed` / `no_display` instead of failing silently.

### From source

```bash
git clone https://github.com/tonhabits/niura-gmail
cd niura-gmail

# 1. Start the daemon (mock transport, local only)
NIURA_TRANSPORT=mock NIURA_HOME=$HOME/.capy/niura python3 bin/niura-gmaild
# -> listening on http://127.0.0.1:8790

# 2. Enqueue a card (from another shell)
python3 bin/niura-gmail-ctl enqueue --sender "Capy Agent · niura-gmail-core(1)" \
    --kind request --title "Pick the next step" \
    --body-file report.md --options-json options.json \
    --recommendation "Option 1" --dedupe-key turn-1

# 3. Look at the queue and flush explicitly
python3 bin/niura-gmail-ctl status
niura-gmail-ctl status --brief   # one-line summary incl. worker_errors, worker_stalled, tick_age_s (--fail-on-alert exits 3 when alerts present)
python3 bin/niura-gmail-ctl quota   # add --brief for a one-line summary
python3 bin/niura-gmail-ctl flush
```

Run the whole test suite (251 tests, stdlib `unittest`, no network):

```bash
python3 -m unittest discover -s tests -v
```

## Transports

| Mode | When to use | Notes |
| --- | --- | --- |
| `auto` (default) | Production | Prefers Gmail API when `~/.capy/gmail-oauth-token.json` exists, then Apps Script when credentials exist, otherwise `unconfigured`. |
| `gmail_api` | Primary | OAuth refresh token → `users.messages.send` + native `threadId` + labels `Niura/Request`, `Niura/Summary`, `Niura/Daily`. See [docs/GMAIL-API.md](docs/GMAIL-API.md). |
| `apps_script` | Fallback | POSTs `{token, subject, html, text, fromName}` to your Apps Script web app (same wire protocol as `owner-mail.py`). |
| `mock` | Tests / demos | Captures emails in memory, never sends. |
| `none` | Disable delivery | Everything stays queued. |

Credentials are read from the environment, a `0600` `config.env` in `NIURA_HOME`, or `0600` token files (`webapp_token`, `api_token`). Secrets never appear in `repr()`, logs, audit entries, or API responses.

## HTTP API (127.0.0.1:8790)

| Method & path | Description |
| --- | --- |
| `POST /v1/send` | Enqueue an event. Returns `202` (`200` on dedupe hit) with `{id, status, duplicate, priority}`. |
| `POST /v1/flush` | Process due events now (`{max_batches?: int}`). |
| `POST /v1/replay` | Requeue `failed`/`deferred` events that still have a spool payload (`{ids?: [], statuses?: [], dry_run?: false}`); `dry_run: true` previews `would_replay`/`skipped` without changing the queue. |
| `POST /v1/drain` | Graceful drain without an OS signal: stops new ticks, waits for the in-flight tick (up to `NIURA_DRAIN_SECONDS`), then shuts down and exits 0 (`202 {ok, draining:true}`). |
| `GET /v1/status` | Queue counts, quota snapshot, transport, worker state. |
| `GET /v1/info` | Version, transport readiness, limits and feature flags (gmail_api, fallback, labels). |
| `GET /v1/events` | Metadata-only event listing (`?status=sent&kind=request&limit=100`). |
| `GET /v1/quota` | Current quota day snapshot. |
| `GET /v1/quota/history` | Per-day quota usage history (`?limit=7`, max 90). |
| `GET /v1/audit` | Recent metadata-only audit entries (`?limit=50&action=sent`, max 500). |
| `GET /v1/uptime` | Compact read-only monitor summary (version, uptime, transport, profile, queue, quota, alerts, inbound poll). |
| `GET /healthz` | Liveness probe (never requires auth; `503` if storage fails). |
| `GET /metrics` | Prometheus text exposition. |
| `GET /v1/alerts` | Active alert codes (`quota_exhausted`, `transport_unconfigured`, `queue_stalled`, `spool_high`, `recent_failures`, `worker_errors`, `worker_stalled`). |
| `GET /v1/labels` | `Niura/Request`, `Niura/Summary`, `Niura/Daily` presence. |
| `GET /v1/spool` | ZDR spool files, bytes, limits. |
| `POST /v1/spool/purge` | Shred all pending spool payloads (events → `failed`, `spool_purged`). |
| `POST /v1/spool/cleanup` | Shred unreferenced orphan spool files older than grace (also automatic on ticks). |
| `GET /panel` | Self-contained local HTML panel (auto-refresh selectable, JSON export status/uptime/audit, event status/kind filters). |

Set `NIURA_API_TOKEN` to require `Authorization: Bearer <token>` on every endpoint except `/healthz`.

`POST /v1/send` body:

```json
{
  "sender": "Capy Agent · niura-gmail-core(1)",
  "kind": "request",
  "title": "Pick the next step",
  "context": "### Report\n- shipped queue\n- next: OAuth",
  "options": [
    {"title": "Gmail API OAuth", "detail": "Primary transport via users.messages.send", "recommend": true},
    {"title": "Load test", "detail": "Simulate 1,000 events/day"}
  ],
  "recommendation": "Option 1",
  "dedupe_key": "turn-2026-12-30",
  "thread_key": "niura-gmail-core",
  "draft": false
}
```

`kind` is one of `request`, `summary`, `report`. `priority` (0–1000) defaults to 30 / 10 / 20 respectively. `thread_key` reuses the Gmail thread of the last message sent with that key; `draft: true` creates a Gmail draft instead of sending (no quota consumed). Raw HTML is also accepted via `html` + `text`; the card renderer stays compatible with the `Capy request` style (label, LAPORAN body, option cards, automatic "Isi sendiri" card, reply button).

## Architecture

```mermaid
flowchart LR
    A[Agent / script] -->|POST /v1/send| B[niura-gmaild HTTP API]
    B --> C[(SQLite WAL metadata)]
    B --> S[0600 spool payload]
    W[Queue worker] --> C
    W --> S
    W --> Q{Quota governor}
    Q -->|under budget| T[Transport]
    Q -->|pressure| D[Digest renderer]
    D --> T
    T -->|Apps Script / Gmail API| G[Owner Gmail]
    W -->|zero-fill + unlink| S
    W --> M[Metadata audit log]
```

- **SQLite** stores identifiers, `dedupe_key`, `kind`, `priority`, `status` (`queued`/`sent`/`failed`/`deferred`), `payload_sha256`, `payload_size`, `attempts`, timestamps, `last_error`, `batch_id`. It never stores subject, body, or options.
- **Spool** (`NIURA_HOME/spool`, dir `0700`, files `0600`) holds one JSON payload per queued event until delivery, then is overwritten with zeros and unlinked.
- **Quota governor** tracks sends per quota day (`now - 08:00 UTC`), returns `quota` snapshots, and marks the day exhausted when the provider rejects for quota (`Too many`/`quota`/`daily`/`limit`); affected events are deferred to the next reset without burning attempts.
- **Retry** uses exponential backoff (`NIURA_BACKOFF_BASE * 2^(attempts-1)`, capped at `NIURA_BACKOFF_MAX`) up to `NIURA_MAX_ATTEMPTS`; permanent errors (`4xx`, invalid payload) fail immediately.
- **Batching** triggers when `force_batch`, when remaining budget ≤ `NIURA_BATCH_RESERVE`, or when the due queue is larger than the remaining budget. Cards of the same kind are merged up to `NIURA_BATCH_MAX` per digest with per-card anchors (`#niura-card-<id>`) and a table of contents.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full design, [docs/APP.md](docs/APP.md) for the deterministic app, [docs/USER-GUIDE.md](docs/USER-GUIDE.md) for end-user steps, [docs/INTERNALS.md](docs/INTERNALS.md) for the state machine, [docs/API.md](docs/API.md) for field-level reference, and [docs/ZDR.md](docs/ZDR.md) + [docs/oauth-setup.md](docs/oauth-setup.md) for ZDR and OAuth onboarding.

## CLI

`niura-gmail-ctl` talks to the daemon over HTTP (`--url` or `NIURA_URL`), or writes directly to local storage with `--direct`:

```bash
niura-gmail-ctl enqueue --kind request --title "..." --body-file report.md --options-json opts.json
niura-gmail-ctl enqueue --wait --timeout 60 --kind request --title "..." --body "..."   # flush + wait until sent/failed
niura-gmail-ctl status
niura-gmail-ctl quota
niura-gmail-ctl uptime   # add --brief for a one-line summary (--fail-on-alert exits 3)
niura-gmail-ctl audit --limit 20 --action sent
niura-gmail-ctl events --status sent --kind request --limit 20
niura-gmail-ctl flush --max-batches 5
niura-gmail-ctl flush --wait --timeout 60   # poll until pending=0 or timeout (--fail-on-timeout exits 2, --fail-on-failed exits 4)
niura-gmail-ctl replay --status failed
niura-gmail-ctl replay --dry-run --status failed   # preview would_replay without changing the queue
niura-gmail-ctl replay --wait --timeout 60   # replay, flush, poll until pending=0/timeout
niura-gmail-ctl drain --wait 15   # POST /v1/drain, then poll /healthz until the daemon stops (exit 2 on timeout)
niura-gmail-ctl doctor --json   # full check list as JSON
niura-gmail-ctl doctor --brief  # one-line summary for cron/logs (--fail-on-warn exits 5)
```

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `NIURA_HOME` | `~/.capy/niura` | State directory (`queue.db`, `spool/`, `audit.log`, `config.env`). |
| `NIURA_HOST` / `NIURA_PORT` | `127.0.0.1` / `8790` | Bind address. |
| `NIURA_DAILY_LIMIT` | `480` (consumer) / `2000` (workspace) | Emails per quota day. Explicit value always overrides the profile default. |
| `NIURA_QUOTA_PROFILE` | `consumer` | `consumer` (default 480/day) or `workspace` (default 2000/day). Reported in `/v1/info` `limits.quota_profile`. |
| `NIURA_RESET_UTC_HOUR` | `8` | Quota day reset hour (midnight Pacific). |
| `NIURA_BATCH_MAX` | `8` | Max cards per digest email. |
| `NIURA_BATCH_RESERVE` | `60` | Remaining budget at which digest batching kicks in. |
| `NIURA_FORCE_BATCH` | `false` | Always batch when multiple cards are due. |
| `NIURA_MAX_ATTEMPTS` | `5` | Attempts before an event is marked `failed`. |
| `NIURA_BACKOFF_BASE` / `NIURA_BACKOFF_MAX` | `30` / `3600` | Backoff seconds. |
| `NIURA_TICK_SECONDS` | `5` | Worker poll interval. |
| `NIURA_DRAIN_SECONDS` | `8` | Graceful drain window on stop/restart: waits for an in-flight worker tick to finish before shutting down (`0` disables, max 120). |
| `NIURA_TRANSPORT` | `auto` | `auto`, `apps_script`, `gmail_api`, `mock`, `none`. |
| `NIURA_OAUTH_TOKEN` | `~/.capy/gmail-oauth-token.json` | OAuth refresh-token JSON for Gmail API transport. |
| `NIURA_ROUTER_WEBHOOK` | — | Reply-router webhook URL for the inbound poller. |
| `NIURA_POLL_SECONDS` | `60` | Inbound poll interval in the daemon. |
| `NIURA_POLL_QUERY` | unread Niura labels | Gmail search query for inbound replies. |
| `NIURA_MAX_SPOOL_FILES` / `NIURA_MAX_SPOOL_BYTES` | `5000` / `128 MiB` | Spool capacity limits (`429 spool_full`). |
| `NIURA_SPOOL_KEY_FILE` | _(empty = plaintext 0600)_ | Optional at-rest spool encryption (AES-256-CTR + HMAC-SHA256; key file 0600 ≥32 bytes/64 hex); tamper → `spool_decrypt_failed` + shred. |
| `NIURA_AUDIT_MAX_BYTES` / `NIURA_AUDIT_BACKUPS` / `NIURA_AUDIT_RETENTION_DAYS` | `1048576` / `3` / `0` | Audit log rotation + time-based pruning of rotated backups (0 = off). |
| `NIURA_STALL_SECONDS` | `600` | Age threshold for the `queue_stalled` alert. |
| `NIURA_WEBAPP_URL` / `NIURA_WEBAPP_TOKEN` | — | Apps Script endpoint + token (or `GMAIL_WEBAPP_URL` in `~/.capy/mail.env`). |
| `NIURA_API_TOKEN` | — | Bearer token for the HTTP API. |
| `NIURA_DB`, `NIURA_SPOOL_DIR`, `NIURA_AUDIT_LOG` | under `NIURA_HOME` | Storage overrides. |

## ZDR guarantee

1. Content is written once to a `0600` spool file created with the queue row.
2. On success, permanent failure, or after `NIURA_MAX_ATTEMPTS`, the spool file is overwritten in place with zero bytes, `fsync`-ed, and unlinked.
3. The database row keeps only `payload_sha256`, `payload_size`, and scheduling metadata.
4. `audit.log` (`0600`, JSON lines) records a whitelisted set of metadata fields per action (`enqueue`, `sent`, `shred`, `failed`, `deferred`, `replay`); content fields are dropped even if passed.
5. `niura-gmail-ctl doctor` verifies directory/file permissions, storage reachability, and transport readiness.

What ZDR does **not** cover: the delivered email itself lives in the recipient Gmail account (that is the point of routing).

## Operations & integrations

- [docs/OPERATIONS.md](docs/OPERATIONS.md) — service layout, alert playbook (`queue_stalled`, `spool_high`, `transport_unconfigured`, `quota_exhausted`, `recent_failures`), capacity limits, audit rotation, upgrades.
- [examples/README.md](examples/README.md) — Python, curl, `owner-mail.py` drop-in, daily report script.
- `GET /v1/alerts` + `niura_alert_state{code}` metrics + `niura-gmail-ctl doctor`.
- `python3 tools/switch_owner_mail.py enable|disable|status` — route `owner-mail.py` callers to Niura via a 0600 marker + wrapper without editing `owner-mail.py`.
- [docs/UPTIME.md](docs/UPTIME.md) — healthcheck per menit, watchdog restart, maintenance flag + window terjadwal, dua angka uptime (SLA non-maintenance & total raw), rekap harian (`ops/uptime-daily.py`).
- [docs/INSIGHTS.md](docs/INSIGHTS.md) — riset ringan tren Gmail API/MCP & kebutuhan nyata.
- [docs/DETERMINISM.md](docs/DETERMINISM.md) — kontrak build/run byte-identik (`ops/determinism_test.py`, `SOURCE_DATE_EPOCH`).
- [docs/RESILIENCE.md](docs/RESILIENCE.md) — uji chaos terkendali (`ops/resilience_test.py`) dan [docs/LOAD_TEST.md](docs/LOAD_TEST.md) — hasil beban 1.500 event/hari burst 100 (`ops/load_test.py`, plus `--spool-key` untuk load test spool terenkripsi + cek ZDR).
- `ops/live_sweep.py` (sweep read-only semua endpoint GET terdokumentasi + ikon + `/metrics` + konsistensi versi; `--expect-version X.Y.Z`, `--json`, exit 0/1), `ops/verify_release.py` (verifikasi aset rilis Linux/Windows), `ops/release_smoke.py` (smoke test dari arsip rilis: ekstrak, `--version`, daemon hasil ekstraksi, encrypted spool end-to-end + tamper dengan `NIURA_SPOOL_KEY_FILE`, zip Windows), `ops/oauth_e2e.py` (tes OAuth end-to-end), `ops/app_lifecycle_test.py` (start/stop/switch versi app). CI `.github/workflows/ops-checks.yml` menjalankan determinisme + resilience + lifecycle + verifikasi rilis + release smoke.

## Status & roadmap

- [x] Phase 1 — queue, quota governor, digest batching, Apps Script fallback, ZDR spool, CLI, tests, docs.
- [x] Phase 2 — Gmail API OAuth transport (`users.messages.send`, `threadId`, labels `Niura/Request`, `Niura/Summary`, `Niura/Daily`), inbound reply poller (`niura-gmail-ctl poll` → router webhook), owner-mail adapter (`bin/owner-mail-niura`), load test (`tools/loadtest.py`), release tooling + v1.0.0 assets (Linux + Windows).

### Docker & monitoring

```bash
docker compose up -d --build     # non-root, read-only rootfs, 256m, healthcheck
```

- Prometheus scrape snippet: `examples/prometheus-scrape.yml`
- Grafana dashboard: `examples/grafana-dashboard.json`
- Windows Scheduled Task installer: `packaging/windows/install-task.ps1`; Windows desktop shortcut installer: `packaging/windows/install-shortcut.ps1` (Desktop/Start Menu `Niura Gmail.lnk` via `pythonw`, `icon.ico`, `-Remove`)
- ZDR orphan spool files are swept automatically (`NIURA_ORPHAN_GRACE_SECONDS`=300, `NIURA_ORPHAN_SWEEP_SECONDS`=60) and via `niura-gmail spool cleanup` (add `--dry-run` to preview `would_shred`/`would_free_bytes` without deleting anything).

### Inbound replies & adapter

- `niura-gmail-ctl poll` (or the daemon background thread) reads unread owner replies, parses `Pilihan: N` / `Isi sendiri: ...` / `Kartu: <id>` and forwards them to `NIURA_ROUTER_WEBHOOK`. See [docs/INBOUND.md](docs/INBOUND.md).
- `bin/owner-mail-niura` accepts the same flags as `owner-mail.py` and enqueues into `niura-gmaild` instead of sending directly.
- `python3 tools/loadtest.py --events 1500 --rate 100` runs an in-process 1,500-event burst with mock transport.

See [CHANGELOG.md](CHANGELOG.md), [docs/ROADMAP.md](docs/ROADMAP.md), and [docs/INSIGHTS.md](docs/INSIGHTS.md) (periodic grounded insights).

## License

Apache-2.0 — see [LICENSE](LICENSE).
