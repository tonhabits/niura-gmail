#!/usr/bin/env python3
"""OAuth 2.0 consent helper for Niura Gmail (stdlib only).

Desktop OAuth client, loopback redirect. Two modes so it works on a headless
device where the owner's browser runs on another computer:

  # 1) Start consent: prints the Google URL and saves a pending state.
  python3 tools/oauth_consent.py auth --client-secret ~/.capy/niura/client_secret.json

  # Owner opens the URL, approves, copies the redirected URL from the address
  # bar (http://127.0.0.1:8791/?code=...&state=...) even if the page fails to
  # load, and sends it back. Then:

  # 2) Exchange the code for tokens (writes ~/.capy/niura/token.json, 0600).
  python3 tools/oauth_consent.py exchange --redirect-url 'http://127.0.0.1:8791/?code=...&state=...'

  # Local mode (browser and script on the same machine): starts the loopback
  # listener and waits for the redirect:
  python3 tools/oauth_consent.py auth --wait

  # Verify token / refresh / Gmail profile (never prints secrets):
  python3 tools/oauth_consent.py status

Credentials live only in ~/.capy/niura/ (dir 0700, files 0600). Never paste
secrets into chat, issues, or logs.
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timezone

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/userinfo.email",
]
HOME = os.path.expanduser(os.environ.get("NIURA_HOME", "~/.capy/niura"))
CLIENT_SECRET = os.path.join(HOME, "client_secret.json")
TOKEN_PATH = os.path.join(HOME, "token.json")
PENDING_PATH = os.path.join(HOME, "oauth_pending.json")
DEFAULT_PORT = 8791


def die(msg, code=1):
    print("ERROR: %s" % msg, file=sys.stderr)
    sys.exit(code)


def ensure_home():
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    try:
        os.chmod(HOME, 0o700)
    except OSError:
        pass


def write_secret(path, data):
    ensure_home()
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def read_json(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        die("%s tidak ditemukan: %s" % (what, path))
    except Exception as e:
        die("%s tidak bisa dibaca (%s): %s" % (what, path, e))


def load_client(path):
    data = read_json(path, "client_secret")
    block = data.get("installed") or data.get("web") or data
    cid = block.get("client_id")
    csec = block.get("client_secret")
    if not cid or not csec:
        die("client_secret JSON tidak memuat client_id/client_secret (pakai OAuth client tipe Desktop app)")
    return cid, csec


def pkce_pair():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def http_json(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"raw": body[:300]}
        return e.code, parsed


def cmd_auth(args):
    if not args.client_secret:
        args.client_secret = CLIENT_SECRET
    cid, _ = load_client(args.client_secret)
    redirect_uri = "http://127.0.0.1:%d/" % args.port
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    url = AUTH_URL + "?" + urllib.parse.urlencode(params)
    write_secret(PENDING_PATH, {
        "state": state,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "client_secret_path": os.path.abspath(args.client_secret),
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    print("Buka URL ini di browser (login sebagai Gmail owner, setujui akses):\n")
    print(url)
    print("\nSetelah consent, browser diarahkan ke %s?code=...&state=..." % redirect_uri)
    print("Halaman boleh gagal dibuka (localhost mesin lain) — salin URL lengkap dari address bar,")
    print("lalu jalankan: python3 tools/oauth_consent.py exchange --redirect-url '<URL>'")
    if not args.wait:
        return 0

    captured = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            captured.update({k: v[0] for k, v in q.items()})
            body = b"<html><body><h2>Niura Gmail OAuth selesai.</h2><p>Kembali ke terminal.</p></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", args.port), Handler)
    srv.timeout = 1
    try:
        webbrowser.open(url)
    except Exception:
        pass
    print("\nMenunggu redirect di %s (Ctrl+C untuk batal)..." % redirect_uri, flush=True)
    deadline = time.time() + 600
    while time.time() < deadline and "code" not in captured and "error" not in captured:
        srv.handle_request()
    srv.server_close()
    if "error" in captured:
        die("consent ditolak: %s" % captured.get("error"))
    if "code" not in captured:
        die("timeout menunggu redirect")
    if captured.get("state") != state:
        die("state mismatch")
    return exchange_code(captured["code"], args.client_secret)


def parse_redirect(value):
    raw = value.strip()
    if raw.startswith("http"):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query)
        return {k: v[0] for k, v in q.items()}
    if "code=" in raw:
        q = urllib.parse.parse_qs(raw.split("?", 1)[-1])
        return {k: v[0] for k, v in q.items()}
    return {"code": raw}


def exchange_code(code, client_secret_path):
    pending = read_json(PENDING_PATH, "oauth_pending")
    if client_secret_path is None:
        client_secret_path = pending.get("client_secret_path") or CLIENT_SECRET
    cid, csec = load_client(client_secret_path)
    form = {
        "client_id": cid,
        "client_secret": csec,
        "code": code,
        "code_verifier": pending.get("code_verifier", ""),
        "grant_type": "authorization_code",
        "redirect_uri": pending.get("redirect_uri", "http://127.0.0.1:%d/" % DEFAULT_PORT),
    }
    status, data = http_json(
        TOKEN_URL,
        data=urllib.parse.urlencode(form).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if status != 200 or "refresh_token" not in data:
        # Do not echo client_secret; Google error bodies are safe to show.
        die("token exchange gagal (HTTP %s): %s" % (status, data.get("error_description") or data.get("error") or data))
    expiry = datetime.now(timezone.utc).timestamp() + int(data.get("expires_in", 3600))
    token = {
        "token": data["access_token"],
        "refresh_token": data["refresh_token"],
        "token_uri": TOKEN_URL,
        "client_id": cid,
        "client_secret": csec,
        "scopes": data.get("scope", " ".join(SCOPES)).split(),
        "expiry": datetime.fromtimestamp(expiry, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    email = fetch_email(data["access_token"])
    if email:
        token["account_email"] = email
    write_secret(TOKEN_PATH, token)
    try:
        os.unlink(PENDING_PATH)
    except OSError:
        pass
    print("OK: token tersimpan di %s (0600)%s" % (TOKEN_PATH, (" untuk " + email) if email else ""))
    print("Scopes: %s" % " ".join(token["scopes"]))
    return 0


def fetch_email(access_token):
    status, data = http_json(USERINFO_URL, headers={"Authorization": "Bearer " + access_token})
    if status == 200:
        return data.get("email", "")
    return ""


def refresh(token):
    if not token.get("refresh_token"):
        die("token.json tidak punya refresh_token; jalankan auth ulang")
    form = {
        "client_id": token.get("client_id", ""),
        "client_secret": token.get("client_secret", ""),
        "refresh_token": token["refresh_token"],
        "grant_type": "refresh_token",
    }
    status, data = http_json(
        TOKEN_URL,
        data=urllib.parse.urlencode(form).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if status != 200 or "access_token" not in data:
        die("refresh gagal (HTTP %s): %s" % (status, data.get("error_description") or data.get("error") or data))
    token["token"] = data["access_token"]
    token["expiry"] = datetime.fromtimestamp(
        datetime.now(timezone.utc).timestamp() + int(data.get("expires_in", 3600)), timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    if data.get("refresh_token"):
        token["refresh_token"] = data["refresh_token"]
    write_secret(TOKEN_PATH, token)
    return token


def cmd_exchange(args):
    parsed = parse_redirect(args.redirect_url)
    if "error" in parsed:
        die("consent ditolak: %s" % parsed["error"])
    if "code" not in parsed:
        die("redirect URL tidak memuat parameter code")
    pending = read_json(PENDING_PATH, "oauth_pending")
    if parsed.get("state") and parsed["state"] != pending.get("state"):
        die("state mismatch — URL bukan dari consent terakhir")
    return exchange_code(parsed["code"], args.client_secret)


def cmd_status(args):
    token = read_json(TOKEN_PATH, "token")
    exp = token.get("expiry")
    need_refresh = True
    if exp:
        try:
            need_refresh = datetime.strptime(exp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp() < time.time() + 120
        except Exception:
            pass
    if need_refresh:
        token = refresh(token)
    status, prof = http_json(PROFILE_URL, headers={"Authorization": "Bearer " + token["token"]})
    if status != 200:
        die("Gmail profile gagal (HTTP %s): %s" % (status, prof.get("error", {}).get("message", prof)))
    email = token.get("account_email") or fetch_email(token["token"]) or prof.get("emailAddress", "")
    if email and token.get("account_email") != email:
        token["account_email"] = email
        write_secret(TOKEN_PATH, token)
    print(json.dumps({
        "ok": True,
        "account_email": email,
        "scopes": token.get("scopes", []),
        "expiry": token.get("expiry"),
        "has_refresh_token": bool(token.get("refresh_token")),
        "gmail_messages_total": prof.get("messagesTotal"),
        "gmail_threads_total": prof.get("threadsTotal"),
        "token_file_mode": oct(os.stat(TOKEN_PATH).st_mode & 0o777),
    }, indent=2))
    return 0


def cmd_revoke(args):
    token = read_json(TOKEN_PATH, "token")
    if token.get("refresh_token"):
        url = "https://oauth2.googleapis.com/revoke?token=" + urllib.parse.quote(token["refresh_token"])
        status, _ = http_json(url, data=b"", headers={"Content-Type": "application/x-www-form-urlencoded"})
        print("revoke HTTP %s" % status)
    for p in (TOKEN_PATH,):
        try:
            os.unlink(p)
            print("dihapus: %s" % p)
        except FileNotFoundError:
            pass
    return 0


def main():
    global HOME, CLIENT_SECRET, TOKEN_PATH, PENDING_PATH
    ap = argparse.ArgumentParser(description="Niura Gmail OAuth consent helper")
    ap.add_argument("--home", default=None, help="override NIURA_HOME (default ~/.capy/niura)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("auth", help="cetak URL consent (dan opsional tunggu redirect lokal)")
    a.add_argument("--client-secret", default=None)
    a.add_argument("--port", type=int, default=DEFAULT_PORT)
    a.add_argument("--wait", action="store_true", help="jalankan listener 127.0.0.1:<port> dan tunggu redirect")
    a.set_defaults(func=cmd_auth)

    e = sub.add_parser("exchange", help="tukar redirect URL / code jadi token.json")
    e.add_argument("--redirect-url", required=True)
    e.add_argument("--client-secret", default=None)
    e.set_defaults(func=cmd_exchange)

    s = sub.add_parser("status", help="cek token + Gmail profile")
    s.set_defaults(func=cmd_status)

    r = sub.add_parser("revoke", help="revoke token dan hapus token.json")
    r.set_defaults(func=cmd_revoke)

    args = ap.parse_args()
    if args.home:
        HOME = os.path.abspath(os.path.expanduser(args.home))
        CLIENT_SECRET = os.path.join(HOME, "client_secret.json")
        TOKEN_PATH = os.path.join(HOME, "token.json")
        PENDING_PATH = os.path.join(HOME, "oauth_pending.json")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
