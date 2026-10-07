drop index if exists public.agent_decisions_run_symbol_unique;

create unique index if not exists agent_decisions_run_symbol_context_unique
  on public.agent_decisions (
    agent_id,
    symbol,
    intelligence_run_id,
    coalesce(
      strategy_snapshot #>>
        '{runtime_decision_context,decision_context_fingerprint}',
      'legacy'
    )
  )
  where intelligence_run_id is not null;
