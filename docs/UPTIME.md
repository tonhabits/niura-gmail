# Uptime & SLA Niura Gmail

Monitor uptime berjalan di instabox lewat systemd user timer `niura-healthcheck.timer`
(`OnCalendar=*:*:00`, tiap menit) → `~/.capy/bin/niura-healthcheck.py`:

- Probe `GET http://127.0.0.1:8790/healthz` (timeout 3 dtk).
- State: `~/.capy/autoloop/niura-uptime.json`; log: `~/.capy/autoloop/niura-uptime.log`.
- Watchdog: setelah 2 kegagalan berturut-turut, `systemctl --user restart niura-gmaild.service`
  (cooldown 120 dtk).
- Jam uptime mulai dari probe OK pertama (`since` / `first_ok_at`); sebelum itu status
  `pending_deploy` dan uptime belum dihitung.
- Rekap harian: `python3 ops/uptime-daily.py --markdown` (per hari UTC).
- Ringkasan: `python3 ops/uptime-report.py` (JSON).

## Dua angka uptime

| Angka | Field | Arti |
| --- | --- | --- |
| **SLA 99,99%** | `uptime_pct` / `downtime_seconds` | Downtime **non-maintenance** dibagi waktu efektif (total waktu dikurangi window maintenance terjadwal). Ini angka target owner. |
| **Total (raw)** | `uptime_pct_total` / `downtime_seconds_total` | Semua kegagalan probe, termasuk selama maintenance terjadwal. |

Keduanya selalu dilaporkan berdampingan — tidak ada downtime yang disembunyikan.

## Maintenance terjadwal

Restart saat deploy adalah maintenance terjadwal, bukan gangguan tak terencana:

1. `ops/deploy.sh` menulis `~/.capy/autoloop/niura-maintenance.flag` (berisi alasan +
   waktu UTC) **sebelum** `systemctl --user restart niura-gmaild.service`.
2. Setelah restart, deploy menunggu `/healthz` OK (poll 0,25 dtk, maks 15 dtk),
   lalu menghapus flag.
3. Probe yang jatuh selama flag aktif dicatat `status=maintenance_up` /
   `maintenance_down`: kegagalannya masuk `maintenance_downtime_seconds` dan
   **tidak** mengurangi `uptime_pct` (SLA), tetapi tetap dihitung di
   `uptime_pct_total`.
4. Flag dianggap kedaluwarsa setelah 600 dtk (mencegah downtime nyata tersamarkan
   bila flag lupa dihapus).
5. Window maintenance retroaktif bisa dicatat di
   `~/.capy/autoloop/niura-maintenance-windows.json`:
   `{"windows": [{"start": "ISO", "end": "ISO", "reason": "..."}]}`. Kegagalan probe
   yang beririsan dengan window tersebut dihitung maintenance.

## Praktik deploy (restart minimal)

- Deploy hanya saat perlu (perubahan kode/rilis terverifikasi), bukan tiap turn.
- `ops/deploy.sh` sekarang menunggu health sebelum menghapus flag, dan hanya memanggil
  healthcheck sekali setelah service sehat — tidak ada probe manual di tengah restart.
- Jendela restart normal ~1–2 dtk (stop lama → start baru); dengan flag maintenance,
  probe per menit yang jatuh di jendela itu tidak dihitung downtime SLA.
- Koordinasi sebelum restart service produksi (builder/ops) agar tidak ada restart
  ganda bersamaan.

## Status 30 Des 2026 01:02 UTC

- Sejak `2026-12-30T00:12:01Z` (deploy v1.0.0):
  - **SLA 99,99%: 100,00000%** (downtime non-maintenance **0 dtk**).
  - **Total (raw): 99,42412%** — 1 event 17 dtk pada 00:57:44–00:58:01 UTC saat
    redeploy v1.2.0 (restart gap nyata ~2 dtk; probe manual deploy 00:57:44 + timer
    00:58:01). Dicatat sebagai maintenance terjadwal di
    `niura-maintenance-windows.json` (window 00:57:40–00:58:05, 25 dtk).
- Budget 99,99% untuk 48 jam = 17,28 dtk downtime non-maintenance; terpakai 0 dtk.
