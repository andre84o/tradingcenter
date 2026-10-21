-- Capability Center AI code repair: one workflow run per dispatch.
--
-- Extends migration 094 (docs/capability-center.md, "One run per dispatch").
-- The research worker stores the SHA-256 of the signed manifest it is about
-- to dispatch (dispatch_manifest_sha256, dispatched_at). The workflow asks
-- the API, with its GitHub OIDC token, to authorize the run before the agent
-- starts and again before it publishes a pull request; the API binds the
-- first authorized run (workflow_run_id, authorized_run_attempt) under a row
-- lock and refuses every other run, an older manifest, a revoked, finished
-- or stale approval. restart_allowed (granted at restart_allowed_at) is the
-- operator's single-use, time-limited permission for one re-run attempt of
-- the bound run. Every decision is an audit event.
begin;

alter table public.research_capability_repair_jobs
  add column dispatch_manifest_sha256 text
    check (dispatch_manifest_sha256 ~ '^[0-9a-f]{64}$'),
  add column dispatched_at timestamptz,
  add column authorized_run_attempt integer
    check (authorized_run_attempt >= 1),
  add column restart_allowed boolean not null default false,
  add column restart_allowed_at timestamptz;

alter table public.research_capability_repair_events
  drop constraint research_capability_repair_events_event_type_check;

alter table public.research_capability_repair_events
  add constraint research_capability_repair_events_event_type_check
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
        'cancelled',
        'run_authorized',
        'run_refused',
        'publish_authorized',
        'restart_allowed',
        'revoked'
      )
    );

commit;
