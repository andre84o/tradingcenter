begin;

create table if not exists public.research_candidate_diagnoses (
  id uuid primary key default gen_random_uuid(),
  candidate_id uuid not null
    references public.strategy_candidates(id) on delete cascade,
  diagnosis_version text not null,
  validation_fingerprint text not null,
  status text not null default 'completed'
    check (status in ('completed', 'failed')),
  summary jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (
    candidate_id,
    diagnosis_version,
    validation_fingerprint
  )
);

create index if not exists research_candidate_diagnoses_candidate_idx
  on public.research_candidate_diagnoses(
    candidate_id,
    updated_at desc
  );

create table if not exists public.research_counterfactual_recommendations (
  id uuid primary key default gen_random_uuid(),
  diagnosis_id uuid not null
    references public.research_candidate_diagnoses(id)
    on delete cascade,
  candidate_id uuid not null
    references public.strategy_candidates(id)
    on delete cascade,
  recommendation_key text not null,
  priority integer not null check (priority > 0),
  priority_score numeric(18, 8) not null
    check (priority_score >= 0),
  hypothesis text not null,
  baseline_rule jsonb not null,
  proposed_test jsonb not null,
  association_evidence_strength text not null
    check (
      association_evidence_strength in (
        'weak',
        'moderate',
        'strong'
      )
    ),
  causal_evidence_strength text not null default 'not_tested'
    check (
      causal_evidence_strength in (
        'not_tested',
        'weak',
        'moderate',
        'strong'
      )
    ),
  evidence jsonb not null default '{}'::jsonb,
  estimated_test_cost text not null
    check (
      estimated_test_cost in (
        'low',
        'medium',
        'high'
      )
    ),
  test_design text not null,
  status text not null default 'proposed'
    check (
      status in (
        'proposed',
        'testing',
        'beneficial',
        'not_beneficial',
        'inconclusive',
        'candidate_eligible',
        'walk_forward_required'
      )
    ),
  execution_authority boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (diagnosis_id, recommendation_key)
);

create index if not exists research_counterfactual_candidate_idx
  on public.research_counterfactual_recommendations(
    candidate_id,
    status,
    priority
  );

commit;
