"""Compare Macro answers from Claude Sonnet 5 and DeepSeek Flash on real inputs.

Reads the newest completed Intelligence runs that produced a fresh Macro
answer, rebuilds the exact Macro prompt from the persisted News and Quant
outputs plus the stored FRED context, sends it to both models with the
production request builders, and reports label agreement, latency and
estimated cost. Nothing is written to intelligence_runs/outputs and no
agent, Risk Guard or PAPER state is touched. Spend is recorded in
``ai_usage`` with purpose ``macro_model_comparison`` so the budget guard
sees it.

Default is a dry run that only counts inputs. Pass ``--apply`` to call the
providers (two calls per run, bounded by ``--runs``, max 50).

    cd /opt/tradingcenter/app/backend
    set -a; source /etc/tradingcenter/.env; set +a
    .venv/bin/python scripts/compare_macro_models.py --runs 20            # dry run
    .venv/bin/python scripts/compare_macro_models.py --runs 20 --apply    # calls both
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from app.ai.catalog import ModelSpec, get_model_spec  # noqa: E402
from app.ai.providers import AIProviderClient, ProviderResult  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.services.intelligence import (  # noqa: E402
    build_macro_prompt,
    parse_json_object,
    validate_macro_output,
    SYSTEM_INSTRUCTION,
)

PURPOSE = "macro_model_comparison"
CLAUDE_SPEC = ModelSpec("macro", "anthropic", "claude-sonnet-5", 1800, "low")
MAX_RUNS = 50

RUNS_SQL = """
with fresh_macro as (
    select o.run_id, o.output, o.created_at
      from public.intelligence_outputs o
     where o.role = 'macro'
       and o.reused_cache = false
       and o.provider in ('anthropic', 'deepseek')
       and coalesce((o.output ->> 'agent_disabled')::boolean, false) = false
     order by o.created_at desc
     limit %s
)
select r.id as run_id, r.completed_at, fm.output as macro_output,
       (select o2.output from public.intelligence_outputs o2
         where o2.run_id = r.id and o2.role = 'news'
         order by o2.created_at desc limit 1) as news_output,
       (select o3.output from public.intelligence_outputs o3
         where o3.run_id = r.id and o3.role = 'quant'
         order by o3.created_at desc limit 1) as quant_output
  from public.intelligence_runs r
  join fresh_macro fm on fm.run_id = r.id
 where r.status = 'completed'
 order by r.completed_at desc
"""

USAGE_SQL = """
insert into public.ai_usage (
    provider, model, input_tokens, output_tokens, cached_tokens,
    cost_usd, purpose, intelligence_run_id
) values (%s, %s, %s, %s, %s, %s, %s, %s)
"""


def _label(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    return str(payload.get("macro_regime") or "").strip().lower() or None


async def _timed(coro) -> tuple[ProviderResult | None, float, str | None]:
    started = time.perf_counter()
    try:
        result = await coro
        return result, time.perf_counter() - started, None
    except Exception as exc:  # report, never raise: the other model still counts
        return None, time.perf_counter() - started, f"{type(exc).__name__}: {exc}"


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--runs", type=int, default=20, help="number of recent runs (max 50)")
    parser.add_argument("--apply", action="store_true", help="actually call both providers")
    parser.add_argument("--out", default="", help="write the full JSON report here")
    args = parser.parse_args()
    runs_wanted = max(1, min(MAX_RUNS, args.runs))

    settings = get_settings()
    if not settings.database_url:
        print("DATABASE_URL is required", file=sys.stderr)
        return 2

    async with await psycopg.AsyncConnection.connect(settings.database_url, row_factory=dict_row) as conn:
        async with conn.cursor() as cur:
            await cur.execute(RUNS_SQL, (runs_wanted,))
            rows = await cur.fetchall()

        inputs: list[dict[str, Any]] = []
        for row in rows:
            macro_output = row["macro_output"] or {}
            fred_context = ((macro_output.get("deterministic_macro_context") or {}).get("fred")) or {}
            news = row["news_output"] or {}
            quant = row["quant_output"] or {}
            if not quant:
                continue
            inputs.append(
                {
                    "run_id": str(row["run_id"]),
                    "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
                    "production_label": _label(macro_output),
                    "production_provider": None,
                    "prompt": build_macro_prompt(news=news, fred_context=fred_context, quant_analysis=quant),
                }
            )

        print(f"inputs={len(inputs)} requested={runs_wanted} mode={'APPLY' if args.apply else 'DRY_RUN'}")
        if not inputs:
            print("No completed runs with a fresh Macro answer and Quant output were found.")
            return 1
        if not args.apply:
            avg_chars = sum(len(i["prompt"]) for i in inputs) / len(inputs)
            print(f"average prompt chars={avg_chars:.0f}; pass --apply to call Claude and DeepSeek on each input")
            return 0

        deepseek_spec = get_model_spec("macro")
        if deepseek_spec.provider != "deepseek":
            print("Catalog macro spec is not DeepSeek; aborting", file=sys.stderr)
            return 2
        client = AIProviderClient(settings)
        report: list[dict[str, Any]] = []

        for index, item in enumerate(inputs, start=1):
            claude, claude_s, claude_err = await _timed(
                client._call_anthropic(CLAUDE_SPEC, SYSTEM_INSTRUCTION, item["prompt"])
            )
            deepseek, deepseek_s, deepseek_err = await _timed(
                client._call_deepseek(deepseek_spec, SYSTEM_INSTRUCTION, item["prompt"])
            )
            entry: dict[str, Any] = {
                "run_id": item["run_id"],
                "completed_at": item["completed_at"],
                "production_label": item["production_label"],
            }
            for name, result, seconds, error in (
                ("claude", claude, claude_s, claude_err),
                ("deepseek", deepseek, deepseek_s, deepseek_err),
            ):
                parsed: dict[str, Any] | None = None
                parse_error: str | None = None
                if result is not None:
                    try:
                        parsed = validate_macro_output(parse_json_object(result.text))
                    except Exception as exc:
                        parse_error = f"{type(exc).__name__}: {exc}"
                    async with conn.cursor() as cur:
                        await cur.execute(
                            USAGE_SQL,
                            (
                                result.provider, result.model, result.input_tokens,
                                result.output_tokens, result.cached_tokens,
                                result.estimated_cost_usd, PURPOSE, None,
                            ),
                        )
                    await conn.commit()
                entry[name] = {
                    "label": _label(parsed),
                    "validation": (parsed or {}).get("macro_output_validation"),
                    "drivers": (parsed or {}).get("drivers"),
                    "latency_s": round(seconds, 2),
                    "input_tokens": result.input_tokens if result else None,
                    "output_tokens": result.output_tokens if result else None,
                    "cost_usd": str(result.estimated_cost_usd) if result else None,
                    "finish_reason": result.finish_reason if result else None,
                    "empty_content": bool(result is not None and not result.text.strip()),
                    "error": error or parse_error,
                }
            entry["agree"] = (
                entry["claude"]["label"] is not None
                and entry["claude"]["label"] == entry["deepseek"]["label"]
            )
            report.append(entry)
            print(
                f"[{index}/{len(inputs)}] claude={entry['claude']['label']} "
                f"({entry['claude']['latency_s']}s) deepseek={entry['deepseek']['label']} "
                f"({entry['deepseek']['latency_s']}s) agree={entry['agree']}",
                flush=True,
            )

    compared = [e for e in report if e["claude"]["label"] and e["deepseek"]["label"]]
    agree = sum(1 for e in compared if e["agree"])
    pct = (100.0 * agree / len(compared)) if compared else 0.0

    def _mean(name: str, key: str) -> float:
        values = [float(e[name][key]) for e in report if e[name][key] is not None]
        return sum(values) / len(values) if values else 0.0

    summary = {
        "inputs": len(report),
        "compared": len(compared),
        "agreement_pct": round(pct, 1),
        "verdict": "SWITCH_OK" if compared and pct >= 90 else "FLAG_FOR_AB_TEST",
        "claude": {
            "mean_latency_s": round(_mean("claude", "latency_s"), 2),
            "mean_cost_usd": round(_mean("claude", "cost_usd"), 5),
            "errors": sum(1 for e in report if e["claude"]["error"]),
        },
        "deepseek": {
            "mean_latency_s": round(_mean("deepseek", "latency_s"), 2),
            "mean_cost_usd": round(_mean("deepseek", "cost_usd"), 5),
            "errors": sum(1 for e in report if e["deepseek"]["error"]),
            "empty_content": sum(1 for e in report if e["deepseek"]["empty_content"]),
            "coerced_outputs": sum(
                1 for e in report
                if (e["deepseek"]["validation"] or {}).get("status") == "coerced"
            ),
        },
        "total_cost_usd": str(
            sum((Decimal(e[n]["cost_usd"]) for e in report for n in ("claude", "deepseek") if e[n]["cost_usd"]), Decimal("0"))
        ),
    }
    print(json.dumps(summary, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "runs": report}, indent=2), encoding="utf-8")
        print(f"report written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
