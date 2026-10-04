import inspect

import pytest

import scripts.run_walk_forward_benchmark as runner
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


def test_worker_count_is_initialized_in_main_not_child_worker() -> None:
    main_source = inspect.getsource(runner.main)
    worker_source = inspect.getsource(runner._evaluate_window_job)

    assert (
        "worker_count = _validate_worker_count(args.workers)"
        in main_source
    )
    assert "args.workers" not in worker_source


def test_parallel_runner_keeps_ownership_checks_in_parent() -> None:
    source = inspect.getsource(runner.execute_walk_forward)

    assert "execution ownership checks require workers=1" not in source
    assert "await check_ownership()" in source
    assert "ProcessPoolExecutor" in source
