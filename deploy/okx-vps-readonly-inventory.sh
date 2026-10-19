#!/usr/bin/env bash
# Read-only VPS inventory. No git fetch/pull, database writes, or service changes.
set -uo pipefail
APP_DIR=/opt/tradingcenter/app
ENV_FILE=/etc/tradingcenter/.env

echo "=== REVISION ==="
if [[ -d "$APP_DIR/.git" ]]; then
  git -C "$APP_DIR" rev-parse HEAD || true
  git -C "$APP_DIR" branch --show-current || true
  git -C "$APP_DIR" status --porcelain --untracked-files=no | head -25 || true
else
  echo "BLOCKED: repository not accessible"
fi

echo "=== SERVICES ==="
for unit in tradingcenter-api tradingcenter-market-data tradingcenter-quant tradingcenter-intelligence tradingcenter-colony tradingcenter-learning tradingcenter-research tradingcenter-research-runner tradingcenter-market-intel tradingcenter-realtime-execution tradingcenter-okx-venue-observer; do
  printf '%s=' "$unit"
  systemctl is-active "$unit.service" 2>/dev/null || true
done

echo "=== CONFIG AND DATABASE (REDACTED) ==="
# Parser reads approved configuration names only; never prints connection strings or credentials.
python3 - "$ENV_FILE" <<'PY'
import os, subprocess, sys
from urllib.parse import urlsplit, unquote

path = sys.argv[1]
try:
    with open(path, encoding="utf-8") as file:
        entries = {}
        for line in file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            entries[key.strip()] = value.strip().strip('"').strip("'")
except (OSError, UnicodeError) as exc:
    print(f"BLOCKED: environment file unreadable ({type(exc).__name__})")
    sys.exit(0)

for key in ("EXECUTION_MODE", "LIVE_TRADING_ENABLED", "EXCHANGE_PROVIDER",
            "OKX_PAPER_CUTOVER_ENABLED", "MARKET_DATA_EXCHANGE",
            "PAPER_FEE_BPS", "PAPER_SLIPPAGE_BPS"):
    print(f"{key}={entries.get(key, 'UNSET')}")

url = entries.get("DATABASE_URL", "")
if not url:
    print("BLOCKED: DATABASE_URL absent; positions, orders, migrations unknown")
    sys.exit(0)
try:
    u = urlsplit(url)
    if u.scheme not in ("postgres", "postgresql"):
        raise ValueError("Unsupported database URL scheme")
    env = dict(os.environ)
    env.update(PGHOST=u.hostname or "localhost",
               PGPORT=str(u.port or 5432),
               PGDATABASE=unquote(u.path.lstrip("/")),
               PGUSER=unquote(u.username or ""),
               PGPASSWORD=unquote(u.password or ""),
               PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=5000")
    # Only enumerate known table/column metadata. Position counts require verified schema.
    sql = """SELECT table_name, string_agg(column_name, ',' ORDER BY ordinal_position)
              FROM information_schema.columns
              WHERE table_schema='public' AND table_name IN
                ('execution_orders','execution_fills','agent_positions',
                 'positions','paper_positions','schema_migrations',
                 'applied_migrations','agents','agent_trades')
              GROUP BY table_name ORDER BY table_name;"""
    result = subprocess.run(["psql", "-X", "-v", "ON_ERROR_STOP=1",
                             "-A", "-t", "-F", " | ", "-c", sql],
                            env=env, capture_output=True, text=True, timeout=12)
    if result.returncode:
        print("BLOCKED: database metadata query failed (details suppressed)")
    else:
        print("DB_SCHEMA_METADATA_BEGIN")
        print(result.stdout.strip() or "NO_MATCHING_TABLES")
        print("DB_SCHEMA_METADATA_END")
        print("PENDING: positions, orders and migration states require schema-specific read-only queries")
except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
    print(f"BLOCKED: database metadata unavailable ({type(exc).__name__})")
PY
echo "=== CUTOVER READINESS ==="
echo "NOT_READY: this inventory does not validate OKX/USDC market history, FX, open positions or pending orders."
echo "NO_DEPLOY_OR_CONFIGURATION_CHANGE_PERFORMED"
