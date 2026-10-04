#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/tradingcenter/app}"
ENV_FILE="${ENV_FILE:-/etc/tradingcenter/.env}"
SYSTEMD_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
SERVICE="tradingcenter-realtime-execution.service"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing environment file: $ENV_FILE" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is required" >&2
  exit 1
fi

echo "[realtime-execution] applying schema"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$APP_DIR/backend/postgres/migrations/027_realtime_execution.sql"

echo "[realtime-execution] installing backend dependencies"
"$APP_DIR/backend/.venv/bin/pip" install -e "$APP_DIR/backend"

echo "[realtime-execution] installing systemd unit"
sudo install -m 0644 \
  "$APP_DIR/deploy/systemd/$SERVICE" \
  "$SYSTEMD_DIR/$SERVICE"
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE"

echo "[realtime-execution] installed but not started"
echo "Set REALTIME_EXECUTION_ENABLED=true in $ENV_FILE, then start $SERVICE."
