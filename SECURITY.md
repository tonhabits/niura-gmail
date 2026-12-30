# Security Policy

## Versi yang didukung

| Versi | Didukung |
| --- | --- |
| 1.3.x (current, rilis terbaru v1.3.3) | Ya |
| 1.2.x | Tidak — disarankan upgrade ke 1.3.x (perbaikan poller inbound + orphan spool cleanup) |
| < 1.2 | Tidak |

Versi yang berjalan bisa dicek dengan `niura-gmaild --version` atau `GET /healthz`; daftar rilis ada di halaman Releases repo ini.

## Melaporkan kerentanan

**Jangan buka issue GitHub publik untuk kerentanan keamanan.**

Laporkan secara privat lewat:

1. **GitHub Security Advisories** — buka tab *Security → Report a vulnerability* di
   <https://github.com/tonhabits/niura-gmail/security/advisories/new> (paling disarankan;
   terenkripsi dan hanya terlihat maintainer).
2. Jika tidak bisa, hubungi maintainer lewat pesan langsung GitHub (jangan sertakan detail
   eksploit di issue publik).

Sertakan:

- deskripsi kerentanan dan dampaknya;
- langkah reproduksi atau proof-of-concept minimal (tanpa data pribadi/token nyata);
- versi/commit yang terdampak dan komponen (`niura-gmaild`, CLI, transport, poller,
  ops scripts);
- saran perbaikan bila ada.

Kami akan mengonfirmasi penerimaan secepatnya (best effort), bekerja sama secara privat
sampai perbaikan dirilis, dan memberi kredit bila diinginkan.

## Ruang lingkup

Dalam cakupan:

- `niura-gmaild` HTTP API (`127.0.0.1:8790`) — validasi input, injeksi HTML, path
  traversal pada spool, SSRF, DoS lokal;
- penanganan kredensial OAuth (`~/.capy/niura/`), refresh token, kebocoran secret ke
  log/error;
- jaminan ZDR: konten email tersisa di disk/log setelah terkirim/gagal permanen;
- antrean SQLite: duplikasi/skrip injeksi, dedupe bypass, replay;
- systemd unit/ops scripts: privilege, permission file, isolasi filesystem.

Di luar cakupan:

- kerentanan di layanan Google/Gmail API itu sendiri;
- penyalahgunaan akses fisik/root pada mesin tempat Niura berjalan;
- social engineering;
- isi email yang disengaja dikirim oleh pengguna ke alamat lain.

## Praktik keamanan proyek

- Daemon hanya bind ke loopback (`127.0.0.1`), tidak ada endpoint admin tanpa autentikasi
  yang diekspos ke jaringan.
- Kredensial hanya di `~/.capy/niura/` (`0700`), file `0600`; tidak pernah ditulis ke
  repo, issue, log, atau output error.
- systemd hardening: `NoNewPrivileges=yes`, `ProtectSystem=strict`, `PrivateTmp=yes`,
  `MemoryMax`, `UMask=0077`, `ReadWritePaths` terbatas.
- Konten email di-shred setelah terkirim; audit log hanya metadata (hash, ukuran, status,
  waktu).

## Versi yang sudah diperbaiki

Lihat `CHANGELOG.md` dan riwayat GitHub Security Advisories.
