"""Configuration loading for niura-gmaild.

Secrets (web app token, API token) are read from the environment, a 0600
config.env file in NIURA_HOME, or a dedicated 0600 token file. They are never
included in repr(), logs, audit entries or API responses.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Mapping, Optional


PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
DEFAULT_PROFILES_ROOT = "~/.niura-gmail/profiles"


def normalize_profile(name: object) -> str:
    profile = str(name or "").strip()
    if not profile:
        return ""
    if not PROFILE_RE.match(profile):
        raise ValueError("NIURA_PROFILE must match ^[a-z0-9][a-z0-9_-]{0,31}$")
    return profile


def profiles_root(env: Optional[Mapping[str, str]] = None) -> Path:
    source = os.environ if env is None else env
    return Path(os.path.expanduser(str(source.get("NIURA_PROFILES_DIR") or DEFAULT_PROFILES_ROOT)))


def env_for_profile(profile: Optional[str], env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    out = dict(os.environ if env is None else env)
    if profile:
        out["NIURA_PROFILE"] = normalize_profile(profile)
        out.pop("NIURA_HOME", None)
    return out


def parse_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key:
                    values[key] = val.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def _read_token_file(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _as_int(value: object, default: int) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _as_float(value: object, default: float) -> float:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return default


def _as_bool(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    home: Path
    db_path: Path
    spool_dir: Path
    audit_log: Path
    host: str = "127.0.0.1"
    port: int = 8790
    daily_limit: int = 480
    quota_profile: str = "consumer"
    reset_utc_hour: int = 8
    batch_max: int = 8
    batch_reserve: int = 60
    max_attempts: int = 5
    backoff_base: int = 30
    backoff_max: int = 3600
    tick_seconds: float = 5.0
    drain_seconds: float = 8.0
    transport: str = "auto"
    webapp_url: str = field(default="", repr=False)
    webapp_token: str = field(default="", repr=False)
    api_token: str = field(default="", repr=False)
    force_batch: bool = False
    oauth_token_path: str = ""
    router_webhook: str = field(default="", repr=False)
    poll_seconds: float = 60.0
    poll_query: str = ""
    poll_metadata_first: bool = True
    poll_history_sync: bool = True
    profile: str = ""
    max_spool_files: int = 5000
    max_spool_bytes: int = 128 * 1024 * 1024
    audit_max_bytes: int = 1024 * 1024
    audit_backups: int = 3
    audit_retention_days: int = 0
    spool_key_file: str = field(default="", repr=False)
    stall_seconds: float = 600.0
    orphan_grace_seconds: float = 300.0
    orphan_sweep_seconds: float = 60.0
    mail_env: Optional[Path] = None
    config_env: Optional[Path] = None

    @property
    def apps_script_configured(self) -> bool:
        return bool(self.webapp_url and self.webapp_token)

    def spool_key(self) -> Optional[bytes]:
        if not self.spool_key_file:
            return None
        from .spool_crypto import load_key

        return load_key(Path(self.spool_key_file).expanduser())

    def validate(self, validate_spool_key: bool = True) -> None:
        if not (0 <= self.reset_utc_hour <= 23):
            raise ValueError("NIURA_RESET_UTC_HOUR must be 0..23")
        if self.daily_limit < 1:
            raise ValueError("NIURA_DAILY_LIMIT must be >= 1")
        if self.quota_profile not in ("consumer", "workspace"):
            raise ValueError("NIURA_QUOTA_PROFILE must be consumer or workspace")
        if self.batch_max < 1:
            raise ValueError("NIURA_BATCH_MAX must be >= 1")
        if self.batch_reserve < 0:
            raise ValueError("NIURA_BATCH_RESERVE must be >= 0")
        if self.max_attempts < 1:
            raise ValueError("NIURA_MAX_ATTEMPTS must be >= 1")
        if self.backoff_base < 0 or self.backoff_max < 0:
            raise ValueError("backoff values must be >= 0")
        if self.tick_seconds <= 0:
            raise ValueError("NIURA_TICK_SECONDS must be > 0")
        if self.drain_seconds < 0 or self.drain_seconds > 120:
            raise ValueError("NIURA_DRAIN_SECONDS must be 0..120")
        if self.poll_seconds <= 0:
            raise ValueError("NIURA_POLL_SECONDS must be > 0")
        if self.max_spool_files < 1:
            raise ValueError("NIURA_MAX_SPOOL_FILES must be >= 1")
        if self.max_spool_bytes < 1024:
            raise ValueError("NIURA_MAX_SPOOL_BYTES must be >= 1024")
        if self.audit_max_bytes < 1024 or self.audit_backups < 0:
            raise ValueError("NIURA_AUDIT_MAX_BYTES must be >= 1024 and backups >= 0")
        if self.audit_retention_days < 0:
            raise ValueError("NIURA_AUDIT_RETENTION_DAYS must be >= 0")
        if self.spool_key_file and validate_spool_key:
            from .spool_crypto import load_key

            try:
                load_key(Path(self.spool_key_file).expanduser())
            except ValueError as exc:
                raise ValueError("NIURA_SPOOL_KEY_FILE: %s" % exc)
        if self.stall_seconds <= 0:
            raise ValueError("NIURA_STALL_SECONDS must be > 0")
        if self.orphan_grace_seconds < 0 or self.orphan_sweep_seconds < 0:
            raise ValueError("orphan cleanup settings must be >= 0")
        if not (0 < self.port < 65536):
            raise ValueError("NIURA_PORT must be 1..65535")

    @classmethod
    def load(
        cls,
        home: Optional[Path] = None,
        env: Optional[Mapping[str, str]] = None,
        validate_spool_key: bool = True,
    ) -> "Config":
        env = os.environ if env is None else env
        profile = normalize_profile(env.get("NIURA_PROFILE") or "")
        if home is not None:
            raw_home = str(home)
        elif env.get("NIURA_HOME"):
            raw_home = str(env.get("NIURA_HOME"))
        elif profile:
            raw_home = str(profiles_root(env) / profile)
        else:
            raw_home = "~/.capy/niura"
        home_path = Path(os.path.expanduser(raw_home))
        config_env = home_path / "config.env"
        file_vals = parse_env_file(config_env)

        def get(key: str, default: str = "") -> str:
            val = env.get(key)
            if val is not None and str(val).strip() != "":
                return str(val).strip()
            if key in file_vals and file_vals[key] != "":
                return file_vals[key]
            return default

        mail_env_raw = get("NIURA_MAIL_ENV", "~/.capy/mail.env")
        mail_env = Path(os.path.expanduser(mail_env_raw)) if mail_env_raw else None
        mail_vals = parse_env_file(mail_env) if mail_env else {}

        def get_mail(primary: str, legacy: str) -> str:
            val = get(primary)
            if val:
                return val
            val = get(legacy)
            if val:
                return val
            return mail_vals.get(legacy, "")

        webapp_url = get_mail("NIURA_WEBAPP_URL", "GMAIL_WEBAPP_URL")
        webapp_token = get_mail("NIURA_WEBAPP_TOKEN", "GMAIL_WEBAPP_TOKEN")
        if not webapp_token:
            webapp_token = _read_token_file(home_path / "webapp_token")
        api_token = get("NIURA_API_TOKEN")
        if not api_token:
            api_token = _read_token_file(home_path / "api_token")

        db_path = Path(os.path.expanduser(get("NIURA_DB", str(home_path / "queue.db"))))
        spool_dir = Path(os.path.expanduser(get("NIURA_SPOOL_DIR", str(home_path / "spool"))))
        audit_log = Path(os.path.expanduser(get("NIURA_AUDIT_LOG", str(home_path / "audit.log"))))

        listen = get("NIURA_LISTEN")
        listen_host = ""
        listen_port = ""
        if listen and ":" in listen:
            listen_host, _, listen_port = listen.rpartition(":")

        quota_profile = get("NIURA_QUOTA_PROFILE", "consumer").lower()
        default_limit = 2000 if quota_profile == "workspace" else 480
        raw_limit = get("NIURA_DAILY_LIMIT", "")
        daily_limit = _as_int(raw_limit, default_limit) if raw_limit else default_limit

        cfg = cls(
            home=home_path,
            db_path=db_path,
            spool_dir=spool_dir,
            audit_log=audit_log,
            host=get("NIURA_HOST", listen_host or "127.0.0.1"),
            port=_as_int(get("NIURA_PORT", listen_port or "8790"), 8790),
            daily_limit=daily_limit,
            quota_profile=quota_profile,
            reset_utc_hour=_as_int(get("NIURA_RESET_UTC_HOUR", "8"), 8),
            batch_max=_as_int(get("NIURA_BATCH_MAX", "8"), 8),
            batch_reserve=_as_int(get("NIURA_BATCH_RESERVE", "60"), 60),
            max_attempts=_as_int(get("NIURA_MAX_ATTEMPTS", "5"), 5),
            backoff_base=_as_int(get("NIURA_BACKOFF_BASE", "30"), 30),
            backoff_max=_as_int(get("NIURA_BACKOFF_MAX", "3600"), 3600),
            tick_seconds=_as_float(get("NIURA_TICK_SECONDS", "5"), 5.0),
            drain_seconds=_as_float(get("NIURA_DRAIN_SECONDS", "8"), 8.0),
            transport=get("NIURA_TRANSPORT", "auto").lower(),
            webapp_url=webapp_url,
            webapp_token=webapp_token,
            api_token=api_token,
            force_batch=_as_bool(get("NIURA_FORCE_BATCH", ""), False),
            oauth_token_path=get("NIURA_OAUTH_TOKEN", "~/.capy/gmail-oauth-token.json"),
            router_webhook=get("NIURA_ROUTER_WEBHOOK"),
            poll_seconds=_as_float(get("NIURA_POLL_SECONDS", "60"), 60.0),
            poll_query=get("NIURA_POLL_QUERY"),
            poll_metadata_first=_as_bool(get("NIURA_POLL_METADATA_FIRST", "true"), True),
            poll_history_sync=_as_bool(get("NIURA_POLL_HISTORY_SYNC", "true"), True),
            profile=profile,
            max_spool_files=_as_int(get("NIURA_MAX_SPOOL_FILES", "5000"), 5000),
            max_spool_bytes=_as_int(get("NIURA_MAX_SPOOL_BYTES", str(128 * 1024 * 1024)), 128 * 1024 * 1024),
            audit_max_bytes=_as_int(get("NIURA_AUDIT_MAX_BYTES", str(1024 * 1024)), 1024 * 1024),
            audit_backups=_as_int(get("NIURA_AUDIT_BACKUPS", "3"), 3),
            audit_retention_days=_as_int(get("NIURA_AUDIT_RETENTION_DAYS", "0"), 0),
            spool_key_file=get("NIURA_SPOOL_KEY_FILE", ""),
            stall_seconds=_as_float(get("NIURA_STALL_SECONDS", "600"), 600.0),
            orphan_grace_seconds=_as_float(get("NIURA_ORPHAN_GRACE_SECONDS", "300"), 300.0),
            orphan_sweep_seconds=_as_float(get("NIURA_ORPHAN_SWEEP_SECONDS", "60"), 60.0),
            mail_env=mail_env,
            config_env=config_env if config_env.exists() else None,
        )
        cfg.validate(validate_spool_key=validate_spool_key)
        return cfg
