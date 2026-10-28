"""SMC only as a filter on the strategies we use (owner decision 2026-10-28).

Each variant is an existing strategy with exactly one SMC entry filter; the
base strategies' frozen candidates are unchanged, and the Test-Robot finds a
runner for every new profile.
"""
import importlib.util
from pathlib import Path

import pytest

from app.services.research_validation_checkpoint import LATE_QUANT_FEATURES
from app.services.strategy_lab_spec import SMC_FEATURES

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _module(name):
    spec = importlib.util.spec_from_file_location(f"smc_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MFT = _module("run_multi_factor_trend_candidates")
TREND = _module("run_trend_following_candidates")


def _smc_rules(genome):
    return [r for r in genome["rule_spec"]["entry_rules"] if r["feature"] in SMC_FEATURES]


def test_each_4h_variant_is_the_unchanged_trail_plus_one_smc_filter():
    trail = next(c for c in MFT.build_candidates("multi-factor-trend-candidates-v3") if c["label"] == "TRAIL")
    variants = MFT.build_candidates("multi-factor-trend-candidates-v6")
    assert [c["lineage"] for c in variants] == [
        "multi-factor-trend-a-4h-trail-smc-discount",
        "multi-factor-trend-a-4h-trail-smc-orderblock",
    ]
    for variant in variants:
        genome = variant["genome"]
        (smc,) = _smc_rules(genome)
        base_rules = [r for r in genome["rule_spec"]["entry_rules"] if r is not smc]
        assert base_rules == trail["genome"]["rule_spec"]["entry_rules"]
        rest = {k: v for k, v in genome.items() if k not in {"lineage", "rule_spec"}}
        assert rest == {k: v for k, v in trail["genome"].items() if k not in {"lineage", "rule_spec"}}
        assert variant["evidence"]["provenance"]["smc_role"] == "filter_only"
        assert smc["feature"] in LATE_QUANT_FEATURES  # stale checkpoints are recomputed


def test_the_trend_variant_is_v3_plus_one_smc_filter_and_v3_is_unchanged():
    (v3,) = TREND.build_candidates("trend-following-candidates-v3")
    (v5,) = TREND.build_candidates("trend-following-candidates-v5")
    assert str(v3["id"]) == "60e369dc-b5e4-50b9-8f5f-a6a64cffec32"
    assert v5["lineage"] == v5["genome"]["lineage"] == "trend-following-1d-smc-discount"
    (smc,) = _smc_rules(v5["genome"])
    assert smc == {"timeframe_minutes": 1440, "feature": "in_premium", "operator": "eq", "value": False}
    rules = v5["genome"]["rule_spec"]
    assert [r for r in rules["entry_rules"] if r is not smc] == v3["genome"]["rule_spec"]["entry_rules"]
    assert rules["exit_rules"] == v3["genome"]["rule_spec"]["exit_rules"]


@pytest.mark.parametrize("profile", [
    "multi-factor-trend-a-4h-trail-smc-discount",
    "multi-factor-trend-a-4h-trail-smc-orderblock",
    "trend-following-smc-discount",
])
def test_every_smc_profile_resolves_to_one_runner_and_queues_development_blocks(tmp_path, profile):
    from app.services.research_hub_queue import add_profile_tests
    from app.services.research_queue import Queue
    from app.services.research_test_profiles import get_profile

    _runner = _module("run_research_orchestrator").resolve_runner
    meta = get_profile(profile)
    runner = _runner(meta["strategy_family"], meta["spec_version"])
    assert runner["spec"] == meta["spec_version"] and runner["candidate_id"]
    # The signal timeframe stays the base strategy's (the filter is appended).
    assert runner["signal_interval_minutes"] == meta["timeframe_minutes"]
    queue = Queue(tmp_path / "queue.json")
    added = add_profile_tests(queue, profile=profile, added_by="test")
    assert added["skipped"] == []
    entries = queue.load()["entries"]
    assert len(entries) == 8 and {e["symbols"][0] for e in entries} == {"BTC/USD", "ETH/USD"}


@pytest.mark.parametrize(("rerun", "smc"), [
    ("multi-factor-trend-a-4h-trail-okx-fees", "multi-factor-trend-a-4h-trail-smc-discount"),
    ("trend-following-okx-fees", "trend-following-smc-discount"),
])
def test_each_smc_base_reruns_on_the_same_blocks_and_symbols(tmp_path, rerun, smc):
    """Owner's request 2026-10-28: the bases again under the current fee
    model and on BTC too, so each SMC variant has its base on the same
    development blocks."""
    from app.services.research_hub_queue import add_profile_tests
    from app.services.research_queue import Queue
    from app.services.research_test_profiles import get_profile

    meta, variant = get_profile(rerun), get_profile(smc)
    base = get_profile(meta["rerun_of"])
    assert (meta["strategy_family"], meta["spec_version"]) == (base["strategy_family"], base["spec_version"])
    for key in ("timeframe_minutes", "symbols", "development_only"):
        assert meta[key] == variant[key], key
    queue = Queue(tmp_path / "queue.json")
    add_profile_tests(queue, profile=smc, added_by="test")
    added = add_profile_tests(queue, profile=rerun, added_by="test")
    assert added["skipped"] == []
    entries = [e for e in queue.load()["entries"] if e["profile"] == rerun]

    def blocks(profile):
        return {
            (e["symbols"][0], e["block"], e["test_period"]["start"], e["test_period"]["end"])
            for e in queue.load()["entries"] if e["profile"] == profile
        }

    assert len(entries) == 8 and blocks(rerun) == blocks(smc)
    assert all(e["spec_version"] == meta["spec_version"] for e in entries)


@pytest.mark.parametrize("script", [
    "run_multi_factor_trend_candidates",
    "run_trend_following_candidates",
])
def test_every_runner_accepts_each_of_its_frozen_specs_on_the_command_line(script, monkeypatch):
    """The Test-Robot calls the runner with --spec <short>; a spec missing
    from argparse failed the 4h SMC blocks on 2026-10-28."""
    import sys

    module = _module(script)
    shorts = sorted({name.rsplit("-", 1)[-1] for name in module.SPEC_VERSIONS})
    for short in shorts:
        monkeypatch.setattr(sys, "argv", [script, "plan", "--spec", short])
        parsed = {}

        async def fake_command(args, candidates, parsed=parsed):
            parsed["spec"] = args.spec
            return {}

        monkeypatch.setitem(module.COMMANDS, "plan", fake_command)
        try:
            module.main()
        except SystemExit as exc:  # argparse refusal
            raise AssertionError(f"{script} refuses --spec {short}") from exc
        assert parsed.get("spec") == short


def test_every_script_ends_with_its_main_block():
    """Code after ``if __name__ == "__main__": main()`` is not defined when
    the script runs as a script, though an import sees it: the 4h SMC filters
    sat there and every v6 block failed with NameError on 2026-10-28."""
    import ast

    late = {}
    for path in sorted(SCRIPTS.glob("*.py")):
        body = ast.parse(path.read_text(encoding="utf-8")).body
        mains = [
            index for index, node in enumerate(body)
            if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test)
        ]
        if mains and mains[-1] != len(body) - 1:
            late[path.name] = [type(node).__name__ for node in body[mains[-1] + 1:]]
    assert late == {}
