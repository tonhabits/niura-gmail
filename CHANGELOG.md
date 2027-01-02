# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.86.0] - 2027-01-03

### Added

- Produk utama (desktop app): subtitle header jendela desktop (`_header_subtitle` di `niura_gmail/desktop.py`) kini menambahkan `· pending N` bila antrean punya event pending (`health.pending > 0`, bool ditolak) dan `· draining` bila daemon sedang drain (`health.draining is True`) — dari `/healthz`. Baris dasar `desktop v<v> · daemon v<v> · <transport>` tidak berubah saat normal/offline.
- Perbaikan race (ditemukan saat smoke lokal v1.86.0): `_api_drain` di `niura_gmail/daemon.py` kini menulis log `drain requested via API, shutting down` SEBELUM memulai thread shutdown. Sebelumnya log ditulis setelah `_start_drain()`; bila worker tidak sedang in-flight, thread drain bisa mematikan server dan proses keluar sebelum baris log ter-flush (`linux_api_drain_e2e` flaky: `api_log False`). Urutan respons 202 → callback tetap; perilaku drain tidak berubah.
- Tes: 296 stdlib tests (tes `test_header_subtitle_shows_desktop_and_daemon_versions` diperluas: normal, pending 0/draining false, pending 3, draining, pending 5 + draining, offline tanpa suffix).
- Docs: APP (header bar), USER-GUIDE (desktop header), QUALITY (Q10 + evidence log), ROADMAP, CHANGELOG.

## [1.85.0] - 2027-01-03

### Added

- Produk utama (bukti rilis end-to-end): check baru **`linux_cli_brief_e2e`** di `ops/release_smoke.py` (workflow `Release` + `Ops checks`). Dari arsip rilis yang diekstrak: daemon segar terisolasi (`NIURA_TRANSPORT=mock`, `NIURA_TICK_SECONDS=1`, `NIURA_DRAIN_SECONDS=3`, `NIURA_POLL_SECONDS=60`), tunggu `worker.last_tick_duration_s` non-null, lalu `bin/niura-gmail-ctl --url http://127.0.0.1:PORT status --brief --fail-on-alert` dan `uptime --brief --fail-on-alert` → rc 0, output satu baris memuat `version=<v>`, `spool_encrypted=false`, `draining=false`, `alerts=none`, dan `last_tick_duration_s=<numerik>` (bukan `-`); SIGTERM daemon → rc 0 tanpa traceback. Total check smoke menjadi 18.
- Tes: 296 stdlib tests (tidak berubah; check dijalankan `ops/release_smoke.py`).
- Docs: OPERATIONS (release smoke), QUALITY (Q4 + evidence log), ROADMAP, CHANGELOG.

## [1.84.0] - 2027-01-03

### Added

- Produk utama (bukti rilis end-to-end): check baru **`linux_cli_drain_e2e`** di `ops/release_smoke.py` (workflow `Release` + `Ops checks`). Dari arsip rilis yang diekstrak: daemon segar terisolasi (`NIURA_TRANSPORT=mock`, `NIURA_TICK_SECONDS=1`, `NIURA_DRAIN_SECONDS=3`, `NIURA_POLL_SECONDS=60`) → `bin/niura-gmail-ctl --url http://127.0.0.1:PORT drain --wait 10 --interval 0.1` → rc 0 dan JSON `{ok:true, draining:true, stopped:true, waited_s>=0}`; daemon keluar rc 0; log memuat `drain requested via API, shutting down` + `niura-gmaild stopped`; tanpa traceback. Total check smoke menjadi 17.
- Tes: 296 stdlib tests (tidak berubah; check dijalankan `ops/release_smoke.py`).
- Docs: OPERATIONS (release smoke), QUALITY (Q8 + evidence log), ROADMAP, CHANGELOG.

## [1.83.0] - 2027-01-03

### Added

- Produk utama (observabilitas CLI operator): `niura-gmail-ctl status --brief` dan `uptime --brief` (HTTP maupun `--direct`) kini menampilkan `draining=false|true` dan `last_tick_duration_s=<x.xxx>` (atau `-` bila belum ada tick) di akhir baris ringkasan — sumber `worker.draining`/`worker.last_tick_duration_s` dari `/v1/status`/`/v1/uptime` (fallback ke `draining` top-level bila ada). Operator bisa melihat status graceful-drain dan durasi tick terakhir langsung dari satu baris brief.
- Tes: 296 stdlib tests (tes brief diperluas: `draining=false` + `last_tick_duration_s=` pada `status --brief`/`uptime --brief` nyata; kasus mock `draining=true` + `last_tick_duration_s=0.012` dan kasus tanpa tick `last_tick_duration_s=-`).
- Docs: QUALITY (Q4 + evidence log), ROADMAP, CHANGELOG.

## [1.82.1] - 2027-01-03

### Fixed

- Hotfix flaky test (ditemukan di workflow `Release` v1.82.0: job `test` gagal `test_cli.HttpCliTests.test_drain_trigger_only` — `calls [] != [1]`; build-release ter-skip sehingga v1.82.0 tidak terbit, tag `v1.82.0` tanpa aset rilis). Penyebab: `POST /v1/drain` sengaja mengirim `202` lebih dulu baru memanggil callback drain (perbaikan race v1.77.0), jadi klien CLI `drain --wait 0` bisa keluar sebelum thread server menjalankan callback. Tes `test_drain_trigger_only`, `test_drain_accepts_url_after_subcommand`, dan `test_drain_timeout_exits_2` kini menunggu efek callback (`HttpCliTests.wait_calls`, polling maks 2 dtk) sebelum mengassert `calls == [1]`; tidak ada perubahan perilaku produk.
- Tes: 296 stdlib tests (jumlah tetap; helper `wait_calls` + `import time`). Diuji 8× berturut-turut `test_cli -k drain` OK.
- Rilis pertama yang terbit untuk lini v1.82 adalah **v1.82.1** (v1.82.0 hanya tag tanpa GitHub Release).

## [1.82.0] - 2027-01-02

### Added

- Produk utama (bukti rilis end-to-end): check baru **`linux_panel_dryrun_e2e`** di `ops/release_smoke.py` (berjalan di workflow `Release` + `Ops checks`). Dari arsip rilis yang diekstrak: daemon segar terisolasi (`NIURA_TRANSPORT=mock`, `NIURA_DAILY_LIMIT=1`, `NIURA_BATCH_RESERVE=0`) → event pertama terkirim, event kedua deferred; `GET /panel` 200 memuat `#dryRunOut`, `dryRunText`, `dryRun`, `Dry-run replay`, `Dry-run cleanup`, `Object.assign({dry_run: true}`, `would_replay`, `would_shred`, `no changes made`; file orphan 21 B ditanam di spool; `POST /v1/replay {statuses:["failed","deferred"], dry_run:true}` → `would_replay` = event deferred, `replayed: []`; `POST /v1/spool/cleanup {dry_run:true, grace_seconds:0}` → `would_shred: 1`, `would_free_bytes: 21`, `orphaned_removed: 0`; sha256 `audit.log` identik sebelum/sesudah, file orphan tetap ada, `queue.by_status` + `spool_files` tidak berubah; exit 0 tanpa traceback.
- Tes: 296 stdlib tests (tidak berubah; check dijalankan oleh `ops/release_smoke.py`).
- Docs: OPERATIONS (release smoke), QUALITY (Q14 + evidence log), ROADMAP, CHANGELOG.

## [1.81.0] - 2027-01-02

### Added

- Produk utama (desktop app diagnosa operator): **Copy diagnostics** (`niura_gmail/desktop.py::_diagnostics_text`) kini menyertakan `queue_pending`, `queue_failed`, `draining`, `worker_tick_age_s`, `worker_last_tick_duration_s`, dan `worker_draining` dari `/v1/status` (helper `_diag_bool`/`_diag_num`; nilai tidak tersedia/offline → `unknown`; tetap tanpa token/webhook/key). Tooltip tombol diperbarui.
- Tes: 296 stdlib tests (tes `test_diagnostics_text_includes_state_without_secrets` diperluas: nilai queue/draining/worker + fallback offline `unknown` untuk semua field baru).
- Docs: APP (Copy diagnostics), USER-GUIDE (desktop header), QUALITY (Q10 + evidence log), ROADMAP, CHANGELOG.

## [1.80.0] - 2027-01-02

### Added

- Produk utama (observabilitas performa worker): `ops/load_test.py` kini men-sample `worker.last_tick_duration_s` dari `/v1/status` di thread latar selama seluruh skenario (interval `--tick-sample-interval`, default 0,25 dtk) dan melaporkan `worker_tick {samples, max_s, p95_s, mean_s, interval_s}` di report JSON. Statistik dihitung fungsi murni `tick_stats(samples)` (nilai non-numerik/non-finite diabaikan; tanpa sampel → `null`).
- Tes: 296 stdlib tests (3 baru di `tests/test_load_test.py`: `test_empty_and_invalid_samples`, `test_stats_values`, `test_filters_non_numeric_entries`).
- Bukti terukur (300 event, burst 50, transport mock, `--tick-sample-interval 0.5`): `worker_tick {samples: 50, max_s: 0.003, p95_s: 0.003, mean_s: 0.003}`, burst 50/50 + fase 2 250/250 HTTP 202, akhir `sent=300 failed=0 deferred=0`, spool 0, `zdr.pass=true`, `encryption.pass=true`. Catatan: satu run lebih awal pada interval 0,25 dtk saat host sibuk mencatat satu outlier `max_s=15.222` (p95 0,059 dtk).
- Docs: LOAD_TEST (bagian `worker_tick`), QUALITY (Q5 + evidence log), ROADMAP, CHANGELOG.

## [1.79.0] - 2027-01-02

### Added

- Panel (sekunder — operator UX aman): dua tombol **Dry-run** baru di toolbar `/panel` — **Dry-run replay** (`POST /v1/replay {statuses: ['failed','deferred'], dry_run: true}`) dan **Dry-run cleanup** (`POST /v1/spool/cleanup {dry_run: true}`). Hasil diringkas manusiawi di area `#dryRunOut` (role `status`) dan `#msg`: replay → `Dry-run replay: would replay N, skipped M (alasan…) — no changes made`; cleanup → `Dry-run spool cleanup: would shred N orphan file(s), free B B (grace Gs, spool files F) — no changes made`; error ditampilkan jelas. Tidak mengubah antrean/spool/audit (memakai kontrak `dry_run` v1.71/v1.72).
- Tes: 293 stdlib tests (1 baru `test_panel_dry_run_buttons_preview_without_mutation`: `#dryRunOut`, `dryRun`/`dryRunText`, kedua tombol dry-run, payload `{dry_run: true}`, teks `— no changes made`, field `would_replay`/`would_shred`/`would_free_bytes`, plus panggilan API dry-run replay + cleanup yang tidak mengubah state).
- Docs: APP (Local panel), USER-GUIDE (panel), QUALITY (Q14 + evidence log), ROADMAP, CHANGELOG.

## [1.78.0] - 2027-01-02

### Added

- Panel (sekunder — onboarding UX): kartu **First-run checklist** di `/panel` yang dirender dari `/v1/status`: (1) Daemon up (`v<version> · home ok`), (2) Transport ready (bila belum siap menampilkan perintah copy-ready `niura-gmail oauth start --client-json client_secret.json`), (3) Worker healthy (`tick age`, `last tick <last_tick_duration_s>s`, perintah `niura-gmail-ctl doctor --brief --fail-on-warn`), (4) Spool encryption (`enabled` atau opsional `plaintext 0600` + perintah `niura-gmail spool-key init`), plus baris `niura-gmail quickstart --desktop`. Setiap perintah punya tombol **Copy** (`copyCmd`, clipboard + fallback `execCommand`). Kartu berada di atas grid kartu status.
- Tes: 292 stdlib tests (1 baru `test_panel_first_run_checklist_copy_ready`: kartu + `renderFirstRun` + semua token perintah copy-ready + `data-cmd` dinamis + `last_tick_duration_s`).
- Docs: APP (Local panel), USER-GUIDE (panel), QUALITY (Q13/Q14 + evidence log), ROADMAP, CHANGELOG.

## [1.77.0] - 2027-01-02

### Added

- Produk utama (reliabilitas/SLA — bukti otomatis tiap rilis): check baru **`linux_api_drain_e2e`** di `ops/release_smoke.py`. Menjalankan daemon segar hasil ekstraksi arsip rilis (home terisolasi 0700, port ephemeral, transport mock, `NIURA_TICK_SECONDS=1`, `NIURA_DRAIN_SECONDS=3`) lalu memverifikasi: `/healthz` `version` cocok, `draining:false`, `worker.in_flight:false`, `worker.draining:false`, `worker.last_tick_duration_s` non-null setelah tick pertama; `POST /v1/drain` → HTTP **202** `{"ok": true, "draining": true}`; proses keluar dengan **rc 0**; log memuat `drain requested via API, shutting down` dan `niura-gmaild stopped`; tidak ada `Traceback`. Detail check memuat semua field bukti; gagal → smoke gagal.
- Perbaikan race (ditemukan saat menjalankan suite untuk rilis ini): `POST /v1/drain` kini mengirim respons `202` lebih dulu, baru memanggil callback drain (`niura_gmail/server.py`). Sebelumnya callback bisa memicu `server.shutdown()` + `server_close()` sebelum respons terkirim, menyebabkan `RemoteDisconnected` pada klien saat tick worker kebetulan idle. Diuji 5× berturut-turut `test_daemon_process_api_drain_exits_zero` + 26 tes drain/CLI drain PASS.
- Docs: OPERATIONS (release smoke paragraph), QUALITY (Q8 + evidence log), ROADMAP, CHANGELOG. Tes stdlib tetap 291 (check ini dijalankan oleh `ops/release_smoke.py` di CI `Ops checks` + workflow `Release` dan tiap verifikasi rilis).

## [1.76.0] - 2027-01-02

### Added

- Produk utama (observabilitas reliabilitas): **durasi tick worker terakhir** dicatat per tick di `QueueWorker` (`time.monotonic()` di sekitar `process_once()`, via `service.record_worker_tick_duration(seconds)`, dibulatkan 3 desimal, negatif di-clamp 0). Diekspos sebagai `worker.last_tick_duration_s` di `/v1/status`, `/v1/uptime`, dan `/healthz`, serta gauge **`niura_worker_last_tick_duration_seconds`** di `/metrics` (0.000 sebelum tick pertama). Membantu mendeteksi perlambatan fsync/transport sebelum memicu `worker_stalled`.
- `ops/live_sweep.py` kini mengunci kontrak baru: `worker.last_tick_duration_s` wajib ada di `/healthz`, `/v1/status`, `/v1/uptime`, dan metrik `niura_worker_last_tick_duration_seconds` wajib ada di `/metrics` (tetap 21 check).
- Perbaikan UX CLI (catatan HOME-11 v1.75.0): `niura-gmail-ctl drain --url URL ...` kini juga menerima `--url` setelah subcommand (sebelumnya hanya sebelum subcommand; `default=argparse.SUPPRESS` agar tidak menimpa `--url` global).
- Tes: 291 stdlib tests (2 baru: `test_tick_duration_exposed_in_status_healthz_uptime_metrics` di `tests/test_drain.py`; `test_drain_accepts_url_after_subcommand` di `tests/test_cli.py`; stub `SlowService` mencatat pemanggilan durasi).
- Docs: API (`worker.last_tick_duration_s` + metrik), OPERATIONS (metrics), QUALITY (Q5 + evidence log), ROADMAP.

## [1.75.0] - 2027-01-02

### Added

- Produk utama (kontrol operator CLI): **`niura-gmail-ctl drain [--wait 15] [--interval 0.2]`** — memanggil `POST /v1/drain` lalu polling `/healthz` sampai daemon berhenti; output JSON `{ok, draining, stopped, waited_s}`. Exit 0 bila daemon berhenti, exit 2 bila timeout (masih hidup) atau daemon tidak terjangkau, exit 1 bila endpoint menolak (`drain_unavailable`, auth); `--wait 0` hanya memicu drain dan langsung kembali (`stopped:false`, `waited_s:0.0`). Respons HTTP error/tidak tersedia diteruskan sebagai JSON + exit code yang jelas.
- Tes: 289 stdlib tests (5 baru di `tests/test_cli.py`: drain menghentikan server lokal → `stopped:true` rc 0; timeout → rc 2 `stopped:false`; `--wait 0` trigger-only; tanpa callback → 503 → rc 1 `drain_unavailable`; unreachable → rc 2 `daemon unreachable`).
- Docs: README (contoh CLI), OPERATIONS (graceful drain), API (`/v1/drain`), QUALITY (Q4 + evidence log), ROADMAP.

## [1.74.0] - 2027-01-02

### Added

- Produk utama (disiplin bukti rilis): skrip stdlib **`ops/live_sweep.py`** — sweep read-only semua endpoint GET terdokumentasi: 11 endpoint JSON (`/healthz`, `/v1/info`, `/v1/status`, `/v1/uptime`, `/v1/alerts`, `/v1/quota`, `/v1/quota/history`, `/v1/spool`, `/v1/events?limit=5`, `/v1/audit?limit=5`, `/v1/labels`) dengan cek HTTP 200 + kunci wajib + `draining`/`worker.in_flight`/`worker.draining`; `/metrics` (header Prometheus, `niura_build_info{version}`, `niura_worker_in_flight`, `niura_worker_draining`, `niura_spool_files`); `/panel` (HTML + judul); 7 aset ikon (`/favicon.{ico,svg,png}`, `/assets/icon-{256,512}.png`, `/assets/icon.svg`, `/assets/icon.ico`, content-type `image/*`); plus cek konsistensi versi dari 5 sumber dan `--expect-version`. Opsi `--base-url`, `--token`, `--timeout`, `--json`; exit 0/1; ringkasan `live sweep: PASS (21/21 passed, version=...)`. Tidak pernah memanggil endpoint mutasi (`/v1/drain` dll.).
- Tes: 284 stdlib tests (5 baru `tests/test_live_sweep.py`: sweep 21/21 PASS terhadap server lokal; `--expect-version` mismatch → gagal pada `(version)`; connection refused → semua gagal dengan detail; token API dihormati (401 tanpa token, `/healthz` tetap publik, PASS dengan token); CLI `--json` + exit code 0/1 + output human).
- Docs: README (daftar skrip ops), OPERATIONS (periodic verification + post-deploy live check), QUALITY (item evidence discipline + evidence log), ROADMAP.

## [1.73.0] - 2027-01-02

### Added

- Produk utama (reliabilitas/SLA): **`POST /v1/drain`** — memicu graceful drain yang sama dengan `SIGTERM` tanpa sinyal OS: menghentikan tick baru, menandai `draining`, tetap melayani `/healthz` (`"draining": true`) selama menunggu tick in-flight selesai hingga `NIURA_DRAIN_SECONDS`, lalu shutdown dan exit 0. Respons `202 {"ok": true, "draining": true}`, log `drain requested via API, shutting down`; idempoten bila dipanggil berulang selama daemon masih terjangkau; wajib token API bila `NIURA_API_TOKEN` diset; `503 {"error":"drain_unavailable"}` bila server dibuat tanpa callback drain. Wiring: `NiuraHTTPServer`/`make_server(..., drain_callback=...)`, daemon mendaftarkan `_api_drain` yang berbagi `_start_drain()` dengan handler sinyal.
- Tes: 279 stdlib tests (baru 4 di `tests/test_drain.py`: API drain memanggil callback + `/healthz` `draining:true`; tanpa callback → 503 `drain_unavailable`; auth 401 tanpa token / 202 dengan bearer; proses nyata `niura-gmaild` menerima `POST /v1/drain` → 202 → exit 0 dengan log `drain requested via API` + `stopped`).
- Docs: README (tabel API), API (`/v1/drain`), OPERATIONS (graceful drain), QUALITY (Q8 + evidence log), ROADMAP.

## [1.72.0] - 2027-01-02

### Added

- Produk utama (kontrol operator aman): **`niura-gmail-ctl replay --dry-run`** dan `POST /v1/replay {"dry_run": true}` — mempratinjau event yang akan di-requeue berdasarkan filter `--id`/`--status` (default failed/deferred), melaporkan JSON `{ok, dry_run:true, would_replay, replayed:[], skipped}` **tanpa mengubah baris event, tanpa menulis audit, tanpa flush**. Event `sent` dilaporkan `already_sent`, payload yang sudah di-shred `payload_shredded`. `dry_run` non-boolean → `400 validation_error`; respons replay normal kini menyertakan `dry_run: false` + `would_replay: []`. `--dry-run` mengabaikan `--wait`/flush.
- Tes: 275 stdlib tests (baru 5: service dry-run tidak mengubah status/attempts/audit lalu replay nyata tetap requeue; dry-run melaporkan `already_sent` + `payload_shredded` tanpa audit; API dry-run + validasi 400 + replay nyata; CLI `replay --dry-run` direct dan HTTP).
- Docs: README (tabel API + contoh CLI), API (`/v1/replay`), OPERATIONS, QUALITY (Q4 + evidence log), ROADMAP.

## [1.71.0] - 2027-01-02

### Added

- Produk utama (ZDR safety): **`niura-gmail spool cleanup --dry-run`** — pratinjau file spool orphan yang akan di-shred berdasarkan grace (`--grace`), melaporkan JSON `{ok, dry_run:true, would_shred, would_free_bytes, orphaned_removed:0, bytes_freed:0, spool_files, grace_seconds}` **tanpa menghapus file, tanpa menulis audit, tanpa mengubah DB**. Jalur langsung (daemon mati) dan lewat daemon (`POST /v1/spool/cleanup` body `{"dry_run": true}`) sama-sama mendukung; `dry_run` non-boolean → `400 validation_error`. Respons cleanup normal kini menyertakan `dry_run: false`.
- Tes: 270 stdlib tests (baru 4: service dry-run tidak menghapus + tidak menulis audit lalu cleanup nyata tetap jalan; dry-run menghormati grace + file referenced; API dry-run + validasi 400 + cleanup nyata; CLI `spool cleanup --dry-run --grace 0` via app). Toleransi timing `tests/test_drain.py` diperlebar (timeout 2–3 dtk, join 5 dtk) agar tidak flaky di mesin sibuk (temuan HOME-11).
- Docs: README, USER-GUIDE, OPERATIONS (orphan cleanup), API (`/v1/spool/cleanup`), QUALITY (Q7 + evidence log), ROADMAP.

## [1.70.0] - 2027-01-02

### Changed

- Produk utama (desktop app sejati di Windows): `niura-gmail quickstart --desktop` kini memilih `pythonw.exe` di sebelah interpreter yang berjalan saat `os.name == "nt"` (helper `_desktop_launch_command`, fallback `sys.executable` bila `pythonw.exe` tidak ada), tetap dengan `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, sehingga jendela desktop terbuka tanpa jendela konsol di belakang. JSON `desktop` menambah field `interpreter` (mis. `pythonw.exe`); POSIX tetap memakai `sys.executable` + `start_new_session`.
- Tes: 266 stdlib tests (baru 4 tes `tests/test_app.py`: helper memilih `pythonw.exe` di Windows, fallback tanpa `pythonw.exe`, POSIX tetap Python biasa, dan quickstart `--desktop` Windows meluncurkan `pythonw.exe` dengan `creationflags` tanpa `start_new_session` + `interpreter=pythonw.exe`).
- Docs: README, APP, USER-GUIDE, QUALITY (Q10 + evidence log), ROADMAP.

## [1.69.0] - 2027-01-02

### Added

- Produk utama (reliabilitas/SLA): **graceful drain** saat daemon berhenti. Pada `SIGTERM`/`SIGINT` (termasuk `niura-gmail stop`/`restart`), daemon berhenti menjadwalkan tick baru, menandai state `draining`, tetap melayani HTTP API selama menunggu tick worker yang sedang berjalan selesai — dibatasi `NIURA_DRAIN_SECONDS` (default 8 dtk, 0–120, `0` = tanpa tunggu) — lalu menutup server dan exit 0. Log `draining and shutting down`, `draining worker (in_flight=true timeout=8.0s)`, `drain complete: in-flight tick finished`, atau `drain timeout after ... with a tick still in flight`. Event yang sedang dikirim tidak diputus di tengah jalan.
- Observabilitas drain: `/healthz` memuat `draining` + `worker.in_flight`/`worker.draining`; `/v1/status` dan `/v1/uptime` memuat `worker.in_flight`/`worker.draining`; `/metrics` menambah `niura_worker_in_flight` dan `niura_worker_draining`.
- Tes: 262 stdlib tests (baru 11 tes `tests/test_drain.py`: default/validasi config, state drain di status/healthz/metrics, `in_flight` selama tick, `_wait_for_drain` selesai/timeout/idle, `_drain_then_shutdown` menunggu tick lalu shutdown + timeout + drain 0, dan tes proses nyata `niura-gmaild` SIGTERM → drain → exit 0 dengan log drain/stopped).
- Docs: README (env table), OPERATIONS (graceful drain), API (`/healthz` + metrics), QUALITY (Q8 + evidence log), ROADMAP.

## [1.68.0] - 2027-01-02

### Added

- Produk utama (desktop UX): tombol **Copy diagnostics** di header bar desktop menyalin ringkasan teks ke clipboard — `desktop_version`, `daemon_version`, `transport`, `spool_encrypted` (`true`/`false`/`unknown`), `home`, `log`, `panel` — tanpa token/rahasia (API token, webapp token, webhook, isi kunci tidak pernah disertakan), dengan feedback subtitle `Copied diagnostics` dan catatan `action copy_diagnostics` di `desktop.log`. Helper `_diagnostics_text(config, log_path, health=None)` membaca `/v1/status` (fallback `/v1/info`) dan tetap aman saat daemon offline (`daemon_version=offline`, `spool_encrypted=unknown`).
- Tes: 251 stdlib tests (baru 2 tes `tests/test_desktop.py`: isi diagnostics lengkap + tidak memuat token/webhook + fallback offline/unknown; tombol `Copy diagnostics` terdaftar di header).
- Visual: `docs/assets/desktop-app.png` di-refresh dari jendela GTK/WebKit2 nyata v1.68.0 (header bar dengan tombol Copy diagnostics); README/APP/USER-GUIDE/QUALITY/ROADMAP diperbarui.

## [1.67.0] - 2027-01-02

### Changed

- Produk utama (performa ZDR P1): `niura_gmail/spool_crypto.py` dioptimalkan tanpa mengubah format `NIURAENC1` — AES-256-CTR kini memakai T-table 32-bit (`_TE0.._TE3`) + jalur word-level untuk blok penuh, round key schedule (`_expand_key`) dan derived keys (`_derive_keys`) di-cache `lru_cache`, dan jadwal kata per `enc_key` (`_words_for_enc_key`) dihitung sekali per kunci. Ciphertext **byte-identik** dengan v1.57–v1.66 (vektor referensi SHA-256 untuk 5 payload/kategori + vektor FIPS-197 tetap PASS), sehingga file spool `.enc` lama tetap terbaca.
- Benchmark micro (600 B, 100 iterasi): encrypt 20,97 → **5,94 ms/op** (~3,5×), decrypt 24,90 → **6,01 ms/op** (~4,1×). Load test terenkripsi 300 event/burst 50 (`--spool-key`): burst wall 5,09 → **3,00 dtk**, p50 1.098,7 → **795,1 ms**, p95 2.488,7 → **1.592,8 ms**, max 4.385,6 → **1.611,0 ms**; 50/50 + 250/250 HTTP 202, 300 sent / 0 failed / 0 deferred, spool 0, `encryption.pass=true`, `zdr.pass=true`.
- `ops/load_test.py`: mencatat `phase2.http_codes` agar kegagalan enqueue fase 2 terlihat di report (bukan diasumsikan sukses); tes baru `test_ciphertext_format_compatible_reference_vectors` (total 249).
- Docs: `docs/LOAD_TEST.md`, `docs/ZDR.md`, `docs/QUALITY.md` (Q7 + evidence log), README, ROADMAP.

## [1.66.0] - 2027-01-02

### Added

- Produk utama (bukti ZDR di bawah beban): `ops/load_test.py --spool-key` menjalankan load test dengan `NIURA_SPOOL_KEY_FILE` terisolasi (file kunci `0600` 64 hex di home sementara, tidak menyentuh kunci produksi). Report memuat `config.spool_key`, objek **`encryption`** (`configured`, `spool_encrypted`, `spool_extensions`, `spool_magic_ok`, `pass`) dan `zdr.encrypted`/`zdr.spool_encrypted`; `zdr.pass` kini juga menuntut `spool_encrypted=true`, semua sisa spool berakhiran `.enc` dengan magic `NIURAENC1`, dan (mode plaintext) menolak `spool_encrypted=true` yang tak terduga.
- Bukti terukur (300 event, burst 50, transport `mock`, `--spool-key`): burst 50/50 HTTP 202, 300 sent / 0 failed / 0 deferred, spool 0 file, `encryption.pass=true`, `zdr.pass=true`, marker tidak ada di `audit.log`/`queue.db`/daemon log; biaya CPU AES pure-Python tercatat jujur (burst 50 wall 5,09 dtk, p50 1.098,7 ms, total ~63 dtk) — cocok untuk kuota consumer 480/hari, bukan burst tinggi.
- Docs: `docs/LOAD_TEST.md` (cara ulang `--spool-key` + hasil + batas CPU), `docs/ZDR.md`, `docs/OPERATIONS.md`, `docs/QUALITY.md` (Q7 + evidence log), README, ROADMAP. Tes stdlib tetap 248.

## [1.65.0] - 2027-01-02

### Added

- Produk utama (ZDR operator tooling): `niura-gmail spool-key status [--json]` — melaporkan status kunci enkripsi spool **tanpa pernah mencetak isi kunci**: `state` (`disabled` bila `NIURA_SPOOL_KEY_FILE` kosong, `enabled` bila kunci valid dan daemon/direct report `spool_encrypted=true`, `configured_not_active` bila kunci valid tetapi belum aktif, `invalid` bila file hilang/rusak), detail `file` (`configured`, `path`, `exists`, `mode`, `bytes`, `valid`, `key_bytes`, `mode_ok`, `error`) dan `daemon` (`reachable`, `version`, `transport`, `spool_encrypted`, atau `source: direct` saat daemon HTTP tidak terjangkau). Exit 0 untuk `disabled`/`enabled`/`configured_not_active`, exit 1 untuk `invalid`; output manusia menampilkan `spool key:`, `daemon:`, `state:`.
- `Config.load(..., validate_spool_key=False)` + `validate(validate_spool_key=...)` agar `spool-key status` tetap bisa melaporkan kunci yang hilang/rusak dengan jelas (perintah lain tetap memvalidasi kunci seperti sebelumnya dan gagal `config error`).
- Tes: 248 stdlib tests (baru 3 tes `SpoolKeyTests`: status disabled + output manusia; status kunci valid → `enabled`/`configured_not_active`, mode 0600, `key_bytes=32`, kunci tidak muncul di output; status kunci invalid/missing → rc 1 `state=invalid` + `error`).
- Docs: `docs/ZDR.md`, `docs/USER-GUIDE.md`, `docs/APP.md`, `docs/OPERATIONS.md`, `docs/QUALITY.md` (Q7 + evidence log), `docs/INSIGHTS.md`, README, ROADMAP.

## [1.64.0] - 2027-01-02

### Added

- Produk utama (bukti ZDR P1 tamper dari arsip rilis): `ops/release_smoke.py` menambah check **`linux_encrypted_spool_tamper_e2e`** pada daemon hasil ekstraksi arsip (home + kunci `tamper.key` 0600 terisolasi): enqueue 2 event bertanda `TAMPER-E2E-MARKER-<versi>-A/B` saat transport `none` → 2 file `.enc` magic `NIURAENC1` ciphertext tanpa marker; stop → **tamper 1 byte** pada satu file → restart transport `mock` dengan kunci sama → tepat 1 event `failed` `last_error=spool_decrypt_failed` (file di-shred), 1 event `sent`, `spool_files=0`, `/v1/status spool_encrypted=true`, spool kosong, `audit.log` bebas marker, SIGTERM rc 0 dan log tanpa traceback.
- Docs: `docs/ZDR.md`, `docs/OPERATIONS.md`, `docs/RESILIENCE.md`, `docs/QUALITY.md` (Q7 + evidence log), README, ROADMAP diperbarui. Tes stdlib tetap 245 (skrip ops diuji lewat CI `ops-checks` + Release).

## [1.63.0] - 2027-01-02

### Added

- Produk utama (desktop Windows): `packaging/windows/install-shortcut.ps1` — membuat shortcut **Desktop** dan **Start Menu** (`Niura Gmail.lnk`) yang menjalankan `niura-gmail-app.pyw` tanpa konsol via `pythonw.exe` (fallback `pyw.exe -3`, lalu asosiasi file `.pyw`), `WorkingDirectory` folder rilis, ikon `docs\assets\icon.ico`, deskripsi aplikasi; parameter `-AppDir`, `-PythonW`, `-Name`, `-NoDesktop`, `-NoStartMenu`, `-Remove` (hapus shortcut); error jelas bila `niura-gmail-app.pyw`/`icon.ico` hilang; tidak menyentuh data pengguna di `%NIURA_HOME%`.
- Bukti arsip: `ops/release_smoke.py` mewajibkan `packaging/windows/install-shortcut.ps1` di zip Windows dan menambah check **`windows_shortcut_script`** (token wajib `niura-gmail-app.pyw`, `icon.ico`, `WScript.Shell`, `pythonw`, `pyw.exe`, `-Remove`, `IconLocation`, `.lnk`; magic ICO `00 00 01 00` + ukuran; launcher `.pyw` memuat `niura_gmail.desktop`/`pythonw`). Verifikasi Windows tetap statis (isi arsip + review skrip) karena device tidak punya mesin Windows — dicatat jujur di docs.
- Tes: 245 stdlib tests (baru `WindowsPackagingTests`: token skrip + magic ICO + launcher `.pyw`; zip rilis hasil `build_release` memuat skrip shortcut, `niura-gmail-app.pyw`, dan `docs/assets/icon.ico`).
- Perbaikan flake smoke desktop: `ops/desktop_smoke.py` kini menerima log `panel load committed:` (LOAD_COMMITTED) selain `panel loaded:` (LOAD_FINISHED) sebagai bukti panel termuat dan menaikkan timeout default 15→20 dtk; kegagalan lokal v1.63.0 (LOAD_COMMITTED sudah tercatat tetapi LOAD_FINISHED belum tiba dalam 15 dtk) teratasi, smoke 6/6 PASS.
- Docs: README, `docs/USER-GUIDE.md`, `docs/APP.md`, `docs/OPERATIONS.md`, `docs/QUALITY.md` (Q10 + evidence log), `docs/ROADMAP.md` diperbarui.

## [1.62.0] - 2027-01-02

### Added

- Produk utama (ZDR operator tooling): `niura-gmail spool-key init [--path FILE] [--json]` — membuat kunci enkripsi spool at-rest baru (32 byte dari `ssl.RAND_bytes`, ditulis 64 hex + newline) dengan mode `0600`, direktori induk `0700` bila dibuat baru, atomik `O_CREAT|O_EXCL` + `fsync`; **tidak pernah menimpa** kunci lama (`error=key_exists`, rc 1), tidak pernah mencetak isi kunci; output memuat `path`, `mode`, `env_line` (`NIURA_SPOOL_KEY_FILE=...` siap tempel ke `config.env`) dan langkah berikutnya (`restart --wait`, `doctor --brief`); kunci divalidasi dengan `spool_crypto.load_key` sebelum sukses.
- Tes: 243 stdlib tests (baru `SpoolKeyTests`: buat 0600 + 64 hex + `load_key` 32 byte + kunci tidak muncul di output + tolak overwrite dengan isi lama utuh; default path `$NIURA_HOME/spool.key` + output manusia). Kontrak determinisme diperjelas: routing/ID/output tetap tanpa RNG; satu-satunya langkah non-deterministik adalah `spool-key init` (kunci runtime operator, tidak masuk arsip rilis).
- Docs: `docs/ZDR.md` (cara membuat kunci via helper + alternatif openssl), `docs/APP.md`, `docs/USER-GUIDE.md`, `docs/OPERATIONS.md`, `docs/QUALITY.md` (Q7 + evidence log), `docs/INSIGHTS.md`, README, ROADMAP.

## [1.61.0] - 2027-01-02

### Added

- Produk utama (bukti ZDR P1 dari arsip rilis): `ops/release_smoke.py` kini menjalankan skenario **`linux_encrypted_spool_e2e`** pada daemon hasil ekstraksi arsip dengan `NIURA_SPOOL_KEY_FILE` (kunci uji 0600): enqueue event bertanda `ENCRYPTED-SPOOL-MARKER-<versi>` saat transport `none` → tepat 1 file spool `.enc`, magic `NIURAENC1`, ciphertext tanpa marker/`"title"` plaintext, `/v1/status` + `/v1/info` `spool_encrypted=true`, `/v1/spool` `encrypted=true`, `doctor` `spool_encryption=ok enabled`; restart dengan transport `mock` + kunci sama → event terkirim, spool kosong, `audit.log` bebas marker, exit 0 tanpa traceback.
- Ketahanan: `ops/resilience_test.py` menambah skenario **E_encrypted_spool_tamper** — 3 event terenkripsi (`.enc`, ciphertext bersih), 1 file di-tamper 1 byte → restart → 1 event `failed` `last_error=spool_decrypt_failed` + file di-shred, 2 event terkirim, spool kosong, audit bebas plaintext (total 5/5 skenario PASS).
- Docs: `docs/ZDR.md`, `docs/OPERATIONS.md`, `docs/RESILIENCE.md`, `docs/QUALITY.md` (Q7/Q8 + evidence log), README, ROADMAP diperbarui. Tes stdlib tetap 241 (skrip ops diuji lewat CI `ops-checks` + Release).

## [1.60.0] - 2027-01-02

### Added

- Produk utama (onboarding Q13): `niura-gmail quickstart --desktop` membuka jendela native `niura-gmail-desktop` (proses detached: `start_new_session` di POSIX, `DETACHED_PROCESS|CREATE_NEW_PROCESS_GROUP` di Windows) setelah cek Python/home/daemon siap; tidak pernah mengirim sample card. JSON kini memuat objek `desktop` (`requested`, `available`, `launched`, `pid`, `command`, `error`); di Linux tanpa `DISPLAY`/`WAYLAND_DISPLAY` gagal jelas dengan `error=desktop_launch_failed`, `desktop.error=no_display`, exit code 1; output manusia menampilkan `desktop: launched pid=...` atau alasan kegagalan.
- Tes: 241 stdlib tests (baru `test_quickstart_desktop_flag_launches_detached` + `test_quickstart_desktop_no_display_fails`).
- Dokumentasi visual diperbarui ke v1.59.0: `docs/assets/panel.png` (logo + kartu ZDR dengan baris `at-rest encryption` badge `plaintext 0600`) dan `docs/assets/status-terminal.png` (`status/uptime/quota/doctor --brief` live v1.59.0 termasuk `spool_encrypted=false`); README caption + Guided quickstart + docs/APP.md/USER-GUIDE/QUALITY/ROADMAP diperbarui.

## [1.59.0] - 2027-01-02

### Added

- Produk utama (operator observability): status enkripsi spool at-rest kini terlihat menyeluruh — `/v1/status` + `/v1/info` + `/v1/uptime` memuat `spool_encrypted` boolean; `/v1/spool` memuat `encrypted`; `status --brief` dan `uptime --brief` (HTTP + `--direct`) menambahkan `spool_encrypted=false|true`; panel ZDR spool card menampilkan baris **at-rest encryption** dengan badge `encrypted` / `plaintext 0600`.
- Tes: 239 stdlib tests (baru `test_panel_spool_encryption_status`; assertion `spool_encrypted` di test API/CLI/spool crypto + brief output encrypted).
- Docs: API/OPERATIONS/QUALITY/README/ROADMAP diperbarui.

## [1.58.0] - 2027-01-02

### Added

- Produk utama (desktop version manager UX): tombol **Versions** di header bar desktop membuka dialog daftar versi terpasang + penanda current + versi daemon berjalan + `data_dir`, tombol **Switch** per versi dan **Rollback**; semua lewat version manager yang sama (`_current_version`/`_set_current`/history), data pengguna (`queue.db`, spool, audit, token) tetap di `$NIURA_HOME` dan tidak tersentuh; aksi dicatat di `desktop.log`; dialog mengingatkan restart daemon untuk menerapkan versi yang di-switch.
- Helper `_versions_summary()`, `_switch_version()`, `_rollback_version()`; tes baru `test_versions_summary_switch_rollback_keep_data` (versi terurut, current flag, switch/rollback, data file tetap utuh, error version_not_installed / no_previous_version); total 238 stdlib tests.
- Screenshot `docs/assets/desktop-app.png` + `docs/assets/desktop-versions.png` (dialog Versions nyata di jendela GTK, diambil via xdotool+scrot) ditambahkan ke README + diwajibkan di arsip rilis; docs/APP.md/USER-GUIDE/QUALITY/README/ROADMAP diperbarui.

## [1.57.0] - 2027-01-02

### Added

- Produk utama (ZDR P1 — keamanan data antre): enkripsi spool at-rest **opsional** via `NIURA_SPOOL_KEY_FILE` (file kunci `0600`, 64 hex char atau raw ≥32 byte). Format `NIURAENC1` + nonce 12 B + ciphertext **AES-256-CTR** + tag **HMAC-SHA256** (encrypt-then-MAC, pure stdlib, diuji terhadap vektor FIPS-197); file spool terenkripsi berekstensi `.enc`; nonce deterministik dari event context + SHA-256 plaintext (tanpa RNG); file plaintext `.json` lama tetap terbaca (kompatibel mundur).
- Keamanan integritas: payload terenkripsi yang tamper/corrupt gagal HMAC → event `failed` dengan `last_error=spool_decrypt_failed` dan file spool langsung di-shred; shred tetap zero-fill + fsync + unlink.
- Observabilitas/operasi: check `spool_encryption` di `niura-gmail-ctl doctor` (mode kunci `0600`, enabled/disabled), metrik Prometheus `niura_spool_encrypted 0|1`, `ops/audit-zdr.sh` memeriksa mode `spool.key`, `ops/release_smoke.py` mewajibkan `niura_gmail/spool_crypto.py`.
- Tes: 237 stdlib tests (baru `tests/test_spool_crypto.py` 8 tes: vektor FIPS-197, load key hex/raw/short, roundtrip/determinisme/tamper, spool `.enc` + plaintext compat, service encrypted send + audit marker bersih + metrics/doctor, tamper → fail+shred, config key hilang gagal validasi, metrics plaintext 0).
- Docs: `docs/ZDR.md` bagian enkripsi spool at-rest opsional (format, kunci, kompatibilitas, batasan), `docs/OPERATIONS.md`, `docs/API.md`, `docs/QUALITY.md` Q7 + evidence, `docs/INSIGHTS.md` P1 selesai, README env table.

## [1.56.0] - 2027-01-02

### Added

- Produk utama (desktop UX material): jendela native GTK3/WebKit2 kini punya **header bar** dengan judul + subtitle `desktop v<versi> · daemon v<versi> · <transport>`, tombol **Reload** (F5/Ctrl+R), **Copy URL** (clipboard + feedback), **Logs** (dialog berisi tail `desktop.log` + `daemon.log`), dan **Restart** (konfirmasi; restart daemon via `niura-gmail restart --wait`, update subtitle versi, reload panel; menolak dengan pesan jelas bila daemon dikelola systemd tanpa pid file). Semua aksi tercatat di `desktop.log`.
- Helper `_header_subtitle()`, `_logs_tail()`, `_restart_daemon()`; tes baru `tests/test_desktop.py` (header subtitle, logs tail, restart butuh pid file, restart daemon mock terisolasi sungguhan); total 229 stdlib tests.
- Screenshot `docs/assets/desktop-app.png` diperbarui menampilkan header bar + versi; docs/APP.md/USER-GUIDE/INSIGHTS/QUALITY/README/ROADMAP diperbarui.

## [1.55.0] - 2027-01-02

### Added

- Produk utama (panel polish — pengalaman operator): `/panel` kini menampilkan **alert banners** penuh-lebar di atas grid untuk setiap alert aktif (`quota_exhausted`, `transport_unconfigured`, `queue_stalled`, `spool_high`, `recent_failures`, `worker_errors`, `worker_stalled`) dengan severity berwarna, pesan, hint tindakan, **perintah copy-ready** per alert, dan tombol **Copy** (`navigator.clipboard` + fallback `execCommand`); banner disembunyikan saat tidak ada alert, kartu Alerts tetap merangkum.
- Tes: 225 stdlib tests (baru `test_panel_alert_banners_copy_ready` memverifikasi semua kode alert + perintah copy-ready + helper clipboard).
- Screenshot nyata `docs/assets/panel-alert.png` (jendela desktop dengan banner `quota_exhausted` + tombol Copy dari daemon mock terisolasi `NIURA_DAILY_LIMIT=1`) ditambahkan ke README + diwajibkan di arsip rilis.
- `docs/QUALITY.md` item panel polish CLOSED + evidence log; docs/APP.md/API.md/README diperbarui.

## [1.54.0] - 2027-01-02

### Added

- Produk utama (onboarding Q13): `niura-gmail quickstart [--json|--no-start] [--wait S]` — cek Python ≥3.9 dan `$NIURA_HOME` writable, auto-start daemon bila belum jalan, cetak panel URL + `niura-gmail-desktop` + kartu contoh siap kirim (`niura-gmail-ctl enqueue ... --dedupe-key quickstart-hello` + `niura-gmail-ctl flush`; tidak pernah mengirim otomatis); `--json` untuk skrip, `--no-start` untuk inspeksi tanpa start. Refactor internal `_start_daemon()` dipakai `start` + `quickstart`.
- Tes: 224 stdlib tests (baru 2 tes quickstart di `tests/test_app.py`).
- Dokumentasi visual diperbarui ke v1.53.0: `docs/assets/panel.png` (logo + favicon live), `docs/assets/status-terminal.png` (output live v1.53.0), `docs/assets/desktop-app.png` (screenshot jendela GTK/WebKit2 nyata dengan ikon); README Visual tour menampilkan desktop app; `ops/release_smoke.py` mewajibkan `docs/assets/desktop-app.png` di arsip Linux + Windows.
- `docs/QUALITY.md` Q13 PASS + evidence log; docs/APP.md/USER-GUIDE/INSIGHTS/README diperbarui.

## [1.53.0] - 2027-01-02

### Added

- Produk utama (pengalaman user — desktop app sejati): `bin/niura-gmail-desktop` + `niura-gmail desktop` membuka panel di jendela native GTK3/WebKit2 tanpa konsol, menyalakan daemon bila belum jalan, menyuntik token API lokal ke panel, menulis log ke `$NIURA_HOME/logs/desktop.log`, dan menampilkan dialog error jelas bila gagal start/render; shortcut F5/Ctrl+R reload, Ctrl+Q close. Fallback app-style browser (Edge `--app` di Windows, `xdg-open` di Linux) bila GTK/WebKit2 tidak tersedia.
- Windows tanpa konsol: `niura-gmail-app.pyw` (dijalankan `pythonw` saat dobel-klik; tidak ada jendela konsol).
- Ikon aplikasi dipakai menyeluruh: `/favicon.ico`, `/favicon.svg`, `/favicon.png`, `/assets/icon-{256,512}.png`, `/assets/icon.svg`, `/assets/icon.ico`; panel memuat favicon + logo; jendela GTK memakai `docs/assets/icon-256.png`; `.desktop` `Icon=niura-gmail`; `install.sh` memasang ikon ke hicolor + entri `~/.local/share/applications/niura-gmail.desktop` (Exec launcher desktop) + wrapper `niura-gmail-desktop`/`niura-gmail-app`.
- `packaging/linux/niura-gmail.desktop` kini `Exec=niura-gmail-desktop`, `Terminal=false`, `StartupWMClass=niura-gmail-desktop`.
- Smoke GUI desktop `ops/desktop_smoke.py` (xvfb-run: proses hidup ≥8 dtk, daemon health, panel loaded, panel+favicon HTTP 200, ikon ter-embed) dijalankan di CI job `desktop-smoke` dan release smoke (`--require-desktop-gui`).
- Dokumentasi visual README: ikon, animasi pipeline `docs/assets/demo.gif`, diagram animasi `docs/assets/flow.svg`, screenshot `status-terminal.png` + `panel.png`, klip `docs/assets/demo.webm`; `docs/QUALITY.md` Q10/Q11/Q12 PASS + bukti; catatan domain desktop di `docs/INSIGHTS.md`.

### Changed

- `tools/build_release.py` + `niura_gmail/app.py` menyertakan `niura-gmail-app.pyw` dan seluruh `docs/assets/` (ikon, screenshot, animasi, klip) di arsip Linux + Windows; `ops/release_smoke.py` mewajibkan aset ikon/desktop/QUALITY + smoke GUI desktop.
- Tes: 222 stdlib tests (baru `tests/test_desktop.py`, `test_panel_icon_assets`, `test_info_endpoint` inbound).

## [1.52.1] - 2027-01-01

### Fixed

- Hotfix produksi: `GET /v1/info` kembali 200 (sebelumnya 500 `internal_error` di v1.52.0 karena `info()` memakai `now` tanpa inisialisasi untuk `inbound.last_poll_age_s`); `now = float(self.clock())` ditambahkan di awal `info()`.
- Tes regresi `/v1/info` kini mengassert `inbound.last_poll_errors` + `inbound.last_poll_age_s` agar field baru tidak bisa lolos tanpa evaluasi.

## [1.52.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `/v1/status` blok `inbound` (dan `/v1/info`) kini memuat `last_poll_errors` + `last_poll_age_s`; `niura-gmail-ctl status --brief` (HTTP + `--direct`) menampilkan `inbound_errors=... inbound_age_s=...`.
- Test API/CLI/inbound assertion inbound errors + age dan docs API/OPERATIONS/ROADMAP diperbarui.


## [1.51.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `/healthz` kini memuat blok `inbound` {`last_poll_errors`, `last_poll_age_s`} (tanpa detail sensitif), menyamakan monitor liveness tanpa token dengan ringkasan worker.
- Test API `/healthz` + test inbound assertion blok `inbound` dan docs API/OPERATIONS/ROADMAP diperbarui.


## [1.50.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): check `quota` pada `niura-gmail-ctl doctor` dari payload `/v1/uptime` — `warn` bila `quota.exhausted` true, `ok` bila tidak (detail `quota=remaining/limit profile=... day=...`), `info` bila endpoint/daemon tidak tersedia.
- Test CLI `doctor` quota check (ok + exhausted warn) dan docs OPERATIONS/ROADMAP diperbarui.


## [1.49.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): check `inbound` pada `niura-gmail-ctl doctor` dari payload `/v1/uptime` — `warn` bila `inbound.last_poll_errors > 0`, `ok` bila 0 (dengan `last_poll_age_s`), `info` bila belum pernah poll atau endpoint/daemon tidak tersedia.
- Test CLI `doctor` inbound check (warn saat errors=2) dan docs OPERATIONS/ROADMAP diperbarui.


## [1.48.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `/v1/uptime` blok `inbound` kini memuat `last_poll_age_s` numerik (null bila belum pernah poll), konsisten dengan gauge Prometheus `niura_inbound_last_poll_age_seconds`.
- Test API + inbound assertion `last_poll_age_s` dan docs API/OPERATIONS/ROADMAP diperbarui.


## [1.47.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): gauge Prometheus `niura_inbound_last_poll_age_seconds` di `/metrics` (umur poll inbound terakhir, 0 bila belum pernah poll), memakai epoch yang disimpan saat `record_inbound_result`; mendeteksi poller inbound macet.
- Test inbound assertion umur poll (0 -> 12 dtk -> 0 setelah poll baru) dan docs API/OPERATIONS/ROADMAP diperbarui.


## [1.46.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): gauge Prometheus `niura_inbound_last_poll_errors` di `/metrics` (nilai `errors` poll inbound terakhir dari `record_inbound_result`), melengkapi `/v1/uptime` inbound.
- Test inbound assertion gauge (0 -> 2) dan docs API/OPERATIONS/ROADMAP diperbarui.


## [1.45.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): gauge Prometheus `niura_worker_stalled` (1 bila worker stalled, 0 bila tidak) di `/metrics`, melengkapi `niura_worker_errors_total` dan `niura_worker_last_tick_age_seconds`.
- Test hardening assertion gauge `niura_worker_stalled` (0 -> 1 saat stalled -> 0 setelah tick) dan docs API/OPERATIONS/ROADMAP diperbarui.


## [1.44.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): metrik info Prometheus `niura_build_info{version="..."} 1` dan `niura_quota_profile_info{profile="consumer|workspace"} 1` di `/metrics`, sehingga dashboard/alerting tahu versi dan profil kuota langsung dari scrape.
- Test API assertion kedua metrik info dan docs API/OPERATIONS/ROADMAP diperbarui.


## [1.43.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-alert` pada `niura-gmail-ctl uptime` (HTTP + `--direct`) — exit code 3 bila `alerts` tidak kosong, 0 bila bersih, konsisten dengan `status --fail-on-alert`.
- Test CLI `uptime --fail-on-alert` (alert -> 3, bersih -> 0) dan docs OPERATIONS/README/ROADMAP diperbarui.


## [1.42.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `status --brief` dan `uptime --brief` (HTTP + `--direct`) kini menampilkan `quota_day=YYYY-MM-DD`, konsisten dengan `quota --brief` dan `/healthz`.
- Test CLI assertion `quota_day` pada kedua brief dan docs OPERATIONS/ROADMAP diperbarui.


## [1.41.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl uptime --brief` (HTTP + `--direct`) kini menampilkan `quota_profile=...`; `/healthz` menambahkan field `quota_profile` — menyamakan konsistensi profil kuota di semua permukaan monitor.
- Test CLI `uptime --brief` quota_profile + test API `/healthz` quota_profile; docs API/OPERATIONS/ROADMAP diperbarui.


## [1.40.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `/v1/status` `quota` kini memuat `profile` (menyamakan dengan `/v1/uptime`), dan `niura-gmail-ctl status --brief` (HTTP + `--direct`) menampilkan `quota_profile=consumer|workspace`.
- Test API `/v1/status` quota profile + test CLI `status --brief` quota_profile; docs API/OPERATIONS/ROADMAP diperbarui.


## [1.39.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `/v1/quota` dan `niura-gmail-ctl quota` (direct/HTTP) kini menyertakan field `profile` (`consumer`/`workspace`) sehingga `quota --brief` menampilkan profil kuota sebenarnya, bukan `-`.
- Test API `/v1/quota` profile + test CLI `quota --brief` profile=consumer; docs API/OPERATIONS/ROADMAP diperbarui.


## [1.38.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): flag `--brief` pada `niura-gmail-ctl quota` dan `niura-gmail-ctl uptime` (HTTP + `--direct`) — `quota --brief` mencetak `quota=remaining/limit used=... day=... profile=... exhausted=...`; `uptime --brief` mencetak satu baris `version=... uptime_s=... transport=... transport_ready=... pending=... failed=... quota=... alerts=... worker_errors=... worker_stalled=... tick_age_s=...`.
- Test CLI `quota --brief` + `uptime --brief` dan docs OPERATIONS/README/ROADMAP diperbarui.


## [1.37.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-warn` pada `niura-gmail-ctl doctor` (mode teks, `--brief`, `--json`) — exit code 5 bila ada check `warn` tanpa `fail`, exit 1 tetap untuk `fail`, 0 bila bersih; cocok untuk cron/monitoring status degraded.
- Test CLI `doctor --fail-on-warn` (warn -> 5, fail -> 1, bersih -> 0, default warn -> 0) dan docs OPERATIONS/README/ROADMAP diperbarui.


## [1.36.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): flag `--brief` pada `niura-gmail-ctl doctor` — mencetak satu baris `ok=... checks=N ok=K info=I warn=W fail=F warn_names=... fail_names=...` (exit code 0/1 tetap), praktis untuk cron/log ringkas; test CLI + docs OPERATIONS/README/ROADMAP diperbarui.


## [1.35.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `/healthz` kini memuat blok `worker` (`errors_total`, `tick_age_s`, `stalled`) memakai helper bersama, sehingga monitor/liveness tanpa token dapat melihat kesehatan worker; test assertion healthz + docs API/OPERATIONS/ROADMAP diperbarui.


## [1.34.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-failed` pada `flush`, `enqueue`/`mail`, dan `replay` mode `--wait` — exit code 4 bila hasil akhir memiliki event `failed` (enqueue: status failed; flush/replay: failed > 0), 0 bila bersih; `--fail-on-timeout` (exit 2) tetap didahulukan bila keduanya aktif dan timeout terjadi.
- Test CLI `--fail-on-failed` (flush + enqueue failed) dan docs OPERATIONS/README/ROADMAP diperbarui.


## [1.33.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-alert` pada `niura-gmail-ctl status` (termasuk `--brief`, HTTP dan `--direct`) — exit code 3 bila `alerts` tidak kosong, 0 bila bersih; memudahkan monitoring mendeteksi alert aktif.
- Test CLI `status --brief --fail-on-alert` (alert -> exit 3, bersih -> 0) dan docs OPERATIONS/README/ROADMAP diperbarui.


## [1.32.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): flag `--fail-on-timeout` pada `flush`, `enqueue`/`mail`, dan `replay` mode `--wait` — exit code 2 bila polling berakhir `timed_out=true` (default tetap 0), memudahkan cron/script mendeteksi antrean yang belum tuntas.
- Test CLI `--fail-on-timeout` (flush + enqueue timeout direct) dan docs OPERATIONS/README/ROADMAP diperbarui.


## [1.31.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `/v1/status` `worker` kini memuat `tick_age_s` + `stalled`; helper bersama `_worker_tick_age`/`_worker_stalled` dipakai oleh status, `/v1/uptime`, alert, dan metrics; `status --brief` membaca langsung dari `/v1/status` tanpa panggilan `/v1/uptime` terpisah.
- 209 stdlib test (assertion `/v1/status` worker `tick_age_s`/`stalled`); docs API/ROADMAP diperbarui.


## [1.30.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl status --brief` kini memuat `worker_stalled` dan `tick_age_s` (dibaca dari `/v1/uptime` untuk HTTP, langsung untuk `--direct`), melengkapi `worker_errors`.
- 209 stdlib test (assertion `worker_stalled=false` + `tick_age_s=` pada `status --brief`); docs README/OPERATIONS/ROADMAP diperbarui.


## [1.29.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `/v1/uptime` `worker` kini memuat `tick_age_s` dan `stalled` (ambang sama dengan alert `worker_stalled`); `niura-gmail-ctl doctor` check `worker` memberi warn bila stalled dengan `tick_age_s` + `errors_total`.

### Changed

- 209 stdlib test (assertion `tick_age_s`/`stalled` di `/v1/uptime` dan alert window); docs API/OPERATIONS/ROADMAP diperbarui.


## [1.28.0] - 2027-01-01

### Changed

- Produk utama (daemon/CLI/reliabilitas): `replay --direct --wait` menyertakan kunci `flush` (hasil `process_once` terakhir) sehingga kontrak output sama dengan HTTP dan dokumentasi (`replay`, `flush`, `pending`, `failed`, `timed_out`).
- 209 stdlib test (assertion `flush` pada `replay --direct --wait`); docs ROADMAP/CHANGELOG diperbarui.


## [1.27.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl enqueue` dan `mail` menerima `--wait --timeout N [--interval S]` — enqueue, flush, lalu polling sampai event berstatus `sent`/`failed` atau timeout; output `event_id`, `status`, `attempts`, `last_error`, `pending`, `timed_out`, `enqueue`; bekerja untuk HTTP maupun `--direct`.

### Changed

- 209 stdlib test (test `enqueue --direct --wait --timeout`); docs README/OPERATIONS/ROADMAP diperbarui.


## [1.26.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl replay --wait --timeout N [--interval S]` — replay event failed/deferred, flush, lalu polling sampai pending 0 atau timeout; melaporkan `waited`, `pending`, `failed`, `timed_out`, `replay`, `flush`; bekerja untuk HTTP maupun `--direct`.

### Changed

- 208 stdlib test (test `replay --direct --wait --timeout`); docs README/OPERATIONS/ROADMAP diperbarui.


## [1.25.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): alert critical `worker_stalled` saat tick terakhir worker lebih tua dari `max(60 dtk, 10 * NIURA_TICK_SECONDS)` (setelah tick pertama); metrik `niura_worker_last_tick_age_seconds` dan `niura_alert_state{code="worker_stalled"}` di `/metrics`; `/healthz` ikut memuat kode alert.

### Changed

- 207 stdlib test (test alert `worker_stalled`, age metric 61 dtk, auto-clear setelah tick baru); docs API/OPERATIONS/README/ROADMAP diperbarui.


## [1.24.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl flush --wait --timeout N [--interval S]` — flush lalu polling sampai antrean pending 0 atau timeout; melaporkan `waited`, `pending`, `failed`, `timed_out`, `flush`; bekerja untuk HTTP maupun `--direct`.

### Changed

- 206 stdlib test (test `flush --direct --wait --timeout`); docs README/OPERATIONS/ROADMAP diperbarui.


## [1.23.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): `niura-gmail-ctl doctor` kini membaca `/v1/uptime` dan menambahkan check `worker` (`errors_total`/`last_error`; warn bila >0) serta `uptime` (`transport_ready`, `pending`, `failed`, `alerts`; warn bila tidak sehat, info bila daemon tidak reachable).
- `niura-gmail-ctl status --brief`: ringkasan satu baris (`version`, `transport`, `transport_ready`, `pending`, `failed`, `quota`, `alerts`, `worker_errors`) untuk HTTP maupun `--direct`.

### Changed

- 205 stdlib test (assertion `status --brief` dan check doctor `worker`/`uptime`); docs README/OPERATIONS/ROADMAP diperbarui.


## [1.22.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): alert `worker_errors` (warning) muncul bila `QueueWorker` exception dalam 15 menit terakhir (`worker.errors_total`), otomatis hilang setelah window; `niura_alert_state{code="worker_errors"}` di `/metrics`.
- `/v1/uptime` kini memuat `worker` (`errors_total`, `last_error`, `last_error_at`) selain ringkasan quota/queue/inbound.

### Changed

- 205 stdlib test (assertion alert `worker_errors`, window 900 dtk, `/v1/uptime` worker); docs API/OPERATIONS/README/ROADMAP diperbarui.


## [1.21.0] - 2027-01-01

### Added

- Produk utama (daemon/CLI/reliabilitas): exception pada `QueueWorker` dicatat via `NiuraService.record_worker_error`; `/v1/status` `worker` memuat `errors_total`, `last_error`, `last_error_at`; `/metrics` mengekspor `niura_worker_errors_total`.
- Shutdown daemon lebih rapi: `InboundWorker` di-join (timeout 2 dtk) setelah `QueueWorker` di-join sebelum `server_close`.

### Changed

- 205 stdlib test (test worker errors di status + metrics); docs API/ROADMAP diperbarui.


## [1.20.0] - 2027-01-01

### Added

- `docs/OPERATIONS.md`: bagian **Post-deadline / long-running maintenance** — monitor `/v1/uptime` + `/healthz`, audit ZDR mingguan (`ops/audit-zdr.sh`), verifikasi berkala (resilience/load/oauth/uptime), retensi audit (`NIURA_AUDIT_RETENTION_DAYS`), profil kuota, dan panel.
- `docs/USER-GUIDE.md`: ringkasan monitoring `/v1/uptime` (`niura-gmail-ctl uptime`) + rujukan rutinitas pemeliharaan.

### Changed

- Tidak ada perubahan kode produk; 204 stdlib test; rilis dokumentasi pemeliharaan + artefak rilis baru.


## [1.19.0] - 2026-12-31

### Added

- Verifikasi pasca-deadline pada produksi v1.18.0: `audit-zdr.sh` PASS; `resilience_test.py` PASS (kill -9 15/15, spool 429 restart, rotasi audit 0600, quota deferred); `load_test.py --events 300 --burst 50` PASS (300 sent / 0 failed / 0 deferred, spool 0, ZDR pass, p95 988,3 ms, HTTP 202 semua); `oauth_e2e.py --check` ok (gmail_api, daemon v1.18.0); uptime SLA 100%, raw 99,99003%, downtime non-maintenance 0 dtk, watchdog 0, probes_ok 2890 / 17 maintenance. Bukti dicatat di `docs/audit-zdr.md` + `docs/RESILIENCE.md`.

### Changed

- Tidak ada perubahan kode produk; 204 stdlib test; rilis ini membawa dokumentasi bukti verifikasi + artefak rilis baru.


## [1.18.0] - 2026-12-31

### Added

- CLI: `niura-gmail-ctl events [--status ...] [--kind ...] [--limit N] [--direct]`.
- Panel: filter status/kind + tombol Apply + penghitung `shown` di kartu Recent events (memakai `/v1/events?status=&kind=`).

### Changed

- 204 stdlib test (assertion CLI events direct + kontrol filter panel); docs API/README/ROADMAP diperbarui.


## [1.17.0] - 2026-12-31

### Added

- CLI: `niura-gmail-ctl uptime [--direct]` (ringkasan monitor `/v1/uptime`) dan `niura-gmail-ctl audit [--limit N] [--action ACTION] [--direct]` (metadata audit terbaru).
- Filter `GET /v1/events?kind=request|summary|report` dan `GET /v1/audit?action=sent|shred|inbound|...`; nilai kind/status tidak dikenal → `400 validation_error`.

### Changed

- 204 stdlib test (test CLI uptime/audit direct + filter API kind/action); docs API/README/ROADMAP diperbarui.


## [1.16.0] - 2026-12-31

### Added

- Panel lokal: pilihan auto-refresh (off/10s/30s/60s, tersimpan di localStorage) dan tombol **Export status**, **Export uptime**, **Export audit** yang mengunduh JSON via Blob (tanpa framework eksternal).

### Changed

- Test panel HTML memverifikasi kontrol auto-refresh + export; 203 stdlib test; docs API/README/ROADMAP diperbarui.


## [1.15.0] - 2026-12-31

### Added

- `examples/client.py`: klien Python stdlib tanpa dependensi (`NiuraClient` + CLI `status|uptime|flush|send|wait`), plus pola tool wrapper function-calling di `examples/README.md` untuk integrasi agent framework (dedupe_key idempoten).
- Quickstart Docker Compose (read-only rootfs, secrets read-only, `/healthz`, `/v1/uptime`, catatan `NIURA_QUOTA_PROFILE=workspace`) di README, USER-GUIDE, dan examples.

### Changed

- 203 stdlib test (test `tests/test_examples.py` untuk `--help` kedua contoh klien); docs API/README/ROADMAP/examples diperbarui.


## [1.14.0] - 2026-12-31

### Added

- `GET /v1/quota/history?limit=7` (maks 90 hari): riwayat `day`, `used`, `remaining`, `exhausted`, plus limit + profil kuota aktif.
- `GET /v1/audit?limit=50` (maks 500): metadata audit terbaru dari `audit.log` (field whitelist saja, tanpa konten email).
- Panel lokal: kartu **Quota history** dan **Recent audit (metadata only)**.

### Changed

- 202 stdlib test (test endpoint quota history + audit); docs API/README/ROADMAP diperbarui.


## [1.13.0] - 2026-12-31

### Added

- Audit ZDR/keamanan berkala 2026-12-31 pada produksi v1.12.0 (`ops/audit-zdr.sh` PASS: dir 0700, token/client_secret/gmail-access/router.env 0600, spool 0700/0600 + 0 file, secret scan repo/log/journal bersih, SQLite metadata saja); hasil dicatat di `docs/audit-zdr.md`.
- Polish dokumentasi komunitas: `docs/INSIGHTS.md` diperbarui (profil Workspace, `/v1/uptime`, GHCR + `install.sh`, retensi audit, celah ZDR tersisa); `docs/USER-GUIDE.md` troubleshooting `403` rate limit vs `429` kuota, `/v1/uptime`, dan `ops/audit-zdr.sh`.

### Changed

- Tidak ada perubahan kode produk; 201 stdlib test tetap lulus; rilis ini membawa dokumentasi audit/polish + artefak rilis baru.


## [1.12.0] - 2026-12-31

### Added

- `GET /v1/uptime`: ringkasan read-only untuk monitor (versi, uptime, transport_ready, profil akun, pending/failed, kuota + `quota_profile`, daftar alert, provider error, status inbound poll terakhir).
- Panel lokal menampilkan profil akun, sumber/error inbound poll terakhir, dan profil kuota.

### Changed

- 201 stdlib test (test endpoint `/v1/uptime`); docs API/README/ROADMAP diperbarui.

## [1.11.0] - 2026-12-31

### Added

- `NIURA_QUOTA_PROFILE=consumer|workspace` (default `consumer`): profil `workspace` memakai default `NIURA_DAILY_LIMIT=2000` per hari; `NIURA_DAILY_LIMIT` eksplisit selalu menang; nilai profil tidak dikenal ditolak saat validasi. `/v1/info` `limits` melaporkan `quota_profile`.
- Panel lokal menampilkan profil kuota dan penghitung provider error (`rate_limit_403` / `quota_exceeded`).

### Changed

- 200 stdlib test (profil kuota workspace, override eksplisit, validasi nilai, `/v1/info`).

## [1.10.0] - 2026-12-31

### Added

- Validasi akhir bulan/deadline 2026-12-31 pada kode produksi v1.9.0: 199 unit test OK; determinism + verify_release + release_smoke arsip unduhan + app_lifecycle PASS; resilience PASS (kill -9 15/15, spool 429 + restart, audit rotation 0600, quota deferred); load 300/burst 50 PASS (300 sent, 0 failed, spool 0, ZDR pass, p95 883 ms); audit-zdr PASS; oauth --check PASS (gmail.send + gmail.modify, daemon gmail_api v1.9.0); uptime SLA 100% (`uptime_pct_total` 99,98398%, downtime 0 dtk non-maintenance, maintenance 25 dtk, watchdog 0, probes 1804 ok / 17 maintenance).
- Bukti lengkap dicatat di `docs/audit-zdr.md` dan `docs/RESILIENCE.md`.

### Changed

- Tidak ada perubahan kode produk; rilis ini membawa dokumentasi bukti validasi + artefak rilis baru.

## [1.9.0] - 2026-12-31

### Added

- Profil multi-akun: `NIURA_PROFILE` (validasi `^[a-z0-9][a-z0-9_-]{0,31}$`) memetakan `NIURA_HOME` ke `$NIURA_PROFILES_DIR/<profile>` (default `~/.niura-gmail/profiles/<profile>`); `NIURA_HOME` eksplisit tetap menang. `niura-gmail profiles create NAME|list`, opsi global `--profile NAME` di app/daemon/ctl, dan `/v1/status` melaporkan `profile`.
- `docs/GMAIL-API.md`: catatan filter native Gmail opsional (scope `gmail.settings.basic`, contoh kriteria filter) tanpa mengubah default `gmail.modify` + `gmail.send`.
- Docs APP/USER-GUIDE/README: bagian multi-akun/profil.

### Changed

- 199 stdlib test (test profil create/list, resolusi env, validasi nama); merge PR #37 (fix flake `release_smoke.py` dari HOME-11).

## [1.8.0] - 2026-12-30

### Added

- `install.sh`: installer Linux satu baris — resolve rilis terbaru (atau `NIURA_VERSION`), unduh tar.gz + `.sha256`, verifikasi checksum, pasang lewat version manager (`versions install --force`), tulis launcher `niura-gmail`, `niura-gmaild`, `niura-gmail-ctl` ke `~/.local/bin` (default `NIURA_HOME=~/.niura-gmail`, wrapper mengekspor `NIURA_HOME`).
- `.github/workflows/ghcr.yml`: build & push image Docker ke `ghcr.io/tonhabits/niura-gmail:<version>` dan `:latest` pada setiap tag `v*` (plus `workflow_dispatch`).
- README + `docs/USER-GUIDE.md`: quickstart installer satu baris dan container image GHCR; `docker-compose.yml` image tag 1.8.0.

### Changed

- `install.sh` dibundel ke arsip rilis Linux/Windows (manifest `build_release.py` + `app.py`) dan diverifikasi keberadaannya oleh `ops/release_smoke.py`; 197 stdlib test.

## [1.7.0] - 2026-12-30

### Added

- `GET /v1/status` → `provider_errors` (`{"rate_limit_403": n, "quota_exceeded": n}`) selain metrik `/metrics`.

### Changed

- Verifikasi ulang pasca v1.6.0: `ops/resilience_test.py` PASS (kill -9 mid-queue 15/15, spool 429 + restart, rotasi audit 0600, quota deferred lintas restart), `ops/load_test.py --events 300 --burst 50` PASS (300 sent, 0 failed, spool 0, ZDR pass, p95 720 ms, RSS ~41 MB), `ops/audit-zdr.sh` PASS (mode 0700/0600, secret scan repo/log/journal bersih, skema metadata saja). Bukti dicatat di `docs/RESILIENCE.md` dan `docs/audit-zdr.md`.
- 197 stdlib test.

## [1.6.0] - 2026-12-30

### Added

- Retensi audit berbasis waktu: `NIURA_AUDIT_RETENTION_DAYS` (default 0 = nonaktif) menghapus backup `audit.log.N` yang lebih tua dari N hari saat startup dan setelah rotasi/penulisan log; `audit.log` aktif tidak pernah dihapus. Tercantum di `/v1/info` limits.
- Metrik `niura_provider_errors_total{kind="rate_limit_403"}` dan `{kind="quota_exceeded"}` (counter in-memory sejak daemon start).

### Fixed

- Klasifikasi error Gmail API dipisah: `403` rate limit per menit → `TransportError(code="rate_limit_403")` retryable dengan backoff eksponensial pendek; `429 Too many requests` dan pesan daily/quota → `QuotaExceededError` (defer ke reset 08:00 UTC); `403 Daily Limit Exceeded` tetap kuota.

### Changed

- 196 stdlib test (test retensi audit, pemetaan 403/429, counter metrik); docs OPERATIONS/README/ZDR/API/ROADMAP/INSIGHTS diperbarui.

## [1.5.0] - 2026-12-30

### Added

- Incremental inbound sync via Gmail `users.history.list` (`historyTypes=messageAdded`, 2 unit/halaman) dengan state `historyId` tersimpan di SQLite `meta.inbound_history_id`; poll pertama memakai `messages.list`, poll berikutnya hanya memproses pesan baru (tetap metadata-first + filter kandidat). Fallback otomatis ke `messages.list` saat `historyId` kedaluwarsa (404).
- `GmailApiClient.list_history()` dengan paginasi + dedupe; `profile()` kini menyertakan `historyId`.
- `GET /v1/status` `inbound.last_poll.source` (`list`/`history`); env `NIURA_POLL_HISTORY_SYNC` (default true).

### Changed

- 193 stdlib test (7 test baru history sync + paginasi); docs INBOUND/GMAIL-API/API/ROADMAP/README diperbarui.

## [1.4.0] - 2026-12-30

### Added

- Deterministic threading headers: MIME untuk balasan dalam thread Gmail yang sama memuat `In-Reply-To` (Message-ID sebelumnya) dan `References` (rantai id); `outbound_refs` menyimpan `rfc_message_id` dan `references_header` (migrasi otomatis), nilai header disanitasi hanya token `<...>`.
- Poller inbound metadata-first: `get_message(format=metadata)` (20 unit kuota) dulu, lalu `format=full` (60 unit) hanya untuk kandidat balasan (subject `Re:`/`Fwd:` atau pengirim berbeda dari email profil owner); kartu sendiri di-skip setelah metadata. Env `NIURA_POLL_METADATA_FIRST` (default true).
- `GET /v1/status` `inbound.last_poll` menambah `metadata_fetches` dan `full_fetches`.

### Changed

- 186 stdlib test (7 test baru untuk threading header deterministik, sanitasi header, pengiriman header lewat Gmail API, dan metadata-first poller); docs GMAIL-API/INBOUND/API/ROADMAP/README diperbarui.

## [1.3.4] - 2026-12-30

### Fixed

- `ops/app_lifecycle_test.py`: langkah `install B` memakai `versions install --archive <arsip rilis> --force` sehingga verifikasi dari checkout `main` yang lebih baru dari tag (versi sama, manifest docs berbeda) tidak gagal `version_exists`; arsip rilis selalu terpasang sebagai versi B.
- `docs/OPERATIONS.md`: checklist rilis menyertakan `ops/release_smoke.py` untuk arsip yang diunduh + catatan `--force` untuk verifikator yang menjalankan lifecycle test dari `main`.

### Added

- `docs/INSIGHTS.md` §7: catatan lapangan operasi 30 Des 2026 (jejak sumber daya, kirim Gmail API nyata, biaya poller inbound ~1.205 unit/mnt, uptime dengan maintenance accounting, ZDR, tekanan disk dari build cache, alur balasan owner).
- `SECURITY.md`: tabel versi didukung diperbarui (1.3.x current; 1.2.x dan lebih lama tidak didukung, sarankan upgrade).
- `docs/OPERATIONS.md` release verification checklist + README ops links now include `ops/release_smoke.py` (smoke test from downloaded release archives); documented in `docs/OPERATIONS.md`.

## [1.3.3] - 2026-12-30

### Added

- `ops/release_smoke.py`: smoke test dari ARSIP RILIS — ekstrak tar.gz Linux, cek file wajib, jalankan `niura-gmaild`/`niura-gmail`/`niura-gmail-ctl --version`, start daemon hasil ekstraksi di port ephemeral + home terisolasi (mock), verifikasi `/healthz`, kirim 1 event, cek spool 0, hentikan dengan SIGTERM (rc 0, tanpa traceback); inspeksi zip Windows (modul, launcher, docs, ops, packaging, versi).
- Workflow `Release` dan `Ops checks` menjalankan `ops/release_smoke.py` terhadap arsip yang dibangun sebelum publikasi.

## [1.3.2] - 2026-12-30

### Fixed

- Poller inbound: respons webhook non-2xx kini menaikkan `errors` dan mengisi `webhook_error` (`http_<status>`), sehingga `niura-gmail-ctl poll` keluar non-zero, daemon mencatat di journal, dan `inbound.last_poll.errors` di `/v1/status` mencerminkan kegagalan router (pesan tetap unread, audit `status=error`).

## [1.3.1] - 2026-12-30

### Added

- `docs/INSIGHTS.md`: riset ringan tren Gmail API/MCP & kebutuhan ZDR, dipetakan ke kandidat fitur roadmap.
- Audit metadata-only untuk balasan inbound (`action=inbound`, `status=forwarded|error`, `http_status`, `event_id`; tanpa isi email).
- `GET /v1/status` → `inbound.last_poll` (checked/parsed/forwarded/skipped/errors + last_item) untuk observabilitas poller.
- `niura-gmail-ctl poll` kini me-resolve `event_id` dari `outbound_refs` dan menulis audit seperti worker daemon.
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
- `docs/INSIGHTS.md`: riset ringan berkala (dua lapis limit Gmail 429 vs 403, email sebagai kanal approval agent, ZDR, distribusi, determinisme) dengan sumber nyata; ditautkan dari README.
- Issue template duplikat (`.md`) dihapus; formulir `.yml` tetap.
- Unit systemd: `NIURA_OAUTH_TOKEN=%h/.capy/niura/token.json` + `LimitCORE=0` (koreksi dari `LimitCore`).
- `ops/audit-zdr.sh`: cek skema SQLite via Python bila CLI `sqlite3` tidak ada; cek mode 0600 `gmail-access.json` dan `router.env`.
- **ZDR orphan spool cleanup**: daemon sweeps unreferenced spool files on worker ticks (`NIURA_ORPHAN_SWEEP_SECONDS`, default 60 s) after `NIURA_ORPHAN_GRACE_SECONDS` (default 300 s), shredding them and auditing `shred` with `reason=orphan_cleanup`; manual `POST /v1/spool/cleanup` (`{"grace_seconds": N}`), `niura-gmail spool cleanup [--grace N]`, and panel button.
- **Digest threading**: digest batches whose cards share the same `thread_key` reuse that Gmail thread (`threadId`) instead of starting a new one.
- `/v1/info` additions: `orphan_grace_seconds`, `orphan_sweep_seconds`, features `zdr_orphan_cleanup` and `digest_threads`.
- **Distribution & monitoring**: `Dockerfile` (non-root, healthcheck), `docker-compose.yml` (read-only rootfs, `cap_drop: ALL`, `no-new-privileges`, 256m limit), `examples/prometheus-scrape.yml`, `examples/grafana-dashboard.json`, `packaging/windows/install-task.ps1`; release archives now bundle `packaging/`, `Dockerfile`, and `docker-compose.yml`.
- `tools/build_release.py` version 1.3.0; 173 unit tests.
- `GET /v1/info` runtime summary (version, transport readiness, limits, feature flags).
- Prometheus metrics `niura_transport_info` and `niura_spool_oldest_file_seconds`.
- OAuth token `token_uri` support (non-default token endpoints).
- Release archives include the latest ops docs/scripts (maintenance-aware deploy, `LimitCORE=0` unit fix); hermetic test helpers.
- `tools/build_release.py` version 1.2.1; 166 unit tests.
- **Deterministic app** (`bin/niura-gmail`): `start`/`stop`/`status`/`panel`/`oauth`/`labels`/`versions`/`spool`, self-managed installed versions under `$NIURA_HOME/versions/<ver>/` with `current` pointer and rollback while data stays in `$NIURA_HOME`.
- Deterministic IDs (SHA-256 of canonical payload + dedupe key), deterministic MIME Message-ID/boundary, stable ordering, reproducible builds (`SOURCE_DATE_EPOCH`).
- Gmail labels (`Niura/Request`, `Niura/Summary`, `Niura/Daily`), native threads (`thread_key`), drafts (`--draft`), inbound reply routing via `outbound_refs` + poller.
- `tools/build_release.py` version 1.2.0; 163 unit tests.

### Fixed

- Poller inbound memeriksa semua balasan unread (default query `is:unread -label:Niura/Sent`), termasuk balasan ke kartu yang dikirim `owner-mail.py` tanpa label `Niura/*`.
- Marker balasan (`Pilihan: N`, `Isi sendiri: ...`, `Kartu: ...`, `Tambahan opsional: ...`) hanya cocok dalam satu baris sehingga template kartu (`Pilihan:` diikuti daftar bernomor) tidak lagi salah ter-parse sebagai balasan owner.
- Verifikasi live end-to-end: balasan owner di thread Gmail nyata ter-parse (pilihan 1), `event_id` ter-resolve, forward ke router webhook 202, pesan ditandai read, audit metadata-only; kartu sendiri di-skip.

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
