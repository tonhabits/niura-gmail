# Onboarding OAuth Gmail API (untuk owner / self-hoster)

Niura Gmail mengirim email lewat **Gmail API** milik akun Google kamu sendiri (OAuth 2.0,
Desktop client, loopback redirect). Panduan ini langkah demi langkah untuk menyiapkan
kredensial di Google Cloud Console, lalu menyimpan token di mesin Niura.

> **Aturan rahasia:** `client_secret` dan `token.json` hanya boleh berada di
> `~/.capy/niura/` (direktori `0700`, file `0600`). Jangan pernah menempelkan secret di chat,
> email, issue, commit, atau log. `client_id` bukan rahasia; `client_secret` dan refresh
> token adalah rahasia.

## Ringkasan cepat

1. Buat project di Google Cloud Console → aktifkan **Gmail API**.
2. Atur **OAuth consent screen** (External) + tambahkan scope `gmail.send`,
   `gmail.modify`, `userinfo.email`.
3. Buat **OAuth client ID** tipe **Desktop app** → unduh JSON.
4. Letakkan JSON di `~/.capy/niura/client_secret.json` (chmod 600).
5. Jalankan consent helper → buka URL → setujui → kirim balik URL redirect → token
   tersimpan di `~/.capy/niura/token.json` (0600).
6. Verifikasi dengan `status`; daemon memakai token untuk transport Gmail API.

## 1. Project & Gmail API

1. Buka <https://console.cloud.google.com/> dan login dengan akun Gmail owner
   (`opensukini16575@gmail.com`).
2. Project selector di bar atas → **New Project** → nama `niura-gmail` → **Create**,
   lalu pastikan project tersebut aktif.
3. Menu **APIs & Services → Library** → cari **Gmail API** → **Enable**.

## 2. OAuth consent screen

Menu **APIs & Services → OAuth consent screen** (di UI baru: **Google Auth Platform →
Branding / Audience / Data Access**).

1. **User type:** External → **Create**.
2. **App information:**
   - App name: `Niura Gmail`
   - User support email: Gmail owner
   - Developer contact information: Gmail owner
   - **Save and continue**.
3. **Scopes → Add or remove scopes**, tambahkan:
   - `https://www.googleapis.com/auth/gmail.send`
   - `https://www.googleapis.com/auth/gmail.modify`
   - `https://www.googleapis.com/auth/userinfo.email`
   - **Update** → **Save and continue**.
4. **Test users:** tambahkan alamat Gmail owner → **Save and continue**.
5. **Summary** → **Back to dashboard**.
6. **Publishing status:** selama status **Testing**, refresh token kedaluwarsa setelah
   **7 hari** (dan consent harus diulang). Untuk pemakaian pribadi jangka panjang,
   klik **Publish app** (status **In production**). Google akan menampilkan peringatan
   "Google hasn't verified this app" saat consent pertama; itu normal untuk aplikasi
   buatan sendiri — klik **Advanced → Go to Niura Gmail (unsafe)**. Aplikasi tidak
   dipublikasikan ke pengguna lain dan hanya client ID milikmu yang bisa memakainya.

## 3. OAuth client (Desktop app)

1. **APIs & Services → Credentials → Create Credentials → OAuth client ID**.
2. Application type: **Desktop app**; Name: `Niura Gmail Desktop` → **Create**.
3. **Download JSON** (`client_secret_....apps.googleusercontent.com.json`).
   Tidak perlu mendaftarkan redirect URI manual: tipe Desktop otomatis mengizinkan
   loopback `http://127.0.0.1:<port>/` (Niura memakai port `8791`).

## 4. Menaruh JSON di mesin Niura

Pilih salah satu:

- **Lewat lampiran Capy thread** (paling aman untuk mesin remote): lampirkan file JSON
  ke thread `niura-gmail-ops(1)` sebagai attachment. File mendarat di
  `~/.capy/files/<id>/<nama>.json`; ops memindahkannya ke
  `~/.capy/niura/client_secret.json` dengan `chmod 600`.
- **Langsung di mesin** (jika punya akses terminal): salin ke
  `~/.capy/niura/client_secret.json`, lalu `chmod 600 ~/.capy/niura/client_secret.json`
  dan `chmod 700 ~/.capy/niura`.

Jangan menempelkan isi JSON ke chat atau email.

## 5. Consent (token)

Dari checkout repo Niura (di mesin yang sama dengan `~/.capy/niura/`):

```bash
python3 tools/oauth_consent.py auth
```

Perintah ini mencetak URL `https://accounts.google.com/o/oauth2/v2/auth?...`
(dengan PKCE + `access_type=offline&prompt=consent`) dan menyimpan state sementara
di `~/.capy/niura/oauth_pending.json` (0600).

1. Buka URL tersebut di browser, login sebagai Gmail owner, setujui scope.
2. Browser diarahkan ke `http://127.0.0.1:8791/?code=...&state=...`. Karena browser
   berjalan di komputer lain, halaman boleh gagal dimuat — **salin URL lengkap dari
   address bar**.
3. Tukar code menjadi token (di mesin Niura):

```bash
python3 tools/oauth_consent.py exchange --redirect-url '<URL lengkap dari address bar>'
```

Kode otorisasi bersifat sekali pakai dan berumur pendek; tanpa `code_verifier` (hanya
ada di `oauth_pending.json` di mesin Niura) kode itu tidak bisa dipakai orang lain.

Jika script dan browser ada di mesin yang sama, bisa otomatis:

```bash
python3 tools/oauth_consent.py auth --wait
```


## Alternatif: helper interaktif `gmail_oauth.py`

Jika owner lebih suka alur tanya-jawab di terminal (tanpa mengunduh JSON), helper
`~/.capy/bin/gmail_oauth.py` (dipakai `owner-mail.py`) kompatibel dengan Niura:

```bash
~/.capy/bin/gmail_oauth.py auth
```

- Bisa membaca `~/.capy/niura/client_secret.json` (format unduhan Google
  `{"installed": ...}` maupun format datar `{client_id, client_secret}`), atau
  menanyakan Client ID + Client secret secara interaktif.
- Menulis token ke `~/.capy/niura/token.json` (0600) — format sama dengan
  `tools/oauth_consent.py`, dibaca oleh `niura-gmaild` (lewat
  `NIURA_OAUTH_TOKEN=~/.capy/niura/token.json` di unit systemd), `owner-mail.py`,
  dan `owner-mail-flush.py`.
- Alur ini butuh terminal interaktif (prompt Client ID/secret + tempel URL redirect).
  Untuk mesin remote tanpa terminal, gunakan `tools/oauth_consent.py` (langkah 5 di atas).
- Verifikasi: `~/.capy/bin/gmail_oauth.py profile` atau
  `python3 tools/oauth_consent.py status`.

## 6. Verifikasi & perawatan

```bash
python3 tools/oauth_consent.py status
```

Output JSON menampilkan `account_email`, `scopes`, `expiry`, `has_refresh_token: true`,
dan jumlah pesan/thread Gmail — tanpa pernah mencetak token. Token disimpan di
`~/.capy/niura/token.json` (0600, format kompatibel `authorized_user` Google).

- Refresh otomatis dilakukan oleh helper `status` dan oleh daemon saat access token
  kedaluwarsa.
- Untuk mencabut akses: `python3 tools/oauth_consent.py revoke` (memanggil endpoint
  revoke Google lalu menghapus `token.json`).
- Rotasi: hapus `token.json`, jalankan `auth` + `exchange` lagi. `client_secret.json`
  boleh dipertahankan atau diunduh ulang dari Credentials.

## Batas kuota Gmail (jujur)

- Akun Gmail consumer: ±**500 kirim/hari** lewat Gmail API (reset 08:00 UTC / tengah
  malam Pacific).
- Google Workspace: ±**2.000 kirim/hari**.
- Niura tidak menembus batas Google. Throughput event dinaikkan lewat antrean
  berprioritas, batching/digest (banyak kartu dalam satu email), dan pelacakan kuota
  presisi; sisa event menunggu jendela kuota berikutnya atau fallback transport.

## Troubleshooting

| Gejala | Penyebab umum | Solusi |
| --- | --- | --- |
| `access_denied` saat consent | Akun belum ada di Test users (mode Testing) | Tambahkan Gmail owner di Test users atau Publish app |
| `invalid_grant` saat refresh | Token dicabut / kedaluwarsa (7 hari di mode Testing) | Ulangi langkah 5 |
| `redirect_uri_mismatch` | Client bukan tipe Desktop / port diubah | Buat ulang client tipe Desktop; port default 8791 |
| `state mismatch` | URL redirect dari sesi consent lama | Jalankan `auth` ulang lalu `exchange` dengan URL terbaru |
| `403 accessNotConfigured` | Gmail API belum di-enable | APIs & Services → Library → Gmail API → Enable |
