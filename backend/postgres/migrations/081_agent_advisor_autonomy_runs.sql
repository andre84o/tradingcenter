begin;

-- Agent Strategy Advisor: autonomy run log.
--
-- One row per autonomous learning cycle in tradingcenter-learning.service,
-- whatever its outcome (ran, skipped, blocked). The row is the cycle's
-- heartbeat: the interval/backoff guard reads it, and the dashboard shows
-- the last status, the missing evidence sources and why each agent was or
-- was not analysed, so the chain never stalls silently. Descriptive only;
-- no execution, genome, Risk Guard, promotion or LIVE authority.
-- Idempotent.

create table if not exists public.agent_advisor_autonomy_runs (
  id uuid primary key default gen_random_uuid(),
  autonomy_version text not null,
  status text not null
    check (
      status in (
        'ran',
        'blocked_evidence_unavailable',
        'blocked_queue_disabled',
        'failed'
      )
    ),
  counts jsonb not null default '{}'::jsonb,
  missing_sources jsonb not null default '[]'::jsonb,
  agents jsonb not null default '[]'::jsonb,
  settings jsonb not null default '{}'::jsonb,
  error text,
  execution_authority boolean not null default false
    check (execution_authority = false),
  observed_at timestamptz not null default now(),
  created_at timestamptz not null default now()
);

create index if not exists agent_advisor_autonomy_runs_observed_idx
  on public.agent_advisor_autonomy_runs(observed_at desc);

commit;
