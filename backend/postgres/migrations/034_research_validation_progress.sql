begin;

alter table public.research_jobs
  add column if not exists progress_detail jsonb
  not null default '{}'::jsonb;

update public.research_jobs
   set progress_detail = '{}'::jsonb
 where progress_detail is null;

commit;
