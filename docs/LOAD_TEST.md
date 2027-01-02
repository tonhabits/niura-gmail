# Load test Niura Gmail (30 Des 2026)

Hasil simulasi beban tinggi: **1.500 event/hari** dengan **burst 100 event** paralel,
diukur terhadap `niura-gmaild` v1.0.0 lewat HTTP API nyata (`ops/load_test.py`) dengan
transport `mock` (tidak mengirim email sungguhan; kode jalur antrean/kuota/digest/ZDR
sama). Mesin uji: instabox-tesoci (4 vCPU AMD EPYC, 8 GB RAM, Python 3.13).

## Cara ulang

```bash
# skenario 1: akun Gmail consumer, kuota 480 email/hari (default)
python3 ops/load_test.py --events 1500 --burst 100 --daily-limit 480 --out /tmp/lt-480.json
# skenario 2: paksa batching/digest (reserve habis, semua dikirim)
python3 ops/load_test.py --events 1500 --burst 100 --daily-limit 480 --force-batch --out /tmp/lt-batch.json
# skenario 3: Google Workspace, kuota 2000 email/hari
python3 ops/load_test.py --events 1500 --burst 100 --workspace --out /tmp/lt-ws.json
```

Script juga menguji ZDR bermarker: penanda unik `ZDR-PROBE-<acak>` ditulis ke setiap
payload; setelah selesai, penanda tidak boleh ada di spool, `audit.log`, file SQLite,
maupun log daemon.

## Ringkasan hasil

| Skenario | Event | Email terkirim | Event/email | Burst 100 (dinding) | Latensi enqueue p50 / p95 | RSS daemon | ZDR marker |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Consumer 480/hari (tanpa paksa batch) | 1.500 | 480 (884 event terkirim; 616 ditunda ke jendela kuota berikutnya) | 1,84 | 4,29 s (23,3 event/s) | 597 ms / 1.418 ms | 40 MB | PASS |
| Consumer 480/hari + batching paksa | 1.500 | 202 | 7,43 | 7,41 s (13,5 event/s) | 1.079 ms / 2.091 ms | 44 MB | PASS |
| Workspace 2.000/hari | 1.500 | 1.500 | 1,00 | 7,19 s (13,9 event/s) | 980 ms / 2.405 ms | 46 MB | PASS |

Catatan: burst 100 dipicu paralel 16 koneksi; angka dinding termasuk waktu worker
memproses antrean di latar belakang (mesin uji juga menjalankan thread lain, jadi angka
latensi variatif). `202 Accepted` untuk 100/100 event di ketiga skenario; 0 gagal.

## Efektivitas batching

- Mode pressure aktif ketika `force_batch` atau jumlah event due > sisa kuota, atau sisa
  kuota ≤ `NIURA_BATCH_RESERVE` (default 60).
- Dengan batching, **1.500 event terkirim dalam 202 email** (7,4 event/email, penghematan
  86,5%) — ini yang membuat jumlah *event*/hari bisa jauh melampaui kuota *email*/hari.
- Tanpa pressure (kuota besar, mis. Workspace), event dikirim satu-per-satu agar
  threading/label per event terjaga; 1.500 event tetap selesai tanpa antrean (0 pending).

## Throughput & memori

- Enqueue: puluhan event/detik lewat HTTP paralel; latensi p50 ~0,6–1,1 dtk saat burst
  100 (didominasi fsync spool 0600 + commit SQLite per event — disengaja untuk durabilitas).
- Drain: worker latar belakang menghabiskan ribuan event dalam hitungan detik setelah
  burst; 1.500 event selesai < 3 menit termasuk pacing antarkelompok.
- Memori: **RSS 40–46 MB** (idle/burst) — jauh di bawah `MemoryMax=256M` unit systemd.

## In-process load test (v1.0.0, `tools/loadtest.py`)

`python3 tools/loadtest.py --events 1500 --rate 100 --json`:
1.500 event dipecah 100/menit → 1.500 terkirim dalam **189 email digest** (7,9
event/email, rasio penghematan 87,4%), 0 gagal/tertunda; enqueue p50 7 ms, p95 92,5 ms;
flush p95 53,8 dtk (digerus oleh worker); spool setelah selesai 0 file.

## Encrypted spool load test (v1.66.0)

```bash
python3 ops/load_test.py --events 300 --burst 50 --spool-key --port 8798 --out /tmp/lt-enc.json
```

`--spool-key` membuat file kunci `0600` (64 hex) di home sementara dan menjalankan
daemon dengan `NIURA_SPOOL_KEY_FILE` — kunci produksi tidak disentuh. Report JSON
memuat `config.spool_key` dan objek `encryption` (`configured`, `spool_encrypted`,
`spool_extensions`, `spool_magic_ok`, `pass`); `zdr.pass` menuntut
`spool_encrypted=true`, semua sisa spool berakhiran `.enc` dengan magic
`NIURAENC1`, serta marker konten tetap tidak ada di `audit.log`, `queue.db`,
maupun daemon log.

Hasil terukur (instabox, 2027-01-02, v1.66.0, 300 event, burst 50, transport `mock`):
burst 50/50 HTTP `202`; antrean akhir `sent=300 failed=0 deferred=0`; spool 0 file;
`encryption {configured:true, spool_encrypted:true, pass:true}`; `zdr.pass=true`
(marker bersih di audit/DB/log). Biaya CPU enkripsi AES-256-CTR + HMAC-SHA256
pure-Python terlihat jujur: burst 50 wall **5,09 dtk** (p50 1.098,7 ms, p95
2.488,7 ms, max 4.385,6 ms) dan total skenario ~63 dtk — jauh lebih lambat dari
mode plaintext, tetapi memadai untuk kuota consumer 480 email/hari; untuk burst
tinggi dengan enkripsi, optimasi AES pure-Python atau batch flush bisa jadi
pekerjaan lanjutan.

### Optimasi v1.67.0 (T-table AES + cache key schedule)

`niura_gmail/spool_crypto.py` kini memakai T-table 32-bit untuk AES-256-CTR,
jalur word-level untuk blok penuh, serta `lru_cache` untuk round key schedule
dan derived keys. Format `NIURAENC1` tidak berubah — ciphertext byte-identik
dengan v1.57–v1.66 (dikunci oleh tes vektor referensi SHA-256 + vektor
FIPS-197). Hasil ukur ulang:

| Metrik (300 event, burst 50, `--spool-key`) | v1.66.0 | v1.67.0 |
| --- | --- | --- |
| Micro encrypt 600 B (100×) | 20,97 ms/op | **5,94 ms/op** (~3,5×) |
| Micro decrypt 600 B (100×) | 24,90 ms/op | **6,01 ms/op** (~4,1×) |
| Burst 50 wall | 5,09 dtk | **3,00 dtk** |
| Enqueue p50 / p95 / max | 1.098,7 / 2.488,7 / 4.385,6 ms | **795,1 / 1.592,8 / 1.611,0 ms** |
| Total skenario | ~63 dtk | **~44 dtk** |

Hasil v1.67.0: burst 50/50 HTTP 202, fase 2 250/250 HTTP 202 (kini tercatat di
`phase2.http_codes`), 300 sent / 0 failed / 0 deferred, spool 0,
`encryption.pass=true`, `zdr.pass=true`. Sisa latensi enqueue didominasi fsync
spool + commit SQLite per event (durabilitas yang disengaja), bukan lagi AES.

## Statistik durasi tick worker (`worker_tick`, v1.80.0)

`ops/load_test.py` kini men-sample `worker.last_tick_duration_s` dari `/v1/status`
di thread latar selama seluruh skenario (default tiap 0,25 dtk; atur dengan
`--tick-sample-interval S`) dan melaporkannya di report JSON:

```json
"worker_tick": {"samples": 50, "max_s": 0.003, "p95_s": 0.003, "mean_s": 0.003, "interval_s": 0.5}
```

Nilai non-numerik / non-finite diabaikan; tanpa sampel → `samples: 0` dan
`max_s/p95_s/mean_s: null`. Statistik dihitung `tick_stats(samples)` (fungsi
murni, dites di `tests/test_load_test.py`, 3 tes).

Hasil terukur (instabox, 2027-01-02, v1.80.0, 300 event, burst 50, transport
`mock`, `--tick-sample-interval 0.5`, port 8798): `worker_tick {samples: 50,
max_s: 0.003, p95_s: 0.003, mean_s: 0.003, interval_s: 0.5}`; burst 50/50 HTTP
202, fase 2 250/250 HTTP 202, akhir `sent=300 failed=0 deferred=0`, spool 0,
`zdr.pass=true`, `encryption.pass=true`. Catatan jujur: satu run lebih awal
dengan interval 0,25 dtk saat mesin sedang sibuk mencatat satu outlier
`max_s=15.222` (p95 tetap 0,059 dtk, mean 0,3749 dtk) — sampling melaporkan apa
adanya, termasuk gangguan host lain.

## Batas yang jujur

- Transport `mock` mengukur antrean/kuota/digest/ZDR, bukan latensi jaringan Google.
  Latensi Gmail API nyata (HTTPS) ditambahkan per email (~0,2–0,6 dtk) saat OAuth aktif.
- Kuota Gmail tidak ditembus: dengan akun consumer 480/hari, 616 event dari 1.500
  **ditunda** (status `deferred`) sampai reset kuota 08:00 UTC — perilaku yang benar.
- Angka di atas dari satu host; skrip dapat dijalankan ulang kapan saja.
