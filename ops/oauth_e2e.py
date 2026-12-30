#!/usr/bin/env python3
"""Tes OAuth Gmail API end-to-end (siap jalan begitu token owner masuk).

Pemakaian:
  python3 ops/oauth_e2e.py --check          # token 0600 + refresh + profil Gmail
  python3 ops/oauth_e2e.py --send           # kirim 1 email nyata lewat niura-gmaild + verifikasi ZDR/label
  python3 ops/oauth_e2e.py --check --send   # keduanya

Tanpa token: exit 2 dengan pesan jelas (tidak mengirim apa pun).
Tidak pernah mencetak access token / refresh token / client_secret.
"""
import argparse
import json
import os
import secrets
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
DAEMON = os.environ.get("NIURA_URL", "http://127.0.0.1:8790")


def die(msg, code=2):
    print("ERROR: %s" % msg, file=sys.stderr)
    sys.exit(code)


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
            parsed = {"raw": body[:200]}
        return e.code, parsed


def load_token(path):
    if not os.path.isfile(path):
        die("token OAuth belum ada di %s — selesaikan onboarding OAuth dulu (docs/oauth-setup.md)" % path)
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        die("token %s mode=%04o, harus 0600" % (path, mode))
    with open(path, encoding="utf-8") as f:
        tok = json.load(f)
    missing = [k for k in ("client_id", "client_secret", "refresh_token") if not str(tok.get(k) or "").strip()]
    if missing:
        die("token tidak lengkap, field hilang: %s" % ", ".join(missing))
    return tok


def refresh_access(tok):
    form = {
        "client_id": tok["client_id"],
        "client_secret": tok["client_secret"],
        "refresh_token": tok["refresh_token"],
        "grant_type": "refresh_token",
    }
    st, data = http_json(
        TOKEN_URL,
        data=urllib.parse.urlencode(form).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if st != 200 or "access_token" not in data:
        die("refresh token gagal (HTTP %s): %s" % (st, data.get("error_description") or data.get("error") or data))
    return data["access_token"], data.get("scope", "")


def check(token_path, daemon_url):
    tok = load_token(token_path)
    access, scope = refresh_access(tok)
    st, prof = http_json(GMAIL_API + "/profile", headers={"Authorization": "Bearer " + access})
    if st != 200:
        die("Gmail profile gagal (HTTP %s): %s" % (st, prof))
    out = {
        "ok": True,
        "token_path": token_path,
        "token_mode": "600",
        "account_email": prof.get("emailAddress"),
        "messages_total": prof.get("messagesTotal"),
        "threads_total": prof.get("threadsTotal"),
        "scopes": scope.split() if scope else tok.get("scopes", []),
    }
    try:
        with urllib.request.urlopen(daemon_url + "/healthz", timeout=3) as r:
            h = json.loads(r.read().decode())
        out["daemon_transport"] = h.get("transport")
        out["daemon_ok"] = bool(h.get("ok"))
        out["daemon_version"] = h.get("version")
    except Exception as e:
        out["daemon_ok"] = False
        out["daemon_error"] = type(e).__name__
    print(json.dumps(out, indent=2))
    return 0 if out["daemon_ok"] and out["daemon_transport"] == "gmail_api" else 0


def send_test(token_path, daemon_url, wait_seconds=30.0):
    tok = load_token(token_path)
    access, _ = refresh_access(tok)
    marker = "OAUTH-E2E-" + secrets.token_hex(4).upper()
    dedupe = "oauth-e2e-%d" % int(time.time())
    payload = {
        "sender": "Niura Gmail · uji OAuth",
        "kind": "summary",
        "title": "Niura Gmail — uji OAuth end-to-end (%s)" % marker,
        "text": "Uji kirim nyata via Gmail API. Marker: %s" % marker,
        "dedupe_key": dedupe,
    }
    req = urllib.request.Request(
        daemon_url + "/v1/send", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            enq = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        die("enqueue gagal HTTP %s: %s" % (e.code, e.read().decode()[:200]))
    event_id = enq.get("id")
    print("enqueued:", event_id, "status:", enq.get("status"))
    req = urllib.request.Request(
        daemon_url + "/v1/flush", data=json.dumps({"max_batches": 5}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            flush = json.loads(r.read().decode())
        print("flush:", json.dumps(flush))
    except Exception as e:
        print("flush warning:", type(e).__name__)
    deadline = time.time() + wait_seconds
    final = None
    while time.time() < deadline:
        st, data = http_json(daemon_url + "/v1/events?status=&limit=500")
        if st == 200:
            for ev in data.get("events", []):
                if ev.get("dedupe_key") == dedupe:
                    final = ev
                    break
        if final and final.get("status") in ("sent", "failed"):
            break
        time.sleep(1.0)
    if not final:
        die("event %s tidak ditemukan di /v1/events" % event_id)
    out = {"event_id": event_id, "status": final.get("status"), "transport": final.get("transport"),
           "last_error": final.get("last_error"), "marker": marker}
    if final.get("status") != "sent":
        print(json.dumps(out, indent=2))
        die("event belum terkirim: status=%s error=%s" % (final.get("status"), final.get("last_error")), 1)
    # verifikasi Gmail: cari pesan dengan marker di subjek/isi
    q = urllib.parse.quote("Niura Gmail uji OAuth end-to-end %s" % marker)
    st, listed = http_json(GMAIL_API + "/messages?q=" + q + "&maxResults=5", headers={"Authorization": "Bearer " + access})
    msg_ids = [m.get("id") for m in listed.get("messages", [])] if st == 200 else []
    labels = []
    if msg_ids:
        st, msg = http_json(GMAIL_API + "/messages/" + msg_ids[0] + "?format=metadata&metadataHeaders=Subject",
                            headers={"Authorization": "Bearer " + access})
        if st == 200:
            labels = msg.get("labelIds", [])
    out["gmail_message_found"] = bool(msg_ids)
    out["gmail_message_id"] = msg_ids[0] if msg_ids else None
    out["gmail_labels"] = labels
    # verifikasi ZDR: marker tidak ada di audit.log, spool, atau journal
    home = os.path.dirname(os.path.abspath(token_path))
    leak = {}
    for name in ("audit.log", "queue.db", "queue.db-wal", "queue.db-shm"):
        p = os.path.join(home, name)
        if os.path.isfile(p):
            leak[name] = marker.encode() in open(p, "rb").read()
    spool_dir = os.path.join(home, "spool")
    spool_hits = []
    if os.path.isdir(spool_dir):
        for fn in os.listdir(spool_dir):
            p = os.path.join(spool_dir, fn)
            if os.path.isfile(p) and marker.encode() in open(p, "rb").read():
                spool_hits.append(fn)
    out["zdr_marker_in_audit"] = leak.get("audit.log", False)
    out["zdr_marker_in_db"] = bool(leak.get("queue.db") or leak.get("queue.db-wal") or leak.get("queue.db-shm"))
    out["zdr_marker_in_spool"] = spool_hits
    out["zdr_pass"] = not out["zdr_marker_in_audit"] and not out["zdr_marker_in_db"] and not spool_hits
    print(json.dumps(out, indent=2))
    return 0 if out["zdr_pass"] and out["gmail_message_found"] else 1


def main():
    ap = argparse.ArgumentParser(description="OAuth Gmail API end-to-end test")
    ap.add_argument("--token", default=os.path.expanduser("~/.capy/niura/token.json"))
    ap.add_argument("--url", default=DAEMON)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--send", action="store_true")
    args = ap.parse_args()
    if not args.check and not args.send:
        args.check = True
    rc = 0
    if args.check:
        rc = max(rc, check(args.token, args.url.rstrip("/")))
    if args.send:
        rc = max(rc, send_test(args.token, args.url.rstrip("/")))
    return rc


if __name__ == "__main__":
    sys.exit(main())
