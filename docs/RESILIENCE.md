# Uji ketahanan Niura Gmail (30 Des 2026)

`ops/resilience_test.py` menjalankan empat skenario chaos terkendali di home
sementara (transport `mock`/`none`, port terpisah, tidak menyentuh produksi).
Hasil pada v1.1.0: **PASS** semua.

```bash
python3 ops/resilience_test.py          # cetak ringkas
python3 ops/resilience_test.py --json   # JSON lengkap
```

## Skenario & hasil

| Skenario | Langkah | Hasil v1.1.0 |
| --- | --- | --- |
| A — `kill -9` saat antrean berisi | 15 event masuk (transport `none`, antrean 15), `SIGKILL` daemon, restart dengan transport `mock` | **PASS** — 15/15 terkirim setelah restart, 0 event hilang, spool 0 file |
| B — batas spool + restart | `NIURA_MAX_SPOOL_FILES=2`, transport `none`: event 1–2 `202`, event ke-3 `429 spool_full`; restart → tetap `429`; transport `mock` → antrean habis | **PASS** — kode `[202, 202, 429]`, alert `spool_high` + `transport_unconfigured`, spool 0 file setelah drain |
| C — rotasi audit log | `NIURA_AUDIT_MAX_BYTES=1024`, 12 event | **PASS** — `audit.log`, `.1`, `.2`, `.3` semua mode `0600` |
| D — kuota habis + restart | `NIURA_DAILY_LIMIT=1`, 3 event → 1 email terkirim (batching/digest bisa membawa 1–2 event), sisanya deferred; restart | **PASS** — kuota email terpakai ≤ 1, total 3 event utuh, status antrean identik sebelum/sesudah restart |

## Pelajaran operasional

- Event yang sudah di-`deferred` (mis. karena kuota/transport error) disimpan di
  SQLite + spool dan **selamat dari restart**; `next_attempt_at` tetap dihormati
  (backoff), jadi setelah restart event akan dicoba lagi saat jatuh tempo.
- Batas spool menolak event baru dengan `429 spool_full` tanpa merusak antrean
  yang ada; setelah transport pulih, antrean kembali normal.
- `audit.log` dirotasi dengan aman (file lama `.1..n`, mode `0600`).
- Uji ini tidak menyentuh layanan systemd produksi; watchdog systemd/healthcheck
  (`niura-healthcheck.py`, restart setelah 2 kegagalan berturut-turut) tetap
  melindungi daemon di instabox.
