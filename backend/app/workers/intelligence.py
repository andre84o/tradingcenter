import asyncio
import time

from app.config import get_settings
from app.services.intelligence import run_intelligence_cycle


async def run_once() -> None:
    settings = get_settings()
    result = await run_intelligence_cycle(settings=settings)

    decision_engine = result["final_decisions"].get(
        "decision_engine",
        "legacy_ai_chief_v1",
    )
    openai_role = (
        "synthesis_only"
        if decision_engine == "python_agent_strategy_v2"
        else "legacy_chief"
    )

    gate = result["final_decisions"].get("analysis_gate") or {}
    print(
        "[intelligence] completed "
        f"run_id={result['run_id']} "
        f"decision_engine={decision_engine} "
        f"openai_role={openai_role} "
        f"disagreements={gate.get('deepseek_macro_disagreements', [])} "
        f"critic_called={gate.get('critic_called', False)} "
        f"openai_called={gate.get('openai_synthesis_called', False)} "
        f"kill_switches={gate.get('kill_switches', {})} "
        f"estimated_ai_cost_usd={result['estimated_ai_cost_usd']}",
        flush=True,
    )


async def run_forever() -> None:
    settings = get_settings()

    print(
        "[intelligence] started "
        f"symbols={','.join(settings.market_data_symbol_list)} "
        f"poll_seconds={settings.intelligence_poll_seconds} "
        f"quant_enabled={settings.deepseek_quant_enabled} "
        f"macro_enabled={settings.claude_macro_enabled} "
        f"critic_enabled={settings.claude_critic_enabled} "
        f"synthesis_enabled={settings.openai_synthesis_enabled}",
        flush=True,
    )

    while True:
        started = time.monotonic()
        failed = False

        try:
            await run_once()
        except Exception as exc:
            failed = True
            print(
                "[intelligence] cycle failed "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

        elapsed = time.monotonic() - started
        if failed:
            # Provider/JSON failures must not turn the 15-minute intelligence
            # cadence into a costly one-minute retry loop.
            delay = max(60.0, float(settings.intelligence_poll_seconds))
        else:
            delay = max(1.0, settings.intelligence_poll_seconds - elapsed)
        await asyncio.sleep(delay)


if __name__ == "__main__":
    asyncio.run(run_forever())
