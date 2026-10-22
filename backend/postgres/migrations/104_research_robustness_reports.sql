-- Research robustness reports (docs/research-robustness.md): Volatility
-- Intelligence v1 profiles and Monte Carlo Stress Testing v1 reports of
-- stored walk-forward experiments.
--
-- One row per report kind, report version and input fingerprint (the stored
-- trades, the candles and every parameter the report used). Rows are only
-- inserted: an unchanged input is never analysed twice, a changed input or
-- version is a new row, and an update is refused. Deleting an experiment
-- deletes its reports (cascade).
--
-- Research only: a report is analysis of stored test results. Simulated
-- paths are never trades, independent evidence or out-of-sample windows. No
-- PAPER/LIVE, Risk Guard, Challenger, Champion or execution table is touched.
begin;

create table if not exists public.research_robustness_reports (
  id uuid primary key default gen_random_uuid(),
  report_kind text not null
    check (report_kind in (
      'volatility_profile',
      'monte_carlo_stress',
      'joint_stress'
    )),
  report_version text not null check (btrim(report_version) <> ''),
  input_fingerprint text not null check (length(input_fingerprint) = 64),
  -- The one experiment a per-symbol report describes; null for a joint
  -- report, whose experiments are in experiment_ids.
  experiment_id uuid
    references public.research_experiments(id) on delete cascade,
  experiment_ids uuid[] not null
    check (cardinality(experiment_ids) between 1 and 8),
  queue_entry_id text,
  symbol text,
  timeframe_minutes integer check (timeframe_minutes is null or timeframe_minutes > 0),
  status text not null
    check (status in ('READY', 'INSUFFICIENT_DATA', 'LIMIT_EXCEEDED')),
  seed bigint check (seed is null or seed >= 0),
  simulations integer check (simulations is null or simulations between 100 and 10000),
  sample_size integer check (sample_size is null or sample_size >= 0),
  -- Bounded report (aggregates and percentiles, never per-trade rows).
  report jsonb not null
    check (jsonb_typeof(report) = 'object' and pg_column_size(report) <= 262144),
  created_at timestamptz not null default now(),
  unique (report_kind, report_version, input_fingerprint),
  check (
    (report_kind = 'joint_stress' and experiment_id is null)
    or (report_kind <> 'joint_stress' and experiment_id is not null)
  )
);

create index if not exists research_robustness_reports_experiment_idx
  on public.research_robustness_reports (experiment_id, report_kind, created_at desc);
create index if not exists research_robustness_reports_experiments_idx
  on public.research_robustness_reports using gin (experiment_ids);

create or replace function public.block_research_robustness_report_update()
returns trigger language plpgsql as $$
begin
  raise exception 'research_robustness_reports rows are append-only';
end;
$$;

drop trigger if exists research_robustness_reports_no_update
  on public.research_robustness_reports;
create trigger research_robustness_reports_no_update
before update on public.research_robustness_reports
for each row execute function public.block_research_robustness_report_update();

commit;
