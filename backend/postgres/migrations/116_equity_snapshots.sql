-- Append-only equity snapshots with a hash chain (S1-lite,
-- docs/self-improving-system-plan.md, "S1. Oföränderlig mätning").
--
-- Additive: one new table, two functions and three triggers; no existing
-- table, row, PAPER behaviour, Risk Guard limit or LIVE setting changes.
--
-- * Every agent (every status, so retired and paused agents stay in the
--   record: no survivorship) and every benchmark price gets one row per
--   snapshot run, written by backend/scripts/snapshot_equity.py --apply
--   (tradingcenter-equity-snapshot.timer). The agent rows copy what the
--   system itself stored (agents equity, paper_accounts), they do not
--   re-price anything.
-- * The database computes the hash: a BEFORE INSERT trigger takes the
--   previous row of the same subject, refuses a non-increasing captured_at,
--   and sets row_hash = sha256(prev_hash | canonical row). A writer cannot
--   choose its own hash.
-- * UPDATE, DELETE and TRUNCATE are refused. Rewriting history needs a
--   superuser to drop the triggers and recompute every later hash; the
--   inventory report prints the newest hash per chain into the GitHub
--   Actions log, so such a rewrite is visible outside the database.
begin;

create table if not exists public.equity_snapshots (
  id bigserial primary key,
  snapshot_run_id uuid not null,
  snapshot_version text not null check (btrim(snapshot_version) <> ''),
  captured_at timestamptz not null,
  subject_kind text not null check (subject_kind in ('agent', 'benchmark')),
  subject_key text not null check (btrim(subject_key) <> ''),
  -- agent rows
  agent_id uuid references public.agents(id) on delete restrict,
  agent_number bigint,
  lineage text,
  agent_status text,
  execution_role text,
  strategy_version_id uuid,
  strategy_type text,
  genome_fingerprint text check (genome_fingerprint is null or length(genome_fingerprint) = 64),
  birth_capital_usd numeric(20, 8),
  gross_equity_usd numeric(20, 8),
  net_equity_usd numeric(20, 8),
  peak_net_equity_usd numeric(20, 8),
  cash_balance_usd numeric(20, 8),
  reserved_margin_usd numeric(20, 8),
  insolvency_deficit_usd numeric(20, 8),
  realized_pnl_usd numeric(20, 8),
  cumulative_exchange_fee_usd numeric(20, 8),
  cumulative_slippage_cost_usd numeric(20, 8),
  cumulative_funding_fee_usd numeric(20, 8),
  cumulative_ai_cost_usd numeric(20, 8),
  open_positions integer check (open_positions is null or open_positions >= 0),
  equity_source_updated_at timestamptz,
  -- benchmark rows
  venue text,
  symbol text,
  price_bid numeric(30, 12),
  price_ask numeric(30, 12),
  price_last numeric(30, 12),
  price_observed_at timestamptz,
  price_source text,
  -- both
  currency text not null check (btrim(currency) <> ''),
  prev_hash text check (prev_hash is null or length(prev_hash) = 64),
  row_hash text not null check (length(row_hash) = 64),
  created_at timestamptz not null default now(),
  unique (subject_kind, subject_key, captured_at),
  check (
    (
      subject_kind = 'agent'
      and agent_id is not null
      and subject_key = agent_id::text
      and net_equity_usd is not null
      and birth_capital_usd is not null
      and symbol is null
    )
    or (
      subject_kind = 'benchmark'
      and agent_id is null
      and symbol is not null
      and venue is not null
      and subject_key = venue || ':' || symbol
      and price_last is not null
      and price_last > 0
    )
  )
);

create index if not exists equity_snapshots_subject_idx
  on public.equity_snapshots (subject_kind, subject_key, id desc);
create index if not exists equity_snapshots_captured_idx
  on public.equity_snapshots (captured_at desc);

-- The canonical text of a row: every recorded field except the hash
-- columns, id and created_at. jsonb gives a stable key order and the
-- column types fix numeric scale, so the same row always hashes the same.
create or replace function public.equity_snapshot_canonical(
  r public.equity_snapshots
) returns text
language sql
stable
as $$
  select jsonb_build_object(
    'snapshot_run_id', r.snapshot_run_id,
    'snapshot_version', r.snapshot_version,
    'captured_at', to_char(r.captured_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
    'subject_kind', r.subject_kind,
    'subject_key', r.subject_key,
    'agent_id', r.agent_id,
    'agent_number', r.agent_number,
    'lineage', r.lineage,
    'agent_status', r.agent_status,
    'execution_role', r.execution_role,
    'strategy_version_id', r.strategy_version_id,
    'strategy_type', r.strategy_type,
    'genome_fingerprint', r.genome_fingerprint,
    'birth_capital_usd', r.birth_capital_usd::text,
    'gross_equity_usd', r.gross_equity_usd::text,
    'net_equity_usd', r.net_equity_usd::text,
    'peak_net_equity_usd', r.peak_net_equity_usd::text,
    'cash_balance_usd', r.cash_balance_usd::text,
    'reserved_margin_usd', r.reserved_margin_usd::text,
    'insolvency_deficit_usd', r.insolvency_deficit_usd::text,
    'realized_pnl_usd', r.realized_pnl_usd::text,
    'cumulative_exchange_fee_usd', r.cumulative_exchange_fee_usd::text,
    'cumulative_slippage_cost_usd', r.cumulative_slippage_cost_usd::text,
    'cumulative_funding_fee_usd', r.cumulative_funding_fee_usd::text,
    'cumulative_ai_cost_usd', r.cumulative_ai_cost_usd::text,
    'open_positions', r.open_positions,
    'equity_source_updated_at', to_char(r.equity_source_updated_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
    'venue', r.venue,
    'symbol', r.symbol,
    'price_bid', r.price_bid::text,
    'price_ask', r.price_ask::text,
    'price_last', r.price_last::text,
    'price_observed_at', to_char(r.price_observed_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
    'price_source', r.price_source,
    'currency', r.currency
  )::text
$$;

create or replace function public.equity_snapshots_chain()
returns trigger
language plpgsql
as $$
declare
  previous record;
begin
  -- One writer per subject at a time.
  perform pg_advisory_xact_lock(
    hashtextextended('equity_snapshots:' || new.subject_kind || ':' || new.subject_key, 0)
  );
  select row_hash, captured_at
    into previous
    from public.equity_snapshots
   where subject_kind = new.subject_kind
     and subject_key = new.subject_key
   order by id desc
   limit 1;
  if found and new.captured_at <= previous.captured_at then
    raise exception 'equity_snapshots: captured_at % is not after % for %:%',
      new.captured_at, previous.captured_at, new.subject_kind, new.subject_key;
  end if;
  new.prev_hash := case when found then previous.row_hash else null end;
  new.row_hash := encode(
    sha256(convert_to(
      coalesce(new.prev_hash, '') || '|' || public.equity_snapshot_canonical(new),
      'UTF8'
    )),
    'hex'
  );
  return new;
end
$$;

create or replace function public.equity_snapshots_append_only()
returns trigger
language plpgsql
as $$
begin
  raise exception 'equity_snapshots is append-only (% refused)', tg_op;
end
$$;

drop trigger if exists equity_snapshots_chain on public.equity_snapshots;
create trigger equity_snapshots_chain
  before insert on public.equity_snapshots
  for each row execute function public.equity_snapshots_chain();

drop trigger if exists equity_snapshots_no_update_delete on public.equity_snapshots;
create trigger equity_snapshots_no_update_delete
  before update or delete on public.equity_snapshots
  for each row execute function public.equity_snapshots_append_only();

drop trigger if exists equity_snapshots_no_truncate on public.equity_snapshots;
create trigger equity_snapshots_no_truncate
  before truncate on public.equity_snapshots
  for each statement execute function public.equity_snapshots_append_only();

commit;
