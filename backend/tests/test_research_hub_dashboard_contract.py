"""Research Hub dashboard view: wiring contract and the node card tests.

The repository has no React test runner; like the other dashboard contract
tests this reads the component source, and it runs the dependency-free
`node --test` suite for the card/modal/AI logic in research-hub-model.ts.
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
    assert "<ResearchHub apiUrl={apiUrl} />" in dashboard
    assert 'id="sg-research-hub"' in hub
    # Not part of Strategy Lab and not the Strategy Advisor.
    assert "sg-research-hub" not in _read("app/dashboard/sage-live-tiles.tsx")
    assert "advisor" not in hub.lower()


def test_cards_are_only_the_added_ones_and_open_the_modal():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    main = _read("backend/app/main.py")
    assert 'HUB_CARDS_PATH = "/v1/research/hub/cards"' in model
    assert "apiGet<{ cards: HubCard[] }>(apiUrl, HUB_CARDS_PATH" in hub
    # The full experiment list only feeds the "Lägg till kort" picker.
    assert hub.count("HUB_EXPERIMENTS_PATH, await getToken()") == 1
    picker = hub.split("function ResearchHubPicker", 1)[1].split(
        "function ResearchHubDetail", 1
    )[0]
    assert "HUB_EXPERIMENTS_PATH" in picker
    assert "addCardRequest(id, await requireAccessToken(supabase))" in picker
    assert "removeCardRequest(await requireAccessToken(supabase))" in hub
    assert 'data-testid="research-hub-card"' in hub
    assert 'data-testid="research-hub-card-remove"' in hub
    assert "onClick={() => setOpenId(e.id)}" in hub
    assert "{open && (\n        <ResearchHubDetail" in hub
    assert "<AgentModal onClose={onClose}>" in hub
    for route in (
        '@protected_api.get("/research/hub/cards")',
        '@protected_api.post("/research/hub/cards")',
        '@protected_api.delete("/research/hub/cards/{experiment_id}")',
    ):
        assert route in main


def test_stored_explanation_is_shown_when_the_popup_opens():
    hub = _read("app/dashboard/research-hub.tsx")
    detail = hub.split("function ResearchHubDetail", 1)[1]
    assert "const shown = fresh ?? e.explanation;" in detail
    assert 'data-testid="research-hub-explanation"' in detail
    assert "{(!shown || outdated) && (" in detail


def test_ai_button_posts_to_the_explain_endpoint():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    main = _read("backend/app/main.py")
    assert 'HUB_EXPLAIN_PATH = "/v1/research/explain"' in model
    assert "`${apiUrl}${HUB_EXPLAIN_PATH}`" in hub
    assert "explainRequest(e.id, await requireAccessToken(supabase))" in hub
    assert "onClick={explain}" in hub
    assert '@protected_api.post("/research/explain")' in main
    # All writes go through one helper: explain, add, remove, approve.
    assert hub.count("fetch(") == 1
    assert hub.count("await send(") == 4


def test_start_button_is_disabled_with_a_tooltip():
    hub = _read("app/dashboard/research-hub.tsx")
    i18n = _read("app/i18n/dashboard/research.ts")
    assert re.search(r'<button\s+type="submit"\s+disabled', hub)
    assert "title={tr.form.startDisabled}" in hub
    assert (
        'startDisabled: "Kön är inte tillgänglig än. Använd skripten tills vidare."'
        in i18n
    )
    assert "queue/add" not in hub


def test_research_hub_texts_exist_in_both_languages():
    i18n = _read("app/i18n/dashboard/research.ts")
    translations = _read("app/i18n/translations.ts")
    sv, en = i18n.split("\n  en: {", 1)
    keys = lambda text: re.findall(r"^\s+([A-Za-z0-9\"-]+):", text, re.M)
    assert keys(sv.split("\n  sv: {", 1)[1]) == keys(en)
    assert "researchHub: research.sv," in translations
    assert "researchHub: research.en," in translations


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_card_modal_and_ai_logic_node_suite():
    result = subprocess.run(
        ["node", "--test", "app/dashboard/research-hub-model.test.ts"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "# fail 0" in result.stdout


def test_rejected_card_shows_the_ai_proposal_and_approve_queues_it():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    main = _read("backend/app/main.py")
    i18n = _read("app/i18n/dashboard/research.ts")
    detail = hub.split("function ResearchHubDetail", 1)[1]
    assert 'data-testid="research-hub-proposal"' in detail
    assert "{canApprove(proposal) && (" in detail
    assert "approveRequest(await requireAccessToken(supabase))" in detail
    assert "/v1/research/proposals/${encodeURIComponent(proposalId)}/approve" in model
    assert '@protected_api.post("/research/proposals/{proposal_id}/approve")' in main
    assert 'approve: "Godkänn förslag och kör igen"' in i18n
    assert 'queuedToast: "Nytt test köat.' in i18n
    # Approving closes the modal and shows the message.
    assert "setOpenId(null);\n            setToast(tr.modal.queuedToast);" in hub
