from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.models import TradeAction
from app.services.feature_history_contract import (
    FeatureHistoryContractError,
    history_requirement_manifest,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.research_feature_engine import (
    HISTORY_FEATURE_MODES,
)
from app.services.paper_research_exits import paper_atr_trail
from app.services.strategy_registry import (
    RESEARCH_RULE_SPEC_V1,
    get_strategy_definition,
    research_entry_risk_for_genome,
    research_max_hold_minutes_for_genome,
)



ACTIVATION_STATE_MACHINE_VERSION = "activation-state-machine-v1"

PENDING = "PENDING"
ACTIVE = "ACTIVE"
DRAINING = "DRAINING"
SUSPENDED = "SUSPENDED"
REVOKED = "REVOKED"

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    PENDING: frozenset({ACTIVE}),
    ACTIVE: frozenset({DRAINING, SUSPENDED, REVOKED}),
    SUSPENDED: frozenset({ACTIVE, REVOKED}),
    DRAINING: frozenset({REVOKED}),
    REVOKED: frozenset(),
}

_ENTRY_ACTIONS = {
    TradeAction.BUY,
}
_EXIT_ACTIONS = {
    TradeAction.SELL,
    TradeAction.CLOSE,
}


class PaperActivationError(RuntimeError):
    pass


@dataclass(frozen=True)
class ActivationAuthority:
    status: str
    allow_new_entries: bool
    allow_exits: bool
    execution_authority: bool


def autonomous_trader_protected(agent_id: Any) -> bool:
    """Whether the global Champion flow must leave this agent alone."""
    from app.config import get_settings

    settings = get_settings()
    if not getattr(settings, "agent1_autonomous_trader_enabled", False):
        return False
    configured = str(
        getattr(settings, "agent1_autonomous_trader_agent_id", "") or ""
    ).strip().lower()
    return bool(configured) and str(agent_id).strip().lower() == configured


def normalize_activation_status(value: Any) -> str:
    return str(value or "").strip().upper()


def validate_activation_transition(
    *,
    from_status: str,
    to_status: str,
) -> None:
    current = normalize_activation_status(from_status)
    target = normalize_activation_status(to_status)
    if target not in _ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise PaperActivationError(
            f"Invalid Champion PAPER activation transition: "
            f"{current or 'NONE'} -> {target or 'NONE'}"
        )


def activation_authority(status: Any) -> ActivationAuthority:
    normalized = normalize_activation_status(status)
    return ActivationAuthority(
        status=normalized,
        allow_new_entries=normalized == ACTIVE,
        # Exit authority remains available for safety while an agent is
        # draining or suspended. REVOKED should only happen after flat, but
        # allowing an exit signal here still fails safer if state drifts.
        allow_exits=normalized in {
            ACTIVE,
            DRAINING,
            SUSPENDED,
            REVOKED,
            PENDING,
        },
        execution_authority=normalized == ACTIVE,
    )


def paper_action_authorized(
    *,
    status: Any,
    action: TradeAction,
) -> tuple[bool, str]:
    authority = activation_authority(status)

    if action in _ENTRY_ACTIONS:
        if authority.allow_new_entries:
            return True, "activation_active"
        return False, (
            "champion_activation_not_active:"
            f"{authority.status or 'MISSING'}"
        )

    if action in _EXIT_ACTIONS:
        if authority.allow_exits:
            return True, "activation_exit_allowed"
        return False, (
            "champion_activation_exit_blocked:"
            f"{authority.status or 'MISSING'}"
        )

    return True, "activation_non_entry_action"


def paper_runtime_compatibility(
    *,
    genome: dict[str, Any],
    strategy_type: str,
) -> tuple[bool, list[str]]:
    """
    Validate capabilities that the current PAPER decision path can actually
    supply. This is intentionally stricter than historical/Shadow evaluation.
    """

    reasons: list[str] = []
    definition = get_strategy_definition(strategy_type)
    snapshot_strategy_type = str(
        genome.get("strategy_type") or ""
    ).strip()

    if (
        definition.strategy_type != "weighted_signal_v1"
        and snapshot_strategy_type != definition.strategy_type
    ):
        reasons.append("strategy_type_snapshot_mismatch")
    elif (
        snapshot_strategy_type
        and snapshot_strategy_type != definition.strategy_type
    ):
        reasons.append("strategy_type_snapshot_mismatch")

    if definition.strategy_type == RESEARCH_RULE_SPEC_V1.strategy_type:
        rule_spec = (
            genome.get("rule_spec")
            if isinstance(genome.get("rule_spec"), dict)
            else {}
        )
        required_features = [
            str(value)
            for value in (rule_spec.get("required_features") or [])
            if str(value).strip()
        ]
        if required_features:
            reasons.append("unresolved_required_features")

        # PAPER feature_history runtime exists. Detect declared
        # history/stateful adapters directly so an invalid history spec cannot
        # disappear from the aggregate requirement helper and accidentally look
        # runtime-safe.
        adapters = (
            rule_spec.get("feature_adapters")
            if isinstance(
                rule_spec.get("feature_adapters"),
                dict,
            )
            else {}
        )
        # Hypotheses are research artifacts, never PAPER activation evidence.
        if any(
            isinstance(spec, dict)
            and isinstance(spec.get("history_spec"), dict)
            and isinstance(spec["history_spec"].get("parameter_provenance"), dict)
            and spec["history_spec"]["parameter_provenance"].get("source")
            == "system_hypothesis"
            for spec in adapters.values()
        ):
            reasons.append("system_hypothesis_not_paper_supported")

        uses_history_mode = False
        for side in ("entry_rules", "exit_rules"):
            for rule in rule_spec.get(side) or []:
                if not isinstance(rule, dict):
                    continue
                feature = str(
                    rule.get("feature") or ""
                ).strip()
                raw_spec = adapters.get(feature)
                if not isinstance(raw_spec, dict):
                    continue
                mode = str(
                    raw_spec.get("mode") or ""
                ).strip().lower()
                if mode in HISTORY_FEATURE_MODES:
                    uses_history_mode = True
                    break
            if uses_history_mode:
                break

        if uses_history_mode:
            try:
                history_requirement_manifest(genome)
            except FeatureHistoryContractError:
                reasons.append("invalid_history_requirement")

    # PAPER runs exactly the ATR chandelier trail (paper_research_exits);
    # any other research exit policy is refused instead of silently trading
    # different exits than were validated.
    if genome.get("research_exit_policy") is not None:
        try:
            paper_atr_trail(genome)
        except ValueError as exc:
            reasons.append(
                str(exc)
                if str(exc).startswith("research_exit_policy")
                else "invalid_research_exit_policy"
            )
    # futures_risk (stop, trail, sizing) and two_sided are the futures
    # research engine's; SPOT PAPER runs neither, so a LONG futures genome
    # would trade without its validated stop and exits.
    if genome.get("futures_risk") is not None or genome.get("two_sided") is not None:
        reasons.append("futures_risk_not_paper_supported")
    # Risk Guard executes research_entry_risk for rule-spec Champions
    # (paper_research_exits); anywhere else it is refused.
    if genome.get("research_entry_risk") is not None:
        if definition.strategy_type != RESEARCH_RULE_SPEC_V1.strategy_type:
            reasons.append("research_entry_risk_not_paper_supported")
        else:
            try:
                risk = research_entry_risk_for_genome(genome)
                if risk["policy_version"] != "atr-entry-risk-v1":
                    reasons.append("research_structure_stop_not_paper_supported")
            except ValueError:
                reasons.append("invalid_research_entry_risk")
    if genome.get("research_max_hold_minutes") is not None:
        if definition.strategy_type != RESEARCH_RULE_SPEC_V1.strategy_type:
            reasons.append("research_max_hold_minutes_not_paper_supported")
        else:
            try:
                research_max_hold_minutes_for_genome(genome, default=1)
            except ValueError:
                reasons.append("invalid_research_max_hold_minutes")

    return not reasons, reasons


def champion_max_holding_minutes(
    *,
    genome: dict[str, Any],
    trading_style: str,
    day_max_hold_minutes: int,
    swing_max_hold_minutes: int,
) -> int:
    """PAPER maximum hold for an activated Champion.

    A research_rule_spec_v1 genome with ``research_max_hold_minutes`` holds
    for exactly what it was validated with; otherwise the genome's
    ``max_holding_minutes`` or the trading-style default, as before.
    """
    default = int(
        genome.get("max_holding_minutes")
        or (
            swing_max_hold_minutes
            if trading_style == "swing"
            else day_max_hold_minutes
        )
    )
    if (
        str(genome.get("strategy_type") or "")
        == RESEARCH_RULE_SPEC_V1.strategy_type
    ):
        return research_max_hold_minutes_for_genome(genome, default=default)
    return default


class PostgresPaperActivationRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for Champion PAPER Activation"
            )
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def ensure_pending_for_current_champion(
        self,
    ) -> dict[str, Any] | None:
        """
        Materialize the latest promoted/rollback Champion as PENDING only.

        This method never provisions an agent and never grants execution
        authority. Promotion evidence fingerprints are inherited verbatim.
        """

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("champion-paper-activation-v1",),
                    )
                    await cur.execute(
                        """
                        select
                          ch.*,
                          sv.lineage,
                          sv.version,
                          sv.strategy_type,
                          sv.config_snapshot
                        from public.champion_history ch
                        join public.strategy_versions sv
                          on sv.id = ch.strategy_version_id
                        order by ch.created_at desc, ch.id desc
                        limit 1
                        """
                    )
                    champion = await cur.fetchone()
                    if champion is None:
                        return None
                    champion = dict(champion)

                    action = str(champion["action"]).strip().lower()
                    if action == "seeded":
                        # The pre-activation incumbent is already an existing
                        # PAPER agent. v1 only materializes new promoted or
                        # rollback activations.
                        return None
                    if action not in {"promoted", "rollback"}:
                        raise PaperActivationError(
                            f"Unsupported Champion history action: {action}"
                        )

                    await cur.execute(
                        """
                        select *
                        from public.current_paper_strategy_activations
                        where champion_history_id = %s
                        limit 1
                        """,
                        (champion["id"],),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        return {
                            **dict(existing),
                            "created": False,
                        }

                    promotion_gate_decision_id: int | None = None
                    source_activation_id: int | None = None
                    source_seed_champion_history_id: int | None = None

                    if action == "promoted":
                        reason_details = (
                            champion.get("reason_details")
                            if isinstance(
                                champion.get("reason_details"),
                                dict,
                            )
                            else {}
                        )
                        raw_decision_id = reason_details.get(
                            "promotion_gate_decision_id"
                        )
                        if raw_decision_id is None:
                            raise PaperActivationError(
                                "Promoted Champion is missing exact "
                                "promotion_gate_decision_id provenance"
                            )
                        promotion_gate_decision_id = int(raw_decision_id)

                        await cur.execute(
                            """
                            select *
                            from public.promotion_gate_decisions
                            where id = %s
                            limit 1
                            """,
                            (promotion_gate_decision_id,),
                        )
                        decision = await cur.fetchone()
                        if decision is None:
                            raise PaperActivationError(
                                "Promotion Gate decision was not found"
                            )
                        decision = dict(decision)

                        if str(decision["decision"]) != "PROMOTED":
                            raise PaperActivationError(
                                "Activation requires a PROMOTED decision"
                            )
                        if (
                            str(decision.get("policy_version") or "")
                            != "paper-promotion-gate-v2"
                        ):
                            raise PaperActivationError(
                                "Activation requires paper-promotion-gate-v2"
                            )
                        if decision.get(
                            "promotion_evidence_snapshot_id"
                        ) is None:
                            raise PaperActivationError(
                                "Activation requires an immutable "
                                "PromotionEvidenceSnapshot"
                            )
                        if (
                            decision["challenger_strategy_version_id"]
                            != champion["strategy_version_id"]
                        ):
                            raise PaperActivationError(
                                "Promotion Gate strategy version does not "
                                "match current Champion"
                            )
                        evidence_fingerprint = str(
                            decision["evidence_fingerprint"]
                        )
                        champion_provenance = (
                            champion.get("provenance")
                            if isinstance(
                                champion.get("provenance"),
                                dict,
                            )
                            else {}
                        )
                        if (
                            str(
                                champion_provenance.get(
                                    "evidence_fingerprint"
                                )
                                or ""
                            )
                            != evidence_fingerprint
                        ):
                            raise PaperActivationError(
                                "Champion registry evidence fingerprint "
                                "does not match Promotion Gate"
                            )
                        activation_reason = "PROMOTION_GATE_PROMOTED"
                        pending_reason = "PROMOTION_REGISTERED"
                        event_evidence = {
                            "promotion_gate_decision_id": (
                                promotion_gate_decision_id
                            ),
                            "promotion_evidence_snapshot_id": (
                                decision.get(
                                    "promotion_evidence_snapshot_id"
                                )
                            ),
                            "activation_evidence_fingerprint": (
                                evidence_fingerprint
                            ),
                            "execution_authority": False,
                        }
                    else:
                        await cur.execute(
                            """
                            select *
                            from public.paper_strategy_activations
                            where strategy_version_id = %s
                            order by created_at desc, id desc
                            limit 1
                            """,
                            (champion["strategy_version_id"],),
                        )
                        source = await cur.fetchone()
                        source_seed_agent_id: str | None = None
                        if source is not None:
                            source = dict(source)
                            source_activation_id = int(source["id"])
                            promotion_gate_decision_id = (
                                int(source["promotion_gate_decision_id"])
                                if source.get("promotion_gate_decision_id")
                                is not None
                                else None
                            )
                            evidence_fingerprint = str(
                                source["activation_evidence_fingerprint"]
                            )
                            rollback_source_mode = "prior_activation"
                        else:
                            await cur.execute(
                                """
                                select *
                                from public.champion_history
                                where strategy_version_id = %s
                                  and action = 'seeded'
                                order by created_at desc, id desc
                                limit 1
                                """,
                                (champion["strategy_version_id"],),
                            )
                            seed = await cur.fetchone()
                            if seed is None:
                                raise PaperActivationError(
                                    "Rollback target has neither prior "
                                    "activation nor seeded Champion "
                                    "provenance"
                                )
                            seed = dict(seed)
                            source_seed_champion_history_id = int(seed["id"])
                            seed_reason = (
                                seed.get("reason_details")
                                if isinstance(seed.get("reason_details"), dict)
                                else {}
                            )
                            seed_provenance = (
                                seed.get("provenance")
                                if isinstance(seed.get("provenance"), dict)
                                else {}
                            )
                            source_seed_agent_id = str(
                                seed_reason.get("source_agent_id")
                                or seed_provenance.get("source_agent_id")
                                or ""
                            ).strip() or None
                            evidence_fingerprint = canonical_fingerprint(
                                {
                                    "source_kind": "seeded_champion_rollback",
                                    "seed_champion_history_id": (
                                        source_seed_champion_history_id
                                    ),
                                    "strategy_version_id": str(
                                        champion["strategy_version_id"]
                                    ),
                                    "config_snapshot": champion[
                                        "config_snapshot"
                                    ],
                                    "seed_reason_details": seed_reason,
                                    "seed_provenance": seed_provenance,
                                }
                            )
                            rollback_source_mode = (
                                "seeded_champion_history"
                            )

                        activation_reason = "ROLLBACK"
                        pending_reason = "ROLLBACK_REGISTERED"
                        event_evidence = {
                            "source_activation_id": source_activation_id,
                            "source_seed_champion_history_id": (
                                source_seed_champion_history_id
                            ),
                            "source_seed_agent_id": source_seed_agent_id,
                            "rollback_source_mode": rollback_source_mode,
                            "activation_evidence_fingerprint": (
                                evidence_fingerprint
                            ),
                            "execution_authority": False,
                        }

                    if len(evidence_fingerprint) != 64:
                        raise PaperActivationError(
                            "Activation evidence fingerprint must be "
                            "the exact 64-character Promotion Gate "
                            "evidence fingerprint"
                        )

                    await cur.execute(
                        """
                        insert into public.paper_strategy_activations (
                          champion_history_id,
                          promotion_gate_decision_id,
                          strategy_version_id,
                          source_activation_id,
                          source_seed_champion_history_id,
                          activation_reason,
                          activation_evidence_fingerprint,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            champion["id"],
                            promotion_gate_decision_id,
                            champion["strategy_version_id"],
                            source_activation_id,
                            source_seed_champion_history_id,
                            activation_reason,
                            evidence_fingerprint,
                            Jsonb(
                                {
                                    "activation_policy_version": (
                                        "champion-paper-activation-v1"
                                    ),
                                    "state_machine_version": (
                                        ACTIVATION_STATE_MACHINE_VERSION
                                    ),
                                    "automatic_activation": False,
                                    "execution_authority": False,
                                }
                            ),
                        ),
                    )
                    activation = dict(await cur.fetchone())

                    await cur.execute(
                        """
                        insert into public.paper_strategy_activation_events (
                          activation_id,
                          from_status,
                          to_status,
                          reason_code,
                          state_machine_version,
                          actor,
                          evidence
                        )
                        values (%s, null, 'PENDING', %s, %s, %s, %s)
                        """,
                        (
                            activation["id"],
                            pending_reason,
                            ACTIVATION_STATE_MACHINE_VERSION,
                            "system:paper-activation",
                            Jsonb(event_evidence),
                        ),
                    )

                    return {
                        **activation,
                        "activation_id": activation["id"],
                        "execution_authority_status": PENDING,
                        "state_machine_version": (
                            ACTIVATION_STATE_MACHINE_VERSION
                        ),
                        "agent_id": None,
                        "created": True,
                    }
        except PaperActivationError:
            raise
        except Exception as exc:
            raise PaperActivationError(
                f"Champion PAPER activation registration failed: {exc}"
            ) from exc

    async def get_current_activation(
        self,
        *,
        activation_id: int,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          current_activation.*,
                          sv.lineage,
                          sv.version,
                          sv.strategy_type,
                          sv.config_snapshot
                        from public.current_paper_strategy_activations
                          current_activation
                        join public.strategy_versions sv
                          on sv.id =
                            current_activation.strategy_version_id
                        where current_activation.activation_id = %s
                        limit 1
                        """,
                        (activation_id,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise PaperActivationError(
                f"Champion PAPER activation read failed: {exc}"
            ) from exc

    async def transition(
        self,
        *,
        activation_id: int,
        to_status: str,
        reason_code: str,
        actor: str,
        evidence: dict[str, Any] | None,
        execution_enabled: bool,
        birth_capital_usd: Decimal,
        day_max_hold_minutes: int,
        swing_max_hold_minutes: int,
    ) -> dict[str, Any]:
        """
        Apply one state-machine transition.

        PENDING -> ACTIVE additionally requires:
        - global execution_enabled=True;
        - no_lookahead_approved=true in event evidence;
        - operator_approved=true in event evidence;
        - the activation still points at the current Champion.

        No caller can create ACTIVE authority by merely inserting an
        activation row.
        """

        normalized_target = normalize_activation_status(to_status)
        evidence_payload = dict(evidence or {})

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        (f"champion-paper-activation:{activation_id}",),
                    )
                    await cur.execute(
                        """
                        select
                          current_activation.*,
                          sv.lineage,
                          sv.version,
                          sv.strategy_type,
                          sv.config_snapshot
                        from public.current_paper_strategy_activations
                          current_activation
                        join public.strategy_versions sv
                          on sv.id =
                            current_activation.strategy_version_id
                        where current_activation.activation_id = %s
                        limit 1
                        """,
                        (activation_id,),
                    )
                    current = await cur.fetchone()
                    if current is None:
                        raise PaperActivationError(
                            f"Activation not found: {activation_id}"
                        )
                    current = dict(current)
                    from_status = normalize_activation_status(
                        current["execution_authority_status"]
                    )
                    validate_activation_transition(
                        from_status=from_status,
                        to_status=normalized_target,
                    )

                    if normalized_target == ACTIVE:
                        if not execution_enabled:
                            raise PaperActivationError(
                                "Champion PAPER execution is globally "
                                "disabled"
                            )

                        # Serialize canonical authority globally and share the
                        # Promotion Gate lock so the Champion registry cannot
                        # change between the current-Champion check and the
                        # activation event commit.
                        await cur.execute(
                            "select pg_advisory_xact_lock(hashtext(%s))",
                            ("champion-paper-active-v1",),
                        )
                        await cur.execute(
                            "select pg_advisory_xact_lock(hashtext(%s))",
                            ("paper-promotion-gate-v2",),
                        )

                        await cur.execute(
                            """
                            select id, strategy_version_id
                            from public.champion_history
                            order by created_at desc, id desc
                            limit 1
                            """
                        )
                        latest_champion = await cur.fetchone()
                        if latest_champion is None or (
                            int(latest_champion["id"])
                            != int(current["champion_history_id"])
                        ):
                            raise PaperActivationError(
                                "Activation no longer references the "
                                "current Champion"
                            )

                        if (
                            evidence_payload.get("operator_approved")
                            is not True
                        ):
                            raise PaperActivationError(
                                "Transition to ACTIVE requires "
                                "operator_approved=true"
                            )
                        if from_status == PENDING and (
                            evidence_payload.get(
                                "no_lookahead_approved"
                            )
                            is not True
                        ):
                            raise PaperActivationError(
                                "PENDING -> ACTIVE requires "
                                "no_lookahead_approved=true"
                            )

                        await cur.execute(
                            """
                            select activation_id
                            from public.current_paper_strategy_activations
                            where activation_id <> %s
                              and execution_authority_status in (
                                'ACTIVE',
                                'DRAINING',
                                'SUSPENDED'
                              )
                              and agent_id is not null
                            order by latest_event_at desc, activation_id desc
                            limit 1
                            """,
                            (activation_id,),
                        )
                        conflicting = await cur.fetchone()
                        if conflicting is not None:
                            raise PaperActivationError(
                                "Another canonical Champion activation is "
                                "still ACTIVE/DRAINING/SUSPENDED"
                            )

                        agent_id = current.get("agent_id")
                        if agent_id is None:
                            config_snapshot = (
                                current.get("config_snapshot")
                                if isinstance(
                                    current.get("config_snapshot"),
                                    dict,
                                )
                                else {}
                            )
                            if not config_snapshot:
                                raise PaperActivationError(
                                    "Champion Strategy Version has no "
                                    "config_snapshot"
                                )

                            # Fail closed when the runtime has no evaluator
                            # or lacks deterministic inputs required by this
                            # exact frozen Strategy Version.
                            compatible, incompatibility_reasons = (
                                paper_runtime_compatibility(
                                    genome=config_snapshot,
                                    strategy_type=str(
                                        current["strategy_type"]
                                    ),
                                )
                            )
                            if not compatible:
                                raise PaperActivationError(
                                    "Champion Strategy Version is not "
                                    "PAPER-runtime compatible: "
                                    + ",".join(incompatibility_reasons)
                                )

                            trading_style = str(
                                config_snapshot.get("trading_style")
                                or "day"
                            ).strip().lower()
                            if trading_style not in {"day", "swing"}:
                                raise PaperActivationError(
                                    "Unsupported Champion trading_style"
                                )
                            max_holding_minutes = (
                                champion_max_holding_minutes(
                                    genome=config_snapshot,
                                    trading_style=trading_style,
                                    day_max_hold_minutes=(
                                        day_max_hold_minutes
                                    ),
                                    swing_max_hold_minutes=(
                                        swing_max_hold_minutes
                                    ),
                                )
                            )
                            if max_holding_minutes <= 0:
                                raise PaperActivationError(
                                    "Champion max_holding_minutes must "
                                    "be positive"
                                )

                            # Resolve the long-lived PAPER agent that owned the
                            # previous Champion strategy. A strategy upgrade
                            # must never create fresh capital or a replacement
                            # lifecycle identity.
                            target_agent_id = None
                            source_activation_id = current.get(
                                "source_activation_id"
                            )
                            if source_activation_id is not None:
                                await cur.execute(
                                    """
                                    select agent_id
                                    from public.paper_strategy_activation_agents
                                    where activation_id = %s
                                    limit 1
                                    """,
                                    (source_activation_id,),
                                )
                                source_binding = await cur.fetchone()
                                if source_binding is not None:
                                    target_agent_id = source_binding[
                                        "agent_id"
                                    ]

                            latest_evidence = (
                                current.get("latest_evidence")
                                if isinstance(
                                    current.get("latest_evidence"),
                                    dict,
                                )
                                else {}
                            )
                            if target_agent_id is None:
                                raw_seed_agent_id = str(
                                    latest_evidence.get(
                                        "source_seed_agent_id"
                                    )
                                    or ""
                                ).strip()
                                if raw_seed_agent_id:
                                    target_agent_id = UUID(
                                        raw_seed_agent_id
                                    )

                            first_champion_target = False
                            if target_agent_id is None:
                                await cur.execute(
                                    """
                                    select
                                      previous_champion_version_id,
                                      reason_details
                                    from public.champion_history
                                    where id = %s
                                    limit 1
                                    """,
                                    (current["champion_history_id"],),
                                )
                                champion_history = await cur.fetchone()
                                previous_version_id = (
                                    champion_history[
                                        "previous_champion_version_id"
                                    ]
                                    if champion_history is not None
                                    else None
                                )
                                if previous_version_id is None:
                                    # The first Champion (owner decision
                                    # 2026-10-27, option A) has no previous
                                    # Champion; it takes over the agent of the
                                    # unvalidated seed it replaced, never
                                    # fresh capital. The seed stays no
                                    # rollback target.
                                    details = (
                                        champion_history.get("reason_details")
                                        if champion_history is not None
                                        and isinstance(
                                            champion_history.get(
                                                "reason_details"
                                            ),
                                            dict,
                                        )
                                        else {}
                                    )
                                    if details.get("first_champion") is True:
                                        previous_version_id = details.get(
                                            "replaced_unvalidated_seed_version_id"
                                        )
                                        first_champion_target = True
                                if previous_version_id is None:
                                    raise PaperActivationError(
                                        "Champion upgrade is missing "
                                        "previous Champion provenance"
                                    )

                                await cur.execute(
                                    """
                                    select aa.agent_id
                                    from public.paper_strategy_activation_agents
                                      aa
                                    join public.paper_strategy_activations psa
                                      on psa.id = aa.activation_id
                                    where psa.strategy_version_id = %s
                                    order by
                                      aa.created_at desc,
                                      aa.activation_id desc
                                    limit 1
                                    """,
                                    (previous_version_id,),
                                )
                                previous_binding = await cur.fetchone()
                                if previous_binding is not None:
                                    target_agent_id = previous_binding[
                                        "agent_id"
                                    ]

                                if target_agent_id is None:
                                    await cur.execute(
                                        """
                                        select
                                          coalesce(
                                            nullif(
                                              reason_details
                                                ->> 'source_agent_id',
                                              ''
                                            ),
                                            nullif(
                                              provenance
                                                ->> 'source_agent_id',
                                              ''
                                            )
                                          ) as source_agent_id
                                        from public.champion_history
                                        where strategy_version_id = %s
                                          and action = 'seeded'
                                        order by created_at desc, id desc
                                        limit 1
                                        """,
                                        (previous_version_id,),
                                    )
                                    seed = await cur.fetchone()
                                    raw_seed_agent_id = str(
                                        (
                                            seed.get("source_agent_id")
                                            if seed is not None
                                            else None
                                        )
                                        or ""
                                    ).strip()
                                    if raw_seed_agent_id:
                                        target_agent_id = UUID(
                                            raw_seed_agent_id
                                        )

                            if target_agent_id is None:
                                raise PaperActivationError(
                                    "Champion upgrade cannot resolve the "
                                    "existing PAPER agent"
                                )
                            if autonomous_trader_protected(target_agent_id):
                                # Agent #1 changes strategy only through her
                                # own validated generations
                                # (docs/agent1-autonomous-trader.md).
                                raise PaperActivationError(
                                    "Champion upgrade target is the Agent #1 "
                                    "autonomous trader"
                                )

                            await cur.execute(
                                """
                                select
                                  a.*,
                                  pa.cash_balance_usd
                                from public.agents a
                                join public.paper_accounts pa
                                  on pa.agent_id = a.id
                                where a.id = %s
                                for update of a, pa
                                """,
                                (target_agent_id,),
                            )
                            agent = await cur.fetchone()
                            if agent is None:
                                raise PaperActivationError(
                                    "Champion upgrade target agent was "
                                    "not found"
                                )
                            agent = dict(agent)

                            if str(agent.get("execution_mode") or "") != "paper":
                                raise PaperActivationError(
                                    "Champion upgrade target is not a "
                                    "PAPER agent"
                                )
                            if str(agent.get("status") or "") not in {
                                "active",
                                "paused",
                            }:
                                raise PaperActivationError(
                                    "Champion upgrade target must be "
                                    "active or paused"
                                )
                            if first_champion_target and str(
                                agent.get("lifecycle_state") or ""
                            ).upper() == "RETIRED":
                                # RETIRED is terminal: the first Champion never
                                # revives a retired seed agent.
                                raise PaperActivationError(
                                    "First Champion target (the seed's agent) "
                                    "is RETIRED"
                                )
                            if bool(agent.get("execution_halted")):
                                raise PaperActivationError(
                                    "Champion upgrade target is execution "
                                    "halted"
                                )

                            await cur.execute(
                                """
                                select count(*)::integer as open_count
                                from public.paper_positions
                                where agent_id = %s
                                  and quantity > 0
                                """,
                                (target_agent_id,),
                            )
                            open_row = await cur.fetchone()
                            if int(open_row["open_count"] or 0) > 0:
                                raise PaperActivationError(
                                    "Champion strategy upgrade requires "
                                    "the existing agent to be flat"
                                )

                            previous_genome = (
                                agent.get("genome")
                                if isinstance(agent.get("genome"), dict)
                                else {}
                            )
                            previous_strategy_version_id = agent.get(
                                "strategy_version_id"
                            )
                            if previous_strategy_version_id is None:
                                await cur.execute(
                                    """
                                    select previous_champion_version_id
                                    from public.champion_history
                                    where id = %s
                                    limit 1
                                    """,
                                    (current["champion_history_id"],),
                                )
                                previous_row = await cur.fetchone()
                                previous_strategy_version_id = (
                                    previous_row[
                                        "previous_champion_version_id"
                                    ]
                                    if previous_row is not None
                                    else None
                                )
                            born_at = agent.get("born_at")
                            identity_snapshot = {
                                "agent_id": str(agent["id"]),
                                "agent_number": int(agent["agent_number"]),
                                "parent_id": (
                                    str(agent["parent_id"])
                                    if agent.get("parent_id") is not None
                                    else None
                                ),
                                "generation": int(agent["generation"]),
                                "lineage": str(agent["lineage"]),
                                "born_at": (
                                    born_at.isoformat()
                                    if born_at is not None
                                    else None
                                ),
                                "birth_capital_usd": str(
                                    agent["birth_capital_usd"]
                                ),
                                "gross_equity_usd": str(
                                    agent["gross_equity_usd"]
                                ),
                                "net_equity_usd": str(
                                    agent["net_equity_usd"]
                                ),
                                "peak_net_equity_usd": str(
                                    agent["peak_net_equity_usd"]
                                ),
                                "cash_balance_usd": str(
                                    agent["cash_balance_usd"]
                                ),
                                "lifecycle_state": agent.get(
                                    "lifecycle_state"
                                ),
                                "lifecycle_policy_version": agent.get(
                                    "lifecycle_policy_version"
                                ),
                                "risk_policy_version": agent.get(
                                    "risk_policy_version"
                                ),
                                "reproduction_count": int(
                                    agent.get("reproduction_count") or 0
                                ),
                                "execution_role_before": str(
                                    agent.get("execution_role")
                                    or "evolution"
                                ),
                                "status_before": str(agent["status"]),
                            }

                            await cur.execute(
                                """
                                update public.agents
                                set genome = %s,
                                    trading_style = %s,
                                    max_holding_minutes = %s,
                                    execution_role = 'champion',
                                    strategy_version_id = %s,
                                    status = 'active',
                                    updated_at = now()
                                where id = %s
                                """,
                                (
                                    Jsonb(config_snapshot),
                                    trading_style,
                                    max_holding_minutes,
                                    current["strategy_version_id"],
                                    target_agent_id,
                                ),
                            )

                            await cur.execute(
                                """
                                insert into
                                  public.paper_strategy_activation_agents (
                                    activation_id,
                                    agent_id,
                                    strategy_version_id
                                  )
                                values (%s, %s, %s)
                                """,
                                (
                                    activation_id,
                                    target_agent_id,
                                    current["strategy_version_id"],
                                ),
                            )

                            assignment_kind = (
                                "ROLLBACK_RESTORE"
                                if str(
                                    current.get("activation_reason") or ""
                                )
                                == "ROLLBACK"
                                else "CHAMPION_UPGRADE"
                            )
                            await cur.execute(
                                """
                                insert into public.agent_strategy_assignments (
                                  agent_id,
                                  activation_id,
                                  champion_history_id,
                                  previous_strategy_version_id,
                                  strategy_version_id,
                                  assignment_kind,
                                  identity_snapshot,
                                  previous_genome,
                                  strategy_config_snapshot,
                                  provenance
                                )
                                values (
                                  %s, %s, %s, %s, %s,
                                  %s, %s, %s, %s, %s
                                )
                                returning id
                                """,
                                (
                                    target_agent_id,
                                    activation_id,
                                    current["champion_history_id"],
                                    previous_strategy_version_id,
                                    current["strategy_version_id"],
                                    assignment_kind,
                                    Jsonb(identity_snapshot),
                                    Jsonb(previous_genome),
                                    Jsonb(config_snapshot),
                                    Jsonb(
                                        {
                                            "policy_version": (
                                                "agent-strategy-upgrade-"
                                                "lifecycle-v1"
                                            ),
                                            "actor": actor,
                                            "reason_code": reason_code,
                                            "activation_reason": current.get(
                                                "activation_reason"
                                            ),
                                            "preserves_agent_identity": True,
                                            "preserves_capital": True,
                                            "preserves_birth_capital": True,
                                            "preserves_lifecycle": True,
                                            "preserves_risk_policy": True,
                                            "automatic_activation": False,
                                        }
                                    ),
                                ),
                            )
                            assignment = await cur.fetchone()
                            agent_id = target_agent_id

                            evidence_payload[
                                "canonical_champion_agent_id"
                            ] = str(agent_id)
                            evidence_payload[
                                "agent_strategy_assignment_id"
                            ] = int(assignment["id"])
                            evidence_payload[
                                "previous_strategy_version_id"
                            ] = (
                                str(previous_strategy_version_id)
                                if previous_strategy_version_id is not None
                                else None
                            )
                            evidence_payload[
                                "frozen_strategy_version_id"
                            ] = str(current["strategy_version_id"])
                            evidence_payload[
                                "frozen_config_snapshot"
                            ] = config_snapshot
                            evidence_payload[
                                "preserved_agent_identity"
                            ] = identity_snapshot

                    if normalized_target == REVOKED:
                        agent_id = current.get("agent_id")
                        if agent_id is not None:
                            await cur.execute(
                                """
                                select count(*)::integer as open_count
                                from public.paper_positions
                                where agent_id = %s
                                  and quantity > 0
                                """,
                                (agent_id,),
                            )
                            open_row = await cur.fetchone()
                            if int(open_row["open_count"] or 0) > 0:
                                raise PaperActivationError(
                                    "Champion activation cannot be "
                                    "REVOKED while positions remain open"
                                )
                            await cur.execute(
                                """
                                update public.agents
                                set status = 'paused',
                                    updated_at = now()
                                where id = %s
                                """,
                                (agent_id,),
                            )

                    await cur.execute(
                        """
                        insert into public.paper_strategy_activation_events (
                          activation_id,
                          from_status,
                          to_status,
                          reason_code,
                          state_machine_version,
                          actor,
                          evidence
                        )
                        values (%s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            activation_id,
                            from_status,
                            normalized_target,
                            reason_code,
                            ACTIVATION_STATE_MACHINE_VERSION,
                            actor,
                            Jsonb(evidence_payload),
                        ),
                    )
                    event = dict(await cur.fetchone())
                    return {
                        **event,
                        "execution_authority": (
                            normalized_target == ACTIVE
                        ),
                    }
        except PaperActivationError:
            raise
        except Exception as exc:
            raise PaperActivationError(
                f"Champion PAPER activation transition failed: {exc}"
            ) from exc
