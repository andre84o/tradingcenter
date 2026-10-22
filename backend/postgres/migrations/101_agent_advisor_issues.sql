-- Strategy Advisor issue ledger.
--
-- The advisor report is recomputed from current evidence, so a finding can
-- disappear when a window moves or a source is down. This ledger keeps one
-- persistent issue per stable identity (problem type, agent or component,
-- symbol, strategy version) with its observation history, the per-issue AI
-- analyses, the operator's approvals of one exact action, and an
-- append-only event log. An issue becomes RESOLVED_VERIFIED only when the
-- deterministic verification probe saw the healthy condition positively;
-- disappearing, a missing source, an AI opinion, a pull request or a queued
-- job never closes it. Rows carry no PAPER, LIVE, Risk Guard, genome or
-- promotion authority.
begin;

create table public.agent_advisor_issues (
  id uuid primary key default gen_random_uuid(),
  issue_key text not null unique check (btrim(issue_key) <> ''),
  identity_version text not null,
  identity jsonb not null check (jsonb_typeof(identity) = 'object'),
  problem_type text not null check (btrim(problem_type) <> ''),
  problem_kind text not null,
  category text not null,
  scope_type text not null check (scope_type in ('agent', 'system')),
  agent_id uuid,
  agent_number integer,
  lineage text,
  symbol text,
  component text,
  strategy_version_id text,
  genome_fingerprint text,
  status text not null default 'OPEN'
    check (
      status in (
        'OPEN',
        'ANALYZING',
        'AWAITING_APPROVAL',
        'FIX_PENDING',
        'FIX_IN_PROGRESS',
        'VERIFYING',
        'RESOLVED_VERIFIED',
        'REOPENED',
        'BLOCKED'
      )
    ),
  status_reason text,
  status_before_analysis text,
  analyzing_since timestamptz,
  presence text not null default 'observed'
    check (presence in ('observed', 'clean', 'not_observed', 'source_unavailable', 'superseded')),
  severity text not null check (severity in ('critical', 'warning', 'info')),
  evidence_label text not null
    check (evidence_label in ('VERIFIED', 'OBSERVED', 'HYPOTHESIS', 'INSUFFICIENT_EVIDENCE', 'STALE')),
  data_completeness jsonb not null default '{}'::jsonb
    check (jsonb_typeof(data_completeness) = 'object'),
  route text not null,
  duplicate_of_key text,
  title jsonb not null default '{}'::jsonb check (jsonb_typeof(title) = 'object'),
  latest_finding jsonb not null default '{}'::jsonb
    check (jsonb_typeof(latest_finding) = 'object'),
  linked jsonb not null default '{}'::jsonb check (jsonb_typeof(linked) = 'object'),
  evidence_fingerprint text not null,
  report_fingerprint text,
  first_observed_at timestamptz not null,
  last_observed_at timestamptz not null,
  last_evaluated_at timestamptz not null,
  observation_count integer not null default 1 check (observation_count >= 0),
  clean_observation_count integer not null default 0 check (clean_observation_count >= 0),
  first_clean_at timestamptz,
  verification jsonb not null default '{}'::jsonb
    check (jsonb_typeof(verification) = 'object'),
  resolved_at timestamptz,
  reopen_count integer not null default 0 check (reopen_count >= 0),
  execution_authority boolean not null default false
    check (execution_authority = false),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (status <> 'RESOLVED_VERIFIED' or resolved_at is not null)
);

create index agent_advisor_issues_status_idx
  on public.agent_advisor_issues (status, last_observed_at desc);

create index agent_advisor_issues_agent_idx
  on public.agent_advisor_issues (agent_id, last_observed_at desc);

create table public.agent_advisor_issue_analyses (
  id uuid primary key default gen_random_uuid(),
  issue_id uuid not null references public.agent_advisor_issues(id),
  evidence_fingerprint text not null check (btrim(evidence_fingerprint) <> ''),
  prompt_version text not null,
  status text not null check (status in ('valid', 'invalid')),
  analysis jsonb not null default '{}'::jsonb check (jsonb_typeof(analysis) = 'object'),
  validation jsonb not null default '{}'::jsonb check (jsonb_typeof(validation) = 'object'),
  requested_by uuid,
  provider text not null,
  model text not null,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  execution_authority boolean not null default false
    check (execution_authority = false),
  created_at timestamptz not null default now()
);

create index agent_advisor_issue_analyses_issue_idx
  on public.agent_advisor_issue_analyses (issue_id, created_at desc);

create table public.agent_advisor_issue_actions (
  id uuid primary key default gen_random_uuid(),
  issue_id uuid not null references public.agent_advisor_issues(id),
  route text not null,
  action_fingerprint text not null check (btrim(action_fingerprint) <> ''),
  evidence_fingerprint text not null,
  plan jsonb not null check (jsonb_typeof(plan) = 'object'),
  prompt_sha256 text,
  status text not null
    check (status in ('approved', 'executing', 'completed', 'failed', 'rejected', 'cancelled')),
  status_reason text,
  decided_by uuid not null,
  decided_by_email text,
  decided_at timestamptz not null default now(),
  result jsonb not null default '{}'::jsonb check (jsonb_typeof(result) = 'object'),
  evolution_run_id text,
  candidate_id text,
  pr_number integer check (pr_number is null or pr_number > 0),
  pr_url text,
  pr_state text,
  pr_merged_at timestamptz,
  merge_commit_sha text,
  deployed_release_sha text,
  deployed_at timestamptz,
  next_check_at timestamptz not null default now(),
  merge_allowed boolean not null default false check (merge_allowed = false),
  execution_authority boolean not null default false
    check (execution_authority = false),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (issue_id, action_fingerprint)
);

-- One open action per issue: a double click or two operators approving at
-- the same time end with one action.
create unique index agent_advisor_issue_actions_one_open_idx
  on public.agent_advisor_issue_actions (issue_id)
  where status in ('approved', 'executing');

create table public.agent_advisor_issue_events (
  id bigserial primary key,
  issue_id uuid not null references public.agent_advisor_issues(id),
  action_id uuid references public.agent_advisor_issue_actions(id),
  event_type text not null
    check (
      event_type in (
        'opened',
        'evidence_changed',
        'status_changed',
        'not_observed',
        'source_unavailable',
        'superseded',
        'verification_started',
        'verification_failed',
        'resolved_verified',
        'reopened',
        'analysis_started',
        'analysis_completed',
        'analysis_failed',
        'action_approved',
        'action_rejected',
        'action_started',
        'action_progress',
        'action_completed',
        'action_failed',
        'action_cancelled',
        'pr_linked'
      )
    ),
  actor text not null check (btrim(actor) <> ''),
  from_status text,
  to_status text,
  payload jsonb not null default '{}'::jsonb check (jsonb_typeof(payload) = 'object'),
  created_at timestamptz not null default now()
);

create index agent_advisor_issue_events_issue_idx
  on public.agent_advisor_issue_events (issue_id, created_at, id);

commit;
