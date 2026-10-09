begin;

-- champion-health-halt-v1 (champion_health_halt.py) halts the ACTIVE promoted
-- Champion by writing execution_halt_reason =
-- 'CHAMPION_HEALTH_DEGRADED_V1:<sha256 evidence fingerprint>'.
-- Migration 028 only allowed three operator/runtime reasons, so a halt would
-- fail its CHECK and a degraded Champion would keep trading. The constraint
-- is widened to the exact machine-generated shape; every existing row already
-- satisfies the old set and therefore the new superset. No behaviour changes
-- unless PAPER_CHAMPION_HEALTH_HALT_ENABLED=true is explicitly configured.

alter table public.agents
  drop constraint if exists agents_execution_halt_reason_check;

alter table public.agents
  add constraint agents_execution_halt_reason_check
    check (
      execution_halt_reason is null
      or execution_halt_reason in (
        'TECHNICAL_FAILURE',
        'DATA_INTEGRITY_FAILURE',
        'MANUAL_SAFETY_STOP'
      )
      or execution_halt_reason ~ '^CHAMPION_HEALTH_DEGRADED_V1:[0-9a-f]{64}$'
    );

commit;
