#!/usr/bin/env python3
"""Verifikasi paket rilis Niura Gmail (Linux .tar.gz + Windows .zip).

Cek:
  - 4 aset ada + sha256 cocok
  - tar: entri relatif (tanpa `..`/absolut), file wajib ada, mode bin/* 0755,
    tidak ada secret nyata, mtime seragam (indikasi deterministik)
  - zip: semua path memakai '/', tidak ada backslash, file wajib ada
  - ekstrak tar -> jalankan `bin/niura-gmaild --version` dan `bin/niura-gmail-ctl --help`
  - (opsional) cek tidak ada konten secret di dalam arsip

Pemakaian:
  python3 ops/verify_release.py --version 1.1.0 --download
  python3 ops/verify_release.py --version 1.1.0 --dir /path/arsip
  python3 ops/verify_release.py --version 1.1.0 --download --json
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

SECRET_RE = re.compile(rb"GOCSPX-[A-Za-z0-9_-]{8,}|ya29\.[A-Za-z0-9_-]{20,}|1//0[A-Za-z0-9_-]{20,}")
REQUIRED_TAR = [
    "bin/niura-gmaild",
    "bin/niura-gmail-ctl",
    "niura_gmail/__init__.py",
    "README.md",
    "LICENSE",
    "docs/ARCHITECTURE.md",
    "ops/niura-healthcheck.py",
    "tools/build_release.py",
]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_archive_common(name, data, expected_version):
    issues = []
    hits = SECRET_RE.findall(data)
    if hits:
        issues.append("pola secret ditemukan di %s" % name)
    return issues


def verify(version, archive_dir, download):
    tmp = tempfile.mkdtemp(prefix="niura-relcheck-")
    report = {"version": version, "ok": True, "issues": [], "assets": {}}
    try:
        if download:
            dl = Path(tmp) / "dl"
            dl.mkdir()
            r = subprocess.run(
                ["gh", "release", "download", "v%s" % version, "-R", "tonhabits/niura-gmail", "-D", str(dl)],
                capture_output=True, text=True,
            )
            if r.returncode != 0:
                report["issues"].append("download gagal: %s" % (r.stderr.strip()[:200] or r.stdout.strip()[:200]))
                report["ok"] = False
                return report
            archive_dir = str(dl)
        base = "niura-gmail-%s" % version
        linux = os.path.join(archive_dir, base + "-linux-x86_64.tar.gz")
        win = os.path.join(archive_dir, base + "-windows-x86_64.zip")
        for path in (linux, win):
            if not os.path.isfile(path):
                report["issues"].append("aset hilang: %s" % os.path.basename(path))
                report["ok"] = False
        if not report["ok"]:
            return report
        for path in (linux, win):
            name = os.path.basename(path)
            digest = sha256_file(path)
            sha_file = path + ".sha256"
            rec = {"sha256": digest, "bytes": os.path.getsize(path)}
            if os.path.isfile(sha_file):
                text = open(sha_file, encoding="utf-8").read().strip()
                parts = text.split()
                rec["sha256_file_ok"] = bool(parts and parts[0] == digest)
                if not rec["sha256_file_ok"]:
                    report["issues"].append("sha256 mismatch untuk %s" % name)
            else:
                rec["sha256_file_ok"] = False
                report["issues"].append("file .sha256 hilang untuk %s" % name)
            report["assets"][name] = rec

        # ---- tar ----
        tar_issues = []
        mtimes = set()
        modes = {}
        names = []
        with tarfile.open(linux, "r:gz") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                names.append(m.name)
                mtimes.add(m.mtime)
                modes[m.name] = m.mode
                if m.name.startswith("/") or ".." in m.name.split("/"):
                    tar_issues.append("path tidak aman: %s" % m.name)
                if m.size > 0:
                    fh = tf.extractfile(m)
                    data = fh.read() if fh else b""
                    if SECRET_RE.search(data):
                        tar_issues.append("secret pattern di %s" % m.name)
        prefix = base + "/"
        for req in REQUIRED_TAR:
            if prefix + req not in names:
                tar_issues.append("file wajib hilang di tar: %s" % req)
        for n in names:
            if n.startswith(prefix + "bin/") and modes.get(n, 0) & 0o111 == 0:
                tar_issues.append("bin tidak executable: %s (mode %o)" % (n, modes.get(n, 0)))
        report["tar"] = {
            "entries": len(names),
            "uniform_mtime": len(mtimes) == 1,
            "mtimes": sorted(mtimes)[:3],
            "issues": tar_issues[:10],
        }
        report["issues"].extend(tar_issues[:10])

        # ---- zip ----
        zip_issues = []
        znames = []
        with zipfile.ZipFile(win) as zf:
            for zi in zf.infolist():
                if zi.is_dir():
                    continue
                znames.append(zi.filename)
                if "\\" in zi.filename:
                    zip_issues.append("backslash di zip: %s" % zi.filename)
                if zi.filename.startswith("/") or ".." in zi.filename.split("/"):
                    zip_issues.append("path tidak aman di zip: %s" % zi.filename)
                if zi.file_size > 0 and zi.file_size < 2_000_000:
                    data = zf.read(zi)
                    if SECRET_RE.search(data):
                        zip_issues.append("secret pattern di zip: %s" % zi.filename)
        for req in REQUIRED_TAR:
            if prefix + req not in znames:
                zip_issues.append("file wajib hilang di zip: %s" % req)
        report["zip"] = {"entries": len(znames), "issues": zip_issues[:10]}
        report["issues"].extend(zip_issues[:10])

        # ---- extract + run ----
        ex = Path(tmp) / "extract"
        ex.mkdir()
        with tarfile.open(linux, "r:gz") as tf:
            try:
                tf.extractall(ex, filter="data")
            except TypeError:
                tf.extractall(ex)
        root = ex / base
        run = {}
        for cmd, key in (
            ([str(root / "bin" / "niura-gmaild"), "--version"], "daemon_version"),
            ([str(root / "bin" / "niura-gmail-ctl"), "--help"], "ctl_help_rc"),
        ):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=str(root))
                if key == "daemon_version":
                    run[key] = (r.stdout or r.stderr).strip()
                    if version not in run[key]:
                        report["issues"].append("versi daemon %r tidak memuat %s" % (run[key], version))
                else:
                    run[key] = r.returncode
                    if r.returncode != 0:
                        report["issues"].append("niura-gmail-ctl --help exit %s" % r.returncode)
            except Exception as e:
                report["issues"].append("%s gagal: %s" % (key, e))
        report["run"] = run
        report["ok"] = not report["issues"]
        return report
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="Verifikasi rilis Niura Gmail")
    ap.add_argument("--version", required=True)
    ap.add_argument("--dir", default=None)
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    rep = verify(args.version, args.dir, args.download)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print("== verify release v%s: %s ==" % (args.version, "PASS" if rep["ok"] else "FAIL"))
        for k, v in rep.get("assets", {}).items():
            print("asset %s bytes=%s sha256=%s sha_file_ok=%s" % (k, v["bytes"], v["sha256"][:16], v.get("sha256_file_ok")))
        if "tar" in rep:
            print("tar entries=%s uniform_mtime=%s" % (rep["tar"]["entries"], rep["tar"]["uniform_mtime"]))
        if "zip" in rep:
            print("zip entries=%s" % rep["zip"]["entries"])
        if "run" in rep:
            print("run:", rep["run"])
        for i in rep["issues"]:
            print("ISSUE:", i)
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
