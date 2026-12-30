# Determinisme Niura Gmail

Arahan owner (30 Des 2026 00:40 UTC): Niura Gmail dirilis sebagai **aplikasi murni
deterministik** dengan API koneksi native mandiri ke Gmail (app mengelola daemon,
OAuth, kuota, antrean, versi sendiri). Dua build/run dengan input sama harus
menghasilkan **output byte-identik**.

## Kontrak determinisme

| Area | Input sama | Output wajib |
| --- | --- | --- |
| Build rilis | tree git sama + `SOURCE_DATE_EPOCH` sama | `niura-gmail-<ver>-linux-x86_64.tar.gz`, `...-windows-x86_64.zip`, `*.sha256` byte-identik (sha256 sama) |
| Render email | event sama + clock sama | subject, HTML, teks byte-identik |
| Antrean / DB | urutan event sama + clock sama | id event/batch deterministik; metadata DB byte-identik |
| Audit log | aksi sama + clock sama | baris JSONL byte-identik (timestamp dari clock yang diinjeksi, bukan waktu dinding) |
| ZDR | event terkirim | spool 0 file; tidak ada konten di DB/audit/log |

## Aturan implementasi yang diperlukan

### Build
- Hormati `SOURCE_DATE_EPOCH` (default: commit time git, fallback `0`).
- Gzip: tulis header dengan `mtime = SOURCE_DATE_EPOCH` (atau `0`) — `tarfile.open("w:gz")`
  bawaan memakai waktu dinding sehingga dua build berbeda.
- Tar: `tarinfo.mtime = SOURCE_DATE_EPOCH`, `uid=gid=0`, `uname=gname=""`, mode tetap
  (0755 untuk `bin/*` + `.sh`/`.py`, 0644 lainnya), urutan entri diurutkan.
- Zip: `ZipInfo.date_time` tetap (mis. `(1980,1,1,0,0,0)`), `external_attr` tetap
  (0755/0644), kompresi DEFLATED dengan level tetap, urutan entri diurutkan.
- Checksum ditulis dalam urutan tetap; tidak ada timestamp di dalam `.sha256`.

### Run
- ID event/batch tidak boleh memakai `uuid4()`; turunkan secara deterministik
  (mis. `sha256(dedupe_key + payload + urutan)` atau counter ber-seed) sehingga
  anchor HTML, nama spool, baris DB, dan audit konsisten.
- Semua timestamp (audit, render, DB) memakai clock yang diinjeksi (`service.clock`),
  bukan `datetime.now()` / `time.time()` langsung.
- Tidak ada iterasi dict/set tak terurut yang memengaruhi output; tidak ada
  `random` tanpa seed.

## Alat verifikasi

```bash
# build dua kali + run dua kali, laporkan RAW vs NORMALIZED
python3 ops/determinism_test.py --build --run --events 30

# hanya build / hanya run, atau output JSON
python3 ops/determinism_test.py --build --json
python3 ops/determinism_test.py --run --events 100 --json
```

Kriteria lulus: `ok_raw == true` dan `build.ok == true` (exit code 0).

## Status baseline v1.1.0 (30 Des 2026 00:42 UTC) — BELUM deterministik

Temuan `ops/determinism_test.py` pada v1.1.0:

- **Build:** `linux-x86_64.tar.gz` + `.sha256` **DIFF** antar dua build
  (`SOURCE_DATE_EPOCH` tetap) karena header gzip memakai mtime sekarang dan mtime
  member tar mengikuti mtime file; `.zip` kebetulan SAME pada tree yang sama.
- **Run RAW:** beda karena `new_event_id()`/`new_batch_id()` memakai `uuid.uuid4()`.
- **Run NORMALIZED** (ID dinormalisasi): masih beda di `audit.log` karena
  `AuditLog.log()` memakai `datetime.now(timezone.utc)`, bukan clock service.
- ZDR pada run: spool 0 file setelah 30 event terkirim (baik).

Perbaikan sudah diminta ke builder (HOME-10) untuk Fase 4 app deterministik; dokumen
ini akan diperbarui setelah lulus.
