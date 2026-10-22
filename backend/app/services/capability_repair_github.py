"""GitHub REST calls for the Capability Center AI code repair.

Uses ``CAPABILITY_REPAIR_GITHUB_TOKEN`` (fine-grained, one repository:
actions write, pull requests read, contents read). It only dispatches the
``capability-repair-agent`` workflow and reads the run the API bound to the
job (by id), the job's pull request and commit ancestry. It never merges, approves, pushes or deploys.
The token is sent only to api.github.com and never logged or stored.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.services.capability_repair_policy import normalize_reported_tests


API = "https://api.github.com"
RESULT_MARKER = re.compile(r"<!--\s*capability-repair-result\s*(\{.*?\})\s*-->", re.S)


class CapabilityRepairGithubError(RuntimeError):
    pass


def parse_pr_result(body: str | None) -> dict[str, Any]:
    """The machine-readable result the workflow writes into the PR body."""
    match = RESULT_MARKER.search(str(body or ""))
    if not match:
        return {}
    try:
        payload = json.loads(match.group(1))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


class CapabilityRepairGithub:
    def __init__(
        self,
        *,
        token: str,
        repo: str,
        workflow: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not token.strip():
            raise CapabilityRepairGithubError("GitHub token is not configured")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise CapabilityRepairGithubError("Invalid GitHub repository")
        self.repo = repo
        self.workflow = workflow
        self._headers = {
            "Authorization": f"Bearer {token.strip()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self._client = client

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{API}/repos/{self.repo}{path}"
        if self._client is not None:
            response = await self._client.request(method, url, headers=self._headers, **kwargs)
        else:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.request(method, url, headers=self._headers, **kwargs)
        if response.status_code >= 400:
            raise CapabilityRepairGithubError(
                f"GitHub {method} {path} failed: HTTP {response.status_code}"
            )
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    async def dispatch(
        self,
        *,
        job_id: str,
        manifest: str,
        signature: str,
        brief: str,
    ) -> None:
        """Start the workflow with the signed manifest of one approval. The
        workflow runs from main but checks out the manifest's base commit."""
        await self._request(
            "POST",
            f"/actions/workflows/{self.workflow}/dispatches",
            json={
                "ref": "main",
                "inputs": {
                    "job_id": job_id,
                    "manifest": manifest,
                    "signature": signature,
                    "brief": brief,
                },
            },
        )

    async def changed_files(self, *, base: str, head: str = "main") -> list[str]:
        """Paths changed between ``base`` and ``head``. Fails closed when
        ``base`` is not an ancestor of ``head`` or the list is truncated."""
        data = await self._request("GET", f"/compare/{base}...{head}")
        status = str((data or {}).get("status") or "")
        if status not in {"ahead", "identical"}:
            raise CapabilityRepairGithubError(f"base is not on {head} (compare status {status or 'unknown'})")
        files = (data or {}).get("files") or []
        if len(files) >= 300:
            raise CapabilityRepairGithubError("compare file list truncated")
        return [str(item.get("filename") or "") for item in files]

    async def get_run(self, *, run_id: int) -> dict[str, Any] | None:
        """The workflow run the API bound to a job (by id, never by name)."""
        run = await self._request("GET", f"/actions/runs/{int(run_id)}")
        if not run:
            return None
        if str(run.get("path") or "").rsplit("/", 1)[-1] != self.workflow:
            raise CapabilityRepairGithubError("bound run belongs to another workflow")
        return {
            "id": run.get("id"),
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "html_url": run.get("html_url"),
        }

    async def find_pull(self, *, branch: str) -> dict[str, Any] | None:
        owner = self.repo.split("/", 1)[0]
        data = await self._request(
            "GET",
            "/pulls",
            params={"head": f"{owner}:{branch}", "state": "all", "per_page": 5},
        )
        for pull in data or []:
            result = parse_pr_result(pull.get("body"))
            return {
                "number": pull.get("number"),
                "html_url": pull.get("html_url"),
                "state": pull.get("state"),
                "draft": pull.get("draft"),
                "merged_at": pull.get("merged_at"),
                "merge_commit_sha": pull.get("merge_commit_sha") if pull.get("merged_at") else None,
                "files": result.get("changed_files") or [],
                "tests": normalize_reported_tests(result.get("tests"))
                if result.get("tests") is not None
                else {},
                "agent_cost_usd": result.get("agent_cost_usd"),
            }
        return None

    async def get_pull(self, *, number: int) -> dict[str, Any] | None:
        """One pull request by number (read only; used by the Strategy
        Advisor to follow a linked fix). Never merges or approves."""
        pull = await self._request("GET", f"/pulls/{int(number)}")
        if not pull:
            return None
        return {
            "number": pull.get("number"),
            "html_url": pull.get("html_url"),
            "state": pull.get("state"),
            "draft": pull.get("draft"),
            "base": ((pull.get("base") or {}).get("ref")),
            "merged_at": pull.get("merged_at"),
            "merge_commit_sha": pull.get("merge_commit_sha") if pull.get("merged_at") else None,
        }

    async def contains(self, *, commit: str, release: str) -> bool:
        """True when ``commit`` is an ancestor of (or equal to) ``release``."""
        data = await self._request("GET", f"/compare/{commit}...{release}")
        return str((data or {}).get("status") or "") in {"ahead", "identical"}
