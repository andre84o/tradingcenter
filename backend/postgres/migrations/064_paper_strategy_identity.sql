begin;

-- PAPER Strategy Identity v1.
--
-- Freeze the exact strategy identity used by each PAPER decision and carry the
-- entry identity into completed trade-learning episodes. Both columns stay
-- nullable for legacy/evolution data where no immutable Strategy Version
-- exists. genome_fingerprint is the deterministic fallback identity.
alter table public.agent_decisions
  add column if not exists strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  add column if not exists genome_fingerprint text
    check (
      genome_fingerprint is null
      or length(genome_fingerprint) = 64
    );

create index if not exists
  agent_decisions_strategy_identity_idx
  on public.agent_decisions(
    strategy_version_id,
    genome_fingerprint,
    created_at desc
  );

alter table public.trade_learning_outcomes
  add column if not exists entry_strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  add column if not exists entry_genome_fingerprint text
    check (
      entry_genome_fingerprint is null
      or length(entry_genome_fingerprint) = 64
    );

create index if not exists
  trade_learning_outcomes_strategy_identity_idx
  on public.trade_learning_outcomes(
    entry_strategy_version_id,
    entry_genome_fingerprint,
    symbol,
    closed_at desc
  );

commit;
