import asyncio
import base64
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx

from app.ai.budget import AIBudgetGuard
from app.ai.catalog import ModelSpec, estimate_cost_usd, get_model_spec
from app.config import Settings


class ProviderCallError(RuntimeError):
    pass


class AIProviderDisabledError(ProviderCallError):
    pass


class ProviderContentFilterError(ProviderCallError):
    """The provider refused the request through its content filter.

    This is a deterministic refusal of the specific input, not a transient
    failure: resending the same input must not be expected to succeed, and
    callers must not try to rephrase or alter the input to get around it.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        provider: str | None = None,
        model: str | None = None,
        reason: str = "provider_content_filter",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.provider = provider
        self.model = model
        self.reason = reason


# Narrow, deterministic markers for Gemini's copyright/recitation refusal.
# Matching is case-insensitive on the HTTP 400 error body only; every other
# HTTP 400 remains an ordinary ProviderCallError.
CONTENT_FILTER_HTTP_STATUS = 400
CONTENT_FILTER_MARKERS: tuple[str, ...] = (
    "copyright/recitation content",
    "may contain material that resembles existing copyrighted works",
)


def is_content_filter_response(
    status_code: int,
    body: str,
) -> bool:
    if status_code != CONTENT_FILTER_HTTP_STATUS:
        return False
    normalized = str(body or "").lower()
    return any(
        marker in normalized
        for marker in CONTENT_FILTER_MARKERS
    )


@dataclass(frozen=True)
class ProviderResult:
    role: str
    provider: str
    model: str
    text: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    search_queries: int
    source_urls: list[str]
    estimated_cost_usd: Decimal
    finish_reason: str | None = None


def anthropic_request_body(
    spec: ModelSpec,
    system: str,
    prompt: str,
) -> dict[str, Any]:
    """Build the Messages API body for one Anthropic role.

    Roles that keep ``thinking="disabled"`` send the explicit parameter the
    Sonnet 5 generation accepts. Roles on the Claude 5.5 generation omit it,
    because those models reject ``thinking.type=disabled`` and run adaptive
    thinking by default; depth is controlled through ``output_config.effort``.
    """

    body: dict[str, Any] = {
        "model": spec.model,
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": spec.max_output_tokens,
        "output_config": {
            "effort": spec.reasoning_effort or "low",
        },
    }
    if spec.thinking != "adaptive":
        body["thinking"] = {"type": "disabled"}
    return body


def deepseek_request_body(
    spec: ModelSpec,
    system: str,
    prompt: str,
    *,
    reasoning_effort_override: str | None = None,
    max_output_tokens: int | None = None,
) -> dict[str, Any]:
    """Build the chat-completions body for one DeepSeek role.

    With ``deepseek_thinking="disabled"`` the body carries the explicit
    ``thinking.type=disabled`` and no ``reasoning_effort`` at all, including
    any override, because DeepSeek documents that the two must not be sent
    together. Otherwise the role's reasoning_effort is sent as before.
    """

    body: dict[str, Any] = {
        "model": spec.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": (
            max_output_tokens
            if max_output_tokens is not None
            else spec.max_output_tokens
        ),
        "stream": False,
    }
    if spec.deepseek_thinking == "disabled":
        body["thinking"] = {"type": "disabled"}
    else:
        body["reasoning_effort"] = (
            reasoning_effort_override
            if reasoning_effort_override is not None
            else spec.reasoning_effort or "low"
        )
    return body


def _require_key(value: str, provider: str) -> str:
    if not value:
        raise ProviderCallError(f"{provider} API key is missing")
    return value


PROVIDER_API_KEY_ATTRIBUTES: dict[str, str] = {
    "gemini": "gemini_api_key",
    "deepseek": "deepseek_api_key",
    "anthropic": "anthropic_api_key",
    "openai": "openai_api_key",
}


def provider_api_key_configured(
    settings: Settings,
    provider: str,
) -> bool:
    """Return whether the configured provider has a non-empty API key."""

    attribute = PROVIDER_API_KEY_ATTRIBUTES.get(
        str(provider or "").strip().lower()
    )
    if attribute is None:
        return False
    return bool(str(getattr(settings, attribute, "") or "").strip())


def ai_role_provider_configured(
    settings: Settings,
    role: str,
) -> bool:
    """Resolve the role's current provider instead of relying on legacy keys."""

    normalized_role = str(role or "").strip().lower()
    if not normalized_role or not settings.ai_role_enabled(normalized_role):
        return False
    spec = get_model_spec(normalized_role)
    return provider_api_key_configured(settings, spec.provider)


def _extract_openai_text(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "output_text":
                if content.get("text"):
                    parts.append(str(content["text"]))
    return "\n".join(parts).strip()


def _extract_gemini_text_and_urls(
    payload: dict[str, Any],
) -> tuple[str, list[str]]:
    parts: list[str] = []
    urls: list[str] = []

    for step in payload.get("steps") or []:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for block in step.get("content") or []:
            if not isinstance(block, dict) or block.get("type") != "text":
                continue
            if block.get("text"):
                parts.append(str(block["text"]))
            for annotation in block.get("annotations") or []:
                if (
                    isinstance(annotation, dict)
                    and annotation.get("type") == "url_citation"
                    and annotation.get("url")
                ):
                    urls.append(str(annotation["url"]))

    return "\n".join(parts).strip(), list(dict.fromkeys(urls))


async def _post_json(
    *,
    url: str,
    headers: dict[str, str],
    json_body: dict[str, Any],
    timeout_seconds: float = 90.0,
) -> dict[str, Any]:
    retry_delays = (0.0, 5.0, 15.0)
    response: httpx.Response | None = None

    for attempt, delay in enumerate(retry_delays):
        if delay:
            await asyncio.sleep(delay)

        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                response = await client.post(
                    url,
                    headers=headers,
                    json=json_body,
                )
        except httpx.HTTPError as exc:
            if attempt < len(retry_delays) - 1:
                continue
            raise ProviderCallError(
                f"Provider request failed: {url}"
            ) from exc

        if response.status_code < 400:
            break

        if is_content_filter_response(
            response.status_code,
            response.text,
        ):
            # A content-filter refusal is terminal for this input; it is
            # never retried here like a transient 429/5xx.
            raise ProviderContentFilterError(
                f"Provider returned HTTP {response.status_code}: "
                f"{response.text[:500]}",
                status_code=response.status_code,
            )

        retryable = response.status_code in {429, 500, 502, 503, 504}
        if retryable and attempt < len(retry_delays) - 1:
            continue

        raise ProviderCallError(
            f"Provider returned HTTP {response.status_code}: "
            f"{response.text[:500]}"
        )

    if response is None or response.status_code >= 400:
        raise ProviderCallError(f"Provider request failed: {url}")

    payload = response.json()
    if not isinstance(payload, dict):
        raise ProviderCallError("Provider returned invalid JSON")

    return payload


class AIProviderClient:
    def __init__(
        self,
        settings: Settings,
        *,
        budget_guard: AIBudgetGuard | None = None,
    ) -> None:
        self.settings = settings
        self.budget_guard = budget_guard or AIBudgetGuard(settings)

    async def call(
        self,
        *,
        role: str,
        system: str,
        prompt: str,
        reasoning_effort_override: str | None = None,
        max_output_tokens_override: int | None = None,
    ) -> ProviderResult:
        if not self.settings.ai_role_enabled(role):
            raise AIProviderDisabledError(
                f"AI role disabled by kill switch: {role}"
            )
        spec = get_model_spec(role)
        await self.budget_guard.assert_available(
            provider=spec.provider,
            role=role,
        )

        if spec.provider == "gemini":
            return await self._call_gemini(spec, system, prompt)
        if spec.provider == "deepseek":
            return await self._call_deepseek(
                spec,
                system,
                prompt,
                reasoning_effort_override=reasoning_effort_override,
                max_output_tokens_override=max_output_tokens_override,
            )
        if spec.provider == "anthropic":
            return await self._call_anthropic(spec, system, prompt)
        if spec.provider == "openai":
            return await self._call_openai(spec, system, prompt)

        raise ProviderCallError(f"Unsupported AI provider: {spec.provider}")

    async def call_gemini_vision(
        self,
        *,
        role: str,
        system: str,
        prompt: str,
        images: list[dict[str, Any]],
        response_schema: dict[str, Any],
    ) -> ProviderResult:
        spec = get_model_spec(role)
        await self.budget_guard.assert_available(
            provider=spec.provider,
            role=role,
        )
        if spec.provider != "gemini":
            raise ProviderCallError(
                "Vision calls currently require a Gemini model"
            )
        if not images:
            raise ProviderCallError(
                "Vision call requires at least one image"
            )

        key = _require_key(
            self.settings.gemini_api_key,
            "Gemini",
        )
        input_items: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": prompt,
            }
        ]
        for item in images:
            data = item.get("data")
            if not isinstance(data, (bytes, bytearray)):
                raise ProviderCallError(
                    "Vision image data must be bytes"
                )
            ref = str(
                item.get("ref") or "image"
            )
            mime_type = str(
                item.get("mime_type") or "image/jpeg"
            )
            input_items.extend(
                [
                    {
                        "type": "text",
                        "text": f"Image reference: {ref}",
                    },
                    {
                        "type": "image",
                        "data": base64.b64encode(
                            bytes(data)
                        ).decode("ascii"),
                        "mime_type": mime_type,
                    },
                ]
            )

        try:
            payload = await _post_json(
                url="https://generativelanguage.googleapis.com/v1beta/interactions",
                headers={
                    "x-goog-api-key": key,
                    "Content-Type": "application/json",
                },
                json_body={
                    "model": spec.model,
                    "system_instruction": system,
                    "input": input_items,
                    "response_format": {
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": response_schema,
                    },
                    "generation_config": {
                        "thinking_level": (
                            spec.reasoning_effort or "low"
                        ),
                        "max_output_tokens": (
                            spec.max_output_tokens
                        ),
                    },
                },
                timeout_seconds=180.0,
            )
        except ProviderContentFilterError as exc:
            raise ProviderContentFilterError(
                str(exc),
                status_code=exc.status_code,
                provider=spec.provider,
                model=spec.model,
            ) from exc

        text, _ = _extract_gemini_text_and_urls(
            payload
        )
        usage = payload.get("usage") or {}
        if not text:
            raise ProviderCallError(
                "Gemini vision returned no model text"
            )

        return self._result(
            spec=spec,
            text=text,
            input_tokens=int(
                usage.get("total_input_tokens") or 0
            ),
            output_tokens=int(
                usage.get("total_output_tokens") or 0
            ),
            cached_tokens=int(
                usage.get("total_cached_tokens") or 0
            ),
            search_queries=0,
            source_urls=[],
            finish_reason=(
                str(payload.get("status") or "")
                or None
            ),
        )

    async def _call_gemini(
        self,
        spec: ModelSpec,
        system: str,
        prompt: str,
    ) -> ProviderResult:
        key = _require_key(self.settings.gemini_api_key, "Gemini")
        payload = await _post_json(
            url="https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={
                "x-goog-api-key": key,
                "Content-Type": "application/json",
            },
            json_body={
                "model": spec.model,
                "system_instruction": system,
                "input": prompt,
                "tools": [{"type": "google_search"}],
                "generation_config": {
                    "thinking_level": spec.reasoning_effort or "low",
                    "max_output_tokens": spec.max_output_tokens,
                },
            },
        )

        text, source_urls = _extract_gemini_text_and_urls(payload)
        usage = payload.get("usage") or {}
        input_tokens = int(usage.get("total_input_tokens") or 0)
        output_tokens = int(usage.get("total_output_tokens") or 0)
        cached_tokens = int(usage.get("total_cached_tokens") or 0)
        search_queries = sum(
            int(item.get("count") or 0)
            for item in usage.get("grounding_tool_count") or []
            if isinstance(item, dict) and item.get("type") == "google_search"
        )

        if not text:
            raise ProviderCallError("Gemini returned no model text")

        return self._result(
            spec=spec,
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            search_queries=search_queries,
            source_urls=source_urls,
            finish_reason=str(payload.get("status") or "") or None,
        )

    async def _call_deepseek(
        self,
        spec: ModelSpec,
        system: str,
        prompt: str,
        *,
        reasoning_effort_override: str | None = None,
        max_output_tokens_override: int | None = None,
    ) -> ProviderResult:
        key = _require_key(self.settings.deepseek_api_key, "DeepSeek")
        max_output_tokens = (
            max_output_tokens_override
            if max_output_tokens_override is not None
            else spec.max_output_tokens
        )
        payload = await _post_json(
            url="https://api.deepseek.com/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json_body=deepseek_request_body(
                spec,
                system,
                prompt,
                reasoning_effort_override=reasoning_effort_override,
                max_output_tokens=max_output_tokens,
            ),
        )

        choices = payload.get("choices") or []
        choice = choices[0] if choices and isinstance(choices[0], dict) else {}
        message = choice.get("message") or {}
        text = str(message.get("content") or "").strip()
        usage = payload.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        cached_tokens = int(details.get("cached_tokens") or 0)
        finish_reason = str(choice.get("finish_reason") or "") or None

        if not text:
            reasoning_text = str(
                message.get("reasoning_content") or ""
            ).strip()
            print(
                "[ai] DeepSeek returned empty content "
                f"finish_reason={finish_reason or 'unknown'} "
                f"input_tokens={input_tokens} "
                f"output_tokens={output_tokens} "
                f"reasoning_chars={len(reasoning_text)}",
                flush=True,
            )

        return self._result(
            spec=spec,
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            finish_reason=finish_reason,
        )

    async def _call_anthropic(
        self,
        spec: ModelSpec,
        system: str,
        prompt: str,
    ) -> ProviderResult:
        key = _require_key(self.settings.anthropic_api_key, "Anthropic")
        payload = await _post_json(
            url="https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json_body=anthropic_request_body(spec, system, prompt),
            timeout_seconds=(
                300.0 if spec.thinking == "adaptive" else 120.0
            ),
        )

        text = "\n".join(
            str(block.get("text"))
            for block in payload.get("content") or []
            if isinstance(block, dict)
            and block.get("type") == "text"
            and block.get("text")
        ).strip()
        usage = payload.get("usage") or {}

        return self._result(
            spec=spec,
            text=text,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cache_read_input_tokens") or 0),
            finish_reason=str(payload.get("stop_reason") or "") or None,
        )

    async def _call_openai(
        self,
        spec: ModelSpec,
        system: str,
        prompt: str,
    ) -> ProviderResult:
        key = _require_key(self.settings.openai_api_key, "OpenAI")
        payload = await _post_json(
            url="https://api.openai.com/v1/responses",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json_body={
                "model": spec.model,
                "instructions": system,
                "input": prompt,
                "max_output_tokens": spec.max_output_tokens,
                "reasoning": {"effort": spec.reasoning_effort or "medium"},
            },
            timeout_seconds=120.0,
        )

        text = _extract_openai_text(payload)
        if not text:
            raise ProviderCallError("OpenAI returned no model text")

        usage = payload.get("usage") or {}
        details = usage.get("input_tokens_details") or {}

        return self._result(
            spec=spec,
            text=text,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(details.get("cached_tokens") or 0),
            finish_reason=str(payload.get("status") or "") or None,
        )

    @staticmethod
    def _result(
        *,
        spec: ModelSpec,
        text: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        search_queries: int = 0,
        source_urls: list[str] | None = None,
        finish_reason: str | None = None,
    ) -> ProviderResult:
        return ProviderResult(
            role=spec.role,
            provider=spec.provider,
            model=spec.model,
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            search_queries=search_queries,
            source_urls=source_urls or [],
            estimated_cost_usd=estimate_cost_usd(
                spec=spec,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
                search_queries=search_queries,
            ),
            finish_reason=finish_reason,
        )
