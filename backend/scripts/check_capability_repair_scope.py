"""Independent check of a Capability Center AI repair (workflow entry point).

Run as ``python -I <trusted checkout>/backend/scripts/check_capability_repair_scope.py``.
It loads ``app/services/capability_repair_policy.py`` from the same trusted
checkout by file path, with isolated mode and without importing the ``app``
package, so neither an installed or editable package, ``PYTHONPATH`` nor any
file the agent wrote can replace the policy. Subcommands: ``verify`` (signed
manifest, base commit freshness), ``bundle`` (collect the agent's changes as
data), ``check`` (refuse anything outside the approved plan and the hard
policy, optionally apply), ``test-result`` (the honest test verdict) and
``test-gate`` (exit 1 unless that verdict is ``passed``: the tests job's
status).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

POLICY_PATH = (
    Path(__file__).resolve().parent.parent
    / "app"
    / "services"
    / "capability_repair_policy.py"
)


def _load_policy():
    spec = importlib.util.spec_from_file_location("capability_repair_policy_trusted", POLICY_PATH)
    if spec is None or spec.loader is None:
        raise SystemExit(f"REPAIR_POLICY_REFUSED policy_missing {POLICY_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    sys.exit(_load_policy().main(sys.argv[1:]))
