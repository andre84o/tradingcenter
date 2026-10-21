-- Capability Center: stored AI analyses of capability issues and the
-- operator-approved AI code repair jobs that follow from them.
--
-- An analysis is written by the capability_diagnosis AI role (DeepSeek
-- Flash) from the deterministic diagnosis only, and reused for every issue
-- with the same evidence fingerprint and prompt version. A repair job is
-- created only when the operator approves one exact analysis plan; it is
-- bound to the issue, the evidence, the plan, the base commit, the allowed
-- paths and tools and a budget. The job runs in GitHub Actions on a
-- separate branch and ends in a draft pull request; nothing here merges,
-- deploys or touches PAPER, LIVE or Risk Guard.
begin;

create table public.research_capability_analyses (
  id uuid primary key default gen_random_uuid(),
  issue_id text not null check (btrim(issue_id) <> ''),
  feature_key text not null,
  evidence_fingerprint text not null check (btrim(evidence_fingerprint) <> ''),
  prompt_version text not null,
  status text not null check (status in ('valid', 'invalid')),
  trigger text not null check (trigger in ('operator', 'automatic')),
  requested_by uuid,
  summary text,
  root_cause text,
  root_cause_certainty text
    check (root_cause_certainty in ('verified', 'probable', 'unknown')),
  plan jsonb not null default '{}'::jsonb check (jsonb_typeof(plan) = 'object'),
  assessment jsonb not null default '{}'::jsonb
    check (jsonb_typeof(assessment) = 'object'),
  plan_fingerprint text,
  validation jsonb not null default '{}'::jsonb
    check (jsonb_typeof(validation) = 'object'),
  plan_decision text check (plan_decision in ('rejected')),
  plan_decided_by uuid,
  plan_decided_at timestamptz,
  plan_decision_reason text,
  provider text not null,
  model text not null,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  created_at timestamptz not null default now(),
  check (status = 'invalid' or (summary is not null and plan_fingerprint is not null))
);

create index research_capability_analyses_evidence_idx
  on public.research_capability_analyses (evidence_fingerprint, prompt_version, created_at desc);

create index research_capability_analyses_issue_idx
  on public.research_capability_analyses (issue_id, created_at desc);

create table public.research_capability_repair_jobs (
  id uuid primary key default gen_random_uuid(),
  issue_id text not null check (btrim(issue_id) <> ''),
  feature_key text not null,
  evidence_fingerprint text not null,
  analysis_id uuid not null references public.research_capability_analyses(id),
  plan_fingerprint text not null,
  approval_fingerprint text not null unique,
  base_commit text,
  scope jsonb not null check (jsonb_typeof(scope) = 'object'),
  budget_usd numeric(20, 4) not null check (budget_usd > 0),
  max_attempts integer not null default 1 check (max_attempts between 1 and 3),
  attempt_count integer not null default 0 check (attempt_count >= 0),
  approved_by uuid not null,
  approved_at timestamptz not null default now(),
  status text not null default 'approved'
    check (
      status in (
        'approved',
        'dispatched',
        'running',
        'pr_created',
        'merged',
        'deployed',
        'verified',
        'failed',
        'cancelled'
      )
    ),
  status_reason text,
  branch text,
  workflow_run_id bigint,
  workflow_run_url text,
  pr_number integer,
  pr_url text,
  pr_state text,
  merged_at timestamptz,
  merge_commit_sha text,
  deployed_release_sha text,
  deployed_at timestamptz,
  verified_at timestamptz,
  changed_files jsonb not null default '[]'::jsonb
    check (jsonb_typeof(changed_files) = 'array'),
  tests jsonb not null default '{}'::jsonb check (jsonb_typeof(tests) = 'object'),
  agent_cost_usd numeric(20, 8),
  error text,
  worker_id text,
  lease_until timestamptz,
  next_check_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- One open repair per issue: a double click or a second approval of the
-- same issue cannot start a parallel repair.
create unique index research_capability_repair_jobs_one_open_idx
  on public.research_capability_repair_jobs (issue_id)
  where status in ('approved', 'dispatched', 'running', 'pr_created', 'merged', 'deployed');

create index research_capability_repair_jobs_due_idx
  on public.research_capability_repair_jobs (next_check_at)
  where status in ('approved', 'dispatched', 'running', 'pr_created', 'merged', 'deployed');

create table public.research_capability_repair_events (
  id bigserial primary key,
  job_id uuid references public.research_capability_repair_jobs(id),
  analysis_id uuid references public.research_capability_analyses(id),
  issue_id text not null,
  event_type text not null
    check (
      event_type in (
        'plan_rejected',
        'approved',
        'dispatched',
        'dispatch_blocked',
        'run_started',
        'run_failed',
        'pr_created',
        'merged',
        'pr_closed',
        'deployed',
        'verified',
        'verification_failed',
        'cancelled'
      )
    ),
  actor text not null check (btrim(actor) <> ''),
  payload jsonb not null default '{}'::jsonb check (jsonb_typeof(payload) = 'object'),
  created_at timestamptz not null default now()
);

create index research_capability_repair_events_issue_idx
  on public.research_capability_repair_events (issue_id, created_at, id);

commit;
