"""Native OAuth 2.0 onboarding for the Niura Gmail app.

Desktop-app loopback flow (or --manual paste) with deterministic ``state``
(no RNG): state is derived from client_id, redirect URI and a time bucket.
Token file format matches the Niura convention:
``{client_id, client_secret, refresh_token, token_uri, scopes, obtained_at}``
written with mode 0600. Secrets are never printed or logged.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPES = (
    "https://www.googleapis.com/auth/gmail.send "
    "https://www.googleapis.com/auth/gmail.modify"
)
DEFAULT_PORT = 8791
DEFAULT_TOKEN_PATH = "~/.capy/niura/token.json"


def load_client_json(path: Path) -> Dict[str, str]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("client json must be an object")
    section = data.get("installed") or data.get("web") or data
    client_id = str(section.get("client_id") or "").strip()
    client_secret = str(section.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise ValueError("client json missing client_id/client_secret")
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": str(section.get("auth_uri") or AUTH_URI),
        "token_uri": str(section.get("token_uri") or TOKEN_URI),
    }


def redirect_uri(port: int = DEFAULT_PORT) -> str:
    return "http://127.0.0.1:%d/" % port


def deterministic_state(client_id: str, redirect: str, now: Optional[float] = None) -> str:
    bucket = int((now if now is not None else time.time()) // 300)
    material = "%s|%s|%d" % (client_id, redirect, bucket)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def build_auth_url(client: Dict[str, str], redirect: str, state: str, scopes: str = SCOPES) -> str:
    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": scopes,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return "%s?%s" % (client.get("auth_uri", AUTH_URI), urllib.parse.urlencode(params))


def _http_post_form(url: str, form: Dict[str, str], urlopen: Callable[..., Any], timeout: float = 30.0) -> Tuple[int, str]:
    data = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST"
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200)), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return int(exc.code), body


def exchange_code(
    client: Dict[str, str],
    code: str,
    redirect: str,
    urlopen: Callable[..., Any] = urllib.request.urlopen,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    status, body = _http_post_form(
        client.get("token_uri", TOKEN_URI),
        {
            "code": code,
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "redirect_uri": redirect,
            "grant_type": "authorization_code",
        },
        urlopen,
    )
    if status != 200:
        raise RuntimeError("oauth_token_exchange_failed_http_%d" % status)
    parsed = json.loads(body)
    refresh = str(parsed.get("refresh_token") or "")
    if not refresh:
        raise RuntimeError("oauth_no_refresh_token (revoke access or re-run with prompt=consent)")
    return {
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": refresh,
        "token_uri": client.get("token_uri", TOKEN_URI),
        "scopes": str(parsed.get("scope") or SCOPES),
        "obtained_at": int(now if now is not None else time.time()),
    }


def write_token(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def parse_redirect_input(value: str) -> Tuple[Optional[str], Optional[str]]:
    """Accept a full redirect URL, a query string, or a bare code."""
    value = value.strip()
    if not value:
        return None, None
    if value.startswith("http://") or value.startswith("https://"):
        parsed = urllib.parse.urlsplit(value)
        query = urllib.parse.parse_qs(parsed.query)
        return query.get("code", [None])[0], query.get("state", [None])[0]
    if "code=" in value:
        query = urllib.parse.parse_qs(value.lstrip("?"))
        return query.get("code", [None])[0], query.get("state", [None])[0]
    return value, None


class _CallbackServer(HTTPServer):
    allow_reuse_address = True

    def __init__(self, port: int):
        super().__init__(("127.0.0.1", port), _CallbackHandler)
        self.result: Dict[str, str] = {}
        self.event = threading.Event()


class _CallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path not in ("/", "/callback"):
            self.send_response(404)
            self.end_headers()
            return
        query = urllib.parse.parse_qs(parsed.query)
        self.server.result = {
            "code": query.get("code", [""])[0],
            "state": query.get("state", [""])[0],
            "error": query.get("error", [""])[0],
        }
        self.server.event.set()
        body = (
            "<!DOCTYPE html><html><body style=\"font-family:sans-serif;padding:24px;\">"
            "<h1>Niura Gmail</h1><p>OAuth callback received. You can close this tab.</p></body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_consent(
    client_json: Path,
    token_path: Path,
    port: int = DEFAULT_PORT,
    manual: bool = False,
    urlopen: Callable[..., Any] = urllib.request.urlopen,
    open_browser: bool = True,
    timeout: float = 300.0,
    now: Optional[float] = None,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> Dict[str, Any]:
    client = load_client_json(client_json)
    redirect = redirect_uri(port)
    state = deterministic_state(client["client_id"], redirect, now=now)
    url = build_auth_url(client, redirect, state)
    if manual:
        print_fn("Open this URL in a browser, approve access, then paste the redirect URL (or code):")
        print_fn(url)
        raw = input_fn("redirect/code: ")
        code, returned_state = parse_redirect_input(raw)
        if not code:
            raise RuntimeError("oauth_missing_code")
        if returned_state and returned_state != state:
            raise RuntimeError("oauth_state_mismatch")
    else:
        server = _CallbackServer(port)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        try:
            print_fn("Open this URL to connect Gmail (waiting on %s):" % redirect)
            print_fn(url)
            if open_browser:
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
            if not server.event.wait(timeout):
                raise RuntimeError("oauth_timeout")
            result = dict(server.result)
            if result.get("error"):
                raise RuntimeError("oauth_error:%s" % result["error"])
            if result.get("state") != state:
                raise RuntimeError("oauth_state_mismatch")
            code = result.get("code") or ""
            if not code:
                raise RuntimeError("oauth_missing_code")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
    token = exchange_code(client, code, redirect, urlopen=urlopen, now=now)
    write_token(token_path, token)
    return {
        "ok": True,
        "token_path": str(token_path),
        "mode": "manual" if manual else "loopback",
        "scopes": token["scopes"],
        "obtained_at": token["obtained_at"],
        "has_refresh_token": True,
    }


def token_status(token_path: Path, urlopen: Optional[Callable[..., Any]] = None, check_remote: bool = False) -> Dict[str, Any]:
    info: Dict[str, Any] = {"ok": True, "token_path": str(token_path), "present": token_path.is_file()}
    if not info["present"]:
        info["ok"] = False
        info["error"] = "token_missing"
        return info
    try:
        info["mode"] = oct(stat.S_IMODE(os.stat(token_path).st_mode))
        with open(token_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        info["fields_present"] = all(
            str(data.get(k) or "").strip() for k in ("client_id", "client_secret", "refresh_token")
        )
        info["obtained_at"] = data.get("obtained_at")
        info["scopes"] = data.get("scopes")
        if not info["fields_present"]:
            info["ok"] = False
            info["error"] = "token_incomplete"
    except (OSError, ValueError) as exc:
        info["ok"] = False
        info["error"] = type(exc).__name__
        return info
    if check_remote and info["ok"]:
        from .gmail_api import GmailApiClient, GmailApiError

        kwargs: Dict[str, Any] = {}
        if urlopen is not None:
            kwargs["urlopen"] = urlopen
        client = GmailApiClient(token_path, **kwargs)
        try:
            prof = client.profile()
            info["account"] = prof.get("emailAddress")
            info["messages_total"] = prof.get("messagesTotal")
        except Exception as exc:
            info["ok"] = False
            info["error"] = type(exc).__name__
            info["remote_checked"] = True
            return info
        info["remote_checked"] = True
    return info


def logout(token_path: Path) -> Dict[str, Any]:
    removed = False
    if token_path.exists():
        token_path.unlink()
        removed = True
    return {"ok": True, "removed": removed, "token_path": str(token_path)}
