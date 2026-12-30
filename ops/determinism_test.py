#!/usr/bin/env python3
"""Uji determinisme Niura Gmail (stdlib only).

Dua mode:

1. --build : build rilis dua kali (tools/build_release.py) dari tree yang sama
   dengan SOURCE_DATE_EPOCH tetap ke dua direktori terpisah, lalu bandingkan
   sha256 setiap artefak. Lulus bila byte-identik.

2. --run : jalankan skenario identik dua kali secara in-process (NiuraService +
   SimClock tetap + MockTransport, home sementara terpisah), lalu bandingkan:
   - email yang dirender (subject/html/text) byte-identik?
   - baris DB (metadata) byte-identik?
   - audit.log byte-identik?
   - spool kosong setelah kirim?
   Dilaporkan dua tingkat: RAW (apa adanya) dan NORMALIZED (id evt_/bat_ dan
   timestamp audit dinormalisasi) supaya jelas apakah bedanya hanya ID acak.

Contoh:
  python3 ops/determinism_test.py --build
  python3 ops/determinism_test.py --run --events 40
  python3 ops/determinism_test.py --build --run --json
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_EPOCH = 1767225600  # 2026-01-01T00:00:00Z
ID_RE = re.compile(r"\b(evt|bat)_[0-9a-f]{8,32}\b")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_build(epoch, version=None):
    tmp = tempfile.mkdtemp(prefix="niura-det-build-")
    results = {}
    try:
        outs = []
        for i in (1, 2):
            out = os.path.join(tmp, "out%d" % i)
            cmd = [sys.executable, str(ROOT / "tools" / "build_release.py"), "--out", out]
            if version:
                cmd += ["--version", version]
            env = dict(os.environ)
            env["SOURCE_DATE_EPOCH"] = str(epoch)
            r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT), env=env)
            if r.returncode != 0:
                return {"ok": False, "error": "build %d gagal: %s" % (i, (r.stderr or r.stdout)[-300:])}
            outs.append(out)
        files = sorted(os.listdir(outs[0]))
        artifacts = []
        all_ok = True
        for name in files:
            a = sha256_file(os.path.join(outs[0], name))
            b_path = os.path.join(outs[1], name)
            b = sha256_file(b_path) if os.path.isfile(b_path) else None
            same = a == b
            all_ok = all_ok and same
            artifacts.append({"name": name, "sha256_run1": a, "sha256_run2": b, "identical": same})
        results = {"ok": all_ok, "source_date_epoch": epoch, "artifacts": artifacts}
        # cek tambahan: mtime file tidak memengaruhi hasil? ubah mtime salinan tree tidak dilakukan di sini.
        return results
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class FixedClock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def deterministic_scenario(events, seed_time):
    from niura_gmail.config import Config
    from niura_gmail.service import NiuraService
    from niura_gmail.transport import MockTransport

    tmp = tempfile.mkdtemp(prefix="niura-det-run-")
    home = Path(tmp) / "home"
    home.mkdir(parents=True, mode=0o700)
    clock = FixedClock(seed_time)
    transport = MockTransport()
    cfg = Config.load(
        home=home,
        env={
            "NIURA_HOME": str(home),
            "NIURA_TRANSPORT": "mock",
            "NIURA_MAIL_ENV": str(Path(tmp) / "no.env"),
            "NIURA_TICK_SECONDS": "1",
        },
    )
    svc = NiuraService(cfg, transport=transport, clock=clock)
    for i in range(events):
        payload = {
            "sender": "Capy Agent · determinism",
            "kind": "request" if i % 3 == 0 else "summary",
            "title": "Event %d" % i,
            "text": "Isi tetap untuk event %d" % i,
            "options": [
                {"title": "Opsi A", "detail": "detail A", "recommend": True},
                {"title": "Opsi B", "detail": "detail B"},
            ],
            "recommendation": "Opsi A",
            "dedupe_key": "det-%d" % i,
        }
        svc.enqueue(payload, now=clock())
        clock.advance(1)
    clock.advance(5)
    svc.process_once(now=clock())
    # snapshot output
    sent = list(transport.sent)
    con = sqlite3.connect(str(home / "queue.db"))
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM events ORDER BY dedupe_key")]
    con.close()
    audit_path = home / "audit.log"
    audit = audit_path.read_bytes() if audit_path.exists() else b""
    spool_files = sorted(p.name for p in (home / "spool").iterdir()) if (home / "spool").is_dir() else []
    result = {
        "sent_count": len(sent),
        "sent": sent,
        "rows": rows,
        "audit_sha256": hashlib.sha256(audit).hexdigest(),
        "audit_text": audit.decode("utf-8", "replace"),
        "spool_files": spool_files,
    }
    shutil.rmtree(tmp, ignore_errors=True)
    return result


def normalize(result):
    out = json.loads(json.dumps(result))
    for m in out.get("sent", []):
        for k in ("subject", "html", "text"):
            if isinstance(m.get(k), str):
                m[k] = ID_RE.sub(r"\1_<id>", m[k])
    for row in out.get("rows", []):
        for k, v in list(row.items()):
            if isinstance(v, str):
                row[k] = ID_RE.sub(r"\1_<id>", v)
        if row.get("id"):
            row["id"] = ID_RE.sub(r"\1_<id>", str(row["id"]))
    out["audit_text"] = ID_RE.sub(r"\1_<id>", out.get("audit_text", ""))
    out["audit_text"] = re.sub(r'"ts":"[^"]+"', '"ts":"<ts>"', out["audit_text"])
    out["spool_files"] = [ID_RE.sub(r"\1_<id>", n) for n in out.get("spool_files", [])]
    return out


def compare(a, b):
    diffs = []
    if a["sent_count"] != b["sent_count"]:
        diffs.append("sent_count %s != %s" % (a["sent_count"], b["sent_count"]))
    for i, (ma, mb) in enumerate(zip(a["sent"], b["sent"])):
        for k in ("subject", "html", "text"):
            if ma.get(k) != mb.get(k):
                diffs.append("sent[%d].%s differs (len %s vs %s)" % (
                    i, k, len(str(ma.get(k))), len(str(mb.get(k)))))
                break
        if len(diffs) > 8:
            break
    if a["rows"] != b["rows"]:
        for ra, rb in zip(a["rows"], b["rows"]):
            for k in ra:
                if ra.get(k) != rb.get(k):
                    diffs.append("row %s.%s: %r != %r" % (ra.get("dedupe_key"), k, ra.get(k), rb.get(k)))
                    break
            if len(diffs) > 12:
                break
    if a["audit_sha256"] != b["audit_sha256"]:
        diffs.append("audit.log differs")
    if a["spool_files"] != b["spool_files"]:
        diffs.append("spool_files differ")
    return diffs


def run_determinism(events, seed_time):
    a = deterministic_scenario(events, seed_time)
    b = deterministic_scenario(events, seed_time)
    raw_diffs = compare(a, b)
    na, nb = normalize(a), normalize(b)
    norm_diffs = compare(na, nb)
    return {
        "ok_raw": not raw_diffs,
        "ok_normalized": not norm_diffs,
        "events": events,
        "seed_time": seed_time,
        "sent_emails": a["sent_count"],
        "raw_diffs": raw_diffs[:15],
        "normalized_diffs": norm_diffs[:15],
        "spool_files_after": len(a["spool_files"]),
        "audit_bytes": len(a["audit_text"]),
    }


def main():
    ap = argparse.ArgumentParser(description="Uji determinisme build & run Niura Gmail")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--events", type=int, default=40)
    ap.add_argument("--epoch", type=int, default=DEFAULT_EPOCH)
    ap.add_argument("--version", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not args.build and not args.run:
        args.build = args.run = True
    report = {}
    if args.build:
        report["build"] = run_build(args.epoch, args.version)
    if args.run:
        report["run"] = run_determinism(args.events, args.epoch)
    ok = True
    if "build" in report:
        ok = ok and report["build"].get("ok", False)
    if "run" in report:
        ok = ok and report["run"].get("ok_raw", False)
    report["ok"] = ok
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("== determinism report ==")
        if "build" in report:
            b = report["build"]
            print("build identical:", b.get("ok"), "| SOURCE_DATE_EPOCH=%s" % b.get("source_date_epoch"))
            for a in b.get("artifacts", []):
                print("  %-55s %s" % (a["name"], "SAME" if a["identical"] else "DIFF"))
        if "run" in report:
            r = report["run"]
            print("run raw identical:", r["ok_raw"], "| normalized identical:", r["ok_normalized"],
                  "| emails:", r["sent_emails"], "| spool:", r["spool_files_after"])
            for d in r["raw_diffs"][:8]:
                print("  raw diff:", d)
            for d in r["normalized_diffs"][:8]:
                print("  norm diff:", d)
        print("overall:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
