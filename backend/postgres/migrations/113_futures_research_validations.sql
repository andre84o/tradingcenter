-- Futures research validations (docs/multi-venue-inventory.md,
-- "Futures-valideringsresultat").
--
-- Additive only, one new table. A futures LONG/SHORT validation of a research
-- candidate on OKX FUTURES history (backend/scripts/validate_futures_candidate.py,
-- P8c2) was so far only printed as JSON. It is stored here, apart from
-- ``research_experiments``: that table has no venue or market type and about
-- twenty readers (Challenger gate, evidence calibration, learning, Knowledge
-- Bank, Strategy Lab discovery) read it as Kraken SPOT evidence, so a futures
-- row there would become spot evidence. Nothing but the futures validation
-- script writes this table, and only Strategy Lab reads it, labelled
-- OKX FUTURES research (backend/tests/test_futures_research_records.py keeps
-- the reader list explicit).
--
-- A row is research evidence only: it never changes a candidate's status,
-- origin or Challenger path (P8a refuses a futures Champion anyway), never
-- prices an order and touches no PAPER, Risk Guard, permission or LIVE table.
begin;

create table if not exists public.futures_research_validations (
  id uuid primary key default gen_random_uuid(),
  -- Cascades like research_validation_checkpoints when an operator deletes
  -- the candidate (docs/deletion.md).
  candidate_id uuid not null
    references public.strategy_candidates(id) on delete cascade,
  venue text not null check (venue = 'okx'),
  market_type text not null check (market_type = 'FUTURES'),
  symbol text not null check (strpos(symbol, ':') > 0),
  direction text not null check (direction in ('long', 'short')),
  leverage numeric(6, 3) not null check (leverage >= 1 and leverage <= 3),
  initial_capital numeric(30, 12) not null check (initial_capital > 0),
  accounting_currency text not null check (btrim(accounting_currency) <> ''),
  period_start timestamptz not null,
  period_end timestamptz not null,
  test_days integer check (test_days is null or test_days > 0),
  walk_forward_anchor text
    check (walk_forward_anchor is null
           or walk_forward_anchor in ('train', 'test_start')),
  window_count integer not null check (window_count >= 0),
  trade_count integer not null check (trade_count >= 0),
  mean_return_pct numeric(20, 8),
  profit_factor numeric(20, 8),
  gate_eligible boolean not null,
  validation_version text not null check (btrim(validation_version) <> ''),
  engine_version text not null check (btrim(engine_version) <> ''),
  checkpoint_fingerprint text not null check (btrim(checkpoint_fingerprint) <> ''),
  -- The script's complete result (windows, benchmarks, costs, contract
  -- terms, gate) exactly as computed.
  result jsonb not null check (jsonb_typeof(result) = 'object'),
  source text not null check (source in ('validation_run', 'json_import')),
  source_file text,
  recorded_at timestamptz not null default now(),
  check (period_start < period_end),
  check ((source = 'json_import') = (source_file is not null)),
  -- The same inputs (fingerprint: candidate, side, leverage, capital,
  -- period, contract terms) under the same version are one result.
  unique (candidate_id, checkpoint_fingerprint, validation_version)
);

create index if not exists futures_research_validations_candidate_idx
  on public.futures_research_validations (candidate_id, recorded_at desc);

commit;
