"""niura-gmaild daemon entry point: HTTP API + background queue worker."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from typing import Any, Optional

from pathlib import Path
from . import __version__
from .config import Config, env_for_profile
from .server import NiuraHTTPServer, make_server
from .db import meta_get, meta_set
from .service import NiuraService

LOG = logging.getLogger("niura_gmail.daemon")


class QueueWorker(threading.Thread):
    def __init__(
        self,
        service: NiuraService,
        wake_event: threading.Event,
        stop_event: threading.Event,
        tick_seconds: float,
    ):
        super().__init__(name="niura-queue-worker", daemon=True)
        self.service = service
        self.wake_event = wake_event
        self.stop_event = stop_event
        self.tick_seconds = tick_seconds
        self.in_flight = False

    def run(self) -> None:
        last_alerts: Optional[frozenset] = None
        while not self.stop_event.is_set():
            try:
                codes = frozenset(a["code"] for a in self.service.alerts())
                if codes != last_alerts:
                    if codes - (last_alerts or frozenset()):
                        LOG.warning("alerts raised: %s", ",".join(sorted(codes - (last_alerts or frozenset()))))
                    if (last_alerts or frozenset()) - codes:
                        LOG.info("alerts cleared: %s", ",".join(sorted((last_alerts or frozenset()) - codes)))
                    last_alerts = codes
                self.in_flight = True
                self.service.worker_tick_started()
                tick_started = time.monotonic()
                try:
                    result = self.service.process_once()
                finally:
                    self.service.record_worker_tick_duration(time.monotonic() - tick_started)
                    self.service.worker_tick_finished()
                    self.in_flight = False
                if (
                    result.get("sent_events")
                    or result.get("failed")
                    or result.get("deferred")
                ):
                    LOG.info(
                        "tick sent_events=%s sent_emails=%s digest=%s deferred=%s failed=%s",
                        result.get("sent_events"),
                        result.get("sent_emails"),
                        result.get("digest_emails"),
                        result.get("deferred"),
                        result.get("failed"),
                    )
            except Exception as exc:
                self.service.record_worker_error(type(exc).__name__)
                LOG.error("worker tick failed: %s", type(exc).__name__)
            self.wake_event.wait(self.tick_seconds)
            self.wake_event.clear()


class InboundWorker(threading.Thread):
    def __init__(self, config: Config, stop_event: threading.Event, client: Any = None, resolver: Any = None, audit: Any = None, on_result: Any = None, db: Any = None):
        super().__init__(name="niura-inbound-worker", daemon=True)
        self.config = config
        self.stop_event = stop_event
        self.client = client
        self.resolver = resolver
        self.audit = audit
        self.on_result = on_result
        self.db = db
        if self.client is None:
            from .gmail_api import GmailApiClient

            candidate = GmailApiClient(Path(config.oauth_token_path).expanduser())
            self.client = candidate if candidate.configured else None

    def run(self) -> None:
        from .inbound import InboundPoller

        if self.client is None:
            return
        history_get = (lambda: meta_get(self.db, "inbound_history_id")) if self.db is not None else None
        history_set = (lambda value: meta_set(self.db, "inbound_history_id", value)) if self.db is not None else None
        poller = InboundPoller(
            self.client,
            webhook_url=self.config.router_webhook,
            query=self.config.poll_query,
            resolver=self.resolver,
            audit=self.audit,
            metadata_first=self.config.poll_metadata_first,
            history_sync=self.config.poll_history_sync,
            history_get=history_get,
            history_set=history_set,
        )
        while not self.stop_event.is_set():
            try:
                result = poller.poll_once()
                if self.on_result is not None:
                    try:
                        self.on_result(result)
                    except Exception:
                        pass
                if result.get("forwarded") or result.get("errors"):
                    LOG.info(
                        "inbound checked=%s parsed=%s forwarded=%s errors=%s",
                        result.get("checked"),
                        result.get("parsed"),
                        result.get("forwarded"),
                        result.get("errors"),
                    )
            except Exception as exc:
                LOG.error("inbound poll failed: %s", type(exc).__name__)
            self.stop_event.wait(self.config.poll_seconds)


def _wait_for_drain(worker: QueueWorker, timeout: float, poll: float = 0.05) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout))
    while worker.in_flight and time.monotonic() < deadline:
        time.sleep(poll)
    return not worker.in_flight


def _drain_then_shutdown(worker: QueueWorker, server: Any, drain_seconds: float) -> None:
    was_in_flight = worker.in_flight
    if drain_seconds > 0:
        if was_in_flight:
            LOG.info("draining worker (in_flight=true timeout=%ss)", drain_seconds)
        done = _wait_for_drain(worker, drain_seconds)
        if not done:
            LOG.warning("drain timeout after %ss with a tick still in flight", drain_seconds)
        elif was_in_flight:
            LOG.info("drain complete: in-flight tick finished")
    server.shutdown()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="niura-gmaild", description="Niura Gmail gateway daemon")
    parser.add_argument("--host", default=None, help="bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="bind port (default 8790)")
    parser.add_argument("--transport", default=None, help="auto|apps_script|gmail_api|mock|none")
    parser.add_argument("--home", default=None, help="NIURA_HOME override")
    parser.add_argument("--profile", default=None, help="account profile name (home under NIURA_PROFILES_DIR)")
    parser.add_argument("--version", action="version", version="niura-gmaild " + __version__)
    return parser


def run(
    config: Config,
    transport: Any = None,
    ready_event: Optional[threading.Event] = None,
) -> int:
    service = NiuraService(config, transport=transport)
    wake_event = threading.Event()
    stop_event = threading.Event()
    server: NiuraHTTPServer = make_server(config, service, wake_event=wake_event)
    host, port = server.server_address[0], server.server_address[1]
    LOG.info(
        "niura-gmaild %s listening on http://%s:%s transport=%s",
        __version__,
        host,
        port,
        service.transport_name,
    )
    worker = QueueWorker(service, wake_event, stop_event, config.tick_seconds)
    worker.start()
    inbound = InboundWorker(
        config,
        stop_event,
        resolver=service.resolve_outbound_ref,
        audit=service.audit,
        on_result=service.record_inbound_result,
        db=service.db,
    )
    inbound.start()

    drain_started = threading.Event()

    def _start_drain() -> bool:
        if drain_started.is_set():
            return False
        drain_started.set()
        service.set_draining(True)
        stop_event.set()
        wake_event.set()
        threading.Thread(
            target=_drain_then_shutdown,
            args=(worker, server, config.drain_seconds),
            daemon=True,
        ).start()
        return True

    def _request_stop(signum: int, frame: Any) -> None:
        LOG.info("received signal %s, draining and shutting down", signum)
        _start_drain()

    def _api_drain() -> None:
        if drain_started.is_set():
            return
        LOG.info("drain requested via API, shutting down")
        _start_drain()

    server.drain_callback = _api_drain

    try:
        signal.signal(signal.SIGTERM, _request_stop)
        signal.signal(signal.SIGINT, _request_stop)
    except ValueError:
        pass
    if ready_event is not None:
        ready_event.set()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        stop_event.set()
        wake_event.set()
        service.set_draining(True)
        worker.join(timeout=0.5 if config.drain_seconds > 0 else 0.2)
        inbound.join(timeout=2.0)
        server.server_close()
        LOG.info("niura-gmaild stopped")
    return 0


def main(argv: Optional[list] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    args = build_parser().parse_args(argv)
    try:
        config = Config.load(home=args.home, env=env_for_profile(args.profile))
        if args.host:
            config.host = args.host
        if args.port is not None:
            config.port = args.port
        if args.transport:
            config.transport = args.transport.lower()
        config.validate()
    except ValueError as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return 2
    try:
        return run(config)
    except OSError as exc:
        print("startup error: %s" % type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
