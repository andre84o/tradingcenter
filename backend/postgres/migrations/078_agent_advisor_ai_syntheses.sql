begin;

-- Agent Strategy Advisor v2: optional AI synthesis cache.
--
-- The deterministic advisor report is the source of truth. An AI synthesis
-- only explains and prioritises the deterministic findings and
-- recommendations, and is cached by the semantic fingerprint of that report
-- so one unchanged situation costs exactly one provider call. Rows carry
-- no execution, Risk Guard, genome, candidate or promotion authority.

create table if not exists public.agent_advisor_ai_syntheses (
  id uuid primary key default gen_random_uuid(),
  advisor_version text not null,
  synthesis_version text not null,
  semantic_fingerprint text not null,
  report_fingerprint text not null,
  provider text not null,
  model text not null,
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  estimated_cost_usd numeric(20, 8) not null default 0
    check (estimated_cost_usd >= 0),
  synthesis jsonb not null default '{}'::jsonb,
  validation jsonb not null default '{}'::jsonb,
  execution_authority boolean not null default false
    check (execution_authority = false),
  created_at timestamptz not null default now(),
  unique (synthesis_version, semantic_fingerprint)
);

create index if not exists agent_advisor_ai_syntheses_created_idx
  on public.agent_advisor_ai_syntheses(created_at desc);

commit;
