#!/usr/bin/env python3
"""Load test + ZDR marker check for niura-gmaild (stdlib only).

Menjalankan daemon terpisah dengan transport `mock` di home sementara (tidak
mengirim email nyata, tidak menyentuh antrean produksi), lalu:

  - burst: 100 event dikirim paralel, ukur latensi (p50/p95/max) & throughput enqueue
  - simulasi hari sibuk: total N event (default 1500) -> flush sampai habis
  - ukur throughput kirim (event/s, email/s), memori RSS daemon, ukuran antrean,
    efektivitas batching (event per email), dan statistik durasi tick worker
    (`worker_tick`: samples/max_s/p95_s/mean_s, sampling `/v1/status`)
  - verifikasi ZDR: penanda unik tidak boleh tersisa di spool, audit.log, SQLite,
    maupun log daemon setelah event terkirim

Contoh:
  python3 ops/load_test.py --events 1500 --burst 100 --daily-limit 480
  python3 ops/load_test.py --events 1500 --burst 100 --daily-limit 480 --force-batch
  python3 ops/load_test.py --workspace   # daily-limit 2000
"""
import argparse
import json
import math
import os
import shutil
import signal
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARKER = "ZDR-PROBE-" + os.urandom(6).hex().upper()


def http(url, payload=None, timeout=30.0):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"} if data else {}
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, json.loads(body) if body else {}, time.monotonic() - t0
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"raw": body[:200]}
        return e.code, parsed, time.monotonic() - t0


def pct(values, p):
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1))))
    return round(s[idx], 4)


def tick_stats(samples):
    vals = []
    for s in samples or []:
        if isinstance(s, bool) or not isinstance(s, (int, float)):
            continue
        if not math.isfinite(float(s)):
            continue
        vals.append(float(s))
    if not vals:
        return {"samples": 0, "max_s": None, "p95_s": None, "mean_s": None}
    ordered = sorted(vals)
    return {
        "samples": len(vals),
        "max_s": round(ordered[-1], 4),
        "p95_s": round(pct(ordered, 95), 4),
        "mean_s": round(sum(vals) / len(vals), 4),
    }


def rss_kb(pid):
    try:
        with open("/proc/%d/status" % pid, encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return None


def wait_health(base, proc, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("daemon exited early rc=%s" % proc.returncode)
        try:
            st, body, _ = http(base + "/healthz", timeout=2.0)
            if st == 200 and body.get("ok"):
                return body
        except Exception:
            pass
        time.sleep(0.15)
    raise RuntimeError("daemon did not become healthy in %.1fs" % timeout)


def event_payload(i, marker):
    return {
        "sender": "Capy Agent · loadtest",
        "kind": "summary" if i % 5 else "request",
        "title": "Load test event %d" % i,
        "text": "Marker: %s event=%d body=%s" % (marker, i, "x" * 200),
        "dedupe_key": "load-%d-%d" % (i, os.getpid()),
    }


def scenario(args):
    tmp = tempfile.mkdtemp(prefix="niura-load-")
    home = os.path.join(tmp, "home")
    os.makedirs(home, mode=0o700, exist_ok=True)
    port = args.port
    base = "http://127.0.0.1:%d" % port
    env = dict(os.environ)
    env.update({
        "NIURA_HOME": home,
        "NIURA_TRANSPORT": "mock",
        "NIURA_TICK_SECONDS": "0.25",
        "NIURA_DAILY_LIMIT": str(args.daily_limit),
        "NIURA_BATCH_MAX": str(args.batch_max),
        "NIURA_BATCH_RESERVE": str(args.batch_reserve),
        "NIURA_MAIL_ENV": os.path.join(tmp, "no-mail.env"),
    })
    if args.force_batch:
        env["NIURA_FORCE_BATCH"] = "1"
    key_path = ""
    if getattr(args, "spool_key", False):
        key_path = os.path.join(tmp, "spool.key")
        with open(key_path, "w", encoding="ascii") as kf:
            kf.write(os.urandom(32).hex() + "\n")
        os.chmod(key_path, 0o600)
        env["NIURA_SPOOL_KEY_FILE"] = key_path
    elif env.get("NIURA_SPOOL_KEY_FILE"):
        key_path = env["NIURA_SPOOL_KEY_FILE"]
    encrypted_mode = bool(key_path)
    log_path = os.path.join(tmp, "daemon.log")
    logf = open(log_path, "wb")
    cmd = [sys.executable, os.path.join(ROOT, "bin", "niura-gmaild"),
           "--home", home, "--port", str(port), "--transport", "mock"]
    proc = subprocess.Popen(cmd, env=env, stdout=logf, stderr=subprocess.STDOUT, cwd=ROOT)
    report = {
        "marker": MARKER,
        "config": {
            "events": args.events,
            "burst": args.burst,
            "daily_limit": args.daily_limit,
            "batch_max": args.batch_max,
            "batch_reserve": args.batch_reserve,
            "force_batch": args.force_batch,
            "port": port,
            "spool_key": encrypted_mode,
        },
    }
    try:
        wait_health(base, proc)
        report["rss_kb_idle"] = rss_kb(proc.pid)
        tick_samples = []
        tick_stop = threading.Event()

        def _sample_ticks():
            while not tick_stop.is_set():
                try:
                    _, cur, _ = http(base + "/v1/status", timeout=5.0)
                    v = (cur.get("worker") or {}).get("last_tick_duration_s")
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        tick_samples.append(float(v))
                except Exception:
                    pass
                tick_stop.wait(max(0.05, args.tick_sample_interval))

        tick_thread = threading.Thread(target=_sample_ticks, daemon=True)
        tick_thread.start()

        # ---- Phase 1: burst enqueue (parallel) ----
        burst_n = min(args.burst, args.events)
        payloads = [event_payload(i, MARKER) for i in range(burst_n)]
        lat = []
        codes = {}
        lock = threading.Lock()

        def post(p):
            try:
                st, body, dt = http(base + "/v1/send", p)
            except Exception:
                st, dt = 0, 0.0
            with lock:
                lat.append(dt)
                codes[st] = codes.get(st, 0) + 1
            return st

        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
            list(ex.map(post, payloads))
        burst_wall = time.monotonic() - t0
        report["burst"] = {
            "count": burst_n,
            "wall_s": round(burst_wall, 3),
            "enqueue_per_s": round(burst_n / burst_wall, 1) if burst_wall > 0 else None,
            "latency_ms": {
                "p50": round(pct(lat, 50) * 1000, 1),
                "p95": round(pct(lat, 95) * 1000, 1),
                "max": round(max(lat) * 1000, 1),
            },
            "http_codes": codes,
        }

        # ---- Phase 2: remaining events (simulate rest of busy day) ----
        total_enqueued = burst_n
        remaining = args.events - burst_n
        chunk = 100
        phase2_codes = {}
        while remaining > 0:
            n = min(chunk, remaining)
            batch = [event_payload(total_enqueued + j, MARKER) for j in range(n)]
            def _post2(p):
                try:
                    return http(base + "/v1/send", p)[0]
                except Exception:
                    return 0
            with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
                for code in ex.map(_post2, batch):
                    phase2_codes[str(code)] = phase2_codes.get(str(code), 0) + 1
            total_enqueued += n
            remaining -= n
            # backpressure: tunggu antrean turun sebelum chunk berikutnya
            if args.pace:
                wait_until = time.time() + args.pace_timeout
                while time.time() < wait_until:
                    try:
                        _, cur, _ = http(base + "/v1/status", timeout=5.0)
                        if cur.get("queue", {}).get("pending", 0) <= args.pace_floor:
                            break
                        qq = cur.get("quota", {})
                        if qq.get("exhausted") or qq.get("remaining", 1) <= 0:
                            break
                    except Exception:
                        pass
                    time.sleep(0.2)

        st, before, _ = http(base + "/v1/status")
        report["phase2"] = {"http_codes": phase2_codes}
        report["after_enqueue"] = {
            "queue": before.get("queue", {}).get("by_status"),
            "spool_files": before.get("spool_files"),
            "rss_kb": rss_kb(proc.pid),
        }

        # ---- Phase 3: flush/drain ----
        sent_emails = 0
        sent_events = 0
        digest_emails = 0
        flush_calls = 0
        first_drain_s = None
        t0 = time.monotonic()
        drain_deadline = t0 + args.drain_timeout
        last_pending = None
        stalled = 0
        while time.monotonic() < drain_deadline:
            st, res, _ = http(base + "/v1/flush", {"max_batches": 500}, timeout=60.0)
            flush_calls += 1
            if st == 200:
                sent_emails += res.get("sent_emails", 0)
                sent_events += res.get("sent_events", 0)
                digest_emails += res.get("digest_emails", 0)
            st2, cur, _ = http(base + "/v1/status", timeout=10.0)
            pending = cur.get("queue", {}).get("pending", 0)
            last_pending = pending
            if pending == 0 and first_drain_s is None:
                first_drain_s = time.monotonic() - t0
            q = cur.get("quota", {})
            if pending == 0:
                stalled += 1 if (st == 200 and res.get("sent_emails", 0) == 0) else 0
                if stalled >= 2:
                    break
            elif q.get("exhausted") or q.get("remaining", 1) <= 0:
                # kuota habis: sisa event menunggu jendela berikutnya
                stalled += 1
                if stalled >= 2:
                    break
            else:
                stalled = 0
            if flush_calls >= args.max_flush_calls:
                break
        drain_s = time.monotonic() - t0

        st, after, _ = http(base + "/v1/status")
        tick_stop.set()
        tick_thread.join(timeout=2.0)
        report["worker_tick"] = tick_stats(tick_samples)
        report["worker_tick"]["interval_s"] = args.tick_sample_interval
        report["drain"] = {
            "duration_s": round(drain_s, 3),
            "first_drain_s": round(first_drain_s, 3) if first_drain_s is not None else None,
            "flush_calls": flush_calls,
            "sent_emails": sent_emails,
            "sent_events": sent_events,
            "digest_emails": digest_emails,
            "events_per_email": round(sent_events / sent_emails, 2) if sent_emails else None,
            "throughput_events_per_s": round(sent_events / drain_s, 1) if drain_s > 0 else None,
            "throughput_emails_per_s": round(sent_emails / drain_s, 1) if drain_s > 0 else None,
            "pending_after": last_pending,
        }
        report["after_drain"] = {
            "queue": after.get("queue", {}).get("by_status"),
            "quota": after.get("quota"),
            "spool_files": after.get("spool_files"),
            "rss_kb": rss_kb(proc.pid),
            "rss_peak_note": "VmRSS saat idle (daemon mock; payload di memori transport)",
        }
        if last_pending:
            # quota exhausted: report how many sent before budget ran out
            report["drain"]["note"] = (
                "sisa %d event menunggu jendela kuota berikutnya (batas %d email/hari)" % (last_pending, args.daily_limit)
            )

        # ---- Phase 4: ZDR marker check ----
        hits = {}
        spool_dir = os.path.join(home, "spool")
        spool_left = os.listdir(spool_dir) if os.path.isdir(spool_dir) else []
        hits["spool_files"] = spool_left
        for fname in ("audit.log", "queue.db", "queue.db-wal", "queue.db-shm"):
            p = os.path.join(home, fname)
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    hits[fname] = MARKER.encode() in f.read()
        with open(log_path, "rb") as f:
            dlog = f.read()
        hits["daemon_log"] = MARKER.encode() in dlog
        # spool yang tersisa hanya boleh milik event yang belum terkirim (deferred/queued)
        pending_spool = set()
        try:
            con = sqlite3.connect(os.path.join(home, "queue.db"))
            for row in con.execute(
                "SELECT spool_name FROM events WHERE status IN ('queued','deferred') AND spool_name IS NOT NULL"
            ):
                pending_spool.add(row[0])
            con.close()
        except Exception:
            pass
        unexpected_spool = [n for n in spool_left if n not in pending_spool]
        # SQLite schema: no content columns
        try:
            con = sqlite3.connect(os.path.join(home, "queue.db"))
            cols = [r[1] for r in con.execute("PRAGMA table_info(events)")]
            con.close()
            hits["events_columns"] = cols
        except Exception as e:
            hits["events_columns_error"] = str(e)
        spool_encrypted = after.get("spool_encrypted") is True
        spool_exts = sorted({os.path.splitext(n)[1] or "(none)" for n in spool_left})
        spool_magic_ok = True
        for name in spool_left:
            with open(os.path.join(spool_dir, name), "rb") as sf:
                if not sf.read(8) == b"NIURAENC1":
                    spool_magic_ok = False
        enc_ok = True
        if encrypted_mode:
            enc_ok = spool_encrypted and all(n.endswith(".enc") for n in spool_left) and spool_magic_ok
        elif spool_encrypted:
            enc_ok = False
        report["encryption"] = {
            "configured": encrypted_mode,
            "spool_encrypted": spool_encrypted,
            "spool_extensions": spool_exts,
            "spool_magic_ok": spool_magic_ok if spool_left else None,
            "pass": enc_ok,
        }
        report["zdr"] = {
            "marker_in_audit": hits.get("audit.log"),
            "marker_in_db": hits.get("queue.db") or hits.get("queue.db-wal") or hits.get("queue.db-shm"),
            "marker_in_daemon_log": hits.get("daemon_log"),
            "spool_files_after_drain": len(hits.get("spool_files") or []),
            "spool_files_for_pending": len(pending_spool),
            "spool_files_unexpected": unexpected_spool[:5],
            "events_columns": hits.get("events_columns"),
            "encrypted": encrypted_mode,
            "spool_encrypted": spool_encrypted,
            "pass": (
                not hits.get("audit.log")
                and not (hits.get("queue.db") or hits.get("queue.db-wal") or hits.get("queue.db-shm"))
                and not hits.get("daemon_log")
                and len(unexpected_spool) == 0
                and enc_ok
            ),
            "note": "spool hanya berisi payload event yang belum terkirim (deferred/queued); "
                    "setelah status=sent file di-shred (zero-fill + fsync + unlink).",
        }
    finally:
        try:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        logf.close()
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            report["kept_tmp"] = tmp
    return report


def main():
    ap = argparse.ArgumentParser(description="Niura Gmail load test + ZDR marker check")
    ap.add_argument("--events", type=int, default=1500)
    ap.add_argument("--burst", type=int, default=100)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--daily-limit", type=int, default=480)
    ap.add_argument("--batch-max", type=int, default=8)
    ap.add_argument("--batch-reserve", type=int, default=60)
    ap.add_argument("--force-batch", action="store_true")
    ap.add_argument("--workspace", action="store_true", help="daily-limit 2000 (Google Workspace)")
    ap.add_argument("--port", type=int, default=8792)
    ap.add_argument("--drain-timeout", type=float, default=120.0)
    ap.add_argument("--pace", action="store_true", default=True)
    ap.add_argument("--no-pace", dest="pace", action="store_false")
    ap.add_argument("--pace-floor", type=int, default=20)
    ap.add_argument("--pace-timeout", type=float, default=30.0)
    ap.add_argument("--max-flush-calls", type=int, default=60)
    ap.add_argument("--spool-key", action="store_true", help="run with an isolated 0600 NIURA_SPOOL_KEY_FILE (encrypted spool)")
    ap.add_argument("--tick-sample-interval", type=float, default=0.25, help="poll interval (s) for worker.last_tick_duration_s stats")
    ap.add_argument("--out", default=None)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    if args.workspace:
        args.daily_limit = 2000
    rep = scenario(args)
    text = json.dumps(rep, indent=2)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0 if rep.get("zdr", {}).get("pass") else 1


if __name__ == "__main__":
    sys.exit(main())
