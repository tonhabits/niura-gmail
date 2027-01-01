# Niura Gmail — Quality checklist (main product)

Owner directive (1 Jan 2027): every active project keeps a quality checklist for its **main product** and closes **at least one material item per cycle with evidence**. For Niura Gmail the main product is the **daemon `niura-gmaild` + CLI + desktop app + reliability/SLA**; the panel/integrations are secondary, community is optional.

## Main product: what the user must feel
A self-hosted gateway that a developer can install, connect to their own Gmail, and trust with real email traffic within minutes — without reading the source, without a terminal babysitter, and without ever leaking content to disk.

| # | Core experience item | Standard / benchmark | Status | Evidence |
|---|---|---|---|---|
| Q1 | One-line install, verified checksum | `install.sh` pinned version + SHA-256, no root | **PASS** | `install.sh` + release `.sha256`, smoke from downloaded archives each release |
| Q2 | Version manager / launcher | list, install, switch, reinstall, rollback; user data safe | **PASS** | `niura-gmail versions …` (`niura_gmail/app.py` cmd_versions, `tests/test_app.py`), live `versions list` rc 0; data stays in `$NIURA_HOME` |
| Q3 | OAuth connect once | Desktop OAuth loopback, token 0600, `oauth status/logout` | **PASS** | `ops/oauth_e2e.py --check` per release (`daemon_ok true`), `docs/oauth-setup.md` |
| Q4 | Start/stop/status in one command | one-line `--brief` summaries, `--json` for machines | **PASS** | `status --brief --fail-on-alert` (rc 0/3), `uptime --brief`, `quota --brief`, `doctor --brief` (13 checks, `--fail-on-warn` exit 5) |
| Q5 | Real-time health at a glance | `/healthz` exposes version, worker and inbound health; `/metrics` Prometheus text format | **PASS** | live `/healthz` `inbound {last_poll_errors, last_poll_age_s}`, `/metrics` gauges `niura_build_info`, `niura_worker_stalled`, `niura_inbound_last_poll_*` |
| Q6 | Never exceed the user's Gmail quota | consumer default 480/day (below Google's 500/day), reset 08:00 UTC, digest batching under pressure | **PASS** | quota governor tests + live `quota=480/480 quota_day=2027-01-01`, `/v1/quota/history` |
| Q7 | ZDR guarantee | payload only in 0600 spool, zeroed + unlinked after send; audit metadata only | **PASS** | `ops/audit-zdr.sh` PASS each release; resilience test C (audit rotation 0600) |
| Q8 | Survive restarts and kills | queued mail survives kill -9, spool limits, deferred quota | **PASS** | `ops/resilience_test.py` 4/4 PASS each release |
| Q9 | Inbound replies routed back | metadata-first poller + history sync, no content stored | **PASS** | live `/v1/status` inbound `{last_poll_errors 0, last_poll_age_s}`, `tests/test_inbound.py` |
| Q10 | Desktop app you can double-click | real desktop app, no console window, embedded assets, clear error log/dialog | **PASS** | v1.53.0: `bin/niura-gmail-desktop` + `niura-gmail desktop` (GTK3/WebKit2 native window, auto-start daemon, token injection, log `$NIURA_HOME/logs/desktop.log`, error dialog, F5/Ctrl+R/Ctrl+Q, icon embedded); Windows `niura-gmail-app.pyw` (pythonw, no console) + Edge `--app` fallback; `.desktop` `Exec=niura-gmail-desktop Terminal=false`; `ops/desktop_smoke.py` PASS under xvfb-run (process alive ≥8 s, panel loaded, favicon 200, icon embedded) in CI `desktop-smoke` + release smoke |
| Q11 | Attractive app icon everywhere | SVG source + PNG 256/512 + `.ico`, used in app, panel/favicon, README, release assets | **PASS** | v1.53.0: `/favicon.ico`, `/favicon.svg`, `/favicon.png`, `/assets/icon-{256,512}.png`, `/assets/icon.svg`, `/assets/icon.ico` served by daemon; panel `<link rel="icon">` + logo; GTK window icon `docs/assets/icon-256.png`; `.desktop` `Icon=niura-gmail`; `install.sh` installs hicolor icons + application entry; Linux + Windows archives embed all `docs/assets/` (incl. `.ico`); `test_panel_icon_assets` + `test_icon_path_resolves_embedded_assets` |
| Q12 | README shows the product | screenshot + short WebM/MP4 clip + GIF/APNG/animated SVG visible directly in README, `docs/assets/` | **PASS** | v1.53.0: README embeds `docs/assets/icon-256.png`, `demo.gif`, animated `flow.svg`, `status-terminal.png`, `panel.png`, `desktop-app.png` (real GTK window), and `demo.webm` clip (`<video>` + link); all assets shipped in release archives and checked by `ops/release_smoke.py` |
| Q13 | Onboarding in under 5 minutes | copy-paste quickstart → first sent card | **PASS** | v1.54.0: `niura-gmail quickstart [--json|--no-start]` — cek Python ≥3.9 + `$NIURA_HOME` writable, auto-start daemon, cetak panel URL + desktop launcher + kartu contoh siap kirim (`enqueue ... --dedupe-key quickstart-hello` + `flush`, tidak pernah mengirim otomatis); `tests/test_app.py::AppDaemonLifecycleTests` (2 tes quickstart) + README Guided quickstart + docs/APP.md/USER-GUIDE |
| Q14 | Panel that an operator can read | queue, quota, alerts, events, quota history, recent audit, auto-refresh, export JSON | **PASS** | live `/panel` + docs/APP.md; v1.53.0 adds favicon, logo and icon routes; v1.55.0 adds full-width alert banners with copy-ready commands + Copy button |
| Q15 | Uptime you can promise | 99.99% non-maintenance, watchdog, maintenance-aware deploys | **PASS** | live: SLA 100.00000% non-maintenance (0 s downtime), raw 99.99269%, 0 watchdog restarts |

## Domain benchmark standards (what "good" looks like)
- **Gmail API consumer limits**: 500 recipients/day for consumer accounts; Niura defaults to 480/day with a reset at 08:00 UTC (midnight Pacific) and digest batching under pressure. Source: Google Workspace/Gmail API quota documentation.
- **Prometheus exposition format**: every metric carries `# HELP` and `# TYPE`; stable names, no high-cardinality labels (`niura_http_requests_total` bounded by endpoint/method/code).
- **systemd service hardening**: `NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`, `Restart=always`; maintenance-aware deploys keep SLA accounting honest.
- **ZDR (zero data retention)**: content never survives on disk after delivery — 0600 temp spool, overwrite-with-zeros + unlink, metadata-only audit (SHA-256, size, status, time).
- **CLI conventions**: machine-readable `--json`, human one-line `--brief`, meaningful exit codes (1 error, 2 timeout, 3 alert, 4 failed, 5 warn), `--help` on every subcommand.
- **Desktop UX (owner directive 15:38 UTC)**: double-click launches the product with no console window, embedded assets, clear errors in log/dialog, a version manager that never loses user data, and an icon used consistently across app, README and release assets.
- **Determinism**: no RNG; IDs derived from SHA-256 of canonical payloads; reproducible archives (`SOURCE_DATE_EPOCH`, uniform mtime); `ops/determinism_test.py` byte-identical outputs.

## Material items queue (close ≥1 per cycle, with evidence)
1. ~~**Desktop app sejati** (Q10)~~ — CLOSED v1.53.0 (native wrapper, no console, embedded icon, log/dialog, `desktop_smoke.py` xvfb PASS). *Ops verifies each release.*
2. ~~**Icon everywhere** (Q11)~~ — CLOSED v1.53.0 (favicon/panel routes, GTK window icon, `.desktop` + hicolor install, archives + README). *Ops verifies each release.*
3. ~~**README visual documentation** (Q12)~~ — CLOSED v1.53.0 (animated SVG, screenshots, GIF, WebM clip embedded). *Refresh each major release.*
4. ~~**Guided quickstart** (Q13)~~ — CLOSED v1.54.0 (`niura-gmail quickstart` checks Python/home, starts daemon, prints panel + sample card; 2 tes + docs). *Builder.*
5. ~~**Panel polish**~~ — CLOSED v1.55.0 (favicon/logo v1.53.0 + full-width alert banners with severity, hints, copy-ready commands + Copy button; `test_panel_alert_banners_copy_ready`). *Builder.*
6. **Evidence discipline** — every release verified from downloaded archives, live endpoint sweep includes **all** documented endpoints (`/healthz`, `/v1/info`, `/v1/status`, `/v1/uptime`, `/v1/quota`, `/v1/alerts`, `/v1/spool`, `/metrics`), HTTP codes checked. *Ops (updated after the v1.52.0 `/v1/info` regression).*

## Evidence log (per cycle)
| Date (UTC) | Item closed | Evidence |
|---|---|---|
| 2027-01-01 | Q11 icon assets created | `docs/assets/icon.svg`, `icon-256.png`, `icon-512.png`, `icon.ico` (16–256 px) |
| 2027-01-01 | Q12 animation + clip assets created | `docs/assets/demo.gif` (≤5 MB), `docs/assets/demo.webm` |
| 2027-01-01 | Q10 Linux launcher entry | `packaging/linux/niura-gmail.desktop` (Terminal=false, Icon=niura-gmail) |
| 2027-01-02 | Q10 desktop app sejati closed | `niura_gmail/desktop.py`, `bin/niura-gmail-desktop`, `niura-gmail-app.pyw`, `.desktop Exec=niura-gmail-desktop`; `ops/desktop_smoke.py` PASS (process alive ≥8 s, panel loaded, favicon 200, icon embedded); `tests/test_desktop.py`; CI job `desktop-smoke` + release smoke `--require-desktop-gui` |
| 2027-01-02 | Q11 icon everywhere closed | server routes `/favicon.ico`, `/favicon.svg`, `/favicon.png`, `/assets/icon-*`; panel favicon+logo; GTK window icon; `install.sh` hicolor + app entry; archives embed `docs/assets/icon.*`; `test_panel_icon_assets` PASS |
| 2027-01-02 | Q12 README visual documentation closed | README Visual tour: `flow.svg` (animated), `status-terminal.png`, `panel.png`, `demo.gif`, `demo.webm`; `release_smoke.py` requires all assets in Linux + Windows archives |
| 2027-01-02 | Q10 desktop UX material refresh (v1.56.0) | Native header bar: subtitle `desktop v<ver> · daemon v<ver> · transport`, Reload, Copy URL (clipboard), Logs dialog (desktop.log + daemon.log tails), Restart (confirm; `_restart_daemon` tested with isolated mock daemon); 4 tes baru `tests/test_desktop.py`; `desktop_smoke.py` PASS; screenshot `desktop-app.png` diperbarui |
| 2027-01-02 | Panel polish item closed (v1.55.0) | `/panel` alert banners per alert code + copy-ready commands + Copy button (clipboard + fallback); `tests/test_api.py::test_panel_alert_banners_copy_ready` PASS; screenshot nyata `docs/assets/panel-alert.png` (alert `quota_exhausted` dari daemon mock terisolasi `NIURA_DAILY_LIMIT=1`) di README + arsip; docs/APP.md/API.md |
| 2027-01-02 | Q13 guided quickstart closed | `niura-gmail quickstart [--json|--no-start]` (`niura_gmail/app.py` cmd_quickstart + `_start_daemon`); `test_quickstart_starts_daemon_and_prints_sample` + `test_quickstart_human_output_without_start` PASS; README Guided quickstart + docs/APP.md/USER-GUIDE; v1.54.0 juga refresh `panel.png` live v1.53.0 + `status-terminal.png` v1.53.0 + `desktop-app.png` (jendela GTK nyata) di README/arsip |
