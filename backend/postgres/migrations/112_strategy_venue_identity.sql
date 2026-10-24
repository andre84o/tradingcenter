-- Venue and market type of a strategy version; no cross-venue and no
-- futures Champion (P8a, docs/multi-venue-inventory.md).
--
-- Owner's decisions 2026-10-24:
-- * existing rows are not backfilled: NULL means "recorded before venue
--   identity existed" and is read as Kraken SPOT, which is every strategy
--   version that exists today;
-- * new rows get kraken / SPOT by default; a non-Kraken or futures version
--   must say so explicitly;
-- * a FUTURES strategy version never becomes Champion automatically: any
--   champion_history row for one is refused until a separate owner
--   decision adds a path;
-- * a Champion is never replaced by a version of another venue or market
--   type (also for rollbacks).
--
-- The guard is a trigger, so it holds for every writer of champion_history
-- (Promotion Gate, PAPER Shadow seeding, the operator path, automatic
-- rollback). Nothing here changes PAPER, Risk Guard, permissions or LIVE.
begin;

-- Added without a default first, so existing rows keep NULL (no backfill);
-- the default then applies to new rows only.
alter table public.strategy_versions
  add column if not exists venue text,
  add column if not exists market_type text;

alter table public.strategy_versions
  alter column venue set default 'kraken',
  alter column market_type set default 'SPOT';

alter table public.strategy_versions
  drop constraint if exists strategy_versions_market_identity_check,
  add constraint strategy_versions_market_identity_check
    check (
      (venue is null and market_type is null)
      or (
        venue in ('kraken', 'okx')
        and market_type in ('SPOT', 'FUTURES')
        -- TradingCenter has no Kraken futures.
        and not (venue = 'kraken' and market_type = 'FUTURES')
      )
    );

create or replace function public.strategy_version_market(version_id uuid)
returns text
language sql
stable
as $$
  select coalesce(venue, 'kraken') || ':' || coalesce(market_type, 'SPOT')
    from public.strategy_versions
   where id = version_id
$$;

create or replace function public.enforce_champion_market_identity()
returns trigger
language plpgsql
as $$
declare
  new_market text;
  previous_market text;
begin
  new_market := public.strategy_version_market(new.strategy_version_id);
  if new_market is null then
    raise exception 'CHAMPION_VERSION_MISSING: %', new.strategy_version_id;
  end if;
  if new_market like '%:FUTURES' and new.action in ('seeded', 'promoted') then
    raise exception
      'FUTURES_CHAMPION_REQUIRES_OWNER_DECISION: % is a futures strategy version',
      new.strategy_version_id;
  end if;
  if new.previous_champion_version_id is not null then
    previous_market := public.strategy_version_market(
      new.previous_champion_version_id
    );
    if previous_market is distinct from new_market then
      raise exception
        'CHAMPION_MARKET_MISMATCH: % (%) cannot replace % (%)',
        new.strategy_version_id, new_market,
        new.previous_champion_version_id, previous_market;
    end if;
  end if;
  return new;
end;
$$;

drop trigger if exists champion_history_market_identity
  on public.champion_history;
create trigger champion_history_market_identity
  before insert on public.champion_history
  for each row execute function public.enforce_champion_market_identity();

commit;
