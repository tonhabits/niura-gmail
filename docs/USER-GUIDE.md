# Niura Gmail — User Guide

A practical guide for running Niura Gmail as your own Gmail-native email
gateway: install the app, connect Gmail, start the daemon, send cards, read
owner decisions, and manage versions.

## 1. Download & install

Download the release for your platform from GitHub Releases:

- Linux: `niura-gmail-<version>-linux-x86_64.tar.gz` (+ `.sha256`)
- Windows: `niura-gmail-<version>-windows-x86_64.zip` (+ `.sha256`)

```bash
# Linux one-line installer (downloads latest release, verifies sha256, installs into ~/.niura-gmail)
curl -fsSL https://raw.githubusercontent.com/tonhabits/niura-gmail/main/install.sh -o install.sh
bash install.sh
export PATH="$HOME/.local/bin:$PATH"
niura-gmail --version

# Or manual download
sha256sum -c niura-gmail-1.2.0-linux-x86_64.tar.gz.sha256
tar xzf niura-gmail-1.2.0-linux-x86_64.tar.gz
cd niura-gmail-1.2.0
./bin/niura-gmail --version
```

```powershell
# Windows (PowerShell)
Get-FileHash .\niura-gmail-1.2.0-windows-x86_64.zip -Algorithm SHA256
Expand-Archive .\niura-gmail-1.2.0-windows-x86_64.zip -DestinationPath .
cd .\niura-gmail-1.2.0
python .\bin\niura-gmail --version
```

Requirements: Python 3.10+ (stdlib only, no pip dependencies). State lives in
`NIURA_HOME` (default `~/.capy/niura` on POSIX; set `NIURA_HOME` on Windows to
any folder you like). With `install.sh`, the default is `~/.niura-gmail`.

### Multiple Gmail accounts

Use profiles for separate accounts (isolated queue, spool, audit, token):

```bash
niura-gmail profiles create personal
niura-gmail --profile personal oauth start --client-json client.json
niura-gmail --profile personal start
```

For systemd, run one unit per profile with `Environment=NIURA_PROFILE=personal`.

## 2. Connect Gmail (native OAuth)

You need a Google Cloud project with the Gmail API enabled and a Desktop OAuth
client JSON (`client_secret_*.json`). See `docs/oauth-setup.md` for the exact
clicks.

```bash
./bin/niura-gmail oauth start --client-json /path/to/client_secret.json
# browser opens -> approve -> token written to $NIURA_HOME/token.json (0600)
./bin/niura-gmail oauth status --remote
```

Headless machine? Add `--manual`, open the printed URL on any browser, then
paste the redirected `http://127.0.0.1:8791/?code=...&state=...` URL back.

The token file contains `{client_id, client_secret, refresh_token, ...}` and is
read by the daemon automatically (`NIURA_OAUTH_TOKEN` overrides the path).
Without a token, Niura falls back to the Apps Script web app when
`NIURA_WEBAPP_URL` + `NIURA_WEBAPP_TOKEN` are configured.

## 3. Start the app

```bash
./bin/niura-gmail quickstart   # check setup, start daemon, print panel URL + sample card
./bin/niura-gmail quickstart --desktop   # same, then open the native desktop window
./bin/niura-gmail start
./bin/niura-gmail status
```

`quickstart` is the fastest path: it verifies Python and `$NIURA_HOME`, starts
the daemon if needed, prints the panel URL and a ready-to-send sample card
(`niura-gmail-ctl enqueue ...` + `niura-gmail-ctl flush`), and never sends the
sample by itself. Add `--desktop` to launch the native desktop window detached
(needs a display; headless Linux reports `desktop_launch_failed` / `no_display`;
on Windows it uses `pythonw.exe` when available so no console window opens).
Use `--json` for scripts or `--no-start` to skip starting.

Open the local panel at <http://127.0.0.1:8790/panel> to see transport health,
quota, queue, alerts, Gmail labels, ZDR spool, and recent metadata. The
**First-run checklist** card at the top tracks daemon, transport, worker and
spool-encryption status and offers copy-ready commands (`quickstart --desktop`,
`spool-key init`, `doctor --brief`, `oauth start`). Before running a real
replay or spool cleanup, click **Dry-run replay** or **Dry-run cleanup**: the
panel previews how many events would be replayed (and which are skipped) or
how many orphan files would be shredded and how many bytes freed, and states
`— no changes made`.

### Desktop app (no terminal)

- **Linux (installed with `install.sh`)**: open **Niura Gmail** from your
  application menu, or run `niura-gmail-desktop`. The window starts the daemon
  if needed, shows the panel with the app icon, and logs failures to
  `$NIURA_HOME/logs/desktop.log` (with a dialog if it cannot start/render).
  The header bar shows the desktop/daemon version and transport (plus `pending N` when events are waiting and `draining` while the daemon is shutting down gracefully), and provides
  **Reload**, **Copy URL**, **Copy diagnostics** (versions, transport, `spool_encrypted`, queue pending/failed, `draining`, worker tick age/`last_tick_duration_s`, paths — no secrets), **Logs** (tail of desktop + daemon logs),
  **Versions** (list installed versions, switch or rollback; user data stays in
  `$NIURA_HOME`; restart the daemon to apply), and **Restart** (with
  confirmation; service-managed daemons without a pid file are reported instead
  of duplicated). `niura-gmail-desktop --check` prints
  diagnostics JSON without opening a window.
- **Windows**: after extracting the release zip, either double-click
  `niura-gmail-app.pyw` (runs under `pythonw`, so no console window appears) or
  create Desktop/Start Menu shortcuts with
  `powershell -ExecutionPolicy Bypass -File .\packaging\windows\install-shortcut.ps1 -AppDir .`
  (targets `pythonw.exe` when on PATH, falls back to `pyw.exe -3` or the `.pyw`
  association, uses `docs\assets\icon.ico`; `-NoDesktop`, `-NoStartMenu`,
  `-PythonW <path>`, `-Remove`). It opens the panel in an Edge app-style window
  when Edge is installed, or your default browser; errors are logged to
  `%NIURA_HOME%\logs\desktop.log` and shown in a message box.
- **From source**: `./bin/niura-gmail-desktop` (same behavior; falls back to an
  app-style browser window when GTK3/WebKit2 is not installed).

Stop/restart:

```bash
./bin/niura-gmail stop
./bin/niura-gmail restart
```

Logs: `$NIURA_HOME/logs/daemon.log` (0600); pid: `$NIURA_HOME/run/niura-gmaild.pid`.

## 4. Send cards

### From the CLI

```bash
./bin/niura-gmail enqueue \
  --sender "Capy Agent · my-thread" \
  --kind request \
  --title "Pick the next step" \
  --body-file report.md \
  --options-json options.json \
  --recommendation "Option 1" \
  --dedupe-key turn-2026-12-30
```

`kind`: `request` (priority 30), `report` (20), `summary` (10).
`options.json` is a list of `{title, detail, recommend}` objects (or strings).
`--thread-key my-thread` keeps follow-ups in the same Gmail thread.
`--draft` creates a Gmail draft instead of sending.

### From your own script

```python
import json, urllib.request
payload = {
    "sender": "Capy Agent · my-thread", "kind": "request",
    "title": "Pick the next step", "context": "### Report\n- done",
    "options": [{"title": "A", "detail": "do A", "recommend": True}],
    "dedupe_key": "turn-42",
}
req = urllib.request.Request("http://127.0.0.1:8790/v1/send",
    data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
print(urllib.request.urlopen(req).read().decode())
```

More recipes: `examples/README.md`.

## 5. How sending, quota and digests work

- The daemon sends queued events automatically (every `NIURA_TICK_SECONDS`,
  default 5 s). `niura-gmail flush` forces a tick.
- Daily budget defaults to 480 emails (reset 08:00 UTC). Events beyond the
  budget are deferred to the next reset without losing data or burning
  retries.
- When the queue exceeds the remaining budget (or remaining budget ≤
  `NIURA_BATCH_RESERVE`, default 60), cards of the same kind are merged into
  one digest email with a table of contents and `#niura-card-<id>` anchors —
  many events per email, so traffic scales without exceeding Google's limit.
- Retryable failures back off exponentially (30 s … 3600 s, 5 attempts);
  permanent errors fail immediately. `niura-gmail replay` requeues
  failed/deferred events whose spool payload still exists.
- ZDR: payloads live only in `$NIURA_HOME/spool` (0600) and are zero-filled
  and deleted after send/fail. The audit log and database keep metadata only.

## 6. Owner replies

Replies to card emails can contain:

```
Pilihan: 2
Tambahan opsional: go fast
```

or

```
Isi sendiri: build the Windows release first
```

The inbound poller (`niura-gmail poll`, also a daemon background thread) reads
unread `Niura/*` mail, parses the decision (plus optional `Kartu: evt_...`),
and POSTs JSON to `NIURA_ROUTER_WEBHOOK`. Mails are marked read only after the
webhook returns 2xx. See `docs/INBOUND.md`.

## 7. Versions (install / switch / reinstall / rollback)

```bash
./bin/niura-gmail versions list
./bin/niura-gmail versions install --archive niura-gmail-1.2.0-linux-x86_64.tar.gz
./bin/niura-gmail versions install --archive niura-gmail-1.2.1-linux-x86_64.tar.gz
./bin/niura-gmail versions switch 1.2.1
./bin/niura-gmail versions rollback
./bin/niura-gmail versions reinstall --archive niura-gmail-1.2.1-linux-x86_64.tar.gz
```

Installed versions live under `$NIURA_HOME/versions/<version>/`; the active
one is pointed to by `$NIURA_HOME/versions/current`. Your queue, spool,
audit log, token and config remain in the root of `$NIURA_HOME` and are never
touched by install/switch/reinstall/rollback.

## 8. ZDR spool control

```bash
./bin/niura-gmail spool status    # files, bytes, limits
./bin/niura-gmail spool purge     # shred all pending payloads (confirm in panel)
./bin/niura-gmail spool cleanup   # shred orphaned spool files older than grace
./bin/niura-gmail spool cleanup --dry-run --grace 0   # preview would_shred without deleting
./bin/niura-gmail spool-key init  # optional: create $NIURA_HOME/spool.key (0600, never overwrites)
./bin/niura-gmail spool-key status  # check key file + daemon spool_encrypted state (never prints the key)
```

Purge zero-fills and deletes every pending spool file, marks those events
`failed` with `last_error=spool_purged`, and reports counts.

Optional at-rest encryption: `niura-gmail spool-key init` creates a fresh
`0600` key (64 hex, never prints it, refuses to overwrite an existing file)
and prints the `NIURA_SPOOL_KEY_FILE=...` line to add to `config.env`; then
`niura-gmail restart --wait` and `niura-gmail-ctl doctor --brief` to confirm
`spool_encryption: ok enabled`. `niura-gmail spool-key status` (or `--json`)
shows the key path/mode/validity and the daemon's `spool_encrypted` state
without printing key material; `state` is `disabled`, `enabled`,
`configured_not_active` (valid key, restart pending) or `invalid` (missing or
corrupt key, exit 1). Encryption stays opt-in — without a key the spool remains
plaintext `0600`.

## 9. Alerts & monitoring

`GET /v1/alerts` and the panel show active alerts:
`quota_exhausted`, `transport_unconfigured`, `queue_stalled`, `spool_high`,
`recent_failures`. Metrics: `GET /metrics` (`niura_queue_events`,
`niura_quota_*`, `niura_spool_*`, `niura_alert_state`, latency/timestamps).
`GET /v1/uptime` (or `niura-gmail-ctl uptime`) gives a compact monitor summary
(version, uptime, transport, profile, queue, quota, alerts, provider errors,
last inbound poll). `niura-gmail doctor` checks permissions, storage, transport,
daemon and disk. For long-running maintenance see the post-deadline routine in
`docs/OPERATIONS.md` (weekly `ops/audit-zdr.sh`, resilience/load/oauth checks,
audit retention via `NIURA_AUDIT_RETENTION_DAYS`).
Full playbook: `docs/OPERATIONS.md`.

## 9b. Docker & Windows Task Scheduler

```bash
# Docker (Linux/macOS)
docker compose up -d --build
# put token.json / config.env / router.env (0600) into ./secrets/ (mount read-only) or the niura-data volume
curl -s http://127.0.0.1:8790/healthz
curl -s http://127.0.0.1:8790/v1/uptime
# Workspace account: set NIURA_QUOTA_PROFILE=workspace in compose environment (default limit 2.000/day)
```

```powershell
# Windows: run the daemon as a Scheduled Task at logon
.\packaging\windows\install-task.ps1 -AppDir C:\niura-gmail-1.3.0 -HomeDir $env:USERPROFILE\.capy\niura
# Windows: create Desktop + Start Menu shortcuts for the desktop app (pythonw, no console)
.\packaging\windows\install-shortcut.ps1 -AppDir C:\niura-gmail-1.3.0
# Remove those shortcuts later
.\packaging\windows\install-shortcut.ps1 -Remove
```

## 10. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `transport: unconfigured` | Run `oauth start` or configure `NIURA_WEBAPP_URL` + `NIURA_WEBAPP_TOKEN`; check `niura-gmail doctor`. |
| `queue_stalled` alert | Check daemon log and network; `niura-gmail flush`; verify OAuth token with `oauth status --remote`. |
| `429 spool_full` | Queue is not draining (transport/quota). Fix delivery or raise `NIURA_MAX_SPOOL_FILES` / `NIURA_MAX_SPOOL_BYTES`. |
| `oauth_state_mismatch` | Restart `oauth start` and complete consent within 5 minutes (state is time-bucketed). |
| `oauth_no_refresh_token` | Revoke access at myaccount.google.com/permissions and run `oauth start` again (`prompt=consent`). |
| Version switch fails | `versions list` to see installed versions; archives must match `niura-gmail-<version>-*`. |
| `403 User rate limit exceeded` | Per-minute API rate limit — daemon backs off automatically; see `provider_errors.rate_limit_403` in `/v1/status` or panel. |
| `429` / `quota_exhausted` | Daily mailbox quota — queue defers to 08:00 UTC reset; set `NIURA_QUOTA_PROFILE=workspace` (default 2.000/day) or explicit `NIURA_DAILY_LIMIT` only up to your Gmail plan limit. |
| Need a quick monitor summary | `GET /v1/uptime` returns version, uptime, transport, profile, queue, quota, alerts, provider errors, and last inbound poll in one small JSON. |
| Want to verify ZDR/security | Run `bash ops/audit-zdr.sh`; it checks file modes, secret scan of repo/log/journal, spool residue, and metadata-only SQLite schema. |

## 11. Uninstall

```bash
./bin/niura-gmail stop
# optional: shred pending payloads first
./bin/niura-gmail spool purge
rm -rf "$NIURA_HOME"
```

## 12. License

Apache-2.0. Contributions welcome — see `CONTRIBUTING.md`.
