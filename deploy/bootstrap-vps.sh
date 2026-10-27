#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
BACKEND_DIR="$APP_DIR/backend"
ENV_FILE="${ENV_FILE:-/etc/tradingcenter/.env}"
SYSTEMD_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
PYTHON_BIN="${PYTHON_BIN:-python3.12}"
MODE="verify"
APPLY_MIGRATIONS="false"

usage() {
  cat <<'EOF'
Usage:
  deploy/bootstrap-vps.sh --verify-only
  deploy/bootstrap-vps.sh --install [--apply-migrations]

--verify-only performs read-only repository/deployment checks.
--install creates/updates the backend virtualenv, installs every versioned
systemd unit, and enables/starts services according to the existing .env.
--apply-migrations additionally runs the canonical fail-closed migration runner.
It is intended for a fresh PostgreSQL database or one already managed by that
runner. Legacy non-empty databases without a ledger are refused.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --verify-only)
      MODE="verify"
      shift
      ;;
    --install)
      MODE="install"
      shift
      ;;
    --apply-migrations)
      APPLY_MIGRATIONS="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

required_commands=(git sed grep find sha256sum)
for command in "${required_commands[@]}"; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "Missing required command: $command" >&2
    exit 1
  }
done

if [[ ! -d "$APP_DIR/.git" ]]; then
  echo "TradingCenter repository missing: $APP_DIR" >&2
  exit 1
fi
if [[ ! -d "$BACKEND_DIR" ]]; then
  echo "Backend directory missing: $BACKEND_DIR" >&2
  exit 1
fi
if [[ ! -f "$ENV_FILE" ]]; then
  echo "Environment file missing: $ENV_FILE" >&2
  exit 1
fi

bash "$APP_DIR/deploy/apply-postgres-migrations.sh" --verify-only

expected_units=(
  tradingcenter-api.service
  tradingcenter-market-data.service
  tradingcenter-quant.service
  tradingcenter-intelligence.service
  tradingcenter-colony.service
  tradingcenter-learning.service
  tradingcenter-research.service
  tradingcenter-research-runner.service
  tradingcenter-research-review.service
  tradingcenter-paper-shadow.service
  tradingcenter-realtime-execution.service
  tradingcenter-market-intel.service
  tradingcenter-okx-venue-observer.service
  # Installed and drift-checked, never enabled here (P10): its release pin
  # comes from deploy/setup-futures-paper-worker.sh, starting it is the
  # owner's decision.
  tradingcenter-futures-paper.service
  # Installed and drift-checked, never enabled here (S0b): its release pin
  # and timer come from deploy/setup-okx-candle-archive.sh.
  tradingcenter-okx-candle-archive.service
  tradingcenter-okx-candle-archive.timer
  # Installed and drift-checked, never enabled here (S1-lite): its release
  # pin and timer come from deploy/setup-equity-snapshot.sh.
  tradingcenter-equity-snapshot.service
  tradingcenter-equity-snapshot.timer
  tradingcenter-knowledge-daily.service
  tradingcenter-knowledge-daily.timer
  tradingcenter-knowledge-weekly.service
  tradingcenter-knowledge-weekly.timer
  tradingcenter-research-orchestrator.service
  tradingcenter-research-orchestrator.timer
  tradingcenter-research-orchestrator-now.service
  tradingcenter-research-orchestrator-now.path
  tradingcenter-strategy-lab-discovery.service
  tradingcenter-strategy-lab-discovery.timer
  tradingcenter-worker-watchdog.service
  tradingcenter-worker-watchdog.timer
)

for unit in "${expected_units[@]}"; do
  path="$APP_DIR/deploy/systemd/$unit"
  if [[ ! -f "$path" ]]; then
    echo "Missing versioned systemd unit: $unit" >&2
    exit 1
  fi
done

echo "[bootstrap] systemd_manifest_ok count=${#expected_units[@]}"

if command -v systemd-analyze >/dev/null 2>&1 \
  && [[ -x "$BACKEND_DIR/.venv/bin/python" ]]; then
  systemd-analyze verify \
    "${expected_units[@]/#/$APP_DIR/deploy/systemd/}" \
    >/dev/null
  echo "[bootstrap] systemd_analyze=ok"
else
  echo "[bootstrap] systemd_analyze=skipped"
fi

if [[ -x "$BACKEND_DIR/.venv/bin/python" ]]; then
  "$BACKEND_DIR/.venv/bin/python" -m compileall -q "$BACKEND_DIR/app"
  echo "[bootstrap] python_compile=ok"
elif [[ "$MODE" == "verify" ]]; then
  echo "[bootstrap] python_compile=skipped virtualenv_missing"
fi

if [[ "$MODE" == "verify" ]]; then
  installed_mismatches=0
  installed_checked=0
  for unit in "${expected_units[@]}"; do
    repo_unit="$APP_DIR/deploy/systemd/$unit"
    installed_unit="$SYSTEMD_DIR/$unit"
    if [[ ! -f "$installed_unit" ]]; then
      continue
    fi
    installed_checked=$((installed_checked + 1))
    if ! cmp -s "$repo_unit" "$installed_unit"; then
      echo "[bootstrap] installed_unit_drift=$unit"
      installed_mismatches=$((installed_mismatches + 1))
    fi
  done
  echo "[bootstrap] installed_units_checked=$installed_checked"
  echo "[bootstrap] installed_unit_drift_count=$installed_mismatches"
  echo "[bootstrap] verify_only=complete"
  exit 0
fi

for command in "$PYTHON_BIN" psql sudo systemctl curl; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "Missing install prerequisite: $command" >&2
    exit 1
  }
done

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is required in $ENV_FILE" >&2
  exit 1
fi

is_true() {
  case "${1:-}" in
    true|TRUE|True|1|yes|YES|Yes|on|ON|On) return 0 ;;
    *) return 1 ;;
  esac
}

if is_true "${RESEARCH_LEARNING_ENABLED:-false}"   && ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ffmpeg is required when RESEARCH_LEARNING_ENABLED=true" >&2
  exit 1
fi

if [[ ! -x "$BACKEND_DIR/.venv/bin/python" ]]; then
  echo "[bootstrap] creating Python virtualenv"
  "$PYTHON_BIN" -m venv "$BACKEND_DIR/.venv"
fi

echo "[bootstrap] installing backend"
"$BACKEND_DIR/.venv/bin/python" -m pip install --upgrade pip
"$BACKEND_DIR/.venv/bin/python" -m pip install -e "$BACKEND_DIR"
"$BACKEND_DIR/.venv/bin/python" -m compileall -q "$BACKEND_DIR/app"

if [[ "$APPLY_MIGRATIONS" == "true" ]]; then
  bash "$APP_DIR/deploy/apply-postgres-migrations.sh" --apply
else
  echo "[bootstrap] migrations not applied; pass --apply-migrations for fresh DB"
fi

echo "[bootstrap] installing versioned systemd units"
for unit in "${expected_units[@]}"; do
  sudo install -m 0644     "$APP_DIR/deploy/systemd/$unit"     "$SYSTEMD_DIR/$unit"
done
sudo systemctl daemon-reload

core_services=(
  tradingcenter-api.service
  tradingcenter-market-data.service
  tradingcenter-quant.service
  tradingcenter-intelligence.service
  tradingcenter-colony.service
)

enabled_services=("${core_services[@]}")

if is_true "${LEARNING_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-learning.service)
fi
if is_true "${RESEARCH_LEARNING_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-research.service)
  enabled_services+=(tradingcenter-knowledge-daily.timer)
  enabled_services+=(tradingcenter-knowledge-weekly.timer)
fi
if is_true "${RESEARCH_ISOLATED_RUNNER_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-research-runner.service)
fi
if is_true "${RESEARCH_ORCHESTRATOR_NIGHTLY_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-research-orchestrator.timer)
  enabled_services+=(tradingcenter-research-orchestrator-now.path)
  enabled_services+=(tradingcenter-strategy-lab-discovery.timer)
fi
if is_true "${RESEARCH_LEARNING_ENABLED:-false}"   && is_true "${RESEARCH_RULE_REVIEW_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-research-review.service)
fi
if is_true "${PAPER_SHADOW_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-paper-shadow.service)
fi
if is_true "${REALTIME_EXECUTION_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-realtime-execution.service)
fi
if is_true "${MARKET_INTEL_SNAPSHOT_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-market-intel.service)
fi
if is_true "${OKX_VENUE_OBSERVER_ENABLED:-false}"; then
  enabled_services+=(tradingcenter-okx-venue-observer.service)
fi

enabled_services+=(tradingcenter-worker-watchdog.timer)

echo "[bootstrap] enabling configured services"
for unit in "${enabled_services[@]}"; do
  echo "[bootstrap] enable_now=$unit"
  sudo systemctl enable --now "$unit"
done

echo "[bootstrap] configured service status"
for unit in "${enabled_services[@]}"; do
  if ! systemctl is-active --quiet "$unit"; then
    echo "[bootstrap] inactive_after_start=$unit" >&2
    exit 1
  fi
  echo "[bootstrap] active=$unit"
done

health_ok="false"
for _ in {1..20}; do
  if curl -fsS http://127.0.0.1:8100/health >/dev/null 2>&1; then
    health_ok="true"
    break
  fi
  sleep 1
done
if [[ "$health_ok" != "true" ]]; then
  echo "TradingCenter API did not become healthy on 127.0.0.1:8100" >&2
  exit 1
fi

echo "[bootstrap] api_health=ok"
echo "[bootstrap] complete"
