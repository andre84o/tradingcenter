import pytest

from scripts.run_walk_forward_benchmark import (
    _sort_results_by_window,
    _validate_worker_count,
)


def test_validate_worker_count_accepts_three_on_four_cpus() -> None:
    assert _validate_worker_count(
        3,
        available_cpus=4,
    ) == 3


def test_validate_worker_count_rejects_oversubscription() -> None:
    with pytest.raises(
        SystemExit,
        match="exceeds available CPUs",
    ):
        _validate_worker_count(
            5,
            available_cpus=4,
        )


def test_validate_worker_count_rejects_zero() -> None:
    with pytest.raises(
        SystemExit,
        match="at least 1",
    ):
        _validate_worker_count(
            0,
            available_cpus=4,
        )


def test_parallel_results_are_sorted_for_deterministic_summary() -> None:
    results = [
        {"window": {"index": 3}},
        {"window": {"index": 1}},
        {"window": {"index": 2}},
    ]

    _sort_results_by_window(results)

    assert [
        row["window"]["index"]
        for row in results
    ] == [1, 2, 3]
