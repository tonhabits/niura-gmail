# Niura Gmail App

`niura-gmail` is the deterministic, self-managing application layer on top of
`niura-gmaild`. One binary/launcher manages the daemon, native Gmail OAuth,
versions, labels, the ZDR spool, and the local panel.

## Entrypoints

| Launcher | Purpose |
| --- | --- |
| `bin/niura-gmail` | Main app CLI (start/stop/status/panel/desktop/oauth/versions/spool/labels + delegated queue commands) |
| `bin/niura-gmail-desktop` | Native desktop app window (GTK3/WebKit2, no console; auto-starts daemon, embeds icon, logs + error dialog) |
| `niura-gmail-app.pyw` | Windows desktop launcher (double-click runs under `pythonw`, no console) |
| `bin/niura-gmail-app` | Alias of `bin/niura-gmail` (CLI) |
| `bin/niura-gmaild` | Daemon only (used by `start`, systemd, or `niura-gmail daemon`) |
| `bin/niura-gmail-ctl` | Low-level queue CLI (enqueue/status/flush/quota/replay/poll/doctor) |
| `bin/owner-mail-niura` | Drop-in `owner-mail.py` flag adapter |

Installed via `pip install .` the entrypoints are `niura-gmail`,
`niura-gmaild`, `niura-gmail-ctl`, and `niura-gmail-desktop`.

## App commands

```bash
niura-gmail quickstart [--json] [--no-start] [--desktop] [--wait S]  # check setup, start daemon, print panel + sample card; --desktop opens the native window
niura-gmail start [--host H] [--port P] [--transport T] [--wait S]
niura-gmail stop
niura-gmail restart
niura-gmail status            # daemon pid, health, transport, quota, queue, alerts, panel URL
niura-gmail panel [--start]   # print http://127.0.0.1:8790/panel (optionally start daemon)
niura-gmail desktop           # open the native desktop app window (no console)
niura-gmail daemon            # run in foreground (for systemd or debugging)

niura-gmail oauth start --client-json client.json [--port 8791] [--manual] [--no-browser]
niura-gmail oauth status [--remote]
niura-gmail oauth logout

niura-gmail versions list
niura-gmail versions install --archive niura-gmail-1.2.0-linux-x86_64.tar.gz [--activate]
niura-gmail versions reinstall --archive ...
niura-gmail versions switch 1.2.0
niura-gmail versions rollback
niura-gmail versions remove 1.1.0

niura-gmail spool status
niura-gmail spool-key init [--path FILE] [--json]  # create a new 0600 spool key (never overwrites)
niura-gmail spool-key status [--json]  # key file + daemon spool_encrypted state (never prints the key)
niura-gmail spool cleanup [--grace N]   # shred orphaned spool files older than grace
niura-gmail spool purge       # shred all pending payloads (ZDR)

niura-gmail labels            # Niura/Request, Niura/Summary, Niura/Daily presence
niura-gmail enqueue ...       # delegated to niura-gmail-ctl (also mail/flush/quota/replay/poll/doctor)
```

Global flags: `--home DIR` (override `NIURA_HOME`), `--version`.

## State layout

```
$NIURA_HOME/                     (0700)
  queue.db, queue.db-wal, ...    SQLite queue metadata (0600)
  spool/                         temporary ZDR payloads (0700/0600), shredded after send/fail
  audit.log[.1..N]               metadata-only audit log (0600), size-rotated
  token.json                     OAuth token (0600, override NIURA_OAUTH_TOKEN)
  config.env                     optional key=value config (0600)
  run/niura-gmaild.pid           background daemon pid (0600)
  logs/daemon.log                background daemon log (0600)
  logs/desktop.log               desktop app log (0600): startup, panel load, errors
  versions/
    <version>/                   installed app copies (release manifest + version.json)
    current -> <version>         active version symlink (POSIX) + current.json fallback
    history.json                 switch history for rollback
```

Data (`queue.db`, `spool/`, `audit.log`, `token.json`, `config.env`) always
lives at the root of `NIURA_HOME`, so installing, switching, reinstalling or
rolling back versions never touches queue contents, spooled payloads, tokens,
or settings.

### Version safety

- `install` accepts a release archive (`.tar.gz` / `.zip`) or a local directory
  (copied with the same manifest as release builds). Unsafe archive members
  (absolute paths, `..`) are rejected (`unsafe_archive`).
- Installing a version that already exists with identical content is a no-op
  (`already_installed: true`); differing content returns `version_exists` — use
  `reinstall`.
- The first installed version becomes `current`; later installs require
  `--activate` or an explicit `switch`.
- `rollback` returns to the previous installed version from `history.json`.

## Guided quickstart

`niura-gmail quickstart` is the one-command onboarding path: it checks Python
≥3.9 and `$NIURA_HOME` writability, starts the daemon when it is not already
running, prints the panel URL and `niura-gmail-desktop` launcher, and prints a
ready-to-send sample card (`niura-gmail-ctl enqueue ... --dedupe-key
quickstart-hello` + `niura-gmail-ctl flush`). The sample is never sent
automatically. `--json` returns structured checks/daemon/desktop/sample data;
`--no-start` skips daemon startup (useful for CI or inspecting a stopped home).
`--desktop` launches `niura-gmail-desktop` detached once the checks pass
(`start_new_session` on POSIX, `DETACHED_PROCESS` on Windows) and records
`desktop: {requested, available, launched, pid, interpreter, command, error}` in JSON;
on Windows it prefers `pythonw.exe` beside the running interpreter (`_desktop_launch_command`) so the desktop window opens without a console, falling back to `sys.executable` when `pythonw.exe` is absent;
without `DISPLAY`/`WAYLAND_DISPLAY` on Linux it fails clearly with exit 1,
`error=desktop_launch_failed` and `desktop.error=no_display`.

## Desktop app

`niura-gmail-desktop` (or `niura-gmail desktop`) is the double-click desktop
experience: it starts the daemon when needed, opens `/panel` inside a native
GTK3/WebKit2 window titled **Niura Gmail** with the embedded app icon, injects
the local API token from config so the panel is authenticated immediately, and
supports F5/Ctrl+R reload and Ctrl+Q quit. The native header bar shows
`desktop v<version> · daemon v<version> · <transport>`, appending
`· pending N` when the queue has pending events and `· draining` while the
daemon is draining (v1.86.0), and provides:

- **Reload** — reload the embedded panel (same as F5/Ctrl+R);
- **Copy URL** — copy the local panel URL to the clipboard with header feedback;
- **Copy diagnostics** — copy a plain-text summary (`desktop_version`,
  `daemon_version`, `transport`, `spool_encrypted`, `queue_pending`,
  `queue_failed`, `draining`, `worker_tick_age_s`, `worker_last_tick_duration_s`,
  `worker_draining`, `home`, `log`, `panel`) to the clipboard with header
  feedback; never includes tokens, webhooks or key material, and falls back to
  `daemon_version=offline` / `spool_encrypted=unknown` / `queue_pending=unknown`
  / `draining=unknown` / `worker_*_=unknown` when the daemon is unreachable
  (v1.81.0);
- **Logs** — open a dialog with the tail of `desktop.log` and `daemon.log`;
- **Versions** — open a dialog listing installed versions (current marked), the
  running daemon version, and the data directory; **Switch** changes the
  current version pointer and **Rollback** returns to the previous installed
  version from history. User data (`queue.db`, spool, audit, token) stays at
  `$NIURA_HOME` and is never touched; restart the daemon to apply the switched
  version;
- **Restart** — confirm, restart the local daemon through `niura-gmail restart
  --wait`, update the version subtitle and reload the panel. If the daemon has
  no live pid file (for example it is managed by systemd), it explains that the
  service manager should restart it instead of spawning a duplicate.

Every action is written to `desktop.log`. Failures never exit silently: the
desktop log lives at `$NIURA_HOME/logs/desktop.log` (0600) and an error dialog
explains what failed (with the daemon log tail on start failure).

- Linux: `install.sh` writes `niura-gmail-desktop` + `niura-gmail-app` wrappers
  to `~/.local/bin`, installs the `niura-gmail` icons into the hicolor theme
  (256/512 PNG + SVG + ICO) and writes `~/.local/share/applications/niura-gmail.desktop`
  (`Exec=<bin>/niura-gmail-desktop`, `Terminal=false`, `Icon=niura-gmail`).
- Windows: double-click `niura-gmail-app.pyw` (Python's `pythonw` runs it with
  no console window), or run `packaging\windows\install-shortcut.ps1 -AppDir
  <extracted release>` to create Desktop and Start Menu shortcuts
  (`Niura Gmail.lnk`, `pythonw.exe` → fallback `pyw.exe -3` → `.pyw`
  association, `icon.ico`, `-NoDesktop`/`-NoStartMenu`/`-PythonW`/`-Remove`);
  the app uses Edge `--app=<url>` when available for an app-style window,
  otherwise the default browser.
- Fallback: if GTK/WebKit2 is not installed, the launcher opens the panel in an
  app-style browser window and records the fallback in `desktop.log`.
- Diagnostics without opening a window: `niura-gmail-desktop --check` prints
  JSON (`version`, `home`, `panel`, `daemon_running`, `icon`, `log`).
- Smoke: `python3 ops/desktop_smoke.py --python /usr/bin/python3` runs under
  `xvfb-run`, waits for the window to load the panel, keeps it alive ≥8 s, and
  checks daemon health, `/panel`, `/favicon.ico`, and embedded icon.

## Native Gmail OAuth

`niura-gmail oauth start --client-json PATH` runs the Google Desktop-app
consent flow:

1. Reads `client_id` / `client_secret` from a Google OAuth client JSON
   (`installed` or `web` section, or flat keys).
2. Builds an authorization URL for scopes
   `https://www.googleapis.com/auth/gmail.send` and
   `https://www.googleapis.com/auth/gmail.modify`, with a deterministic `state`
   (SHA-256 of `client_id|redirect_uri|5-minute time bucket`, no RNG).
3. Listens on `http://127.0.0.1:8791/` for the redirect (or `--manual` to paste
   the redirect URL / code on headless machines).
4. Exchanges the code at `https://oauth2.googleapis.com/token` and writes
   `$NIURA_HOME/token.json` (`0600`) with `{client_id, client_secret,
   refresh_token, token_uri, scopes, obtained_at}` — the same format
   `~/.capy/bin/gmail_oauth.py` produces, and readable by the daemon via
   `NIURA_OAUTH_TOKEN`.
5. `oauth status [--remote]` checks token presence/permissions and optionally
   calls the Gmail profile endpoint. `oauth logout` removes the token file.

Access tokens are cached in memory only and never written to disk or logs.

## Gmail services beyond sending

- **Labels**: each message is labelled `Niura/Request`, `Niura/Summary`, or
  `Niura/Daily` (`users.messages.modify`; labels are created on first use).
  `GET /v1/labels` / `niura-gmail labels` reports presence.
- **Threads**: send with `thread_key` to reuse the Gmail `threadId` of the
  previous message for that key; the resolved `thread_id` is stored as
  metadata and returned by `GET /v1/events`.
- **Drafts**: send with `draft: true` (CLI `--draft`) to create a Gmail draft
  (`users.drafts.create`) instead of sending; drafts are labelled, do not
  consume send quota, and are audited as `gmail_api:draft`.
- **Reply routing**: outbound `message_id`/`thread_id` are recorded in the
  `outbound_refs` metadata table; the inbound poller resolves the originating
  event by `Kartu: <event_id>`, reply `message_id`, or `thread_id` and includes
  `event_id` in the forwarded router payload.
- **ZDR spool control**: `GET /v1/spool`, `POST /v1/spool/purge`,
  `niura-gmail spool status|purge` show limits and shred pending payloads
  (events become `failed` with `last_error=spool_purged`). Orphaned spool
  files (crash leftovers not referenced by any event) are swept automatically
  on worker ticks after `NIURA_ORPHAN_GRACE_SECONDS` (300 s) and can be
  cleaned on demand with `niura-gmail spool cleanup` / `POST /v1/spool/cleanup`.
- **Digest threads**: when every card in a digest shares the same `thread_key`,
  the digest is posted to that Gmail thread (`threadId`).

## Local panel

`GET http://127.0.0.1:8790/panel` (also `/`) serves a self-contained static
HTML panel with no external assets:

- health/transport/version/uptime, quota usage and reset time, queue counts,
  alerts, `Niura/*` label presence, ZDR spool files/bytes/limits, recent events
  (metadata only);
- actions: refresh, flush queue (`POST /v1/flush`), replay failed/deferred
  (`POST /v1/replay`), dry-run previews (`Dry-run replay` → `POST /v1/replay`
  with `dry_run: true`; `Dry-run cleanup` → `POST /v1/spool/cleanup` with
  `dry_run: true`; the human-readable summary lands in `#dryRunOut`, e.g.
  `Dry-run spool cleanup: would shred 2 orphan file(s), free 4096 B (grace
  600s, spool files 2) — no changes made`, without mutating queue, spool or
  audit), purge spool (`POST /v1/spool/purge` with confirm);
- optional API token field (stored in browser `localStorage`) when
  `NIURA_API_TOKEN` is enabled;
- full-width **alert banners** for every active alert (`quota_exhausted`,
  `transport_unconfigured`, `queue_stalled`, `spool_high`, `recent_failures`,
  `worker_errors`, `worker_stalled`) with colored severity, a short action
  hint, a copy-ready `niura-gmail-ctl` / `niura-gmail` command, and a **Copy**
  button (`navigator.clipboard` with `execCommand` fallback). Banners are
  hidden when there are no alerts.
- **First-run checklist** card (`#firstRunCard`) rendered from `/v1/status`:
  1. Daemon up (`v<version> · home ok`), 2. Transport ready (shows
  `niura-gmail oauth start --client-json client_secret.json` with Copy when not
  ready), 3. Worker healthy (`tick age`, `last tick <last_tick_duration_s>s`;
  copy-ready `niura-gmail-ctl doctor --brief --fail-on-warn`), 4. Spool
  encryption (enabled, or optional plaintext 0600 with copy-ready
  `niura-gmail spool-key init`), plus a copy-ready
  `niura-gmail quickstart --desktop` row. Each actionable command has a **Copy**
  button using the same `copyCmd` clipboard helper.

## Determinism contract

Niura Gmail is deterministic by construction (verified by
`ops/determinism_test.py` and `tests/test_determinism.py`):

- **No RNG** in routing/IDs/output: no `uuid`, `random`, `secrets`,
  `os.urandom`, or randomized `Message-ID`/MIME boundaries. The sole
  non-deterministic step is `niura-gmail spool-key init`, which generates the
  operator's runtime encryption key with `ssl.RAND_bytes(32)` (never part of
  routing, outputs, or release archives).
- **Event IDs** = `evt_` + first 16 hex of `sha256(canonical_json(payload) +
  "|" + dedupe_key)`; identical content without a dedupe key gets a stable
  `-2`, `-3`, … suffix. Canonical JSON uses sorted keys and compact separators.
- **Batch IDs** = `bat_` + first 12 hex of `sha256("|".join(event_ids))`.
- **Ordering** is stable: due order `priority DESC, created_at ASC, rowid ASC`;
  event listing `created_at DESC, rowid DESC`; labels sorted by `(name, id)`.
- **Email MIME** is deterministic: `Date` from the service clock, `Message-ID`
  = `<niura-<sha256[:32]>@niura-gmail.local>`, boundary =
  `niura-<sha256[:24]>`, base64 bodies with fixed line wrapping.
- **Audit timestamps** come from the injected service clock, so identical runs
  with a fixed clock produce byte-identical `audit.log`.
- **Reproducible builds**: `tools/build_release.py --source-date-epoch N`
  (fallback `SOURCE_DATE_EPOCH`, default `315532800`) produces byte-identical
  Linux `.tar.gz` + Windows `.zip` + `.sha256`; gzip header mtime = epoch and
  empty filename, tar USTAR with uid/gid 0 and empty names, zip fixed
  `date_time` and `external_attr`, sorted entries, fixed modes.
- **JSON output** from the app uses `sort_keys=True` for stable byte output.

## Multi-account profiles

One installation can serve several Gmail accounts by keeping each account in its
own `NIURA_HOME` profile:

```bash
niura-gmail profiles create work        # creates ~/.niura-gmail/profiles/work (0700)
niura-gmail profiles list               # lists profiles + homes
export NIURA_PROFILES_DIR=~/.niura-gmail/profiles   # optional custom root
niura-gmail --profile work oauth start --client-json client.json
niura-gmail --profile work start        # daemon uses the profile home
niura-gmail --profile work status
```

`NIURA_PROFILE=work` works for `niura-gmaild` and `niura-gmail-ctl` as well;
an explicit `NIURA_HOME` always wins. Each profile has its own queue, spool,
audit log, token, quota governor, inbound poller and `historyId`, so accounts
are fully isolated. Run one systemd user unit per profile (for example
`niura-gmaild@work.service` with `Environment=NIURA_PROFILE=work`).
