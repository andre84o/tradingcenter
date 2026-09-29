#!/usr/bin/env bash
set -euo pipefail

ENV_FILE="${ENV_FILE:-/etc/tradingcenter/.env}"
ROLE="${1:-}"
STATE="${2:-}"

case "$ROLE" in
  quant)
    KEY="DEEPSEEK_QUANT_ENABLED"
    ;;
  macro)
    KEY="CLAUDE_MACRO_ENABLED"
    ;;
  critic)
    KEY="CLAUDE_CRITIC_ENABLED"
    ;;
  synthesis)
    KEY="OPENAI_SYNTHESIS_ENABLED"
    ;;
  *)
    echo "usage: $0 {quant|macro|critic|synthesis} {on|off}"
    exit 2
    ;;
esac

case "$STATE" in
  on|true|enabled)
    VALUE="true"
    ;;
  off|false|disabled)
    VALUE="false"
    ;;
  *)
    echo "usage: $0 {quant|macro|critic|synthesis} {on|off}"
    exit 2
    ;;
esac

if sudo grep -qE "^$KEY=" "$ENV_FILE"; then
  sudo sed -i "s/^$KEY=.*/$KEY=$VALUE/" "$ENV_FILE"
else
  printf '%s=%s\n' "$KEY" "$VALUE" | sudo tee -a "$ENV_FILE" >/dev/null
fi

echo "[ai-kill-switch] $KEY=$VALUE"
echo "[ai-kill-switch] restarting intelligence and API"
sudo systemctl restart tradingcenter-intelligence.service
sudo systemctl restart tradingcenter-api.service

systemctl is-active tradingcenter-intelligence.service
systemctl is-active tradingcenter-api.service
sudo grep -E "^(DEEPSEEK_QUANT_ENABLED|CLAUDE_MACRO_ENABLED|CLAUDE_CRITIC_ENABLED|OPENAI_SYNTHESIS_ENABLED)=" "$ENV_FILE" || true
