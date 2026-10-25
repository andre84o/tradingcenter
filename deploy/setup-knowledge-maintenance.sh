#!/usr/bin/env bash
# Pin the Knowledge Bank maintenance services (daily consolidation, weekly
# re-evaluation; app.workers.knowledge_maintenance) to a staged release like
# every other service (docs/worker-release-operations.md). Until now they
# ran from the app checkout. Only the two oneshot services get a release
# drop-in; their timers, schedule, .env and database stay as they are.
# Python/DB only: no AI call, no PAPER, Risk Guard, promotion or LIVE.
#
#   sudo bash deploy/setup-knowledge-maintenance.sh <40-hex-release-sha>
set -euo pipefail

SHA="${1:-}"
if [[ ! "$SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "usage: $0 <40-hex-release-sha>" >&2
  exit 2
fi
if [[ "$(id -u)" -ne 0 ]]; then
  echo "run as root (sudo)" >&2
  exit 1
fi

RELEASE="/opt/tradingcenter/releases/$SHA/backend"
if [[ ! -x "$RELEASE/.venv/bin/python" || ! -f "$RELEASE/app/workers/knowledge_maintenance.py" ]]; then
  echo "release $SHA is not staged (see docs/worker-release-operations.md)" >&2
  exit 1
fi

for MODE in daily weekly; do
  UNIT="tradingcenter-knowledge-$MODE"
  if systemctl is-active --quiet "$UNIT.service"; then
    # A oneshot run in progress: pin after it finished.
    echo "$UNIT.service is running; retry when it has finished" >&2
    exit 1
  fi
done

for MODE in daily weekly; do
  UNIT="tradingcenter-knowledge-$MODE"
  DROPIN_DIR="/etc/systemd/system/$UNIT.service.d"
  install -d "$DROPIN_DIR"
  cat > "$DROPIN_DIR/90-tradingcenter-release.conf" <<CONF
[Service]
WorkingDirectory=$RELEASE
Environment=PYTHONPATH=$RELEASE
ExecStart=
ExecStart=$RELEASE/.venv/bin/python -m app.workers.knowledge_maintenance --mode $MODE
CONF
done

systemctl daemon-reload
systemctl show tradingcenter-knowledge-daily.service tradingcenter-knowledge-weekly.service \
  -p WorkingDirectory -p ActiveState --no-pager
systemctl list-timers tradingcenter-knowledge-daily.timer tradingcenter-knowledge-weekly.timer --no-pager
echo "KNOWLEDGE_MAINTENANCE_PINNED $SHA"
