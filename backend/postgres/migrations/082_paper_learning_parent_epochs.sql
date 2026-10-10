begin;

-- Freeze entry-time inclusion BEFORE future outcomes are known.
-- Existing/unknown historical trades remain intact and outside this epoch.
create table if not exists public.paper_learning_parent_epochs (
    lineage text not null,
    symbol text not null,
    started_at timestamptz not null default now(),
    policy_version text not null default 'prospective-parent-epoch-v1',
    primary key (lineage, symbol)
);

create or replace function public.block_paper_learning_parent_epoch_mutation()
returns trigger language plpgsql as $$
begin
    raise exception 'PAPER parent research epoch is immutable';
end;
$$;

create trigger paper_learning_parent_epochs_immutable
before update or delete on public.paper_learning_parent_epochs
for each row execute function public.block_paper_learning_parent_epoch_mutation();

commit;
