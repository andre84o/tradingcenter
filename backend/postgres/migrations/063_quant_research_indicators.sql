begin;

alter table public.quant_snapshots
  add column if not exists ema_200 numeric(30, 12),
  add column if not exists ema_200_distance_pct numeric(18, 10),
  add column if not exists ema_200_warmup_complete boolean,
  add column if not exists bollinger_middle_20 numeric(30, 12),
  add column if not exists bollinger_upper_20 numeric(30, 12),
  add column if not exists bollinger_lower_20 numeric(30, 12),
  add column if not exists bollinger_bandwidth_pct numeric(18, 10),
  add column if not exists bollinger_breakout_up boolean,
  add column if not exists bollinger_breakout_down boolean,
  add column if not exists volume_ratio_20 numeric(18, 10);

commit;
