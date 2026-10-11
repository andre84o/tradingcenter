begin;

-- Append-only, *prospective* research epochs. No historic boundary can be
-- inferred retrospectively from win/loss observations.
create table if not exists public.paper_learning_parent_epochs (
    id bigint generated always as identity primary key,
    lineage text not null,
    symbol text not null,
    started_at timestamptz not null default clock_timestamp(),
    reason text not null default 'initial_prospective_registration',
    unique (lineage, symbol, started_at)
);

create index paper_learning_parent_epochs_latest
    on public.paper_learning_parent_epochs(lineage, symbol, id desc);

create or replace function public.block_paper_learning_parent_epoch_mutation()
returns trigger language plpgsql as $$
begin
    raise exception 'PAPER parent research epoch is append-only';
end;
$$;

create trigger paper_learning_parent_epochs_immutable
before update or delete on public.paper_learning_parent_epochs
for each row execute function public.block_paper_learning_parent_epoch_mutation();

commit;
