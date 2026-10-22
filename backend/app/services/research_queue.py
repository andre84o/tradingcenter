"""The Research Test-Robot queue (a JSON file on the VPS).

Shared by ``scripts/run_research_orchestrator.py`` (the robot) and the API
(Research Hub: list jobs, add a profile test, queue an approved rerun). The
API only appends entries; every heavy step runs in the robot. Every change is
a locked read-modify-write with an atomic replace, so the API, ``add`` and
``reset`` are safe while a robot run is active. The file is validated as a
whole before it is written, and a malformed entry fails closed.

Entries with a ``profile`` (app.services.research_test_profiles) must match
their profile and step exactly; entries without one are the operator's
free-form CLI entries.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

QUEUE_VERSION = "research-orchestrator-queue-v1"
DEFAULT_QUEUE = "/var/lib/tradingcenter/research-orchestrator/queue.json"
# Exit code of a run that finds another orchestrator holding the lock
# (EX_TEMPFAIL): a skip, listed as SuccessExitStatus in the systemd units.
LOCK_BUSY_EXIT_CODE = 75

# skipped_insufficient_data: the pre-run check found too few
# historical_candles for the period, symbol and a required timeframe; the
# robot moved on without validating (app.services.research_data_check).
STATUSES = (
    "pending",
    "running",
    "completed",
    "rejected",
    "failed",
    "skipped_insufficient_data",
)
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
_SYMBOL = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+$")


class QueueError(ValueError):
    """The strategy queue is malformed; nothing is run."""


class QueueEntryNotFound(LookupError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _day(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise QueueError(f"{field} must be YYYY-MM-DD, got {value!r}") from exc


def validate_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise QueueError("every queue entry must be an object")
    entry_id = entry.get("id")
    if not isinstance(entry_id, str) or not _ID.match(entry_id):
        raise QueueError(
            f"entry id {entry_id!r} must be lower-case letters, digits, "
            "'.', '_' or '-' (at most 80)"
        )
    for key in ("strategy_family", "spec_version"):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            raise QueueError(f"entry {entry_id}: {key} is required")
    period = entry.get("test_period")
    if not isinstance(period, dict):
        raise QueueError(f"entry {entry_id}: test_period is required")
    start = _day(period.get("start"), f"{entry_id}.test_period.start")
    end = _day(period.get("end"), f"{entry_id}.test_period.end")
    if end <= start:
        raise QueueError(f"entry {entry_id}: test_period end <= start")
    symbols = entry.get("symbols")
    if (
        not isinstance(symbols, list)
        or not symbols
        or not all(isinstance(s, str) and _SYMBOL.match(s) for s in symbols)
        or len(set(symbols)) != len(symbols)
    ):
        raise QueueError(
            f"entry {entry_id}: symbols must be distinct pairs like BTC/USD"
        )
    if entry.get("status") not in STATUSES:
        raise QueueError(
            f"entry {entry_id}: status must be one of {', '.join(STATUSES)}"
        )
    if entry.get("parameter_overrides") is not None:
        from app.services.research_parameter_overrides import (
            ParameterOverrideError,
            normalize_overrides,
        )

        try:
            normalize_overrides(entry["parameter_overrides"])
        except ParameterOverrideError as exc:
            raise QueueError(f"entry {entry_id}: {exc}") from exc
    for key in ("parent_id", "proposal_id"):
        if entry.get(key) is not None and not isinstance(entry[key], str):
            raise QueueError(f"entry {entry_id}: {key} must be a string")
    if entry.get("ai_proposal") is not None and not isinstance(entry["ai_proposal"], dict):
        raise QueueError(f"entry {entry_id}: ai_proposal must be an object")
    for key, minimum in (("intelligence_poll_seconds", 60), ("diagnose_days", 1)):
        value = entry.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
            or value < minimum
        ):
            raise QueueError(f"entry {entry_id}: {key} must be an integer >= {minimum}")
    if entry.get("validation_model") is not None and entry.get("profile") is None:
        raise QueueError(f"entry {entry_id}: a validation batch block needs a profile")
    if entry.get("batch_analysis") is not None and not isinstance(entry["batch_analysis"], dict):
        raise QueueError(f"entry {entry_id}: batch_analysis must be an object")
    if entry.get("profile") is not None:
        from app.services.research_test_profiles import (
            ResearchProfileError,
            validate_profile_entry,
        )

        try:
            validate_profile_entry(entry)
        except ResearchProfileError as exc:
            raise QueueError(str(exc)) from exc
    return entry


def validate_queue(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("version") != QUEUE_VERSION:
        raise QueueError(f"queue must be an object with version {QUEUE_VERSION}")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise QueueError("queue entries must be a list")
    seen: set[str] = set()
    for entry in entries:
        validate_entry(entry)
        if entry["id"] in seen:
            raise QueueError(f"duplicate entry id {entry['id']}")
        seen.add(entry["id"])
    return payload


@contextmanager
def locked(path: Path, *, blocking: bool = True) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(handle, flags)
        except BlockingIOError as exc:
            # A scheduled run that finds another one active is a skip, not a
            # failure: exit with LOCK_BUSY_EXIT_CODE, which the systemd units
            # list as SuccessExitStatus, so overlapping timers stay green.
            print(
                f"another orchestrator holds {path}; not starting a second run",
                file=sys.stderr,
                flush=True,
            )
            raise SystemExit(LOCK_BUSY_EXIT_CODE) from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Queue:
    """The JSON strategy queue. Every change is a locked read-modify-write,
    so ``add``, an operator's ``reset`` and the API are safe while a run is
    active."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.run_lock_path = self.path.with_name(self.path.name + ".run.lock")
        # Held by `discover` so two scheduled discoveries never overlap.
        self.discover_lock_path = self.path.with_name(self.path.name + ".discover.lock")
        # "Kör nu": the Research Hub writes this file and the systemd path
        # unit tradingcenter-research-orchestrator-now.path starts the robot
        # for the requested entries (`run --requested`).
        self.run_now_path = self.path.with_name("run-now.request")

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": QUEUE_VERSION, "entries": []}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise QueueError(f"{self.path} is not valid JSON: {exc}") from exc
        return validate_queue(payload)

    def _write(self, payload: dict[str, Any]) -> None:
        validate_queue(payload)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, sort_keys=False, default=str) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def load(self) -> dict[str, Any]:
        # Reading never creates the queue directory (the API reads too).
        if not self.path.exists():
            return {"version": QUEUE_VERSION, "entries": []}
        with locked(self.lock_path):
            return self._read()

    def update(self, mutate: Callable[[dict[str, Any]], Any]) -> Any:
        with locked(self.lock_path):
            payload = self._read()
            result = mutate(payload)
            self._write(payload)
            return result

    def apply(
        self,
        mutate: Callable[[dict[str, Any]], Any],
        *,
        backup_to: Path | None = None,
    ) -> tuple[Any, bool]:
        """Like ``update``, but writes only when ``mutate`` changed the
        payload, and first copies the current file to ``backup_to`` (under
        the same lock, so the backup is exactly what was replaced). Returns
        ``(mutate's result, written)``."""
        with locked(self.lock_path):
            payload = self._read()
            before = json.dumps(payload, sort_keys=True, default=str)
            result = mutate(payload)
            if json.dumps(payload, sort_keys=True, default=str) == before:
                return result, False
            if backup_to is not None and self.path.exists():
                backup_to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.path, backup_to)
            self._write(payload)
            return result, True

    def update_entry(self, entry_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        def mutate(payload: dict[str, Any]) -> dict[str, Any]:
            entry = find_entry(payload, entry_id)
            entry.update(changes)
            return dict(entry)

        return self.update(mutate)


def find_entry(payload: dict[str, Any], entry_id: str) -> dict[str, Any]:
    for entry in payload["entries"]:
        if entry["id"] == entry_id:
            return entry
    raise QueueEntryNotFound(f"no queue entry {entry_id}")
