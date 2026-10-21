-- Strategy Lab: AI-discovered strategy proposals and their lifecycle.
--
-- strategy_lab_discovery_runs: one row per discovery attempt of the
-- Research Test-Robot (strategy_lab_discovery), also when it was skipped
-- (unchanged evidence, budget, pause) so every AI call and every decision
-- not to call is traceable.
-- strategy_lab_proposals: one row per validated AI proposal (a hypothesis,
-- never a tested strategy). The operator approves or rejects it; approval
-- builds frozen research candidates (strategy_candidates) that the Research
-- Hub tests on request. Nothing here grants PAPER, Risk Guard, promotion or
-- LIVE authority.
-- strategy_lab_proposal_events: append-only audit of every status change.
begin;

create table public.strategy_lab_discovery_runs (
  id uuid primary key default gen_random_uuid(),
  trigger text not null check (trigger in ('scheduled', 'manual')),
  status text not null
    check (status in ('running', 'completed', 'skipped', 'failed')),
  skip_reason text,
  evidence_fingerprint text,
  evidence_summary jsonb not null default '{}'::jsonb,
  universe jsonb not null default '{}'::jsonb,
  ai_calls integer not null default 0 check (ai_calls >= 0),
  provider text,
  model text,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  proposals_created integer not null default 0,
  duplicates integer not null default 0,
  invalid integer not null default 0,
  rejected_items jsonb not null default '[]'::jsonb,
  lessons jsonb not null default '[]'::jsonb,
  error text,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  check (status = 'running' or finished_at is not null),
  check (status <> 'skipped' or skip_reason is not null)
);

create index strategy_lab_discovery_runs_started_idx
  on public.strategy_lab_discovery_runs (started_at desc);

create table public.strategy_lab_proposals (
  id uuid primary key default gen_random_uuid(),
  discovery_run_id uuid references public.strategy_lab_discovery_runs(id)
    on delete restrict,
  status text not null check (status in (
    'proposed', 'approved', 'building', 'ready_for_test', 'rejected',
    'duplicate', 'build_failed', 'needs_capability',
    'awaiting_code_approval', 'code_work_approved'
  )),
  -- The exact strategy (rules, risk, symbols, timeframes) is unique; the
  -- logic fingerprint finds the same idea on other symbols/timeframes.
  spec_fingerprint text not null unique,
  logic_fingerprint text not null,
  spec_version text not null,
  spec jsonb not null,
  name text not null check (length(name) between 3 and 80),
  summary text not null check (length(summary) > 0),
  why text not null check (length(why) > 0),
  risk_management text,
  symbols text[] not null check (cardinality(symbols) between 1 and 4),
  timeframes integer[] not null check (cardinality(timeframes) between 1 and 3),
  indicators text[] not null default '{}',
  market_conditions jsonb not null default '{}'::jsonb,
  supporting_evidence jsonb not null default '[]'::jsonb,
  contradicting_evidence jsonb not null default '[]'::jsonb,
  similar_to jsonb not null default '[]'::jsonb,
  revisit jsonb,
  duplicate_of uuid references public.strategy_lab_proposals(id),
  complexity text not null check (complexity in ('low', 'medium', 'high')),
  required_capabilities jsonb not null default '[]'::jsonb,
  capability_analysis jsonb,
  estimated_code_cost_usd numeric(20, 8)
    check (estimated_code_cost_usd is null or estimated_code_cost_usd >= 0),
  evidence_fingerprint text,
  provider text not null,
  model text not null,
  version integer not null default 1 check (version >= 1),
  priority integer not null default 0,
  decided_at timestamptz,
  decided_by uuid,
  decided_by_email text,
  decision_reason text,
  build_attempts integer not null default 0 check (build_attempts >= 0),
  build_started_at timestamptz,
  build_finished_at timestamptz,
  build_error text,
  build jsonb,
  code_decided_at timestamptz,
  code_decided_by uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (status <> 'duplicate' or duplicate_of is not null),
  check (
    status in ('proposed', 'duplicate')
    or decided_at is not null
  ),
  check (status <> 'ready_for_test' or build is not null),
  check (status <> 'build_failed' or build_error is not null),
  check (status <> 'code_work_approved' or code_decided_at is not null)
);

create index strategy_lab_proposals_status_idx
  on public.strategy_lab_proposals (status, created_at desc);
create index strategy_lab_proposals_logic_idx
  on public.strategy_lab_proposals (logic_fingerprint);

create table public.strategy_lab_proposal_events (
  id bigint generated always as identity primary key,
  proposal_id uuid not null references public.strategy_lab_proposals(id)
    on delete restrict,
  event_type text not null,
  from_status text,
  to_status text,
  actor text not null,
  actor_user_id uuid,
  detail jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index strategy_lab_proposal_events_proposal_idx
  on public.strategy_lab_proposal_events (proposal_id, id);

create or replace function public.block_strategy_lab_event_mutation()
returns trigger language plpgsql as $$
begin
  raise exception 'Strategy Lab proposal events are append-only';
end;
$$;

create trigger strategy_lab_proposal_events_immutable
before update or delete on public.strategy_lab_proposal_events
for each row execute function public.block_strategy_lab_event_mutation();

commit;
