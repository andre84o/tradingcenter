from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json

from app.services.script_output import (
    write_json_output,
    write_sorted_json_output,
)


def test_write_json_output_preserves_legacy_format(tmp_path) -> None:
    output = tmp_path / "result.json"
    payload = {
        "value": Decimal("1.25"),
        "timestamp": datetime(2026, 10, 6, tzinfo=timezone.utc),
    }

    write_json_output(payload, str(output))

    assert output.read_text(encoding="utf-8") == (
        json.dumps(payload, indent=2, sort_keys=False, default=str)
        + "\n"
    )


def test_write_sorted_json_output_preserves_sorted_format(
    tmp_path,
) -> None:
    output = tmp_path / "result.json"
    payload = {"z": 1, "a": 2}

    write_sorted_json_output(payload, str(output))

    assert output.read_text(encoding="utf-8") == (
        json.dumps(payload, indent=2, sort_keys=True, default=str)
        + "\n"
    )


def test_write_json_output_skips_missing_path(tmp_path) -> None:
    write_json_output({"value": 1}, None)
    assert list(tmp_path.iterdir()) == []
