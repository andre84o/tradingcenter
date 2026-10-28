import asyncio
import base64
import json
import struct
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx

from app.ai.budget import AIBudgetGuard
from app.ai.catalog import (
    ModelSpec,
    estimate_cost_usd,
    get_model_spec,
    resolve_model_spec,
)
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


class VisionImageRejectedError(ProviderCallError):
    """An image cannot be sent to the vision provider (format or limits).

    Raised before any request is made, so nothing is billed. It is a
    deterministic property of the input, not a transient failure.
    """


# DeepSeek vision limits (api-docs.deepseek.com/guides/vision).
DEEPSEEK_VISION_MAX_IMAGES = 600
DEEPSEEK_VISION_MAX_REQUEST_BYTES = 48 * 1024 * 1024
DEEPSEEK_VISION_MAX_IMAGE_BASE64_BYTES = 32 * 1024 * 1024
DEEPSEEK_VISION_MAX_SIDE_PX = 8192
DEEPSEEK_VISION_MAX_SIDE_PX_MANY = 4096
DEEPSEEK_VISION_MANY_IMAGES = 15
DEEPSEEK_VISION_TIMEOUT_SECONDS = 180.0


def detect_image_mime(data: bytes) -> str | None:
    """Image type from the leading bytes: JPEG, PNG, GIF or WebP."""

    head = bytes(data[:16])
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


_JPEG_SOF_MARKERS = frozenset(
    (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
     0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF)
)


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    index = 2
    length = len(data)
    while index + 4 <= length:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker == 0xFF:
            index += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            index += 2
            continue
        segment_length = struct.unpack(">H", data[index + 2:index + 4])[0]
        if segment_length < 2:
            return None
        if marker in _JPEG_SOF_MARKERS:
            if index + 9 > length:
                return None
            height, width = struct.unpack(">HH", data[index + 5:index + 9])
            return int(width), int(height)
        index += 2 + segment_length
    return None


def image_dimensions(data: bytes, mime_type: str) -> tuple[int, int] | None:
    """Pixel width and height read from the image header, or None."""

    data = bytes(data)
    try:
        if mime_type == "image/png":
            if len(data) < 24 or data[12:16] != b"IHDR":
                return None
            width, height = struct.unpack(">II", data[16:24])
            return int(width), int(height)
        if mime_type == "image/gif":
            if len(data) < 10:
                return None
            width, height = struct.unpack("<HH", data[6:10])
            return int(width), int(height)
        if mime_type == "image/jpeg":
            return _jpeg_dimensions(data)
        if mime_type == "image/webp":
            chunk = data[12:16]
            if chunk == b"VP8X" and len(data) >= 30:
                width = 1 + int.from_bytes(data[24:27], "little")
                height = 1 + int.from_bytes(data[27:30], "little")
                return width, height
            if chunk == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
            if chunk == b"VP8 " and len(data) >= 30:
                width, height = struct.unpack("<HH", data[26:30])
                return int(width & 0x3FFF), int(height & 0x3FFF)
            return None
    except struct.error:
        return None
    return None


def prepare_deepseek_vision_images(
    images: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Validate images against the DeepSeek limits and build data URLs.

    Returns ``[{"ref", "mime_type", "url"}]``. The MIME type is detected from
    the bytes (the caller's ``mime_type`` is not trusted). Fails closed with
    :class:`VisionImageRejectedError` before any request is made.
    """

    if not images:
        raise ProviderCallError("Vision call requires at least one image")
    if len(images) > DEEPSEEK_VISION_MAX_IMAGES:
        raise VisionImageRejectedError(
            f"DeepSeek vision accepts at most {DEEPSEEK_VISION_MAX_IMAGES} "
            f"images per request, got {len(images)}"
        )
    max_side = (
        DEEPSEEK_VISION_MAX_SIDE_PX_MANY
        if len(images) >= DEEPSEEK_VISION_MANY_IMAGES
        else DEEPSEEK_VISION_MAX_SIDE_PX
    )
    prepared: list[dict[str, str]] = []
    for item in images:
        data = item.get("data")
        if not isinstance(data, (bytes, bytearray)):
            raise ProviderCallError("Vision image data must be bytes")
        ref = str(item.get("ref") or "image")
        raw = bytes(data)
        mime_type = detect_image_mime(raw)
        if mime_type is None:
            raise VisionImageRejectedError(
                f"Unsupported vision image format for {ref}; "
                "DeepSeek accepts JPEG, PNG, GIF and WebP"
            )
        dimensions = image_dimensions(raw, mime_type)
        if dimensions is None:
            raise VisionImageRejectedError(
                f"Cannot read the pixel size of vision image {ref}"
            )
        if max(dimensions) > max_side:
            raise VisionImageRejectedError(
                f"Vision image {ref} is {dimensions[0]}x{dimensions[1]} px; "
                f"DeepSeek allows at most {max_side} px per side "
                f"for {len(images)} image(s)"
            )
        encoded = base64.b64encode(raw).decode("ascii")
        if len(encoded) > DEEPSEEK_VISION_MAX_IMAGE_BASE64_BYTES:
            raise VisionImageRejectedError(
                f"Vision image {ref} exceeds the DeepSeek 32 MiB "
                "base64 limit"
            )
        prepared.append(
            {
                "ref": ref,
                "mime_type": mime_type,
                "url": f"data:{mime_type};base64,{encoded}",
            }
        )
    return prepared


def deepseek_vision_system(
    system: str,
    response_schema: dict[str, Any],
) -> str:
    """System text with the JSON schema embedded.

    DeepSeek supports only ``response_format=json_object`` (no schema), so the
    schema is stated in the prompt and the caller validates strictly.
    """

    return (
        f"{system}\n\n"
        "Return one JSON object (json) that conforms exactly to this JSON "
        "Schema. Do not add text outside the JSON object.\n"
        + json.dumps(response_schema, ensure_ascii=False, sort_keys=True)
    )


def deepseek_vision_request_body(
    spec: ModelSpec,
    system: str,
    prompt: str,
    images: list[dict[str, str]],
    response_schema: dict[str, Any],
) -> dict[str, Any]:
    """Chat-completions body for one DeepSeek vision call.

    ``images`` are the prepared entries from
    :func:`prepare_deepseek_vision_images`. Images go only in the user message
    (DeepSeek rejects them elsewhere): the prompt text first, then for each
    image a text reference block followed by its ``image_url`` block.
    """

    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for image in images:
        content.append(
            {"type": "text", "text": f"Image reference: {image['ref']}"}
        )
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": image["url"], "detail": "auto"},
            }
        )
    body: dict[str, Any] = {
        "model": spec.model,
        "messages": [
            {
                "role": "system",
                "content": deepseek_vision_system(system, response_schema),
            },
            {"role": "user", "content": content},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": spec.max_output_tokens,
        "stream": False,
    }
    if spec.deepseek_thinking == "disabled":
        body["thinking"] = {"type": "disabled"}
    else:
        body["reasoning_effort"] = spec.reasoning_effort or "low"
    return body


def kimi_request_body(spec: ModelSpec, system: str, prompt: str) -> dict[str, Any]:
    """The chat completions body for one Kimi role (JSON mode)."""
    return {
        "model": spec.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": spec.max_output_tokens,
        "response_format": {"type": "json_object"},
    }


def _require_key(value: str, provider: str) -> str:
    if not value:
        raise ProviderCallError(f"{provider} API key is missing")
    return value


PROVIDER_API_KEY_ATTRIBUTES: dict[str, str] = {
    "gemini": "gemini_api_key",
    "deepseek": "deepseek_api_key",
    "anthropic": "anthropic_api_key",
    "openai": "openai_api_key",
    "kimi": "kimi_api_key",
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
    spec = resolve_model_spec(normalized_role, settings)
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
        if spec.provider == "kimi":
            return await self._call_kimi(spec, system, prompt)

        raise ProviderCallError(f"Unsupported AI provider: {spec.provider}")

    async def call_vision(
        self,
        *,
        role: str,
        system: str,
        prompt: str,
        images: list[dict[str, Any]],
        response_schema: dict[str, Any],
    ) -> ProviderResult:
        """One structured vision call on the role's configured provider.

        The provider comes from :func:`resolve_model_spec` (for ``vision``:
        ``RESEARCH_VISION_PROVIDER``). There is no automatic fallback: an
        error from the chosen provider propagates and no other provider is
        called. ``images`` are ``[{"data": bytes, "mime_type", "ref"}]``.
        """

        if not self.settings.ai_role_enabled(role):
            raise AIProviderDisabledError(
                f"AI role disabled by kill switch: {role}"
            )
        spec = resolve_model_spec(role, self.settings)
        if spec.provider == "deepseek":
            # Validate the images first so a rejected input is never sent.
            prepared = prepare_deepseek_vision_images(images)
            await self.budget_guard.assert_available(
                provider=spec.provider,
                role=role,
            )
            return await self._call_deepseek_vision(
                spec,
                system,
                prompt,
                prepared,
                response_schema,
            )
        if spec.provider == "gemini":
            await self.budget_guard.assert_available(
                provider=spec.provider,
                role=role,
            )
            return await self._call_gemini_vision(
                spec,
                system,
                prompt,
                images,
                response_schema,
            )
        raise ProviderCallError(
            f"Unsupported vision provider: {spec.provider}"
        )

    async def _call_deepseek_vision(
        self,
        spec: ModelSpec,
        system: str,
        prompt: str,
        images: list[dict[str, str]],
        response_schema: dict[str, Any],
    ) -> ProviderResult:
        key = _require_key(self.settings.deepseek_api_key, "DeepSeek")
        body = deepseek_vision_request_body(
            spec,
            system,
            prompt,
            images,
            response_schema,
        )
        body_bytes = len(
            json.dumps(body, ensure_ascii=False).encode("utf-8")
        )
        if body_bytes > DEEPSEEK_VISION_MAX_REQUEST_BYTES:
            raise VisionImageRejectedError(
                f"DeepSeek vision request is {body_bytes} bytes; "
                "the limit is 48 MiB"
            )
        payload = await _post_json(
            url="https://api.deepseek.com/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json_body=body,
            timeout_seconds=DEEPSEEK_VISION_TIMEOUT_SECONDS,
        )

        choices = payload.get("choices") or []
        choice = choices[0] if choices and isinstance(choices[0], dict) else {}
        message = choice.get("message") or {}
        text = str(message.get("content") or "").strip()
        usage = payload.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        finish_reason = str(choice.get("finish_reason") or "") or None

        if finish_reason == "content_filter":
            # Documented DeepSeek finish_reason: "content was omitted due to
            # a flag from our content filters". Terminal for this input, so
            # the caller isolates the refused frames like a Gemini refusal.
            # DeepSeek documents no HTTP error body for content refusals;
            # HTTP errors stay ordinary ProviderCallErrors.
            raise ProviderContentFilterError(
                "DeepSeek vision output was omitted by the provider "
                "content filter (finish_reason=content_filter)",
                status_code=200,
                provider=spec.provider,
                model=spec.model,
            )
        if finish_reason == "length":
            raise ProviderCallError(
                "DeepSeek vision response was cut at max_tokens "
                f"({spec.max_output_tokens}); output_tokens={output_tokens}"
            )
        if not text:
            raise ProviderCallError(
                "DeepSeek vision returned no model text "
                f"finish_reason={finish_reason or 'unknown'}"
            )

        return self._result(
            spec=spec,
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=int(details.get("cached_tokens") or 0),
            finish_reason=finish_reason,
        )

    async def _call_gemini_vision(
        self,
        spec: ModelSpec,
        system: str,
        prompt: str,
        images: list[dict[str, Any]],
        response_schema: dict[str, Any],
    ) -> ProviderResult:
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

    async def _call_kimi(
        self,
        spec: ModelSpec,
        system: str,
        prompt: str,
    ) -> ProviderResult:
        """Moonshot Kimi through its OpenAI-compatible chat completions API
        (``KIMI_API_BASE_URL``), JSON mode."""
        key = _require_key(self.settings.kimi_api_key, "Kimi")
        base = str(self.settings.kimi_api_base_url or "").rstrip("/")
        payload = await _post_json(
            url=f"{base}/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json_body=kimi_request_body(spec, system, prompt),
            timeout_seconds=300.0,
        )
        choices = payload.get("choices") or []
        choice = choices[0] if choices and isinstance(choices[0], dict) else {}
        message = choice.get("message") or {}
        usage = payload.get("usage") or {}
        return self._result(
            spec=spec,
            text=str(message.get("content") or "").strip(),
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
            finish_reason=str(choice.get("finish_reason") or "") or None,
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
