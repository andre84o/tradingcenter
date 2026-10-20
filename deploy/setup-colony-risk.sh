#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/tradingcenter/app}"
BACKEND_DIR="$APP_DIR/backend"
ENV_FILE="${ENV_FILE:-/etc/tradingcenter/.env}"
SERVICE="${SERVICE:-tradingcenter-colony.service}"
# Off by default since 2026-10-20 (per-agent risk, docs/architecture.md
# "Per-agent risk"): 0 disables each colony-wide guard, as in config.py.
DAILY_LOSS_PCT="${COLONY_MAX_DAILY_LOSS_PCT:-0}"
TOTAL_EXPOSURE_PCT="${COLONY_MAX_TOTAL_EXPOSURE_PCT:-0}"

if [[ ! -d "$APP_DIR/.git" ]]; then
  echo "[colony-risk] missing git checkout: $APP_DIR" >&2
  exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
  echo "[colony-risk] missing env file: $ENV_FILE" >&2
  exit 1
fi

set -a
source "$ENV_FILE"
set +a

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "[colony-risk] DATABASE_URL is missing" >&2
  exit 1
fi

if [[ "${DATABASE_BACKEND:-}" != "postgres" ]]; then
  echo "[colony-risk] DATABASE_BACKEND must be postgres on this VPS" >&2
  exit 1
fi

echo "[colony-risk] applying migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/020_colony_risk.sql"

set_env_value() {
  local key="$1"
  local value="$2"
  if grep -qE "^\${key}=" "$ENV_FILE"; then
    sed -i -E "s|^\${key}=.*$|\${key}=\${value}|" "$ENV_FILE"
  else
    printf '\n%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

echo "[colony-risk] configuring limits"
set_env_value "COLONY_MAX_DAILY_LOSS_PCT" "$DAILY_LOSS_PCT"
set_env_value "COLONY_MAX_TOTAL_EXPOSURE_PCT" "$TOTAL_EXPOSURE_PCT"

echo "[colony-risk] restarting colony"
systemctl restart "$SERVICE"
systemctl is-active "$SERVICE"

echo "[colony-risk] configured"
grep -E '^COLONY_MAX_(DAILY_LOSS|TOTAL_EXPOSURE)_PCT=' "$ENV_FILE"

echo "[colony-risk] table check"
psql "$DATABASE_URL" -Atqc \
  "select to_regclass('public.colony_daily_risk');"

echo "[colony-risk] recent colony logs"
journalctl -u "$SERVICE" -n 20 --no-pager
