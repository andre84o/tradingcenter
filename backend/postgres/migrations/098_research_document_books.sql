-- Research Learning: whole PDF/EPUB books as one source with traceable
-- sections (docs/research-document-books.md).
--
-- * source_type 'document': a stored PDF/EPUB original, split into
--   research_segments (one per chapter/section part) whose metadata carries
--   the locator (PDF pages or EPUB chapter/section). Plain pasted text keeps
--   source_type 'text' and its 12 000-character limit.
-- * frame_kind 'document_image': a figure/diagram extracted from the
--   document, analysed by Research Vision and tied to its section.
-- * research_document_section_analyses: per-section, per-analysis checkpoint
--   with a conservative AI cost reservation. A completed row is reused on
--   resume and never re-analysed for the same fingerprint; a reservation is
--   taken under an advisory lock before every provider call and released or
--   kept as unsettled exactly like Strategy Lab (migration 097).
-- * research_sources (owner_user_id, content_sha256): duplicate uploads of the
--   same file are detected and pointed at the existing source.
--
-- No PAPER/LIVE, Risk Guard or execution table is touched.
begin;

alter table public.research_sources
  drop constraint if exists research_sources_source_type_check;

alter table public.research_sources
  add constraint research_sources_source_type_check
  check (source_type in ('upload', 'youtube', 'image', 'text', 'document'));

alter table public.research_sources
  drop constraint if exists research_sources_check;

alter table public.research_sources
  add constraint research_sources_check
  check (
    (source_type = 'youtube' and source_url is not null)
    or (
      source_type in ('upload', 'image', 'text', 'document')
      and source_url is null
    )
  );

create index if not exists research_sources_owner_sha256_idx
  on public.research_sources (owner_user_id, content_sha256)
  where content_sha256 is not null;

alter table public.research_frames
  drop constraint if exists research_frames_frame_kind_check;

alter table public.research_frames
  add constraint research_frames_frame_kind_check
  check (
    frame_kind in (
      'scene',
      'periodic',
      'transcript_trigger',
      'source_image',
      'document_image'
    )
  );

create table if not exists public.research_document_section_analyses (
  id uuid primary key default gen_random_uuid(),
  source_id uuid not null
    references public.research_sources (id) on delete cascade,
  segment_index integer not null check (segment_index >= 0),
  analysis_kind text not null
    check (analysis_kind in ('rules', 'vision')),
  -- sha256 over section text sha, model, prompt/schema version: a real
  -- change of input or method re-analyses, a pure metadata bump does not.
  analysis_fingerprint text not null,
  status text not null default 'pending'
    check (status in ('pending', 'reserved', 'completed', 'failed', 'skipped')),
  attempt_count integer not null default 0 check (attempt_count >= 0),
  reserved_cost_usd numeric(20, 8) not null default 0
    check (reserved_cost_usd >= 0),
  unsettled_cost_usd numeric(20, 8) not null default 0
    check (unsettled_cost_usd >= 0),
  cost_usd numeric(20, 8) not null default 0 check (cost_usd >= 0),
  result jsonb,
  error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  completed_at timestamptz,
  unique (source_id, segment_index, analysis_kind, analysis_fingerprint)
);

create index if not exists research_document_section_analyses_source_idx
  on public.research_document_section_analyses (source_id, analysis_kind, status);

create index if not exists research_document_section_analyses_open_cost_idx
  on public.research_document_section_analyses (updated_at)
  where reserved_cost_usd > 0 or unsettled_cost_usd > 0;

commit;
