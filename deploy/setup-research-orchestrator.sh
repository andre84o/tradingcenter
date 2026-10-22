#!/usr/bin/env bash
# Install the Research Test-Robot timer (test runs at 03, 09, 15, 21
# Europe/Stockholm), the Strategy Lab discovery timer (00, 06, 12, 18) and
# the "Kör nu" path unit (the Research Hub writes run-now.request, systemd
# starts the robot for the requested jobs), both pinned to a staged release
# like every other worker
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
NOW_UNIT="$UNIT-now"
NOW_DROPIN_DIR="/etc/systemd/system/$NOW_UNIT.service.d"
DISCOVERY_UNIT="tradingcenter-strategy-lab-discovery"
DISCOVERY_DROPIN_DIR="/etc/systemd/system/$DISCOVERY_UNIT.service.d"
install -m 0644 "$APP_ROOT/deploy/systemd/$UNIT.service" "/etc/systemd/system/$UNIT.service"
install -m 0644 "$APP_ROOT/deploy/systemd/$UNIT.timer" "/etc/systemd/system/$UNIT.timer"
install -m 0644 "$APP_ROOT/deploy/systemd/$NOW_UNIT.service" "/etc/systemd/system/$NOW_UNIT.service"
install -m 0644 "$APP_ROOT/deploy/systemd/$NOW_UNIT.path" "/etc/systemd/system/$NOW_UNIT.path"
install -m 0644 "$APP_ROOT/deploy/systemd/$DISCOVERY_UNIT.service" "/etc/systemd/system/$DISCOVERY_UNIT.service"
install -m 0644 "$APP_ROOT/deploy/systemd/$DISCOVERY_UNIT.timer" "/etc/systemd/system/$DISCOVERY_UNIT.timer"
install -d "$DROPIN_DIR" "$NOW_DROPIN_DIR" "$DISCOVERY_DROPIN_DIR"
cat > "$DROPIN_DIR/90-tradingcenter-release.conf" <<CONF
[Service]
WorkingDirectory=$RELEASE
Environment=PYTHONPATH=$RELEASE
ExecStart=
ExecStart=$RELEASE/.venv/bin/python scripts/run_research_orchestrator.py run
CONF
cat > "$NOW_DROPIN_DIR/90-tradingcenter-release.conf" <<CONF
[Service]
WorkingDirectory=$RELEASE
Environment=PYTHONPATH=$RELEASE
ExecStart=
ExecStart=$RELEASE/.venv/bin/python scripts/run_research_orchestrator.py run --requested
CONF

cat > "$DISCOVERY_DROPIN_DIR/90-tradingcenter-release.conf" <<CONF
[Service]
WorkingDirectory=$RELEASE
Environment=PYTHONPATH=$RELEASE
ExecStart=
ExecStart=$RELEASE/.venv/bin/python scripts/run_research_orchestrator.py discover
CONF

systemctl daemon-reload
systemctl enable --now "$UNIT.timer"
systemctl enable --now "$NOW_UNIT.path"
systemctl enable --now "$DISCOVERY_UNIT.timer"
systemctl list-timers "$UNIT.timer" "$DISCOVERY_UNIT.timer" --no-pager
systemctl is-active "$NOW_UNIT.path"
systemctl show "$UNIT.service" "$NOW_UNIT.service" "$DISCOVERY_UNIT.service" -p WorkingDirectory -p Environment --no-pager
