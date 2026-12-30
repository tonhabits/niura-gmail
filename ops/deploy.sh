#!/usr/bin/env bash
# Deploy / update Niura Gmail on instabox (systemd user units, 127.0.0.1:8790).
# Usage: ops/deploy.sh [--no-sync]
#   --no-sync  pakai checkout repo saat ini sebagai app dir (default: sync main ke ~/.capy/niura/app)
set -euo pipefail

NIURA_HOME="${NIURA_HOME:-$HOME/.capy/niura}"
APP="$NIURA_HOME/app"
REPO="${NIURA_REPO:-https://github.com/tonhabits/niura-gmail.git}"
UNIT_DIR="$HOME/.config/systemd/user"
BIN_DIR="$HOME/.capy/bin"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_REPO="$(cd "$SCRIPT_DIR/.." && pwd)"

NO_SYNC=0
[ "${1:-}" = "--no-sync" ] && NO_SYNC=1

mkdir -p "$NIURA_HOME" "$NIURA_HOME/spool" "$UNIT_DIR" "$BIN_DIR"
chmod 700 "$NIURA_HOME" "$NIURA_HOME/spool"

if [ ! -f "$NIURA_HOME/router.env" ]; then
  cat > "$NIURA_HOME/router.env" <<'ENVEOF'
# Niura Gmail inbound router webhook (0600). Isi URL incoming webhook Router HOME-9:
# NIURA_ROUTER_WEBHOOK=https://api.capy.ai/webhooks/automations/<secret>
# URL adalah kredensial — jangan commit/di log. Poller inbound nonaktif bila kosong.
ENVEOF
  chmod 600 "$NIURA_HOME/router.env"
fi

if [ "$NO_SYNC" = "0" ]; then
  if [ -d "$APP/.git" ]; then
    git -C "$APP" fetch --quiet origin main
    git -C "$APP" reset --hard --quiet origin/main
  elif [ -e "$APP" ] && [ ! -L "$APP" ]; then
    echo "deploy: $APP ada tapi bukan clone git; hapus manual dulu" >&2
    exit 1
  else
    rm -f "$APP"
    git clone --quiet --depth 1 "$REPO" "$APP"
  fi
  SRC_REPO="$APP"
else
  if [ -e "$APP" ] && [ ! -L "$APP" ]; then
    echo "deploy: $APP sudah ada (clone); --no-sync dilewati" >&2
  else
    ln -sfn "$SRC_REPO" "$APP"
  fi
fi

install -m 0755 "$SRC_REPO/ops/niura-healthcheck.py" "$BIN_DIR/niura-healthcheck.py"
install -m 0755 "$SRC_REPO/ops/niura-gmaild-run.sh" "$BIN_DIR/niura-gmaild-run.sh"
install -m 0644 "$SRC_REPO/ops/systemd/niura-gmaild.service" "$UNIT_DIR/niura-gmaild.service"
install -m 0644 "$SRC_REPO/ops/systemd/niura-healthcheck.service" "$UNIT_DIR/niura-healthcheck.service"
install -m 0644 "$SRC_REPO/ops/systemd/niura-healthcheck.timer" "$UNIT_DIR/niura-healthcheck.timer"

systemctl --user daemon-reload
systemctl --user enable --now niura-healthcheck.timer

has_entry=0
for cand in "$APP/niura-gmaild" "$APP/bin/niura-gmaild" "$APP/niura_gmaild/__main__.py" \
            "$APP/src/niura_gmaild/__main__.py" "$APP/niura_gmaild.py" "$APP/niura-gmaild.py"; do
  [ -e "$cand" ] && has_entry=1 && break
done

MAINT_FLAG="$HOME/.capy/autoloop/niura-maintenance.flag"
if [ "$has_entry" = "1" ]; then
  mkdir -p "$(dirname "$MAINT_FLAG")"
  printf 'planned deploy %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$MAINT_FLAG"
  chmod 644 "$MAINT_FLAG"
  systemctl --user enable niura-gmaild.service
  systemctl --user restart niura-gmaild.service
  healthy=0
  for i in $(seq 1 60); do
    if curl -fsS -m 1 http://127.0.0.1:8790/healthz >/dev/null 2>&1; then
      healthy=1
      break
    fi
    sleep 0.25
  done
  rm -f "$MAINT_FLAG"
  if [ "$healthy" = "1" ]; then
    echo "niura-gmaild: healthy after restart ($(systemctl --user is-active niura-gmaild.service || true))"
  else
    echo "niura-gmaild: WARNING not healthy within 15s after restart" >&2
  fi
else
  echo "niura-gmaild: entrypoint belum ada di $APP — unit terpasang, service belum dijalankan" >&2
fi

# Probe once after restart (outside maintenance window) so uptime state is fresh.
python3 "$BIN_DIR/niura-healthcheck.py" || true
