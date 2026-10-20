-- Human strategy names (presentation metadata only), as for agents in 089.
-- last_name is the family: every candidate of one lineage shares it, a new
-- lineage starts a new family. first_name is drawn at creation with a reuse
-- gap of 20 candidates in creation order. full_name is generated for search.
-- id, lineage, genome, status, validation and every research/Challenger/
-- PAPER column are untouched. Existing rows stay NULL until
-- backend/scripts/backfill_strategy_names.py --apply has named them.
begin;

alter table public.strategy_candidates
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

create index strategy_candidates_last_name_idx
    on public.strategy_candidates(last_name)
    where last_name is not null;

create index strategy_candidates_full_name_idx
    on public.strategy_candidates(full_name)
    where full_name is not null;

commit;
