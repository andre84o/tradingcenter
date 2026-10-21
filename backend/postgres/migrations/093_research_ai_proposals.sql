-- Research Test-Robot AI proposals (Research Hub). When a queued research
-- test is rejected or makes no trades, the robot asks the research_proposal
-- AI role (DeepSeek) for one allow-listed parameter change and stores it
-- here. The operator approves it in the Research Hub; the next robot run
-- turns an approved proposal into a new pending queue entry on the next
-- unused period. Nothing changes a frozen spec, a candidate, the Knowledge
-- Bank, PAPER or LIVE.
begin;

create table public.research_ai_proposals (
  id uuid primary key default gen_random_uuid(),
  queue_entry_id text not null unique,
  strategy_family text not null,
  spec_version text not null,
  symbols text[] not null,
  test_period_start date not null,
  test_period_end date not null,
  -- The overrides the tested entry already had (empty for a frozen spec).
  base_parameter_overrides jsonb not null default '{}'::jsonb,
  experiment_ids uuid[] not null default '{}',
  status text not null
    check (status in ('proposed', 'invalid', 'approved', 'queued')),
  explanation text not null check (length(explanation) > 0),
  parameter text,
  current_value numeric(20, 8),
  proposed_value numeric(20, 8),
  provider text not null,
  model text not null,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  created_at timestamptz not null default now(),
  approved_at timestamptz,
  approved_by uuid,
  queued_at timestamptz,
  rerun_entry_id text,
  check (
    status = 'invalid'
    or (parameter is not null and proposed_value is not null)
  ),
  check (status not in ('approved', 'queued') or approved_at is not null),
  check (status <> 'queued' or rerun_entry_id is not null)
);

create index research_ai_proposals_experiment_ids_idx
  on public.research_ai_proposals using gin (experiment_ids);

create index research_ai_proposals_approved_idx
  on public.research_ai_proposals (approved_at)
  where status = 'approved';

commit;
