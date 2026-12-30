# Arsitektur Niura Gmail

Niura Gmail adalah gateway perutean email **Gmail-native** yang berjalan lokal
(`127.0.0.1:8790`), dibangun dengan **Python stdlib + SQLite** tanpa dependensi berat.
Tujuan: menggantikan relay pihak ketiga dan kuota Apps Script yang kecil dengan antrean
berprioritas, batching/digest, pelacakan kuota presisi, dan jaminan **Zero Data Retention
(ZDR)** mandiri.

## Prinsip desain

1. **Gmail-native** — pengiriman lewat Gmail API (`users.messages.send`), threading native
   (`threadId`), label native (`users.messages.modify`), balasan owner dibaca dari thread
   Gmail yang sama.
2. **Ringan** — Python 3 stdlib + SQLite WAL; satu proses, memori kecil (target < 100 MB),
   cocok untuk mesin kecil/instabox.
3. **Tidak kehilangan event** — setiap event punya `dedupe_key` (idempoten), status
   eksplisit (`queued/sent/failed/deferred`), retry/backoff, dan replay.
4. **ZDR mandiri** — konten email tidak pernah disimpan permanen; hanya metadata yang
   tersimpan di audit log (hash, ukuran, status, waktu).
5. **Jujur soal batas Google** — tidak ada cara legal menembus ±500 kirim/hari (akun
   consumer) atau 2.000/hari (Workspace). Niura memaksimalkan *event* per *email* lewat
   digest dan memakai jendela kuota dengan disiplin.

## Komponen

```
┌─────────────────────────────────────────────────────────────────────┐
│  Klien (thread agent, CLI, webhook, script)                         │
│    POST /v1/send  {sender, kind, title, html, text, options,        │
│                    priority, dedupe_key}                            │
└──────────────────────────────┬──────────────────────────────────────┘
                               ▼
┌─────────────────────────────────────────────────────────────────────┐
│  niura-gmaild  (HTTP 127.0.0.1:8790, Python stdlib)                 │
│                                                                     │
│  ┌─────────────┐   ┌────────────────┐   ┌────────────────────────┐  │
│  │ API server  │──▶│ Queue (SQLite) │◀──│ Quota governor         │  │
│  │ /v1/send    │   │ WAL, lanes:    │   │ - hari kuota reset     │  │
│  │ /v1/status  │   │ request >      │   │   08:00 UTC            │  │
│  │ /healthz    │   │ daily > summary│   │ - safe cap 480/hari    │  │
│  │ /metrics    │   │ dedupe_key     │   │ - hitung sukses/gagal  │  │
│  └─────────────┘   └───────┬────────┘   └───────────┬────────────┘  │
│                            │                        │               │
│                    ┌───────▼────────┐               │               │
│                    │ Dispatcher     │◀──────────────┘               │
│                    │ - batch/digest │                               │
│                    │ - prioritas    │                               │
│                    │ - retry/backoff│                               │
│                    └───┬────────┬───┘                               │
│                        │        │                                   │
│            ┌───────────▼──┐  ┌──▼────────────────┐                  │
│            │ Transport A  │  │ Transport B       │                  │
│            │ Gmail API    │  │ Apps Script       │                  │
│            │ (OAuth)      │  │ fallback          │                  │
│            └──────┬───────┘  └──────┬────────────┘                  │
│                   │                 │                               │
│            ┌──────▼─────────────────▼──────┐                        │
│            │ Spool konten sementara        │                        │
│            │ (~/.capy/niura/spool, 0600,   │                        │
│            │  tmpfs/terenkripsi, di-shred  │                        │
│            │  setelah terkirim)            │                        │
│            └───────────────────────────────┘                        │
│                                                                     │
│  ┌──────────────────┐   ┌──────────────────────────────────────┐    │
│  │ Inbound poller   │──▶│ Webhook router (balasan owner →      │    │
│  │ (Gmail API       │   │ "Pilihan: N" / "Isi sendiri: ..."    │    │
│  │  label/thread)   │   │ → thread asal)                       │    │
│  └──────────────────┘   └──────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────┘
```

### `niura-gmaild` (daemon + HTTP API)

- `POST /v1/send` — enqueue event. Validasi field, hitung hash konten, simpan metadata
  antrean; konten hanya hidup di spool sementara sampai terkirim.
- `GET /v1/status` — ringkasan antrean per lane/status, kuota hari ini, transport aktif.
- `GET /healthz` — JSON ringan untuk healthcheck systemd (`status`, `uptime`,
  `queue`, `quota_remaining`, `transport`).
- `GET /metrics` — metrik Prometheus-style (counter event, kirim, gagal, retry, digest).

### Antrean SQLite WAL

- Tabel `events`: `id`, `dedupe_key` (unik), `sender`, `kind`, `priority`, `title_hash`,
  `payload_ref` (menunjuk spool sementara), `status`, `attempts`, `next_attempt_at`,
  `created_at`, `sent_at`, `error_class`, `transport`, `message_id`, `thread_id`.
- Lane prioritas: `request` > `daily` (laporan harian) > `summary`.
- `dedupe_key` mencegah duplikasi saat klien retry.
- Status: `queued` → `sending` → `sent` | `failed` | `deferred` (menunggu kuota/jendela
  berikutnya).

### Quota governor

- Hari kuota dihitung dengan reset **08:00 UTC** (tengah malam Pacific).
- Batas aman default **480/hari** untuk Gmail API consumer (ruang 20 untuk balasan
  manual/error), dapat dikonfigurasi untuk Workspace (hingga 2.000).
- Menghitung pemakaian dari hasil kirim nyata (sukses + gagal yang mungkin terhitung),
  bukan sekadar perkiraan.
- Saat sisa kuota menipis: event `summary` ditunda/di-digest; `request` tetap diprioritaskan.

### Batching / digest

Saat antrean padat atau kuota menipis, beberapa kartu digabung dalam **satu email digest**
dengan anchor per kartu (`#event-<id>`), sehingga jumlah *event* per hari dapat jauh
melampaui jumlah *email* per hari. Setiap kartu mempertahankan format HTML kartu
(pilihan + tombol balas) sehingga alur balasan owner tetap bekerja.

### Transport

- **A (utama): Gmail API OAuth** — `users.messages.send` dengan `threadId` untuk threading
  native; label `Niura/Request`, `Niura/Summary`, `Niura/Daily` via `users.messages.modify`.
  Token di `~/.capy/niura/token.json` (0600), refresh otomatis.
- **B (fallback): Apps Script web app** — dipakai saat OAuth belum siap atau Gmail API
  gagal; kompatibel dengan alur `owner-mail.py` yang sudah ada.

### Inbound poller

Polling Gmail API untuk balasan owner (label/thread Niura) → parse `Pilihan: N` dan
`Isi sendiri: ...` → POST ke webhook router → thread asal. Berjalan via systemd timer
(`niura-gmail-poll.timer`).

### CLI `niura-gmail-ctl`

`enqueue`, `status`, `flush`, `quota`, `replay`, `doctor` — untuk operator dan skrip.

## Siklus hidup konten (ZDR)

1. **Masuk:** payload `html`/`text` dari `POST /v1/send` ditulis ke spool sementara
   (`~/.capy/niura/spool`, file 0600) — atau hanya di memori bila muat.
2. **Antre:** SQLite hanya menyimpan metadata (hash SHA-256 konten, ukuran, lane,
   status, waktu) + referensi ke spool. Tidak ada isi email di DB.
3. **Kirim:** dispatcher membaca spool, mengirim via Gmail API/fallback.
4. **Shred:** setelah terkirim (atau gagal permanen), file spool dihapus dengan
   zero-fill + `fsync` + `unlink`; metadata audit diperbarui (`sent_at`, hash). Tidak ada
   salinan konten tersisa di disk Niura.
5. **Audit log:** hanya metadata (id, hash, ukuran, status, waktu, transport, error class).

Detail dan cara verifikasi: [docs/ZDR.md](ZDR.md).

## Keamanan

- Bind hanya ke `127.0.0.1:8790` (tidak diekspos ke jaringan).
- systemd hardening: `NoNewPrivileges=yes`, `ProtectSystem=strict`, `PrivateTmp=yes`,
  `MemoryMax=256M`, `UMask=0077`, `ReadWritePaths=~/.capy/niura`.
- Kredensial hanya di `~/.capy/niura/` (`0700`), file `0600`.
- HTML email di-escape; tidak ada eksekusi template dari input pengguna.
- Secret tidak pernah ditulis ke log/journal; error hanya memuat kelas error dan kode HTTP.

## Operasional di instabox

| Unit systemd user | Fungsi |
| --- | --- |
| `niura-gmaild.service` | daemon, `Restart=always`, `RestartSec=2`, `NoNewPrivileges=yes`, `MemoryMax=256M` |
| `niura-healthcheck.timer` (`*:*:00`) | probe `GET /healthz` tiap menit, catat uptime/downtime ke `~/.capy/autoloop/niura-uptime.json` + log, watchdog restart setelah 2 kegagalan berturut-turut |
| `niura-gmail-poll.timer` | poller balasan owner (menyusul saat transport Gmail API aktif) |
| `niura-healthcheck.timer` + `ops/uptime-daily.py` | rekap uptime per hari UTC (probe ok/down/pending, downtime, watchdog, quota, transport) dari log probe |

### Inbound router webhook

`NIURA_ROUTER_WEBHOOK` dibaca dari environment, `~/.capy/niura/config.env`, atau
`~/.capy/niura/router.env` (0600, dibaca unit lewat `EnvironmentFile=-.../router.env`
dan wrapper launcher). URL webhook adalah kredensial — jangan pernah ditulis ke repo,
issue, atau log. Poller inbound hanya aktif bila token Gmail API ada **dan** webhook
terisi; tanpa keduanya poller tidak berjalan dan tidak ada error.

Deploy/update: `ops/deploy.sh` (clone/sync ke `~/.capy/niura/app`, pasang unit, restart).
