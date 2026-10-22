"use client";

// Strategy advisor: deterministic diagnosis of why agents do not trade or do
// not make money, what is broken in the flow, and what to test next. The
// backend report carries no execution authority. The optional AI synthesis
// only explains and ranks the deterministic findings; it never changes them.

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useLang } from "../i18n/context";
import { useT } from "../i18n/useT";
import { fill } from "../i18n/labels";
import {
  Chip,
  Empty,
  Expandable,
  Label,
  Stat,
  Tile,
  TileTitle,
  apiGet,
  useLoad,
  type ChipTone,
} from "./sage-live-tiles";
import { SAGE, num, signUsd, toneColor } from "./sage-ui";
import { AdvisorIssuesSection } from "./strategy-advisor-issues";
import { AdvisorResearchStrategies } from "./research-analysis";
import type { AdvisorResearchAnalyses } from "./research-analysis-model";
import { currentSynthesis, previousSynthesis } from "./advisor-issues-model";

type LocalText = { sv: string; en: string };
type Lang = "sv" | "en";

type Severity = "critical" | "warning" | "info";
type Category = "flow" | "no_trades" | "profitability" | "learning" | "research";
type ReportStatus = "CRITICAL" | "ATTENTION" | "INCOMPLETE" | "OK";

type AdvisorFinding = {
  id: string;
  code: string;
  severity: Severity;
  category: Category;
  scope: Record<string, unknown>;
  title: LocalText;
  detail: LocalText;
  action: LocalText;
  evidence: Record<string, unknown>;
  evidence_strength: string | null;
  evidence_tier: string | null;
  problem_domain: string | null;
  hypothesis_family: string | null;
  validation_path: string[] | null;
};

type RootCause = {
  classification: string;
  confidence: string;
  summary: LocalText;
  blockers: string[];
  insufficient_evidence: boolean;
  gate_integrity_ok: boolean;
  threshold_analysis: {
    entry_threshold: number | null;
    min_confidence: number | null;
    max_score: number | null;
    p90_score: number | null;
    gap_to_threshold: number | null;
    near_misses_within_0_05: number;
    decisions: number;
  };
  normalization: {
    live_policy: string;
    legacy_retained_v1: { max_reachable_buy_score: number | null; buy_reachable: boolean } | null;
    active_contributors_v2: { max_reachable_buy_score: number | null; buy_reachable: boolean } | null;
    v2_unlocks_buy: boolean;
    v2_blocked_by_required_gate: boolean;
    required_component_gate_under_v2: { mode: string | null; passed: boolean | null; missing_required_components: string[] };
    safety_check: { required_component_gate_enforced_under_v2: boolean; normalization_cannot_bypass_required_components: boolean };
  };
};

type Recommendation = {
  id: string;
  agent_id: string;
  code: string;
  priority: number;
  root_cause_code: string | null;
  problem_domain: string;
  title: LocalText;
  rationale: LocalText;
  evidence: Record<string, unknown>;
  evidence_tier: string;
  insufficient_evidence: boolean;
  economic_rationale?: EconomicRationale | null;
  expected_effect: { kind: string; estimate: unknown; unit: string; basis: LocalText };
  uncertainty: { level: string; reasons: LocalText[] };
  proposed_change: {
    kind: string;
    parameter: string | null;
    direction: string | null;
    current_value?: string | null;
    candidate_values?: string[];
    registry_bounds?: { hard_min: string; hard_max: string } | null;
  };
  validation: {
    mechanism: string;
    path: string[];
    status: string;
    run_id: string | null;
    candidate_id: string | null;
    blockers: string[];
    queueable: boolean;
    queue_enabled: boolean;
    genome_identity?: GenomeIdentity | null;
    parent?: { kind: string; missing_keys?: string[]; filled_runtime_defaults?: Record<string, unknown> } | null;
    follow_up?: HypothesisFollowUp | null;
  };
};

type GenomeIdentity = {
  relation: string | null;
  legacy: boolean;
  validation_parent_kind?: string | null;
  missing_keys: string[];
  filled_runtime_defaults: Record<string, string>;
  identity_basis: string | null;
};

type HypothesisFollowUp = {
  stage: string | null;
  outcome: string | null;
  reason_code: string | null;
  lesson: { code?: string; text?: LocalText; economic_result?: EconomicResult } | null;
  evolution_run_id?: string | null;
  candidate_id?: string | null;
  updated_at?: string | null;
};

type InactivityAnalysis = {
  version: string;
  window_days: number;
  classification: string;
  confidence: string;
  explanation: LocalText;
  summary: {
    decisions: number;
    periods_qualified: number;
    periods_with_near_misses: number;
    regimes_seen: string[];
    regimes_with_near_misses: string[];
    max_score: number | string | null;
    gap_to_threshold: number | string | null;
  };
  hypothesis: {
    kind: string;
    parameter: string | null;
    direction: string | null;
    evidence_tier: string;
    blockers: string[];
    eligible_for_autonomous_validation: boolean;
  } | null;
  evidence_gaps?: EvidenceGap[];
  reassessment?: { trigger: string; decision_rate_per_day: number | string | null; estimated_days_to_decision_floor: number | null } | null;
  persisted: { hand_off: { status?: string; reason?: string | null; evolution_run_id?: string | null }; observed_at: string | null; current_dataset: boolean } | null;
};

type EconomicRationale = {
  agent_status: string;
  problem: string;
  why: LocalText;
  mechanism: LocalText;
  expected_effect: Record<string, unknown>;
  required_proof: string[];
  eligible: boolean;
  blockers: string[];
  abstain_is_correct: boolean;
  priority_score: number | string | null;
  priority_unit: string;
};

type MissedOpportunity = {
  kind: string;
  horizon_minutes: number;
  n: number;
  mean_net_value_pct: number | string | null;
  profitable_share: number | string | null;
  verdict: string;
  expected_net_pct_per_week: number | string | null;
  test: { tier: string };
};

type EconomicCase = {
  status: string;
  problem: string;
  problem_text: LocalText;
  metrics: {
    closed_trades: number;
    net_pnl_usd: number | string | null;
    costs_usd: number | string | null;
    expected_net_value_per_trade_usd: number | string | null;
    mean_net_return_pct: number | string | null;
    win_rate_pct: number | null;
    round_trip_cost_pct: number | string | null;
  };
  missed_opportunities: Record<string, MissedOpportunity> | null;
};

type EconomicResult = {
  verdict: string;
  classification: string | null;
  decision: string | null;
  holdout_per_symbol: Record<string, { mean_return_delta_pct: string | null; paired_windows: number | null }>;
  risk_adjusted: Record<string, { passed: boolean | null; deltas: Record<string, string> | null; reason: string | null }>;
};

type ProcessStep = {
  step: string;
  status: string;
  reason: string | null;
  detail: LocalText | null;
  facts: Record<string, unknown>;
};

type AgentProcess = {
  version: string;
  steps: ProcessStep[];
  current_step: string | null;
  current_status: string | null;
  blocked_at: string | null;
  blocking_reason: string | null;
  outcome: string | null;
  terminal: boolean;
};

type EvidenceGap = {
  code: string;
  required: unknown;
  observed: unknown;
  remaining: number | null;
  blocks: string;
  text: LocalText;
};

type HypothesisOutcome = {
  hypothesis_identity_fingerprint: string;
  lineage: string | null;
  parameter: string | null;
  direction: string | null;
  stage: string;
  outcome: string;
  reason_code: string | null;
  lesson: { code?: string; text?: LocalText } | null;
  updated_at: string | null;
};

type AutonomyRunAgent = {
  agent_id: string;
  agent_number: number | null;
  lineage: string | null;
  analysed: boolean;
  classification?: string | null;
  hand_off_status?: string | null;
  reason?: string | null;
};

type AutonomyLastRun = {
  status: string;
  observed_at: string | null;
  counts: Record<string, number | null>;
  missing_sources: string[];
  agents: AutonomyRunAgent[];
  error: string | null;
};

type AutonomyStatus = {
  last_run?: AutonomyLastRun | null;
  research_auto_challenger_enabled?: boolean;
  learning_analyzer_track_enabled?: boolean;
  auto_hypothesis_enabled: boolean;
  followup_enabled: boolean;
  validation_queue_enabled: boolean;
  research_auto_parameter_evolution_enabled: boolean;
  hypotheses_tracked: number;
  stages: Record<string, number>;
  outcomes: Record<string, number>;
  inactivity_classifications: Record<string, number>;
  ai_calls: boolean;
};

type AdvisorAgentRow = {
  agent_id: string;
  agent_number: number | null;
  lineage: string | null;
  lifecycle_state: string | null;
  execution_halted: boolean;
  evaluations: number | null;
  buy_requests: number | null;
  approved_entries: number | null;
  submitted_buy_orders: number | null;
  filled_buy_decisions: number | null;
  top_rejection_reason: string | null;
  outcomes: number | null;
  win_rate_pct: number | null;
  net_pnl_usd: number | string | null;
  primary_issue: string | null;
  root_cause: RootCause | null;
  recommendations: Recommendation[];
  genome_identity?: GenomeIdentity | null;
  inactivity?: InactivityAnalysis | null;
  process?: AgentProcess | null;
  economics?: EconomicCase | null;
  evidence_status: {
    decisions_in_window: number;
    closed_outcomes_in_window: number | null;
    sufficient_for_no_trade_analysis: boolean;
    sufficient_for_profitability_analysis: boolean;
    statistically_supported_findings: number;
  } | null;
};

type AiSynthesis = {
  semantic_fingerprint?: string;
  provider: string;
  model: string;
  estimated_cost_usd: number | string | null;
  created_at: string;
  synthesis: {
    headline: LocalText;
    flow_summary: LocalText | null;
    agents: {
      agent_id: string;
      explanation: LocalText;
      caveats: LocalText[];
      /** Findings the explanation rests on (validated against the report). */
      cited_finding_ids?: string[];
      grounded?: boolean;
      unsupported_certainty?: boolean;
    }[];
    priorities: { recommendation_id: string; rank: number; reason: LocalText }[];
  };
  validation: Record<string, unknown>;
};

export type AdvisorReport = {
  version: string;
  generated_at: string;
  window: { decision_hours: number; outcome_days: number };
  status: ReportStatus;
  headline: LocalText;
  summary: {
    critical: number;
    warning: number;
    info: number;
    agents_total: number;
    agents_with_entries: number | null;
    agents_with_buy_fills: number | null;
    agents_profitable: number;
    closed_outcomes: number | null;
    net_pnl_usd: number | string | null;
    friction_usd: number | string | null;
    break_even_move_pct: number | string | null;
  };
  findings: AdvisorFinding[];
  agents: AdvisorAgentRow[];
  recommendations: Recommendation[];
  hypothesis_outcomes?: HypothesisOutcome[];
  /** Research strategies by market regime, tail risk and liquidity stress
   *  (development blocks only); absent on older APIs. */
  research_strategy_analyses?: AdvisorResearchAnalyses | null;
  autonomy?: AutonomyStatus | null;
  /** Only ever the synthesis of this exact diagnosis. */
  ai_synthesis: AiSynthesis | null;
  /** Newest synthesis of an earlier diagnosis; never a current conclusion. */
  ai_synthesis_previous?: AiSynthesis | null;
  /** Fingerprint of the diagnosis; compare with ai_synthesis.semantic_fingerprint. */
  semantic_fingerprint?: string;
  evidence_fingerprint: string;
  limitations: LocalText[];
};

export type AdvisorActions = {
  queueValidation: (recommendationId: string) => Promise<{ status: string; validation_status?: string; evolution_run_id?: string }>;
  synthesize: () => Promise<AiSynthesis & { cached: boolean }>;
};

const CATEGORIES: Category[] = ["flow", "no_trades", "profitability", "learning", "research"];

const SEVERITY_TONE: Record<Severity, ChipTone> = { critical: "neg", warning: "warn", info: "neutral" };
/** Card left-edge colour for a chip tone, so a card's colour matches its chip. */
const TONE_ACCENT: Record<ChipTone, string> = {
  neg: SAGE.NEG,
  warn: "#d59f00",
  pos: SAGE.POS,
  accent: SAGE.ACCENT,
  neutral: "#b6c6b9",
};

/** Section heading inside the advisor body: divider, title and a count. */
function SectionHeader({ title, count }: { title: string; count?: number }) {
  return (
    <div className="mt-6 flex items-center gap-2 border-t pt-4" style={{ borderColor: SAGE.BORDER }}>
      <h3 className="text-sm font-semibold text-slate-800">{title}</h3>
      {count !== undefined && <Chip>{count}</Chip>}
    </div>
  );
}
const STATUS_TONE: Record<ReportStatus, ChipTone> = { CRITICAL: "neg", ATTENTION: "warn", INCOMPLETE: "warn", OK: "pos" };
const TIER_TONE: Record<string, ChipTone> = {
  deterministic: "accent",
  statistically_supported: "pos",
  indicative: "warn",
  observation: "neutral",
};
const ROOT_CAUSE_TONE: Record<string, ChipTone> = {
  trading: "pos",
  neutral_market_signal: "neutral",
  insufficient_evidence: "neutral",
  weak_signal: "warn",
  safety_filter_block: "neutral",
  risk_guard_block: "warn",
  missing_ai_component: "neg",
  mathematically_unreachable: "neg",
  technically_broken: "neg",
  execution_halted: "neg",
};
const PROCESS_TONE: Record<string, ChipTone> = {
  done: "pos",
  active: "accent",
  waiting: "warn",
  blocked: "neg",
  failed: "neg",
  not_started: "neutral",
  not_applicable: "neutral",
};
const INACTIVITY_TONE: Record<string, ChipTone> = {
  legitimate_waiting: "neutral",
  miscalibrated_threshold: "warn",
  structural: "neg",
  technical_fault: "neg",
  trading: "pos",
  insufficient_evidence: "neutral",
};
const OUTCOME_TONE: Record<string, ChipTone> = {
  pending: "neutral",
  supported: "pos",
  not_supported: "neg",
  inconclusive: "warn",
  blocked: "warn",
};
const VALIDATION_TONE: Record<string, ChipTone> = {
  not_queued: "neutral",
  queued: "accent",
  running: "accent",
  validated: "pos",
  challenger: "pos",
  promoted: "pos",
  rejected: "neg",
  blocked: "neg",
  failed: "neg",
};

const humanize = (value: string | null | undefined) => (value ? value.replace(/_/g, " ") : "—");
const fixed = (value: number | null | undefined, digits = 3) =>
  value === null || value === undefined ? "—" : Number.isInteger(value) ? String(value) : value.toFixed(digits);
const label = (map: unknown, key: string | null | undefined) =>
  key ? ((map as Record<string, string>)[key] ?? humanize(key)) : "—";

/** Evidence is shown verbatim, with long floats rounded for readability. */
function formatEvidence(evidence: Record<string, unknown>): string {
  return JSON.stringify(
    evidence,
    (_key, value) =>
      typeof value === "number" && !Number.isInteger(value) ? Math.round(value * 10_000) / 10_000 : value,
    2,
  );
}

function formatEstimate(estimate: unknown): string {
  if (estimate === null || estimate === undefined) return "—";
  if (typeof estimate === "number") return Number.isInteger(estimate) ? String(estimate) : estimate.toFixed(2);
  if (typeof estimate === "boolean") return estimate ? "✓" : "—";
  if (typeof estimate === "object") {
    return Object.entries(estimate as Record<string, unknown>)
      .map(([key, value]) => `${key} → ${String(value)}`)
      .join(" · ");
  }
  return String(estimate);
}

function EvidenceDetails({ evidence }: { evidence: Record<string, unknown> }) {
  const t = useT().advisor;
  if (!evidence || Object.keys(evidence).length === 0) return null;
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-slate-500">{t.evidence}</summary>
      <pre
        className="sage-scroll mt-1 max-h-60 overflow-auto whitespace-pre-wrap break-all rounded-lg p-2 text-slate-600"
        style={{ background: SAGE.SURFACE }}
      >
        {formatEvidence(evidence)}
      </pre>
    </details>
  );
}

function FindingCard({ finding, lang }: { finding: AdvisorFinding; lang: Lang }) {
  const t = useT().advisor;
  return (
    <Expandable
      card
      accent={TONE_ACCENT[SEVERITY_TONE[finding.severity] ?? "neutral"]}
      defaultOpen={finding.severity === "critical"}
      title={
        <>
          <Chip tone={SEVERITY_TONE[finding.severity] ?? "neutral"}>{label(t.severity, finding.severity)}</Chip>
          <span className="text-sm font-medium text-slate-700">{finding.title[lang]}</span>
        </>
      }
      right={
        finding.evidence_tier ? (
          <Chip tone={TIER_TONE[finding.evidence_tier] ?? "neutral"}>{label(t.tiers, finding.evidence_tier)}</Chip>
        ) : undefined
      }
    >
      <div className="space-y-2 text-sm">
        <p className="text-slate-600">{finding.detail[lang]}</p>
        <div className="rounded-lg border px-3 py-2" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
          <Label>{t.action}</Label>
          <p className="mt-1 text-slate-700">{finding.action[lang]}</p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {finding.problem_domain && <Chip>{t.domain}: {label(t.domains, finding.problem_domain)}</Chip>}
          {finding.hypothesis_family && <Chip tone="accent">{t.hypothesis}: {humanize(finding.hypothesis_family)}</Chip>}
          {finding.evidence_strength && <Chip>{t.strength}: {label(t.strengthLabels, finding.evidence_strength)}</Chip>}
        </div>
        {finding.validation_path && (
          <p className="text-xs text-slate-500">{t.validation}: {finding.validation_path.map(humanize).join(" → ")}</p>
        )}
        <EvidenceDetails evidence={finding.evidence} />
      </div>
    </Expandable>
  );
}

function RecommendationCard({
  rec,
  lang,
  aiRank,
  aiReason,
  onQueue,
}: {
  rec: Recommendation;
  lang: Lang;
  aiRank: number | null;
  aiReason: LocalText | null;
  onQueue?: (id: string) => Promise<string>;
}) {
  const t = useT().advisor;
  const da = useT().dashboard.advisor;
  const [queueState, setQueueState] = useState<{ busy: boolean; message: string | null; tone: ChipTone }>({
    busy: false,
    message: null,
    tone: "neutral",
  });
  const change = rec.proposed_change;
  const validation = rec.validation;
  const queue = async () => {
    if (!onQueue) return;
    setQueueState({ busy: true, message: null, tone: "neutral" });
    try {
      const message = await onQueue(rec.id);
      setQueueState({ busy: false, message, tone: "pos" });
    } catch (error: unknown) {
      setQueueState({ busy: false, message: `${t.queueFailed}: ${error instanceof Error ? error.message : "?"}`, tone: "neg" });
    }
  };
  return (
    <div className="rounded-lg border p-3" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
      <div className="flex flex-wrap items-center gap-1.5">
        <Chip tone="accent">#{rec.priority}</Chip>
        {aiRank !== null && <Chip tone="pos">{t.aiPriority} {aiRank}</Chip>}
        <span className="text-sm font-medium text-slate-800">{rec.title[lang]}</span>
      </div>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        <Chip>{t.domain}: {label(t.domains, rec.problem_domain)}</Chip>
        <Chip tone={TIER_TONE[rec.evidence_tier] ?? "neutral"}>{t.evidenceTier}: {label(t.tiers, rec.evidence_tier)}</Chip>
        {rec.insufficient_evidence && <Chip tone="warn">{t.insufficientEvidence}</Chip>}
        {rec.root_cause_code && <Chip>{t.rootCause}: {label(t.rootCauses, rec.root_cause_code)}</Chip>}
      </div>
      <p className="mt-2 text-sm text-slate-600">{rec.rationale[lang]}</p>
      {rec.economic_rationale && (
        <p className="mt-1 text-xs" style={{ color: rec.economic_rationale.eligible ? SAGE.POS : SAGE.NEG }}>
          {t.economicPurpose}: {rec.economic_rationale.why[lang] || rec.economic_rationale.why.en}
          {rec.economic_rationale.blockers.length > 0 ? ` · ${rec.economic_rationale.blockers.map(humanize).join("; ")}` : ""}
        </p>
      )}
      {aiReason && (aiReason[lang] || aiReason.en) && (
        <p className="mt-1 text-xs italic text-slate-500">{da.aiPrefix}: {aiReason[lang] || aiReason.en}</p>
      )}
      <div className="mt-2 grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
        <div>
          <Label>{t.expectedEffect}</Label>
          <p className="text-slate-700">
            {humanize(rec.expected_effect.kind)}: {formatEstimate(rec.expected_effect.estimate)}
            {rec.expected_effect.unit ? ` (${humanize(rec.expected_effect.unit)})` : ""}
          </p>
          <p className="text-slate-500">{rec.expected_effect.basis?.[lang]}</p>
        </div>
        <div>
          <Label>{t.uncertainty}: {label(t.confidenceLabels, rec.uncertainty.level)}</Label>
          {rec.uncertainty.reasons.map((reason, index) => (
            <p key={index} className="text-slate-500">{reason[lang]}</p>
          ))}
        </div>
        <div>
          <Label>{t.proposedChange}</Label>
          <p className="text-slate-700">
            {humanize(change.kind)} · {change.parameter ?? "—"} {change.direction ? `(${humanize(change.direction)})` : ""}
          </p>
          {change.current_value !== undefined && (
            <p className="text-slate-500">
              {t.currentValue}: {change.current_value ?? "—"}
              {change.candidate_values && change.candidate_values.length > 0 ? ` · ${t.candidateValues}: ${change.candidate_values.join(", ")}` : ""}
              {change.registry_bounds ? ` · [${change.registry_bounds.hard_min}, ${change.registry_bounds.hard_max}]` : ""}
            </p>
          )}
        </div>
        <div>
          <Label>{t.validationStatus}</Label>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <Chip tone={VALIDATION_TONE[validation.status] ?? "neutral"}>{label(t.validationStatuses, validation.status)}</Chip>
            <Chip>{t.validationMechanism}: {label(t.mechanisms, validation.mechanism)}</Chip>
            {validation.queueable && onQueue && (
              <button
                onClick={queue}
                disabled={queueState.busy}
                className="rounded-lg border px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                style={{ borderColor: SAGE.BORDER }}
              >
                {queueState.busy ? t.queueing : t.queueValidation}
              </button>
            )}
          </div>
          {queueState.message && <p className="mt-1 text-xs" style={{ color: queueState.tone === "neg" ? SAGE.NEG : SAGE.POS }}>{queueState.message}</p>}
          {validation.blockers.length > 0 && (
            <p className="mt-1 text-slate-500">{t.blockers}: {validation.blockers.map(humanize).join("; ")}</p>
          )}
          {validation.run_id && <p className="text-slate-500">{fill(da.run, { id: validation.run_id.slice(0, 8) })}</p>}
          {validation.follow_up && (
            <p className="mt-1 text-slate-600">
              {t.followUp}: <Chip tone={OUTCOME_TONE[validation.follow_up.outcome ?? ""] ?? "neutral"}>{label(t.followUpStages, validation.follow_up.stage)} · {label(t.outcomes, validation.follow_up.outcome)}</Chip>
              {validation.follow_up.reason_code ? ` ${humanize(validation.follow_up.reason_code)}` : ""}
              {validation.follow_up.lesson?.text ? ` — ${validation.follow_up.lesson.text[lang] || validation.follow_up.lesson.text.en}` : ""}
            </p>
          )}
          {validation.genome_identity?.legacy && (
            <p className="text-slate-500">
              {t.legacyGenome}: {validation.genome_identity.missing_keys.join(", ")} → {Object.entries(validation.genome_identity.filled_runtime_defaults).map(([k, v]) => `${k}=${v}`).join(", ")}
              {validation.parent?.kind === "legacy_runtime" ? ` · ${t.legacyRuntimeParent}` : ""}
            </p>
          )}
          <p className="text-slate-400">{validation.path.map(humanize).join(" → ")}</p>
        </div>
      </div>
      <div className="mt-2">
        <EvidenceDetails evidence={rec.evidence} />
      </div>
    </div>
  );
}

const ECON_TONE: Record<string, ChipTone> = { losing: "neg", profitable: "pos", inactive: "neutral", insufficient_evidence: "neutral" };
const VERDICT_TONE: Record<string, ChipTone> = {
  improved_net_return_and_risk: "pos",
  higher_return_with_disproportionate_risk: "neg",
  did_not_improve_net_return: "neg",
  insufficient_evidence: "warn",
  pending: "neutral",
};

function EconomicsCard({ row, lang }: { row: AdvisorAgentRow; lang: Lang }) {
  const t = useT().advisor;
  const econ = row.economics;
  if (!econ) return null;
  const primary =
    row.recommendations.find((rec) => rec.validation.mechanism === "autonomous_parameter_track" && rec.validation.follow_up?.lesson?.economic_result) ??
    row.recommendations.find((rec) => rec.validation.mechanism === "autonomous_parameter_track" && rec.economic_rationale?.eligible) ??
    row.recommendations.find((rec) => rec.validation.mechanism === "autonomous_parameter_track") ??
    null;
  const rationale = primary?.economic_rationale ?? null;
  const result = primary?.validation.follow_up?.lesson?.economic_result ?? null;
  const lesson = primary?.validation.follow_up?.lesson?.text ?? null;
  const near = econ.missed_opportunities?.near_miss ?? null;
  const net = num(econ.metrics.net_pnl_usd);
  const ev = num(econ.metrics.expected_net_value_per_trade_usd);
  const nextStep = row.process?.blocked_at ?? row.process?.current_step ?? null;
  return (
    <div className="rounded-lg border px-3 py-2 text-xs" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
      <div className="flex flex-wrap items-center gap-1.5">
        <Label>{t.economicsTitle}</Label>
        <Chip tone={ECON_TONE[econ.status] ?? "neutral"}>{label(t.economicStatuses, econ.status)}</Chip>
        <Chip>{label(t.economicProblems, econ.problem)}</Chip>
      </div>
      <p className="mt-1 text-slate-700">{econ.problem_text[lang] || econ.problem_text.en}</p>
      <div className="mt-1 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat k={t.econNet} v={net !== null ? signUsd(net, 2) : "—"} tone={net !== null ? toneColor(net) : undefined} />
        <Stat k={t.econEv} v={ev !== null ? signUsd(ev, 2) : "—"} tone={ev !== null ? toneColor(ev) : undefined} />
        <Stat k={t.econTrades} v={econ.metrics.closed_trades} />
        <Stat k={t.econCost} v={econ.metrics.round_trip_cost_pct !== null ? `${Number(econ.metrics.round_trip_cost_pct).toFixed(2)}%` : "—"} />
      </div>
      {near && (
        <p className="mt-1 text-slate-600">
          {t.missedTrades}: {label(t.missedVerdicts, near.verdict)} · {near.n} {t.samples}
          {near.mean_net_value_pct !== null ? ` · ${t.meanNetValue} ${Number(near.mean_net_value_pct).toFixed(2)}%` : ""}
          {` · ${t.evidenceTier}: ${label(t.tiers, near.test?.tier)}`}
        </p>
      )}
      {rationale && (
        <div className="mt-2 space-y-0.5">
          <p className="text-slate-700"><span className="font-medium">{t.whyChange}:</span> {rationale.why[lang] || rationale.why.en}</p>
          <p className="text-slate-600"><span className="font-medium">{t.expectedImprovement}:</span> {rationale.mechanism[lang] || rationale.mechanism.en} {formatEvidence(rationale.expected_effect)}</p>
          {rationale.blockers.length > 0 && (
            <p style={{ color: rationale.abstain_is_correct ? SAGE.POS : SAGE.NEG }}>
              {rationale.abstain_is_correct ? t.abstainCorrect : `${t.blockers}: ${rationale.blockers.map(humanize).join("; ")}`}
            </p>
          )}
          <details>
            <summary className="cursor-pointer text-slate-500">{t.requiredProof}</summary>
            <ul className="list-disc pl-4 text-slate-500">
              {rationale.required_proof.map((item) => <li key={item}>{humanize(item)}</li>)}
            </ul>
          </details>
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <span className="font-medium text-slate-700">{t.testedResult}:</span>
        {result ? (
          <Chip tone={VERDICT_TONE[result.verdict] ?? "neutral"}>{label(t.economicVerdicts, result.verdict)}</Chip>
        ) : (
          <span className="text-slate-500">{t.notTestedYet}</span>
        )}
        {result && Object.entries(result.risk_adjusted).map(([symbol, item]) => (
          <span key={symbol} className="text-slate-500">
            {symbol}: Δ{t.econReturn} {item.deltas?.mean_return_pct ?? "?"} · ΔDD {item.deltas?.worst_max_drawdown_pct ?? "?"} · Δ{t.econRiskAdjusted} {item.deltas?.risk_adjusted_return ?? "?"}
          </span>
        ))}
      </div>
      {lesson && <p className="mt-1 text-slate-600"><span className="font-medium">{t.learned}:</span> {lesson[lang] || lesson.en}</p>}
      {nextStep && (
        <p className="mt-1 text-slate-600">
          <span className="font-medium">{t.nextStep}:</span> {label(t.processSteps, nextStep)}
          {row.process?.blocking_reason ? ` (${humanize(row.process.blocking_reason)})` : ""}
        </p>
      )}
    </div>
  );
}

function ProcessStrip({ process, lang }: { process: AgentProcess; lang: Lang }) {
  const t = useT().advisor;
  return (
    <div className="rounded-lg border px-3 py-2 text-xs" style={{ borderColor: SAGE.BORDER }}>
      <div className="flex flex-wrap items-center gap-1.5">
        <Label>{t.processTitle}</Label>
        {process.blocked_at ? (
          <Chip tone="neg">{t.blockedAt}: {label(t.processSteps, process.blocked_at)}{process.blocking_reason ? ` (${humanize(process.blocking_reason)})` : ""}</Chip>
        ) : process.current_step ? (
          <Chip tone={PROCESS_TONE[process.current_status ?? ""] ?? "neutral"}>{label(t.processSteps, process.current_step)} · {label(t.processStatuses, process.current_status)}</Chip>
        ) : null}
        {process.outcome && <Chip tone={OUTCOME_TONE[process.outcome] ?? "neutral"}>{label(t.outcomes, process.outcome)}</Chip>}
      </div>
      <ol className="mt-2 flex flex-wrap gap-1">
        {process.steps.map((step) => (
          <li key={step.step} className="flex items-center gap-1" title={step.detail ? step.detail[lang] || step.detail.en : step.reason ?? ""}>
            <Chip tone={PROCESS_TONE[step.status] ?? "neutral"}>{label(t.processSteps, step.step)}</Chip>
            <span className="text-slate-300">›</span>
          </li>
        ))}
      </ol>
      {process.steps
        .filter((step) => ["blocked", "failed", "waiting"].includes(step.status) && (step.reason || step.detail))
        .slice(0, 3)
        .map((step) => (
          <p key={step.step} className="mt-1 text-slate-600">
            <span className="font-medium">{label(t.processSteps, step.step)}</span> · {label(t.processStatuses, step.status)}
            {step.reason ? ` · ${humanize(step.reason)}` : ""}
            {step.detail ? ` — ${step.detail[lang] || step.detail.en}` : ""}
          </p>
        ))}
    </div>
  );
}

function AgentCard({
  row,
  lang,
  synthesis,
  onQueue,
}: {
  row: AdvisorAgentRow;
  lang: Lang;
  synthesis: AiSynthesis | null;
  onQueue?: (id: string) => Promise<string>;
}) {
  const t = useT().advisor;
  const da = useT().dashboard.advisor;
  const ti = useT().advisorIssues;
  const cause = row.root_cause;
  const net = num(row.net_pnl_usd);
  const aiAgent = synthesis?.synthesis.agents.find((item) => item.agent_id === row.agent_id) ?? null;
  const aiRank = (id: string) => synthesis?.synthesis.priorities.find((item) => item.recommendation_id === id) ?? null;
  const threshold = cause?.threshold_analysis;
  const normalization = cause?.normalization;
  const insufficient = row.evidence_status && !row.evidence_status.sufficient_for_no_trade_analysis && !row.evidence_status.sufficient_for_profitability_analysis;
  return (
    <Expandable
      card
      accent={TONE_ACCENT[(cause && ROOT_CAUSE_TONE[cause.classification]) || "neutral"]}
      defaultOpen={cause ? !["trading", "neutral_market_signal"].includes(cause.classification) : false}
      title={
        <>
          <span className="text-sm font-medium text-slate-800">
            {row.agent_number !== null ? `#${row.agent_number} ` : ""}
            {row.lineage ?? "—"}
          </span>
          {cause && (
            <Chip tone={ROOT_CAUSE_TONE[cause.classification] ?? "neutral"}>{label(t.rootCauses, cause.classification)}</Chip>
          )}
          {cause && <Chip>{t.confidence}: {label(t.confidenceLabels, cause.confidence)}</Chip>}
          {insufficient && <Chip tone="warn">{t.insufficientEvidence}</Chip>}
          {row.genome_identity?.legacy && <Chip tone="warn">{t.legacyGenome}</Chip>}
          {row.inactivity && !["trading", "insufficient_evidence"].includes(row.inactivity.classification) && (
            <Chip tone={INACTIVITY_TONE[row.inactivity.classification] ?? "neutral"}>
              {row.inactivity.window_days}{t.days}: {label(t.inactivity, row.inactivity.classification)}
            </Chip>
          )}
        </>
      }
      right={
        <span className="text-xs tabular-nums text-slate-500">
          {row.outcomes ?? "—"} {t.outcomesInWindow} · {net !== null && row.outcomes ? signUsd(net, 2) : "—"}
        </span>
      }
    >
      <div className="space-y-3 text-sm">
        {cause && (
          <div>
            <Label>{t.rootCause}</Label>
            <p className="mt-1 text-slate-700">{cause.summary[lang]}</p>
            {cause.blockers.length > 0 && (
              <div className="mt-1 flex flex-wrap gap-1.5">
                {cause.blockers.map((blocker) => (
                  <Chip key={blocker} tone="warn">{humanize(blocker)}</Chip>
                ))}
              </div>
            )}
          </div>
        )}
        {aiAgent && (
          <div className="rounded-lg border px-3 py-2" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
            <Label>{t.aiTitle}</Label>
            <p className="mt-1 text-slate-700">{aiAgent.explanation[lang] || aiAgent.explanation.en}</p>
            {(aiAgent.grounded === false || aiAgent.unsupported_certainty) && (
              <p className="mt-1 text-xs" style={{ color: SAGE.AMBER }}>
                {[aiAgent.grounded === false ? ti.synthesis.notGrounded : null, aiAgent.unsupported_certainty ? ti.synthesis.unsupportedCertainty : null]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            )}
            {aiAgent.caveats.length > 0 && (
              <ul className="mt-1 list-disc pl-4 text-xs text-slate-500">
                {aiAgent.caveats.map((caveat, index) => (
                  <li key={index}>{caveat[lang] || caveat.en}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        {threshold && normalization && (
          <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
            <Stat k="entry_threshold" v={fixed(threshold.entry_threshold)} />
            <Stat k={t.maxScore} v={fixed(threshold.max_score)} />
            <Stat k={t.nearMisses} v={`${threshold.near_misses_within_0_05} / ${threshold.decisions}`} />
            <Stat k="min_confidence" v={fixed(threshold.min_confidence)} />
            <Stat k={t.legacyMax} v={fixed(normalization.legacy_retained_v1?.max_reachable_buy_score)} />
            <Stat k={t.v2Max} v={fixed(normalization.active_contributors_v2?.max_reachable_buy_score)} />
            <Stat
              k={t.gateEnforced}
              v={normalization.safety_check.required_component_gate_enforced_under_v2 ? "✓" : "✗"}
              tone={normalization.safety_check.required_component_gate_enforced_under_v2 ? SAGE.POS : SAGE.NEG}
            />
            <Stat
              k={t.v2UnlocksBuy}
              v={normalization.v2_unlocks_buy ? "✓" : normalization.v2_blocked_by_required_gate ? `✗ (${normalization.required_component_gate_under_v2.missing_required_components.join(", ")})` : "—"}
            />
          </div>
        )}
        <EconomicsCard row={row} lang={lang} />
        {row.process && <ProcessStrip process={row.process} lang={lang} />}
        {row.inactivity && row.inactivity.classification !== "trading" && (
          <div className="rounded-lg border px-3 py-2 text-xs" style={{ borderColor: SAGE.BORDER }}>
            <div className="flex flex-wrap items-center gap-1.5">
              <Label>{t.inactivityTitle} · {row.inactivity.window_days}{t.days}</Label>
              <Chip tone={INACTIVITY_TONE[row.inactivity.classification] ?? "neutral"}>{label(t.inactivity, row.inactivity.classification)}</Chip>
              <Chip>{t.confidence}: {label(t.confidenceLabels, row.inactivity.confidence)}</Chip>
            </div>
            <p className="mt-1 text-slate-700">{row.inactivity.explanation[lang] || row.inactivity.explanation.en}</p>
            <p className="mt-1 text-slate-500">
              {row.inactivity.summary.decisions} {t.decisionsInWindow} · {row.inactivity.summary.periods_with_near_misses}/{row.inactivity.summary.periods_qualified} {t.weeksNearMiss} · {t.regimes}: {row.inactivity.summary.regimes_with_near_misses.join(", ") || "—"} / {row.inactivity.summary.regimes_seen.join(", ") || "—"}
            </p>
            {row.inactivity.hypothesis && (
              <p className="mt-1 text-slate-600">
                {t.inactivityHypothesis}: {humanize(row.inactivity.hypothesis.kind)} {row.inactivity.hypothesis.parameter ?? ""} {row.inactivity.hypothesis.direction ? `(${humanize(row.inactivity.hypothesis.direction)})` : ""} · {t.evidenceTier}: {label(t.tiers, row.inactivity.hypothesis.evidence_tier)}
                {row.inactivity.hypothesis.blockers.length > 0 ? ` · ${t.blockers}: ${row.inactivity.hypothesis.blockers.map(humanize).join("; ")}` : ` · ${t.autonomyEligible}`}
              </p>
            )}
            {(row.inactivity.evidence_gaps ?? []).length > 0 && (
              <ul className="mt-1 list-disc pl-4 text-slate-600">
                {(row.inactivity.evidence_gaps ?? []).map((gap) => (
                  <li key={gap.code}>
                    {gap.text[lang] || gap.text.en}
                    {gap.remaining !== null && gap.remaining !== undefined ? ` (${t.remaining}: ${gap.remaining})` : ""}
                    {" · "}{t.gapBlocks}: {humanize(gap.blocks)}
                  </li>
                ))}
                {row.inactivity.reassessment?.estimated_days_to_decision_floor !== null && row.inactivity.reassessment?.estimated_days_to_decision_floor !== undefined && (
                  <li>{t.reassessEta}: ~{row.inactivity.reassessment.estimated_days_to_decision_floor} {t.days} · {t.reassessTrigger}</li>
                )}
              </ul>
            )}
            {row.inactivity.persisted && (
              <p className="mt-1 text-slate-500">
                {t.handOff}: {humanize(row.inactivity.persisted.hand_off.status)}{row.inactivity.persisted.hand_off.reason ? ` (${humanize(row.inactivity.persisted.hand_off.reason)})` : ""}
                {row.inactivity.persisted.hand_off.evolution_run_id ? ` · ${fill(da.run, { id: row.inactivity.persisted.hand_off.evolution_run_id.slice(0, 8) })}` : ""}
                {!row.inactivity.persisted.current_dataset ? ` · ${t.handOffStale}` : ""}
              </p>
            )}
          </div>
        )}
        <div>
          <Label>{t.recommendations}</Label>
          <div className="mt-2 space-y-2">
            {row.recommendations.length === 0 ? (
              <Empty>{t.noRecommendations}</Empty>
            ) : (
              row.recommendations.map((rec) => {
                const ranked = aiRank(rec.id);
                return (
                  <RecommendationCard
                    key={rec.id}
                    rec={rec}
                    lang={lang}
                    aiRank={ranked?.rank ?? null}
                    aiReason={ranked?.reason ?? null}
                    onQueue={onQueue}
                  />
                );
              })
            )}
          </div>
        </div>
      </div>
    </Expandable>
  );
}

function AgentTable({ rows }: { rows: AdvisorAgentRow[] }) {
  const t = useT().advisor;
  if (rows.length === 0) return null;
  return (
    <div className="mt-4">
      <Label>{t.agents}</Label>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full min-w-[850px] text-left text-xs tabular-nums">
          <thead className="text-slate-500">
            <tr>
              <th className="py-1 pr-3 font-medium">{t.columns.agent}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.evaluations}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.buys}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.approved}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.orders}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.fills}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.topBlock}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.trades}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.winRate}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.netPnl}</th>
              <th className="py-1 font-medium">{t.rootCause}</th>
            </tr>
          </thead>
          <tbody className="text-slate-700">
            {rows.map((row) => {
              const net = num(row.net_pnl_usd);
              return (
                <tr key={row.agent_id} className="border-t" style={{ borderColor: SAGE.BORDER }}>
                  <td className="py-1.5 pr-3 font-medium">
                    {row.agent_number !== null ? `#${row.agent_number} ` : ""}
                    {row.lineage ?? "—"}
                    {row.execution_halted ? " ⏸" : ""}
                  </td>
                  <td className="py-1.5 pr-3">{row.evaluations ?? "—"}</td>
                  <td className="py-1.5 pr-3">{row.buy_requests ?? "—"}</td>
                  <td className="py-1.5 pr-3" style={{ color: row.buy_requests !== null && row.buy_requests > 0 && row.approved_entries === 0 ? SAGE.NEG : undefined }}>
                    {row.approved_entries ?? "—"}
                  </td>
                  <td className="py-1.5 pr-3">{row.submitted_buy_orders ?? "—"}</td>
                  <td className="py-1.5 pr-3">{row.filled_buy_decisions ?? "—"}</td>
                  <td className="py-1.5 pr-3">{humanize(row.top_rejection_reason)}</td>
                  <td className="py-1.5 pr-3">{row.outcomes ?? "—"}</td>
                  <td className="py-1.5 pr-3">{row.win_rate_pct !== null ? `${row.win_rate_pct.toFixed(0)}%` : "—"}</td>
                  <td className="py-1.5 pr-3" style={{ color: net !== null && row.outcomes !== null && row.outcomes > 0 ? toneColor(net) : undefined }}>
                    {net !== null && row.outcomes !== null && row.outcomes > 0 ? signUsd(net, 2) : "—"}
                  </td>
                  <td className="py-1.5">{row.root_cause ? label(t.rootCauses, row.root_cause.classification) : humanize(row.primary_issue)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

async function apiPost<T>(apiUrl: string, path: string, token: string, httpError = "HTTP {status}"): Promise<T> {
  const res = await fetch(`${apiUrl}${path}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body?.detail === "string" ? body.detail : fill(httpError, { status: res.status });
    throw new Error(detail);
  }
  return body as T;
}

export function StrategyAdvisorTile({ apiUrl, maxH }: { apiUrl: string; maxH?: number }) {
  const supabase = useMemo(() => createClient(), []);
  const httpError = useT().dashboard.advisor.httpError;
  const s = useLoad(
    [apiUrl],
    // A manual refresh asks the API to rebuild the report; polling reuses
    // the API's short server-side cache.
    async (getToken, force, manual) =>
      apiGet<AdvisorReport>(apiUrl, manual ? "/v1/advisor/report?refresh=true" : "/v1/advisor/report", await getToken(), force),
    120_000,
  );
  const actions: AdvisorActions = {
    queueValidation: async (id) =>
      apiPost(apiUrl, `/v1/advisor/recommendations/${encodeURIComponent(id)}/queue-validation`, await requireAccessToken(supabase), httpError),
    synthesize: async () => apiPost(apiUrl, "/v1/advisor/ai-synthesis", await requireAccessToken(supabase), httpError),
  };
  return (
    <StrategyAdvisorView
      report={s.data}
      loading={s.loading}
      refreshing={s.refreshing}
      error={s.error}
      onRefresh={s.reload}
      actions={actions}
      maxH={maxH}
      apiUrl={apiUrl}
    />
  );
}

const ADVISOR_OPEN_KEY = "advisor-open";

/** Presentational advisor tile; data loading lives in StrategyAdvisorTile. */
export function StrategyAdvisorView({
  report,
  loading,
  refreshing = false,
  error,
  onRefresh,
  actions,
  maxH,
  apiUrl,
}: {
  report: AdvisorReport | null;
  loading: boolean;
  refreshing?: boolean;
  error: string | null;
  onRefresh: () => void;
  actions?: AdvisorActions;
  maxH?: number;
  /** When set, the persistent issue ledger replaces the plain findings list. */
  apiUrl?: string;
}) {
  const t = useT().advisor;
  const da = useT().dashboard.advisor;
  const ra = useT().researchAnalysis;
  const { lang } = useLang();
  const [category, setCategory] = useState<Category | "all">("all");
  // Open/closed is a per-browser convenience; closed shows only the header.
  const [open, setOpen] = useState(true);
  useEffect(() => {
    try {
      if (localStorage.getItem(ADVISOR_OPEN_KEY) === "0") setOpen(false);
    } catch {
      /* storage unavailable: stay open */
    }
  }, []);
  const toggleOpen = () =>
    setOpen((value) => {
      const next = !value;
      try {
        localStorage.setItem(ADVISOR_OPEN_KEY, next ? "1" : "0");
      } catch {
        /* storage unavailable: the toggle still works for this visit */
      }
      return next;
    });
  const [synthesis, setSynthesis] = useState<AiSynthesis | null>(null);
  const [aiState, setAiState] = useState<{ busy: boolean; error: string | null; cached: boolean | null }>({ busy: false, error: null, cached: null });

  const counts = useMemo(() => {
    const byCategory: Partial<Record<Category, number>> = {};
    for (const finding of report?.findings ?? []) {
      byCategory[finding.category] = (byCategory[finding.category] ?? 0) + 1;
    }
    return byCategory;
  }, [report]);

  // Only a synthesis of this exact diagnosis is current. A result kept in
  // local state from an earlier click stops counting as soon as the report's
  // fingerprint changes; an earlier one is shown apart, marked as such.
  const activeSynthesis = currentSynthesis(report?.semantic_fingerprint, report?.ai_synthesis, synthesis);
  const earlierSynthesis = activeSynthesis
    ? null
    : previousSynthesis(report?.semantic_fingerprint, report?.ai_synthesis_previous, report?.ai_synthesis, synthesis);
  const synthesisStale = earlierSynthesis !== null;
  const ti = useT().advisorIssues;
  const visible = (report?.findings ?? []).filter((finding) => category === "all" || finding.category === category);
  const net = num(report?.summary.net_pnl_usd ?? null);
  const friction = num(report?.summary.friction_usd ?? null);
  const breakEven = num(report?.summary.break_even_move_pct ?? null);

  const runSynthesis = async () => {
    if (!actions) return;
    setAiState({ busy: true, error: null, cached: null });
    try {
      const result = await actions.synthesize();
      setSynthesis(result);
      setAiState({ busy: false, error: null, cached: result.cached });
      // Re-read the report so its fingerprint and the new synthesis match.
      onRefresh();
    } catch (err: unknown) {
      setAiState({ busy: false, error: err instanceof Error ? err.message : "?", cached: null });
    }
  };

  // Plain findings list: the fallback while the issue ledger is unavailable.
  const renderFindings = (current: AdvisorReport) => (
    <>
      <div className="mt-3 flex flex-wrap gap-1.5" role="tablist">
        {(["all", ...CATEGORIES] as const).map((key) => {
          const count = key === "all" ? current.findings.length : counts[key] ?? 0;
          if (key !== "all" && count === 0) return null;
          const on = category === key;
          return (
            <button
              key={key}
              role="tab"
              aria-selected={on}
              onClick={() => setCategory(key)}
              className="rounded-full px-3 py-1 text-xs font-medium transition-colors"
              style={{ background: on ? SAGE.ACCENT : SAGE.SURFACE_ALT, color: on ? "#fff" : "#475569" }}
            >
              {key === "all" ? t.all : label(t.category, key)} · {count}
            </button>
          );
        })}
      </div>
      <div className="mt-3 space-y-3">
        {visible.length === 0 ? <Empty>{t.noFindings}</Empty> : visible.map((finding) => <FindingCard key={finding.id} finding={finding} lang={lang} />)}
      </div>
    </>
  );

  const onQueue = actions
    ? async (id: string) => {
        const result = await actions.queueValidation(id);
        onRefresh();
        return `${t.queuedOk} (${result.status}${result.evolution_run_id ? ` · ${fill(da.run, { id: result.evolution_run_id.slice(0, 8) })}` : ""})`;
      }
    : undefined;

  return (
    <Tile id="sg-advisor" className="md:col-span-6 xl:col-span-12" maxH={open ? maxH : undefined}>
      {/* Header stays pinned while the report body scrolls inside the tile.
          Clicking it (outside its buttons) opens or closes the tile. */}
      <div
        className={`cursor-pointer ${open ? "sticky -top-5 z-10 -mx-5 -mt-5 mb-2 border-b px-5 pb-3 pt-5" : ""}`}
        style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}
        onClick={(event) => {
          if ((event.target as HTMLElement).closest("button, a, input, select, textarea")) return;
          toggleOpen();
        }}
      >
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span
            role="button"
            tabIndex={0}
            aria-expanded={open}
            aria-controls="sg-advisor-body"
            aria-label={open ? da.collapse : da.expand}
            title={open ? da.collapse : da.expand}
            className="inline-flex items-center gap-1.5 rounded-md focus-visible:outline focus-visible:outline-2"
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                toggleOpen();
              }
            }}
          >
            <TileTitle>{t.title}</TileTitle>
            <svg
              viewBox="0 0 16 16"
              className={`h-4 w-4 text-slate-500 transition-transform ${open ? "rotate-180" : ""}`}
              fill="none"
              aria-hidden
            >
              <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>
          {report && <Chip tone={STATUS_TONE[report.status] ?? "neutral"}>{label(t.status, report.status)}</Chip>}
        </div>
        <div className="flex flex-wrap gap-2">
          {actions && report && (() => {
            const fmtAt = (iso: string) =>
              new Date(iso).toLocaleTimeString(lang === "sv" ? "sv-SE" : "en-GB", { hour: "2-digit", minute: "2-digit" });
            const base = "inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs tabular-nums";
            if (aiState.busy) {
              return (
                <span className={`${base} text-slate-500`} style={{ borderColor: SAGE.BORDER }} aria-busy>
                  <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full" style={{ background: SAGE.AMBER }} aria-hidden />
                  {t.aiRunning}
                </span>
              );
            }
            if (activeSynthesis && !synthesisStale) {
              return (
                <span
                  className={`${base} text-slate-500`}
                  style={{ borderColor: SAGE.BORDER }}
                  title={`${t.aiExplained} ${new Date(activeSynthesis.created_at).toLocaleString(lang === "sv" ? "sv-SE" : "en-GB")} · ${activeSynthesis.model}`}
                >
                  <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: SAGE.ACCENT }} aria-hidden />
                  {t.aiExplained} {fmtAt(activeSynthesis.created_at)}
                </span>
              );
            }
            // No synthesis yet, or the diagnosis changed since the last one: offer one call.
            return (
              <button
                type="button"
                onClick={runSynthesis}
                className={`${base} font-medium hover:bg-slate-50`}
                style={{ borderColor: synthesisStale ? SAGE.AMBER : SAGE.BORDER, color: synthesisStale ? SAGE.AMBER : "#475569" }}
                title={t.aiExplainHint}
              >
                <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: synthesisStale ? SAGE.AMBER : "#94a3b8" }} aria-hidden />
                {synthesisStale ? t.aiStale : t.aiExplain}
              </button>
            );
          })()}
          <span
            className="inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs tabular-nums text-slate-500"
            style={{ borderColor: SAGE.BORDER }}
            title={report ? `${t.updated} ${new Date(report.generated_at).toLocaleString(lang === "sv" ? "sv-SE" : "en-GB")}` : undefined}
          >
            <span
              className={`inline-block h-1.5 w-1.5 rounded-full ${loading || refreshing ? "animate-pulse" : ""}`}
              style={{ background: loading || refreshing ? SAGE.AMBER : SAGE.ACCENT }}
              aria-hidden
            />
            {report
              ? `${t.updated} ${new Date(report.generated_at).toLocaleTimeString(lang === "sv" ? "sv-SE" : "en-GB", { hour: "2-digit", minute: "2-digit" })}`
              : "…"}
          </span>
        </div>
      </div>
      <p className="text-xs text-slate-500">{t.subtitle}</p>
      </div>

      {open && (
      <div id="sg-advisor-body">
      {!report && (
        <div className="mt-4">
          <Empty>{loading ? t.loading : `${t.unavailable}${error ? ` (${error})` : ""}.`}</Empty>
        </div>
      )}

      {report && (
        <>
          <p className="mt-1 text-xs tabular-nums text-slate-400">
            {t.window} {report.window.decision_hours} {t.hours} · {t.outcomesWindow} {report.window.outcome_days} {t.days}
          </p>

          <p className="mt-3 text-sm font-medium text-slate-800">{report.headline[lang]}</p>

          <div className="mt-3 rounded-xl border p-3.5" style={{ background: SAGE.SURFACE_ALT, borderColor: SAGE.BORDER }}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Label>{t.aiTitle}</Label>
              {activeSynthesis && (
                <span className="text-xs text-slate-400">
                  {activeSynthesis.model} · {aiState.cached === null ? "" : aiState.cached ? t.aiCached : t.aiFresh}
                  {activeSynthesis.estimated_cost_usd !== null ? ` · ${t.aiCost} $${Number(activeSynthesis.estimated_cost_usd).toFixed(3)}` : ""}
                </span>
              )}
            </div>
            {aiState.error && <p className="mt-1 text-xs" style={{ color: SAGE.NEG }}>{t.aiFailed}: {aiState.error}</p>}
            {activeSynthesis ? (
              <>
                <p className="mt-1 text-sm text-slate-800">{activeSynthesis.synthesis.headline[lang] || activeSynthesis.synthesis.headline.en}</p>
                {activeSynthesis.synthesis.flow_summary && (
                  <p className="mt-1 text-sm text-slate-600">{activeSynthesis.synthesis.flow_summary[lang] || activeSynthesis.synthesis.flow_summary.en}</p>
                )}
              </>
            ) : (
              !aiState.error && <p className="mt-1 text-xs text-slate-500">{t.aiNone}</p>
            )}
            {earlierSynthesis && (
              <details className="mt-2 text-xs">
                <summary className="cursor-pointer text-slate-500">
                  {ti.synthesis.previousTitle} · {new Date(earlierSynthesis.created_at).toLocaleString(lang === "sv" ? "sv-SE" : "en-GB")}
                </summary>
                <div className="mt-1 opacity-75">
                  <p className="text-slate-700">{earlierSynthesis.synthesis.headline[lang] || earlierSynthesis.synthesis.headline.en}</p>
                  {earlierSynthesis.synthesis.flow_summary && (
                    <p className="text-slate-600">{earlierSynthesis.synthesis.flow_summary[lang] || earlierSynthesis.synthesis.flow_summary.en}</p>
                  )}
                </div>
              </details>
            )}
          </div>

          <div
            className="mt-3 grid grid-cols-2 gap-3 rounded-xl border bg-white p-3.5 shadow-sm sm:grid-cols-3 xl:grid-cols-7"
            style={{ borderColor: SAGE.BORDER }}
          >
            <Stat k={t.agents} v={`${report.summary.agents_with_entries ?? "—"}/${report.summary.agents_total} ${t.withEntries}`} />
            <Stat k={t.withFills} v={`${report.summary.agents_with_buy_fills ?? "—"}/${report.summary.agents_total}`} />
            <Stat k={t.profitable} v={`${report.summary.agents_profitable}/${report.summary.agents_total}`} />
            <Stat k={t.closedTrades} v={report.summary.closed_outcomes ?? "—"} />
            <Stat k={t.netPnl} v={net !== null ? signUsd(net, 2) : "—"} tone={net !== null ? toneColor(net) : undefined} />
            <Stat k={t.friction} v={friction !== null ? signUsd(-friction, 2) : "—"} tone={friction ? SAGE.NEG : undefined} />
            <Stat k={t.breakEven} v={breakEven !== null ? `${breakEven.toFixed(2)}%` : "—"} />
          </div>

          <div>
            <SectionHeader title={t.agentsTitle} count={report.agents.length} />
            <div className="mt-3 space-y-3">
              {report.agents.map((row) => (
                <AgentCard key={row.agent_id} row={row} lang={lang} synthesis={activeSynthesis} onQueue={onQueue} />
              ))}
            </div>
          </div>

          {report.autonomy && (
            <div className="mt-4 rounded-xl border p-3.5 text-xs" style={{ background: SAGE.SURFACE_ALT, borderColor: SAGE.BORDER }}>
              <div className="flex flex-wrap items-center gap-1.5">
                <Label>{t.autonomyTitle}</Label>
                <Chip tone={report.autonomy.auto_hypothesis_enabled ? "pos" : "neutral"}>{t.autoHypothesis}: {report.autonomy.auto_hypothesis_enabled ? t.on : t.off}</Chip>
                <Chip tone={report.autonomy.followup_enabled ? "pos" : "neutral"}>{t.followUp}: {report.autonomy.followup_enabled ? t.on : t.off}</Chip>
                <Chip tone={report.autonomy.validation_queue_enabled ? "pos" : "neutral"}>{t.queue}: {report.autonomy.validation_queue_enabled ? t.on : t.off}</Chip>
                <Chip tone={report.autonomy.research_auto_parameter_evolution_enabled ? "pos" : "warn"}>{t.runner}: {report.autonomy.research_auto_parameter_evolution_enabled ? t.on : t.off}</Chip>
                <Chip>{t.hypothesesTracked}: {report.autonomy.hypotheses_tracked}</Chip>
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
                <Chip tone={report.autonomy.learning_analyzer_track_enabled ? "pos" : "neutral"}>{t.analyzerTrack}: {report.autonomy.learning_analyzer_track_enabled ? t.on : t.off}</Chip>
                <Chip tone={report.autonomy.research_auto_challenger_enabled ? "pos" : "neutral"}>{t.challengerBridge}: {report.autonomy.research_auto_challenger_enabled ? t.on : t.off}</Chip>
              </div>
              <p className="mt-1 text-slate-500">{t.autonomySubtitle}</p>
              {report.autonomy.last_run ? (
                <div className="mt-2">
                  <p className="text-slate-600">
                    {t.lastCycle}:{" "}
                    <Chip tone={report.autonomy.last_run.status === "ran" ? "pos" : "warn"}>{humanize(report.autonomy.last_run.status)}</Chip>
                    {report.autonomy.last_run.observed_at ? ` ${new Date(report.autonomy.last_run.observed_at).toLocaleString(lang === "sv" ? "sv-SE" : "en-GB")}` : ""}
                    {report.autonomy.last_run.missing_sources.length > 0 ? ` · ${t.missingSources}: ${report.autonomy.last_run.missing_sources.join(", ")}` : ""}
                    {report.autonomy.last_run.error ? ` · ${report.autonomy.last_run.error}` : ""}
                  </p>
                  {report.autonomy.last_run.agents.length > 0 && (
                    <ul className="mt-1 space-y-0.5 text-slate-600">
                      {report.autonomy.last_run.agents.map((agent) => (
                        <li key={agent.agent_id}>
                          {agent.agent_number !== null ? `#${agent.agent_number} ` : ""}{agent.lineage ?? "—"}:{" "}
                          {agent.analysed
                            ? `${label(t.inactivity, agent.classification)} · ${t.handOff} ${humanize(agent.hand_off_status)}${agent.reason ? ` (${humanize(agent.reason)})` : ""}`
                            : `${t.notAnalysed} (${humanize(agent.reason)})`}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : (
                report.autonomy.auto_hypothesis_enabled && <p className="mt-1" style={{ color: SAGE.NEG }}>{t.noCycleYet}</p>
              )}
              {(report.hypothesis_outcomes ?? []).length > 0 && (
                <div className="mt-2 space-y-1">
                  {(report.hypothesis_outcomes ?? []).slice(0, 20).map((item) => (
                    <div key={item.hypothesis_identity_fingerprint} className="flex flex-wrap items-center gap-1.5">
                      <span className="text-slate-700">{item.lineage ?? "—"} · {item.parameter ?? "—"} {item.direction ? `(${humanize(item.direction)})` : ""}</span>
                      <Chip tone={OUTCOME_TONE[item.outcome] ?? "neutral"}>{label(t.followUpStages, item.stage)} · {label(t.outcomes, item.outcome)}</Chip>
                      {item.reason_code && <span className="text-slate-500">{humanize(item.reason_code)}</span>}
                      {item.lesson?.text && <span className="text-slate-500">— {item.lesson.text[lang] || item.lesson.text.en}</span>}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {apiUrl ? (
            <>
              <SectionHeader title={ti.title} />
              <AdvisorIssuesSection
                apiUrl={apiUrl}
                lang={lang}
                reloadKey={report.generated_at}
                fallback={renderFindings(report)}
              />
            </>
          ) : (
            <>
              <SectionHeader title={t.findingsTitle} count={report.findings.length} />
              {renderFindings(report)}
            </>
          )}

          {report.research_strategy_analyses && (
            <>
              <SectionHeader
                title={ra.advisor.title}
                count={report.research_strategy_analyses.profiles?.length ?? 0}
              />
              <AdvisorResearchStrategies analyses={report.research_strategy_analyses} />
            </>
          )}

          <AgentTable rows={report.agents} />

          <div className="mt-4 space-y-1 text-xs text-slate-400">
            <p className="font-medium">{t.limitations}</p>
            {report.limitations.map((item, index) => (
              <p key={index}>{item[lang]}</p>
            ))}
            <p className="break-all">
              {t.fingerprint}: {report.evidence_fingerprint.slice(0, 16)} · {report.version}
            </p>
          </div>
        </>
      )}
      </div>
      )}
    </Tile>
  );
}
