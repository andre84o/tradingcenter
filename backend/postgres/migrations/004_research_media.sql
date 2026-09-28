begin;

create table public.research_frames (
  id bigserial primary key,
  source_id uuid not null
    references public.research_sources(id) on delete cascade,
  job_id uuid not null
    references public.research_jobs(id) on delete cascade,
  frame_kind text not null
    check (
      frame_kind in (
        'scene',
        'periodic',
        'transcript_trigger'
      )
    ),
  frame_index integer not null
    check (frame_index >= 0),
  timestamp_seconds numeric(14, 3) not null
    check (timestamp_seconds >= 0),
  storage_key text not null,
  trigger_terms jsonb not null default '[]'::jsonb,
  scene_score numeric(8, 6),
  analyzed_at timestamptz,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (job_id, frame_kind, frame_index)
);

create index research_frames_source_time_idx
  on public.research_frames(
    source_id, timestamp_seconds, frame_kind
  );

create index research_frames_unanalyzed_idx
  on public.research_frames(job_id, analyzed_at)
  where analyzed_at is null;

commit;
