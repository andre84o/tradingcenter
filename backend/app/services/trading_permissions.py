"""Agent trading permissions: which markets, directions and instruments.

Permissions live in ``agent_trading_permissions`` (migration 107), owned by
the operator and outside ``agents.genome``. Genomes evolve, mutate and are
read by AI-assisted code; permissions never are. The check here takes no
genome and no AI output as input, so neither can widen what an agent may do.

An agent without a row keeps today's behaviour: SPOT, LONG, no futures.

docs/okx-futures-long-short.md, "Agent trading permissions".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

from app.domain.trading import MarketType, PositionSide

PERMISSIONS_POLICY_VERSION = "agent-trading-permissions-v1"
# Same ceiling as the CHECK in migration 107. Raising it needs a migration
# and an explicit decision, never a configuration change.
FUTURES_LEVERAGE_HARD_CAP = Decimal("3")
ONE = Decimal("1")
ZERO = Decimal("0")


class TradingPermissionError(ValueError):
    pass


def is_futures_symbol(symbol: str) -> bool:
    """Futures symbols carry a ``:KIND`` suffix, e.g. ``BTC/USD:XPERP``."""
    text = str(symbol or "")
    return ":" in text and text == text.strip() and bool(text)


def _decimal(value: Any, *, name: str) -> Decimal | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise TradingPermissionError(f"invalid {name}") from exc
    if not parsed.is_finite():
        raise TradingPermissionError(f"invalid {name}")
    return parsed


def _enum_set(values: Iterable[Any], enum: type, *, name: str) -> frozenset:
    try:
        return frozenset(enum(str(value).strip().upper()) for value in values)
    except ValueError as exc:
        raise TradingPermissionError(f"invalid {name}") from exc


@dataclass(frozen=True)
class AgentTradingPermissions:
    agent_id: str
    futures_enabled: bool = False
    allowed_market_types: frozenset[MarketType] = frozenset({MarketType.SPOT})
    allowed_directions: frozenset[PositionSide] = frozenset({PositionSide.LONG})
    allowed_futures_symbols: frozenset[str] = frozenset()
    max_leverage: Decimal = ONE
    max_position_notional_usd: Decimal | None = None
    max_margin_utilization_pct: Decimal | None = None
    version: int = 0
    source: str = "default"

    def __post_init__(self) -> None:
        if not self.allowed_market_types:
            raise TradingPermissionError("allowed_market_types is empty")
        if not self.allowed_directions:
            raise TradingPermissionError("allowed_directions is empty")
        if not ONE <= self.max_leverage <= FUTURES_LEVERAGE_HARD_CAP:
            raise TradingPermissionError(
                "max_leverage outside 1..FUTURES_LEVERAGE_HARD_CAP"
            )
        if (
            PositionSide.SHORT in self.allowed_directions
            and MarketType.FUTURES not in self.allowed_market_types
        ):
            raise TradingPermissionError("SHORT requires FUTURES")
        for symbol in self.allowed_futures_symbols:
            if not is_futures_symbol(symbol):
                raise TradingPermissionError(
                    f"not a futures symbol: {symbol}"
                )
        if self.futures_enabled and (
            MarketType.FUTURES not in self.allowed_market_types
            or not self.allowed_futures_symbols
            or self.max_position_notional_usd is None
            or self.max_margin_utilization_pct is None
        ):
            raise TradingPermissionError(
                "futures_enabled requires FUTURES, symbols, a notional cap "
                "and a margin utilization cap"
            )
        if (
            self.max_position_notional_usd is not None
            and self.max_position_notional_usd <= ZERO
        ):
            raise TradingPermissionError("max_position_notional_usd <= 0")
        if self.max_margin_utilization_pct is not None and not (
            ZERO < self.max_margin_utilization_pct <= ONE
        ):
            raise TradingPermissionError(
                "max_margin_utilization_pct outside (0, 1]"
            )

    def snapshot(self) -> dict[str, Any]:
        return {
            "policy_version": PERMISSIONS_POLICY_VERSION,
            "agent_id": self.agent_id,
            "source": self.source,
            "version": self.version,
            "futures_enabled": self.futures_enabled,
            "allowed_market_types": sorted(
                item.value for item in self.allowed_market_types
            ),
            "allowed_directions": sorted(
                item.value for item in self.allowed_directions
            ),
            "allowed_futures_symbols": sorted(self.allowed_futures_symbols),
            "max_leverage": str(self.max_leverage),
            "max_position_notional_usd": (
                str(self.max_position_notional_usd)
                if self.max_position_notional_usd is not None
                else None
            ),
            "max_margin_utilization_pct": (
                str(self.max_margin_utilization_pct)
                if self.max_margin_utilization_pct is not None
                else None
            ),
        }


def default_permissions(agent_id: Any) -> AgentTradingPermissions:
    """Today's behaviour for every agent without a permissions row."""
    return AgentTradingPermissions(agent_id=str(agent_id))


def permissions_from_row(
    agent_id: Any,
    row: Mapping[str, Any] | None,
) -> AgentTradingPermissions:
    """Parse a row; a missing row is the SPOT/LONG default.

    A malformed row raises instead of silently falling back, so a broken
    permission record blocks rather than widens.
    """
    if row is None:
        return default_permissions(agent_id)
    if str(row.get("agent_id")) != str(agent_id):
        raise TradingPermissionError("permission row agent mismatch")
    return AgentTradingPermissions(
        agent_id=str(agent_id),
        futures_enabled=row.get("futures_enabled") is True,
        allowed_market_types=_enum_set(
            row.get("allowed_market_types") or (),
            MarketType,
            name="allowed_market_types",
        ),
        allowed_directions=_enum_set(
            row.get("allowed_directions") or (),
            PositionSide,
            name="allowed_directions",
        ),
        allowed_futures_symbols=frozenset(
            str(item) for item in row.get("allowed_futures_symbols") or ()
        ),
        max_leverage=_decimal(row.get("max_leverage"), name="max_leverage")
        or ONE,
        max_position_notional_usd=_decimal(
            row.get("max_position_notional_usd"),
            name="max_position_notional_usd",
        ),
        max_margin_utilization_pct=_decimal(
            row.get("max_margin_utilization_pct"),
            name="max_margin_utilization_pct",
        ),
        version=int(row.get("version") or 0),
        source="agent_trading_permissions",
    )


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str
    snapshot: dict[str, Any] = field(default_factory=dict)


def evaluate_trading_permission(
    permissions: AgentTradingPermissions,
    *,
    market_type: MarketType,
    position_side: PositionSide,
    symbol: str,
    reduces_exposure: bool,
    leverage: Decimal | None = None,
    resulting_notional_usd: Decimal | None = None,
) -> PermissionDecision:
    """May this agent place this order?

    Reducing or closing an existing position is always allowed for the
    position's own market and side: a revoked permission must never trap an
    agent in an open position. Everything that adds exposure must match the
    permission record exactly.
    """
    snapshot = {
        "permissions": permissions.snapshot(),
        "request": {
            "market_type": market_type.value,
            "position_side": position_side.value,
            "symbol": symbol,
            "reduces_exposure": reduces_exposure,
            "leverage": str(leverage) if leverage is not None else None,
            "resulting_notional_usd": (
                str(resulting_notional_usd)
                if resulting_notional_usd is not None
                else None
            ),
        },
    }

    def decide(allowed: bool, reason: str) -> PermissionDecision:
        return PermissionDecision(allowed, reason, snapshot)

    if market_type is MarketType.SPOT:
        if position_side is not PositionSide.LONG:
            return decide(False, "spot_short_not_supported")
        if is_futures_symbol(symbol):
            return decide(False, "futures_symbol_on_spot")
        if reduces_exposure:
            return decide(True, "reduce_allowed")
        if MarketType.SPOT not in permissions.allowed_market_types:
            return decide(False, "market_type_not_allowed")
        return decide(True, "spot_long_allowed")

    if not is_futures_symbol(symbol):
        return decide(False, "spot_symbol_on_futures")
    if reduces_exposure:
        return decide(True, "reduce_allowed")
    if not permissions.futures_enabled:
        return decide(False, "futures_not_enabled")
    if MarketType.FUTURES not in permissions.allowed_market_types:
        return decide(False, "market_type_not_allowed")
    if position_side not in permissions.allowed_directions:
        return decide(False, "direction_not_allowed")
    if symbol not in permissions.allowed_futures_symbols:
        return decide(False, "instrument_not_allowed")
    if leverage is None or resulting_notional_usd is None:
        return decide(False, "futures_risk_inputs_missing")
    if leverage < ONE:
        return decide(False, "leverage_below_one")
    if leverage > min(permissions.max_leverage, FUTURES_LEVERAGE_HARD_CAP):
        return decide(False, "leverage_above_permission")
    assert permissions.max_position_notional_usd is not None
    if resulting_notional_usd > permissions.max_position_notional_usd:
        return decide(False, "notional_above_permission")
    return decide(True, "futures_allowed")


__all__ = [
    "AgentTradingPermissions",
    "FUTURES_LEVERAGE_HARD_CAP",
    "PERMISSIONS_POLICY_VERSION",
    "PermissionDecision",
    "TradingPermissionError",
    "default_permissions",
    "evaluate_trading_permission",
    "is_futures_symbol",
    "permissions_from_row",
]
