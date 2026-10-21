"""GitHub Actions OIDC identity of a capability-repair workflow run.

The ``capability-repair-agent`` workflow proves who it is with the OIDC
token GitHub mints for the job (``permissions: id-token: write``). The API
accepts it only when every claim names this repository's repair workflow,
run from ``main`` by ``workflow_dispatch`` in the ``capability-repair``
environment, for the configured audience, signed by GitHub's published
keys and not expired. The run id and attempt come from the verified token,
never from the request body. No secret is shared with the workflow and the
endpoint reveals nothing but an allow/refuse code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import jwt
from jwt import PyJWKClient

GITHUB_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
GITHUB_OIDC_JWKS_URL = f"{GITHUB_OIDC_ISSUER}/.well-known/jwks"
REPAIR_ENVIRONMENT = "capability-repair"
LEEWAY_SECONDS = 60

_jwks_clients: dict[str, PyJWKClient] = {}


class RepairIdentityError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class RepairRunIdentity:
    repository: str
    run_id: int
    run_attempt: int
    workflow_ref: str
    actor: str


def _jwks_client(url: str) -> PyJWKClient:
    if url not in _jwks_clients:
        _jwks_clients[url] = PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=10)
    return _jwks_clients[url]


def verify_repair_run_token(
    token: str,
    *,
    repository: str,
    workflow: str,
    audience: str,
    signing_key: Any | None = None,
    jwks_url: str = GITHUB_OIDC_JWKS_URL,
) -> RepairRunIdentity:
    """The verified run identity, or RepairIdentityError (fail closed).

    ``signing_key`` is only for tests; production resolves the key by the
    token's ``kid`` from GitHub's JWKS.
    """
    if not str(token or "").strip():
        raise RepairIdentityError("token_missing")
    if not str(audience or "").strip():
        raise RepairIdentityError("audience_not_configured")
    try:
        key = signing_key
        if key is None:
            key = _jwks_client(jwks_url).get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            key=key,
            algorithms=["RS256"],
            audience=audience,
            issuer=GITHUB_OIDC_ISSUER,
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise RepairIdentityError("token_invalid") from exc
    except Exception as exc:  # JWKS unreachable or malformed
        raise RepairIdentityError("token_unverifiable") from exc

    expected_workflow = f"{repository}/.github/workflows/{workflow}@refs/heads/main"
    checks = {
        "repository": repository,
        "ref": "refs/heads/main",
        "event_name": "workflow_dispatch",
        "environment": REPAIR_ENVIRONMENT,
        "workflow_ref": expected_workflow,
    }
    for claim, expected in checks.items():
        if str(claims.get(claim) or "") != expected:
            raise RepairIdentityError(f"claim_{claim}_mismatch")
    try:
        run_id = int(str(claims.get("run_id") or ""))
        run_attempt = int(str(claims.get("run_attempt") or ""))
    except ValueError as exc:
        raise RepairIdentityError("claim_run_invalid") from exc
    if run_id <= 0 or run_attempt <= 0:
        raise RepairIdentityError("claim_run_invalid")
    return RepairRunIdentity(
        repository=repository,
        run_id=run_id,
        run_attempt=run_attempt,
        workflow_ref=expected_workflow,
        actor=str(claims.get("actor") or ""),
    )
