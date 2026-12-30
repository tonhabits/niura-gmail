# Contributing to Niura Gmail

Terima kasih sudah tertarik! Niura Gmail adalah proyek publik Apache-2.0; semua
kontribusi — kode, dokumentasi, terjemahan, laporan bug — sangat dihargai.

## Aturan dasar

- Ikuti [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- Untuk kerentanan keamanan, **jangan** buka issue publik; ikuti [SECURITY.md](SECURITY.md).
- Jangan pernah menempelkan secret (token OAuth, `client_secret`, isi email pribadi) di
  issue, PR, commit, log, atau screenshot.
- Untuk perubahan besar (fitur baru, perubahan skema API/DB), buka issue diskusi dulu
  agar arahnya selaras.

## Lingkungan pengembangan

- **Python 3.11+**, hanya **stdlib** (SQLite `sqlite3`, `http.server`, `urllib`, dll.).
  Proyek ini sengaja tanpa dependensi berat; PR yang menambah dependensi runtime perlu
  alasan kuat dan persetujuan maintainer.
- Tanpa Node/Rust/toolchain berat. Cukup clone dan jalankan.

```bash
git clone https://github.com/tonhabits/niura-gmail.git
cd niura-gmail

# Tes (unittest stdlib)
python3 -m unittest discover -s tests -v

# Jalankan daemon lokal
python3 -m niura_gmaild --listen 127.0.0.1:8790
```

## Alur kontribusi

1. **Fork** repo dan buat branch deskriptif: `feat/batching-digest`,
   `fix/quota-reset-tz`, `docs/oauth-notes`.
2. Tulis perubahan sekecil mungkin yang koheren; jangan campur refactor besar dengan
   fitur.
3. **Tambahkan tes** untuk perubahan perilaku (unit test stdlib di `tests/`).
4. Pastikan semua tes lulus dan tidak ada tes lama yang dilemahkan/dihapus.
5. Update dokumentasi bila perilaku/konfigurasi/API berubah (`README.md`, `docs/`,
   `CHANGELOG.md`).
6. Commit dengan pesan jelas (imperatif, mis. `add digest batching for summary lane`).
7. Buka Pull Request ke `main` dengan deskripsi: apa yang berubah, kenapa, cara
   verifikasi, dan risiko/kompatibilitas.

## Gaya kode

- Python: PEP 8, 4 spasi, nama modul `snake_case`, tanpa komentar berlebihan; komentar
  hanya untuk alasan/non-obvious.
- Log: jangan pernah mencatat isi email, token, `client_secret`, atau header sensitif.
  Gunakan kelas error + kode HTTP + hash.
- File sementara/konten: selalu `0600` di direktori `0700`; shred setelah dipakai.
- Error handling eksplisit; jangan `except: pass` tanpa alasan.
- Tes tidak boleh bergantung pada jaringan/Google API nyata (gunakan fake/mock server
  lokal dan `NIURA_HOME` sementara).

## Pedoman review

- Satu PR fokus; maintainer akan meninjau dalam beberapa hari (best effort).
- Perubahan yang menyentuh kuota/transport/ZDR wajib menyertakan tes dan catatan di PR.
- Jangan force-push ke branch PR orang lain; jangan menandai komentar review resolved
  tanpa perbaikan/alasan jelas.

## Melaporkan bug

Gunakan template **Bug report** di tab Issues. Sertakan:

- versi/commit Niura, OS, Python version;
- langkah reproduksi minimal (tanpa secret!);
- output `GET /healthz` dan `niura-gmail-ctl doctor` bila relevan (redaksi token);
- perilaku yang diharapkan vs terjadi.

## Lisensi kontribusi

Dengan berkontribusi, kamu setuju kontribusimu dilisensikan di bawah Apache-2.0 dan
bahwa kamu berhak mengirimkannya.
