begin;

create table public.research_sources (
  id uuid primary key default gen_random_uuid(),
  owner_user_id uuid not null,
  source_type text not null
    check (source_type in ('upload', 'youtube')),
  source_url text,
  original_filename text,
  title text,
  mime_type text,
  storage_key text,
  content_sha256 text,
  size_bytes bigint
    check (size_bytes is null or size_bytes >= 0),
  duration_seconds numeric(14, 3)
    check (duration_seconds is null or duration_seconds >= 0),
  retention_mode text not null default 'delete_after_processing'
    check (
      retention_mode in (
        'delete_after_processing',
        'keep_24h',
        'keep_source'
      )
    ),
  status text not null default 'queued'
    check (
      status in (
        'queued',
        'ingesting',
        'ready_for_analysis',
        'processing',
        'completed',
        'failed'
      )
    ),
  source_deleted_at timestamptz,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (
    (source_type = 'youtube' and source_url is not null)
    or source_type = 'upload'
  )
);

create index research_sources_owner_created_idx
  on public.research_sources(owner_user_id, created_at desc);

create index research_sources_status_idx
  on public.research_sources(status, created_at);

create table public.research_jobs (
  id uuid primary key default gen_random_uuid(),
  source_id uuid not null
    references public.research_sources(id) on delete cascade,
  owner_user_id uuid not null,
  job_type text not null default 'video_learning'
    check (job_type = 'video_learning'),
  status text not null default 'queued'
    check (
      status in (
        'queued',
        'downloading',
        'ready_for_analysis',
        'transcribing',
        'detecting_scenes',
        'analyzing_visuals',
        'extracting_rules',
        'backtesting',
        'validating',
        'completed',
        'failed'
      )
    ),
  stage text not null default 'ingest',
  progress_pct integer not null default 0
    check (progress_pct between 0 and 100),
  attempt_count integer not null default 0
    check (attempt_count >= 0),
  max_attempts integer not null default 3
    check (max_attempts > 0),
  available_at timestamptz not null default now(),
  claimed_at timestamptz,
  lease_until timestamptz,
  worker_id text,
  error text,
  created_at timestamptz not null default now(),
  started_at timestamptz,
  completed_at timestamptz,
  updated_at timestamptz not null default now(),
  unique (source_id, job_type)
);

create index research_jobs_owner_created_idx
  on public.research_jobs(owner_user_id, created_at desc);

create index research_jobs_queue_idx
  on public.research_jobs(status, available_at, created_at);

create table public.research_segments (
  id bigserial primary key,
  source_id uuid not null
    references public.research_sources(id) on delete cascade,
  job_id uuid not null
    references public.research_jobs(id) on delete cascade,
  segment_index integer not null
    check (segment_index >= 0),
  start_seconds numeric(14, 3) not null
    check (start_seconds >= 0),
  end_seconds numeric(14, 3) not null
    check (end_seconds >= start_seconds),
  transcript text,
  visual_summary text,
  concepts jsonb not null default '[]'::jsonb,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (source_id, segment_index)
);

create index research_segments_job_idx
  on public.research_segments(job_id, segment_index);

create table public.strategy_candidates (
  id uuid primary key default gen_random_uuid(),
  origin_type text not null
    check (
      origin_type in (
        'research_source',
        'post_trade',
        'manual'
      )
    ),
  research_source_id uuid
    references public.research_sources(id) on delete set null,
  title text not null,
  strategy_type text,
  lineage text,
  hypothesis jsonb not null default '{}'::jsonb,
  genome jsonb not null default '{}'::jsonb,
  evidence jsonb not null default '{}'::jsonb,
  status text not null default 'draft'
    check (
      status in (
        'draft',
        'queued_backtest',
        'backtesting',
        'walk_forward',
        'validated',
        'rejected',
        'challenger',
        'promoted',
        'archived'
      )
    ),
  validation_summary jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index strategy_candidates_status_idx
  on public.strategy_candidates(status, created_at desc);

create index strategy_candidates_source_idx
  on public.strategy_candidates(research_source_id, created_at desc);

alter table public.ai_usage
  add column research_job_id uuid
    references public.research_jobs(id) on delete set null;

create index ai_usage_research_job_idx
  on public.ai_usage(research_job_id, created_at desc);

commit;
