#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="/opt/tradingcenter/app"
BACKEND_DIR="$APP_ROOT/backend"
ENV_FILE="/etc/tradingcenter/.env"
SERVICE="tradingcenter-paper-shadow.service"

set_env() {
  local key="$1"
  local value="$2"
  if sudo grep -q "^${key}=" "$ENV_FILE"; then
    sudo sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" | sudo tee -a "$ENV_FILE" >/dev/null
  fi
}

cd "$BACKEND_DIR"
set -a
source "$ENV_FILE"
set +a

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is missing from $ENV_FILE" >&2
  exit 1
fi

if [[ "$(psql "$DATABASE_URL" -Atc "select to_regclass('public.promotion_evidence_snapshots') is not null")" == "t" ]]; then
  echo "[paper-shadow-setup] Promotion Gate v2 migrations already applied"
else
  echo "[paper-shadow-setup] applying migration 031"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/031_paper_shadow_worker.sql"

  if [[ "$(psql "$DATABASE_URL" -Atc "select to_regclass('public.promotion_gate_decisions') is not null")" != "t" ]]; then
    echo "[paper-shadow-setup] applying migration 032"
    psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
      -f "$BACKEND_DIR/postgres/migrations/032_promotion_gate.sql"
  else
    echo "[paper-shadow-setup] migration 032 already applied"
  fi

  echo "[paper-shadow-setup] applying migration 038"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/039_promotion_gate_v2.sql"
fi

echo "[paper-shadow-setup] configuring worker"
set_env "PAPER_SHADOW_ENABLED" "true"
set_env "PAPER_SHADOW_POLL_SECONDS" "60"
set_env "PAPER_SHADOW_FORWARD_HORIZON_MINUTES" "240"
set_env "PAPER_SHADOW_MIN_OBSERVATIONS" "192"
set_env "PAPER_PROMOTION_GATE_ENABLED" "true"

echo "[paper-shadow-setup] installing systemd service"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/tradingcenter-paper-shadow.service" \
  "/etc/systemd/system/$SERVICE"
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE"
sudo systemctl restart "$SERVICE"

echo "[paper-shadow-setup] verification"
systemctl is-active "$SERVICE"
sudo journalctl -u "$SERVICE" -n 20 --no-pager
