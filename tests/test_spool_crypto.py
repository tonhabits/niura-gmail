import hashlib
import json
import os
import stat
import unittest
from pathlib import Path

from niura_gmail.cli import _print_status_brief, _print_uptime_brief, run_doctor
from niura_gmail.config import Config
from niura_gmail.service import NiuraService
from niura_gmail.spool import Spool
from niura_gmail.spool_crypto import (
    SpoolDecryptError,
    _expand_key,
    aes256_encrypt_block,
    decrypt,
    encrypt,
    load_key,
)
from niura_gmail.transport import MockTransport

from _helpers import TempDirTestCase


class SpoolCryptoTests(TempDirTestCase):
    def test_aes256_fips197_vector(self):
        key = bytes.fromhex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
        plaintext = bytes.fromhex("00112233445566778899aabbccddeeff")
        ciphertext = aes256_encrypt_block(plaintext, _expand_key(key))
        self.assertEqual(ciphertext.hex(), "8ea2b7ca516745bfeafc49904b496089")

    def test_ciphertext_format_compatible_reference_vectors(self):
        import hashlib

        key = bytes.fromhex("5a" * 32)
        cases = [
            (b"", "evt_0", "1970d0c0d4e46a45309bbd779cf6f33dca419fd07d5a2a167d8e08bd1a62b02e"),
            (b"x", "evt_1", "854491872cfbcef1fce8a31425e8db36ea4a31e0fb4885f4b4623ae38759c2e6"),
            (b"0123456789abcdef", "evt_2", "fa91c2169f720a103a62126a712fdb241b1800df67868a083a73bc6f897314cd"),
            (b'{"a":1}', "evt_3", "2ec30a797de25886235fb26a275f120406c8f9e1bb7cdd9d260bc59238fd2dbe"),
            (b"compat-check-" * 100, "evt_4", "1f39adbc1e1c7ef6643e675ee4839a89da414bd9fca14a8146faeeceebe8a713"),
        ]
        for data, context, expected_sha in cases:
            blob = encrypt(data, key, context)
            self.assertEqual(hashlib.sha256(blob).hexdigest(), expected_sha)
            self.assertEqual(decrypt(blob, key), data)

    def test_load_key_hex_raw_and_short(self):
        hex_path = Path(self.tmpdir) / "spool.key"
        hex_path.write_text("11" * 32 + "\n", encoding="utf-8")
        self.assertEqual(load_key(hex_path), bytes.fromhex("11" * 32))
        raw_path = Path(self.tmpdir) / "spool-raw.key"
        raw_path.write_bytes(b"R" * 32)
        self.assertEqual(load_key(raw_path), b"R" * 32)
        short = Path(self.tmpdir) / "short.key"
        short.write_bytes(b"short")
        with self.assertRaises(ValueError):
            load_key(short)
        with self.assertRaises(ValueError):
            load_key(Path(self.tmpdir) / "missing.key")

    def test_encrypt_roundtrip_deterministic_and_tamper(self):
        key = bytes.fromhex("ab" * 32)
        data = b'{"title":"secret-marker","body":"payload"}'
        blob1 = encrypt(data, key, "evt_1")
        blob2 = encrypt(data, key, "evt_1")
        blob3 = encrypt(data, key, "evt_2")
        self.assertEqual(blob1, blob2)
        self.assertNotEqual(blob1, blob3)
        self.assertNotIn(b"secret-marker", blob1)
        self.assertEqual(decrypt(blob1, key), data)
        tampered = bytearray(blob1)
        tampered[-1] ^= 0x01
        with self.assertRaises(SpoolDecryptError):
            decrypt(bytes(tampered), key)
        with self.assertRaises(SpoolDecryptError):
            decrypt(blob1, bytes.fromhex("cd" * 32))
        with self.assertRaises(SpoolDecryptError):
            decrypt(blob1[:10], key)

    def test_spool_encrypted_write_read_shred_and_plaintext_compat(self):
        key = bytes.fromhex("42" * 32)
        spool = Spool(Path(self.tmpdir) / "spool", key=key)
        payload = {"sender": "Test", "kind": "request", "title": "SPOOL-SECRET-MARKER", "context": "body"}
        digest, size, name = spool.write("evt_enc_1", payload)
        self.assertTrue(name.endswith(".enc"))
        self.assertEqual(digest, hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest())
        self.assertEqual(size, len(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")))
        raw = (Path(self.tmpdir) / "spool" / name).read_bytes()
        self.assertTrue(raw.startswith(b"NIURAENC1"))
        self.assertNotIn(b"SPOOL-SECRET-MARKER", raw)
        self.assertEqual(stat.S_IMODE(os.stat(Path(self.tmpdir) / "spool" / name).st_mode), 0o600)
        self.assertEqual(spool.read(name), payload)
        self.assertTrue(spool.encrypted)
        # plaintext spool files written before enabling encryption remain readable
        plain_spool = Spool(Path(self.tmpdir) / "plain")
        _, _, plain_name = plain_spool.write("evt_plain_1", payload)
        self.assertTrue(plain_name.endswith(".json"))
        compat = Spool(Path(self.tmpdir) / "plain", key=key)
        self.assertEqual(compat.read(plain_name), payload)
        self.assertTrue(spool.shred(name))
        self.assertEqual(spool.count(), 0)
        self.assertFalse(spool.exists(name))

    def test_service_encrypted_spool_send_and_metrics(self):
        home = Path(self.tmpdir) / "home"
        key_path = Path(self.tmpdir) / "spool.key"
        key_path.write_text("77" * 32 + "\n", encoding="utf-8")
        os.chmod(key_path, 0o600)
        env = {
            "NIURA_HOME": str(home),
            "NIURA_TRANSPORT": "mock",
            "NIURA_SPOOL_KEY_FILE": str(key_path),
            "NIURA_OAUTH_TOKEN": str(Path(self.tmpdir) / "absent-token.json"),
            "NIURA_MAIL_ENV": str(Path(self.tmpdir) / "absent.env"),
        }
        config = Config.load(home=home, env=env)
        svc = NiuraService(config, transport=MockTransport())
        marker = "ENCRYPTED-ZDR-MARKER"
        res = svc.enqueue({"sender": "Test", "kind": "request", "title": marker, "context": "secret " + marker, "dedupe_key": "enc-1"})
        self.assertEqual(res["status"], "queued")
        self.assertTrue(svc.spool.encrypted)
        files = svc.spool.files()
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith(".enc"))
        raw = (Path(config.spool_dir) / files[0]).read_bytes()
        self.assertNotIn(marker.encode(), raw)
        self.assertIn("niura_spool_encrypted 1", svc.metrics())
        self.assertTrue(svc.status()["spool_encrypted"])
        self.assertTrue(svc.info()["spool_encrypted"])
        self.assertTrue(svc.uptime()["spool_encrypted"])
        self.assertTrue(svc.spool_status()["encrypted"])
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _print_status_brief({"ok": True, **svc.status()})
            _print_uptime_brief({"ok": True, **svc.uptime()})
        self.assertIn("spool_encrypted=true", out.getvalue())
        out = svc.process_once(now=1000.0)
        self.assertEqual(out["sent_events"], 1)
        self.assertEqual(svc.spool.count(), 0)
        self.assertEqual(svc.status()["queue"]["by_status"]["sent"], 1)
        audit_text = Path(config.audit_log).read_text(encoding="utf-8")
        self.assertNotIn(marker, audit_text)
        checks = {c["name"]: c for c in run_doctor(config, "http://127.0.0.1:9")["checks"]}
        self.assertEqual(checks["spool_encryption"]["status"], "ok")
        self.assertIn("enabled", checks["spool_encryption"]["detail"])

    def test_service_tampered_spool_fails_and_shreds(self):
        home = Path(self.tmpdir) / "home"
        key_path = Path(self.tmpdir) / "spool.key"
        key_path.write_text("88" * 32 + "\n", encoding="utf-8")
        os.chmod(key_path, 0o600)
        env = {
            "NIURA_HOME": str(home),
            "NIURA_TRANSPORT": "mock",
            "NIURA_SPOOL_KEY_FILE": str(key_path),
            "NIURA_OAUTH_TOKEN": str(Path(self.tmpdir) / "absent-token.json"),
            "NIURA_MAIL_ENV": str(Path(self.tmpdir) / "absent.env"),
        }
        config = Config.load(home=home, env=env)
        svc = NiuraService(config, transport=MockTransport())
        svc.enqueue({"sender": "Test", "kind": "summary", "title": "Tamper", "context": "body", "dedupe_key": "tamper-1"})
        spool_file = Path(config.spool_dir) / svc.spool.files()[0]
        blob = bytearray(spool_file.read_bytes())
        blob[-1] ^= 0xFF
        spool_file.write_bytes(bytes(blob))
        out = svc.process_once(now=1000.0)
        self.assertEqual(out["failed"], 1)
        events = svc.events(status="failed")["events"]
        self.assertEqual(events[0]["last_error"], "spool_decrypt_failed")
        self.assertEqual(svc.spool.count(), 0)
        self.assertFalse(spool_file.exists())

    def test_config_missing_key_file_fails_validation(self):
        env = {
            "NIURA_HOME": str(Path(self.tmpdir) / "home"),
            "NIURA_TRANSPORT": "mock",
            "NIURA_SPOOL_KEY_FILE": str(Path(self.tmpdir) / "missing.key"),
        }
        with self.assertRaises(ValueError):
            Config.load(home=Path(self.tmpdir) / "home", env=env)

    def test_plaintext_spool_metrics_zero(self):
        home = Path(self.tmpdir) / "home"
        env = {
            "NIURA_HOME": str(home),
            "NIURA_TRANSPORT": "mock",
            "NIURA_OAUTH_TOKEN": str(Path(self.tmpdir) / "absent-token.json"),
            "NIURA_MAIL_ENV": str(Path(self.tmpdir) / "absent.env"),
        }
        config = Config.load(home=home, env=env)
        svc = NiuraService(config, transport=MockTransport())
        self.assertFalse(svc.spool.encrypted)
        self.assertIn("niura_spool_encrypted 0", svc.metrics())
        self.assertFalse(svc.status()["spool_encrypted"])
        self.assertFalse(svc.info()["spool_encrypted"])
        self.assertFalse(svc.uptime()["spool_encrypted"])
        self.assertFalse(svc.spool_status()["encrypted"])
        checks = {c["name"]: c for c in run_doctor(config, "http://127.0.0.1:9")["checks"]}
        self.assertEqual(checks["spool_encryption"]["status"], "info")
        self.assertIn("disabled", checks["spool_encryption"]["detail"])


if __name__ == "__main__":
    unittest.main()
