#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="/opt/tradingcenter/app"
BACKEND_DIR="$APP_ROOT/backend"
ENV_FILE="/etc/tradingcenter/.env"
DATA_DIR="/opt/tradingcenter/data/research"
API_SERVICE="tradingcenter-api.service"
RESEARCH_SERVICE="tradingcenter-research.service"
RESEARCH_RUNNER_SERVICE="tradingcenter-research-runner.service"
RESEARCH_REVIEW_SERVICE="tradingcenter-research-review.service"
KNOWLEDGE_DAILY_SERVICE="tradingcenter-knowledge-daily.service"
KNOWLEDGE_DAILY_TIMER="tradingcenter-knowledge-daily.timer"
KNOWLEDGE_WEEKLY_SERVICE="tradingcenter-knowledge-weekly.service"
KNOWLEDGE_WEEKLY_TIMER="tradingcenter-knowledge-weekly.timer"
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

HAS_MEDIA_SCHEMA="$(psql "$DATABASE_URL" -Atqc "select to_regclass('public.research_frames') is not null;")"
if [[ "$HAS_MEDIA_SCHEMA" != "t" ]]; then
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
    -f "$BACKEND_DIR/postgres/migrations/004_research_media.sql"
else
  echo "[research-setup] migration 004 already applied"
fi

echo "[research-setup] applying multimodal research source migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/026_research_multimodal_sources.sql"

echo "[research-setup] applying feature-gap candidate migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/033_research_needs_feature.sql"

echo "[research-setup] applying validation progress migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/034_research_validation_progress.sql"

echo "[research-setup] applying validation checkpoint migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/035_research_validation_checkpoints.sql"

echo "[research-setup] applying Feature Builder migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/036_research_feature_builder.sql"

echo "[research-setup] applying Capability Registry migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/049_capability_registry.sql"

echo "[research-setup] applying Capability Gap Observation migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/050_capability_gap_observation.sql"

echo "[research-setup] applying Capability Operationalization Policy migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/051_capability_operationalization_policy.sql"

echo "[research-setup] applying Capability Approval Gate migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/052_capability_approval_gate.sql"

echo "[research-setup] applying Capability Feature Generator migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/053_capability_feature_generator.sql"

echo "[research-setup] applying Knowledge Retrieval migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/054_knowledge_retrieval.sql"

echo "[research-setup] applying Knowledge Re-evaluation Triggers migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/055_knowledge_reevaluation_triggers.sql"

echo "[research-setup] applying Knowledge Maintenance migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/058_knowledge_maintenance_runs.sql"

echo "[research-setup] applying Closed Learning Evolution migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/059_closed_learning_evolution_runs.sql"

echo "[research-setup] applying Capability Remediation audit migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/061_capability_remediation_events.sql"

echo "[research-setup] applying candidate failure diagnosis migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/037_research_candidate_failure_diagnosis.sql"

echo "[research-setup] applying Research Entry Context Backfill migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/038_research_entry_context_backfill.sql"

echo "[research-setup] applying Entry Failure Hypothesis Ranking migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/040_research_entry_hypothesis_ranking.sql"

echo "[research-setup] applying schema re-extraction tracking migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/042_research_schema_reextraction.sql"

echo "[research-setup] applying bounded feature re-extraction migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/043_bounded_feature_reextraction.sql"

echo "[research-setup] applying feature re-extraction provenance migration"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f "$BACKEND_DIR/postgres/migrations/044_feature_reextract_reason_scope.sql"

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
set_env "RESEARCH_MAX_IMAGE_UPLOAD_BYTES" "20971520"
set_env "RESEARCH_MAX_SOURCE_TEXT_CHARS" "12000"
set_env "RESEARCH_WORKER_POLL_SECONDS" "10"
set_env "RESEARCH_ISOLATED_RUNNER_ENABLED" "true"
set_env "RESEARCH_RUNNER_POLL_SECONDS" "10"
set_env "RESEARCH_WALK_FORWARD_WORKERS" "3"
set_env "RESEARCH_WORKER_LEASE_MINUTES" "360"
set_env "RESEARCH_FAILED_RETENTION_HOURS" "24"
set_env "RESEARCH_TRANSCRIPTION_MODEL" "whisper-1"
set_env "RESEARCH_AUDIO_CHUNK_SECONDS" "900"
set_env "RESEARCH_TRANSCRIPTION_TIMEOUT_SECONDS" "900"
set_env "RESEARCH_MEDIA_TIMEOUT_SECONDS" "21600"
set_env "RESEARCH_SCENE_THRESHOLD" "0.35"
set_env "RESEARCH_PERIODIC_FRAME_SECONDS" "10"
set_env "RESEARCH_MAX_SCENE_FRAMES" "500"
set_env "RESEARCH_MAX_PERIODIC_FRAMES" "1200"
set_env "RESEARCH_MAX_TRIGGER_FRAMES" "200"
set_env "RESEARCH_FRAME_WIDTH" "1280"
set_env "RESEARCH_VISION_MAX_FRAMES" "60"
set_env "RESEARCH_VISION_MAX_TRIGGER_FRAMES" "30"
set_env "RESEARCH_VISION_MAX_SCENE_FRAMES" "20"
set_env "RESEARCH_VISION_BATCH_SIZE" "4"
set_env "RESEARCH_VISION_MIN_SPACING_SECONDS" "2"
set_env "RESEARCH_RULE_MAX_EVIDENCE_CHARS" "60000"
set_env "RESEARCH_RULE_MAX_CANDIDATES" "6"
set_env "RESEARCH_RULE_REVIEW_ENABLED" "true"
set_env "RESEARCH_MAX_REEXTRACTION_ATTEMPTS" "3"
set_env "RESEARCH_VALIDATION_START_DATE" "2019-01-01"
set_env "RESEARCH_VALIDATION_END_DATE" "2026-07-01"
set_env "RESEARCH_BACKTEST_DAYS" "180"
set_env "RESEARCH_WALK_FORWARD_TRAIN_DAYS" "365"
set_env "RESEARCH_WALK_FORWARD_TEST_DAYS" "90"
set_env "RESEARCH_WALK_FORWARD_PURGE_MINUTES" "1440"
set_env "RESEARCH_WALK_FORWARD_EMBARGO_DAYS" "7"
set_env "RESEARCH_MAX_VOLUME_PARTICIPATION_PCT" "0.10"
set_env "RESEARCH_CHALLENGER_MIN_WINDOWS" "4"
set_env "RESEARCH_CHALLENGER_MIN_TRADES" "10"
set_env "RESEARCH_CHALLENGER_MAX_DRAWDOWN_PCT" "20"
set_env "RESEARCH_ENTRY_BACKFILL_MIN_FAMILY_COVERAGE" "0.80"
set_env "CORS_ALLOWED_ORIGINS" "$FRONTEND_ORIGINS"

echo "[research-setup] installing systemd worker"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/tradingcenter-research.service" \
  "/etc/systemd/system/$RESEARCH_SERVICE"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/tradingcenter-research-runner.service" \
  "/etc/systemd/system/$RESEARCH_RUNNER_SERVICE"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/tradingcenter-research-review.service" \
  "/etc/systemd/system/$RESEARCH_REVIEW_SERVICE"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/$KNOWLEDGE_DAILY_SERVICE" \
  "/etc/systemd/system/$KNOWLEDGE_DAILY_SERVICE"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/$KNOWLEDGE_DAILY_TIMER" \
  "/etc/systemd/system/$KNOWLEDGE_DAILY_TIMER"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/$KNOWLEDGE_WEEKLY_SERVICE" \
  "/etc/systemd/system/$KNOWLEDGE_WEEKLY_SERVICE"
sudo install -m 0644 \
  "$APP_ROOT/deploy/systemd/$KNOWLEDGE_WEEKLY_TIMER" \
  "/etc/systemd/system/$KNOWLEDGE_WEEKLY_TIMER"
sudo systemctl daemon-reload
sudo systemctl enable "$RESEARCH_SERVICE"
sudo systemctl enable "$RESEARCH_RUNNER_SERVICE"
sudo systemctl enable "$RESEARCH_REVIEW_SERVICE"
sudo systemctl enable --now "$KNOWLEDGE_DAILY_TIMER"
sudo systemctl enable --now "$KNOWLEDGE_WEEKLY_TIMER"
sudo systemctl restart "$RESEARCH_SERVICE"
sudo systemctl restart "$RESEARCH_RUNNER_SERVICE"
sudo systemctl restart "$RESEARCH_REVIEW_SERVICE"

echo "[research-setup] restarting API for new endpoints/config"
sudo systemctl restart "$API_SERVICE"

echo "[research-setup] verification"
systemctl is-active "$API_SERVICE"
systemctl is-active "$RESEARCH_SERVICE"
systemctl is-active "$RESEARCH_RUNNER_SERVICE"
systemctl is-active "$RESEARCH_REVIEW_SERVICE"
systemctl is-active "$KNOWLEDGE_DAILY_TIMER"
systemctl is-active "$KNOWLEDGE_WEEKLY_TIMER"

HEALTH_OK=false
for _ in {1..15}; do
  if curl -fsS http://127.0.0.1:8100/health; then
    printf '\n'
    HEALTH_OK=true
    break
  fi
  sleep 1
done
if [[ "$HEALTH_OK" != "true" ]]; then
  echo "TradingCenter API did not become healthy" >&2
  exit 1
fi

psql "$DATABASE_URL" -Atqc "
select table_name
from information_schema.tables
where table_schema = 'public'
  and table_name in (
    'research_sources',
    'research_jobs',
    'research_segments',
    'research_frames',
    'strategy_candidates',
    'research_validation_checkpoints',
    'research_feature_registry',
    'research_feature_gaps',
    'research_capability_registry',
    'research_capability_registry_snapshots',
    'research_capability_gap_events',
    'research_capability_operationalization_decisions',
    'research_capability_approval_requests',
    'research_capability_approval_events',
    'research_capability_feature_generations',
    'research_candidate_diagnoses',
    'research_counterfactual_recommendations',
    'research_entry_backfill_runs',
    'research_entry_trade_contexts',
    'research_entry_feature_reconstructions',
    'research_entry_failure_family_coverage',
    'research_entry_hypothesis_rankings',
    'research_entry_hypothesis_ranking_items',
    'research_source_reextractions',
    'knowledge_maintenance_runs',
    'closed_learning_evolution_runs'
  )
order by table_name;
"

echo "[research-setup] complete"
echo "[research-setup] DATABASE_BACKEND was not changed."
echo "[research-setup] post-trade LEARNING_ENABLED was not changed."
