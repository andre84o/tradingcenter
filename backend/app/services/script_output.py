from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_json_output(
    payload: Any,
    output: str | None,
    *,
    sort_keys: bool = False,
) -> None:
    if not output:
        return
    Path(output).write_text(
        json.dumps(
            payload,
            indent=2,
            sort_keys=sort_keys,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )


def write_sorted_json_output(
    payload: Any,
    output: str | None,
) -> None:
    write_json_output(
        payload,
        output,
        sort_keys=True,
    )


__all__ = [
    "write_json_output",
    "write_sorted_json_output",
]
