"""Shared test helpers."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from niura_gmail.config import Config


class FakeClock:
    def __init__(self, t: float):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


def make_config(tmpdir: str, **env_overrides: object) -> Config:
    env = {
        "NIURA_HOME": str(tmpdir),
        "NIURA_MAIL_ENV": str(Path(tmpdir) / "absent-mail.env"),
        "NIURA_TRANSPORT": "mock",
        "NIURA_OAUTH_TOKEN": str(Path(tmpdir) / "absent-oauth-token.json"),
    }
    for key, value in env_overrides.items():
        env[key] = str(value)
    return Config.load(home=Path(tmpdir), env=env)


class TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()
