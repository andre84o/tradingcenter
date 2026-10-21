"""Research test profiles: the backend owns how a strategy is tested.

A profile fixes, per strategy, the frozen candidate (lineage and spec), its
signal timeframe, the replay cadence (``INTELLIGENCE_POLL_SECONDS``) and the
symbols it may be tested on. Every test runs on one step of the fixed,
sequential period list ``TEST_STEPS``: step 0 is in-sample, steps 1 and 2 are
out-of-sample and never overlap an earlier step. A new test starts at step 0;
an approved AI proposal (one allow-listed parameter change) is tested on the
next step only, so a change is always proven on data it was not derived
from. The Research Hub and the queue API can choose a profile and a symbol,
never a timeframe, period or cadence.

Research only: profiles grant no PAPER, Risk Guard, promotion or LIVE
authority.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

PROFILES_VERSION = "research-test-profiles-v1"

# Every walk-forward test window in candidate validation starts a fresh
# account with this capital (research_validation); a test's net PnL is the
# sum over its windows, its return the windows compounded.
RESEARCH_WINDOW_CAPITAL_USD = Decimal("100")

# The step 5b runner scripts (backend/scripts/) and their spec-version
# prefixes. The Test-Robot runs only these; Strategy Lab uses the prefix of a
# candidate's design_version to name its runner.
RUNNER_SCRIPTS: tuple[tuple[str, str], ...] = (
    ("run_breakout_trend_candidates.py", "breakout-trend-candidates"),
    ("run_breakout_trend_v2_candidates.py", "breakout-trend-v2-candidates"),
    ("run_trend_following_candidates.py", "trend-following-candidates"),
    ("run_mean_reversion_candidates.py", "mean-reversion-candidates"),
    ("run_liquidity_sweep_candidates.py", "liquidity-sweep-candidates"),
)

TEST_STEPS: tuple[dict[str, str | int], ...] = (
    {"step": 0, "kind": "in_sample", "start": "2020-01-01", "end": "2021-12-31"},
    {"step": 1, "kind": "out_of_sample", "start": "2022-01-01", "end": "2023-12-31"},
    {"step": 2, "kind": "out_of_sample_2", "start": "2024-01-01", "end": "2026-06-30"},
)

# profile key -> frozen candidate, timeframe and cadence. timeframe_minutes is
# the genome's signal timeframe (the first entry rule); the robot refuses an
# entry whose resolved candidate has another one. intelligence_poll_seconds
# is the replay decision cadence: 3600 decides on every closed 1h candle;
# 900 is the runtime cadence the validated trend-following v3 and
# mean-reversion v6 runs used (v6 sets research_evaluation_interval_minutes
# = 15, which may not exceed the poll).
PROFILES: dict[str, dict[str, Any]] = {
    "breakout-trend-v2": {
        "label": "Breakout trend v2 (1h)",
        "strategy_family": "breakout-trend-v2-1h",
        "spec_version": "v2",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD", "XRP/USD", "DOGE/USD"),
    },
    "trend-following": {
        "label": "Trend following v3 (1d)",
        "strategy_family": "trend-following-1d",
        "spec_version": "v3",
        "timeframe_minutes": 1440,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD", "XRP/USD", "DOGE/USD"),
    },
    "mean-reversion": {
        "label": "Mean reversion v6 (1h)",
        "strategy_family": "mean-reversion-60m",
        "spec_version": "v6",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD", "XRP/USD", "DOGE/USD"),
    },
}


class ResearchProfileError(ValueError):
    """An entry does not match its profile, or no such step exists."""


def get_profile(key: str) -> dict[str, Any]:
    try:
        return PROFILES[key]
    except KeyError as exc:
        raise ResearchProfileError(f"unknown research profile {key!r}") from exc


def get_step(step: Any) -> dict[str, Any]:
    if isinstance(step, bool) or not isinstance(step, int) or not 0 <= step < len(TEST_STEPS):
        raise ResearchProfileError(f"unknown test step {step!r}")
    return dict(TEST_STEPS[step])


def has_next_step(step: int) -> bool:
    return step + 1 < len(TEST_STEPS)


def timeframe_label(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def describe_profiles() -> list[dict[str, Any]]:
    """The profiles as the Research Hub shows them (read-only)."""
    return [
        {
            "key": key,
            "label": profile["label"],
            "strategy_family": profile["strategy_family"],
            "spec_version": profile["spec_version"],
            "timeframe_minutes": profile["timeframe_minutes"],
            "timeframe": timeframe_label(profile["timeframe_minutes"]),
            "symbols": list(profile["symbols"]),
            "steps": [dict(step) for step in TEST_STEPS],
        }
        for key, profile in PROFILES.items()
    ]


def validate_profile_entry(entry: dict[str, Any]) -> None:
    """Fail closed unless a profile entry is exactly what its profile and
    step allow: lineage, spec, period, cadence and symbols."""
    profile = get_profile(entry.get("profile"))
    step = get_step(entry.get("step"))
    entry_id = entry.get("id")
    expected = {
        "strategy_family": profile["strategy_family"],
        "spec_version": profile["spec_version"],
        "test_period": {"start": step["start"], "end": step["end"]},
        "intelligence_poll_seconds": profile["intelligence_poll_seconds"],
    }
    for key, value in expected.items():
        if entry.get(key) != value:
            raise ResearchProfileError(
                f"entry {entry_id}: {key} {entry.get(key)!r} does not match "
                f"profile {entry['profile']} step {step['step']} ({value!r})"
            )
    outside = sorted(set(entry.get("symbols") or []) - set(profile["symbols"]))
    if outside:
        raise ResearchProfileError(
            f"entry {entry_id}: symbols {', '.join(outside)} are not in "
            f"profile {entry['profile']}"
        )


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def unique_entry_id(base: str, existing: set[str]) -> str:
    base = base[:72]
    if base not in existing:
        return base
    for n in range(2, 1000):
        candidate = f"{base}-{n}"
        if candidate not in existing:
            return candidate
    raise ResearchProfileError(f"no free queue entry id for {base}")


def profile_entry(
    key: str,
    *,
    symbol: str,
    step: int = 0,
    existing_ids: set[str],
    parameter_overrides: dict[str, Any] | None = None,
    parent_id: str | None = None,
    proposal_id: str | None = None,
) -> dict[str, Any]:
    """A pending queue entry for one profile, symbol and step."""
    profile = get_profile(key)
    period = get_step(step)
    if symbol not in profile["symbols"]:
        raise ResearchProfileError(f"symbol {symbol!r} is not in profile {key}")
    suffix = "" if not parameter_overrides else "-ai"
    entry = {
        "id": unique_entry_id(f"{key}-{_slug(symbol)}-s{step}{suffix}", existing_ids),
        "profile": key,
        "profiles_version": PROFILES_VERSION,
        "step": step,
        "strategy_family": profile["strategy_family"],
        "spec_version": profile["spec_version"],
        "test_period": {"start": period["start"], "end": period["end"]},
        "symbols": [symbol],
        "intelligence_poll_seconds": profile["intelligence_poll_seconds"],
        "status": "pending",
    }
    if parameter_overrides:
        entry["parameter_overrides"] = dict(parameter_overrides)
    if parent_id:
        entry["parent_id"] = parent_id
    if proposal_id:
        entry["proposal_id"] = proposal_id
    validate_profile_entry(entry)
    return entry


def next_step_entry(
    parent: dict[str, Any],
    *,
    parameter_overrides: dict[str, Any],
    proposal_id: str,
    existing_ids: set[str],
) -> dict[str, Any]:
    """The rerun of an approved proposal: the parent's profile and symbols
    on the next step, with the approved change."""
    step = int(parent["step"])
    if not has_next_step(step):
        raise ResearchProfileError(
            f"entry {parent['id']} is on the last step ({step}); there is no "
            "unused period left for a rerun"
        )
    symbols = list(parent["symbols"])
    entry = profile_entry(
        parent["profile"],
        symbol=symbols[0],
        step=step + 1,
        existing_ids=existing_ids,
        parameter_overrides=parameter_overrides,
        parent_id=parent["id"],
        proposal_id=proposal_id,
    )
    entry["symbols"] = symbols
    validate_profile_entry(entry)
    return entry
