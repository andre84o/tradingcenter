begin;

create table if not exists public.research_capability_operationalization_decisions (
  id bigserial primary key,
  decision_fingerprint text not null unique,
  decision_version text not null,
  policy_version text not null,
  candidate_id uuid not null,
  research_source_id uuid,
  normalized_feature_key text not null,
  gap_domain text not null
    check (
      gap_domain in (
        'external_gap',
        'internal_defect',
        'resolved'
      )
    ),
  gap_code text not null,
  build_disposition text not null
    check (
      build_disposition in (
        'AUTO_BUILDABLE',
        'NEEDS_APPROVAL',
        'CANNOT_BUILD',
        'INTERNAL_FIX',
        'NO_ACTION'
      )
    ),
  next_action text not null
    check (
      next_action in (
        'GENERATE_RESEARCH_FEATURE',
        'REEXTRACT_SOURCE',
        'DEFINE_DETERMINISTIC_CONCEPT',
        'REVIEW_FEATURE_SPEC',
        'DESIGN_NEW_PRIMITIVE',
        'CONNECT_EXTERNAL_DATA',
        'FIX_INTERNAL_DEFECT',
        'DEFINE_CAPABILITY',
        'OPERATOR_REVIEW',
        'NONE'
      )
    ),
  dependency_class text not null
    check (
      dependency_class in (
        'EXISTING_PRIMITIVES',
        'NEW_PRIMITIVE',
        'EXTERNAL_DATA',
        'SOURCE_PARAMETERS',
        'DEFINITION',
        'INTERNAL_DEFECT',
        'UNSUPPORTED',
        'NONE'
      )
    ),
  approval_class text not null
    check (
      approval_class in (
        'AUTO_ELIGIBLE',
        'OPERATOR_REQUIRED',
        'REEXTRACTION_REQUIRED',
        'INTERNAL_FIX_REQUIRED',
        'BLOCKED',
        'NOT_APPLICABLE'
      )
    ),
  auto_build_eligible boolean not null default false,
  operator_required boolean not null default false,
  observation_fingerprint text not null,
  registry_fingerprint text not null,
  capability_ir jsonb not null default '{}'::jsonb,
  rationale jsonb not null default '{}'::jsonb,
  authority jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists
  research_capability_operationalization_decisions_candidate_idx
on public.research_capability_operationalization_decisions (
  candidate_id,
  normalized_feature_key,
  created_at desc
);

create index if not exists
  research_capability_operationalization_decisions_policy_idx
on public.research_capability_operationalization_decisions (
  policy_version,
  build_disposition,
  next_action,
  created_at desc
);

commit;
