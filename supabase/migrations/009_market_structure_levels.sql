alter table public.quant_snapshots
  add column if not exists market_structure_version text
    not null default 'pivot-cluster-v1',
  add column if not exists support_levels jsonb
    not null default '[]'::jsonb,
  add column if not exists resistance_levels jsonb
    not null default '[]'::jsonb,
  add column if not exists nearest_support numeric(30, 12),
  add column if not exists nearest_support_strength numeric(8, 4)
    check (
      nearest_support_strength is null
      or nearest_support_strength between 0 and 100
    ),
  add column if not exists nearest_support_distance_pct numeric(18, 10)
    check (
      nearest_support_distance_pct is null
      or nearest_support_distance_pct >= 0
    ),
  add column if not exists nearest_resistance numeric(30, 12),
  add column if not exists nearest_resistance_strength numeric(8, 4)
    check (
      nearest_resistance_strength is null
      or nearest_resistance_strength between 0 and 100
    ),
  add column if not exists nearest_resistance_distance_pct numeric(18, 10)
    check (
      nearest_resistance_distance_pct is null
      or nearest_resistance_distance_pct >= 0
    );

alter table public.quant_snapshots
  add constraint quant_nearest_support_positive
  check (
    nearest_support is null
    or nearest_support > 0
  ) not valid;

alter table public.quant_snapshots
  validate constraint quant_nearest_support_positive;

alter table public.quant_snapshots
  add constraint quant_nearest_resistance_positive
  check (
    nearest_resistance is null
    or nearest_resistance > 0
  ) not valid;

alter table public.quant_snapshots
  validate constraint quant_nearest_resistance_positive;
