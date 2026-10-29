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
    # v1's "at most about 20 trades" made the first run (2026-10-28,
    # e5b2a853) set falsification.min_trades to 8 and 6, below the thesis
    # floor of 10, so both proposals were refused. v2 states the floors the
    # strategy must meet anyway: the challenger gate needs at least 10
    # trades, and the full validation at least 50 per symbol.
    "slow-trend-v2": {
        "version": "slow-trend-v2",
        "signal_timeframes": [240, 1440],
        "text": (
            "Ägarens inriktning (2026-10-28), bindande för varje förslag: "
            "långsam trendföljning med signal på 4h eller 1d, inga strategier "
            "på 1h eller kortare. Sikta på 15–25 affärer per testperiod: "
            "testet kräver minst 10 affärer och den fulla valideringen minst "
            "50 per symbol, så en strategi med bara några få affärer per "
            "period kan aldrig godkännas, och thesis.falsification.min_trades "
            "måste vara minst 10. Ligg i marknaden när trenden är uppåt och gå ur vid "
            "ett tydligt trendbrott: strategin ska fånga det mesta av "
            "uppgångarna men undvika de stora fallen, så att den kan slå köp "
            "och behåll över en hel cykel med lägre drawdown. Undvik täta "
            "in- och utgångar och snäva stopp som skakar ut positionen i en "
            "pågående trend. Bakgrund: strategier som handlade ofta (50+ "
            "affärer per period) förlorade på avgifter och falska signaler, "
            "medan långsamma 4h- och 1d-trendstrategier gick med vinst men "
            "låg efter köp och behåll i starka uppgångar."
        ),
    },
}
DEFAULT_BRIEF = "slow-trend-v2"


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
