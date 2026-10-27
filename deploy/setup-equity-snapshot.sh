#!/usr/bin/env bash
# Install the equity snapshots (S1-lite, docs/self-improving-system-plan.md;
# table and hash chain: migration 116, which must be applied first) pinned
# to a staged release like every other worker
# (docs/worker-release-operations.md), and enable its hourly timer. The unit
# files come from the release itself, not from the app checkout.
# Measurement only: it inserts into equity_snapshots and touches no PAPER,
# Risk Guard, genome, Champion, permission, flag or LIVE state. No .env change.
#
# Rerun with a new SHA to move it to another release (refused while a run is
# in progress). Stop it with: systemctl disable --now tradingcenter-equity-snapshot.timer
#
#   sudo bash deploy/setup-equity-snapshot.sh <40-hex-release-sha>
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

ROOT="/opt/tradingcenter/releases/$SHA"
RELEASE="$ROOT/backend"
UNIT="tradingcenter-equity-snapshot"
DROPIN_DIR="/etc/systemd/system/$UNIT.service.d"

if [[ ! -x "$RELEASE/.venv/bin/python" \
  || ! -f "$RELEASE/app/services/equity_snapshots.py" \
  || ! -f "$ROOT/deploy/systemd/$UNIT.service" \
  || ! -f "$ROOT/deploy/systemd/$UNIT.timer" ]]; then
  echo "release $SHA is not staged or has no equity snapshots (see docs/worker-release-operations.md)" >&2
  exit 1
fi
if systemctl is-active --quiet "$UNIT.service"; then
  echo "$UNIT.service is running; retry when it has finished" >&2
  exit 1
fi

install -m 0644 "$ROOT/deploy/systemd/$UNIT.service" "/etc/systemd/system/$UNIT.service"
install -m 0644 "$ROOT/deploy/systemd/$UNIT.timer" "/etc/systemd/system/$UNIT.timer"
install -d "$DROPIN_DIR"
cat > "$DROPIN_DIR/90-tradingcenter-release.conf" <<CONF
[Service]
WorkingDirectory=$RELEASE
Environment=PYTHONPATH=$RELEASE
ExecStart=
ExecStart=$RELEASE/.venv/bin/python scripts/snapshot_equity.py --apply
CONF

systemctl daemon-reload
systemctl enable --now "$UNIT.timer"
systemctl list-timers "$UNIT.timer" --no-pager
systemctl show "$UNIT.service" -p WorkingDirectory -p ActiveState --no-pager
echo "EQUITY_SNAPSHOT_INSTALLED $SHA (timer enabled)"
