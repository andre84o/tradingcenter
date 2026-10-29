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
    # Owner's "Kör" 2026-10-29: the v2 round's BTC 4h trend strategy made
    # money on BTC and ETH with 8-26 trades and 3-7 % drawdown, but left
    # most of the bull markets on the table (it sold 3 % under EMA50 on 4h).
    # v3 keeps v2's floors and asks for an exit only on a daily trend break,
    # with 4h re-entries so the trade count still reaches the floors.
    "slow-trend-v3": {
        "version": "slow-trend-v3",
        "signal_timeframes": [240, 1440],
        "text": (
            "Ägarens inriktning (2026-10-29), bindande för varje förslag: "
            "långsam trendföljning med signal på 4h eller 1d, inga strategier "
            "på 1h eller kortare. Strategin ska ligga kvar i starka uppgångar: "
            "gå ur först vid ett trendbrott på dagsbasis (till exempel "
            "dagsstängning under 1d EMA200, eller 1d EMA50 under 1d EMA200), "
            "inte vid en rekyl på 4h eller några procent under ett kort "
            "medelvärde. En släpande stopp ska vara vid (minst 5 × ATR) eller "
            "saknas, och inget fast vinstmål. Använd 4h-signaler för att gå in "
            "igen efter en rekyl i en pågående dagstrend, så att antalet "
            "affärer räcker: sikta på 15–25 affärer per testperiod, eftersom "
            "testet kräver minst 10 affärer och den fulla valideringen minst "
            "50 per symbol, och thesis.falsification.min_trades måste vara "
            "minst 10. Bakgrund: en BTC 4h-trendstrategi som sålde 3 % under "
            "EMA50 på 4h gick med vinst på BTC och ETH med låg drawdown men "
            "missade det mesta av uppgångarna och låg långt efter köp och "
            "behåll; strategier som handlade ofta förlorade på avgifter och "
            "falska signaler."
        ),
    },
}
DEFAULT_BRIEF = "slow-trend-v3"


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
