-- Re-express reliable legacy lifecycle-R evidence using trade P&L.
-- Keep the old AI-inclusive values inside the original audit snapshot.
-- No trades or AI-cost ledger entries are changed.
begin;

update public.trade_learning_outcomes
set
    lifecycle_evidence_snapshot =
        coalesce(lifecycle_evidence_snapshot, '{}'::jsonb)
        || jsonb_build_object(
            'prior_ai_inclusive_metric', jsonb_build_object(
                'metric_version', lifecycle_metric_version,
                'lifecycle_pnl_usd', lifecycle_pnl_usd,
                'lifecycle_r', lifecycle_r,
                'lifecycle_evidence_snapshot', lifecycle_evidence_snapshot
            ),
            'metric_version', 'lifecycle-r-trading-only-v2',
            'pnl_semantics',
                'actual_fill_cashflows_including_exchange_fees_and_realized_slippage_excluding_ai_overhead',
            'lifecycle_pnl_usd', net_trade_pnl_usd,
            'episode_r',
                net_trade_pnl_usd / lifecycle_planned_risk_usd
        ),
    lifecycle_pnl_usd = net_trade_pnl_usd,
    lifecycle_r = net_trade_pnl_usd / lifecycle_planned_risk_usd,
    lifecycle_metric_version = 'lifecycle-r-trading-only-v2',
    updated_at = now()
where lifecycle_evidence_reliable = true
  and lifecycle_metric_version = 'lifecycle-r-v1'
  and lifecycle_planned_risk_usd > 0
  and net_trade_pnl_usd is not null;

commit;
