begin;

create table public.knowledge_reevaluation_triggers (
  id bigserial primary key,
  trigger_fingerprint text not null unique
    check (length(trigger_fingerprint) = 64),
  trigger_version text not null
    check (btrim(trigger_version) <> ''),
  trigger_type text not null
    check (
      trigger_type in (
        'CONTRADICTORY_NEW_EVIDENCE',
        'REVIVAL_AFTER_INSUFFICIENT',
        'REVIVAL_AFTER_WEAK_ASSOCIATION',
        'CONTEXTUAL_REVIVAL_AFTER_NEGATIVE_EVIDENCE'
      )
    ),
  anchor_knowledge_id uuid not null
    references public.knowledge_items(id)
    on delete restrict,
  prior_knowledge_id uuid not null
    references public.knowledge_items(id)
    on delete restrict,
  concept_key text not null
    check (btrim(concept_key) <> ''),
  concept_fingerprint text not null
    check (length(concept_fingerprint) = 64),
  priority text not null
    check (priority in ('HIGH', 'MEDIUM')),
  basis jsonb not null default '{}'::jsonb
    check (jsonb_typeof(basis) = 'object'),
  created_at timestamptz not null default now(),
  check (anchor_knowledge_id <> prior_knowledge_id)
);

create index knowledge_reevaluation_anchor_idx
  on public.knowledge_reevaluation_triggers(
    anchor_knowledge_id,
    created_at desc
  );

create index knowledge_reevaluation_prior_idx
  on public.knowledge_reevaluation_triggers(
    prior_knowledge_id,
    created_at desc
  );

create index knowledge_reevaluation_concept_idx
  on public.knowledge_reevaluation_triggers(
    concept_key,
    created_at desc
  );

create trigger knowledge_reevaluation_triggers_append_only
before update or delete on public.knowledge_reevaluation_triggers
for each row execute function public.reject_knowledge_history_mutation();

commit;
