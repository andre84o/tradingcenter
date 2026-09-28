#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="/opt/tradingcenter/app"
BACKEND_DIR="$APP_ROOT/backend"
ENV_FILE="/etc/tradingcenter/.env"
DATA_DIR="/opt/tradingcenter/data/research"
API_SERVICE="tradingcenter-api.service"
RESEARCH_SERVICE="tradingcenter-research.service"
FRONTEND_ORIGINS="https://one.tradingcenter.intenzze.com,https://tradingcenter-seven.vercel.app,http://localhost:3000"

if [[ ! -d "$BACKEND_DIR" ]]; then
  echo "Missing backend directory: $BACKEND_DIR" >&2
  exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing environment file: $ENV_FILE" >&2
  exit 1
fi

if [[ ! -x "$BACKEND_DIR/.venv/bin/python" ]]; then
  echo "Missing backend virtualenv: $BACKEND_DIR/.venv" >&2
  exit 1
fi

set_env() {
  local key="$1"
  local value="$2"

  if sudo grep -q "^\${key}=" "$ENV_FILE"; then
    sudo sed -i "s|^\${key}=.*|\${key}=\${value}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" | sudo tee -a "$ENV_FILE" >/dev/null
  fi
}

echo "[research-setup] installing backend dependencies"
cd "$BACKEND_DIR"
"$BACKEND_DIR/.venv/bin/python" -m pip install -e ".[dev]"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[research-setup] installing ffmpeg"
  sudo apt-get update
  sudo apt-get install -y ffmpeg
fi

echo "[research-setup] loading database configuration"
set -a
source "$ENV_FILE"
set +a

if [[ -z "\${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is missing from $ENV_FILE" >&2
  exit 1
fi

echo "[research-setup] applying research schema if needed"
HAS_SCHEMA="$(psql "$DATABASE_URL" -Atqc "select to_regclass('public.research_sources') is not null;")"
if [[ "$HAS_SCHEMA" != "t" ]]; then
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/003_research_learning.sql"
else
  echo "[research-setup] migration 003 already applied"
fi

echo "[research-setup] creating temporary media directories"
sudo mkdir -p \
  "$DATA_DIR/uploads" \
  "$DATA_DIR/downloads" \
  "$DATA_DIR/audio" \
  "$DATA_DIR/frames" \
  "$DATA_DIR/tmp"
sudo chown -R andre:andre "$DATA_DIR"
sudo chmod 750 "$DATA_DIR"

echo "[research-setup] configuring Research Learning"
set_env "RESEARCH_LEARNING_ENABLED" "true"
set_env "RESEARCH_DATA_DIR" "$DATA_DIR"
set_env "RESEARCH_MAX_UPLOAD_BYTES" "8589934592"
set_env "RESEARCH_WORKER_POLL_SECONDS" "10"
set_env "RESEARCH_WORKER_LEASE_MINUTES" "180"
set_env "RESEARCH_FAILED_RETENTION_HOURS" "24"
set_env "CORS_ALLOWED_ORIGINS" "$FRONTEND_ORIGINS"

echo "[research-setup] installing systemd worker"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/tradingcenter-research.service" \
  "/etc/systemd/system/$RESEARCH_SERVICE"
sudo systemctl daemon-reload
sudo systemctl enable --now "$RESEARCH_SERVICE"

echo "[research-setup] restarting API for new endpoints/config"
sudo systemctl restart "$API_SERVICE"

echo "[research-setup] verification"
systemctl is-active "$API_SERVICE"
systemctl is-active "$RESEARCH_SERVICE"

curl -fsS http://127.0.0.1:8100/health
printf '\n'

psql "$DATABASE_URL" -Atqc "
select table_name
from information_schema.tables
where table_schema = 'public'
  and table_name in (
    'research_sources',
    'research_jobs',
    'research_segments',
    'strategy_candidates'
  )
order by table_name;
"

echo "[research-setup] complete"
echo "[research-setup] DATABASE_BACKEND was not changed."
echo "[research-setup] post-trade LEARNING_ENABLED was not changed."
