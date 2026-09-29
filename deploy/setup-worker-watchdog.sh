#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/tradingcenter/app}"
SYSTEMD_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
SERVICE="tradingcenter-worker-watchdog.service"
TIMER="tradingcenter-worker-watchdog.timer"

echo "[worker-watchdog] installing systemd units"
sudo install -m 0644   "$APP_DIR/deploy/systemd/$SERVICE"   "$SYSTEMD_DIR/$SERVICE"
sudo install -m 0644   "$APP_DIR/deploy/systemd/$TIMER"   "$SYSTEMD_DIR/$TIMER"

sudo systemctl daemon-reload
sudo systemctl enable --now "$TIMER"

echo "[worker-watchdog] running initial health/recovery pass"
sudo systemctl start "$SERVICE"

echo "[worker-watchdog] status"
systemctl is-active "$TIMER"
systemctl show "$TIMER"   --property=Id,ActiveState,SubState,LastTriggerUSec,NextElapseUSecRealtime
