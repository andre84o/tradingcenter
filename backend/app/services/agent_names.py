"""Human names for PAPER agents (presentation metadata only).

An agent's last name is its family: a child inherits ``parent.last_name``
and a seed agent (no parent) starts a new family. The first name is drawn
at random, but a first name may not be reused while fewer than
``FIRST_NAME_REUSE_GAP`` other agents (in ``agent_number`` order) separate it
from its previous use.

Names never affect lineage, genome, strategy, Risk Guard or PAPER
execution. ``lineage`` stays the technical identity used by
``SEED_AGENT_GENOMES`` and the Knowledge Bank.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


FIRST_NAME_REUSE_GAP = 20

FIRST_NAMES: tuple[str, ...] = (
    "Agnes", "Albin", "Alexander", "Alfred", "Alice", "Alma", "Alva",
    "Anders", "Anna", "Anton", "Arvid", "Astrid", "August", "Axel",
    "Barbro", "Bengt", "Birgitta", "Björn", "Bo", "Britt", "Carl",
    "Cecilia", "Dagny", "Daniel", "David", "Ebba", "Edvin", "Elias",
    "Elin", "Elis", "Ella", "Ellen", "Elsa", "Emil", "Emma", "Erik",
    "Ester", "Evert", "Filip", "Frida", "Gunnar", "Gustav", "Hanna",
    "Harald", "Hedvig", "Helena", "Henrik", "Hilda", "Hugo", "Ida",
    "Ingrid", "Isak", "Jakob", "Johan", "Johanna", "Jonas", "Josefin",
    "Karin", "Kerstin", "Klara", "Knut", "Lars", "Lena", "Leo", "Linnea",
    "Linus", "Lisa", "Lovisa", "Ludvig", "Magnus", "Maja", "Malin",
    "Margareta", "Maria", "Martin", "Matilda", "Mats", "Moa", "Märta",
    "Nils", "Olle", "Oskar", "Per", "Ragnar", "Rakel", "Rut", "Saga",
    "Sara", "Sigrid", "Sixten", "Sofia", "Stina", "Sven", "Selma",
    "Tage", "Teodor", "Tilda", "Tora", "Torsten", "Tove", "Ulla",
    "Valter", "Vera", "Viktor", "Vilgot", "Wilma", "Åsa", "Öjvind",
)

LAST_NAMES: tuple[str, ...] = (
    "Andersson", "Johansson", "Karlsson", "Nilsson", "Eriksson",
    "Larsson", "Olsson", "Persson", "Svensson", "Gustafsson",
    "Pettersson", "Jonsson", "Jansson", "Hansson", "Bengtsson",
    "Jönsson", "Lindberg", "Jakobsson", "Magnusson", "Lindström",
    "Olofsson", "Lindqvist", "Lindgren", "Berg", "Axelsson",
    "Bergström", "Lundberg", "Lind", "Lundgren", "Lundqvist",
    "Mattsson", "Berglund", "Fredriksson", "Sandberg", "Henriksson",
    "Forsberg", "Sjöberg", "Wallin", "Engström", "Eklund",
    "Danielsson", "Lundin", "Håkansson", "Björk", "Bergman",
    "Gunnarsson", "Holm", "Wikström", "Samuelsson", "Isaksson",
    "Fransson", "Bergqvist", "Nyström", "Holmberg", "Arvidsson",
)


class AgentNameError(RuntimeError):
    pass


@dataclass(frozen=True)
class AgentNamePlan:
    agent_id: str
    first_name: str
    last_name: str

    @property
    def full_name(self) -> str:
        return compose_full_name(self.first_name, self.last_name)


def compose_full_name(first_name: str, last_name: str) -> str:
    return f"{first_name} {last_name}"


def _rng(seed: str) -> random.Random:
    # Seeded by the agent id: a re-run (or a dry run) of the same agent
    # proposes the same name. Not a security random source by design.
    return random.Random(f"agent-name:{seed}")


def choose_first_name(
    *,
    blocked: Iterable[str | None],
    seed: str,
) -> str:
    """Pick a first name not present in ``blocked``.

    ``blocked`` holds the first names of the ``FIRST_NAME_REUSE_GAP``
    agents born immediately before (and, when known, after) the agent being
    named.
    """

    blocked_set = {name for name in blocked if name}
    candidates = [name for name in FIRST_NAMES if name not in blocked_set]
    if not candidates:
        raise AgentNameError("No first name is outside the reuse gap")
    return _rng(seed).choice(candidates)


def choose_last_name(
    *,
    used: Iterable[str | None],
    seed: str,
) -> str:
    """Pick a family name for an agent without a parent.

    Family names nobody carries yet are preferred, so every seed starts a
    distinguishable family until the list is exhausted.
    """

    used_set = {name for name in used if name}
    unused = [name for name in LAST_NAMES if name not in used_set]
    return _rng(f"last:{seed}").choice(unused or list(LAST_NAMES))


def plan_agent_names(
    agents: Sequence[Mapping[str, Any]],
) -> list[AgentNamePlan]:
    """Plan names for every agent that lacks one.

    ``agents`` must be every agent row (``id``, ``parent_id``,
    ``first_name``, ``last_name``) ordered by ``agent_number``. Existing
    names are kept and constrain the plan; a child inherits its parent's
    (possibly just planned) last name.
    """

    rows = [dict(agent) for agent in agents]
    first: list[str | None] = [row.get("first_name") for row in rows]
    last: dict[str, str | None] = {
        str(row["id"]): row.get("last_name") for row in rows
    }
    used_last = {name for name in last.values() if name}
    plans: list[AgentNamePlan] = []

    for index, row in enumerate(rows):
        agent_id = str(row["id"])
        if first[index] and last[agent_id]:
            continue

        family = last[agent_id]
        if not family:
            parent_id = row.get("parent_id")
            family = last.get(str(parent_id)) if parent_id else None
        if not family:
            family = choose_last_name(used=used_last, seed=agent_id)
        used_last.add(family)
        last[agent_id] = family

        given = first[index]
        if not given:
            window = (
                first[max(0, index - FIRST_NAME_REUSE_GAP):index]
                + first[index + 1:index + 1 + FIRST_NAME_REUSE_GAP]
            )
            given = choose_first_name(blocked=window, seed=agent_id)
            first[index] = given

        plans.append(
            AgentNamePlan(
                agent_id=agent_id,
                first_name=given,
                last_name=family,
            )
        )
    return plans
