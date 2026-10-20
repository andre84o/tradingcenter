-- Human agent names (presentation metadata only).
-- first_name is drawn at birth with a reuse gap of 20 agents; last_name is
-- inherited from the parent and acts as the family. full_name is generated
-- for search. lineage, generation, id and every strategy/Risk Guard/PAPER
-- column are untouched. Existing rows stay NULL until
-- backend/scripts/backfill_agent_names.py --apply has named them.
begin;

alter table public.agents
    add column first_name text
        check (first_name is null or btrim(first_name) <> ''),
    add column last_name text
        check (last_name is null or btrim(last_name) <> ''),
    add column full_name text
        generated always as (
            case
                when first_name is not null and last_name is not null
                    then first_name || ' ' || last_name
            end
        ) stored;

create index agents_last_name_idx
    on public.agents(last_name)
    where last_name is not null;

create index agents_full_name_idx
    on public.agents(full_name)
    where full_name is not null;

commit;
