"""Evidence status of research test results: development, validation or
holdout, and whether a holdout result may be called unseen.

Principle (the same as ``historical_independent_validation``): a historical
period is hypothesis evidence. A result may teach the AI something, but
then it can no longer be the unseen final test of the improved strategy.
This module only classifies stored queue entries and provenance; it never
changes a result.

Statuses per finished test:

- ``DEVELOPMENT`` (step 0) and ``VALIDATION`` (step 1): data the strategy's
  development may have used; Strategy Lab discovery reads these results.
- ``HOLDOUT_CHAIN_UNSEEN``: a holdout-period test whose strategy chain had,
  provably, never seen that period before: its discovery run recorded the
  current holdout filter (no evidence after the discovery cut-off) and no
  test of the same chain touched the period earlier. It is still a
  historical period other research may know, so it is never labelled
  "independent"; prospective validation on unseen future data is the
  stronger check (``historical_independent_validation``).
- ``HOLDOUT_EXPOSED``: the chain already saw the period: an earlier test of
  the same chain covered it, or the strategy was proposed after a chain
  result on it existed.
- ``HOLDOUT_INDEPENDENCE_UNVERIFIED``: the provenance needed to prove the
  chain never saw the period is missing (fixed profiles built by people,
  discovery runs from before the holdout filter v2, a missing run row).

Research Validation v2: the holdout is the last validation block of the
entry's timeframe (``research_test_profiles.VALIDATION_BLOCKS`` block 5,
2025-01-01 .. 2026-06-30; for 1m the short 1m holdout period). A block entry
is a holdout test when it is that block; any other entry when its period
overlaps the holdout of its timeframe (``entry_is_holdout``), so the legacy
step 2 (2024-01-01 .. 2026-06-30) still counts as a holdout look. Blocks 1-2
are ``DEVELOPMENT``, blocks 3-4 ``VALIDATION``: both were used for
selection once an AI analysed them. Whether discovery excluded the holdout
is checked against the holdout start of each test's own timeframe.

A chain is one Strategy Lab idea across its proposals (same
``logic_fingerprint``, ``duplicate_of``, or a cited Strategy Lab test result
of another proposal) or one strategy
family for the fixed profiles; derived reruns (approved parameter changes)
share their parent's family and therefore its chain.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from app.services.research_test_profiles import (
    HOLDOUT_KIND,
    blocks_for,
    entry_timeframe,
    holdout_block,
    is_batch_entry,
    is_lab_profile,
)

EVIDENCE_STATUS_VERSION = "evidence-status-v2"
# Discovery runs that record this filter version excluded every item whose
# period may reach the holdout (including undated Knowledge Bank verdicts).
# v3: the holdout is validation block 5; v2 (holdout from 2024-01-01) was
# stricter and still counts. Whether a run's data stopped before a test's
# holdout is checked per test (its timeframe's holdout start).
HOLDOUT_FILTER_VERSION = "holdout-filter-v3"
ACCEPTED_HOLDOUT_FILTER_VERSIONS = frozenset({"holdout-filter-v2", HOLDOUT_FILTER_VERSION})

DEVELOPMENT = "DEVELOPMENT"
VALIDATION = "VALIDATION"
HOLDOUT_CHAIN_UNSEEN = "HOLDOUT_CHAIN_UNSEEN"
HOLDOUT_EXPOSED = "HOLDOUT_EXPOSED"
HOLDOUT_INDEPENDENCE_UNVERIFIED = "HOLDOUT_INDEPENDENCE_UNVERIFIED"

HOLDOUT_START = date.fromisoformat(holdout_block()["start"])
HOLDOUT_END = date.fromisoformat(holdout_block()["end"])
_FINISHED = {"completed", "rejected"}


def holdout_bounds(timeframe_minutes: Any = None) -> tuple[date, date]:
    block = holdout_block(timeframe_minutes)
    return date.fromisoformat(block["start"]), date.fromisoformat(block["end"])


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def touches_holdout(period: dict[str, Any] | None, timeframe_minutes: Any = None) -> bool:
    """True when a test period overlaps the holdout period (of a timeframe;
    default: validation block 5)."""
    start, end = _day((period or {}).get("start")), _day((period or {}).get("end"))
    if start is None or end is None:
        return True  # unknown period: assume the worst
    hold_start, hold_end = holdout_bounds(timeframe_minutes)
    return start <= hold_end and end >= hold_start


def entry_is_holdout(entry: dict[str, Any] | None) -> bool:
    """A queue entry, job or learning row that looked at the holdout: the
    holdout block of a validation batch, or any period that overlaps the
    holdout of its timeframe."""
    entry = entry or {}
    timeframe = entry_timeframe(entry) if entry.get("profile") else entry.get("timeframe_minutes")
    if is_batch_entry(entry):
        blocks = blocks_for(timeframe)
        block = entry.get("block")
        return not (isinstance(block, int) and 1 <= block <= len(blocks)) or blocks[block - 1]["kind"] == HOLDOUT_KIND
    return touches_holdout(entry.get("test_period"), timeframe)


def _block_kind(job: dict[str, Any]) -> str | None:
    if not is_batch_entry(job):
        return None
    blocks = blocks_for(entry_timeframe(job))
    block = job.get("block")
    return blocks[block - 1]["kind"] if isinstance(block, int) and 1 <= block <= len(blocks) else None


def lab_provenance(proposal: dict[str, Any], run: dict[str, Any] | None) -> dict[str, Any]:
    """Whether a Strategy Lab proposal's discovery provably excluded the
    holdout, and the chain and time it belongs to."""
    summary = (run or {}).get("evidence_summary") or {}
    data_until = _day(summary.get("data_until"))
    if run is None:
        reason = "discovery_run_missing"
    elif summary.get("holdout_filter_version") not in ACCEPTED_HOLDOUT_FILTER_VERSIONS:
        reason = "discovery_before_holdout_filter_v2"
    elif data_until is None or data_until >= HOLDOUT_START:
        reason = "discovery_data_reaches_holdout"
    else:
        reason = None
    return {
        "verified": reason is None,
        "reason": reason,
        "created_at": proposal.get("created_at"),
        # Checked again per test against its own timeframe's holdout.
        "data_until": data_until.isoformat() if data_until else None,
    }


def lab_chains(proposals: list[dict[str, Any]]) -> dict[str, str]:
    """Proposal id -> chain id (union of logic fingerprint, duplicate_of and
    cited Strategy Lab results), so an improved idea inherits the exposure
    of the idea it came from."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_logic: dict[str, str] = {}
    by_prefix = {str(p["id"])[:8]: str(p["id"]) for p in proposals if p.get("id")}
    for p in proposals:
        pid = str(p.get("id") or "")
        if not pid:
            continue
        find(pid)
        logic = str(p.get("logic_fingerprint") or "")
        if logic:
            if logic in by_logic:
                union(pid, by_logic[logic])
            else:
                by_logic[logic] = pid
        if p.get("duplicate_of"):
            union(pid, str(p["duplicate_of"]))
        # A proposal that cites a Strategy Lab test result (an L item)
        # learned from that strategy: it joins that strategy's chain.
        for evidence in list(p.get("supporting_evidence") or []) + list(p.get("contradicting_evidence") or []):
            item = (evidence or {}).get("item") if isinstance(evidence, dict) else None
            source = str((item or {}).get("proposal_id") or "")
            if source:
                union(pid, by_prefix.get(source[:8], source))
    return {pid: f"lab:{find(pid)}" for pid in list(parent)}


def classify_jobs(
    jobs: list[dict[str, Any]],
    *,
    provenance: dict[str, dict[str, Any]] | None = None,
    chains: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Job id -> evidence status for every Research Hub job."""
    provenance = provenance or {}
    chains = chains or {}

    def chain_of(job: dict[str, Any]) -> str:
        pid = job.get("strategy_lab_proposal_id")
        if pid and str(pid) in chains:
            return chains[str(pid)]
        return f"family:{job.get('strategy_family')}"

    # Earlier holdout looks per chain: (time the result existed, job id).
    looks: dict[str, list[tuple[datetime, str]]] = {}
    for job in jobs:
        if job.get("status") in _FINISHED and entry_is_holdout(job):
            seen = _when(job.get("finished_at")) or _when(job.get("added_at"))
            if seen is not None:
                looks.setdefault(chain_of(job), []).append((seen, job["id"]))

    out: dict[str, dict[str, Any]] = {}
    for job in jobs:
        step = job.get("step")
        period = job.get("test_period")
        base = {"version": EVIDENCE_STATUS_VERSION, "chain": chain_of(job)}
        if not entry_is_holdout(job):
            kind = _block_kind(job)
            validation = kind == "validation" if kind else step == 1
            out[job["id"]] = {
                **base,
                "status": VALIDATION if validation else DEVELOPMENT,
                "reasons": ["used_for_validation" if validation else "used_for_development"],
            }
            continue
        reasons: list[str] = []
        lab = is_lab_profile(job.get("profile"))
        pid = str(job.get("strategy_lab_proposal_id") or "")
        info = provenance.get(pid) if lab and pid else None
        started = _when(job.get("added_at"))
        earlier = [
            other for when, other in looks.get(chain_of(job), [])
            if other != job["id"] and (started is None or when <= started)
        ]
        if earlier:
            reasons.append("chain_already_tested_on_holdout")
        if info is not None:
            created = _when(info.get("created_at"))
            if created is not None and any(
                when <= created for when, _ in looks.get(chain_of(job), [])
            ):
                reasons.append("proposed_after_chain_holdout_result")
        if reasons:
            status = HOLDOUT_EXPOSED
        elif not lab:
            status, reasons = HOLDOUT_INDEPENDENCE_UNVERIFIED, ["no_development_provenance"]
        elif info is None:
            status, reasons = HOLDOUT_INDEPENDENCE_UNVERIFIED, ["proposal_provenance_missing"]
        elif not info.get("verified"):
            status, reasons = HOLDOUT_INDEPENDENCE_UNVERIFIED, [str(info.get("reason") or "unverified")]
        elif _day(info.get("data_until")) is not None and _day(info.get("data_until")) >= holdout_bounds(
            entry_timeframe(job)
        )[0]:
            # e.g. a 1m holdout (2024-01/02) that discovery data reached.
            status, reasons = HOLDOUT_INDEPENDENCE_UNVERIFIED, ["discovery_data_reaches_holdout"]
        elif started is None:
            status, reasons = HOLDOUT_INDEPENDENCE_UNVERIFIED, ["test_time_unknown"]
        else:
            status, reasons = HOLDOUT_CHAIN_UNSEEN, ["discovery_excluded_holdout", "first_look_of_chain"]
        out[job["id"]] = {**base, "status": status, "reasons": reasons}
    return out
