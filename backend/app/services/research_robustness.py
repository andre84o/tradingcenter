"""Research robustness reports: Volatility Intelligence v1 and Monte Carlo
Stress Testing v1 of stored walk-forward experiments (docs/research-robustness.md).

The reports are computed offline, by the Test-Robot after a test
(``RESEARCH_ROBUSTNESS_REPORTS_ENABLED``) or by
``scripts/run_research_robustness.py``, never in an API request. They read
what the validation stored (``research_experiments`` and
``research_experiment_windows``) and the closed historical candles of the
tested symbol and timeframe (``load_research_timeframe_candles``, the same
loader and synthesis as candidate validation), and store one append-only
row per report in ``research_robustness_reports`` (migration 104). An
unchanged input is not analysed twice.

Research only: no report changes a stored result, a strategy, Quant, Risk
Guard, PAPER or LIVE, and a simulated path is never evidence.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.monte_carlo_stress import (
    DEFAULT_SEED,
    DEFAULT_SIMULATIONS,
    JOINT_SYMBOLS,
    MONTE_CARLO_VERSION,
    build_joint_stress,
    build_stress_report,
)
from app.services.research_evidence_status import touches_holdout
from app.services.research_trade_sample import extract_trade_sample, parse_time
from app.services.volatility_intelligence import (
    VOLATILITY_INTELLIGENCE_VERSION,
    build_volatility_profile,
    warmup_bars,
)

REPORT_VERSIONS = {
    "volatility_profile": VOLATILITY_INTELLIGENCE_VERSION,
    "monte_carlo_stress": MONTE_CARLO_VERSION,
    "joint_stress": MONTE_CARLO_VERSION,
}
PER_EXPERIMENT_KINDS = ("volatility_profile", "monte_carlo_stress")
FINISHED = ("completed", "rejected")


class ResearchRobustnessError(RuntimeError):
    pass


def experiment_timeframe(experiment: dict[str, Any], windows: list[dict[str, Any]]) -> int | None:
    """The strategy's signal timeframe (first entry rule), else the
    replay's base interval stored in the window results."""
    genome = ((experiment.get("config_snapshot") or {}).get("genome") or {})
    rules = ((genome.get("rule_spec") or {}).get("entry_rules")) or []
    if rules and isinstance(rules[0], dict):
        try:
            return int(rules[0]["timeframe_minutes"])
        except (KeyError, TypeError, ValueError):
            pass
    for row in windows:
        strategy = ((row.get("result") or {}).get("strategy") or {})
        if strategy.get("interval_minutes"):
            return int(strategy["interval_minutes"])
    return None


def evidence_partition(experiment: dict[str, Any], timeframe_minutes: int | None = None) -> dict[str, Any]:
    """Whether the experiment's period reaches the holdout of its timeframe
    (``research_evidence_status``). The stored end is exclusive, so its last
    day is the day before (a block ending 2024-12-31 is stored with an end of
    2025-01-01). A holdout report is shown but never handed to Strategy Lab
    discovery."""
    start, end = parse_time(experiment.get("evaluation_start")), parse_time(experiment.get("evaluation_end"))
    last = end - timedelta(microseconds=1) if end else None
    period = {"start": start.date().isoformat() if start else None, "end": last.date().isoformat() if last else None}
    return {"period": period, "holdout": bool(touches_holdout(period, timeframe_minutes))}


def report_row(
    *,
    kind: str,
    report: dict[str, Any],
    experiment_id: str | None,
    experiment_ids: list[str],
    queue_entry_id: str | None,
    symbol: str | None,
    timeframe_minutes: int | None,
) -> dict[str, Any]:
    sample = report.get("sample_size")
    return {
        "report_kind": kind,
        "report_version": REPORT_VERSIONS[kind],
        "input_fingerprint": report["input_fingerprint"],
        "experiment_id": experiment_id,
        "experiment_ids": experiment_ids,
        "queue_entry_id": queue_entry_id,
        "symbol": symbol,
        "timeframe_minutes": timeframe_minutes,
        "status": report["status"],
        "seed": report.get("seed"),
        "simulations": report.get("simulations"),
        "sample_size": (
            sum(sample.values()) if isinstance(sample, dict)
            else sample if isinstance(sample, int)
            else (report.get("overall") or {}).get("trades")
        ),
        "report": report,
    }


async def load_candles(
    *,
    candle_repository: Any,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    start: Any,
    end: Any,
) -> dict[str, Any]:
    """Closed candles from the volatility warm-up before ``start`` to
    ``end`` through the candidate-validation loader (30m/180m synthesized
    exactly as validation does)."""
    from app.services.research_timeframe_synthesis import load_research_timeframe_candles

    begin = parse_time(start) - timedelta(minutes=interval_minutes * warmup_bars(interval_minutes))
    loaded = await load_research_timeframe_candles(
        repository=candle_repository,
        exchange=exchange,
        symbol=symbol,
        target_interval_minutes=interval_minutes,
        start=begin,
        end=parse_time(end),
    )
    return {
        "rows": loaded["rows"],
        "source": {
            "table": "historical_candles",
            "exchange": exchange,
            "symbol": symbol,
            "interval_minutes": interval_minutes,
            "source_interval_minutes": loaded["source_interval_minutes"],
            "synthetic": loaded["synthetic"],
            "synthesis_version": loaded["synthesis_version"],
            "requested_start": begin.isoformat(),
            "requested_end": parse_time(end).isoformat(),
        },
    }


async def analyze_experiment(
    *,
    results_repository: Any,
    candle_repository: Any,
    exchange: str,
    experiment_id: UUID,
    queue_entry_id: str | None = None,
    seed: int = DEFAULT_SEED,
    simulations: int = DEFAULT_SIMULATIONS,
) -> dict[str, Any]:
    """Both per-experiment reports (not stored) plus what the joint report
    needs from this experiment."""
    experiment = await results_repository.get_experiment(experiment_id=experiment_id)
    if experiment is None:
        raise ResearchRobustnessError(f"experiment {experiment_id} not found")
    if experiment.get("status") != "completed":
        raise ResearchRobustnessError(f"experiment {experiment_id} is {experiment.get('status')}, not completed")
    windows = await results_repository.get_experiment_windows(experiment_id=experiment_id)
    sample = extract_trade_sample(windows)
    timeframe = experiment_timeframe(experiment, windows)
    symbol = str(experiment.get("symbol") or "")
    candles: dict[str, Any] = {"rows": [], "source": {}}
    if timeframe is not None and sample.windows:
        candles = await load_candles(
            candle_repository=candle_repository, exchange=exchange, symbol=symbol,
            interval_minutes=timeframe, start=experiment["evaluation_start"], end=experiment["evaluation_end"],
        )
    partition = evidence_partition(experiment, timeframe)
    volatility = build_volatility_profile(
        experiment=experiment, sample=sample, candles=candles["rows"],
        interval_minutes=timeframe or 1, candle_source=candles["source"],
    )
    if timeframe is None:
        volatility = {**volatility, "status": "INSUFFICIENT_DATA", "reasons": ["unknown_timeframe"]}
    stress = build_stress_report(experiment=experiment, sample=sample, seed=seed, simulations=simulations)
    for report in (volatility, stress):
        report["evidence_partition"] = partition
    rows = [
        report_row(kind=kind, report=report, experiment_id=str(experiment_id),
                   experiment_ids=[str(experiment_id)], queue_entry_id=queue_entry_id,
                   symbol=symbol, timeframe_minutes=timeframe)
        for kind, report in (("volatility_profile", volatility), ("monte_carlo_stress", stress))
    ]
    return {"experiment": experiment, "sample": sample, "candles": candles["rows"],
            "timeframe": timeframe, "rows": rows, "partition": partition}


async def analyze_entry_experiments(
    *,
    results_repository: Any,
    candle_repository: Any,
    robustness_repository: Any,
    exchange: str,
    entry: dict[str, Any],
    seed: int = DEFAULT_SEED,
    simulations: int = DEFAULT_SIMULATIONS,
    apply: bool = False,
) -> list[dict[str, Any]]:
    """Reports of one finished queue entry: per experiment, then BTC/ETH
    together when the entry tested both. Stored only with ``apply``."""
    experiments = [
        e for e in ((entry.get("result") or {}).get("experiments") or [])
        if isinstance(e, dict) and e.get("experiment_id")
    ]
    analysed: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for item in experiments:
        result = await analyze_experiment(
            results_repository=results_repository, candle_repository=candle_repository,
            exchange=exchange, experiment_id=UUID(str(item["experiment_id"])),
            queue_entry_id=entry.get("id"), seed=seed, simulations=simulations,
        )
        analysed[str(result["experiment"].get("symbol"))] = result
        rows.extend(result["rows"])
    if all(symbol in analysed for symbol in JOINT_SYMBOLS):
        joint = build_joint_stress(
            experiments={s: analysed[s]["experiment"] for s in JOINT_SYMBOLS},
            samples={s: analysed[s]["sample"] for s in JOINT_SYMBOLS},
            price_series={s: analysed[s]["candles"] for s in JOINT_SYMBOLS},
            seed=seed, simulations=simulations,
        )
        joint["evidence_partition"] = analysed[JOINT_SYMBOLS[0]]["partition"]
        timeframes = {analysed[s]["timeframe"] for s in JOINT_SYMBOLS}
        rows.append(report_row(
            kind="joint_stress", report=joint, experiment_id=None,
            experiment_ids=[str(analysed[s]["experiment"]["id"]) for s in JOINT_SYMBOLS],
            queue_entry_id=entry.get("id"), symbol=None,
            timeframe_minutes=timeframes.pop() if len(timeframes) == 1 else None,
        ))
    if apply:
        stored = []
        for row in rows:
            saved = await robustness_repository.insert_report(row=row)
            stored.append({**row, "id": saved.get("id") if saved else None, "stored": saved is not None})
        return stored
    return rows


def pending_entries(payload: dict[str, Any], analysed: set[str]) -> list[dict[str, Any]]:
    """Finished queue entries with an experiment that has no report of the
    current versions yet (oldest finished first)."""
    out = []
    for entry in payload.get("entries") or []:
        if entry.get("status") not in FINISHED or not isinstance(entry.get("result"), dict):
            continue
        ids = [str(e.get("experiment_id")) for e in entry["result"].get("experiments") or [] if e.get("experiment_id")]
        if ids and any(i not in analysed for i in ids):
            out.append(entry)
    return sorted(out, key=lambda e: str(e.get("finished_at") or ""))


async def record_pending_reports(
    *,
    payload: dict[str, Any],
    results_repository: Any,
    candle_repository: Any,
    robustness_repository: Any,
    exchange: str,
    max_entries: int,
    simulations: int = DEFAULT_SIMULATIONS,
    first: str | None = None,
) -> list[str]:
    """Store reports for at most ``max_entries`` finished entries (the entry
    ``first`` before the backlog). An entry that fails is reported and
    counts against the limit; the others run."""
    analysed = await robustness_repository.analysed_experiment_ids()
    pending = pending_entries(payload, analysed)
    pending.sort(key=lambda e: e.get("id") != first)
    done = []
    for entry in pending[:max_entries]:
        try:
            rows = await analyze_entry_experiments(
                results_repository=results_repository, candle_repository=candle_repository,
                robustness_repository=robustness_repository, exchange=exchange, entry=entry,
                simulations=simulations, apply=True,
            )
        except Exception as exc:  # noqa: BLE001 - one entry never stops the others
            done.append(f"{entry['id']}=failed:{type(exc).__name__}: {exc}"[:300])
            continue
        done.append(f"{entry['id']}=" + ",".join(f"{r['report_kind']}:{r['status']}" for r in rows))
    return done


def report_view(row: dict[str, Any]) -> dict[str, Any]:
    """The API shape of a stored report."""
    return {
        "id": str(row["id"]),
        "report_kind": row["report_kind"],
        "report_version": row["report_version"],
        "input_fingerprint": row["input_fingerprint"],
        "experiment_id": str(row["experiment_id"]) if row.get("experiment_id") else None,
        "experiment_ids": [str(i) for i in row.get("experiment_ids") or []],
        "queue_entry_id": row.get("queue_entry_id"),
        "symbol": row.get("symbol"),
        "timeframe_minutes": row.get("timeframe_minutes"),
        "status": row["status"],
        "seed": row.get("seed"),
        "simulations": row.get("simulations"),
        "sample_size": row.get("sample_size"),
        "created_at": row["created_at"].isoformat() if hasattr(row.get("created_at"), "isoformat") else row.get("created_at"),
        "report": row.get("report") or {},
    }


class PostgresResearchRobustnessRepository:
    """``research_robustness_reports`` (migration 104). Production runs
    PostgreSQL only; there is no Supabase variant of this table."""

    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for research robustness reports")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def insert_report(self, *, row: dict[str, Any]) -> dict[str, Any] | None:
        """Store one report; None when this input was already reported."""
        columns = (
            "report_kind", "report_version", "input_fingerprint", "experiment_id", "experiment_ids",
            "queue_entry_id", "symbol", "timeframe_minutes", "status", "seed", "simulations",
            "sample_size", "report",
        )
        values = [Jsonb(row[c]) if c == "report" else row.get(c) for c in columns]
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    insert into public.research_robustness_reports ({', '.join(columns)})
                    values ({', '.join(['%s'] * len(columns))})
                    on conflict (report_kind, report_version, input_fingerprint) do nothing
                    returning id, created_at
                    """,
                    values,
                )
                saved = await cur.fetchone()
                return dict(saved) if saved else None

    async def analysed_experiment_ids(self) -> set[str]:
        """Experiments with both per-experiment reports of the current
        versions."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select experiment_id::text as experiment_id
                      from public.research_robustness_reports
                     where (report_kind, report_version) in ((%s, %s), (%s, %s))
                     group by experiment_id
                    having count(distinct report_kind) = 2
                    """,
                    ("volatility_profile", REPORT_VERSIONS["volatility_profile"],
                     "monte_carlo_stress", REPORT_VERSIONS["monte_carlo_stress"]),
                )
                return {r["experiment_id"] for r in await cur.fetchall()}

    async def latest_reports(self, *, experiment_ids: list[str]) -> list[dict[str, Any]]:
        """The newest report of each kind per experiment (current versions),
        including joint reports that cover one of the experiments."""
        ids = [str(UUID(str(i))) for i in experiment_ids if i]
        if not ids:
            return []
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select distinct on (report_kind, experiment_ids) *
                      from public.research_robustness_reports
                     where experiment_ids && %s::uuid[]
                       and (report_kind, report_version) in ((%s, %s), (%s, %s), (%s, %s))
                     order by report_kind, experiment_ids, created_at desc, id desc
                    """,
                    (ids,
                     "volatility_profile", REPORT_VERSIONS["volatility_profile"],
                     "monte_carlo_stress", REPORT_VERSIONS["monte_carlo_stress"],
                     "joint_stress", REPORT_VERSIONS["joint_stress"]),
                )
                return [dict(r) for r in await cur.fetchall()]


__all__ = [
    "PER_EXPERIMENT_KINDS",
    "PostgresResearchRobustnessRepository",
    "REPORT_VERSIONS",
    "ResearchRobustnessError",
    "analyze_entry_experiments",
    "analyze_experiment",
    "evidence_partition",
    "experiment_timeframe",
    "pending_entries",
    "record_pending_reports",
    "report_row",
    "report_view",
]
