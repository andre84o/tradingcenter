"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";

type EvidenceQuality = "insufficient" | "weak" | "medium" | "strong";
type DataSource =
  | "historical_discovery"
  | "historical_validation"
  | "paper";

type AnalysisSummary = {
  id: string;
  created_at: string;
  analyzer_version: string;
  analysis_policy_version: string;
  feature_registry_version: string;
  strategy_version: string;
  data_source: DataSource;
  lineage?: string | null;
  symbol?: string | null;
  observation_start?: string | null;
  observation_end?: string | null;
  sample_size: number;
  features_tested: number;
  comparisons_performed: number;
  multiple_comparisons_method: string;
  evidence_quality: EvidenceQuality;
  research_experiment_id?: string | null;
  research_experiment_name?: string | null;
  research_experiment_status?: string | null;
  winner_count: number;
  loser_count: number;
  flat_count: number;
  windows_observed: number;
};

type RegimeSummary = {
  primary_regime?: string;
  volatility_state?: string;
  samples?: number;
  wins?: number;
  losses?: number;
  flats?: number;
  win_rate_pct?: string | number | null;
  mean_return_pct?: string | number | null;
  mean_mfe_pct?: string | number | null;
  mean_mae_pct?: string | number | null;
};

type FailureMode = RegimeSummary & {
  type?: string;
};

type AnalysisDetail = AnalysisSummary & {
  config_snapshot?: Record<string, unknown>;
  result_json?: {
    regime_summaries?: RegimeSummary[];
    failure_modes?: FailureMode[];
    warnings?: string[];
    regimes_observed?: string[];
    volatility_regimes_observed?: string[];
    [key: string]: unknown;
  };
};

type FeatureEffectiveness = {
  version?: string;
  status?: string;
  target?: string;
  sample_count?: number;
  coverage_pct?: string | number | null;
  rank_ic?: string | number | null;
  partition_ic_mean?: string | number | null;
  partition_ic_std?: string | number | null;
  icir?: string | number | null;
  partition_ic_count?: number;
  partition_sign_consistency?: string | number | null;
  regime_sign_consistency?: string | number | null;
  cross_symbol_sign_consistency?: string | number | null;
  median_split_positive_return_rate_pct?: string | number | null;
  decay_status?: string;
  descriptive_only?: boolean;
  execution_authority?: boolean;
};

type Finding = {
  id: number;
  run_id: string;
  feature_name: string;
  status: "no_data" | "unscored" | "signal" | "no_signal";
  winner_samples: number;
  loser_samples: number;
  winner_mean?: string | number | null;
  loser_mean?: string | number | null;
  effect_size?: string | number | null;
  direction?: string | null;
  direction_consistency?: string | number | null;
  partitions_observed: number;
  result_json?: {
    effectiveness?: FeatureEffectiveness;
    [key: string]: unknown;
  };
};

type EvidencePolicyStatus =
  | "NOT_ENOUGH_EVIDENCE"
  | "EVIDENCE_SUPPORTED"
  | "DATA_QUALITY_BLOCKED";

type EvidencePolicyReason = {
  code: string;
  message: string;
};

type EvidencePolicyEvaluation = {
  id: string;
  created_at: string;
  learning_analysis_run_id: string;
  evidence_policy_version: string;
  evidence_set_fingerprint: string;
  status: EvidencePolicyStatus;
  lineage?: string | null;
  strategy_version?: string | null;
  primary_symbol?: string | null;
  analysis_run_ids: string[];
  policy_snapshot?: Record<string, unknown>;
  result_json?: {
    reasons?: EvidencePolicyReason[];
    warnings?: string[];
    supported_features?: string[];
    metrics?: {
      compatible_peer_runs?: number;
      same_symbol_replications?: number;
      cross_symbol_confirmations?: number;
      supported_feature_count?: number;
    };
  };
};


type ProvenanceChain = {
  strategy_provenance: {
    strategy_version?: {
      id?: string | null;
      version?: string | null;
      strategy_type?: string | null;
      source_candidate_id?: string | null;
      source_learning_analysis_run_id?: string | null;
    } | null;
    knowledge_usage_semantics: string;
    knowledge_items: Array<{
      id?: string;
      knowledge_type?: string;
      subject_key?: string;
      evidence_state?: string;
      evidence_quality?: string;
    }>;
    knowledge_relations: Array<{
      id?: number;
      relation_type?: string;
      source_knowledge_id?: string;
      target_knowledge_id?: string;
    }>;
  };
  runtime_experience_recall?: {
    version?: string;
    status?: string;
    reason?: string | null;
    recalled_count?: number;
    candidate_count?: number;
    recalled_outcomes?: Array<{
      outcome_id?: string;
      outcome?: string;
      net_return_pct?: string | number | null;
      entry_primary_regime?: string;
    }>;
    authority?: {
      decision_effect?: string;
      paper_mutation_allowed?: boolean;
      live_authority?: boolean;
    };
  };
  runtime_intelligence: {
    run?: {
      id?: string | null;
      status?: string | null;
      completed_at?: string | null;
    } | null;
    outputs: Array<{
      role?: string;
      provider?: string;
      model?: string;
      reused_cache?: boolean;
    }>;
    grounding?: {
      version?: string;
      verification_scope?: string;
      linked_output_count?: number;
      output_count?: number;
      explanation_sv?: string;
      outputs?: Array<{
        role?: string;
        status?: string;
        explanation_sv?: string;
        semantic_fact_check?: boolean;
      }>;
    };
  };
  decision: {
    id?: string;
    agent_number?: number;
    lineage?: string;
    symbol?: string;
    action?: string;
    confidence?: string | number | null;
    strategy_score?: string | number | null;
    created_at?: string;
  };
  risk?: {
    approved?: boolean;
    approved_action?: string;
    reason?: string;
  } | null;
  trades: Array<{
    id?: string;
    side?: string;
    symbol?: string;
    realized_pnl_usd?: string | number | null;
  }>;
  execution_order_events?: Array<{
    id?: string;
    event_sequence?: number;
    order_id?: string;
    status?: string;
    source?: string;
    source_event_id?: string | null;
    details?: Record<string, unknown>;
    occurred_at?: string;
    created_at?: string;
  }>;
  execution_order_aggregates?: Array<{
    order_id?: string;
    exchange?: string;
    symbol?: string;
    side?: string;
    execution_mode?: string;
    simulated?: boolean;
    status?: string;
    requested_quantity?: string | number | null;
    filled_quantity?: string | number | null;
    remaining_quantity?: string | number | null;
    average_fill_price_usd?: string | number | null;
    fill_count?: number;
    first_fill_at?: string | null;
    latest_fill_at?: string | null;
  }>;
  outcomes: Array<{
    id?: string;
    outcome?: string;
    net_return_pct?: string | number | null;
    economic_pnl_after_entry_ai_cost_usd?: string | number | null;
    mfe_pct?: string | number | null;
    mae_pct?: string | number | null;
  }>;
  paper_experiments: Array<{
    experiment_key?: string;
    name?: string;
    variant_key?: string;
  }>;
  integrity: {
    knowledge_runtime_consumption_proven: boolean;
    knowledge_strategy_provenance_proven: boolean;
    experience_recall_recorded?: boolean;
    experience_recall_linked?: boolean;
    experience_recall_decision_effect?: boolean;
    runtime_intelligence_linked: boolean;
    ai_grounding_linked?: boolean;
    risk_evaluation_linked: boolean;
    execution_order_events_linked?: boolean;
    execution_order_aggregates_linked?: boolean;
    trade_linked: boolean;
    outcome_linked: boolean;
    experiment_exposure_linked: boolean;
  };
};

type AnalysisProvenance = {
  strategy_versions: Array<{
    id?: string;
    version?: string;
    strategy_type?: string;
  }>;
  decision_chains: ProvenanceChain[];
  semantics?: Record<string, string>;
};

// ── Utilities ─────────────────────────────────────────────────────────────────

function numeric(value: string | number | null | undefined) {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function fixed(value: string | number | null | undefined, digits = 2) {
  const parsed = numeric(value);
  return parsed === null ? "—" : parsed.toFixed(digits);
}

function pct(value: string | number | null | undefined) {
  const parsed = numeric(value);
  return parsed === null ? "—" : `${parsed.toFixed(2)}%`;
}

function consistency(value: string | number | null | undefined) {
  const parsed = numeric(value);
  return parsed === null ? "—" : `${(parsed * 100).toFixed(0)}%`;
}

function effectivenessMetric(
  finding: Finding,
  key: keyof FeatureEffectiveness,
) {
  return finding.result_json?.effectiveness?.[key] as
    | string
    | number
    | null
    | undefined;
}

function dateTime(value: string | null | undefined) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    year: "numeric", month: "short", day: "2-digit",
    hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  }).format(new Date(value));
}

function shortDate(value: string | null | undefined) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("sv-SE", {
    year: "2-digit", month: "2-digit", day: "2-digit", timeZone: "UTC",
  }).format(new Date(value));
}

function shortId(value: string | null | undefined) {
  if (!value) return "—";
  return `${value.slice(0, 8)}…`;
}

function evidenceClass(value: EvidenceQuality) {
  if (value === "strong")  return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  if (value === "medium")  return "border-cyan-300/20 bg-cyan-300/[0.08] text-cyan-100";
  if (value === "weak")    return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
  return "border-slate-300/15 bg-slate-300/[0.06] text-slate-200";
}

function policyStatusClass(value: EvidencePolicyStatus) {
  if (value === "EVIDENCE_SUPPORTED")   return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  if (value === "DATA_QUALITY_BLOCKED") return "border-rose-300/20 bg-rose-300/[0.08] text-rose-200";
  return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
}

function evidenceSwedish(v: EvidenceQuality) {
  if (v === "strong") return "Stark evidens";
  if (v === "medium") return "Medel evidens";
  if (v === "weak")   return "Svag evidens";
  return "Otillräcklig";
}

function evidenceDotClass(v: EvidenceQuality) {
  if (v === "strong") return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
  if (v === "medium") return "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.45)]";
  if (v === "weak")   return "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
  return "bg-slate-500";
}

function evidenceTextClass(v: EvidenceQuality) {
  if (v === "strong") return "text-emerald-300";
  if (v === "medium") return "text-cyan-300";
  if (v === "weak")   return "text-amber-300";
  return "text-slate-300";
}

function dataSourceSwedish(v: DataSource) {
  if (v === "historical_discovery")  return "Historisk sökning";
  if (v === "historical_validation") return "Historisk validering";
  if (v === "paper")                 return "Paper trading";
  return v;
}

function findingDotClass(status: Finding["status"]) {
  if (status === "signal")    return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
  if (status === "no_signal") return "bg-slate-600";
  return "bg-slate-700";
}

function directionSwedish(v: string | null | undefined) {
  if (v === "higher_in_wins") return "Högre vid vinst";
  if (v === "lower_in_wins")  return "Lägre vid vinst";
  if (v === "equal")          return "Ingen skillnad";
  return "";
}

function policyLabelSwedish(v: EvidencePolicyStatus) {
  if (v === "EVIDENCE_SUPPORTED")   return "Godkänd";
  if (v === "NOT_ENOUGH_EVIDENCE")  return "Ej tillräcklig evidens";
  if (v === "DATA_QUALITY_BLOCKED") return "Blockerad — datakvalitet";
  return "Ej utvärderad";
}

// ── FilterSelect ──────────────────────────────────────────────────────────────

function FilterSelect({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (value: string) => void;
  options: Array<{ value: string; label: string }>;
}) {
  const [open, setOpen] = useState(false);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function handleClickOutside(event: MouseEvent) {
      const target = event.target as Node;
      if (!buttonRef.current?.contains(target) && !dropdownRef.current?.contains(target)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [open]);

  function handleOpen() {
    if (buttonRef.current) setRect(buttonRef.current.getBoundingClientRect());
    setOpen((prev) => !prev);
  }

  const currentLabel = options.find((o) => o.value === value)?.label ?? options[0]?.label;

  return (
    <div className="relative">
      <button
        ref={buttonRef}
        type="button"
        onClick={handleOpen}
        className="flex w-full items-center justify-between rounded-xl border border-white/[0.08] bg-black/25 px-3 py-2 text-xs text-slate-100 transition hover:bg-white/[0.04]"
      >
        <span className="truncate">{currentLabel}</span>
        <svg
          className={`ml-2 h-3 w-3 shrink-0 text-slate-300 transition-transform ${open ? "rotate-180" : ""}`}
          fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
        </svg>
      </button>
      {open && rect && createPortal(
        <div
          ref={dropdownRef}
          style={{ position: "fixed", top: rect.bottom + 4, left: rect.left, width: rect.width, zIndex: 9999 }}
          className="overflow-hidden rounded-xl border border-white/[0.10] bg-[#0d0f1a] shadow-xl"
        >
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              onClick={() => { onChange(option.value); setOpen(false); }}
              className={`w-full px-3 py-2 text-left text-xs transition hover:bg-white/[0.06] ${
                value === option.value ? "font-medium text-white" : "text-slate-300"
              }`}
            >
              {option.label}
            </button>
          ))}
        </div>,
        document.body
      )}
    </div>
  );
}

// ── Module-level cache ────────────────────────────────────────────────────────

let analysisListCache: { analyses: AnalysisSummary[] } | null = null;

function ProvenancePanel({
  provenance,
}: {
  provenance: AnalysisProvenance | null;
}) {
  if (!provenance) {
    return (
      <div className="p-5">
        <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4">
          <p className="text-xs text-slate-400">
            No persisted provenance chain is available for this analysis yet.
          </p>
        </div>
      </div>
    );
  }

  const chains = provenance.decision_chains ?? [];
  return (
    <div className="space-y-4 p-5">
      <div className="rounded-xl border border-cyan-300/15 bg-cyan-300/[0.035] p-4">
        <p className="text-[9px] font-semibold uppercase tracking-[0.14em] text-cyan-200">
          Provenance semantics
        </p>
        <p className="mt-1.5 text-xs leading-relaxed text-slate-300">
          Knowledge is shown as Strategy Version provenance only when the
          persisted source link is exact. Runtime Experience Recall is shown
          only when exact prior outcome IDs were persisted on the decision.
          Recall is observational in v1 and is not claimed to change the
          decision. Direct Knowledge → runtime AI consumption remains
          unrecorded.
        </p>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {[
          {
            label: "Strategy versions",
            value: provenance.strategy_versions?.length ?? 0,
          },
          { label: "Decision chains", value: chains.length },
          {
            label: "Runtime proof",
            value: chains.filter(
              (chain) => chain.integrity.runtime_intelligence_linked,
            ).length,
          },
          {
            label: "Recall proof",
            value: chains.filter(
              (chain) => chain.integrity.experience_recall_recorded,
            ).length,
          },
        ].map((item) => (
          <div
            key={item.label}
            className="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3"
          >
            <p className="text-[9px] uppercase tracking-[0.12em] text-slate-600">
              {item.label}
            </p>
            <p className="mt-1 text-base font-semibold tabular-nums text-white">
              {item.value}
            </p>
          </div>
        ))}
      </div>

      {chains.length === 0 ? (
        <p className="rounded-xl border border-white/[0.07] bg-white/[0.02] p-4 text-xs text-slate-500">
          No linked runtime decision has been observed yet.
        </p>
      ) : (
        <div className="space-y-3">
          {chains.map((chain, index) => {
            const strategy = chain.strategy_provenance.strategy_version;
            const knowledge = chain.strategy_provenance.knowledge_items ?? [];
            const recall = chain.runtime_experience_recall;
            const outputs = chain.runtime_intelligence.outputs ?? [];
            const grounding = chain.runtime_intelligence.grounding;
            const trade = chain.trades?.[0];
            const orderEvents = chain.execution_order_events ?? [];
            const orderAggregate = chain.execution_order_aggregates?.[0];
            const outcome = chain.outcomes?.[0];
            const experiment = chain.paper_experiments?.[0];

            const steps = [
              {
                label: "Knowledge",
                value: knowledge.length
                  ? `${knowledge.length} persisted item${knowledge.length === 1 ? "" : "s"}`
                  : "No exact link",
                detail: knowledge[0]?.subject_key ?? "Strategy provenance",
                proven:
                  chain.integrity.knowledge_strategy_provenance_proven,
              },
              {
                label: "Strategy",
                value: strategy?.version ?? "Legacy / evolution",
                detail: strategy?.strategy_type ?? "No immutable version",
                proven: Boolean(strategy?.id),
              },
              {
                label: "Experience recall",
                value:
                  recall?.status === "ready"
                    ? `${recall.recalled_count ?? 0} recalled outcomes`
                    : recall?.status ?? "Not recorded",
                detail:
                  recall?.authority?.decision_effect ??
                  recall?.reason ??
                  "Observational only",
                proven:
                  chain.integrity.experience_recall_recorded === true,
              },
              {
                label: "AI runtime",
                value: outputs.length
                  ? outputs.map((item) => item.role).filter(Boolean).join(", ")
                  : "No linked outputs",
                detail:
                  grounding?.explanation_sv ??
                  (outputs.length
                    ? outputs
                        .map((item) => item.provider)
                        .filter(Boolean)
                        .join(", ")
                    : "No Intelligence Run"),
                proven: chain.integrity.runtime_intelligence_linked,
              },
              {
                label: "Decision",
                value: String(chain.decision.action ?? "—").toUpperCase(),
                detail: [
                  chain.decision.symbol,
                  chain.decision.agent_number
                    ? `Agent #${chain.decision.agent_number}`
                    : null,
                ]
                  .filter(Boolean)
                  .join(" · "),
                proven: true,
              },
              {
                label: "Risk",
                value:
                  chain.risk?.approved === true
                    ? "Approved"
                    : chain.risk
                      ? "Blocked / reduced"
                      : "No record",
                detail:
                  chain.risk?.approved_action ??
                  chain.risk?.reason ??
                  "Risk evaluation not linked",
                proven: chain.integrity.risk_evaluation_linked,
              },
              {
                label: "Execution",
                value: orderAggregate
                  ? `${String(orderAggregate.status ?? "unknown").toUpperCase()} · ${orderAggregate.fill_count ?? 0} fill${orderAggregate.fill_count === 1 ? "" : "s"}`
                  : trade
                    ? "Trade linked"
                    : "No order record",
                detail: orderEvents.length
                  ? orderEvents
                      .map((event) => event.status)
                      .filter(Boolean)
                      .join(" → ")
                  : "No lifecycle events linked",
                proven:
                  chain.integrity.execution_order_events_linked === true ||
                  chain.integrity.execution_order_aggregates_linked === true,
              },
              {
                label: "Outcome",
                value:
                  outcome?.outcome?.toUpperCase() ??
                  trade?.side?.toUpperCase() ??
                  "Pending",
                detail: outcome
                  ? `${pct(outcome.net_return_pct)} · MFE ${pct(outcome.mfe_pct)} · MAE ${pct(outcome.mae_pct)}`
                  : trade
                    ? "Trade exists; learning outcome pending"
                    : "No trade linked",
                proven:
                  chain.integrity.outcome_linked ||
                  chain.integrity.trade_linked,
              },
            ];

            return (
              <div
                key={chain.decision.id ?? index}
                className="rounded-2xl border border-white/[0.07] bg-black/15 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-semibold text-white">
                      Decision {shortId(chain.decision.id)}
                    </p>
                    <p className="mt-0.5 text-[10px] text-slate-500">
                      {chain.decision.lineage ?? "—"} ·{" "}
                      {dateTime(chain.decision.created_at)}
                    </p>
                  </div>
                  {experiment && (
                    <span className="rounded-full border border-violet-300/20 bg-violet-400/[0.08] px-2 py-0.5 text-[9px] font-semibold uppercase tracking-[0.1em] text-violet-200">
                      {experiment.variant_key ?? "experiment"}
                    </span>
                  )}
                </div>

                <div className="mt-4 grid gap-2 sm:grid-cols-3">
                  {steps.map((step) => (
                    <div
                      key={step.label}
                      className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3"
                    >
                      <div className="flex items-center gap-2">
                        <span
                          className={
                            "h-1.5 w-1.5 rounded-full " +
                            (step.proven
                              ? "bg-emerald-400"
                              : "bg-slate-600")
                          }
                        />
                        <p className="text-[9px] font-semibold uppercase tracking-[0.12em] text-slate-500">
                          {step.label}
                        </p>
                      </div>
                      <p className="mt-1.5 break-words text-xs font-medium text-white">
                        {step.value}
                      </p>
                      <p className="mt-0.5 break-words text-[10px] text-slate-500">
                        {step.detail || "—"}
                      </p>
                    </div>
                  ))}
                </div>

                {(orderAggregate || orderEvents.length > 0) && (
                  <div className="mt-3 grid gap-2 lg:grid-cols-2">
                    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
                      <p className="text-[9px] font-semibold uppercase tracking-[0.12em] text-slate-500">
                        Execution aggregate
                      </p>
                      {orderAggregate ? (
                        <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[10px]">
                          <span className="text-slate-500">Order</span>
                          <span className="break-all text-right text-slate-300">
                            {shortId(orderAggregate.order_id)}
                          </span>
                          <span className="text-slate-500">Status</span>
                          <span className="text-right text-slate-300">
                            {String(orderAggregate.status ?? "—").toUpperCase()}
                          </span>
                          <span className="text-slate-500">Requested</span>
                          <span className="text-right tabular-nums text-slate-300">
                            {String(orderAggregate.requested_quantity ?? "—")}
                          </span>
                          <span className="text-slate-500">Filled</span>
                          <span className="text-right tabular-nums text-slate-300">
                            {String(orderAggregate.filled_quantity ?? "—")}
                          </span>
                          <span className="text-slate-500">Remaining</span>
                          <span className="text-right tabular-nums text-slate-300">
                            {String(orderAggregate.remaining_quantity ?? "—")}
                          </span>
                          <span className="text-slate-500">Average fill</span>
                          <span className="text-right tabular-nums text-slate-300">
                            {fixed(orderAggregate.average_fill_price_usd)}
                          </span>
                          <span className="text-slate-500">Fill count</span>
                          <span className="text-right tabular-nums text-slate-300">
                            {orderAggregate.fill_count ?? 0}
                          </span>
                          <span className="text-slate-500">First fill</span>
                          <span className="text-right text-slate-300">
                            {dateTime(orderAggregate.first_fill_at)}
                          </span>
                          <span className="text-slate-500">Latest fill</span>
                          <span className="text-right text-slate-300">
                            {dateTime(orderAggregate.latest_fill_at)}
                          </span>
                        </div>
                      ) : (
                        <p className="mt-2 text-[10px] text-slate-500">
                          No derived aggregate is linked.
                        </p>
                      )}
                    </div>

                    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
                      <p className="text-[9px] font-semibold uppercase tracking-[0.12em] text-slate-500">
                        Order lifecycle
                      </p>
                      {orderEvents.length ? (
                        <div className="mt-2 space-y-2">
                          {orderEvents.map((event, eventIndex) => (
                            <div
                              key={event.id ?? `${event.order_id ?? "order"}-${event.event_sequence ?? eventIndex}`}
                              className="rounded-lg border border-white/[0.05] bg-black/15 p-2"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-[10px] font-medium text-slate-200">
                                  #{event.event_sequence ?? eventIndex + 1}{" "}
                                  {String(event.status ?? "unknown").toUpperCase()}
                                </span>
                                <span className="text-[9px] text-slate-500">
                                  {event.source ?? "—"}
                                </span>
                              </div>
                              <p className="mt-1 break-all text-[9px] text-slate-500">
                                {event.source_event_id ?? "No source event ID"}
                              </p>
                              <p className="mt-1 text-[9px] text-slate-600">
                                {dateTime(event.occurred_at)}
                              </p>
                              {event.details &&
                                Object.keys(event.details).length > 0 && (
                                  <p className="mt-1 break-all font-mono text-[9px] text-slate-600">
                                    {JSON.stringify(event.details)}
                                  </p>
                                )}
                            </div>
                          ))}
                        </div>
                      ) : (
                        <p className="mt-2 text-[10px] text-slate-500">
                          No append-only order events are linked.
                        </p>
                      )}
                    </div>
                  </div>
                )}

                {!chain.integrity.knowledge_runtime_consumption_proven && (
                  <p className="mt-3 text-[10px] text-slate-600">
                    Runtime AI ↔ Knowledge consumption: not recorded.
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

type AnalysisTab = "resultat" | "features" | "regimer" | "provenance";

// ── Popup ─────────────────────────────────────────────────────────────────────

function AnalysisPopup({
  detail,
  findings,
  policy,
  provenance,
  loading,
  tab,
  onTabChange,
  onClose,
}: {
  detail: AnalysisDetail | null;
  findings: Finding[];
  policy: EvidencePolicyEvaluation | null;
  provenance: AnalysisProvenance | null;
  loading: boolean;
  tab: AnalysisTab;
  onTabChange: (tab: AnalysisTab) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    function onKey(e: KeyboardEvent) { if (e.key === "Escape") onClose(); }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const tabs: Array<{ id: AnalysisTab; label: string }> = [
    { id: "resultat", label: "Resultat" },
    { id: "features", label: "Features" },
    { id: "regimer",  label: "Regimer" },
    { id: "provenance", label: "Provenance" },
  ];

  const regimes      = detail?.result_json?.regime_summaries ?? [];
  const failureModes = detail?.result_json?.failure_modes ?? [];
  const warnings     = detail?.result_json?.warnings ?? [];
  const policyReasons  = policy?.result_json?.reasons ?? [];
  const policyMetrics  = policy?.result_json?.metrics;

  const stripeColor = detail?.evidence_quality === "strong"
    ? "linear-gradient(90deg,transparent,rgba(52,211,153,0.8),rgba(34,211,238,0.6),transparent)"
    : detail?.evidence_quality === "medium"
    ? "linear-gradient(90deg,transparent,rgba(34,211,238,0.8),rgba(52,211,153,0.5),transparent)"
    : detail?.evidence_quality === "weak"
    ? "linear-gradient(90deg,transparent,rgba(251,191,36,0.7),rgba(252,211,77,0.5),transparent)"
    : "linear-gradient(90deg,transparent,rgba(148,163,184,0.5),transparent)";

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/70 p-4 backdrop-blur-md"
      onMouseDown={onClose}
    >
      <div
        className="w-full max-w-3xl overflow-hidden rounded-3xl shadow-[0_0_60px_rgba(52,211,153,0.10),0_32px_80px_rgba(0,0,0,0.6)]"
        style={{ border: "1px solid rgba(52,211,153,0.18)", background: "linear-gradient(160deg,rgba(5,20,40,0.97),rgba(2,12,28,0.99))" }}
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* Colored top stripe */}
        <div className="h-[3px] w-full" style={{ background: stripeColor }} />

        <div className="flex h-[80vh] flex-col">
          {/* Header */}
          <div className="shrink-0 flex items-start justify-between gap-4 px-6 pt-5 pb-4">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <p className="eyebrow">{detail ? dataSourceSwedish(detail.data_source) : "inlärningsanalys"}</p>
                {detail && (
                  <span className={`rounded-full border px-2 py-0.5 text-[9px] font-semibold uppercase tracking-[0.10em] ${evidenceClass(detail.evidence_quality)}`}>
                    {evidenceSwedish(detail.evidence_quality)}
                  </span>
                )}
              </div>
              <h3 className="mt-1 truncate text-xl font-bold tracking-tight text-white">{detail?.lineage ?? "—"}</h3>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-400">
                <span>{detail?.symbol ?? "—"}</span>
                {detail?.observation_start && detail?.observation_end && (
                  <span suppressHydrationWarning>{dateTime(detail.observation_start)} → {dateTime(detail.observation_end)}</span>
                )}
                {detail && <span>{detail.winner_count}W / {detail.loser_count}L</span>}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/[0.15] text-slate-400 transition hover:border-white/30 hover:text-white"
              aria-label="Stäng"
            >
              <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
            </button>
          </div>

          {/* Tab bar */}
          <div className="shrink-0 flex gap-0.5 border-b border-white/[0.07] px-6">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => onTabChange(t.id)}
                className={
                  "relative px-3 py-2.5 text-xs font-medium transition-colors " +
                  (tab === t.id ? "text-white" : "text-slate-500 hover:text-slate-300")
                }
              >
                {t.label}
                {tab === t.id && (
                  <span className="absolute bottom-0 left-2 right-2 h-[2px] rounded-full bg-cyan-400/70" />
                )}
              </button>
            ))}
          </div>

          {/* Body */}
          <div className="flex-1 overflow-y-auto [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.08)_transparent]">
          {loading ? (
            <div className="flex items-center justify-center py-16">
              <span className="text-[10px] text-slate-600">Laddar…</span>
            </div>
          ) : !detail ? (
            <div className="flex items-center justify-center py-16">
              <span className="text-[10px] text-slate-600">Välj en analys</span>
            </div>

          ) : tab === "resultat" ? (
            <div className="space-y-4 p-5">
              {/* Key metrics */}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[
                  { label: "Samplar",           value: detail.sample_size },
                  { label: "Vinnare / Förlorare", value: `${detail.winner_count} / ${detail.loser_count}` },
                  { label: "Tidsfönster",        value: detail.windows_observed },
                  { label: "Jämförelser",        value: detail.comparisons_performed },
                ].map((m) => (
                  <div key={m.label} className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3">
                    <p className="text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-500">{m.label}</p>
                    <p className="mt-1.5 text-base font-bold tabular-nums text-white">{m.value}</p>
                  </div>
                ))}
              </div>

              {/* Origin */}
              <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4">
                <p className="mb-3 text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-500">Ursprung</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  {[
                    { label: "Forskningsexperiment", value: detail.research_experiment_name ?? shortId(detail.research_experiment_id), hint: detail.research_experiment_status ?? "Ej kopplat" },
                    { label: "Datakälla",            value: dataSourceSwedish(detail.data_source), hint: "Skrivskyddad indata" },
                    { label: "Analyslogg",           value: shortId(detail.id), hint: detail.analysis_policy_version },
                    { label: "Fynd",                 value: `${detail.comparisons_performed} jämförelser`, hint: `${detail.features_tested} registrerade features` },
                  ].map((step, i) => (
                    <div key={step.label} className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 text-[9px] font-semibold text-cyan-400/70">{i + 1}</span>
                      <div className="min-w-0">
                        <p className="text-[9px] uppercase tracking-[0.10em] text-slate-500">{step.label}</p>
                        <p className="break-words text-xs font-medium text-white">{step.value}</p>
                        <p className="text-[10px] text-slate-500">{step.hint}</p>
                      </div>
                    </div>
                  ))}
                </div>
                {detail.research_experiment_id && (
                  <p className="mt-3 break-all text-[10px] text-slate-600">ID: {detail.research_experiment_id}</p>
                )}
              </div>

              {/* Evidence gate */}
              <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4">
                <div className="mb-3 flex items-center justify-between gap-3">
                  <p className="text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-500">Evidensport</p>
                  {policy ? (
                    <span className={`rounded-full border px-2 py-0.5 text-[9px] font-semibold uppercase tracking-[0.10em] ${policyStatusClass(policy.status)}`}>
                      {policyLabelSwedish(policy.status)}
                    </span>
                  ) : (
                    <span className="text-[9px] text-slate-600">Ej utvärderad</span>
                  )}
                </div>
                {!policy ? (
                  <p className="text-xs text-slate-400">Ingen bedömning har körts ännu.</p>
                ) : (
                  <>
                    <div className="mb-3 grid grid-cols-3 gap-2">
                      {[
                        { label: "Samma symbol",     value: policyMetrics?.same_symbol_replications ?? 0 },
                        { label: "Korsymbol",         value: policyMetrics?.cross_symbol_confirmations ?? 0 },
                        { label: "Godkända features", value: policyMetrics?.supported_feature_count ?? 0 },
                      ].map((m) => (
                        <div key={m.label} className="rounded-lg border border-white/[0.06] bg-white/[0.02] p-2.5 text-center">
                          <p className="text-[9px] text-slate-500">{m.label}</p>
                          <p className="mt-1 text-sm font-bold text-white">{m.value}</p>
                        </div>
                      ))}
                    </div>
                    {policyReasons.length > 0 && (
                      <div className="space-y-1.5">
                        {policyReasons.map((reason) => (
                          <div key={reason.code} className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                            <p className="text-[9px] font-semibold uppercase tracking-[0.10em] text-slate-400">
                              {reason.code.replaceAll("_", " ")}
                            </p>
                            <p className="mt-0.5 text-xs text-slate-300">{reason.message}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* Version info */}
              <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-3">
                <p className="text-[10px] text-slate-500">
                  Analyzer: {detail.analyzer_version} · Policy: {detail.analysis_policy_version} · Registry: {detail.feature_registry_version}
                </p>
                <p className="mt-1 text-[10px] text-slate-500">
                  Strategi: {detail.strategy_version} · Jämförelsemetod: {detail.multiple_comparisons_method}
                </p>
                {warnings.length > 0 && (
                  <div className="mt-2 rounded-lg border border-amber-300/15 bg-amber-300/[0.04] p-2">
                    <ul className="space-y-0.5 text-[10px] text-slate-400">
                      {warnings.map((w) => <li key={w}>• {w}</li>)}
                    </ul>
                  </div>
                )}
              </div>
            </div>

          ) : tab === "features" ? (
            <div className="p-5">
              {findings.length === 0 ? (
                <p className="py-8 text-center text-xs text-slate-500">Inga feature-jämförelser</p>
              ) : (
                <>
                  {/* Desktop table */}
                  <div className="hidden overflow-x-auto rounded-xl border border-white/[0.07] sm:block [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-white/[0.025] text-slate-400">
                        <tr>
                          {["Feature", "Status", "Effekt", "IC", "ICIR", "Riktning", "Konst.", "W-medel", "L-medel", "W/L"].map((h) => (
                            <th key={h} className="whitespace-nowrap px-3 py-2 font-medium">{h}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.05]">
                        {findings.map((f) => (
                          <tr key={f.id} className="hover:bg-white/[0.02]">
                            <td className="px-3 py-2 font-medium capitalize text-white">
                              <div className="flex items-center gap-1.5">
                                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${findingDotClass(f.status)}`} />
                                {f.feature_name.replaceAll("_", " ")}
                              </div>
                            </td>
                            <td className={`px-3 py-2 ${f.status === "signal" ? "font-medium text-emerald-300" : "text-slate-500"}`}>
                              {f.status === "signal" ? "Signal" : f.status === "no_signal" ? "Ingen" : f.status}
                            </td>
                            <td className="px-3 py-2 tabular-nums text-slate-300">{fixed(f.effect_size, 3)}</td>
                            <td className="px-3 py-2 tabular-nums text-cyan-200">{fixed(effectivenessMetric(f, "rank_ic"), 3)}</td>
                            <td className="px-3 py-2 tabular-nums text-cyan-200">{fixed(effectivenessMetric(f, "icir"), 3)}</td>
                            <td className="px-3 py-2 text-[10px] text-slate-300">{directionSwedish(f.direction)}</td>
                            <td className="px-3 py-2 tabular-nums text-slate-300">{consistency(f.direction_consistency)}</td>
                            <td className="px-3 py-2 tabular-nums text-slate-300">{fixed(f.winner_mean, 4)}</td>
                            <td className="px-3 py-2 tabular-nums text-slate-300">{fixed(f.loser_mean, 4)}</td>
                            <td className="px-3 py-2 tabular-nums text-slate-400">{f.winner_samples}/{f.loser_samples}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {/* Mobile list */}
                  <div className="overflow-hidden rounded-xl border border-white/[0.07] sm:hidden">
                    {findings.map((f) => (
                      <div key={f.id} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                        <div className="mb-1 flex items-center gap-2">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${findingDotClass(f.status)}`} />
                          <span className="truncate text-[11px] font-semibold capitalize text-white">{f.feature_name.replaceAll("_", " ")}</span>
                          <span className="flex-1" />
                          <span className={`shrink-0 text-[10px] font-medium ${f.status === "signal" ? "text-emerald-300" : "text-slate-500"}`}>
                            {f.status === "signal" ? "Signal" : "Ingen"}
                          </span>
                        </div>
                        <div className="flex items-center gap-3 pl-3 text-[10px] text-slate-500">
                          <span>eff. {fixed(f.effect_size, 3)}</span>
                          <span>IC {fixed(effectivenessMetric(f, "rank_ic"), 3)}</span>
                          <span>ICIR {fixed(effectivenessMetric(f, "icir"), 3)}</span>
                          <span>{consistency(f.direction_consistency)} kons.</span>
                          <span className="ml-auto">{f.winner_samples}W/{f.loser_samples}L</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>

          ) : tab === "regimer" ? (
            // Regimer tab
            <div className="space-y-5 p-5">
              {/* Failure modes */}
              <div>
                <p className="mb-2 text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-500">Varningszoner</p>
                {failureModes.length === 0 ? (
                  <p className="text-xs text-slate-500">Inga varningszoner identifierade</p>
                ) : (
                  <>
                    <div className="hidden overflow-hidden rounded-xl border border-white/[0.07] sm:block">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-400">
                          <tr>
                            {["Trend", "Volatilitet", "Smp.", "W", "L", "W%", "Avk."].map((h) => (
                              <th key={h} className="px-3 py-2 font-medium">{h}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.05]">
                          {failureModes.map((row, i) => (
                            <tr key={i} className="hover:bg-white/[0.02]">
                              <td className="px-3 py-2 font-medium text-white">{row.primary_regime ?? "—"}</td>
                              <td className="px-3 py-2 text-slate-300">{row.volatility_state ?? "—"}</td>
                              <td className="px-3 py-2 tabular-nums text-slate-300">{row.samples ?? 0}</td>
                              <td className="px-3 py-2 tabular-nums text-emerald-300">{row.wins ?? 0}</td>
                              <td className="px-3 py-2 tabular-nums text-rose-300">{row.losses ?? 0}</td>
                              <td className="px-3 py-2 tabular-nums text-rose-300">{pct(row.win_rate_pct)}</td>
                              <td className="px-3 py-2 tabular-nums text-rose-300">{pct(row.mean_return_pct)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="overflow-hidden rounded-xl border border-white/[0.07] sm:hidden">
                      {failureModes.map((row, i) => (
                        <div key={i} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                          <div className="mb-1 flex items-center justify-between">
                            <span className="text-[11px] font-semibold text-white">{row.primary_regime ?? "—"}</span>
                            <span className="text-[10px] tabular-nums text-rose-300">{pct(row.win_rate_pct)}</span>
                          </div>
                          <div className="text-[10px] text-slate-500">
                            {row.volatility_state ?? "—"} · {row.samples ?? 0} smp ·{" "}
                            <span className="text-emerald-300">{row.wins ?? 0}W</span>
                            /<span className="text-rose-300">{row.losses ?? 0}L</span>
                            {" "}· avk. {pct(row.mean_return_pct)}
                          </div>
                        </div>
                      ))}
                    </div>
                  </>
                )}
              </div>

              {/* Regime overview */}
              <div>
                <p className="mb-2 text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-500">Regimöversikt</p>
                {regimes.length === 0 ? (
                  <p className="text-xs text-slate-500">Inga regimer observerade</p>
                ) : (
                  <>
                    <div className="hidden overflow-hidden rounded-xl border border-white/[0.07] sm:block">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-400">
                          <tr>
                            {["Trend", "Volatilitet", "Smp.", "W/L", "W%", "Avk.", "Bäst", "Sämst"].map((h) => (
                              <th key={h} className="px-3 py-2 font-medium">{h}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.05]">
                          {regimes.map((row, i) => {
                            const wr = numeric(row.win_rate_pct);
                            const mr = numeric(row.mean_return_pct);
                            return (
                              <tr key={i} className="hover:bg-white/[0.02]">
                                <td className="px-3 py-2 font-medium text-white">{row.primary_regime ?? "—"}</td>
                                <td className="px-3 py-2 text-slate-300">{row.volatility_state ?? "—"}</td>
                                <td className="px-3 py-2 tabular-nums text-slate-300">{row.samples ?? 0}</td>
                                <td className="px-3 py-2 tabular-nums">
                                  <span className="text-emerald-300">{row.wins ?? 0}</span>
                                  <span className="text-slate-600">/</span>
                                  <span className="text-rose-300">{row.losses ?? 0}</span>
                                </td>
                                <td className={`px-3 py-2 tabular-nums font-medium ${wr !== null && wr >= 50 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.win_rate_pct)}</td>
                                <td className={`px-3 py-2 tabular-nums font-medium ${mr !== null && mr >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.mean_return_pct)}</td>
                                <td className="px-3 py-2 tabular-nums text-slate-400">{pct(row.mean_mfe_pct)}</td>
                                <td className="px-3 py-2 tabular-nums text-slate-400">{pct(row.mean_mae_pct)}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                    <div className="overflow-hidden rounded-xl border border-white/[0.07] sm:hidden">
                      {regimes.map((row, i) => {
                        const wr = numeric(row.win_rate_pct);
                        const mr = numeric(row.mean_return_pct);
                        return (
                          <div key={i} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                            <div className="mb-1 grid grid-cols-[1fr_auto_auto_auto] items-center gap-x-3">
                              <span className="truncate text-[11px] font-semibold text-white">{row.primary_regime ?? "—"}</span>
                              <span className="text-[10px] tabular-nums">
                                <span className="text-emerald-300">{row.wins ?? 0}</span>
                                <span className="text-slate-600">/</span>
                                <span className="text-rose-300">{row.losses ?? 0}</span>
                              </span>
                              <span className={`text-[10px] tabular-nums ${wr !== null && wr >= 50 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.win_rate_pct)}</span>
                              <span className={`text-right text-[10px] tabular-nums ${mr !== null && mr >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.mean_return_pct)}</span>
                            </div>
                            <div className="text-[10px] text-slate-500">
                              {row.volatility_state ?? "—"} · {row.samples ?? 0} smp · bäst {pct(row.mean_mfe_pct)} / sämst {pct(row.mean_mae_pct)}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </>
                )}
              </div>
            </div>
          ) : (
            <ProvenancePanel provenance={provenance} />
          )}
          </div>
        </div>
      </div>
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

export function LearningAnalysisSection({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const la = t.learningAnalysis;
  const supabase = useMemo(() => createClient(), []);

  // List
  const [analyses, setAnalyses]     = useState<AnalysisSummary[]>(analysisListCache?.analyses ?? []);
  const [listLoading, setListLoading] = useState(!analysisListCache);
  const [listError, setListError]   = useState("");
  const loadingRef = useRef(false);

  // Filters
  const [evidenceFilter, setEvidenceFilter] = useState("all");
  const [sourceFilter, setSourceFilter]     = useState("all");
  const [symbolFilter, setSymbolFilter]     = useState("all");
  const [lineageFilter, setLineageFilter]   = useState("all");

  // Popup
  const [popupId, setPopupId]           = useState<string | null>(null);
  const [popupTab, setPopupTab]         = useState<AnalysisTab>("resultat");
  const [popupDetail, setPopupDetail]   = useState<AnalysisDetail | null>(null);
  const [popupFindings, setPopupFindings] = useState<Finding[]>([]);
  const [popupPolicy, setPopupPolicy]   = useState<EvidencePolicyEvaluation | null>(null);
  const [popupProvenance, setPopupProvenance] = useState<AnalysisProvenance | null>(null);
  const [popupLoading, setPopupLoading] = useState(false);
  const detailCacheRef = useRef(
    new Map<string, {
      detail: AnalysisDetail;
      findings: Finding[];
      policy: EvidencePolicyEvaluation | null;
      provenance: AnalysisProvenance | null;
      loadedAt: number;
    }>()
  );

  async function fetchList(silent = false) {
    if (loadingRef.current || !apiUrl) return;
    loadingRef.current = true;
    if (!silent) setListLoading(true);
    try {
      const token = await requireAccessToken(supabase);
      const res = await fetch(`${apiUrl}/v1/learning/analyses?limit=100`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (!res.ok) throw new Error("Could not load learning analyses");
      const payload = (await res.json()) as { analyses: AnalysisSummary[] };
      const next = payload.analyses ?? [];
      analysisListCache = { analyses: next };
      setAnalyses(next);
    } catch (e) {
      setListError(e instanceof Error ? e.message : "Learning analyses unavailable");
    } finally {
      loadingRef.current = false;
      setListLoading(false);
    }
  }

  async function openAnalysis(id: string) {
    setPopupId(id);
    setPopupTab("resultat");
    setPopupDetail(null);
    setPopupFindings([]);
    setPopupPolicy(null);
    setPopupProvenance(null);

    const cached = detailCacheRef.current.get(id);
    if (cached && Date.now() - cached.loadedAt < 60_000) {
      setPopupDetail(cached.detail);
      setPopupFindings(cached.findings);
      setPopupPolicy(cached.policy);
      setPopupProvenance(cached.provenance);
      return;
    }

    setPopupLoading(true);
    try {
      const token = await requireAccessToken(supabase);
      const [detailRes, findingsRes, policyRes, provenanceRes] = await Promise.all([
        fetch(`${apiUrl}/v1/learning/analyses/${id}`,               { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
        fetch(`${apiUrl}/v1/learning/analyses/${id}/findings`,       { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
        fetch(`${apiUrl}/v1/learning/analyses/${id}/evidence-policy`,{ headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
        fetch(`${apiUrl}/v1/learning/analyses/${id}/provenance?limit=25`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
      ]);
      if (!detailRes.ok || !findingsRes.ok) throw new Error("Could not load analysis details");
      const nextDetail   = (await detailRes.json()) as AnalysisDetail;
      const nextFindings = ((await findingsRes.json()) as { findings: Finding[] }).findings ?? [];
      const nextPolicy   = policyRes.status === 404 ? null : ((await policyRes.json()) as EvidencePolicyEvaluation);
      const nextProvenance = provenanceRes.ok
        ? ((await provenanceRes.json()) as AnalysisProvenance)
        : null;
      detailCacheRef.current.set(id, {
        detail: nextDetail,
        findings: nextFindings,
        policy: nextPolicy,
        provenance: nextProvenance,
        loadedAt: Date.now(),
      });
      setPopupDetail(nextDetail);
      setPopupFindings(nextFindings);
      setPopupPolicy(nextPolicy);
      setPopupProvenance(nextProvenance);
    } catch (e) {
      setListError(e instanceof Error ? e.message : "Could not load analysis");
    } finally {
      setPopupLoading(false);
    }
  }

  useEffect(() => {
    fetchList(!!analysisListCache);
  }, [apiUrl]);

  const evidenceOptions = useMemo(
    () => Array.from(new Set(analyses.map((a) => a.evidence_quality))).sort(),
    [analyses],
  );
  const sourceOptions = useMemo(
    () => Array.from(new Set(analyses.map((a) => a.data_source))).sort(),
    [analyses],
  );
  const symbolOptions = useMemo(
    () => Array.from(new Set(analyses.map((a) => a.symbol).filter((v): v is string => Boolean(v)))).sort(),
    [analyses],
  );
  const lineageOptions = useMemo(
    () => Array.from(new Set(analyses.map((a) => a.lineage).filter((v): v is string => Boolean(v)))).sort(),
    [analyses],
  );

  const visibleAnalyses = useMemo(
    () =>
      analyses.filter(
        (a) =>
          (evidenceFilter === "all" || a.evidence_quality === evidenceFilter) &&
          (sourceFilter   === "all" || a.data_source      === sourceFilter)   &&
          (symbolFilter   === "all" || a.symbol           === symbolFilter)   &&
          (lineageFilter  === "all" || a.lineage          === lineageFilter),
      ),
    [analyses, evidenceFilter, sourceFilter, symbolFilter, lineageFilter],
  );

  return (
    <div className="flex flex-col gap-4">
      {listError && (
        <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-xs text-rose-200">
          {listError}
        </div>
      )}

      {/* Filters */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <FilterSelect
          value={evidenceFilter}
          onChange={setEvidenceFilter}
          options={[{ value: "all", label: la.filterAllEvidence }, ...evidenceOptions.map((v) => ({ value: v, label: evidenceSwedish(v) }))]}
        />
        <FilterSelect
          value={sourceFilter}
          onChange={setSourceFilter}
          options={[{ value: "all", label: la.filterAllSources }, ...sourceOptions.map((v) => ({ value: v, label: dataSourceSwedish(v) }))]}
        />
        <FilterSelect
          value={symbolFilter}
          onChange={setSymbolFilter}
          options={[{ value: "all", label: la.filterAllSymbols }, ...symbolOptions.map((v) => ({ value: v, label: v }))]}
        />
        <FilterSelect
          value={lineageFilter}
          onChange={setLineageFilter}
          options={[{ value: "all", label: la.filterAllLineages }, ...lineageOptions.map((v) => ({ value: v, label: v }))]}
        />
      </div>

      {/* List */}
      <div className="overflow-hidden rounded-2xl border border-white/[0.07] bg-black/20 shadow-[0_20px_80px_rgba(0,0,0,1),0_8px_30px_rgba(0,0,0,0.8),0_0_0_1px_rgba(255,255,255,0.22),0_0_50px_rgba(255,255,255,0.14)]">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.06] px-4 py-2.5">
          <p className="text-[9px] font-semibold uppercase tracking-[0.16em] text-slate-500">
            {la.sidebarHeading}
          </p>
          <div className="flex items-center gap-2">
            <span className="text-[9px] text-slate-600">
              {visibleAnalyses.length}{analyses.length !== visibleAnalyses.length ? `/${analyses.length}` : ""}
            </span>
            <button
              type="button"
              onClick={() => fetchList(false)}
              disabled={listLoading}
              className="flex h-5 w-5 items-center justify-center rounded-md text-slate-600 transition-all hover:text-slate-300 disabled:opacity-40"
            >
              <svg
                viewBox="0 0 16 16"
                className={`h-3 w-3 transition-transform duration-500 ${listLoading ? "animate-spin" : ""}`}
                fill="none"
              >
                <path d="M13.5 8A5.5 5.5 0 1 1 10 3.07" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M10 1v2.5H12.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
        </div>

        {/* Column labels — desktop */}
        <div className="hidden items-center gap-3 border-b border-white/[0.04] px-4 py-1.5 text-[9px] font-medium uppercase tracking-[0.14em] text-slate-600 sm:flex">
          <span className="h-1.5 w-1.5 shrink-0" />
          <span className="min-w-0 flex-1">Strategi</span>
          <div className="flex shrink-0 items-center gap-5">
            <span className="w-28">Evidens</span>
            <span className="w-28">Källa</span>
            <span className="w-12 text-right">Signal</span>
            <span className="w-[4.5rem] text-right">Datum</span>
          </div>
        </div>
        {/* Column labels — mobile */}
        <div className="grid grid-cols-[1fr_auto] gap-x-3 border-b border-white/[0.04] px-4 py-1.5 text-[9px] font-medium uppercase tracking-[0.14em] text-slate-600 sm:hidden">
          <span>Strategi</span>
          <span className="text-right">Evidens</span>
        </div>

        {/* Scrollable list */}
        <div className="h-[calc(100svh-260px)] overflow-y-auto [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]">
          {listLoading && visibleAnalyses.length === 0 && (
            <div className="flex items-center justify-center py-10">
              <span className="text-[10px] text-slate-600">{la.loadingTitle}</span>
            </div>
          )}
          {!listLoading && visibleAnalyses.length === 0 && (
            <div className="flex items-center justify-center py-10">
              <span className="text-[10px] text-slate-600">{la.noMatchTitle}</span>
            </div>
          )}

          {visibleAnalyses.map((analysis) => (
            <button
              key={analysis.id}
              type="button"
              onClick={() => openAnalysis(analysis.id)}
              className="group w-full border-b border-white/[0.04] px-4 py-3 text-left transition-colors hover:bg-white/[0.04] last:border-0"
            >
              {/* Desktop row */}
              <div className="hidden items-center gap-3 sm:flex">
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${evidenceDotClass(analysis.evidence_quality)}`} />
                <div className="flex min-w-0 flex-1 items-baseline gap-2">
                  <span className="truncate text-xs font-medium text-slate-200 transition-colors group-hover:text-white">
                    {analysis.lineage ?? la.noStrategy}
                  </span>
                  <span className="shrink-0 text-[10px] text-slate-600">{analysis.symbol ?? "—"}</span>
                </div>
                <div className="flex shrink-0 items-center gap-5">
                  <span className={`w-28 text-xs font-medium ${evidenceTextClass(analysis.evidence_quality)}`}>
                    {evidenceSwedish(analysis.evidence_quality)}
                  </span>
                  <span className="w-28 text-[10px] text-slate-400">{dataSourceSwedish(analysis.data_source)}</span>
                  <span className="w-12 text-right text-xs tabular-nums text-white">{analysis.winner_count}</span>
                  <span suppressHydrationWarning className="w-[4.5rem] text-right text-[10px] text-slate-600">
                    {shortDate(analysis.created_at)}
                  </span>
                </div>
              </div>
              {/* Mobile row — 2-line */}
              <div className="sm:hidden">
                <div className="mb-1 flex items-center gap-2">
                  <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${evidenceDotClass(analysis.evidence_quality)}`} />
                  <span className="truncate text-[11px] font-medium text-slate-200 transition-colors group-hover:text-white">
                    {analysis.lineage ?? la.noStrategy}
                  </span>
                  <span className="flex-1" />
                  <span className={`shrink-0 text-[11px] font-medium ${evidenceTextClass(analysis.evidence_quality)}`}>
                    {evidenceSwedish(analysis.evidence_quality)}
                  </span>
                </div>
                <div className="flex items-center gap-3 pl-3 text-[10px] text-slate-500">
                  <span>{analysis.symbol ?? "—"}</span>
                  <span>{dataSourceSwedish(analysis.data_source)}</span>
                  <span>{analysis.winner_count} {la.signals}</span>
                  <span suppressHydrationWarning className="ml-auto">{shortDate(analysis.created_at)}</span>
                </div>
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Popup */}
      {popupId !== null && (
        <AnalysisPopup
          detail={popupDetail}
          findings={popupFindings}
          policy={popupPolicy}
          provenance={popupProvenance}
          loading={popupLoading}
          tab={popupTab}
          onTabChange={setPopupTab}
          onClose={() => {
            setPopupId(null);
            setPopupDetail(null);
            setPopupFindings([]);
            setPopupPolicy(null);
            setPopupProvenance(null);
          }}
        />
      )}
    </div>
  );
}
