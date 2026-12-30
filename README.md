# Niura Gmail

**Gateway perutean email Gmail-native buatan sendiri** — antrean berprioritas, kuota
diatur sendiri, batching/digest untuk traffic tinggi, ringan (Python stdlib + SQLite),
dan **jaminan Zero Data Retention (ZDR) mandiri**: konten email tidak disimpan setelah
terkirim.

Repo ini publik di bawah lisensi [Apache-2.0](LICENSE) dan terbuka untuk kontribusi
komunitas.

> **Status:** v1.0.0 sedang dibangun (mulai 30 Des 2026). Lihat
> [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) untuk rancangan lengkap; bagian Quick
> Start akan diperbarui saat kode v1.0.0 mendarat di `main`.

## Kenapa Niura

Relay email pihak ketiga dan Google Apps Script punya kuota kecil (Apps Script mail
quota ~100/hari untuk akun consumer) dan menyimpan data di pihak lain. Niura berjalan di
mesinmu sendiri, memakai **Gmail API akunmu** sebagai transport utama, dan mengatur
antrean + kuota sendiri:

- **Antrean SQLite WAL** dengan lane prioritas (`request` > `daily` > `summary`),
  idempotensi `dedupe_key`, status jelas, retry/backoff, replay.
- **Quota governor** — melacak pemakaian per hari kuota (reset 08:00 UTC), batas aman
  untuk akun consumer/Workspace, menunda atau menggabungkan event saat kuota menipis.
- **Batching / digest** — banyak kartu event digabung dalam satu email dengan anchor
  per kartu, sehingga jumlah *event* per hari bisa jauh melampaui jumlah *email* per
  hari.
- **Transport ganda** — Gmail API OAuth (utama, threading + label native Gmail) dengan
  fallback web app Apps Script yang sudah ada.
- **Inbound poller** — membaca balasan owner (`Pilihan: N` / `Isi sendiri: ...`) dari
  thread Gmail dan meneruskannya ke router/thread asal.
- **ZDR mandiri** — konten hanya hidup di spool sementara `0600` sampai terkirim lalu
  di-shred; yang tersimpan hanya metadata audit (hash, ukuran, status, waktu).
- **Ringan** — tanpa dependensi berat; cocok untuk mesin kecil, systemd user service.

## Batas yang jujur

- Email hanya bisa masuk ke Gmail lewat server Google (Gmail API/SMTP). Niura memakai
  **Gmail API** (HTTPS 443).
- Batas keras Google: ±**500 kirim/hari** untuk akun Gmail consumer, ±**2.000/hari**
  untuk Google Workspace (reset 08:00 UTC). Niura **tidak** menembus batas ini — Niura
  memaksimalkan jumlah *event* per *email* lewat digest dan memakai kuota dengan disiplin.
- "ZDR" berarti Niura tidak menyimpan konten; salinan email di akun Gmail/Google milikmu
  tetap ada sesuai kebijakan Google (memang itu tujuan pengiriman). Lihat
  [docs/ZDR.md](docs/ZDR.md) untuk definisi dan batasnya.

## Arsitektur singkat

```
Klien ──POST /v1/send──▶ niura-gmaild (127.0.0.1:8790)
                           ├─ Antrean SQLite WAL (lane prioritas, dedupe)
                           ├─ Quota governor (reset 08:00 UTC)
                           ├─ Dispatcher (batching/digest, retry/backoff)
                           │    ├─ Transport A: Gmail API OAuth
                           │    └─ Transport B: Apps Script fallback
                           └─ Inbound poller → webhook router
Spool konten 0600 ──shred setelah kirim──▶ hanya metadata audit tersisa
```

Detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
ZDR: [docs/ZDR.md](docs/ZDR.md) · OAuth: [docs/oauth-setup.md](docs/oauth-setup.md).

## Quick start (v1.0.0)

Prasyarat: Linux/macOS dengan Python 3.11+ (stdlib saja, tanpa `pip install`).

```bash
git clone https://github.com/tonhabits/niura-gmail.git
cd niura-gmail

# 1. Jalankan daemon (default 127.0.0.1:8790)
python3 -m niura_gmaild
# atau CLI yang disediakan: ./niura-gmaild

# 2. Cek kesehatan
curl -s http://127.0.0.1:8790/healthz

# 3. Enqueue event
niura-gmail-ctl enqueue --sender "agent" --kind summary --title "Halo" --text "Isi"
# atau via HTTP:
curl -s -X POST http://127.0.0.1:8790/v1/send \
  -H 'Content-Type: application/json' \
  -d '{"sender":"agent","kind":"summary","title":"Halo","text":"Isi","dedupe_key":"demo-1"}'
```

Kredensial Gmail API (opsional; fallback Apps Script tetap jalan tanpa OAuth):
ikuti [docs/oauth-setup.md](docs/oauth-setup.md), lalu jalankan `status` untuk verifikasi.

Deploy systemd di Linux: `ops/deploy.sh` memasang `niura-gmaild.service`,
`niura-healthcheck.service` + `.timer` (probe `/healthz` tiap menit + watchdog restart),
dan mencatat uptime/downtime ke `~/.capy/autoloop/niura-uptime.json`.

## Kontribusi

Kontribusi komunitas sangat diterima — bug report, fitur, dokumentasi, terjemahan.
Baca [CONTRIBUTING.md](CONTRIBUTING.md) dan [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
Untuk kerentanan keamanan, ikuti [SECURITY.md](SECURITY.md) (jangan buka issue publik).

## Lisensi

[Apache License 2.0](LICENSE) — bebas dipakai, dimodifikasi, dan didistribusikan dengan
tetap menyertakan lisensi dan NOTICE bila ada.
