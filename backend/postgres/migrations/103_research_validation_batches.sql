-- Research Validation v2 (docs/architecture.md, "Research Validation v2:
-- validation batches and generations"). The Test-Robot analyses a whole
-- finished validation batch (development blocks only, never the holdout)
-- with the research_proposal AI role and may propose several separate,
-- allow-listed parameter changes. Each change is one row here, numbered by
-- proposal_index under the batch's anchor queue entry; the operator
-- approves or declines each one. An approved change queues a new
-- generation batch (a derived, frozen version) on the development blocks.
-- Legacy one-proposal-per-entry rows keep proposal_index 0. Research only:
-- nothing here changes a frozen spec, a candidate, PAPER or LIVE.
begin;

alter table public.research_ai_proposals
  add column if not exists batch_id text,
  add column if not exists proposal_index smallint not null default 0,
  add column if not exists generation integer,
  add column if not exists lineage_root text,
  add column if not exists resulting_overrides jsonb,
  add column if not exists variants_tested integer,
  add column if not exists invalid_reason text,
  add column if not exists declined_at timestamptz,
  add column if not exists declined_by uuid;

alter table public.research_ai_proposals
  drop constraint if exists research_ai_proposals_proposal_index_check;
alter table public.research_ai_proposals
  add constraint research_ai_proposals_proposal_index_check
  check (proposal_index between 0 and 9);

alter table public.research_ai_proposals
  drop constraint if exists research_ai_proposals_generation_check;
alter table public.research_ai_proposals
  add constraint research_ai_proposals_generation_check
  check (generation is null or generation >= 0);

-- Several proposals per analysed batch: unique per entry and index.
alter table public.research_ai_proposals
  drop constraint if exists research_ai_proposals_queue_entry_id_key;
alter table public.research_ai_proposals
  drop constraint if exists research_ai_proposals_entry_index_key;
alter table public.research_ai_proposals
  add constraint research_ai_proposals_entry_index_key
  unique (queue_entry_id, proposal_index);

-- The operator may decline a proposal.
alter table public.research_ai_proposals
  drop constraint if exists research_ai_proposals_status_check;
alter table public.research_ai_proposals
  add constraint research_ai_proposals_status_check
  check (status in ('proposed', 'invalid', 'approved', 'queued', 'declined'));
alter table public.research_ai_proposals
  drop constraint if exists research_ai_proposals_declined_check;
alter table public.research_ai_proposals
  add constraint research_ai_proposals_declined_check
  check (status <> 'declined' or declined_at is not null);

create index if not exists research_ai_proposals_batch_idx
  on public.research_ai_proposals (batch_id)
  where batch_id is not null;

create index if not exists research_ai_proposals_lineage_idx
  on public.research_ai_proposals (lineage_root)
  where lineage_root is not null;

commit;
