#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
ENV_FILE="${ENV_FILE:-/etc/tradingcenter/.env}"
MIGRATIONS_DIR="$APP_DIR/backend/postgres/migrations"
MANIFEST="$MIGRATIONS_DIR/manifest.txt"
MODE="verify"
DATABASE_URL_OVERRIDE=""

usage() {
  cat <<'EOF'
Usage:
  deploy/apply-postgres-migrations.sh --verify-only
  deploy/apply-postgres-migrations.sh --apply [--database-url URL]

--verify-only validates that manifest.txt contains every SQL migration exactly
once, in the frozen order. It never connects to PostgreSQL.

--apply is intended for a fresh database or a database previously initialized
by this runner. It refuses a non-empty legacy database that has no migration
ledger, because silently baselining historical migrations is not auditable.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --verify-only)
      MODE="verify"
      shift
      ;;
    --apply)
      MODE="apply"
      shift
      ;;
    --database-url)
      DATABASE_URL_OVERRIDE="${2:-}"
      shift 2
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

if [[ ! -d "$MIGRATIONS_DIR" ]]; then
  echo "Missing migrations directory: $MIGRATIONS_DIR" >&2
  exit 1
fi
if [[ ! -f "$MANIFEST" ]]; then
  echo "Missing migration manifest: $MANIFEST" >&2
  exit 1
fi

mapfile -t manifest_entries < <(
  sed -e 's/[[:space:]]*$//' "$MANIFEST"     | grep -Ev '^[[:space:]]*(#|$)'
)
mapfile -t sql_files < <(
  find "$MIGRATIONS_DIR"     -maxdepth 1     -type f     -name '[0-9][0-9][0-9]_*.sql'     -printf '%f\n'     | LC_ALL=C sort
)

if [[ "${#manifest_entries[@]}" -ne "${#sql_files[@]}" ]]; then
  echo "Migration manifest mismatch: manifest=${#manifest_entries[@]} files=${#sql_files[@]}" >&2
  diff -u     <(printf '%s\n' "${manifest_entries[@]}")     <(printf '%s\n' "${sql_files[@]}")     || true
  exit 1
fi

for i in "${!sql_files[@]}"; do
  if [[ "${manifest_entries[$i]}" != "${sql_files[$i]}" ]]; then
    echo "Migration manifest order/content mismatch" >&2
    diff -u       <(printf '%s\n' "${manifest_entries[@]}")       <(printf '%s\n' "${sql_files[@]}")       || true
    exit 1
  fi
done

duplicate_prefixes="$(
  printf '%s\n' "${manifest_entries[@]}"     | cut -d_ -f1     | sort     | uniq -d     | paste -sd, -
)"

echo "[migrations] manifest_ok count=${#manifest_entries[@]}"
echo "[migrations] duplicate_numeric_prefixes=${duplicate_prefixes:-none}"
echo "[migrations] identity=full_filename"

if [[ "$MODE" == "verify" ]]; then
  exit 0
fi

if ! command -v psql >/dev/null 2>&1; then
  echo "psql is required for --apply" >&2
  exit 1
fi
if ! command -v sha256sum >/dev/null 2>&1; then
  echo "sha256sum is required for --apply" >&2
  exit 1
fi

if [[ -n "$DATABASE_URL_OVERRIDE" ]]; then
  DATABASE_URL="$DATABASE_URL_OVERRIDE"
else
  if [[ ! -f "$ENV_FILE" ]]; then
    echo "Missing environment file: $ENV_FILE" >&2
    exit 1
  fi
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is required" >&2
  exit 1
fi

psql "$DATABASE_URL" -v ON_ERROR_STOP=1 <<'SQL'
create table if not exists public.tradingcenter_schema_migrations (
  filename text primary key,
  checksum_sha256 text not null check (length(checksum_sha256) = 64),
  status text not null check (status in ('applying', 'applied', 'failed')),
  started_at timestamptz not null default now(),
  applied_at timestamptz,
  failure_note text
);
SQL

ledger_count="$(
  psql "$DATABASE_URL" -Atqc     "select count(*) from public.tradingcenter_schema_migrations;"
)"
public_table_count="$(
  psql "$DATABASE_URL" -Atqc "
    select count(*)
    from pg_catalog.pg_tables
    where schemaname = 'public'
      and tablename <> 'tradingcenter_schema_migrations';
  "
)"

if [[ "$ledger_count" == "0" && "$public_table_count" != "0" ]]; then
  cat >&2 <<EOF
[migrations] refusing legacy non-empty database without migration ledger.
[migrations] public_tables=$public_table_count
[migrations] This runner never guesses which historical migrations were applied.
[migrations] Use --verify-only on an existing legacy VPS; use --apply on a fresh DB.
EOF
  exit 1
fi

for migration in "${manifest_entries[@]}"; do
  path="$MIGRATIONS_DIR/$migration"
  checksum="$(sha256sum "$path" | awk '{print $1}')"

  ledger_row="$(
    psql "$DATABASE_URL"       -v ON_ERROR_STOP=1       -v migration="$migration"       -At <<'SQL'
select status || '|' || checksum_sha256
from public.tradingcenter_schema_migrations
where filename = :'migration';
SQL
  )"

  if [[ -n "$ledger_row" ]]; then
    status="${ledger_row%%|*}"
    recorded_checksum="${ledger_row#*|}"
    if [[ "$recorded_checksum" != "$checksum" ]]; then
      echo "[migrations] checksum drift: $migration" >&2
      echo "[migrations] recorded=$recorded_checksum current=$checksum" >&2
      exit 1
    fi
    if [[ "$status" == "applied" ]]; then
      echo "[migrations] skip applied $migration"
      continue
    fi
    echo "[migrations] refusing unresolved status=$status migration=$migration" >&2
    echo "[migrations] inspect the database before any retry" >&2
    exit 1
  fi

  psql "$DATABASE_URL"     -v ON_ERROR_STOP=1     -v migration="$migration"     -v checksum="$checksum" <<'SQL'
insert into public.tradingcenter_schema_migrations (
  filename,
  checksum_sha256,
  status
)
values (
  :'migration',
  :'checksum',
  'applying'
);
SQL

  echo "[migrations] applying $migration"
  if psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$path"; then
    psql "$DATABASE_URL"       -v ON_ERROR_STOP=1       -v migration="$migration" <<'SQL'
update public.tradingcenter_schema_migrations
set status = 'applied',
    applied_at = now(),
    failure_note = null
where filename = :'migration'
  and status = 'applying';
SQL
  else
    psql "$DATABASE_URL"       -v ON_ERROR_STOP=1       -v migration="$migration" <<'SQL' || true
update public.tradingcenter_schema_migrations
set status = 'failed',
    failure_note = 'psql migration command failed'
where filename = :'migration'
  and status = 'applying';
SQL
    echo "[migrations] failed $migration" >&2
    exit 1
  fi
done

applied="$(
  psql "$DATABASE_URL" -Atqc "
    select count(*)
    from public.tradingcenter_schema_migrations
    where status = 'applied';
  "
)"
echo "[migrations] complete applied=$applied expected=${#manifest_entries[@]}"

if [[ "$applied" != "${#manifest_entries[@]}" ]]; then
  echo "[migrations] applied migration count mismatch" >&2
  exit 1
fi
