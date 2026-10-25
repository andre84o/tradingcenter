#!/usr/bin/env bash
# Install the futures PAPER maintenance worker (P10;
# docs/okx-futures-long-short.md, "Worker") pinned to a staged release like
# every other worker (docs/worker-release-operations.md). Installs only: the
# unit is neither enabled nor started, and no migration, .env value,
# permission or flag changes. The worker refuses to start without
# PAPER_FUTURES_WORKER_ENABLED, and the worker watchdog restarts it only while
# that flag is set. Starting it is a separate operator decision.
#
#   sudo bash deploy/setup-futures-paper-worker.sh <40-hex-release-sha>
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

APP_ROOT="/opt/tradingcenter/app"
RELEASE="/opt/tradingcenter/releases/$SHA/backend"
UNIT="tradingcenter-futures-paper"
DROPIN_DIR="/etc/systemd/system/$UNIT.service.d"

if [[ ! -x "$RELEASE/.venv/bin/python" || ! -f "$RELEASE/app/workers/futures_paper.py" ]]; then
  echo "release $SHA is not staged (see docs/worker-release-operations.md)" >&2
  exit 1
fi
if systemctl is-active --quiet "$UNIT.service"; then
  # A running worker moves with deploy/worker_release_switch.py, which
  # verifies the new process and rolls back on failure.
  echo "$UNIT.service is running; switch it with deploy/worker_release_switch.py" >&2
  exit 1
fi

install -m 0644 "$APP_ROOT/deploy/systemd/$UNIT.service" "/etc/systemd/system/$UNIT.service"
install -d "$DROPIN_DIR"
cat > "$DROPIN_DIR/90-tradingcenter-release.conf" <<CONF
[Service]
WorkingDirectory=$RELEASE
Environment=PYTHONPATH=$RELEASE
ExecStart=
ExecStart=$RELEASE/.venv/bin/python -m app.workers.futures_paper
CONF

systemctl daemon-reload
systemctl show "$UNIT.service" -p LoadState -p UnitFileState -p ActiveState -p WorkingDirectory --no-pager
echo "FUTURES_WORKER_INSTALLED $SHA (not enabled, not started)"
