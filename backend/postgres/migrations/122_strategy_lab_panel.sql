-- Strategy Lab AI panel (owner's decision 2026-10-28;
-- docs/strategy-lab-ai-discovery.md, "AI panel").
--
-- Additive: one nullable column. No existing row, PAPER behaviour, Risk
-- Guard limit, gate or LIVE setting changes.
--
-- With STRATEGY_LAB_PANEL_ENABLED a discovery run is five AI steps (Claude
-- Opus draft, DeepSeek review, Claude revision, Kimi review, Claude final;
-- app.services.strategy_lab_panel). The column keeps the transcript of the
-- steps that ran: each step's role, provider, model, calls, cost and
-- answer. A run without the panel leaves it null.
begin;

alter table public.strategy_lab_discovery_runs
  add column if not exists panel jsonb;

commit;
