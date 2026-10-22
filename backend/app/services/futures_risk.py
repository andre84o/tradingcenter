"""Futures Risk Guard (phase C): pure, runs before every futures PAPER order.

docs/okx-futures-long-short.md, "Risk Guard (futures)".

* Risk-increasing orders (OPEN/INCREASE) must pass every check: the
  execution flag, the operator's agent permission (phase B), agent status and
  lifecycle, solvency, complete contract terms, fresh mark/quote/book and FX,
  leverage, the permission's notional and margin-utilization caps, combined
  gross exposure against the common equity base, the colony guards, the
  liquidation distance, a stress move and enough depth to close the
  resulting position. The engine's own simulation is used as a dry run so
  the guard and the execution can never disagree about the numbers.
* Risk-reducing orders (REDUCE/CLOSE, liquidation) are never blocked by
  permission, flags, deficit or exposure. They only need a real book no
  older than ``reduce_max_quote_age_seconds`` and a valid FX quote;
  otherwise they are deferred (``reduce_deferred_no_fresh_quote``), never
  filled at an invented price.

An approved decision always carries ``approved_contracts`` equal to the
requested contracts: the guard approves or refuses, it never resizes.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.domain.futures_paper import (
    FuturesAccountState,
    FuturesContractTerms,
    FuturesExecutionError,
    FuturesFillResult,
    FuturesOrderRequest,
    FuturesPositionState,
    FuturesQuote,
    FuturesRiskDecision,
    FxQuote,
)
from app.domain.trading import (
    REDUCING_EFFECTS,
    MarketType,
    PositionSide,
)
from app.services.paper_futures import (
    base_quantity,
    fx_debit_to_usd,
    fx_to_usd,
    margin_health,
    simulate_book_fill,
    simulate_futures_order,
)
from app.services.trading_permissions import (
    FUTURES_LEVERAGE_HARD_CAP,
    AgentTradingPermissions,
    evaluate_trading_permission,
    is_futures_symbol,
)

FUTURES_RISK_POLICY_VERSION = "futures-risk-guard-v1"
ZERO = Decimal("0")
ONE = Decimal("1")
BPS = Decimal("10000")
MAX_CLOCK_SKEW_SECONDS = Decimal("5")
# Same consistency limit as the adapter's assess_market_quality.
MAX_MARK_MID_DIVERGENCE_BPS = Decimal("100")
DEFERRABLE_REDUCE_CODES = frozenset({
    "market_data_stale",
    "market_data_from_future",
    "market_data_missing",
    "fx_stale",
    "fx_from_future",
    "fx_invalid",
    "fx_currency_mismatch",
    "fx_identity_required",
    "fx_depeg",
    "fx_spread_too_wide",
    "invalid_quote",
    "crossed_quote",
    "crossed_book",
})


@dataclass(frozen=True)
class FuturesRiskLimits:
    """Operator limits for futures PAPER risk (the service fills them from settings)."""

    execution_enabled: bool = False
    # Σ spot value + Σ futures notional ≤ multiple × equity. 1.0: leverage
    # saves margin, it does not raise exposure above the spot limit.
    max_gross_exposure_multiple: Decimal = Decimal("1.0")
    min_liquidation_distance_pct: Decimal = Decimal("0.20")
    stress_move_pct: Decimal = Decimal("0.10")
    market_max_age_seconds: Decimal = Decimal("10")
    reduce_max_quote_age_seconds: Decimal = Decimal("30")
    fx_max_age_seconds: Decimal = Decimal("15")
    max_book_participation: Decimal = Decimal("0.25")
    # 0 disables a colony guard, as for SPOT (COLONY_MAX_* settings).
    colony_max_total_exposure_pct: Decimal = ZERO
    colony_max_daily_loss_pct: Decimal = ZERO

    def __post_init__(self) -> None:
        if not ZERO < self.max_gross_exposure_multiple <= FUTURES_LEVERAGE_HARD_CAP:
            raise ValueError("max_gross_exposure_multiple outside (0, 3]")
        if not ZERO <= self.min_liquidation_distance_pct < ONE:
            raise ValueError("min_liquidation_distance_pct outside [0, 1)")
        if not ZERO <= self.stress_move_pct < ONE:
            raise ValueError("stress_move_pct outside [0, 1)")
        for name in (
            "market_max_age_seconds",
            "reduce_max_quote_age_seconds",
            "fx_max_age_seconds",
        ):
            if getattr(self, name) <= ZERO:
                raise ValueError(f"{name} must be positive")
        if not ZERO < self.max_book_participation <= ONE:
            raise ValueError("max_book_participation outside (0, 1]")
        for name in ("colony_max_total_exposure_pct", "colony_max_daily_loss_pct"):
            if not ZERO <= getattr(self, name) <= ONE:
                raise ValueError(f"{name} outside [0, 1]")

    def snapshot(self) -> dict[str, Any]:
        return {
            "execution_enabled": self.execution_enabled,
            "max_gross_exposure_multiple": str(self.max_gross_exposure_multiple),
            "min_liquidation_distance_pct": str(self.min_liquidation_distance_pct),
            "stress_move_pct": str(self.stress_move_pct),
            "market_max_age_seconds": str(self.market_max_age_seconds),
            "reduce_max_quote_age_seconds": str(self.reduce_max_quote_age_seconds),
            "fx_max_age_seconds": str(self.fx_max_age_seconds),
            "max_book_participation": str(self.max_book_participation),
            "colony_max_total_exposure_pct": str(self.colony_max_total_exposure_pct),
            "colony_max_daily_loss_pct": str(self.colony_max_daily_loss_pct),
        }


@dataclass(frozen=True, kw_only=True)
class FuturesRiskContext:
    request: FuturesOrderRequest
    permissions: AgentTradingPermissions
    limits: FuturesRiskLimits
    agent_status: str
    lifecycle_state: str
    execution_halted: bool
    account: FuturesAccountState
    position: FuturesPositionState | None
    # Market value of the agent's spot positions (USD).
    spot_market_value_usd: Decimal
    # Unrealized PnL of ALL the agent's futures positions (USD).
    futures_unrealized_pnl_usd: Decimal
    # Notional of the agent's OTHER futures positions (USD).
    futures_notional_usd: Decimal
    colony_total_exposure_usd: Decimal
    colony_start_equity_usd: Decimal
    colony_current_equity_usd: Decimal
    terms: FuturesContractTerms | None
    terms_error: str | None
    quote: FuturesQuote | None
    fx: FxQuote | None
    now: datetime


def _s(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "value") and isinstance(getattr(value, "value"), str):
        return value.value
    return str(value)


def agent_equity_usd(context: FuturesRiskContext) -> Decimal:
    """``cash − deficit + Σ spot value + Σ futures unrealized``; never notional."""
    return (
        context.account.cash_usd
        - context.account.deficit_usd
        + context.spot_market_value_usd
        + context.futures_unrealized_pnl_usd
    )


def _age(now: datetime, at: datetime | None) -> Decimal | None:
    if at is None or at.tzinfo is None:
        return None
    return Decimal(str((now - at).total_seconds()))


def _fresh(age: Decimal | None, max_age: Decimal) -> bool:
    return age is not None and -MAX_CLOCK_SKEW_SECONDS <= age <= max_age


class _Checks:
    def __init__(self, context: FuturesRiskContext) -> None:
        self.context = context
        self.checks: dict[str, Any] = {
            "policy_version": FUTURES_RISK_POLICY_VERSION,
            "limits": context.limits.snapshot(),
            "request": {
                "agent_id": str(context.request.agent_id),
                "symbol": context.request.symbol,
                "side": context.request.side.value,
                "effect": context.request.effect.value,
                "contracts": str(context.request.contracts),
                "leverage": str(context.request.leverage),
                "max_book_participation": str(context.request.max_book_participation),
                "liquidation": context.request.liquidation,
            },
            "now": context.now.isoformat(),
        }

    def add(self, name: str, passed: bool, **inputs: Any) -> bool:
        self.checks[name] = {
            "passed": passed,
            **{key: _s(value) for key, value in inputs.items()},
        }
        return passed

    def decide(self, approved: bool, reason: str) -> FuturesRiskDecision:
        self.checks["decision"] = {"approved": approved, "reason": reason}
        return FuturesRiskDecision(
            approved=approved,
            reason=reason,
            approved_contracts=self.context.request.contracts if approved else ZERO,
            checks=self.checks,
        )


def _dry_run_summary(result: FuturesFillResult) -> dict[str, Any]:
    after = result.position_after
    return {
        "passed": True,
        "filled_contracts": str(result.filled_contracts),
        "requested_contracts": str(result.requested_contracts),
        "avg_fill_price": str(result.avg_fill_price),
        "notional_usd": str(result.notional_usd),
        "fee_usd": str(result.fee_usd),
        "margin_reserved_usd": str(result.margin_reserved_usd),
        "margin_released_usd": str(result.margin_released_usd),
        "cash_delta_usd": str(result.cash_delta_usd),
        "deficit_delta_usd": str(result.deficit_delta_usd),
        "position_after_contracts": str(after.contracts) if after else "0",
        "liquidation_price_after": _s(result.liquidation_price_after),
        "maintenance_margin_after_usd": _s(result.maintenance_margin_after_usd),
    }


def _evaluate_reduce(context: FuturesRiskContext, c: _Checks) -> FuturesRiskDecision:
    request = context.request
    position = context.position
    permission = evaluate_trading_permission(
        context.permissions,
        market_type=MarketType.FUTURES,
        position_side=request.side,
        symbol=request.symbol,
        reduces_exposure=True,
    )
    c.add("permission", permission.allowed, reason=permission.reason)
    if not permission.allowed:
        return c.decide(False, permission.reason)
    if not c.add(
        "open_position",
        position is not None and position.contracts > ZERO,
        position_contracts=position.contracts if position else ZERO,
    ):
        return c.decide(False, "no_open_position")
    if not c.add(
        "contract_terms",
        context.terms is not None,
        terms_error=context.terms_error,
    ):
        return c.decide(False, "reduce_deferred_contract_terms_missing")
    terms = context.terms
    assert terms is not None
    quote, fx = context.quote, context.fx
    max_age = context.limits.reduce_max_quote_age_seconds
    book_age = _age(context.now, quote.book_observed_at) if quote else None
    quote_age = _age(context.now, quote.quote_observed_at) if quote else None
    book_ok = (
        quote is not None
        and _fresh(book_age, max_age)
        and _fresh(quote_age, max_age)
    )
    c.add(
        "reduce_book_fresh",
        book_ok,
        book_age_seconds=book_age,
        quote_age_seconds=quote_age,
        max_age_seconds=max_age,
    )
    if not book_ok:
        return c.decide(False, "reduce_deferred_no_fresh_quote")
    fx_error: str | None = None
    if fx is None:
        fx_error = "fx_missing"
    else:
        try:
            fx_to_usd(
                -ONE,
                fx,
                settle_currency=terms.settle_currency,
                now=context.now,
                max_age_seconds=context.limits.fx_max_age_seconds,
            )
        except FuturesExecutionError as exc:
            fx_error = exc.code
    c.add("fx", fx_error is None, error=fx_error)
    if fx_error is not None:
        return c.decide(False, "reduce_deferred_no_fresh_quote")
    assert quote is not None and fx is not None
    try:
        result = simulate_futures_order(
            position,
            context.account,
            request,
            terms,
            quote,
            fx,
            now=context.now,
            fx_max_age_seconds=context.limits.fx_max_age_seconds,
            quote_max_age_seconds=max_age,
        )
    except FuturesExecutionError as exc:
        c.add("dry_run", False, error=exc.code, message=str(exc))
        if exc.code == "no_liquidity":
            return c.decide(False, "reduce_deferred_no_liquidity")
        if exc.code in DEFERRABLE_REDUCE_CODES:
            return c.decide(False, "reduce_deferred_no_fresh_quote")
        return c.decide(False, exc.code)
    c.checks["dry_run"] = _dry_run_summary(result)
    return c.decide(True, "reduce_approved")


def _stressed_quote(quote: FuturesQuote, side: PositionSide, move: Decimal) -> FuturesQuote:
    factor = ONE - move if side is PositionSide.LONG else ONE + move
    return replace(quote, mark=quote.mark * factor)


def _evaluate_add(context: FuturesRiskContext, c: _Checks) -> FuturesRiskDecision:
    request = context.request
    limits = context.limits
    account = context.account
    now = context.now

    if not c.add("execution_enabled", limits.execution_enabled):
        return c.decide(False, "futures_execution_disabled")

    # Permission without the size first, so a missing right is the reason
    # even when the market data is also missing.
    pre = evaluate_trading_permission(
        context.permissions,
        market_type=MarketType.FUTURES,
        position_side=request.side,
        symbol=request.symbol,
        reduces_exposure=False,
        leverage=request.leverage,
        resulting_notional_usd=ZERO,
    )
    c.add("permission_precheck", pre.allowed, reason=pre.reason)
    if not pre.allowed:
        return c.decide(False, pre.reason)

    if not c.add("agent_active", context.agent_status == "active", agent_status=context.agent_status):
        return c.decide(False, "agent_not_active")
    if not c.add("execution_not_halted", not context.execution_halted):
        return c.decide(False, "execution_halted")
    lifecycle = str(context.lifecycle_state or "").strip().upper()
    if not c.add("lifecycle_active", lifecycle == "ACTIVE", lifecycle_state=lifecycle):
        return c.decide(False, "lifecycle_no_futures_entry")
    if not c.add("solvent", account.deficit_usd <= ZERO, deficit_usd=account.deficit_usd):
        return c.decide(False, "insolvent")

    terms = context.terms
    if not c.add("contract_terms", terms is not None, terms_error=context.terms_error):
        return c.decide(False, context.terms_error or "contract_terms_missing")
    assert terms is not None
    if not c.add(
        "funding_model_known",
        terms.funding_model in {"periodic", "none"},
        funding_model=terms.funding_model,
    ):
        return c.decide(False, "funding_model_unknown")

    quote, fx = context.quote, context.fx
    if not c.add("market_data_present", quote is not None):
        return c.decide(False, "market_data_missing")
    if not c.add("fx_present", fx is not None):
        return c.decide(False, "fx_missing")
    assert quote is not None and fx is not None
    max_age = limits.market_max_age_seconds
    mark_age = _age(now, quote.mark_observed_at)
    quote_age = _age(now, quote.quote_observed_at)
    book_age = _age(now, quote.book_observed_at)
    fresh = _fresh(mark_age, max_age) and _fresh(quote_age, max_age) and _fresh(book_age, max_age)
    c.add(
        "market_data_fresh",
        fresh,
        mark_age_seconds=mark_age,
        quote_age_seconds=quote_age,
        book_age_seconds=book_age,
        max_age_seconds=max_age,
    )
    if not fresh:
        return c.decide(False, "market_data_stale")
    divergence = None
    if quote.bid > ZERO and quote.ask >= quote.bid and quote.mark > ZERO:
        mid = (quote.bid + quote.ask) / 2
        divergence = abs(quote.mark - mid) / mid * BPS
    if not c.add(
        "mark_mid_divergence",
        divergence is not None and divergence <= MAX_MARK_MID_DIVERGENCE_BPS,
        divergence_bps=divergence,
        max_bps=MAX_MARK_MID_DIVERGENCE_BPS,
    ):
        return c.decide(False, "mark_mid_divergence")
    try:
        fx_to_usd(
            -ONE, fx, settle_currency=terms.settle_currency, now=now,
            max_age_seconds=limits.fx_max_age_seconds,
        )
    except FuturesExecutionError as exc:
        c.add("fx_valid", False, error=exc.code)
        return c.decide(False, exc.code)
    c.add("fx_valid", True, currency=fx.currency, observed_at=fx.observed_at)

    if not c.add(
        "book_participation",
        request.max_book_participation <= limits.max_book_participation,
        requested=request.max_book_participation,
        limit=limits.max_book_participation,
    ):
        return c.decide(False, "book_participation_above_limit")

    try:
        result = simulate_futures_order(
            context.position,
            account,
            request,
            terms,
            quote,
            fx,
            now=now,
            fx_max_age_seconds=limits.fx_max_age_seconds,
            quote_max_age_seconds=max_age,
        )
    except FuturesExecutionError as exc:
        c.add("dry_run", False, error=exc.code, message=str(exc))
        return c.decide(False, exc.code)
    c.checks["dry_run"] = _dry_run_summary(result)
    if not c.add(
        "entry_depth",
        result.filled_contracts == request.contracts,
        filled_contracts=result.filled_contracts,
        requested_contracts=request.contracts,
    ):
        # The checks below would understate an order the book cannot fill.
        return c.decide(False, "insufficient_entry_depth")
    after = result.position_after
    assert after is not None

    price_for_notional = max(quote.mark, result.avg_fill_price)
    resulting_notional_usd, _ = fx_debit_to_usd(
        price_for_notional * base_quantity(terms, after.contracts),
        fx,
        settle_currency=terms.settle_currency,
        now=now,
        max_age_seconds=limits.fx_max_age_seconds,
    )
    permission = evaluate_trading_permission(
        context.permissions,
        market_type=MarketType.FUTURES,
        position_side=request.side,
        symbol=request.symbol,
        reduces_exposure=False,
        leverage=request.leverage,
        resulting_notional_usd=resulting_notional_usd,
    )
    c.add(
        "permission",
        permission.allowed,
        reason=permission.reason,
        resulting_notional_usd=resulting_notional_usd,
        max_position_notional_usd=context.permissions.max_position_notional_usd,
        leverage=request.leverage,
        max_leverage=context.permissions.max_leverage,
    )
    if not permission.allowed:
        return c.decide(False, permission.reason)

    equity = agent_equity_usd(context)
    if not c.add(
        "equity_positive",
        equity > ZERO,
        equity_usd=equity,
        cash_usd=account.cash_usd,
        deficit_usd=account.deficit_usd,
        spot_market_value_usd=context.spot_market_value_usd,
        futures_unrealized_pnl_usd=context.futures_unrealized_pnl_usd,
    ):
        return c.decide(False, "no_equity")

    cap = context.permissions.max_margin_utilization_pct
    utilization = (account.reserved_margin_usd + result.margin_reserved_usd) / equity
    if not c.add(
        "margin_utilization",
        cap is not None and utilization <= cap,
        reserved_margin_usd=account.reserved_margin_usd,
        margin_add_usd=result.margin_reserved_usd,
        equity_usd=equity,
        utilization=utilization,
        cap=cap,
    ):
        return c.decide(False, "margin_utilization_above_permission")

    gross = (
        context.spot_market_value_usd
        + context.futures_notional_usd
        + resulting_notional_usd
    )
    gross_limit = limits.max_gross_exposure_multiple * equity
    if not c.add(
        "gross_exposure",
        gross <= gross_limit,
        spot_market_value_usd=context.spot_market_value_usd,
        other_futures_notional_usd=context.futures_notional_usd,
        resulting_notional_usd=resulting_notional_usd,
        gross_exposure_usd=gross,
        limit_usd=gross_limit,
        multiple=limits.max_gross_exposure_multiple,
    ):
        return c.decide(False, "gross_exposure_limit")

    start, current = context.colony_start_equity_usd, context.colony_current_equity_usd
    daily_loss_pct = (
        ZERO if start <= ZERO else max(ZERO, start - current) / start
    )
    if not c.add(
        "colony_daily_loss",
        not (
            limits.colony_max_daily_loss_pct > ZERO
            and daily_loss_pct >= limits.colony_max_daily_loss_pct
        ),
        colony_start_equity_usd=start,
        colony_current_equity_usd=current,
        daily_loss_pct=daily_loss_pct,
        limit_pct=limits.colony_max_daily_loss_pct,
    ):
        return c.decide(False, "colony_daily_loss_guard")
    colony_projected = max(ZERO, context.colony_total_exposure_usd) + result.notional_usd
    colony_allowed = current * limits.colony_max_total_exposure_pct
    if not c.add(
        "colony_total_exposure",
        not (
            limits.colony_max_total_exposure_pct > ZERO
            and (current <= ZERO or colony_projected > colony_allowed)
        ),
        colony_total_exposure_usd=context.colony_total_exposure_usd,
        order_notional_usd=result.notional_usd,
        projected_usd=colony_projected,
        allowed_usd=colony_allowed,
        limit_pct=limits.colony_max_total_exposure_pct,
    ):
        return c.decide(False, "colony_total_exposure_guard")

    liquidation_price = result.liquidation_price_after
    if liquidation_price is None:
        distance = None
        distance_ok = True
    else:
        if request.side is PositionSide.LONG:
            distance = (quote.mark - liquidation_price) / quote.mark
        else:
            distance = (liquidation_price - quote.mark) / quote.mark
        distance_ok = distance >= limits.min_liquidation_distance_pct
    if not c.add(
        "liquidation_distance",
        distance_ok,
        mark=quote.mark,
        liquidation_price=liquidation_price,
        distance_pct=distance,
        min_distance_pct=limits.min_liquidation_distance_pct,
    ):
        return c.decide(False, "liquidation_distance_too_small")

    stressed = _stressed_quote(quote, request.side, limits.stress_move_pct)
    try:
        stress = margin_health(
            after,
            terms,
            stressed,
            fx,
            now=now,
            fx_max_age_seconds=limits.fx_max_age_seconds,
            mark_max_age_seconds=max_age,
        )
    except FuturesExecutionError as exc:
        c.add("stress_test", False, error=exc.code)
        return c.decide(False, exc.code)
    if not c.add(
        "stress_test",
        not stress.liquidatable,
        stress_move_pct=limits.stress_move_pct,
        stressed_mark=stressed.mark,
        equity_usd=stress.equity_usd,
        maintenance_margin_usd=stress.maintenance_margin_usd,
        health_ratio=stress.health_ratio,
    ):
        return c.decide(False, "stress_test_liquidation")

    close_levels = (
        tuple(sorted(quote.bids, key=lambda level: level.price, reverse=True))
        if request.side is PositionSide.LONG
        else tuple(sorted(quote.asks, key=lambda level: level.price))
    )
    close_filled, _, _ = simulate_book_fill(
        close_levels,
        after.contracts,
        lot_size=terms.lot_size,
        max_participation=limits.max_book_participation,
    )
    if not c.add(
        "close_depth",
        close_filled >= after.contracts,
        resulting_contracts=after.contracts,
        closable_contracts=close_filled,
        max_book_participation=limits.max_book_participation,
    ):
        return c.decide(False, "insufficient_close_depth")

    return c.decide(True, "futures_risk_approved")


def evaluate_futures_risk(context: FuturesRiskContext) -> FuturesRiskDecision:
    """Approve or refuse one futures PAPER order; pure and deterministic."""
    c = _Checks(context)
    request = context.request
    if not c.add(
        "agent_match",
        request.agent_id == context.account.agent_id
        and str(request.agent_id) == str(context.permissions.agent_id),
    ):
        return c.decide(False, "agent_mismatch")
    if not c.add("futures_symbol", is_futures_symbol(request.symbol), symbol=request.symbol):
        return c.decide(False, "spot_symbol_on_futures")
    if request.contracts <= ZERO:
        c.add("contracts_positive", False, contracts=request.contracts)
        return c.decide(False, "non_positive_quantity")
    if request.effect in REDUCING_EFFECTS:
        return _evaluate_reduce(context, c)
    return _evaluate_add(context, c)


__all__ = [
    "FUTURES_RISK_POLICY_VERSION",
    "FuturesRiskContext",
    "FuturesRiskLimits",
    "MAX_MARK_MID_DIVERGENCE_BPS",
    "agent_equity_usd",
    "evaluate_futures_risk",
]
