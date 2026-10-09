begin;

-- Agent Strategy Advisor phase 3: autonomous learning integration.
--
-- Two append-friendly tables and one index. Nothing here grants execution,
-- genome, Risk Guard, promotion or LIVE authority; rows are descriptive
-- analyses and a follow-up ledger over hypotheses the existing research
-- chain validates.

-- Per-agent inactivity analyses across market periods. One row per agent
-- and dataset fingerprint; unchanged evidence is a no-op.
create table if not exists public.agent_advisor_inactivity_analyses (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references public.agents(id) on delete cascade,
  lineage text not null,
  analysis_version text not null,
  window_days integer not null check (window_days > 0),
  dataset_fingerprint text not null,
  classification text not null
    check (
      classification in (
        'legitimate_waiting',
        'miscalibrated_threshold',
        'structural',
        'trading',
        'insufficient_evidence'
      )
    ),
  confidence text not null check (confidence in ('high', 'medium', 'low')),
  summary jsonb not null default '{}'::jsonb,
  periods jsonb not null default '[]'::jsonb,
  hypothesis jsonb,
  hypothesis_identity_fingerprint text,
  hand_off jsonb not null default '{}'::jsonb,
  execution_authority boolean not null default false
    check (execution_authority = false),
  observed_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (agent_id, analysis_version, dataset_fingerprint)
);

create index if not exists agent_advisor_inactivity_agent_created_idx
  on public.agent_advisor_inactivity_analyses(agent_id, created_at desc);

-- Follow-up ledger: the latest observed stage and outcome of every
-- parameter-track hypothesis, so the advisor can learn from rejected or
-- blocked hypotheses and show where a proposal stands in PAPER.
create table if not exists public.agent_advisor_hypothesis_outcomes (
  hypothesis_identity_fingerprint text primary key,
  evolution_run_id uuid not null,
  candidate_id uuid,
  lineage text,
  parameter text,
  direction text,
  created_by text,
  stage text not null
    check (
      stage in (
        'queued',
        'running',
        'validated',
        'rejected',
        'blocked',
        'failed',
        'bridge_waiting',
        'bridge_blocked',
        'challenger',
        'shadow',
        'shadow_completed',
        'promotion_deferred',
        'promotion_invalidated',
        'promotion_rejected',
        'promoted',
        'rolled_back',
        'archived'
      )
    ),
  outcome text not null
    check (outcome in ('pending', 'supported', 'not_supported', 'inconclusive', 'blocked')),
  reason_code text,
  lesson jsonb not null default '{}'::jsonb,
  stage_history jsonb not null default '[]'::jsonb,
  first_observed_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  execution_authority boolean not null default false
    check (execution_authority = false)
);

create index if not exists agent_advisor_hypothesis_outcomes_lineage_idx
  on public.agent_advisor_hypothesis_outcomes(lineage, updated_at desc);

-- The advisor and the inactivity analysis scan agent decisions by agent and
-- time; the existing indexes cover other access paths only.
create index if not exists agent_decisions_agent_created_idx
  on public.agent_decisions(agent_id, created_at desc);

commit;
