-- Strategy Lab: AI cost reservations on the discovery run (docs/strategy-lab-ai-discovery.md,
-- "AI cost cap"). Before every strategy_discovery call the run reserves the
-- call's conservative maximum cost inside STRATEGY_LAB_DAILY_COST_LIMIT_USD,
-- in one transaction under an advisory lock. A completed call releases the
-- reservation once its real cost is in ai_usage. A call whose outcome is
-- unknown (timeout, interrupted worker) moves its reservation to
-- unsettled_cost_usd, which keeps counting as spent for that UTC day, so a
-- possible charge is never forgotten and never counted twice once released.
begin;

alter table public.strategy_lab_discovery_runs
  add column if not exists reserved_cost_usd numeric(20, 8) not null default 0
    check (reserved_cost_usd >= 0),
  add column if not exists unsettled_cost_usd numeric(20, 8) not null default 0
    check (unsettled_cost_usd >= 0);

commit;
