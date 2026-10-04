begin;

alter table public.research_sources
  drop constraint if exists research_sources_source_type_check;

alter table public.research_sources
  add constraint research_sources_source_type_check
  check (source_type in ('upload', 'youtube', 'image', 'text'));

alter table public.research_sources
  drop constraint if exists research_sources_check;

alter table public.research_sources
  add constraint research_sources_check
  check (
    (source_type = 'youtube' and source_url is not null)
    or (
      source_type in ('upload', 'image', 'text')
      and source_url is null
    )
  );

alter table public.research_jobs
  drop constraint if exists research_jobs_job_type_check;

alter table public.research_jobs
  add constraint research_jobs_job_type_check
  check (job_type in ('video_learning', 'multimodal_learning'));

alter table public.research_frames
  drop constraint if exists research_frames_frame_kind_check;

alter table public.research_frames
  add constraint research_frames_frame_kind_check
  check (
    frame_kind in (
      'scene',
      'periodic',
      'transcript_trigger',
      'source_image'
    )
  );

commit;
