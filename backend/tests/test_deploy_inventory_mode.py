"""Static contract for `tradingcenter-deploy inventory` (no VPS needed).

The inventory mode must stay strictly read-only: it shares verify's
preconditions and then only reads systemd, the release directory names, the
state files, PostgreSQL (read-only transaction), public OKX and Kraken
endpoints and paper_usdc_fx.py in the checkout.
"""

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]
ENTRY = ROOT / "deploy" / "tradingcenter-deploy"
WORKFLOW = ROOT / ".github" / "workflows" / "deploy-vps.yml"
INVENTORY_MARKER = "# ---------------------------------------------------------------- inventory (read-only)"
DEPLOY_MARKER = "# ---------------------------------------------------------------- deploy-api / migrate"
SECRET_MARKERS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSPHRASE", "URL", "DSN")


def _entry() -> str:
    return ENTRY.read_text(encoding="utf-8")


def _inventory_block() -> str:
    entry = _entry()
    assert entry.count(INVENTORY_MARKER) == 1
    block = entry.split(INVENTORY_MARKER, 1)[1].split(DEPLOY_MARKER, 1)[0]
    assert 'if [[ "$MODE" == inventory ]]; then' in block
    return block


def _heredoc(name: str) -> str:
    block = _inventory_block()
    start = f"{name}() {{\n  cat <<'PY'\n"
    assert block.count(start) == 1
    return block.split(start, 1)[1].split("\nPY\n}", 1)[0]


def _bash_code() -> str:
    """The inventory block without the embedded Python and without comments."""
    block = _inventory_block()
    for name in ("inventory_python", "inventory_scrub_python"):
        block = block.replace(_heredoc(name), "")
    return "\n".join(
        line for line in block.splitlines() if not line.lstrip().startswith("#")
    )


def _allow_list() -> list[str]:
    python = _heredoc("inventory_python")
    body = python.split("FLAG_ALLOW_LIST = (", 1)[1].split(")\n", 1)[0]
    return re.findall(r'"([A-Z0-9_]+)"', body)


def test_entrypoint_parses_with_bash() -> None:
    subprocess.run(["bash", "-n", str(ENTRY)], check=True, capture_output=True, text=True)


def test_inventory_is_a_mode_without_migration_and_shares_verify_preconditions() -> None:
    entry = _entry()
    assert "verify|inventory|deploy-api) [[ -z \"$MIGRATION\" ]]" in entry
    # The block sits after verify's preconditions and before any pull.
    preconditions = entry.split(INVENTORY_MARKER, 1)[0]
    assert "App checkout is not on main" in preconditions
    assert "App checkout has local changes" in preconditions
    assert "GitHub main SHA mismatch" in preconditions
    assert "pull --ff-only" not in preconditions
    assert entry.index(INVENTORY_MARKER) < entry.index("git_as_user pull --ff-only")
    block = _inventory_block()
    # The block always leaves before the deploy-api / migrate section.
    assert block.rstrip().endswith("exit 0\nfi")
    assert "INVENTORY_OK $SHA" in block and "INVENTORY_BEGIN $SHA" in block


def test_inventory_bash_contains_no_mutating_command() -> None:
    code = _bash_code()
    forbidden = [
        r"\bgit(_as_user)?\b[^\n;|)&]*\b(pull|merge|reset|checkout|switch|stash|clean|worktree|commit|push|rebase|fetch)\b",
        r"\bsystemctl\s+(start|stop|restart|reload|try-restart|reload-or-restart|daemon-reload|enable|disable|mask|unmask|kill|set-property|edit|link|revert|reset-failed)\b",
        r"\binstall\s+-",
        r"\bapply-postgres-migrations",
        r"\bapi_release_switch",
        r"\bbootstrap-vps",
        r"\bpip\b",
        r"\bvenv\b",
        r"\b(mkdir|rm|rmdir|mv|cp|ln|touch|chmod|chown|tee|truncate|dd|sed\s+-i)\s",
        r"\bpsql\b",  # psql is only called from the Python section, read-only
        r">>?\s*\"?(/etc|/opt|/var/lib|/usr|\$STATE|\$APP|\$RELEASES|\$ENV_FILE)",
    ]
    for pattern in forbidden:
        match = re.search(pattern, code)
        assert match is None, f"mutating command in inventory: {match.group(0)!r}"


def test_inventory_python_is_read_only() -> None:
    python = _heredoc("inventory_python")
    scrub = _heredoc("inventory_scrub_python")
    for code in (python, scrub):
        # Files are only opened for reading.
        for mode in re.findall(r"open\([^)]*?,\s*\"([a-z+]+)\"", code):
            assert mode in ("rb",), mode
        assert not re.search(r"open\([^)]*['\"][wax+]", code)
        for word in ("os.remove", "os.unlink", "shutil", "os.rename", "os.replace",
                     "os.makedirs", "os.mkdir", "os.chmod", "systemctl",
                     "--apply", "method=\"POST\"", "method=\"PUT\"", "method=\"DELETE\""):
            assert word not in code, word
    # Every psql call runs in a read-only transaction with a timeout.
    assert python.count('["psql"') == 1
    assert "-c default_transaction_read_only=on" in python
    assert "-c statement_timeout=" in python
    assert '"set transaction read only; " + sql' in python
    assert "ON_ERROR_STOP=1" in python
    # SQL is reads only.
    sql_words = re.findall(
        r"\b(insert\s+into|update\s+public|delete\s+from|drop\s+|alter\s+table|create\s+table|truncate\s|grant\s|vacuum)",
        python,
        flags=re.IGNORECASE,
    )
    assert sql_words == []
    # OKX: public GET only, no credentials, 10 s timeout, repo user agent.
    assert 'method="GET"' in python
    assert "timeout=10" in python
    assert "/api/v5/public/instruments?instType=SPOT" in python
    assert "/api/v5/market/ticker?instId=USDC-USD" in python
    assert "OK-ACCESS" not in python
    assert "TradingCenter-ConnectivityCheck/1.0" in python
    assert 'OKX_DEFAULT = "https://eea.okx.com"' in python


def test_inventory_python_runs_as_deploy_user_in_isolated_mode() -> None:
    code = _bash_code()
    assert 'as_user python3 -I -c "$(inventory_python)"' in code
    # The whole report passes through the root-side scrub.
    assert 'inventory_report 2>&1 | python3 -I -c "$(inventory_scrub_python)" "$ENV_FILE"' in code


def test_flag_allow_list_is_explicit_and_never_secret() -> None:
    allow = _allow_list()
    required = {
        "EXECUTION_MODE", "LIVE_TRADING_ENABLED", "EXCHANGE_PROVIDER",
        "MARKET_DATA_PROVIDER", "MARKET_DATA_SYMBOLS", "OKX_PAPER_CUTOVER_ENABLED",
        "OKX_VENUE_OBSERVER_ENABLED", "OKX_VENUE_OBSERVER_INSTRUMENTS",
        "REALTIME_EXECUTION_ENABLED", "PAPER_FEE_BPS", "PAPER_SLIPPAGE_BPS",
        "OKX_FUTURES_MARKET_DATA_ENABLED", "OKX_FUTURES_ACCOUNT_READ_ENABLED",
        "OKX_FUTURES_FUNDING_MODEL", "OKX_FUTURES_VERIFIED_SETTLE_CURRENCIES",
        "PAPER_FUTURES_EXECUTION_ENABLED", "PAPER_FUTURES_WORKER_ENABLED",
        "AGENT1_AUTONOMOUS_TRADER_ENABLED",
        "AGENT1_AUTONOMOUS_LEARNING_ENABLED", "AGENT1_AUTONOMOUS_VALIDATION_ENABLED",
        "RESEARCH_ISOLATED_RUNNER_ENABLED", "PAPER_SHADOW_ENABLED",
        "PAPER_PROMOTION_GATE_ENABLED", "PAPER_CHAMPION_ACTIVATION_ENABLED",
        "PAPER_VENUE_SHADOW_ENABLED", "DATABASE_BACKEND",
        # Learning, evolution, advisor, Strategy Lab and runtime flags
        # (docs/self-improving-system-plan.md, S0).
        "LEARNING_ENABLED", "LEARNING_AUTO_PAPER_ANALYSIS_ENABLED",
        "LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED",
        "RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED",
        "RESEARCH_AUTO_CHALLENGER_ENABLED", "ADVISOR_AUTO_HYPOTHESIS_ENABLED",
        "STRATEGY_LAB_DISCOVERY_ENABLED", "STRATEGY_LAB_AUTOPILOT_ENABLED",
        "PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED",
        "PAPER_RESEARCH_PARTIAL_EXIT_ENABLED",
        "PAPER_AUTOMATIC_ROLLBACK_ENABLED", "PAPER_CHAMPION_HEALTH_HALT_ENABLED",
        "PAPER_CHAMPION_EXECUTION_ENABLED", "LIFECYCLE_GATED_REPRODUCTION_ENABLED",
        "PAPER_STRATEGY_VERSION_REQUIRED", "FEE_MODEL", "PAPER_RISK_CLASSES_ENABLED",
        "AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED", "PAPER_AUTONOMOUS_REPLACEMENT_ENABLED",
    }
    assert required <= set(allow)
    assert len(allow) == len(set(allow))
    for key in allow:
        assert not any(marker in key for marker in SECRET_MARKERS), key
    python = _heredoc("inventory_python")
    # Only the allow-list is printed; a secret-looking key is refused anyway.
    assert "for key in FLAG_ALLOW_LIST:" in python
    assert 'print(f"flag.{key}=REDACTED_BY_POLICY")' in python
    for marker in SECRET_MARKERS:
        assert f'"{marker}"' in python.split("SECRET_MARKERS = (", 1)[1].split(")", 1)[0]
    assert "for key, value in entries" not in python
    assert "print(entries" not in python


def _run_scrub(tmp_path: Path, env_text: str, report: str) -> str:
    env_file = tmp_path / "env"
    env_file.write_text(env_text, encoding="utf-8")
    result = subprocess.run(
        ["python3", "-I", "-c", _heredoc("inventory_scrub_python"), str(env_file)],
        input=report, capture_output=True, text=True, check=True,
    )
    return result.stdout


def test_scrub_removes_database_url_password_and_secret_values(tmp_path: Path) -> None:
    env_text = (
        "DATABASE_URL=postgresql://tc:p%40ss-W0rd-xyz@db.internal:5432/tradingcenter\n"
        'OKX_READONLY_API_SECRET="okx-secret-value-123"\n'
        "export TELEGRAM_BOT_TOKEN=bot-token-987654\n"
        "EXECUTION_MODE=paper\n"
    )
    report = (
        "db error for postgresql://tc:p%40ss-W0rd-xyz@db.internal:5432/tradingcenter\n"
        "decoded p@ss-W0rd-xyz and raw p%40ss-W0rd-xyz\n"
        "leak okx-secret-value-123 bot-token-987654\n"
        "other postgres://someone:else@host/db\n"
        "flag.EXECUTION_MODE=paper\n"
    )
    out = _run_scrub(tmp_path, env_text, report)
    for secret in ("p%40ss-W0rd-xyz", "p@ss-W0rd-xyz", "okx-secret-value-123",
                   "bot-token-987654", "postgresql://", "postgres://", "someone:else"):
        assert secret not in out, secret
    assert "flag.EXECUTION_MODE=paper" in out


def test_scrub_still_masks_connection_strings_without_env(tmp_path: Path) -> None:
    result = subprocess.run(
        ["python3", "-I", "-c", _heredoc("inventory_scrub_python"),
         str(tmp_path / "missing-env")],
        input="x postgresql://u:pw@h/db y\n", capture_output=True, text=True, check=True,
    )
    assert "pw@h" not in result.stdout and "[REDACTED_DSN]" in result.stdout


def test_inventory_python_without_env_or_database_reports_blocked(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "HOME")}
    # Unroutable proxy keeps the OKX section offline and fast in CI.
    env.update(HTTPS_PROXY="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")
    result = subprocess.run(
        ["python3", "-I", "-c", _heredoc("inventory_python"),
         str(tmp_path / "manifest.txt"), str(tmp_path / "missing.env"), str(tmp_path)],
        capture_output=True, text=True, timeout=60, env=env,
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "== SECTION flags" in out and "== SECTION database" in out
    assert "BLOCKED: environment file unreadable by the deploy user" in out
    assert "BLOCKED: database not readable" in out
    assert "== SECTION okx_fx" in out
    assert "BLOCKED: OKX instruments unavailable" in out


def test_inventory_python_prints_only_allow_listed_flags(tmp_path: Path) -> None:
    env_file = tmp_path / "env"
    env_file.write_text(
        "EXECUTION_MODE=paper\n"
        "LIVE_TRADING_ENABLED=false\n"
        "OKX_READONLY_API_KEY=abcdef-key\n"
        "SOME_UNLISTED_FLAG=visible?\n"
        "DATABASE_URL=not-a-postgres-url-secret\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "HOME")}
    env.update(HTTPS_PROXY="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")
    result = subprocess.run(
        ["python3", "-I", "-c", _heredoc("inventory_python"),
         str(tmp_path / "manifest.txt"), str(env_file), str(tmp_path)],
        capture_output=True, text=True, timeout=60, env=env,
    )
    out = result.stdout
    assert "flag.EXECUTION_MODE=paper" in out
    assert "flag.LIVE_TRADING_ENABLED=false" in out
    assert "flag.PAPER_FUTURES_EXECUTION_ENABLED=UNSET" in out
    assert "abcdef-key" not in out
    assert "SOME_UNLISTED_FLAG" not in out and "visible?" not in out
    assert "not-a-postgres-url-secret" not in out
    assert "BLOCKED: database not readable (DATABASE_URL is not a postgres URL)" in out


def test_inventory_units_come_from_the_checkout_systemd_directory() -> None:
    code = _bash_code()
    assert 'for f in "$APP"/deploy/systemd/tradingcenter-*; do' in code
    assert "90-tradingcenter-release.conf" in code
    assert 'release="UNPINNED(app-checkout)"' in code
    assert 'readlink "/proc/$pid/cwd"' in code
    for prop in ("ActiveState", "SubState", "MainPID", "WorkingDirectory",
                 "ExecStart", "DropInPaths"):
        assert f"-p {prop} --value" in code, prop


def test_workflow_offers_inventory_without_migration_input() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert "          - inventory" in workflow
    # The same call as verify: mode and SHA only; a migration is refused.
    assert '"sudo -n /usr/local/sbin/tradingcenter-deploy \'$DEPLOY_MODE\' \'$EXPECTED_SHA\'$EXTRA"' in workflow
    assert 'if [[ "$DEPLOY_MODE" == migrate ]]; then' in workflow
    assert "migration is only used with mode=migrate" in workflow
    # Guards unchanged.
    assert "group: tradingcenter-manual-vps" in workflow
    assert "environment: vps-paper" in workflow
    assert "if: github.ref == 'refs/heads/main'" in workflow
    assert "permissions:\n  contents: read" in workflow


def test_manual_deploy_doc_describes_inventory_and_owner_steps() -> None:
    doc = (ROOT / "docs" / "manual-vps-deploy.md").read_text(encoding="utf-8")
    assert "`inventory`" in doc
    assert "/usr/local/sbin/tradingcenter-deploy inventory [0-9a-f]*" in doc
    assert "visudo -cf" in doc
    assert "okx-vps-readonly-inventory" in doc


# ------------------------------------------------- api-verified vs running API


def test_inventory_flags_api_verified_against_the_running_api_release() -> None:
    code = _bash_code()
    # Captured from the api unit's own line (drop-in release, pin, cwd).
    assert 'if [[ "$unit" == tradingcenter-api.service ]]; then' in code
    assert 'INV_API_RELEASE="$release" INV_API_PINNED="$pinned" INV_API_CWD_MATCH="$cwd_match"' in code
    assert 'INV_API_RELEASE="" INV_API_PINNED="" INV_API_CWD_MATCH=""' in code
    assert 'verified="$(cat "$STATE/api-verified" 2>/dev/null || true)"' in code
    assert 'echo "state.api_running_release=$(inv_val "$INV_API_RELEASE")"' in code
    # yes only for a full SHA equal to the pinned release the process runs from.
    assert ('[[ "$verified" =~ ^[0-9a-f]{40}$ && "$verified" == "$INV_API_RELEASE" '
            '&& "$INV_API_PINNED" == yes && "$INV_API_CWD_MATCH" == yes ]]') in code
    assert 'echo "state.api_verified_matches_running=yes"' in code
    assert 'echo "state.api_verified_matches_running=NO"' in code


def _run_bash_api_check(tmp_path: Path, verified: str | None, release: str,
                        pinned: str = "yes", cwd_match: str = "yes") -> str:
    """Run the comparison lines of the inventory block in isolation."""
    code = _bash_code()
    start = code.index("  local verified\n")
    end = code.index('echo "state.api_verified_matches_running=NO"')
    snippet = code[start:end] + 'echo "state.api_verified_matches_running=NO"\n  fi\n'
    if verified is not None:
        (tmp_path / "api-verified").write_text(verified + "\n", encoding="utf-8")
    script = (
        "set -euo pipefail\n"
        'inv_val() { local v="${1:-}"; printf "%s" "${v:-none}"; }\n'
        f'STATE="{tmp_path}"\n'
        f'INV_API_RELEASE="{release}" INV_API_PINNED="{pinned}" INV_API_CWD_MATCH="{cwd_match}"\n'
        "f() {\n" + snippet + "}\nf\n"
    )
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                          check=True).stdout


def test_api_verified_check_reports_mismatch_and_match(tmp_path: Path) -> None:
    running, verified = "b" * 40, "d" * 40
    out = _run_bash_api_check(tmp_path, verified, running)
    assert f"state.api_running_release={running}" in out
    assert "state.api_verified_matches_running=NO" in out
    out = _run_bash_api_check(tmp_path, running, running)
    assert "state.api_verified_matches_running=yes" in out
    assert "=NO" not in out
    for kwargs in ({"pinned": "no"}, {"cwd_match": "NO"}):
        out = _run_bash_api_check(tmp_path, running, running, **kwargs)
        assert "state.api_verified_matches_running=NO" in out
    (tmp_path / "api-verified").unlink()
    out = _run_bash_api_check(tmp_path, None, "UNPINNED(app-checkout)")
    assert "state.api_verified_matches_running=NO" in out


# ------------------------------------------------- Kraken public USDC/USD


def test_kraken_fx_is_public_get_only_and_reads_guards_from_app_head() -> None:
    python = _heredoc("inventory_python")
    assert 'section("kraken_fx")' in python
    assert 'KRAKEN_BASE = "https://api.kraken.com/0"' in python
    assert 'kraken_get("/public/AssetPairs?pair=USDCUSD")' in python
    assert 'kraken_get("/public/Ticker?pair=USDCUSD")' in python
    assert python.count("timeout=10") >= 2
    for word in ("API-Key", "API-Sign", "/private/", "nonce"):
        assert word not in python, word
    # The guard constants are not duplicated: they come from the checkout file.
    assert '"app", "services", "market_data", "paper_usdc_fx.py"' in python
    for literal in ('"0.985"', '"1.015"', 'Decimal("30")', 'Decimal("1000")'):
        assert literal not in python, literal


def _inventory_offline(tmp_path: Path, migrations_dir: Path) -> str:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "HOME")}
    env.update(HTTPS_PROXY="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")
    result = subprocess.run(
        ["python3", "-I", "-c", _heredoc("inventory_python"),
         str(tmp_path / "manifest.txt"), str(tmp_path / "missing.env"), str(migrations_dir)],
        capture_output=True, text=True, timeout=60, env=env, check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_kraken_guards_match_paper_usdc_fx(tmp_path: Path) -> None:
    from app.services.market_data import paper_usdc_fx as fx

    out = _inventory_offline(tmp_path, ROOT / "backend" / "postgres" / "migrations")
    assert "== SECTION kraken_fx" in out
    assert (
        "kraken.guards.source=app_head "
        f"min_usdc_usd={fx.MIN_USDC_USD} max_usdc_usd={fx.MAX_USDC_USD} "
        f"max_spread_bps={fx.MAX_SPREAD_BPS} min_24h_volume={fx.MIN_24H_BASE_VOLUME}"
    ) in out
    assert "BLOCKED: Kraken AssetPairs unavailable" in out
    assert "kraken.usdcusd.listed" not in out


def test_kraken_guards_unreadable_is_blocked_not_guessed(tmp_path: Path) -> None:
    out = _inventory_offline(tmp_path, tmp_path)
    assert "BLOCKED: paper_usdc_fx guard constants unreadable at the app checkout" in out
    assert "kraken.guards.source" not in out


def _kraken_assess():
    from decimal import Decimal, InvalidOperation

    python = _heredoc("inventory_python")
    source = python.split("def kraken_assess", 1)[1].split("\n\n\ndef ", 1)[0]
    namespace = {"Decimal": Decimal, "InvalidOperation": InvalidOperation}
    exec("def kraken_assess" + source, namespace)  # noqa: S102 - repo-owned source
    return namespace["kraken_assess"]


def _guards():
    from app.services.market_data import paper_usdc_fx as fx

    return {"MIN_USDC_USD": fx.MIN_USDC_USD, "MAX_USDC_USD": fx.MAX_USDC_USD,
            "MAX_SPREAD_BPS": fx.MAX_SPREAD_BPS, "MIN_24H_BASE_VOLUME": fx.MIN_24H_BASE_VOLUME}


def _ticker(bid: str, ask: str, volume: str) -> dict:
    return {"a": [ask, "1", "1.0"], "b": [bid, "1", "1.0"], "c": [bid, "5"],
            "v": ["10", volume]}


def test_kraken_assess_agrees_with_paper_usdc_fx_parser() -> None:
    from app.services.market_data import paper_usdc_fx as fx

    assess = _kraken_assess()
    cases = [
        ("0.9998", "0.9999", "2500000", "yes"),   # tight, liquid, on peg
        ("0.9990", "1.0040", "2500000", "NO"),    # spread ~50 bps
        ("0.9800", "0.9801", "2500000", "NO"),    # depeg below the band
        ("0.9998", "0.9999", "999", "NO"),        # too little volume
    ]
    for bid, ask, volume, verdict in cases:
        facts = assess(_ticker(bid, ask, volume), _guards())
        assert facts["passes_guards"] == verdict, (bid, ask, volume, facts)
        payload = {"error": [], "result": {"USDCUSD": _ticker(bid, ask, volume)}}
        try:
            fx.parse_kraken_usdcusd_ticker(payload)
            accepted = "yes"
        except fx.QuoteConversionError:
            accepted = "NO"
        assert accepted == verdict, (bid, ask, volume)
    facts = assess(_ticker("0.9998", "1.0002", "5000"), _guards())
    assert str(facts["spread_bps"]) == "4.00"
    assert assess(_ticker("0.9998", "0.9999", "5000"), None)["passes_guards"] == "UNKNOWN"
    assert assess({"a": []}, _guards()) == {"error": "incomplete ticker"}


def test_inventory_reports_promotion_state_read_only() -> None:
    """The promotion section answers "has the Promotion Gate decided
    anything, and what is activated" from the existing tables only."""
    python = _heredoc("inventory_python")
    assert 'section("promotion")' in python
    for table in (
        "challengers", "challenger_events", "paper_shadow_runs",
        "paper_shadow_results", "promotion_gate_decisions", "champion_history",
        "paper_strategy_activations", "paper_strategy_activation_events",
    ):
        assert f"to_regclass('public.{table}') is not null" in python, table
        assert f"from public.{table}" in python, table
    for line in (
        "champion_history.rows=", "challengers.rows=", "CHALLENGER id=",
        "paper_shadow.runs=", "promotion_gate.decisions=",
        "promotion_gate.promoted=", "ACTIVATION id=",
    ):
        assert line in python, line
    # Every query is bounded (no unbounded dumps of evidence tables).
    promotion = python.split('section("promotion")', 1)[1].split('section("okx_fx")', 1)[0]
    assert promotion.count("limit ") >= 8
    assert "metrics_snapshot" not in promotion and "config_snapshot" not in promotion


def test_inventory_reports_the_okx_candle_archive_read_only() -> None:
    """S0b: how far the stored OKX history reaches and how many candles are
    missing, per instrument, kind and interval; nothing is filled."""
    python = _heredoc("inventory_python")
    assert 'section("okx_archive")' in python
    archive = python.split('section("okx_archive")', 1)[1].split('section("okx_fx")', 1)[0]
    for table in ("venue_historical_candles", "venue_funding_history"):
        assert f"to_regclass('public.{table}') is not null" in python, table
        assert f"from public.{table}" in archive, table
    for line in ("okx_archive.candle_groups=", "OKX_CANDLES symbol=", "missing=", "OKX_FUNDING symbol="):
        assert line in archive, line
    assert archive.count("limit ") >= 2
