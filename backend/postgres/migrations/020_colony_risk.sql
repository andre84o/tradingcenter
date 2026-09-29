begin;

create table if not exists public.colony_daily_risk (
  risk_date date primary key,
  starting_net_equity_usd numeric(20, 8) not null
    check (starting_net_equity_usd >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

commit;
