-- Strategy Lab: knowledge-driven, autonomous research chain
-- (docs/strategy-lab-ai-discovery.md, "Knowledge retrieval", "Trading thesis",
-- "Test learning" and "Autonomous research").
--
-- * strategy_lab_proposals gains the mandatory trading thesis (thesis), the
--   knowledge items the AI cited resolved against what discovery actually
--   retrieved (knowledge_refs, with source, section and evidence type), the
--   research focus it answered (focus), whether the deterministic checks of
--   the autonomous path passed (autopilot_eligible) and who approved it
--   (approval_mode: the operator, or the research-only autopilot). Old rows
--   keep thesis null and approval_mode 'operator'; nothing is rewritten.
-- * strategy_lab_discovery_runs gains abstain_reason: why a run created no
--   strategy (the AI abstained, or the evidence was too thin to ask it).
-- * strategy_lab_test_learnings: one deterministic Research Learning record
--   per finished Strategy Lab test result (queue entry + result
--   fingerprint): falsification verdict against the thesis, metrics after
--   fees and slippage, entry/exit problems, regimes from the Knowledge Bank
--   projection, overfitting signals and the holdout label. Append-only; an
--   unchanged result is never analysed twice.
--
-- Research only: no PAPER/LIVE, Risk Guard, Champion or execution table is
-- touched.
begin;

alter table public.strategy_lab_proposals
  add column if not exists thesis jsonb,
  add column if not exists knowledge_refs jsonb not null default '[]'::jsonb,
  add column if not exists focus jsonb,
  add column if not exists autopilot_eligible boolean not null default false,
  add column if not exists approval_mode text not null default 'operator';

alter table public.strategy_lab_proposals
  drop constraint if exists strategy_lab_proposals_approval_mode_check;
alter table public.strategy_lab_proposals
  add constraint strategy_lab_proposals_approval_mode_check
  check (approval_mode in ('operator', 'autopilot'));

-- The autopilot may only take a proposal that carries a validated thesis.
alter table public.strategy_lab_proposals
  drop constraint if exists strategy_lab_proposals_autopilot_thesis_check;
alter table public.strategy_lab_proposals
  add constraint strategy_lab_proposals_autopilot_thesis_check
  check (
    (not autopilot_eligible and approval_mode = 'operator')
    or thesis is not null
  );

alter table public.strategy_lab_discovery_runs
  add column if not exists abstain_reason text;

create table if not exists public.strategy_lab_test_learnings (
  id uuid primary key default gen_random_uuid(),
  queue_entry_id text not null check (btrim(queue_entry_id) <> ''),
  proposal_id uuid references public.strategy_lab_proposals(id)
    on delete restrict,
  learning_version text not null,
  result_fingerprint text not null check (length(result_fingerprint) = 64),
  verdict text not null check (verdict in (
    'promising', 'falsified', 'insufficient_evidence', 'no_thesis'
  )),
  step integer,
  symbols text[] not null default '{}',
  timeframe_minutes integer,
  test_period_start date,
  test_period_end date,
  holdout boolean not null default false,
  evidence_status text,
  experiment_ids text[] not null default '{}',
  metrics jsonb not null default '{}'::jsonb
    check (jsonb_typeof(metrics) = 'object'),
  analysis jsonb not null default '{}'::jsonb
    check (jsonb_typeof(analysis) = 'object'),
  created_at timestamptz not null default now(),
  unique (queue_entry_id, result_fingerprint, learning_version)
);

create index if not exists strategy_lab_test_learnings_proposal_idx
  on public.strategy_lab_test_learnings (proposal_id, created_at desc);
create index if not exists strategy_lab_test_learnings_created_idx
  on public.strategy_lab_test_learnings (created_at desc);

create or replace function public.block_strategy_lab_learning_mutation()
returns trigger language plpgsql as $$
begin
  raise exception 'Strategy Lab test learnings are append-only';
end;
$$;

drop trigger if exists strategy_lab_test_learnings_immutable
  on public.strategy_lab_test_learnings;
create trigger strategy_lab_test_learnings_immutable
before update or delete on public.strategy_lab_test_learnings
for each row execute function public.block_strategy_lab_learning_mutation();

commit;
