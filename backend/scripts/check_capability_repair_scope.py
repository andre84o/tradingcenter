"""Scope check of an AI code repair diff (capability-repair-agent workflow).

Reads changed paths (one per line) and exits 1 when a path is outside the
Capability Center repair scope or too many files changed. Uses the same
rules as the backend (app.services.capability_repair.diff_violations).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.services.capability_analysis import REPAIR_MAX_CHANGED_FILES
from app.services.capability_repair import diff_violations


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("changed_files", type=Path)
    args = parser.parse_args()
    paths = [
        line.strip()
        for line in args.changed_files.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not paths:
        print("NO_CHANGES")
        return 2
    problems = diff_violations(paths, max_files=REPAIR_MAX_CHANGED_FILES)
    for problem in problems:
        print(f"SCOPE_VIOLATION {problem}")
    if problems:
        return 1
    print(f"SCOPE_OK files={len(paths)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
