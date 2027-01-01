#!/usr/bin/env python3
"""Build Niura Gmail release archives (Linux .tar.gz + Windows .zip) + SHA-256.

Reproducible by construction (standard library only):
  * ``--source-date-epoch N`` (fallback env ``SOURCE_DATE_EPOCH``, default
    315532800 = 1980-01-01 UTC) fixes every mtime/date field;
  * gzip header mtime = epoch and empty original filename (``gzip -n``);
  * tar: USTAR format, sorted paths, uid/gid 0, empty uname/gname, fixed modes;
  * zip: sorted entries, fixed ``date_time`` (>= 1980), fixed ``external_attr``.

Two builds from the same tree with the same epoch produce byte-identical
archives and identical ``.sha256`` files.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent


def _read_version() -> str:
    import re

    text = (ROOT / "niura_gmail" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "0.0.0"


VERSION = _read_version()
DEFAULT_EPOCH = 315532800  # 1980-01-01T00:00:00Z (minimum ZIP date)

INCLUDE_DIRS = ["niura_gmail", "bin", "docs", "tools", "ops", "examples", "packaging"]
INCLUDE_FILES = [
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CODE_OF_CONDUCT.md",
    "LICENSE",
    "pyproject.toml",
    ".gitignore",
    "Dockerfile",
    "docker-compose.yml",
    "install.sh",
    "niura-gmail-app.pyw",
]
EXCLUDE_NAMES = {"__pycache__", ".pytest_cache", "dist", "build"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".log")


def resolve_epoch(value: int | None = None) -> int:
    if value is not None:
        epoch = int(value)
    else:
        raw = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
        epoch = int(raw) if raw else DEFAULT_EPOCH
    return max(epoch, 0)


def iter_files() -> List[Path]:
    files: List[Path] = []
    for name in INCLUDE_FILES:
        p = ROOT / name
        if p.is_file():
            files.append(p)
    for d in INCLUDE_DIRS:
        base = ROOT / d
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_dir():
                continue
            rel_parts = path.relative_to(ROOT).parts
            if any(part in EXCLUDE_NAMES for part in rel_parts):
                continue
            if path.name.endswith(EXCLUDE_SUFFIXES):
                continue
            files.append(path)
    unique = {f.relative_to(ROOT).as_posix(): f for f in files}
    return [unique[key] for key in sorted(unique)]


def _mode_for(rel: str, path: Path) -> int:
    if rel.startswith("bin/") or path.suffix in (".sh", ".py"):
        return 0o755
    return 0o644


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _zip_datetime(epoch: int) -> tuple:
    t = time.gmtime(max(epoch, DEFAULT_EPOCH))
    return (t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec)


def build(version: str = VERSION, out_dir: Path = ROOT / "dist", epoch: int | None = None) -> List[Path]:
    epoch_i = resolve_epoch(epoch)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = iter_files()
    prefix = "niura-gmail-%s" % version
    linux_path = out_dir / ("niura-gmail-%s-linux-x86_64.tar.gz" % version)
    zip_path = out_dir / ("niura-gmail-%s-windows-x86_64.zip" % version)

    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for f in files:
            rel = f.relative_to(ROOT).as_posix()
            arcname = "%s/%s" % (prefix, rel)
            data = f.read_bytes()
            info = tarfile.TarInfo(name=arcname)
            info.size = len(data)
            info.mtime = epoch_i
            info.mode = _mode_for(rel, f)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.type = tarfile.REGTYPE
            tar.addfile(info, io.BytesIO(data))
    tar_bytes = tar_buf.getvalue()
    with open(linux_path, "wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=epoch_i, compresslevel=9) as gz:
            gz.write(tar_bytes)

    zip_dt = _zip_datetime(epoch_i)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for f in files:
            rel = f.relative_to(ROOT).as_posix()
            arcname = "%s/%s" % (prefix, rel)
            info = zipfile.ZipInfo(filename=arcname, date_time=zip_dt)
            info.create_system = 3
            info.external_attr = (0o100000 | _mode_for(rel, f)) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

    checksums: List[Path] = []
    for artifact in (linux_path, zip_path):
        digest = sha256_file(artifact)
        checksum_path = out_dir / (artifact.name + ".sha256")
        checksum_path.write_text("%s  %s\n" % (digest, artifact.name), encoding="utf-8")
        checksums.append(checksum_path)
    return [linux_path, zip_path] + checksums


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build reproducible Niura Gmail release archives")
    ap.add_argument("--version", default=VERSION)
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument(
        "--source-date-epoch",
        type=int,
        default=None,
        help="fixed epoch for all archive timestamps (fallback: SOURCE_DATE_EPOCH)",
    )
    args = ap.parse_args(argv)
    built = build(version=args.version, out_dir=Path(args.out), epoch=args.source_date_epoch)
    for path in built:
        print("%s  %d bytes  sha256=%s" % (path.name, path.stat().st_size, sha256_file(path)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
