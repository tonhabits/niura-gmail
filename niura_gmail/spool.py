"""Temporary ZDR spool: 0600 payload files that are shredded after delivery."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .spool_crypto import MAGIC, SpoolDecryptError, decrypt, encrypt


class Spool:
    def __init__(self, directory: Path, key: Optional[bytes] = None):
        self.dir = Path(directory)
        self.key = key
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass

    @property
    def encrypted(self) -> bool:
        return self.key is not None

    def write(self, event_id: str, payload: Dict[str, Any]) -> Tuple[str, int, str]:
        data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        if self.key is not None:
            blob = encrypt(data, self.key, event_id)
            name = "%s.enc" % event_id
        else:
            blob = data
            name = "%s.json" % event_id
        target = self.dir / name
        tmp = self.dir / (".%s.tmp" % event_id)
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(blob)
            offset = 0
            while offset < len(view):
                offset += os.write(fd, view[offset:])
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(str(tmp), str(target))
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return digest, len(data), name

    def read(self, spool_name: str) -> Dict[str, Any]:
        path = self.dir / spool_name
        raw = path.read_bytes()
        if raw.startswith(MAGIC):
            if self.key is None:
                raise SpoolDecryptError("encrypted spool payload but no key configured")
            plain = decrypt(raw, self.key)
            return json.loads(plain.decode("utf-8"))
        return json.loads(raw.decode("utf-8"))

    def exists(self, spool_name: Optional[str]) -> bool:
        if not spool_name:
            return False
        return (self.dir / spool_name).is_file()

    def shred(self, spool_name: Optional[str]) -> bool:
        if not spool_name:
            return False
        path = self.dir / spool_name
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return False
        try:
            with open(path, "r+b") as fh:
                remaining = size
                while remaining > 0:
                    n = min(65536, remaining)
                    fh.write(b"\x00" * n)
                    remaining -= n
                fh.flush()
                os.fsync(fh.fileno())
        except OSError:
            pass
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return True

    def total_bytes(self) -> int:
        total = 0
        try:
            for p in self.dir.iterdir():
                if p.is_file() and not p.name.startswith("."):
                    try:
                        total += p.stat().st_size
                    except OSError:
                        continue
        except OSError:
            return 0
        return total

    def count(self) -> int:
        try:
            return sum(1 for p in self.dir.iterdir() if p.is_file() and not p.name.startswith("."))
        except OSError:
            return 0

    def entries(self) -> list:
        out = []
        try:
            for p in sorted(self.dir.iterdir(), key=lambda x: x.name):
                if p.is_file() and not p.name.startswith("."):
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    out.append((p.name, st.st_size, st.st_mtime))
        except OSError:
            return []
        return out

    def files(self) -> list:
        try:
            return sorted(p.name for p in self.dir.iterdir() if p.is_file() and not p.name.startswith("."))
        except OSError:
            return []
