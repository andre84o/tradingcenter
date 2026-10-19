-- Transaction-serialized global PAPER entry pause.
-- Applied ahead of a coordinated release to protect even older workers.
-- A pause activation cannot commit until in-flight position increases complete.
begin;

create table public.paper_entry_control (
    singleton boolean primary key default true check (singleton),
    entries_paused boolean not null default false,
    updated_at timestamptz not null default now()
);

insert into public.paper_entry_control (singleton, entries_paused)
values (true, false);

create function public.enforce_paper_entry_pause()
returns trigger
language plpgsql
as $$
declare
    paused boolean;
begin
    -- Protective reductions and closes are never blocked by the entry pause.
    if tg_op = 'UPDATE' and new.quantity <= old.quantity then
        return new;
    end if;
    if new.quantity <= 0 then
        return new;
    end if;

    -- Shared row lock serializes with an operator UPDATE taking an exclusive
    -- row lock. A confirmed pause waits for existing BUY transactions.
    select entries_paused into paused
      from public.paper_entry_control
     where singleton = true
     for share;

    if not found or paused is distinct from false then
        raise exception 'PAPER_ENTRY_PAUSED'
            using errcode = 'P0001';
    end if;
    return new;
end;
$$;

create trigger enforce_paper_entry_pause_trigger
before insert or update of quantity on public.paper_positions
for each row execute function public.enforce_paper_entry_pause();

commit;
