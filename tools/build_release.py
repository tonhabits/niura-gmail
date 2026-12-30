#!/usr/bin/env python3
"""Build Niura Gmail release archives (Linux .tar.gz + Windows .zip) + SHA-256.

Pure standard library; produces deterministic archives under dist/.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
VERSION = "1.1.0"

INCLUDE_DIRS = ["niura_gmail", "bin", "docs", "tools", "ops", "examples"]
INCLUDE_FILES = [
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CODE_OF_CONDUCT.md",
    "LICENSE",
    "pyproject.toml",
    ".gitignore",
]
EXCLUDE_NAMES = {"__pycache__", ".pytest_cache"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo")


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
            if any(part in EXCLUDE_NAMES for part in path.parts):
                continue
            if path.name.endswith(EXCLUDE_SUFFIXES):
                continue
            files.append(path)
    return files


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build(version: str = VERSION, out_dir: Path = ROOT / "dist") -> List[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = iter_files()
    prefix = "niura-gmail-%s" % version
    linux_name = "niura-gmail-%s-linux-x86_64.tar.gz" % version
    windows_name = "niura-gmail-%s-windows-x86_64.zip" % version
    linux_path = out_dir / linux_name
    zip_path = out_dir / windows_name

    with tarfile.open(linux_path, "w:gz") as tar:
        for f in files:
            arcname = "%s/%s" % (prefix, f.relative_to(ROOT).as_posix())
            info = tar.gettarinfo(str(f), arcname=arcname)
            if "bin/" in arcname:
                info.mode = 0o755
            elif f.suffix in (".sh", ".py"):
                info.mode = 0o755
            else:
                info.mode = 0o644
            with open(f, "rb") as fh:
                tar.addfile(info, fh)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            arcname = "%s/%s" % (prefix, f.relative_to(ROOT).as_posix())
            zf.write(f, arcname)

    checksums = []
    for artifact in (linux_path, zip_path):
        digest = sha256_file(artifact)
        checksum_path = out_dir / (artifact.name + ".sha256")
        checksum_path.write_text("%s  %s\n" % (digest, artifact.name), encoding="utf-8")
        checksums.append(checksum_path)
    return [linux_path, zip_path] + checksums


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Niura Gmail release archives")
    ap.add_argument("--version", default=VERSION)
    ap.add_argument("--out", default=str(ROOT / "dist"))
    args = ap.parse_args(argv)
    built = build(version=args.version, out_dir=Path(args.out))
    for path in built:
        print("%s  %d bytes" % (path.name, path.stat().st_size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
