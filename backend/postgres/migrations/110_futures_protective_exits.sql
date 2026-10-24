-- Futures stop-loss / take-profit (P5, docs/multi-venue-inventory.md).
--
-- Additive only. Nothing is backfilled.
--
-- * paper_positions: a FUTURES position may carry a stop-loss and a
--   take-profit price in its own price currency (``*_native``). SPOT rows
--   keep using stop_loss_price_usd / take_profit_price_usd and must leave
--   the native columns NULL.
-- * execution_orders / execution_fills: a new origin ``protective_exit``, a
--   FUTURES close made by the stop-loss/take-profit monitor. Like a
--   liquidation it only reduces and has no agent decision.
-- * execution_fills.futures_market_snapshot_id: the stored OKX market
--   observation a futures fill was priced from.
--
-- Nothing here gives an agent a permission, enables futures or changes
-- PAPER/Risk Guard limits or LIVE.
begin;

alter table public.paper_positions
  add column if not exists stop_loss_price_native numeric(30, 12),
  add column if not exists take_profit_price_native numeric(30, 12);

alter table public.paper_positions
  drop constraint if exists paper_positions_protective_native_check,
  add constraint paper_positions_protective_native_check
    check (
      (stop_loss_price_native is null or stop_loss_price_native > 0)
      and (take_profit_price_native is null or take_profit_price_native > 0)
      and (
        market_type = 'FUTURES'
        or (stop_loss_price_native is null and take_profit_price_native is null)
      )
    );

alter table public.execution_orders
  drop constraint if exists execution_orders_origin_check,
  add constraint execution_orders_origin_check
    check (
      origin in ('agent_decision', 'liquidation', 'protective_exit')
      and (
        origin = 'agent_decision'
        or (market_type = 'FUTURES' and reduce_only)
      )
    ),
  drop constraint if exists execution_orders_decision_identity_check,
  add constraint execution_orders_decision_identity_check
    check (
      decision_id is not null
      or (
        market_type = 'FUTURES'
        and origin in ('liquidation', 'protective_exit')
      )
    );

alter table public.execution_fills
  add column if not exists futures_market_snapshot_id bigint
    references public.futures_market_snapshots(id) on delete restrict;

alter table public.execution_fills
  drop constraint if exists execution_fills_origin_check,
  add constraint execution_fills_origin_check
    check (
      origin in ('agent_decision', 'liquidation', 'protective_exit')
      and (
        origin = 'agent_decision'
        or (market_type = 'FUTURES' and reduce_only)
      )
    ),
  drop constraint if exists execution_fills_decision_identity_check,
  add constraint execution_fills_decision_identity_check
    check (
      decision_id is not null
      or (
        market_type = 'FUTURES'
        and origin in ('liquidation', 'protective_exit')
      )
    ),
  drop constraint if exists execution_fills_market_snapshot_check,
  add constraint execution_fills_market_snapshot_check
    check (market_type = 'FUTURES' or futures_market_snapshot_id is null);

create index if not exists execution_fills_futures_market_snapshot_idx
  on public.execution_fills (futures_market_snapshot_id)
  where futures_market_snapshot_id is not null;

commit;
