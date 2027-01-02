# Jaminan Zero Data Retention (ZDR) Niura Gmail

Dokumen ini menjelaskan apa yang **dijamin** Niura, apa yang **tidak** bisa dijamin
(karena di luar kendali Niura), dan cara memverifikasinya sendiri.

## Definisi

**Zero Data Retention (ZDR) mandiri** berarti: setelah sebuah email selesai dikirim
(atau gagal permanen/kedaluwarsa), **tidak ada konten email** — subjek, isi HTML, isi
teks, lampiran, alamat penerima selain metadata audit — yang tersisa di disk mesin
tempat Niura berjalan.

Yang **boleh** tersimpan di mesin Niura (metadata audit saja):

- `id` event, `dedupe_key`, `sender` (nama pengirim logis), `kind`, `priority`
- SHA-256 hash konten, ukuran byte
- status (`queued/sent/failed/deferred`), jumlah percobaan, kelas error
- timestamp (`created_at`, `sent_at`, `next_attempt_at`), transport, `message_id`,
  `thread_id` Gmail
- alamat akun Gmail pemilik (untuk profil/transport), bukan isi pesan

## Siklus hidup konten

| Fase | Lokasi konten | Proteksi | Umur |
| --- | --- | --- | --- |
| Masuk (`POST /v1/send`) | memori proses / spool sementara `~/.capy/niura/spool` | dir `0700`, file `0600`, `UMask=0077`, tmpfs bila tersedia | sampai terkirim |
| Antre | metadata di SQLite WAL + file spool sementara | `ProtectSystem=strict`, `ReadWritePaths` hanya `~/.capy/niura` | selama antre |
| Kirim | dibaca dispatcher → Gmail API / fallback | TLS ke Google | beberapa detik |
| Pasca-kirim | **di-shred**: zero-fill (overwrite nol) → `fsync` → `unlink` | — | 0 |
| Gagal permanen / kedaluwarsa | di-shred tanpa dikirim | — | 0 |
| Audit log | metadata saja (`~/.capy/niura/audit.log`) | `0600` | rotasi `NIURA_AUDIT_MAX_BYTES`/`BACKUPS`; backup lama dihapus setelah `NIURA_AUDIT_RETENTION_DAYS` (default 0 = nonaktif) |

### Yang TIDAK disimpan Niura

- Tidak ada arsip email terkirim di disk Niura (Gmail sendiri menyimpan salinan di akun
  Google pemilik — itu memang tujuan pengiriman, di luar kendali Niura).
- Tidak ada konten di log/journal systemd; log hanya status, kode HTTP, kelas error,
  jumlah antrean, dan metrik.
- Tidak ada konten di repo Git, issue, atau PR.
- Tidak ada secret di log; token hanya di `~/.capy/niura/token.json` (`0600`).

### Yang tidak bisa dijamin Niura

- **Sisi Google:** email yang terkirim tersimpan di Gmail/Google sesuai kebijakan akun
  Google pemilik. Niura tidak mengontrol retensi di sana.
- **Backup/snapshot eksternal** yang dibuat pemilik di luar Niura.
- **Swap/core dump OS** bila sistem tidak dikonfigurasi dengan aman; unit systemd
  memakai `MemoryMax`, `PrivateTmp`, dan `UMask=0077` untuk mengurangi jejak. Nonaktifkan
  core dump proses (`ulimit -c 0` / `LimitCore=0`) bila ingin jaminan lebih ketat.
- **Crash mendadak** di tengah pengiriman: file spool milik event `queued`/`deferred`
  sengaja tetap ada (dibutuhkan untuk replay/retry). File yatim dari event yang sudah
  `sent`/`failed` tidak dihapus otomatis bila proses mati tepat sebelum shred; periksa
  dan bersihkan manual: `ls ~/.capy/niura/spool` (file yatim = tidak tercantum di kolom
  `spool_name` event berstatus `queued`/`deferred` di `queue.db`).

## Enkripsi spool at-rest opsional (v1.57.0)

Spool tetap `0600` di direktori `0700`, dan setelah kirim/gagal file di-shred
(zero-fill + fsync + unlink). Untuk mengurangi risiko konten terbaca saat file
spool masih antre di disk (mis. mesin/backup tanpa enkripsi disk), v1.57.0
menambahkan enkripsi at-rest **opsional**:

```bash
niura-gmail spool-key init      # $NIURA_HOME/spool.key: 64 hex, mode 0600, tidak menimpa kunci lama, tidak mencetak isi kunci
# tempel baris NIURA_SPOOL_KEY_FILE=... yang dicetak ke config.env (0600), lalu:
niura-gmail restart --wait
niura-gmail-ctl doctor --brief  # spool_encryption: ok enabled key=spool.key mode=0600
```

Alternatif manual: `openssl rand -hex 32 > ~/.capy/niura/spool.key && chmod 600 ~/.capy/niura/spool.key`
lalu set `NIURA_SPOOL_KEY_FILE=~/.capy/niura/spool.key` di `config.env` atau environment.
Helper `spool-key init [--path FILE] [--json]` memakai `ssl.RAND_bytes(32)` dan
menolak menimpa file yang sudah ada (`error=key_exists`, exit 1). Untuk memeriksa
status kunci + aktivasi tanpa mencetak isi kunci:

```bash
niura-gmail spool-key status          # spool key: ... / daemon: ... / state: enabled|disabled|configured_not_active|invalid
niura-gmail spool-key status --json   # state, file {path,mode,bytes,valid,key_bytes,mode_ok,error}, daemon {reachable,spool_encrypted,...}
```

Exit 0 untuk `disabled`/`enabled`/`configured_not_active`; exit 1 untuk
`invalid` (file hilang/rusak). Kunci yang hilang/rusak tetap dilaporkan dengan
jelas karena `status` memakai `Config.load(validate_spool_key=False)`.

- Format file: magic `NIURAENC1` + nonce 12 byte + ciphertext AES-256-CTR +
  tag HMAC-SHA256 32 byte (**encrypt-then-MAC**); file berekstensi `.enc`.
- Kunci operator: file `0600` berisi 64 hex char atau raw ≥32 byte; kunci
  diturunkan menjadi `enc_key`/`mac_key` terpisah via HMAC-SHA256 domain
  separation. Nonce deterministik dari `context` (event id) + SHA-256 plaintext
  — tidak memakai RNG (sesuai kontrak determinisme).
- Implementasi murni stdlib (AES-256 diuji terhadap vektor FIPS-197
  `8ea2b7ca516745bfeafc49904b496089`); tanpa dependensi pip/openssl saat runtime.
- Kompatibel mundur: file plaintext `.json` lama tetap bisa dibaca saat
  enkripsi diaktifkan; file baru ditulis `.enc`. Jika `NIURA_SPOOL_KEY_FILE`
  diisi tetapi file tidak ada/terlalu pendek, config gagal validasi dengan
  pesan jelas.
- Tamper/corruption terdeteksi HMAC → event ditandai `failed` dengan
  `last_error=spool_decrypt_failed` dan file spool di-shred (tidak ada konten
  tersisa). `GET /metrics` mengekspos `niura_spool_encrypted 0|1`; `doctor`
  memeriksa mode kunci (`0600`).
- Shred tetap sama: zero-fill + fsync + unlink. Enkripsi ini melindungi file
  spool yang masih ada di disk; tidak menggantikan enkripsi disk/LUKS untuk
  jaminan forensik media fisik. Rotasi kunci manual: ganti file kunci sebelum
  event baru (event yang masih antre dengan kunci lama harus di-flush dulu;
  belum ada multi-key envelope).
- Bukti dari arsip rilis (v1.61.0): `ops/release_smoke.py` menjalankan
  `linux_encrypted_spool_e2e` pada daemon hasil ekstraksi dengan
  `NIURA_SPOOL_KEY_FILE` — memverifikasi file `.enc` + magic `NIURAENC1`,
  ciphertext tanpa marker plaintext, `spool_encrypted=true` di `/v1/status` +
  `/v1/info`, `encrypted=true` di `/v1/spool`, `doctor` `spool_encryption` ok
  enabled, lalu restart transport `mock` → terkirim, spool kosong, audit bersih.
  `ops/resilience_test.py` skenario E menambah bukti tamper → `failed`
  `spool_decrypt_failed` + shred dengan sisa antrean tetap terkirim.
- Bukti beban terenkripsi (v1.66.0): `ops/load_test.py --spool-key` (300 event,
  burst 50) → `encryption.pass=true`, `zdr.pass=true`, `spool_encrypted=true`,
  300 sent / 0 failed / 0 deferred, spool 0, marker bersih di audit/DB/log;
  biaya CPU AES pure-Python dicatat di `docs/LOAD_TEST.md`. v1.67.0
  mengoptimalkan AES-256-CTR (T-table + cache key schedule) tanpa mengubah
  format `NIURAENC1` — ciphertext byte-identik, encrypt/decrypt ~3,5–4,1× lebih
  cepat (micro 600 B: 20,97→5,94 ms / 24,90→6,01 ms; burst 50 wall 5,09→3,00 dtk).
- Bukti tamper dari arsip rilis (v1.64.0): `ops/release_smoke.py`
  `linux_encrypted_spool_tamper_e2e` — 2 event terenkripsi, 1 file `.enc`
  di-tamper 1 byte, restart transport `mock` → tepat 1 event `failed`
  `spool_decrypt_failed` + file di-shred, 1 event terkirim, spool kosong,
  `spool_encrypted=true`, audit bebas marker, SIGTERM rc 0 tanpa traceback.

## Cara verifikasi (audit mandiri)

1. **Sebelum kirim:** catat daftar file di `~/.capy/niura/spool` dan isi direktori data.
2. **Kirim satu event uji** dengan penanda unik (mis. `ZDR-PROBE-<acak>`).
3. **Setelah `sent`:**
   - `ls -la ~/.capy/niura/spool` → kosong (atau tidak ada file untuk event tersebut).
   - `grep -R "ZDR-PROBE" ~/.capy/niura/ ~/.capy/autoloop/niura-*` → tidak ada hasil.
   - `sqlite3 ~/.capy/niura/queue.db "select id,status,payload_sha256 from events"` →
     hanya hash/ukuran/status, bukan konten.
   - `journalctl --user -u niura-gmaild --since ... | grep ZDR-PROBE` → tidak ada hasil.
4. **Permission:** `stat -c '%a %n' ~/.capy/niura ~/.capy/niura/*` → dir `700`, file
   rahasia `600`.
5. **Secret scan:** `git grep -nE 'GOCSPX-|ya29\.|refresh_token|client_secret'` di repo
   → hanya contoh/placeholder di docs, tidak ada nilai nyata.

Skrip audit otomatis disediakan di `ops/audit-zdr.sh` (lihat laporan audit di
`docs/audit-zdr.md` setelah dijalankan di instabox).

## Batasan kejujuran

- ZDR di sini adalah jaminan **implementasi dan operasional Niura**, bukan sertifikasi
  pihak ketiga.
- Jika disk tidak dienkripsi di level OS, shred file menurunkan peluang pemulihan konten
  tetapi bukan jaminan forensik mutlak pada media fisik (SSD wear-leveling). Gunakan
  enkripsi disk/LUKS bila membutuhkan jaminan fisik.
