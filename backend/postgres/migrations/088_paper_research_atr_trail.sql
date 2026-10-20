-- PAPER ATR chandelier trail for research_rule_spec_v1 Champions
-- (decision 2026-10-20: PAPER runs trend-following v3's validated exits).
-- The trail ratchets paper_positions.stop_loss_price_usd upward; these two
-- columns record the highest closed base-candle high since entry and which
-- mechanism set the current stop. Existing rows stay NULL (fixed stop).
begin;

alter table public.paper_positions
    add column research_high_water_usd numeric(30, 12)
        check (
            research_high_water_usd is null
            or research_high_water_usd > 0
        ),
    add column stop_source text
        check (stop_source is null or stop_source in ('initial', 'atr_trail'));

commit;
