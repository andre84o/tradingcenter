-- Strategy contracts (S4, docs/self-improving-system-plan.md, "Kontraktet";
-- docs/architecture.md, "Strategy contract and the Shadow ledger gate").
--
-- Additive: one new table and its triggers. No existing table, row, PAPER
-- behaviour, Risk Guard limit, Promotion Gate rule or LIVE setting changes.
--
-- One row per strategy version: what its validation promised (expected
-- trades per day, window returns, the deepest window drawdown), computed by
-- app.services.strategy_contract from the immutable
-- strategy_versions.provenance.candidate_validation_summary and frozen the
-- first time PAPER Shadow or the PAPER probation needs it. Append-only
-- (UPDATE, DELETE and TRUNCATE refused): the promise a strategy is judged
-- against can never be changed after the fact.
begin;

create table if not exists public.strategy_contracts (
  id bigserial primary key,
  strategy_version_id uuid not null unique
    references public.strategy_versions(id) on delete restrict,
  contract_version text not null check (btrim(contract_version) <> ''),
  expected_trades_per_day numeric(20, 8) not null
    check (expected_trades_per_day >= 0),
  mean_window_return_pct numeric(20, 8),
  worst_window_return_pct numeric(20, 8),
  max_window_drawdown_pct numeric(20, 8)
    check (max_window_drawdown_pct is null or max_window_drawdown_pct >= 0),
  contract jsonb not null,
  source_fingerprint text not null check (length(source_fingerprint) = 64),
  created_at timestamptz not null default now()
);

create or replace function public.strategy_contracts_append_only()
returns trigger
language plpgsql
as $$
begin
  raise exception 'strategy_contracts is append-only (% refused)', tg_op;
end
$$;

drop trigger if exists strategy_contracts_no_update_delete
  on public.strategy_contracts;
create trigger strategy_contracts_no_update_delete
  before update or delete on public.strategy_contracts
  for each row execute function public.strategy_contracts_append_only();

drop trigger if exists strategy_contracts_no_truncate
  on public.strategy_contracts;
create trigger strategy_contracts_no_truncate
  before truncate on public.strategy_contracts
  for each statement execute function public.strategy_contracts_append_only();

commit;
