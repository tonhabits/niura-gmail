#!/usr/bin/env bash
# Audit ZDR + keamanan Niura Gmail di mesin lokal.
# Usage: ops/audit-zdr.sh [--marker "UNIK-STRING"] [--repo PATH]
# Exit 0 jika semua cek lulus; 1 jika ada temuan.
set -uo pipefail

NIURA_HOME="${NIURA_HOME:-$HOME/.capy/niura}"
REPO="${NIURA_REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
MARKER=""
while [ $# -gt 0 ]; do
  case "$1" in
    --marker) MARKER="${2:-}"; shift 2 ;;
    --repo) REPO="${2:-}"; shift 2 ;;
    *) echo "arg tak dikenal: $1" >&2; exit 2 ;;
  esac
done

fail=0
say() { printf '%s\n' "$*"; }
check() { # check <ok:0|1> <label> <detail>
  if [ "$1" = "0" ]; then say "PASS  $2 — $3"; else say "FAIL  $2 — $3"; fail=1; fi
}

say "== Niura ZDR & security audit =="
say "waktu: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
say "niura_home: $NIURA_HOME"
say "repo: $REPO"

# 1. Permission direktori & file rahasia
if [ -d "$NIURA_HOME" ]; then
  mode=$(stat -c '%a' "$NIURA_HOME")
  [ "$mode" = "700" ] && check 0 "dir ~/.capy/niura 0700" "mode=$mode" || check 1 "dir ~/.capy/niura 0700" "mode=$mode"
  for f in "$NIURA_HOME/token.json" "$NIURA_HOME/client_secret.json" "$NIURA_HOME/oauth_pending.json" "$NIURA_HOME/gmail-access.json" "$NIURA_HOME/router.env" "$NIURA_HOME/spool.key"; do
    [ -e "$f" ] || continue
    m=$(stat -c '%a' "$f")
    [ "$m" = "600" ] && check 0 "file rahasia 0600: $(basename "$f")" "mode=$m" || check 1 "file rahasia 0600: $(basename "$f")" "mode=$m"
  done
  if [ -d "$NIURA_HOME/spool" ]; then
    sm=$(stat -c '%a' "$NIURA_HOME/spool")
    [ "$sm" = "700" ] && check 0 "spool dir 0700" "mode=$sm" || check 1 "spool dir 0700" "mode=$sm"
    bad=$(find "$NIURA_HOME/spool" -type f ! -perm 600 2>/dev/null | wc -l)
    [ "$bad" = "0" ] && check 0 "file spool 0600" "semua 0600" || check 1 "file spool 0600" "$bad file bukan 0600"
    left=$(find "$NIURA_HOME/spool" -type f 2>/dev/null | wc -l)
    say "INFO  file spool tersisa: $left"
  else
    say "INFO  spool dir belum ada: $NIURA_HOME/spool"
  fi
else
  check 1 "dir ~/.capy/niura ada" "tidak ditemukan"
fi

# 2. Secret scan di repo (nilai nyata, bukan placeholder)
if [ -d "$REPO" ]; then
  pat='GOCSPX-[A-Za-z0-9_-]{8,}|ya29\.[A-Za-z0-9_-]{20,}|1//0[A-Za-z0-9_-]{20,}'
  hits=$(grep -rInE "$pat" "$REPO" --exclude-dir=.git --exclude-dir=__pycache__ 2>/dev/null || true)
  if [ -z "$hits" ]; then
    check 0 "secret scan repo" "tidak ada token/client_secret nyata"
  else
    check 1 "secret scan repo" "temuan: $(printf '%s' "$hits" | head -3 | cut -c1-120)"
  fi
  # file kredensial tidak boleh ter-commit
  tracked=$(git -C "$REPO" ls-files 2>/dev/null | grep -E '(^|/)(client_secret.*\.json|token\.json|oauth_pending\.json|\.env)$' || true)
  if [ -z "$tracked" ]; then
    check 0 "kredensial tidak ter-track git" "bersih"
  else
    check 1 "kredensial tidak ter-track git" "$tracked"
  fi
fi

# 3. Secret scan di log Niura + journal
LOGS=()
for f in "$HOME/.capy/autoloop/niura-uptime.log" "$HOME/.capy/autoloop/owner-mail.log"; do
  [ -f "$f" ] && LOGS+=("$f")
done
if [ ${#LOGS[@]} -gt 0 ]; then
  pat='GOCSPX-[A-Za-z0-9_-]{8,}|ya29\.[A-Za-z0-9_-]{20,}|1//0[A-Za-z0-9_-]{20,}|refresh_token["'"'"']?\s*[:=]\s*["'"'"'][A-Za-z0-9_/-]{10,}'
  lhits=$(grep -InE "$pat" "${LOGS[@]}" 2>/dev/null || true)
  if [ -z "$lhits" ]; then
    check 0 "secret scan log" "tidak ada token di log"
  else
    check 1 "secret scan log" "temuan: $(printf '%s' "$lhits" | head -3 | cut -c1-120)"
  fi
fi
if command -v journalctl >/dev/null 2>&1; then
  jhits=$(journalctl --user -u niura-gmaild.service --no-pager -n 5000 2>/dev/null | grep -E "$pat" | head -3 || true)
  if [ -z "$jhits" ]; then
    check 0 "secret scan journal niura-gmaild" "tidak ada token di journal"
  else
    check 1 "secret scan journal niura-gmaild" "temuan: $(printf '%s' "$jhits" | head -1 | cut -c1-120)"
  fi
fi

# 4. Marker konten: tidak boleh ada di disk/log setelah terkirim
if [ -n "$MARKER" ]; then
  mhits=$(grep -rIl --exclude-dir=app --exclude-dir=__pycache__ "$MARKER" "$NIURA_HOME" "$HOME/.capy/autoloop/niura-uptime.log" 2>/dev/null || true)
  if [ -z "$mhits" ]; then
    check 0 "marker konten '$MARKER' tidak ada di disk Niura/log" "bersih"
  else
    check 1 "marker konten '$MARKER' tidak ada di disk Niura/log" "$mhits"
  fi
  if command -v journalctl >/dev/null 2>&1; then
    jm=$(journalctl --user -u niura-gmaild.service --no-pager -n 5000 2>/dev/null | grep -F "$MARKER" | head -2 || true)
    if [ -z "$jm" ]; then
      check 0 "marker konten tidak ada di journal" "bersih"
    else
      check 1 "marker konten tidak ada di journal" "ditemukan di journal"
    fi
  fi
fi

# 5. SQLite hanya metadata (cek kolom tabel events memuat kolom konten mentah)
for db in "$NIURA_HOME/queue.db" "$NIURA_HOME/niura.db" "$NIURA_HOME/niura-queue.db"; do
  [ -f "$db" ] || continue
  if command -v sqlite3 >/dev/null 2>&1; then
    cols=$(sqlite3 "$db" ".schema" 2>/dev/null || true)
  else
    cols=$(python3 - "$db" <<'PYEOF'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
for name, in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
    print("CREATE TABLE %s (%s)" % (name, ", ".join(r[1] for r in con.execute("PRAGMA table_info(%s)" % name))))
PYEOF
)
  fi
  if [ -n "$cols" ]; then
    bad=$(printf '%s' "$cols" | grep -iE '(^|[ ,(])(html|body|text_body|raw_payload|content|mime)([ ,)]|$)' || true)
    if [ -z "$bad" ]; then
      check 0 "skema SQLite $(basename "$db") tanpa kolom konten mentah" "metadata saja"
    else
      say "INFO  skema $(basename "$db") memuat kolom: $(printf '%s' "$bad" | tr '\n' ' ' | cut -c1-160)"
    fi
  fi
done

say "== hasil: $([ "$fail" = "0" ] && echo PASS || echo FAIL) =="
exit "$fail"
