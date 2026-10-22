-- Agent #1's independent Quant-only PAPER cycle has no Intelligence run.
-- Preserve the FK for non-null rows and shared-agent behavior.
begin;
alter table public.agent_cycles
  alter column intelligence_run_id drop not null;
commit;
