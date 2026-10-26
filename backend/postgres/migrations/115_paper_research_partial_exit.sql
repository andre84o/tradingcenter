-- PAPER partial exit (scale-out) for research_rule_spec_v1 genomes
-- (owner decision 2026-10-26: PAPER runs multi-factor 4h A partial's
-- validated 50 % scale-out at +1.5R next to its ATR trail).
--
-- Additive. Two nullable columns on paper_positions:
--
-- * research_partial_exit_price_usd: the scale-out trigger, fixed at the BUY
--   as entry + trigger_r × R, R = entry − initial stop (replay's rule). It
--   is stored because the ATR trail later overwrites the initial stop.
-- * research_partial_exit_at: when the scale-out was taken; at most once
--   per position episode (apply_fill refuses a second one).
--
-- Existing rows stay NULL and never scale out. The code reads and writes
-- these columns only while PAPER_RESEARCH_PARTIAL_EXIT_ENABLED is true, so
-- apply this migration before enabling the flag. No LIVE, futures, SHORT,
-- Champion or risk-limit change.
begin;

alter table public.paper_positions
    add column if not exists research_partial_exit_price_usd numeric(30, 12)
        check (
            research_partial_exit_price_usd is null
            or research_partial_exit_price_usd > 0
        ),
    add column if not exists research_partial_exit_at timestamptz;

commit;
