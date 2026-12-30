#!/usr/bin/env bash
# Launcher for niura-gmaild under systemd. Resolves the deployed app copy in
# $NIURA_HOME/app (default ~/.capy/niura/app) and execs the daemon entrypoint.
set -euo pipefail

NIURA_HOME="${NIURA_HOME:-$HOME/.capy/niura}"
APP="${NIURA_APP_DIR:-$NIURA_HOME/app}"
ENV_FILE="$NIURA_HOME/niura.env"

if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi

# router.env (0600) supplies NIURA_ROUTER_WEBHOOK only when not already in env.
ROUTER_ENV="$NIURA_HOME/router.env"
if [ -f "$ROUTER_ENV" ]; then
  while IFS='=' read -r k v; do
    case "$k" in
      NIURA_ROUTER_WEBHOOK)
        v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
        if [ -z "${NIURA_ROUTER_WEBHOOK:-}" ] && [ -n "$v" ]; then
          export NIURA_ROUTER_WEBHOOK="$v"
        fi
        ;;
    esac
  done < "$ROUTER_ENV"
fi

export NIURA_HOME
export NIURA_LISTEN="${NIURA_LISTEN:-127.0.0.1:8790}"
export PYTHONUNBUFFERED=1

if [ ! -d "$APP" ]; then
  echo "niura-gmaild: app dir $APP missing (run ops/deploy.sh)" >&2
  exit 78
fi
cd "$APP"

if [ -x "$APP/niura-gmaild" ] && [ -f "$APP/niura-gmaild" ]; then
  exec "$APP/niura-gmaild"
elif [ -x "$APP/bin/niura-gmaild" ]; then
  exec "$APP/bin/niura-gmaild"
elif [ -f "$APP/niura_gmaild/__main__.py" ]; then
  PYTHONPATH="$APP${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m niura_gmaild
elif [ -f "$APP/src/niura_gmaild/__main__.py" ]; then
  PYTHONPATH="$APP/src${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m niura_gmaild
elif [ -f "$APP/niura_gmaild.py" ]; then
  exec python3 "$APP/niura_gmaild.py"
elif [ -f "$APP/niura-gmaild.py" ]; then
  exec python3 "$APP/niura-gmaild.py"
else
  echo "niura-gmaild: no runnable entrypoint found in $APP" >&2
  exit 78
fi
