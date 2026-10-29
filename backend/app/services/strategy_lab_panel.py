"""Strategy Lab AI panel: three models design one set of proposals together.

Owner's decision 2026-10-28 ("Claude opus 5.5 ska analysera och komma på en
lönsam strategi och skickar förslaget till DeepSeek … sedan … till Kimi …
Claude analyserar för sista gången och ändrar det som är bättre och bygger
strategin"), behind ``STRATEGY_LAB_PANEL_ENABLED``. One discovery run with
the panel makes five steps in a fixed order:

1. ``lead_draft``: Claude Opus (``strategy_panel_lead``) answers the same
   prompt, evidence pack and schema as the single discovery call.
2. ``deepseek_review``: DeepSeek (``strategy_panel_deepseek``) reviews the
   draft against the same evidence and may suggest improved proposals.
3. ``lead_revision``: Claude weighs the review and answers again.
4. ``kimi_review``: Kimi (``strategy_panel_kimi``) reviews the revision.
5. ``lead_final``: Claude weighs that review and writes the final answer.

Only the final answer becomes proposals, through the unchanged
``normalize_proposal`` and duplicate checks: a reviewer's suggestion is
never stored by itself, and an invented figure or an uncited claim is
refused exactly as in a single answer. Every reviewer sees the same evidence
pack as the lead, so the holdout stays out of all three. A step that gives no
readable answer fails the run and nothing is stored; the transcript of the
steps that ran is kept on the run row (``strategy_lab_discovery_runs.panel``,
migration 122).

Pure apart from the ``ask`` callable the discovery run passes in, which
reserves each call's maximum cost, makes the call and records its usage.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.services.strategy_lab_spec import canonical_json

PANEL_VERSION = "strategy-lab-panel-v1"
LEAD_ROLE = "strategy_panel_lead"
REVIEWERS = (
    ("deepseek_review", "strategy_panel_deepseek", "DeepSeek"),
    ("kimi_review", "strategy_panel_kimi", "Kimi"),
)
PANEL_ROLES = (LEAD_ROLE, *(role for _, role, _ in REVIEWERS))
MAX_DRAFT_CHARS = 20000

REVIEW_SCHEMA = {
    "overall": "2-4 meningar: din samlade bedömning av förslagen",
    "reviews": [{
        "name": "förslagets namn",
        "verdict": "keep|change|drop",
        "issues": ["konkret svaghet, med evidens-id"],
        "suggestions": ["konkret ändring av regler, stopp, mål, tidsram eller symbol"],
    }],
    "improved_proposals": ["högst ett förslag, i exakt samma form som [SCHEMA], bara om det är tydligt bättre"],
}

REVIEW_SYSTEM = (
    "Du är oberoende granskare i TradingCenters forskningspanel. En annan "
    "AI har föreslagit kryptostrategier som ska testas historiskt. Granska "
    "kritiskt men konstruktivt: är tesen rimlig, stöds den av evidensen, är "
    "reglerna testbara med katalogen, finns överanpassning, look-ahead, för "
    "få affärer eller kostnader som äter fördelen? Föreslå konkreta "
    "förbättringar eller ett bättre förslag om du ser ett. Använd bara "
    "evidensen och katalogen du får; hitta aldrig på siffror, och hänvisa "
    "till evidens-id. Finns en [INRIKTNING] i underlaget är den ägarens bindande "
    "riktning: granska också att förslaget följer den. Håll granskningen kort och konkret. Svara endast med ett "
    "JSON-objekt enligt [GRANSKNING]."
)

Ask = Callable[..., Awaitable[dict[str, Any] | None]]


def _draft_json(payload: dict[str, Any]) -> str:
    text = canonical_json({
        key: payload.get(key) for key in ("abstain", "lessons", "proposals")
    })
    return text[:MAX_DRAFT_CHARS]


def review_prompt(base_prompt: str, draft: dict[str, Any]) -> str:
    """The reviewer's prompt: the lead's whole prompt (evidence, catalog,
    schema) and the draft to review."""
    return (
        "Granska förslaget nedan. Underlaget som förslagsställaren fick står "
        "först, oförändrat.\n"
        f"[UNDERLAG]\n{base_prompt}\n"
        f"[FÖRSLAG]{_draft_json(draft)}\n"
        f"[GRANSKNING]{canonical_json(REVIEW_SCHEMA)}\n"
        "Svara med JSON."
    )


def revision_prompt(
    base_prompt: str, draft: dict[str, Any], review: dict[str, Any], reviewer: str, *, final: bool
) -> str:
    """The lead's prompt after a review: its own earlier answer and the
    reviewer's, then the same task and schema."""
    step = (
        "Det här är sista steget: ditt svar blir de förslag som byggs och testas."
        if final else
        "Ditt svar granskas sedan av ytterligare en oberoende AI."
    )
    return (
        f"{base_prompt}\n"
        f"[DITT_FÖRRA_SVAR]{_draft_json(draft)}\n"
        f"[GRANSKNING_AV_{reviewer.upper()}]{canonical_json(review)[:MAX_DRAFT_CHARS]}\n"
        f"Väg granskningen från {reviewer} mot evidensen. Ta in det som gör "
        "förslagen bättre, avvisa det som inte stöds av evidensen och ersätt "
        "ett förslag om granskarens förslag är bättre. Behåll inget bara för "
        f"att du skrev det. {step} Svara med samma JSON-schema som tidigare "
        "([SCHEMA])."
    )


def worst_case_calls(base_prompt: str, system: str) -> list[tuple[str, str, str]]:
    """``(role, system, prompt)`` of the five steps at their largest: every
    draft and review at ``MAX_DRAFT_CHARS`` two-byte characters. Their
    summed maximum cost is what a whole panel run may reserve, checked
    before the first call so a run that cannot finish never starts
    (2026-10-29: runs stopped half-way at the daily cap, already paid for)."""
    pad = "ä" * MAX_DRAFT_CHARS
    review = review_prompt(base_prompt, {}) + pad
    revision = revision_prompt(base_prompt, {}, {}, "DeepSeek", final=False) + pad + pad
    final = revision_prompt(base_prompt, {}, {}, "Kimi", final=True) + pad + pad
    return [
        (LEAD_ROLE, system, base_prompt),
        (REVIEWERS[0][1], REVIEW_SYSTEM, review),
        (LEAD_ROLE, system, revision),
        (REVIEWERS[1][1], REVIEW_SYSTEM, review),
        (LEAD_ROLE, system, final),
    ]


def _step(name: str, role: str, outcome: dict[str, Any] | None) -> dict[str, Any]:
    outcome = outcome or {}
    return {
        "step": name,
        "role": role,
        "provider": outcome.get("provider"),
        "model": outcome.get("model"),
        "calls": outcome.get("calls", 0),
        "cost_usd": str(outcome.get("cost", "0")),
        "unreadable_attempts": outcome.get("attempts") or [],
        "answer": outcome.get("payload"),
    }


async def run_panel(*, ask: Ask, system: str, base_prompt: str) -> dict[str, Any]:
    """The five panel steps. ``ask(role=, system=, prompt=, purpose=)``
    returns ``{"payload", "provider", "model", "calls", "cost"}`` with
    ``payload`` None for an unreadable answer (it raises for a provider or
    budget error, which the discovery run records). Returns ``{"final",
    "steps", "failed_step"}``; ``final`` is None when a step failed."""
    steps: list[dict[str, Any]] = []

    async def lead(name: str, prompt: str) -> dict[str, Any] | None:
        outcome = await ask(role=LEAD_ROLE, system=system, prompt=prompt, purpose=f"strategy_lab:panel:{name}")
        steps.append(_step(name, LEAD_ROLE, outcome))
        return (outcome or {}).get("payload")

    current = await lead("lead_draft", base_prompt)
    if current is None:
        return {"version": PANEL_VERSION, "final": None, "steps": steps, "failed_step": "lead_draft"}
    for index, (name, role, reviewer) in enumerate(REVIEWERS):
        outcome = await ask(
            role=role, system=REVIEW_SYSTEM, prompt=review_prompt(base_prompt, current),
            purpose=f"strategy_lab:panel:{name}",
        )
        steps.append(_step(name, role, outcome))
        review = (outcome or {}).get("payload")
        if review is None:
            return {"version": PANEL_VERSION, "final": None, "steps": steps, "failed_step": name}
        final = index == len(REVIEWERS) - 1
        lead_step = "lead_final" if final else "lead_revision"
        current = await lead(lead_step, revision_prompt(base_prompt, current, review, reviewer, final=final))
        if current is None:
            return {"version": PANEL_VERSION, "final": None, "steps": steps, "failed_step": lead_step}
    return {"version": PANEL_VERSION, "final": current, "steps": steps, "failed_step": None}


__all__ = [
    "LEAD_ROLE",
    "PANEL_ROLES",
    "PANEL_VERSION",
    "REVIEWERS",
    "review_prompt",
    "revision_prompt",
    "run_panel",
    "worst_case_calls",
]
