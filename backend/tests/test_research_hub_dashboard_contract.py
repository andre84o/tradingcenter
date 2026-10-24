"""Research Hub dashboard view: wiring contract and the node model tests.

The repository has no React test runner; like the other dashboard contract
tests this reads the component source, and it runs the dependency-free
`node --test` suite for the job/form/approve logic in research-hub-model.ts.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_research_hub_is_its_own_dashboard_section():
    dashboard = _read("app/dashboard/sage-dashboard.tsx")
    hub = _read("app/dashboard/research-hub.tsx")
    assert '{ id: "sg-research-hub", key: "researchHub" }' in dashboard
    assert "<ResearchHub apiUrl={apiUrl}" in dashboard
    assert 'id="sg-research-hub"' in hub
    # Not part of Strategy Lab and not the Strategy Advisor.
    assert "sg-research-hub" not in _read("app/dashboard/sage-live-tiles.tsx")
    assert "advisor" not in hub.lower()


def test_form_has_only_strategy_and_symbol_and_backend_owns_the_rules():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    form = hub.split("<form", 1)[1].split("</form>", 1)[0]
    # Strategi is a centered popup picker, Symbol a dropdown.
    # Strategi is a centered popup picker; there is no symbol choice: the
    # backend tests BTC/USD and ETH/USD together (add_profile_tests).
    assert form.count("<StrategyPicker") == 1 and "<Select" not in form
    assert "label={tr.form.strategy}" in form and "tr.form.symbols" in form
    assert "startRequest(profile.key, await requireAccessToken(supabase))" in hub
    # No timeframe or period choice in the UI; the profile shows them.
    for removed in ("MultiSelect", "tr.form.timeframe", "tr.form.period", "HUB_TIMEFRAMES", "HUB_PERIODS"):
        assert removed not in hub and removed not in model
    assert "apiGet<{ profiles: HubProfile[] }>(apiUrl, HUB_PROFILES_PATH" in hub
    assert 'data-testid="research-hub-rules"' in form
    assert 'HUB_PROFILES_PATH = "/v1/research/profiles"' in model


def test_start_only_appends_to_the_queue():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    main = _read("backend/app/main.py")
    assert 'HUB_QUEUE_PATH = "/v1/research/queue"' in model
    assert "startRequest(profile.key, await requireAccessToken(supabase))" in hub
    assert re.search(r'<button\s+type="submit"\s+disabled=\{!profile \|\| symbols.length === 0 \|\| starting\}', hub)
    assert '@protected_api.post("/research/queue")' in main
    assert '@protected_api.get("/research/queue")' in main
    assert '@protected_api.get("/research/profiles")' in main
    # The API only writes a queue entry; nothing in it starts the robot.
    queue_add = main.split('@protected_api.post("/research/queue")', 1)[1].split("@protected_api", 1)[0]
    for forbidden in ("subprocess", "run_entry", "cmd_run", "systemctl"):
        assert forbidden not in queue_add


def test_cards_are_queue_jobs_with_five_states_and_open_the_modal():
    hub = _read("app/dashboard/research-hub.tsx")
    i18n = _read("app/i18n/dashboard/research.ts")
    assert "apiGet<{ jobs: HubJob[]; batches?: HubBatch[] }>(" in hub and "HUB_QUEUE_PATH," in hub
    assert 'data-testid="research-hub-card"' in hub
    # Research Validation v2: one batch card per lineage with block
    # progress; legacy step jobs keep their chain cards.
    batch = _read("app/dashboard/research-hub-batch.tsx")
    assert "lineageCards(queue.data?.batches ?? [])" in hub and "<BatchCard" in hub
    assert 'data-testid="research-hub-blocks"' in batch and 'data-testid="research-hub-analysis"' in batch
    assert "!b.analysis_ready" in batch  # proposals only after the run finished
    # An approved rerun joins its parent's card (jobChains); the popup has
    # one tab per test step.
    assert "jobChains(legacyJobs(queue.data?.jobs ?? []))" in hub
    assert "onClick={() => setOpenId(chain.latest.id)}" in hub
    assert 'data-testid="research-hub-steps"' in hub
    assert "{open && !openCard && (\n        <ResearchHubDetail" in hub
    # The modal fills the screen on mobile (below md), centered from md up.
    assert "<AgentModal onClose={onClose}>" in hub
    tiles = _read("app/dashboard/sage-live-tiles.tsx")
    assert "h-[100dvh]" in tiles and "md:h-[min(85vh,760px)] md:max-w-2xl" in tiles
    sv = i18n.split("\n  sv: {", 1)[1].split("\n  en: {", 1)[0]
    for text in ('pending: "Väntar"', 'completed: "Klar"', 'failed: "Misslyckad"',
                 'missing_data: "Saknar data"', 'running: "Körs"'):
        assert text in sv
    # The hand-picked experiment cards are gone from the UI.
    for removed in ("HUB_CARDS_PATH", "ResearchHubPicker", "HUB_EXPLAIN_PATH"):
        assert removed not in hub


def test_modal_shows_result_explanation_and_approve_queues_the_next_step():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    main = _read("backend/app/main.py")
    i18n = _read("app/i18n/dashboard/research.ts")
    detail = hub.split("function ResearchHubDetail", 1)[1]
    assert "tr.modal.trades" in detail and "tr.modal.pnl" in detail
    assert 'data-testid="research-hub-proposal"' in detail
    assert 'data-testid="research-hub-explanation"' in detail
    assert "{canApprove(proposal) && (" in detail
    assert "approveRequest(await requireAccessToken(supabase))" in detail
    assert "/v1/research/proposals/${encodeURIComponent(proposalId)}/approve" in model
    assert '@protected_api.post("/research/proposals/{proposal_id}/approve")' in main
    assert "queue_approved_rerun(queue, approved)" in main
    assert 'approve: "Godkänn förslag och kör igen"' in i18n
    # Approving closes the modal and shows the queued entry.
    assert "closeDetail();\n            setToast(" in hub
    assert hub.count("fetch(") == 1
    # The four existing requests plus archiving a test chain (bccaf123).
    assert hub.count("await send(") == 5
    assert "await send(`${apiUrl}${archiveLineagePath(card.root)}`" in hub


def test_failed_or_skipped_jobs_can_run_again_or_be_removed():
    hub = _read("app/dashboard/research-hub.tsx")
    main = _read("backend/app/main.py")
    detail = hub.split("function ResearchHubDetail", 1)[1]
    assert "{job.can_reset && (" in detail and "{job.can_remove && (" in detail
    assert "change(resetPath(job.id), resetRequest" in detail
    # "Ta bort" in the popup is the shared delete popover and the audited
    # POST …/delete (docs/deletion.md), not a browser confirm box.
    remove = detail.split("{job.can_remove && (", 1)[1].split("{changeError && (", 1)[0]
    assert "<DeleteControl" in remove and "window.confirm" not in detail
    assert "deleteRequest(" in remove and "queueDeletePath(job.id)" in remove
    assert '@protected_api.post("/research/queue/{entry_id}/reset")' in main
    assert '@protected_api.delete("/research/queue/{entry_id}")' in main
    assert '@protected_api.post("/research/queue/{entry_id}/delete")' in main


def test_research_hub_texts_exist_in_both_languages():
    i18n = _read("app/i18n/dashboard/research.ts")
    translations = _read("app/i18n/translations.ts")
    sv, en = i18n.split("\n  sv: {", 1)[1].split("\n  en: {", 1)

    def keys(block: str) -> list[str]:
        return re.findall(r"^\s+([a-z_][A-Za-z_0-9]*):", block, flags=re.M)

    assert keys(sv) == keys(en)
    assert "researchHub: research.sv," in translations
    assert "researchHub: research.en," in translations


def test_run_now_only_asks_the_api_and_systemd_starts_the_robot():
    hub = _read("app/dashboard/research-hub.tsx")
    # The button and its phases live in their own component since 58bb1f19.
    control = _read("app/dashboard/research-hub-run-now.tsx")
    main = _read("backend/app/main.py")
    i18n = _read("app/i18n/dashboard/research.ts")
    assert 'import { RunNowControl } from "./research-hub-run-now";' in hub
    assert 'data-testid="research-hub-run-now"' in control
    assert 'if (view.phase === "available") {' in control
    assert "runNowRequest(await requireAccessToken(supabase))" in hub
    assert 'runNow: "Kör nu"' in i18n
    route = main.split('@protected_api.post("/research/queue/{entry_id}/run-now")', 1)[1]
    route = route.split("@protected_api", 1)[0]
    assert "_queue_job_change(request_run_now, entry_id)" in route
    for forbidden in ("subprocess", "run_entry", "cmd_run", "systemctl"):
        assert forbidden not in route


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_job_form_and_approve_logic_node_suite():
    result = subprocess.run(
        ["node", "--test", "app/dashboard/research-hub-model.test.ts"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    # Node's default test reporter varies by version (TAP "# fail 0"
    # versus spec "ℹ fail 0"). The process exit code is authoritative.
    assert result.returncode == 0, result.stdout + result.stderr
