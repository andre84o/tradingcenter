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


def test_cards_read_existing_experiments_and_open_the_modal():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    assert (
        'HUB_EXPERIMENTS_PATH =\n  "/v1/research/experiments?experiment_type=walk_forward&limit=20"'
        in model
    )
    assert "apiGet<{ experiments: ListedExperiment[] }>(apiUrl, HUB_EXPERIMENTS_PATH" in hub
    assert 'data-testid="research-hub-card"' in hub
    assert "onClick={() => setOpen(e)}" in hub
    assert "{open && <ResearchHubDetail" in hub
    assert "<AgentModal onClose={onClose}>" in hub


def test_ai_button_posts_to_the_explain_endpoint():
    hub = _read("app/dashboard/research-hub.tsx")
    model = _read("app/dashboard/research-hub-model.ts")
    main = _read("backend/app/main.py")
    assert 'HUB_EXPLAIN_PATH = "/v1/research/explain"' in model
    assert "`${apiUrl}${HUB_EXPLAIN_PATH}`" in hub
    assert "explainRequest(e.id, await requireAccessToken(supabase))" in hub
    assert "onClick={explain}" in hub
    assert '@protected_api.post("/research/explain")' in main
    # The explain call is the only write the view makes.
    assert hub.count("fetch(") == 1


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
