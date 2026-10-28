"""The owner's research brief for Strategy Lab discovery.

Owner's decision 2026-10-28 ("Ja, bygg punkt 1"): discovery, and every model
of the AI panel, follows a written research direction instead of searching
freely. The brief chosen by ``STRATEGY_LAB_RESEARCH_BRIEF`` (default the
current brief; empty = none) does two things:

* its text goes into the prompt as ``[INRIKTNING]``, which the lead must
  follow and every reviewer checks against;
* its signal timeframes are enforced in code: discovery only offers the AI
  the brief's timeframes (``brief_timeframes``), so a proposal on another
  timeframe is refused by the existing universe check.

The brief is part of the evidence fingerprint, so a new brief is a new
analysis. It never changes a gate, a test, the autopilot or PAPER: it only
narrows what is proposed. A new brief is a new entry here (a reviewed
change), never an edit of an old one.
"""

from __future__ import annotations

from typing import Any

BRIEFS: dict[str, dict[str, Any]] = {
    # Owner's decision 2026-10-28, from what the tests showed: frequent
    # trading lost to fees and false signals (the XRP 1h strategy, the
    # fades, the SHORT strategies), while the slow 4h/1d trend strategies
    # made money with low drawdown but lagged buy-and-hold in bull markets.
    "slow-trend-v1": {
        "version": "slow-trend-v1",
        "signal_timeframes": [240, 1440],
        "text": (
            "Ägarens inriktning (2026-10-28), bindande för varje förslag: "
            "långsam trendföljning med signal på 4h eller 1d, inga strategier "
            "på 1h eller kortare. Sikta på högst cirka 20 affärer per "
            "testperiod. Ligg i marknaden när trenden är uppåt och gå ur vid "
            "ett tydligt trendbrott: strategin ska fånga det mesta av "
            "uppgångarna men undvika de stora fallen, så att den kan slå köp "
            "och behåll över en hel cykel med lägre drawdown. Undvik täta "
            "in- och utgångar och snäva stopp som skakar ut positionen i en "
            "pågående trend. Bakgrund: strategier som handlade ofta förlorade "
            "på avgifter och falska signaler, medan långsamma 4h- och "
            "1d-trendstrategier gick med vinst men låg efter köp och behåll i "
            "starka uppgångar."
        ),
    },
}
DEFAULT_BRIEF = "slow-trend-v1"


class UnknownResearchBrief(ValueError):
    pass


def research_brief(settings: Any) -> dict[str, Any] | None:
    """The configured brief, None when ``STRATEGY_LAB_RESEARCH_BRIEF`` is
    empty; an unknown name refuses (no run on a brief nobody wrote)."""
    name = str(getattr(settings, "strategy_lab_research_brief", "") or "").strip()
    if not name:
        return None
    if name not in BRIEFS:
        raise UnknownResearchBrief(name)
    return BRIEFS[name]


def brief_timeframes(timeframes: list[int], brief: dict[str, Any] | None) -> list[int]:
    """The discovery timeframes the brief allows (all without a brief)."""
    if brief is None:
        return list(timeframes)
    allowed = set(brief["signal_timeframes"])
    return [tf for tf in timeframes if tf in allowed]


__all__ = ["BRIEFS", "DEFAULT_BRIEF", "UnknownResearchBrief", "brief_timeframes", "research_brief"]
