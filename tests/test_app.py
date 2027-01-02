import io
import json
import os
import socket
import stat
import sys
import time
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from niura_gmail import __version__ as pkg_version
from niura_gmail import app as app_mod
from niura_gmail import oauth
from niura_gmail.config import Config
from niura_gmail.service import NiuraService
from niura_gmail.transport import MockTransport

from _helpers import TempDirTestCase
from test_gmail_api import FakeResponse

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS = REPO_ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import build_release  # noqa: E402


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class OAuthTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.client_json = Path(self.tmpdir) / "client.json"
        self.client_json.write_text(
            json.dumps(
                {
                    "installed": {
                        "client_id": "cid-123",
                        "client_secret": "csec-456",
                        "auth_uri": oauth.AUTH_URI,
                        "token_uri": oauth.TOKEN_URI,
                    }
                }
            ),
            encoding="utf-8",
        )
        self.token_path = Path(self.tmpdir) / "token.json"

    def test_deterministic_state_and_auth_url(self):
        s1 = oauth.deterministic_state("cid-123", "http://127.0.0.1:8791/", now=1767225600)
        s2 = oauth.deterministic_state("cid-123", "http://127.0.0.1:8791/", now=1767225600)
        s3 = oauth.deterministic_state("cid-123", "http://127.0.0.1:8791/", now=1767225600 + 300)
        self.assertEqual(s1, s2)
        self.assertNotEqual(s1, s3)
        self.assertEqual(len(s1), 16)
        client = oauth.load_client_json(self.client_json)
        url = oauth.build_auth_url(client, "http://127.0.0.1:8791/", s1)
        self.assertIn("accounts.google.com/o/oauth2/v2/auth", url)
        self.assertIn("client_id=cid-123", url)
        self.assertIn("state=" + s1, url)
        self.assertIn("access_type=offline", url)
        self.assertIn("prompt=consent", url)
        self.assertNotIn("csec-456", url)

    def test_load_client_json_validation(self):
        bad = Path(self.tmpdir) / "bad.json"
        bad.write_text(json.dumps({"installed": {"client_id": "x"}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            oauth.load_client_json(bad)

    def test_parse_redirect_input(self):
        code, state = oauth.parse_redirect_input("http://127.0.0.1:8791/?code=abc&state=xyz")
        self.assertEqual((code, state), ("abc", "xyz"))
        code2, state2 = oauth.parse_redirect_input("code=abc&state=xyz")
        self.assertEqual((code2, state2), ("abc", "xyz"))
        code3, state3 = oauth.parse_redirect_input("bare-code")
        self.assertEqual((code3, state3), ("bare-code", None))
        self.assertEqual(oauth.parse_redirect_input(""), (None, None))

    def test_exchange_code_writes_private_token(self):
        calls = []

        def fake_urlopen(req, timeout=None):
            calls.append(req.full_url)
            return FakeResponse(
                200,
                {"refresh_token": "rt-new", "scope": oauth.SCOPES, "access_token": "at", "expires_in": 3600},
            )

        client = oauth.load_client_json(self.client_json)
        token = oauth.exchange_code(client, "code1", "http://127.0.0.1:8791/", urlopen=fake_urlopen, now=1767225600)
        self.assertEqual(token["refresh_token"], "rt-new")
        self.assertEqual(token["client_id"], "cid-123")
        self.assertEqual(token["obtained_at"], 1767225600)
        self.assertEqual(calls, [oauth.TOKEN_URI])
        oauth.write_token(self.token_path, token)
        self.assertEqual(stat.S_IMODE(os.stat(self.token_path).st_mode), 0o600)
        st = oauth.token_status(self.token_path)
        self.assertTrue(st["ok"])
        self.assertEqual(st["mode"], "0o600")
        self.assertTrue(st["fields_present"])

    def test_exchange_code_error_and_missing_refresh(self):
        client = oauth.load_client_json(self.client_json)
        with self.assertRaises(RuntimeError):
            oauth.exchange_code(
                client, "c", "http://127.0.0.1:8791/", urlopen=lambda req, timeout=None: FakeResponse(400, {"error": "bad"})
            )
        with self.assertRaises(RuntimeError):
            oauth.exchange_code(
                client, "c", "http://127.0.0.1:8791/", urlopen=lambda req, timeout=None: FakeResponse(200, {"access_token": "a"})
            )

    def test_manual_consent_flow(self):
        now = 1767225600
        state = oauth.deterministic_state("cid-123", "http://127.0.0.1:8791/", now=now)
        prompts = []
        printed = []

        def fake_input(prompt):
            prompts.append(prompt)
            return "http://127.0.0.1:8791/?code=manual-code&state=" + state

        def fake_urlopen(req, timeout=None):
            body = req.data.decode()
            self.assertIn("code=manual-code", body)
            return FakeResponse(200, {"refresh_token": "rt-manual", "scope": oauth.SCOPES})

        result = oauth.run_consent(
            self.client_json,
            self.token_path,
            port=8791,
            manual=True,
            urlopen=fake_urlopen,
            now=now,
            input_fn=fake_input,
            print_fn=printed.append,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "manual")
        self.assertEqual(len(prompts), 1)
        self.assertTrue(any("accounts.google.com" in line for line in printed))
        self.assertEqual(json.loads(self.token_path.read_text())["refresh_token"], "rt-manual")
        self.assertEqual(stat.S_IMODE(os.stat(self.token_path).st_mode), 0o600)

    def test_manual_state_mismatch_rejected(self):
        with self.assertRaises(RuntimeError):
            oauth.run_consent(
                self.client_json,
                self.token_path,
                manual=True,
                now=1767225600,
                input_fn=lambda p: "http://127.0.0.1:8791/?code=x&state=wrong",
                print_fn=lambda s: None,
                urlopen=lambda req, timeout=None: FakeResponse(200, {"refresh_token": "rt"}),
            )
        self.assertFalse(self.token_path.exists())

    def test_token_status_missing_and_logout(self):
        st = oauth.token_status(Path(self.tmpdir) / "nope.json")
        self.assertFalse(st["ok"])
        self.assertEqual(st["error"], "token_missing")
        oauth.write_token(self.token_path, {"client_id": "a", "client_secret": "b", "refresh_token": "c"})
        out = oauth.logout(self.token_path)
        self.assertTrue(out["removed"])
        self.assertFalse(self.token_path.exists())


class AppCliTestBase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.home = Path(self.tmpdir) / "niura"
        self.env = {
            "NIURA_HOME": str(self.home),
            "NIURA_MAIL_ENV": str(Path(self.tmpdir) / "absent.env"),
            "NIURA_TRANSPORT": "mock",
            "NIURA_PORT": str(free_port()),
            "NIURA_HOST": "127.0.0.1",
            "NIURA_OAUTH_TOKEN": str(Path(self.tmpdir) / "absent-token.json"),
        }
        self._patch = mock.patch.dict(os.environ, self.env, clear=False)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        super().tearDown()

    def run_app(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = app_mod.main(argv)
        return code, out.getvalue(), err.getvalue()


class VersionsTests(AppCliTestBase):
    def _archive(self, version, out_name):
        out_dir = Path(self.tmpdir) / out_name
        built = build_release.build(version=version, out_dir=out_dir, epoch=1767225600)
        return built[0], built[1]

    def test_install_switch_reinstall_rollback_and_data_safe(self):
        tar1, zip1 = self._archive("1.2.0", "d1")
        tar2, _ = self._archive("1.2.1", "d2")
        self.home.mkdir(parents=True, exist_ok=True)
        data_file = self.home / "queue.db"
        data_file.write_bytes(b"user-data-must-survive")

        code, out, err = self.run_app(["--home", str(self.home), "versions", "install", "--archive", str(tar1)])
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertTrue(res["ok"])
        self.assertEqual(res["version"], "1.2.0")
        self.assertEqual(res["current"], "1.2.0")
        self.assertTrue((self.home / "versions" / "1.2.0" / "niura_gmail" / "app.py").is_file())

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "install", "--archive", str(zip1)])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["already_installed"])

        import tarfile as _tarfile

        modified = Path(self.tmpdir) / "modified-1.2.0.tar.gz"
        with _tarfile.open(modified, "w:gz") as tf:
            info = _tarfile.TarInfo(name="niura-gmail-1.2.0/niura_gmail/__init__.py")
            data = b'__version__ = "1.2.0"\n# modified\n'
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        code, out, _ = self.run_app(["--home", str(self.home), "versions", "install", "--archive", str(modified)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["error"], "version_exists")

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "install", "--archive", str(tar2)])
        self.assertEqual(code, 0)
        res2 = json.loads(out)
        self.assertEqual(res2["current"], "1.2.0")
        self.assertFalse(res2["switched"])

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "list"])
        listing = json.loads(out)
        self.assertEqual([v["version"] for v in listing["versions"]], ["1.2.0", "1.2.1"])
        self.assertEqual(listing["current"], "1.2.0")

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "switch", "1.2.1"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["current"], "1.2.1")

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "rollback"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["current"], "1.2.0")

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "reinstall", "--archive", str(tar1)])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["replaced"])

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "remove", "1.2.0"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["error"], "cannot_remove_current")
        code, out, _ = self.run_app(["--home", str(self.home), "versions", "remove", "1.2.1"])
        self.assertEqual(code, 0)
        self.assertEqual(data_file.read_bytes(), b"user-data-must-survive")

        code, out, _ = self.run_app(["--home", str(self.home), "versions", "switch", "9.9.9"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["error"], "version_not_installed")

    def test_install_missing_archive_and_unsafe_archive(self):
        code, out, _ = self.run_app(["--home", str(self.home), "versions", "install", "--archive", str(Path(self.tmpdir) / "none.tar.gz")])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["error"], "archive_not_found")
        import tarfile

        evil = Path(self.tmpdir) / "evil.tar.gz"
        with tarfile.open(evil, "w:gz") as tf:
            info = tarfile.TarInfo(name="../../escape.txt")
            data = b"x"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        code, out, _ = self.run_app(["--home", str(self.home), "versions", "install", "--archive", str(evil)])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["error"], "unsafe_archive")
        self.assertFalse((Path(self.tmpdir).parent / "escape.txt").exists())


class WindowsPackagingTests(TempDirTestCase):
    def test_shortcut_script_and_icon_assets(self):
        script = REPO_ROOT / "packaging" / "windows" / "install-shortcut.ps1"
        self.assertTrue(script.is_file())
        text = script.read_text(encoding="utf-8")
        for token in ("niura-gmail-app.pyw", "icon.ico", "WScript.Shell", "pythonw", "pyw.exe", "-Remove", "IconLocation", ".lnk"):
            self.assertIn(token, text)
        ico = (REPO_ROOT / "docs" / "assets" / "icon.ico").read_bytes()
        self.assertGreater(len(ico), 1000)
        self.assertEqual(ico[:4], b"\x00\x00\x01\x00")
        pyw = (REPO_ROOT / "niura-gmail-app.pyw").read_text(encoding="utf-8")
        self.assertIn("niura_gmail.desktop", pyw)
        self.assertIn("pythonw", pyw)

    def test_release_zip_includes_shortcut_script(self):
        import zipfile

        out = Path(self.tmpdir) / "win"
        built = build_release.build(version="9.9.9", out_dir=out, epoch=1767225600)
        zips = [p for p in built if p.suffix == ".zip"]
        self.assertEqual(len(zips), 1)
        with zipfile.ZipFile(zips[0]) as zf:
            names = zf.namelist()
            script_entry = [n for n in names if n.endswith("packaging/windows/install-shortcut.ps1")]
            self.assertEqual(len(script_entry), 1)
            data = zf.read(script_entry[0]).decode("utf-8")
            self.assertIn("WScript.Shell", data)
            self.assertIn("icon.ico", data)
            self.assertTrue(any(n.endswith("niura-gmail-app.pyw") for n in names))
            self.assertTrue(any(n.endswith("docs/assets/icon.ico") for n in names))


class SpoolKeyTests(AppCliTestBase):
    def test_spool_key_init_creates_0600_without_printing_key(self):
        from niura_gmail.spool_crypto import load_key

        key_path = Path(self.tmpdir) / "keys" / "spool.key"
        code, out, err = self.run_app(["--home", str(self.home), "spool-key", "init", "--path", str(key_path), "--json"])
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["created"])
        self.assertEqual(data["mode"], "0o600")
        self.assertEqual(data["env_line"], "NIURA_SPOOL_KEY_FILE=%s" % key_path.resolve())
        raw = key_path.read_text(encoding="ascii").strip()
        self.assertEqual(len(raw), 64)
        int(raw, 16)
        self.assertNotIn(raw, out)
        self.assertEqual(stat.S_IMODE(os.stat(key_path).st_mode), 0o600)
        self.assertEqual(len(load_key(key_path)), 32)
        code2, out2, _ = self.run_app(["--home", str(self.home), "spool-key", "init", "--path", str(key_path)])
        self.assertEqual(code2, 1)
        self.assertEqual(json.loads(out2)["error"], "key_exists")
        self.assertEqual(key_path.read_text(encoding="ascii").strip(), raw)

    def test_spool_key_status_disabled_and_human_output(self):
        code, out, err = self.run_app(["--home", str(self.home), "spool-key", "status", "--json"])
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["state"], "disabled")
        self.assertFalse(data["file"]["configured"])
        self.assertIsNone(data["file"]["path"])
        self.assertFalse(data["file"]["valid"])
        code, out, _ = self.run_app(["--home", str(self.home), "spool-key", "status"])
        self.assertEqual(code, 0)
        self.assertIn("spool key: disabled", out)
        self.assertIn("state: disabled", out)

    def test_spool_key_status_valid_key_never_prints_key(self):
        from niura_gmail.spool_crypto import load_key

        key_path = Path(self.tmpdir) / "status.key"
        code, _, _ = self.run_app(["--home", str(self.home), "spool-key", "init", "--path", str(key_path)])
        self.assertEqual(code, 0)
        raw = key_path.read_text(encoding="ascii").strip()
        self.assertEqual(len(load_key(key_path)), 32)
        env = dict(self.env)
        env["NIURA_SPOOL_KEY_FILE"] = str(key_path)
        with mock.patch.dict(os.environ, env, clear=False):
            code, out, err = self.run_app(["--home", str(self.home), "spool-key", "status", "--json"])
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["state"], "enabled")
        self.assertTrue(data["daemon"]["spool_encrypted"])
        self.assertEqual(data["file"]["path"], str(key_path.resolve()))
        self.assertTrue(data["file"]["exists"])
        self.assertTrue(data["file"]["valid"])
        self.assertTrue(data["file"]["mode_ok"])
        self.assertEqual(data["file"]["key_bytes"], 32)
        self.assertEqual(data["file"]["mode"], "0o600")
        self.assertNotIn(raw, out)
        with mock.patch.dict(os.environ, env, clear=False):
            code, out, _ = self.run_app(["--home", str(self.home), "spool-key", "status"])
        self.assertEqual(code, 0)
        self.assertIn("state: enabled", out)
        self.assertNotIn(raw, out)

    def test_spool_key_status_invalid_key_reports_error(self):
        bad = Path(self.tmpdir) / "bad.key"
        bad.write_text("short\n", encoding="ascii")
        os.chmod(bad, 0o600)
        env = dict(self.env)
        env["NIURA_SPOOL_KEY_FILE"] = str(bad)
        with mock.patch.dict(os.environ, env, clear=False):
            code, out, err = self.run_app(["--home", str(self.home), "spool-key", "status", "--json"])
        self.assertEqual(code, 1, out + err)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(data["state"], "invalid")
        self.assertTrue(data["file"]["exists"])
        self.assertFalse(data["file"]["valid"])
        self.assertIn("error", data["file"])
        missing = Path(self.tmpdir) / "missing.key"
        env["NIURA_SPOOL_KEY_FILE"] = str(missing)
        with mock.patch.dict(os.environ, env, clear=False):
            code, out, _ = self.run_app(["--home", str(self.home), "spool-key", "status", "--json"])
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["state"], "invalid")
        self.assertEqual(data["file"]["error"], "key_file_missing")

    def test_spool_key_init_default_path_and_human_output(self):
        self.home.mkdir(parents=True, exist_ok=True)
        code, out, err = self.run_app(["--home", str(self.home), "spool-key", "init"])
        self.assertEqual(code, 0, out + err)
        default_key = self.home / "spool.key"
        self.assertTrue(default_key.is_file())
        self.assertIn("created spool key: %s" % default_key.resolve(), out)
        self.assertIn("NIURA_SPOOL_KEY_FILE=%s" % default_key.resolve(), out)
        self.assertNotIn(default_key.read_text(encoding="ascii").strip(), out)
        self.assertEqual(stat.S_IMODE(os.stat(default_key).st_mode), 0o600)


class AppSpoolLabelsTests(AppCliTestBase):
    def test_spool_status_purge_and_labels_direct(self):
        cfg = Config.load(home=self.home)
        svc = NiuraService(cfg, transport=MockTransport())
        svc.enqueue({"sender": "Capy Agent", "kind": "summary", "title": "A", "context": "x"})
        code, out, _ = self.run_app(["--home", str(self.home), "spool", "status"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["files"], 1)
        code, out, _ = self.run_app(["--home", str(self.home), "labels"])
        self.assertEqual(code, 0)
        labels = json.loads(out)["labels"]
        self.assertEqual([l["name"] for l in labels], ["Niura/Request", "Niura/Summary", "Niura/Daily"])
        code, out, _ = self.run_app(["--home", str(self.home), "spool", "purge"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["purged_events"], 1)
        code, out, _ = self.run_app(["--home", str(self.home), "spool", "status"])
        self.assertEqual(json.loads(out)["files"], 0)

    def test_spool_cleanup_via_app(self):
        cfg = Config.load(home=self.home)
        svc = NiuraService(cfg, transport=MockTransport())
        svc.spool.write("evt_cli_orphan", {"x": 1})
        code, out, _ = self.run_app(["--home", str(self.home), "spool", "cleanup", "--grace", "0"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["orphaned_removed"], 1)
        self.assertEqual(data["spool_files"], 0)

    def test_spool_cleanup_dry_run_via_app(self):
        cfg = Config.load(home=self.home)
        svc = NiuraService(cfg, transport=MockTransport())
        svc.spool.write("evt_cli_dry_orphan", {"x": 1})
        code, out, _ = self.run_app(["--home", str(self.home), "spool", "cleanup", "--grace", "0", "--dry-run"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["would_shred"], 1)
        self.assertEqual(data["orphaned_removed"], 0)
        self.assertEqual(data["spool_files"], 1)
        self.assertTrue(svc.spool.exists("evt_cli_dry_orphan.json"))
        code, out, _ = self.run_app(["--home", str(self.home), "spool", "cleanup", "--grace", "0"])
        self.assertEqual(code, 0)
        data2 = json.loads(out)
        self.assertFalse(data2["dry_run"])
        self.assertEqual(data2["orphaned_removed"], 1)
        self.assertEqual(data2["spool_files"], 0)

    def test_oauth_status_and_logout_via_app(self):
        token_path = Path(self.tmpdir) / "app-token.json"
        oauth.write_token(token_path, {"client_id": "a", "client_secret": "b", "refresh_token": "c"})
        env = dict(self.env)
        env["NIURA_OAUTH_TOKEN"] = str(token_path)
        with mock.patch.dict(os.environ, env, clear=False):
            code, out, _ = self.run_app(["--home", str(self.home), "oauth", "status"])
            self.assertEqual(code, 0)
            st = json.loads(out)
            self.assertTrue(st["ok"])
            self.assertEqual(st["mode"], "0o600")
            code, out, _ = self.run_app(["--home", str(self.home), "oauth", "logout"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["removed"])
            code, out, _ = self.run_app(["--home", str(self.home), "oauth", "status"])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out)["error"], "token_missing")


class AppDaemonLifecycleTests(AppCliTestBase):
    def test_start_status_panel_stop(self):
        started = False
        try:
            code, out, err = self.run_app(["--home", str(self.home), "start", "--wait", "10"])
            self.assertEqual(code, 0, out + err)
            res = json.loads(out)
            self.assertTrue(res["ok"])
            self.assertTrue(res["started"])
            started = True
            pid = res["pid"]
            self.assertGreater(pid, 0)
            self.assertEqual(res["version"], pkg_version)
            self.assertTrue((self.home / "run" / "niura-gmaild.pid").is_file())
            self.assertEqual(stat.S_IMODE(os.stat(self.home / "run" / "niura-gmaild.pid").st_mode), 0o600)

            code, out, _ = self.run_app(["--home", str(self.home), "status"])
            self.assertEqual(code, 0)
            status = json.loads(out)
            self.assertTrue(status["running"])
            self.assertEqual(status["pid"], pid)
            self.assertEqual(status["transport"], "mock")
            self.assertEqual(status["quota"]["limit"], 480)
            self.assertIn("/panel", status["panel"])

            code, out, _ = self.run_app(["--home", str(self.home), "panel"])
            self.assertEqual(code, 0)
            panel_url = json.loads(out)["panel"]
            with urllib.request.urlopen(panel_url, timeout=5) as resp:
                html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("Niura Gmail", html)

            code, out, _ = self.run_app(["--home", str(self.home), "stop"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["stopped"])
            started = False
            code, out, _ = self.run_app(["--home", str(self.home), "status"])
            self.assertFalse(json.loads(out)["running"])
        finally:
            if started:
                self.run_app(["--home", str(self.home), "stop"])

    def test_panel_without_daemon(self):
        code, out, _ = self.run_app(["--home", str(self.home), "panel"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["error"], "daemon_not_running")

    def test_quickstart_starts_daemon_and_prints_sample(self):
        started = False
        try:
            code, out, err = self.run_app(["--home", str(self.home), "quickstart", "--json", "--wait", "10"])
            self.assertEqual(code, 0, out + err)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertEqual(data["version"], pkg_version)
            self.assertTrue(data["home_writable"])
            self.assertTrue(data["daemon"]["running"])
            self.assertTrue(data["daemon"]["started"])
            self.assertEqual(data["daemon"]["version"], pkg_version)
            started = True
            self.assertTrue(data["panel"].endswith("/panel"))
            self.assertEqual(data["desktop_command"], "niura-gmail-desktop")
            self.assertEqual([c["name"] for c in data["checks"]], ["python", "home", "daemon"])
            self.assertTrue(all(c["ok"] for c in data["checks"]))
            self.assertEqual(data["sample_card"]["dedupe_key"], "quickstart-hello")
            self.assertIn("niura-gmail-ctl enqueue", data["sample_card"]["commands"][0])
            self.assertIn("niura-gmail-ctl flush", data["sample_card"]["commands"][1])
            with urllib.request.urlopen(data["panel"], timeout=5) as resp:
                self.assertEqual(resp.status, 200)
            code, out, _ = self.run_app(["--home", str(self.home), "quickstart", "--json"])
            self.assertEqual(code, 0)
            again = json.loads(out)
            self.assertTrue(again["daemon"]["running"])
            self.assertFalse(again["daemon"]["started"])
            code, out, _ = self.run_app(["--home", str(self.home), "stop"])
            self.assertEqual(code, 0)
            started = False
        finally:
            if started:
                self.run_app(["--home", str(self.home), "stop"])

    def test_quickstart_desktop_flag_launches_detached(self):
        class FakeProc:
            pid = 4242

        with mock.patch.dict(os.environ, {"DISPLAY": ":99"}, clear=False):
            with mock.patch("niura_gmail.app.subprocess.Popen", return_value=FakeProc()) as popen:
                code, out, err = self.run_app(["--home", str(self.home), "quickstart", "--json", "--no-start", "--desktop"])
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["desktop"]["requested"], True)
        self.assertEqual(data["desktop"]["available"], True)
        self.assertEqual(data["desktop"]["launched"], True)
        self.assertEqual(data["desktop"]["pid"], 4242)
        cmd = popen.call_args[0][0]
        self.assertIn("-m", cmd)
        self.assertIn("niura_gmail.desktop", cmd)
        self.assertIn("--home", cmd)
        self.assertIn(str(self.home), cmd)
        self.assertTrue(popen.call_args[1].get("start_new_session") or os.name == "nt")

    @staticmethod
    def _os_proxy(name: str):
        class _OsProxy:
            def __getattr__(self, item):
                return getattr(os, item)

        proxy = _OsProxy()
        proxy.name = name
        return proxy

    def test_desktop_launch_command_prefers_pythonw_on_windows(self):
        fake_dir = Path(self.tmpdir) / "win"
        fake_dir.mkdir()
        python_exe = fake_dir / "python.exe"
        python_exe.write_text("")
        pythonw_exe = fake_dir / "pythonw.exe"
        pythonw_exe.write_text("")
        with mock.patch.object(app_mod, "os", self._os_proxy("nt")), mock.patch.object(app_mod.sys, "executable", str(python_exe)):
            cmd = app_mod._desktop_launch_command("C:/niura-home")
        self.assertEqual(cmd, [str(pythonw_exe), "-m", "niura_gmail.desktop", "--home", "C:/niura-home"])

    def test_desktop_launch_command_falls_back_without_pythonw(self):
        fake_dir = Path(self.tmpdir) / "win-nopyw"
        fake_dir.mkdir()
        python_exe = fake_dir / "python.exe"
        python_exe.write_text("")
        with mock.patch.object(app_mod, "os", self._os_proxy("nt")), mock.patch.object(app_mod.sys, "executable", str(python_exe)):
            cmd = app_mod._desktop_launch_command("C:/niura-home")
        self.assertEqual(cmd[0], str(python_exe))

    def test_desktop_launch_command_keeps_python_on_posix(self):
        fake_dir = Path(self.tmpdir) / "posix"
        fake_dir.mkdir()
        python_exe = fake_dir / "python3"
        python_exe.write_text("")
        (fake_dir / "pythonw.exe").write_text("")
        with mock.patch.object(app_mod, "os", self._os_proxy("posix")), mock.patch.object(app_mod.sys, "executable", str(python_exe)):
            cmd = app_mod._desktop_launch_command("/home/u")
        self.assertEqual(cmd[0], str(python_exe))

    def test_quickstart_desktop_windows_launches_pythonw_without_console(self):
        class FakeProc:
            pid = 5151

        fake_dir = Path(self.tmpdir) / "win-quickstart"
        fake_dir.mkdir()
        python_exe = fake_dir / "python.exe"
        python_exe.write_text("")
        pythonw_exe = fake_dir / "pythonw.exe"
        pythonw_exe.write_text("")
        clean = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        with mock.patch.dict(os.environ, clean, clear=True):
            with mock.patch.object(app_mod, "os", self._os_proxy("nt")), mock.patch.object(app_mod.sys, "executable", str(python_exe)):
                with mock.patch("niura_gmail.app.subprocess.Popen", return_value=FakeProc()) as popen:
                    code, out, err = self.run_app(["--home", str(self.home), "quickstart", "--json", "--no-start", "--desktop"])
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["desktop"]["launched"])
        self.assertEqual(data["desktop"]["pid"], 5151)
        self.assertEqual(data["desktop"]["interpreter"], "pythonw.exe")
        cmd = popen.call_args[0][0]
        self.assertEqual(cmd[0], str(pythonw_exe))
        self.assertIn("niura_gmail.desktop", cmd)
        self.assertIn("creationflags", popen.call_args[1])
        self.assertNotIn("start_new_session", popen.call_args[1])

    def test_quickstart_desktop_no_display_fails(self):
        clean = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        with mock.patch.dict(os.environ, clean, clear=True):
            code, out, err = self.run_app(["--home", str(self.home), "quickstart", "--json", "--no-start", "--desktop"])
        self.assertEqual(code, 1, out + err)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"], "desktop_launch_failed")
        self.assertEqual(data["desktop"]["requested"], True)
        self.assertFalse(data["desktop"]["launched"])
        self.assertEqual(data["desktop"]["error"], "no_display")

    def test_quickstart_human_output_without_start(self):
        code, out, err = self.run_app(["--home", str(self.home), "quickstart", "--no-start"])
        self.assertEqual(code, 0, out + err)
        self.assertIn("Niura Gmail quickstart", out)
        self.assertIn("[ok] python", out)
        self.assertIn("[ok] home", out)
        self.assertIn("not running (--no-start)", out)
        self.assertIn("panel:", out)
        self.assertIn("niura-gmail-ctl enqueue", out)
        self.assertIn("niura-gmail-ctl flush", out)
        self.assertIn("Quickstart ready.", out)
        self.assertFalse((self.home / "run" / "niura-gmaild.pid").exists())


if __name__ == "__main__":
    unittest.main()


class ProfilesTests(TempDirTestCase):
    def test_profiles_create_list_and_env_resolution(self):
        root = Path(self.tmpdir) / "profiles"
        env = {"NIURA_PROFILES_DIR": str(root), "NIURA_HOME": "", "NIURA_PROFILE": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("NIURA_HOME", None)
            os.environ.pop("NIURA_PROFILE", None)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = app_mod.main(["profiles", "create", "work"])
            self.assertEqual(rc, 0)
            created = json.loads(buf.getvalue())
            self.assertTrue(created["ok"])
            self.assertEqual(Path(created["home"]), root / "work")
            self.assertEqual(stat.S_IMODE(os.stat(root / "work").st_mode), 0o700)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = app_mod.main(["profiles", "list"])
            self.assertEqual(rc, 0)
            listed = json.loads(buf.getvalue())
            self.assertEqual([p["name"] for p in listed["profiles"]], ["work"])
            cfg = Config.load(env={"NIURA_PROFILE": "work", "NIURA_PROFILES_DIR": str(root)})
            self.assertEqual(cfg.home, root / "work")
            self.assertEqual(cfg.profile, "work")
            explicit = Config.load(home=Path(self.tmpdir) / "explicit", env={"NIURA_PROFILE": "work", "NIURA_PROFILES_DIR": str(root), "NIURA_HOME": str(Path(self.tmpdir) / "explicit")})
            self.assertEqual(explicit.home, Path(self.tmpdir) / "explicit")
            self.assertEqual(explicit.profile, "work")

    def test_invalid_profile_rejected(self):
        with self.assertRaises(ValueError):
            Config.load(env={"NIURA_PROFILE": "../evil"})
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"NIURA_PROFILES_DIR": str(Path(self.tmpdir) / "profiles")}):
            with redirect_stdout(buf):
                rc = app_mod.main(["profiles", "create", "Bad Name"])
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(buf.getvalue())["error"], "invalid_profile")
