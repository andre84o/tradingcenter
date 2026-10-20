#!/usr/bin/env bash
# Install the nightly Research Test-Robot timer (02:00 Europe/Stockholm),
# pinned to a staged release like every other worker
# (docs/worker-release-operations.md). Research only: the robot tests queued
# strategies, stores AI proposals and queues approved reruns; it never
# touches PAPER, Risk Guard, v3 or Champion state.
#
#   sudo bash deploy/setup-research-orchestrator.sh <40-hex-release-sha>
set -euo pipefail

SHA="${1:-}"
if [[ ! "$SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "usage: $0 <40-hex-release-sha>" >&2
  exit 2
fi

APP_ROOT="/opt/tradingcenter/app"
RELEASE="/opt/tradingcenter/releases/$SHA/backend"
UNIT="tradingcenter-research-orchestrator"
DROPIN_DIR="/etc/systemd/system/$UNIT.service.d"
QUEUE_DIR="/var/lib/tradingcenter/research-orchestrator"

if [[ ! -x "$RELEASE/.venv/bin/python" || ! -f "$RELEASE/scripts/run_research_orchestrator.py" ]]; then
  echo "release $SHA is not staged (see docs/worker-release-operations.md)" >&2
  exit 1
fi

install -d -o andre -g andre "$QUEUE_DIR" "$QUEUE_DIR/runs"
install -m 0644 "$APP_ROOT/deploy/systemd/$UNIT.service" "/etc/systemd/system/$UNIT.service"
install -m 0644 "$APP_ROOT/deploy/systemd/$UNIT.timer" "/etc/systemd/system/$UNIT.timer"
install -d "$DROPIN_DIR"
cat > "$DROPIN_DIR/90-tradingcenter-release.conf" <<CONF
[Service]
WorkingDirectory=$RELEASE
Environment=PYTHONPATH=$RELEASE
ExecStart=
ExecStart=$RELEASE/.venv/bin/python scripts/run_research_orchestrator.py run
CONF

systemctl daemon-reload
systemctl enable --now "$UNIT.timer"
systemctl list-timers "$UNIT.timer" --no-pager
systemctl show "$UNIT.service" -p WorkingDirectory -p Environment --no-pager
