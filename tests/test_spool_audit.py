import hashlib
import json
import os
import stat
from pathlib import Path

from niura_gmail.audit import AuditLog
from niura_gmail.config import Config, parse_env_file
from niura_gmail.spool import Spool

from _helpers import TempDirTestCase


class SpoolTests(TempDirTestCase):
    def test_write_permissions_hash_and_shred(self):
        spool = Spool(Path(self.tmpdir) / "spool")
        self.assertEqual(stat.S_IMODE(os.stat(spool.dir).st_mode), 0o700)
        payload = {"title": "Rahasia", "context": "isi sensitif", "options": [{"title": "A"}]}
        sha, size, name = spool.write("evt_1", payload)
        path = spool.dir / name
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(sha, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(size, path.stat().st_size)
        self.assertEqual(spool.read(name), payload)
        self.assertTrue(spool.exists(name))
        self.assertEqual(spool.count(), 1)
        self.assertTrue(spool.shred(name))
        self.assertFalse(path.exists())
        self.assertFalse(spool.shred(name))
        self.assertEqual(spool.count(), 0)

    def test_shred_overwrites_before_unlink(self):
        spool = Spool(Path(self.tmpdir) / "spool")
        _, _, name = spool.write("evt_2", {"secret": "x" * 1000})
        path = spool.dir / name
        original_size = path.stat().st_size
        seen = {}
        real_unlink = Path.unlink

        def fake_unlink(self_path, *args, **kwargs):
            seen["content"] = self_path.read_bytes()
            return real_unlink(self_path, *args, **kwargs)

        Path.unlink = fake_unlink
        try:
            spool.shred(name)
        finally:
            Path.unlink = real_unlink
        self.assertEqual(len(seen["content"]), original_size)
        self.assertEqual(set(seen["content"]), {0})


class AuditTests(TempDirTestCase):
    def test_metadata_only_whitelist_and_permissions(self):
        path = Path(self.tmpdir) / "audit.log"
        audit = AuditLog(path)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        audit.log(
            "sent",
            event_id="evt_1",
            sha256="abc",
            size=42,
            status="sent",
            title="SECRET TITLE",
            context="SECRET BODY",
            sender="secret@example.com",
            transport="mock",
        )
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        entry = json.loads(lines[0])
        self.assertEqual(entry["action"], "sent")
        self.assertEqual(entry["event_id"], "evt_1")
        self.assertEqual(entry["sha256"], "abc")
        self.assertEqual(entry["size"], 42)
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn("SECRET", raw)
        self.assertNotIn("secret@example.com", raw)
        self.assertNotIn("title", entry)
        self.assertNotIn("context", entry)
        self.assertEqual(len(audit.tail(10)), 1)

    def test_retention_prunes_only_old_backups(self):
        path = Path(self.tmpdir) / "audit.log"
        now = 1798621200.0
        audit = AuditLog(path, max_bytes=1024, backups=3, clock=lambda: now, retention_days=7)
        old = Path(str(path) + ".1")
        recent = Path(str(path) + ".2")
        old.write_text("{}\n", encoding="utf-8")
        recent.write_text("{}\n", encoding="utf-8")
        os.utime(old, (now - 10 * 86400, now - 10 * 86400))
        os.utime(recent, (now - 1 * 86400, now - 1 * 86400))
        audit.log("sent", event_id="evt_1", status="sent")
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(path.exists())

    def test_retention_disabled_keeps_old_backups(self):
        path = Path(self.tmpdir) / "audit.log"
        now = 1798621200.0
        audit = AuditLog(path, max_bytes=1024, backups=3, clock=lambda: now, retention_days=0)
        old = Path(str(path) + ".1")
        old.write_text("{}\n", encoding="utf-8")
        os.utime(old, (now - 365 * 86400, now - 365 * 86400))
        audit.log("sent", event_id="evt_1", status="sent")
        self.assertTrue(old.exists())


class ConfigTests(TempDirTestCase):
    def test_secrets_not_in_repr_and_env_precedence(self):
        home = Path(self.tmpdir) / "niura"
        home.mkdir()
        (home / "config.env").write_text(
            "NIURA_WEBAPP_URL=https://script.example/exec\n"
            "NIURA_WEBAPP_TOKEN=file-token-123\n"
            "NIURA_DAILY_LIMIT=400\n",
            encoding="utf-8",
        )
        cfg = Config.load(home=home, env={"NIURA_HOME": str(home), "NIURA_MAIL_ENV": str(home / "none")})
        self.assertEqual(cfg.webapp_url, "https://script.example/exec")
        self.assertEqual(cfg.webapp_token, "file-token-123")
        self.assertEqual(cfg.daily_limit, 400)
        self.assertNotIn("file-token-123", repr(cfg))
        self.assertNotIn("file-token-123", str(cfg))

        cfg2 = Config.load(
            home=home,
            env={
                "NIURA_HOME": str(home),
                "NIURA_MAIL_ENV": str(home / "none"),
                "NIURA_WEBAPP_TOKEN": "env-token-456",
                "NIURA_DAILY_LIMIT": "100",
            },
        )
        self.assertEqual(cfg2.webapp_token, "env-token-456")
        self.assertEqual(cfg2.daily_limit, 100)
        self.assertNotIn("env-token-456", repr(cfg2))

    def test_quota_profile_workspace_default_and_explicit_limit(self):
        home = Path(self.tmpdir) / "niura"
        home.mkdir()
        base = {"NIURA_HOME": str(home), "NIURA_MAIL_ENV": str(home / "none")}
        cfg = Config.load(home=home, env={**base, "NIURA_QUOTA_PROFILE": "workspace"})
        self.assertEqual(cfg.quota_profile, "workspace")
        self.assertEqual(cfg.daily_limit, 2000)
        cfg2 = Config.load(home=home, env={**base, "NIURA_QUOTA_PROFILE": "workspace", "NIURA_DAILY_LIMIT": "500"})
        self.assertEqual(cfg2.daily_limit, 500)
        cfg3 = Config.load(home=home, env={**base, "NIURA_QUOTA_PROFILE": "consumer"})
        self.assertEqual(cfg3.daily_limit, 480)
        with self.assertRaises(ValueError):
            Config.load(home=home, env={**base, "NIURA_QUOTA_PROFILE": "team"})

    def test_mail_env_fallback_and_token_file(self):
        home = Path(self.tmpdir) / "niura"
        home.mkdir()
        mail_env = Path(self.tmpdir) / "mail.env"
        mail_env.write_text("GMAIL_WEBAPP_URL=https://script.example/exec\n", encoding="utf-8")
        token_file = home / "webapp_token"
        token_file.write_text("token-from-file\n", encoding="utf-8")
        os.chmod(token_file, 0o600)
        cfg = Config.load(home=home, env={"NIURA_HOME": str(home), "NIURA_MAIL_ENV": str(mail_env)})
        self.assertEqual(cfg.webapp_url, "https://script.example/exec")
        self.assertEqual(cfg.webapp_token, "token-from-file")
        self.assertTrue(cfg.apps_script_configured)

    def test_validation_rejects_bad_values(self):
        home = Path(self.tmpdir) / "niura"
        home.mkdir()
        with self.assertRaises(ValueError):
            Config.load(home=home, env={"NIURA_HOME": str(home), "NIURA_DAILY_LIMIT": "0"})
        with self.assertRaises(ValueError):
            Config.load(home=home, env={"NIURA_HOME": str(home), "NIURA_RESET_UTC_HOUR": "25"})
        with self.assertRaises(ValueError):
            Config.load(home=home, env={"NIURA_HOME": str(home), "NIURA_PORT": "99999"})

    def test_listen_env_parsed_as_host_port(self):
        home = Path(self.tmpdir) / "niura"
        home.mkdir()
        cfg = Config.load(
            home=home,
            env={"NIURA_HOME": str(home), "NIURA_MAIL_ENV": str(home / "none"), "NIURA_LISTEN": "127.0.0.1:8795"},
        )
        self.assertEqual(cfg.host, "127.0.0.1")
        self.assertEqual(cfg.port, 8795)
        cfg2 = Config.load(
            home=home,
            env={
                "NIURA_HOME": str(home),
                "NIURA_MAIL_ENV": str(home / "none"),
                "NIURA_LISTEN": "127.0.0.1:8795",
                "NIURA_PORT": "18888",
            },
        )
        self.assertEqual(cfg2.port, 18888)

    def test_parse_env_file(self):
        p = Path(self.tmpdir) / "x.env"
        p.write_text('# comment\nA=1\nB="two"\nC=\'three\'\ninvalid\n', encoding="utf-8")
        self.assertEqual(parse_env_file(p), {"A": "1", "B": "two", "C": "three"})
        self.assertEqual(parse_env_file(Path(self.tmpdir) / "missing.env"), {})


if __name__ == "__main__":
    unittest.main()
