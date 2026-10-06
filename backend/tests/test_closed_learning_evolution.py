import asyncio

from app.config import Settings
import app.services.closed_learning_evolution as evolution


RUN_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _evolution_run() -> dict:
    identity = "1" * 64
    synthesis_fingerprint = "2" * 64
    return {
        "id": RUN_ID,
        "trigger_fingerprint": "3" * 64,
        "synthesis_fingerprint": synthesis_fingerprint,
        "hypothesis_identity_fingerprint": identity,
        "trigger_basis": {
            "hypothesis_synthesis": {
                "synthesis_fingerprint": synthesis_fingerprint,
                "ranking": {"ranked": True},
                "selected_hypothesis": {
                    "hypothesis_seed": {
                        "hypothesis_identity_fingerprint": identity,
                    }
                },
            }
        },
    }


class _EvolutionRepository:
    def __init__(self) -> None:
        self.saved: list[tuple[str, str]] = []
        self.completed: list[str] = []

    async def save_artifact(
        self,
        *,
        stage: str,
        artifact_key: str,
        **kwargs,
    ):
        self.saved.append((stage, artifact_key))
        return {"stage": stage}

    async def complete(
        self,
        *,
        projection_run_id: str,
        **kwargs,
    ):
        self.completed.append(projection_run_id)
        return {"status": "completed"}


class _KnowledgeRepository:
    async def get_items_by_ids(self, *, item_ids):
        assert item_ids == ["knowledge-1"]
        return [{"id": "knowledge-1"}]


class _ChallengerRepository:
    async def list_strategy_versions(self, **kwargs):
        return [{"id": "version-1"}]

    async def list_champion_history(self, **kwargs):
        return [{"id": 1}]


class _ResearchResultsRepository:
    pass


def test_runtime_orchestrates_d4_through_e4_and_back_to_knowledge(
    monkeypatch,
) -> None:
    test_plan = {
        "plan_fingerprint": "4" * 64,
        "historical_test": {
            "scope": {
                "lineage": "momentum-day",
                "strategy_version": None,
            }
        },
        "mutation_contract": {
            "rule_knowledge_item_ids": ["knowledge-1"],
        },
    }
    parent_binding = {
        "parent_binding_fingerprint": "5" * 64,
    }
    child_candidate = {
        "child_candidate_fingerprint": "6" * 64,
    }
    execution_contract = {
        "execution_contract_fingerprint": "7" * 64,
    }
    execution_report = {
        "execution_report_fingerprint": "8" * 64,
    }
    comparison = {
        "comparison_fingerprint": "9" * 64,
        "classification": "SUCCESS",
    }
    projection = {
        "projection_run_id": (
            "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        )
    }

    monkeypatch.setattr(
        evolution,
        "build_hypothesis_test_plan",
        lambda **kwargs: test_plan,
    )
    monkeypatch.setattr(
        evolution,
        "select_parent_strategy",
        lambda **kwargs: parent_binding,
    )
    monkeypatch.setattr(
        evolution,
        "build_immutable_child_candidate",
        lambda **kwargs: child_candidate,
    )
    monkeypatch.setattr(
        evolution,
        "build_research_execution_contract",
        lambda **kwargs: execution_contract,
    )
    monkeypatch.setattr(
        evolution,
        "_build_persisted_executor",
        lambda **kwargs: object(),
    )

    async def fake_execute_research_pair(**kwargs):
        assert kwargs["contract"] is execution_contract
        return execution_report

    monkeypatch.setattr(
        evolution,
        "execute_research_pair",
        fake_execute_research_pair,
    )
    monkeypatch.setattr(
        evolution,
        "compare_historical_parent_child",
        lambda **kwargs: comparison,
    )

    async def fake_project(**kwargs):
        return projection

    monkeypatch.setattr(
        evolution,
        "project_evolution_comparison_knowledge",
        fake_project,
    )

    evolution_repository = _EvolutionRepository()
    result = asyncio.run(
        evolution.run_closed_learning_evolution(
            evolution_run=_evolution_run(),
            settings=Settings(
                database_url=(
                    "postgresql://unused:unused@localhost/unused"
                ),
                research_walk_forward_workers=3,
            ),
            worker_id="pytest-research-runner",
            evolution_repository=evolution_repository,
            knowledge_repository=_KnowledgeRepository(),
            challenger_repository=_ChallengerRepository(),
            research_results_repository=(
                _ResearchResultsRepository()
            ),
        )
    )

    assert evolution_repository.saved == [
        ("d4_test_plan", "d4_test_plan"),
        ("e1_parent_binding", "e1_parent_binding"),
        ("e2_child_candidate", "e2_child_candidate"),
        ("e3_execution_contract", "e3_execution_contract"),
        ("e3_execution_report", "e3_execution_report"),
        ("e4_comparison", "e4_comparison"),
        ("knowledge_projection", "knowledge_projection"),
    ]
    assert evolution_repository.completed == [
        projection["projection_run_id"]
    ]
    assert result["comparison"] is comparison
    assert not any(result["authority"].values())
