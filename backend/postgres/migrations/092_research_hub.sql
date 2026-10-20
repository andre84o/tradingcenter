-- Research Hub (dashboard): the research tests the operator added as cards,
-- and the stored AI explanation of each experiment version. Presentation
-- and explanation only: no candidate, experiment, Knowledge Bank, PAPER or
-- LIVE state changes. Removing an experiment removes its card and
-- explanations.
begin;

create table public.research_hub_cards (
  experiment_id uuid primary key
    references public.research_experiments(id) on delete cascade,
  added_by uuid,
  added_at timestamptz not null default now()
);

create index research_hub_cards_added_at_idx
  on public.research_hub_cards (added_at desc);

-- One stored answer per experiment version (research_experiments.updated_at)
-- and prompt version; a changed experiment or prompt gets a new row, the
-- older rows stay as history.
create table public.research_experiment_explanations (
  id bigserial primary key,
  experiment_id uuid not null
    references public.research_experiments(id) on delete cascade,
  experiment_version text not null,
  prompt_version text not null,
  explanation text not null check (length(explanation) > 0),
  provider text not null,
  model text not null,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  created_at timestamptz not null default now(),
  unique (experiment_id, experiment_version, prompt_version)
);

create index research_experiment_explanations_latest_idx
  on public.research_experiment_explanations (experiment_id, created_at desc);

commit;
