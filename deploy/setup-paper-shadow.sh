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

  echo "[paper-shadow-setup] applying migration 039"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/039_promotion_gate_v2.sql"
fi

if [[ "$(psql "$DATABASE_URL" -Atc "select to_regclass('public.paper_strategy_activations') is not null")" == "t" ]]; then
  echo "[paper-shadow-setup] Champion PAPER Activation migration already applied"
else
  echo "[paper-shadow-setup] applying migration 041"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/041_champion_paper_activation.sql"
fi

if [[ "$(psql "$DATABASE_URL" -Atc "select exists (select 1 from information_schema.columns where table_schema='public' and table_name='paper_strategy_activations' and column_name='source_seed_champion_history_id')")" == "t" ]]; then
  echo "[paper-shadow-setup] automatic rollback migration already applied"
else
  echo "[paper-shadow-setup] applying automatic rollback migration 057"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/057_automatic_champion_rollback.sql"
fi

if [[ "$(psql "$DATABASE_URL" -Atc "select to_regclass('public.paper_feature_history_audits') is not null")" == "t" ]]; then
  echo "[paper-shadow-setup] PAPER feature-history runtime migration already applied"
else
  echo "[paper-shadow-setup] applying PAPER feature-history runtime migration"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/045_paper_feature_history_runtime.sql"
fi

if [[ "$(psql "$DATABASE_URL" -Atc "select to_regclass('public.finalized_candle_versions') is not null")" == "t" ]]; then
  echo "[paper-shadow-setup] finalized candle provenance migration already applied"
else
  echo "[paper-shadow-setup] applying finalized candle provenance migration"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/045_finalized_candle_provenance.sql"
fi

if [[ "$(psql "$DATABASE_URL" -Atc "select to_regclass('public.legacy_feature_history_candle_mappings') is not null")" == "t" ]]; then
  echo "[paper-shadow-setup] provenance canonicalization migration already applied"
else
  echo "[paper-shadow-setup] applying provenance canonicalization migration 046"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/046_provenance_canonicalization.sql"
fi

echo "[paper-shadow-setup] configuring worker"
set_env "PAPER_SHADOW_ENABLED" "true"
set_env "PAPER_SHADOW_POLL_SECONDS" "60"
set_env "PAPER_SHADOW_FORWARD_HORIZON_MINUTES" "240"
set_env "PAPER_SHADOW_MIN_OBSERVATIONS" "192"
set_env "PAPER_PROMOTION_GATE_ENABLED" "true"
set_env "PAPER_CHAMPION_ACTIVATION_ENABLED" "true"
# Capability installed, authority still opt-in. v1 rollback may only append
# Champion provenance and materialize a PENDING rollback activation.
set_env "PAPER_AUTOMATIC_ROLLBACK_ENABLED" "false"
# Hard safety boundary: registration may create PENDING activations, but
# no Champion can become ACTIVE until no-lookahead verification is approved
# and this switch is explicitly changed later.
set_env "PAPER_CHAMPION_EXECUTION_ENABLED" "false"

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
