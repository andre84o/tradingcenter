from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal


@dataclass(frozen=True)
class ModelSpec:
    role: str
    provider: str
    model: str
    max_output_tokens: int
    reasoning_effort: str | None = None
    # Anthropic only. "disabled" sends thinking.type=disabled (accepted by
    # claude-sonnet-5); "adaptive" omits the thinking parameter, which the
    # Claude 5.5 generation requires because thinking cannot be disabled.
    thinking: str = "disabled"
    # DeepSeek only. DeepSeek V4.1 Flash thinks by default; "disabled" sends
    # thinking.type=disabled and omits reasoning_effort (DeepSeek documents
    # that the two must not be combined). None keeps the provider default
    # with the role's reasoning_effort, which is what Quant relies on.
    deepseek_thinking: str | None = None


# Research vision specs per RESEARCH_VISION_PROVIDER. DeepSeek Flash accepts
# images in chat completions (image_url data URLs); thinking is off so the
# output cap goes to the structured JSON answer. Gemini stays available as an
# operator-selected alternative, never as an automatic fallback.
VISION_PROVIDERS: tuple[str, ...] = ("deepseek", "gemini")
VISION_MODEL_SPECS: dict[str, ModelSpec] = {
    "deepseek": ModelSpec(
        "vision",
        "deepseek",
        "deepseek-flash",
        6000,
        None,
        deepseek_thinking="disabled",
    ),
    "gemini": ModelSpec("vision", "gemini", "gemini-3.8-flash", 3200, "low"),
}


MODEL_SPECS: dict[str, ModelSpec] = {
    "news": ModelSpec("news", "gemini", "gemini-3.8-flash", 1600, "low"),
    # Research vision. The provider is chosen by RESEARCH_VISION_PROVIDER
    # through resolve_model_spec(); this entry is the default (DeepSeek).
    "vision": VISION_MODEL_SPECS["deepseek"],
    "research_rules": ModelSpec(
        "research_rules",
        "deepseek",
        "deepseek-flash",
        7000,
        "low",
    ),
    "research_rules_critic": ModelSpec(
        "research_rules_critic",
        "openai",
        "gpt-5.6-luna",
        3500,
        "low",
    ),
    # Completion tokens INCLUDE internal thinking tokens. Production telemetry
    # showed 66/90 first passes exhausting 4096 before writing JSON. Retain
    # low-effort reasoning and reserve headroom for the final structured answer.
    # The bounded non-thinking retry remains 2048 in intelligence.py.
    "quant": ModelSpec("quant", "deepseek", "deepseek-flash", 6144, "low"),
    # Macro moved from claude-sonnet-5 to DeepSeek Flash as a cost measure
    # (same prompt, same JSON contract, thinking explicitly off so the
    # saving is not eaten by hidden reasoning tokens). Critic and Advisor
    # stay on Anthropic.
    "macro": ModelSpec(
        "macro",
        "deepseek",
        "deepseek-flash",
        1800,
        None,
        deepseek_thinking="disabled",
    ),
    "critic": ModelSpec("critic", "anthropic", "claude-sonnet-5", 2400, "low"),
    "chief_trader": ModelSpec(
        "chief_trader", "openai", "gpt-5.6-terra", 1800, "medium"
    ),
    # Persist synthesis output with the legacy chief_trader database role until
    # the existing storage constraint is migrated.
    "synthesis": ModelSpec(
        "chief_trader", "openai", "gpt-5.6-terra", 1800, "medium"
    ),
    # Research Hub: plain-Swedish explanation of one strategy test, on
    # operator demand only. DeepSeek Flash with thinking off keeps a call
    # at a fraction of a cent; the answer is a few short paragraphs.
    "research_explain": ModelSpec(
        "research_explain",
        "deepseek",
        "deepseek-flash",
        900,
        None,
        deepseek_thinking="disabled",
    ),
    # Test-Robot: one structured parameter proposal per rejected (or
    # no-trade) research test, from the nightly orchestrator run only.
    "research_proposal": ModelSpec(
        "research_proposal",
        "deepseek",
        "deepseek-flash",
        # 2026-10-24: 700 cut the whole-batch analysis (explanation, risks
        # and proposals in one JSON answer) off mid-answer; the batch
        # analysis then showed the raw, unparsed JSON and no risks.
        2000,
        None,
        deepseek_thinking="disabled",
    ),
    # Strategy Lab discovery: at most a few new research hypotheses per run
    # from a deterministic evidence pack (strategy_lab_discovery), from the
    # Test-Robot only, at most once per STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS.
    # Thinking on with low effort: the answer is a structured design that
    # the backend validates strictly; the cap includes thinking tokens.
    "strategy_discovery": ModelSpec(
        "strategy_discovery",
        "deepseek",
        "deepseek-flash",
        8000,
        "low",
    ),
    # Capability Center: structured root-cause analysis and repair plan for
    # one capability issue, from the deterministic diagnosis only. Operator
    # demand (or the default-off bounded automatic run); stored and reused
    # per evidence fingerprint.
    "capability_diagnosis": ModelSpec(
        "capability_diagnosis",
        "deepseek",
        "deepseek-flash",
        1800,
        None,
        deepseek_thinking="disabled",
    ),
    # Strategy Advisor issue cards: "Analyze with AI" for one issue, a
    # structured cause/handled-elsewhere/proposal answer from the issue's
    # deterministic evidence only, validated against it and stored per
    # evidence fingerprint. Moved from the Opus `advisor` role by operator
    # decision (2026-10-22) to cut cost; same kill switch ADVISOR_AI_ENABLED.
    "advisor_issue": ModelSpec(
        "advisor_issue",
        "deepseek",
        "deepseek-flash",
        2500,
        None,
        deepseek_thinking="disabled",
    ),
    # Strategy Lab AI panel (owner's decision 2026-10-28, behind
    # STRATEGY_LAB_PANEL_ENABLED): Claude Opus designs, DeepSeek and then
    # Kimi review, Claude revises after each review and writes the final
    # proposals, which go through the same strict checks as a single
    # discovery answer. Each call reserves its maximum cost first.
    "strategy_panel_lead": ModelSpec(
        "strategy_panel_lead",
        "anthropic",
        "claude-opus-5-5",
        16000,
        "medium",
        thinking="adaptive",
    ),
    # The reviewers think before they answer and read the lead's whole
    # prompt plus its draft; 8000 output tokens left the first production
    # DeepSeek review unreadable three times (2026-10-28), so they get 16000.
    "strategy_panel_deepseek": ModelSpec(
        "strategy_panel_deepseek",
        "deepseek",
        "deepseek-flash",
        16000,
        "low",
    ),
    "strategy_panel_kimi": ModelSpec(
        "strategy_panel_kimi",
        "kimi",
        "kimi-k3.1-pro",
        16000,
        None,
    ),
    # Agent Strategy Advisor: explains and prioritises the deterministic
    # advisor report. Called only on operator demand, cached per report.
    # Output tokens include adaptive thinking. The bilingual answer for five
    # agents and up to twenty recommendations exhausted 6000 in production
    # (2026-10-20), so the cap is 12000 with low effort: the task is a
    # ranking and explanation of an already deterministic report.
    "advisor": ModelSpec(
        "advisor",
        "anthropic",
        "claude-opus-5-5",
        12000,
        "low",
        thinking="adaptive",
    ),
}


# Per-model Anthropic list prices (USD per million tokens) where they differ
# from the Sonnet-tier default below.
ANTHROPIC_MODEL_RATES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
}


# Moonshot Kimi list prices (USD per million tokens: input, output, cached
# input). A model without a row has no price and refuses to be costed.
KIMI_MODEL_RATES: dict[str, tuple[Decimal, Decimal, Decimal]] = {
    "kimi-k3.1-pro": (Decimal("2.00"), Decimal("10.00"), Decimal("0.20")),
}


def get_model_spec(role: str) -> ModelSpec:
    try:
        return MODEL_SPECS[role]
    except KeyError as exc:
        raise ValueError(f"Unknown AI role: {role}") from exc


def vision_model_spec(provider: str) -> ModelSpec:
    normalized = str(provider or "").strip().lower()
    try:
        return VISION_MODEL_SPECS[normalized]
    except KeyError as exc:
        raise ValueError(
            f"Unsupported research vision provider: {provider}"
        ) from exc


def resolve_model_spec(role: str, settings: object | None = None) -> ModelSpec:
    """The role's spec with settings-dependent provider choices applied.

    Only ``vision`` depends on settings (``research_vision_provider``); every
    other role resolves exactly like :func:`get_model_spec`.
    """
    if role == "vision" and settings is not None:
        return vision_model_spec(
            getattr(settings, "research_vision_provider", "deepseek")
        )
    return get_model_spec(role)


def _deepseek_rates(at: datetime) -> tuple[Decimal, Decimal, Decimal]:
    utc = at.astimezone(timezone.utc)
    weekday_peak = utc.weekday() < 5 and (
        1 <= utc.hour < 4 or 6 <= utc.hour < 10
    )
    if weekday_peak:
        return Decimal("0.30"), Decimal("1.20"), Decimal("0.006")
    return Decimal("0.15"), Decimal("0.60"), Decimal("0.003")


def estimate_cost_usd(
    *,
    spec: ModelSpec,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    search_queries: int = 0,
    at: datetime | None = None,
) -> Decimal:
    when = at or datetime.now(timezone.utc)
    cached = max(0, min(cached_tokens, input_tokens))
    uncached = max(0, input_tokens - cached)

    if spec.provider == "gemini":
        if when.date() < datetime(2027, 1, 1, tzinfo=timezone.utc).date():
            input_rate = Decimal("0.75")
            output_rate = Decimal("3.75")
            cached_rate = Decimal("0.075")
        else:
            input_rate = Decimal("1.50")
            output_rate = Decimal("7.50")
            cached_rate = Decimal("0.15")
        search_cost = Decimal(search_queries) * Decimal("0.014")
    elif spec.provider == "deepseek":
        input_rate, output_rate, cached_rate = _deepseek_rates(when)
        search_cost = Decimal("0")
    elif spec.provider == "anthropic":
        input_rate, output_rate = ANTHROPIC_MODEL_RATES.get(
            spec.model,
            (Decimal("2.00"), Decimal("10.00")),
        )
        cached_rate = input_rate
        search_cost = Decimal("0")
    elif spec.provider == "kimi":
        if spec.model not in KIMI_MODEL_RATES:
            raise ValueError(f"Unsupported provider pricing: kimi {spec.model}")
        input_rate, output_rate, cached_rate = KIMI_MODEL_RATES[spec.model]
        search_cost = Decimal("0")
    elif spec.provider == "openai":
        input_rate = Decimal("2.00")
        output_rate = Decimal("12.00")
        cached_rate = input_rate
        search_cost = Decimal("0")
    else:
        raise ValueError(f"Unsupported provider pricing: {spec.provider}")

    token_cost = (
        (Decimal(uncached) * input_rate)
        + (Decimal(cached) * cached_rate)
        + (Decimal(output_tokens) * output_rate)
    ) / Decimal("1000000")

    return (token_cost + search_cost).quantize(Decimal("0.00000001"))


# Sample instants for DeepSeek's two price windows (a weekday peak hour and
# an off-peak hour), so an upper bound never depends on when it is computed.
_DEEPSEEK_PEAK_SAMPLE = datetime(2026, 1, 5, 2, tzinfo=timezone.utc)
_DEEPSEEK_OFFPEAK_SAMPLE = datetime(2026, 1, 4, 12, tzinfo=timezone.utc)


def max_input_tokens_for(*texts: str) -> int:
    """A safe upper bound on the input tokens of these texts: their UTF-8
    byte length (BPE tokenizers emit at most one token per byte)."""
    return sum(len(str(text or "").encode("utf-8")) for text in texts)


# Upper bound of input tokens per image in the pre-call cost bound. DeepSeek
# documents at most 1024 tokens per image, billed as input tokens (vision
# guide). Other providers have no documented cap in this catalog, so they use
# a deliberately larger conservative bound.
MAX_INPUT_TOKENS_PER_IMAGE: dict[str, int] = {"deepseek": 1024}
DEFAULT_MAX_INPUT_TOKENS_PER_IMAGE = 2048


def max_input_tokens_per_image(spec: ModelSpec) -> int:
    return MAX_INPUT_TOKENS_PER_IMAGE.get(
        spec.provider,
        DEFAULT_MAX_INPUT_TOKENS_PER_IMAGE,
    )


def max_cost_usd(
    *,
    spec: ModelSpec,
    input_tokens: int,
    output_tokens: int | None = None,
    at: datetime | None = None,
    image_count: int = 0,
) -> Decimal:
    """Conservative maximum cost of one call before it is made.

    Uses the role's ``max_output_tokens`` (which includes reasoning tokens
    for the providers that count them there) unless given, no cache
    discount, and the highest rate the provider can apply: for DeepSeek the
    larger of its peak and off-peak prices. Each image adds
    :func:`max_input_tokens_per_image` input tokens. It is an estimate from the
    catalog's list prices, not a provider guarantee.
    """
    if image_count < 0:
        raise ValueError("image_count cannot be negative")
    input_tokens = int(input_tokens) + int(image_count) * max_input_tokens_per_image(spec)
    outputs = int(spec.max_output_tokens if output_tokens is None else output_tokens)
    if spec.provider == "deepseek":
        return max(
            estimate_cost_usd(spec=spec, input_tokens=input_tokens, output_tokens=outputs, at=sample)
            for sample in (_DEEPSEEK_PEAK_SAMPLE, _DEEPSEEK_OFFPEAK_SAMPLE)
        )
    return estimate_cost_usd(spec=spec, input_tokens=input_tokens, output_tokens=outputs, at=at)
