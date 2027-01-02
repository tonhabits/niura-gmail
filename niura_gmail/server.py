"""Local HTTP API (127.0.0.1:8790) for niura-gmaild."""
from __future__ import annotations

import hmac
import json
import logging
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import __version__
from .config import Config
from .panel import panel_html
from .service import CapacityError, NiuraService, ValidationError

LOG = logging.getLogger("niura_gmail.server")
MAX_BODY_BYTES = 4 * 1024 * 1024
ASSETS_DIR = Path(__file__).resolve().parent.parent / "docs" / "assets"
ICON_ROUTES = {
    "/favicon.ico": ("icon.ico", "image/x-icon", "icon-256.png"),
    "/favicon.svg": ("icon.svg", "image/svg+xml", None),
    "/favicon.png": ("icon-256.png", "image/png", None),
    "/assets/icon.ico": ("icon.ico", "image/x-icon", "icon-256.png"),
    "/assets/icon.svg": ("icon.svg", "image/svg+xml", None),
    "/assets/icon-256.png": ("icon-256.png", "image/png", None),
    "/assets/icon-512.png": ("icon-512.png", "image/png", None),
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(message or code)
        self.status = status
        self.code = code
        self.message = message or code


class RequestMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: Dict[Tuple[str, str, int], int] = {}

    def inc(self, method: str, endpoint: str, code: int) -> None:
        with self._lock:
            key = (method, endpoint, int(code))
            self._counts[key] = self._counts.get(key, 0) + 1

    def render(self) -> str:
        with self._lock:
            items = sorted(self._counts.items())
        lines = [
            "# HELP niura_http_requests_total HTTP requests handled",
            "# TYPE niura_http_requests_total counter",
        ]
        for (method, endpoint, code), count in items:
            lines.append(
                'niura_http_requests_total{method="%s",endpoint="%s",code="%d"} %d'
                % (method, endpoint, code, count)
            )
        return "\n".join(lines) + "\n"


class NiuraHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: Tuple[str, int],
        service: NiuraService,
        config: Config,
        wake_event: Optional[threading.Event] = None,
        metrics: Optional[RequestMetrics] = None,
        drain_callback: Optional[Any] = None,
    ):
        super().__init__(address, Handler)
        self.service = service
        self.config = config
        self.wake_event = wake_event
        self.metrics = metrics or RequestMetrics()
        self.drain_callback = drain_callback


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "niura-gmaild/" + __version__

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    @property
    def svc(self) -> NiuraService:
        return self.server.service  # type: ignore[attr-defined]

    @property
    def cfg(self) -> Config:
        return self.server.config  # type: ignore[attr-defined]

    def _endpoint(self) -> str:
        return urllib.parse.urlsplit(self.path).path

    def _record(self, code: int) -> None:
        try:
            self.server.metrics.inc(self.command, self._endpoint(), code)  # type: ignore[attr-defined]
        except Exception:
            pass

    def _auth_ok(self, endpoint: str) -> bool:
        token = self.cfg.api_token
        if not token or endpoint == "/healthz":
            return True
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False
        return hmac.compare_digest(header[7:].strip(), token)

    def _send_bytes(self, code: int, data: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self._record(code)

    def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, data, "application/json; charset=utf-8")

    def _send_text(self, code: int, text: str, content_type: str = "text/plain; charset=utf-8") -> None:
        self._send_bytes(code, text.encode("utf-8"), content_type)

    def _read_json_body(self) -> Dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            return {}
        try:
            length = int(length_header)
        except ValueError:
            self.close_connection = True
            raise ApiError(400, "invalid_content_length")
        if length < 0 or length > MAX_BODY_BYTES:
            self.close_connection = True
            raise ApiError(413, "payload_too_large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "invalid_json")
        if not isinstance(parsed, dict):
            raise ApiError(400, "invalid_json", "request body must be a JSON object")
        return parsed

    def _dispatch_error(self, exc: Exception) -> None:
        if isinstance(exc, ApiError):
            self._send_json(exc.status, {"ok": False, "error": exc.code, "message": exc.message})
            return
        if isinstance(exc, ValidationError):
            self._send_json(400, {"ok": False, "error": "validation_error", "message": str(exc)})
            return
        if isinstance(exc, CapacityError):
            self._send_json(429, {"ok": False, "error": "spool_full", "message": str(exc)})
            return
        LOG.error("unhandled error in %s %s: %s", self.command, self._endpoint(), type(exc).__name__)
        self._send_json(500, {"ok": False, "error": "internal_error"})

    def _serve_icon(self, endpoint: str) -> None:
        name, content_type, fallback = ICON_ROUTES[endpoint]
        candidates = [name] + ([fallback] if fallback else [])
        for candidate in candidates:
            path = ASSETS_DIR / candidate
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if candidate.endswith(".png"):
                content_type = "image/png"
            elif candidate.endswith(".svg"):
                content_type = "image/svg+xml"
            elif candidate.endswith(".ico"):
                content_type = "image/x-icon"
            self._send_bytes(200, data, content_type)
            return
        self._send_json(404, {"ok": False, "error": "not_found"})

    def do_GET(self) -> None:  # noqa: N802
        endpoint = self._endpoint()
        try:
            if endpoint in ICON_ROUTES:
                self._serve_icon(endpoint)
                return
            if endpoint in ("/", "/panel"):
                self._send_text(200, panel_html(), "text/html; charset=utf-8")
                return
            if endpoint == "/healthz":
                try:
                    payload = self.svc.healthz()
                    self._send_json(200, payload)
                except Exception as exc:
                    LOG.error("healthz failed: %s", type(exc).__name__)
                    self._send_json(503, {"ok": False, "service": "niura-gmaild", "error": "unavailable"})
                return
            if not self._auth_ok(endpoint):
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            if endpoint == "/v1/status":
                self._send_json(200, {"ok": True, **self.svc.status()})
                return
            if endpoint == "/v1/info":
                self._send_json(200, {"ok": True, **self.svc.info()})
                return
            if endpoint == "/v1/uptime":
                self._send_json(200, {"ok": True, **self.svc.uptime()})
                return
            if endpoint == "/v1/alerts":
                self._send_json(200, {"ok": True, "alerts": self.svc.alerts()})
                return
            if endpoint == "/v1/labels":
                self._send_json(200, {"ok": True, **self.svc.labels()})
                return
            if endpoint == "/v1/spool":
                self._send_json(200, {"ok": True, **self.svc.spool_status()})
                return
            if endpoint == "/v1/quota":
                quota = self.svc.quota.snapshot(self.svc.clock()).to_dict()
                quota["profile"] = self.svc.config.quota_profile
                self._send_json(200, {"ok": True, "quota": quota})
                return
            if endpoint == "/v1/quota/history":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                limit_raw = query.get("limit", ["7"])[0]
                try:
                    limit = int(limit_raw)
                except ValueError:
                    limit = 7
                self._send_json(200, {"ok": True, **self.svc.quota_history(limit)})
                return
            if endpoint == "/v1/audit":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                limit_raw = query.get("limit", ["50"])[0]
                action = query.get("action", [None])[0]
                try:
                    limit = int(limit_raw)
                except ValueError:
                    limit = 50
                self._send_json(200, {"ok": True, **self.svc.audit_tail(limit, action=action)})
                return
            if endpoint == "/v1/events":
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                status = query.get("status", [None])[0]
                kind = query.get("kind", [None])[0]
                limit_raw = query.get("limit", ["100"])[0]
                self._send_json(200, {"ok": True, **self.svc.events(status=status, limit=limit_raw, kind=kind)})
                return
            if endpoint == "/metrics":
                body = self.svc.metrics() + self.server.metrics.render()  # type: ignore[attr-defined]
                self._send_text(200, body, "text/plain; version=0.0.4; charset=utf-8")
                return
            self._send_json(404, {"ok": False, "error": "not_found"})
        except Exception as exc:
            self._dispatch_error(exc)

    def do_POST(self) -> None:  # noqa: N802
        endpoint = self._endpoint()
        try:
            body = self._read_json_body()
            if not self._auth_ok(endpoint):
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            if endpoint == "/v1/send":
                result = self.svc.enqueue(body)
                if self.server.wake_event is not None:  # type: ignore[attr-defined]
                    self.server.wake_event.set()  # type: ignore[attr-defined]
                code = 200 if result.get("duplicate") else 202
                self._send_json(code, {"ok": True, **result})
                return
            if endpoint == "/v1/flush":
                max_batches = body.get("max_batches", 10)
                if max_batches is not None:
                    if isinstance(max_batches, bool) or not isinstance(max_batches, int) or max_batches < 1:
                        raise ValidationError("max_batches must be a positive integer")
                result = self.svc.process_once(max_batches=max_batches)
                self._send_json(200, {"ok": True, **result})
                return
            if endpoint == "/v1/spool/cleanup":
                grace = body.get("grace_seconds")
                if grace is not None:
                    if isinstance(grace, bool) or not isinstance(grace, (int, float)) or grace < 0:
                        raise ValidationError("grace_seconds must be a non-negative number")
                dry_run = body.get("dry_run", False)
                if not isinstance(dry_run, bool):
                    raise ValidationError("dry_run must be a boolean")
                result = self.svc.cleanup_orphans(grace_seconds=grace, dry_run=dry_run)
                self._send_json(200, {"ok": True, **result})
                return
            if endpoint == "/v1/spool/purge":
                result = self.svc.purge_spool()
                self._send_json(200, {"ok": True, **result})
                return
            if endpoint == "/v1/drain":
                callback = getattr(self.server, "drain_callback", None)
                if callback is None:
                    self._send_json(503, {"ok": False, "error": "drain_unavailable"})
                    return
                callback()
                self._send_json(202, {"ok": True, "draining": True})
                return
            if endpoint == "/v1/replay":
                ids = body.get("ids")
                statuses = body.get("statuses")
                if ids is not None and (
                    not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)
                ):
                    raise ValidationError("ids must be a list of event ids")
                if statuses is not None and (
                    not isinstance(statuses, list) or not all(isinstance(s, str) for s in statuses)
                ):
                    raise ValidationError("statuses must be a list of statuses")
                dry_run = body.get("dry_run", False)
                if not isinstance(dry_run, bool):
                    raise ValidationError("dry_run must be a boolean")
                result = self.svc.replay(ids=ids, statuses=statuses, dry_run=dry_run)
                self._send_json(200, {"ok": True, **result})
                return
            self._send_json(404, {"ok": False, "error": "not_found"})
        except Exception as exc:
            self._dispatch_error(exc)


def make_server(
    config: Config,
    service: NiuraService,
    wake_event: Optional[threading.Event] = None,
    port: Optional[int] = None,
    drain_callback: Optional[Any] = None,
) -> NiuraHTTPServer:
    bind_port = config.port if port is None else int(port)
    return NiuraHTTPServer(
        (config.host, bind_port),
        service,
        config,
        wake_event=wake_event,
        drain_callback=drain_callback,
    )
