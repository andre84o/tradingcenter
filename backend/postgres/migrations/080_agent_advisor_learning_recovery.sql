begin;

-- Agent Strategy Advisor phase 4: autonomous learning recovery.
--
-- * inactivity analyses gain a technical_fault classification and an
--   evidence_gaps ledger (what is missing before a hypothesis can be formed
--   or queued, and when to reassess);
-- * nothing here grants execution, genome, Risk Guard, promotion or LIVE
--   authority. Idempotent.

alter table public.agent_advisor_inactivity_analyses
  drop constraint if exists agent_advisor_inactivity_analyses_classification_check;

alter table public.agent_advisor_inactivity_analyses
  add constraint agent_advisor_inactivity_analyses_classification_check
  check (
    classification in (
      'legitimate_waiting',
      'miscalibrated_threshold',
      'structural',
      'technical_fault',
      'trading',
      'insufficient_evidence'
    )
  );

alter table public.agent_advisor_inactivity_analyses
  add column if not exists evidence_gaps jsonb not null default '[]'::jsonb;

commit;
