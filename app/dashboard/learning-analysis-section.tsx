"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { createClient } from "@/lib/supabase/client";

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
  result_json?: Record<string, unknown>;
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

function numeric(value: string | number | null | undefined) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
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

function dateTime(value: string | null | undefined) {
  if (!value) {
    return "—";
  }
  return new Intl.DateTimeFormat("en-GB", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(new Date(value));
}

function shortId(value: string | null | undefined) {
  if (!value) {
    return "—";
  }
  return `${value.slice(0, 8)}…`;
}

function evidenceClass(value: EvidenceQuality) {
  if (value === "strong") {
    return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  }
  if (value === "medium") {
    return "border-cyan-300/20 bg-cyan-300/[0.08] text-cyan-100";
  }
  if (value === "weak") {
    return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
  }
  return "border-slate-300/15 bg-slate-300/[0.06] text-slate-200";
}

function policyStatusClass(value: EvidencePolicyStatus) {
  if (value === "EVIDENCE_SUPPORTED") {
    return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  }
  if (value === "DATA_QUALITY_BLOCKED") {
    return "border-rose-300/20 bg-rose-300/[0.08] text-rose-200";
  }
  return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
}

function sourceLabel(value: DataSource) {
  return value.replaceAll("_", " ");
}

function directionLabel(value: string | null | undefined) {
  if (value === "higher_in_wins") {
    return "Higher in wins";
  }
  if (value === "lower_in_wins") {
    return "Lower in wins";
  }
  if (value === "equal") {
    return "Equal";
  }
  return "—";
}

function Metric({
  label,
  value,
  hint,
}: {
  label: string;
  value: string | number;
  hint?: string;
}) {
  return (
    <div className="rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4">
      <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-300">
        {label}
      </p>
      <p className="mt-2 text-xl font-semibold text-white">{value}</p>
      {hint ? <p className="mt-1 text-xs text-slate-300">{hint}</p> : null}
    </div>
  );
}

function EmptyState({ title, body }: { title: string; body: string }) {
  return (
    <div className="glass-panel flex min-h-56 items-center justify-center p-8 text-center">
      <div className="max-w-xl">
        <p className="text-sm font-semibold text-white">{title}</p>
        <p className="mt-2 text-sm leading-6 text-slate-300">{body}</p>
      </div>
    </div>
  );
}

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

  useEffect(() => {
    if (!open) return;
    function handleClickOutside(event: MouseEvent) {
      if (buttonRef.current && !buttonRef.current.contains(event.target as Node)) {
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
          className={`ml-2 h-3 w-3 shrink-0 text-slate-400 transition-transform ${open ? "rotate-180" : ""}`}
          fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
        </svg>
      </button>
      {open && rect && createPortal(
        <div
          style={{
            position: "fixed",
            top: rect.bottom + 4,
            left: rect.left,
            width: rect.width,
            zIndex: 9999,
          }}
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

export function LearningAnalysisSection({ apiUrl }: { apiUrl: string }) {
  const supabase = useMemo(() => createClient(), []);
  const [analyses, setAnalyses] = useState<AnalysisSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<AnalysisDetail | null>(null);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [policyEvaluation, setPolicyEvaluation] = useState<EvidencePolicyEvaluation | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");
  const [evidenceFilter, setEvidenceFilter] = useState("all");
  const [sourceFilter, setSourceFilter] = useState("all");
  const [symbolFilter, setSymbolFilter] = useState("all");
  const [lineageFilter, setLineageFilter] = useState("all");

  async function accessToken() {
    const {
      data: { session },
    } = await supabase.auth.getSession();
    if (!session?.access_token) {
      throw new Error("Authentication session is missing");
    }
    return session.access_token;
  }

  async function loadAnalyses() {
    if (!apiUrl) {
      setError("Trading API URL is not configured");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    const token = await accessToken();
    const response = await fetch(`${apiUrl}/v1/learning/analyses?limit=100`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error("Could not load learning analyses");
    }
    const payload = (await response.json()) as {
      analyses: AnalysisSummary[];
    };
    setAnalyses(payload.analyses ?? []);
    setLoading(false);
  }

  async function loadDetail(runId: string) {
    setDetailLoading(true);
    setError("");
    const token = await accessToken();
    const [detailResponse, findingsResponse, policyResponse] = await Promise.all([
      fetch(`${apiUrl}/v1/learning/analyses/${runId}`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      }),
      fetch(`${apiUrl}/v1/learning/analyses/${runId}/findings`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      }),
      fetch(`${apiUrl}/v1/learning/analyses/${runId}/evidence-policy`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      }),
    ]);
    if (!detailResponse.ok || !findingsResponse.ok) {
      throw new Error("Could not load learning analysis details");
    }
    if (!policyResponse.ok && policyResponse.status !== 404) {
      throw new Error("Could not load evidence policy evaluation");
    }
    const nextDetail = (await detailResponse.json()) as AnalysisDetail;
    const nextFindings = (await findingsResponse.json()) as {
      findings: Finding[];
    };
    const nextPolicy =
      policyResponse.status === 404
        ? null
        : ((await policyResponse.json()) as EvidencePolicyEvaluation);
    setDetail(nextDetail);
    setFindings(nextFindings.findings ?? []);
    setPolicyEvaluation(nextPolicy);
    setDetailLoading(false);
  }

  useEffect(() => {
    loadAnalyses().catch((reason) => {
      setLoading(false);
      setError(reason instanceof Error ? reason.message : "Learning analyses unavailable");
    });
  }, [apiUrl]);

  const evidenceOptions = useMemo(
    () => Array.from(new Set(analyses.map((item) => item.evidence_quality))).sort(),
    [analyses],
  );
  const sourceOptions = useMemo(
    () => Array.from(new Set(analyses.map((item) => item.data_source))).sort(),
    [analyses],
  );
  const symbolOptions = useMemo(
    () =>
      Array.from(
        new Set(analyses.map((item) => item.symbol).filter((value): value is string => Boolean(value))),
      ).sort(),
    [analyses],
  );
  const lineageOptions = useMemo(
    () =>
      Array.from(
        new Set(analyses.map((item) => item.lineage).filter((value): value is string => Boolean(value))),
      ).sort(),
    [analyses],
  );

  const visibleAnalyses = useMemo(
    () =>
      analyses.filter(
        (item) =>
          (evidenceFilter === "all" || item.evidence_quality === evidenceFilter) &&
          (sourceFilter === "all" || item.data_source === sourceFilter) &&
          (symbolFilter === "all" || item.symbol === symbolFilter) &&
          (lineageFilter === "all" || item.lineage === lineageFilter),
      ),
    [analyses, evidenceFilter, sourceFilter, symbolFilter, lineageFilter],
  );

  useEffect(() => {
    const stillVisible = visibleAnalyses.some((item) => item.id === selectedId);
    const nextId = stillVisible ? selectedId : visibleAnalyses[0]?.id ?? null;
    setSelectedId(nextId);
    if (!nextId) {
      setDetail(null);
      setFindings([]);
      setPolicyEvaluation(null);
      return;
    }
    loadDetail(nextId).catch((reason) => {
      setDetailLoading(false);
      setError(reason instanceof Error ? reason.message : "Learning analysis unavailable");
    });
  }, [visibleAnalyses]);

  const regimes = detail?.result_json?.regime_summaries ?? [];
  const failureModes = detail?.result_json?.failure_modes ?? [];
  const warnings = detail?.result_json?.warnings ?? [];
  const policyReasons = policyEvaluation?.result_json?.reasons ?? [];
  const policyMetrics = policyEvaluation?.result_json?.metrics;

  return (
    <div className="space-y-5">
      <div className="glass-panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="eyebrow">Read-only interpretation layer</p>
            <h2 className="mt-1 text-xl font-semibold text-white">Learning Analysis</h2>
            <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-300">
              Inspect what the Learning Analyzer observed across persisted research or PAPER data.
              This view can report patterns and failure modes, but it cannot create proposals,
              challengers, mutations, promotions, or trading actions.
            </p>
          </div>
          <div className="rounded-xl border border-amber-300/15 bg-amber-300/[0.05] px-3 py-2 text-xs text-amber-100">
            descriptive-v1 · observation only
          </div>
        </div>

        <div className="mt-5 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          <FilterSelect
            value={evidenceFilter}
            onChange={setEvidenceFilter}
            options={[
              { value: "all", label: "All evidence" },
              ...evidenceOptions.map((v) => ({ value: v, label: v })),
            ]}
          />
          <FilterSelect
            value={sourceFilter}
            onChange={setSourceFilter}
            options={[
              { value: "all", label: "All sources" },
              ...sourceOptions.map((v) => ({ value: v, label: sourceLabel(v) })),
            ]}
          />
          <FilterSelect
            value={symbolFilter}
            onChange={setSymbolFilter}
            options={[
              { value: "all", label: "All symbols" },
              ...symbolOptions.map((v) => ({ value: v, label: v })),
            ]}
          />
          <FilterSelect
            value={lineageFilter}
            onChange={setLineageFilter}
            options={[
              { value: "all", label: "All lineages" },
              ...lineageOptions.map((v) => ({ value: v, label: v })),
            ]}
          />
        </div>
      </div>

      {error ? (
        <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-sm text-rose-100">
          {error}
        </div>
      ) : null}

      {loading ? (
        <EmptyState title="Loading learning analyses" body="Reading immutable analyzer runs." />
      ) : visibleAnalyses.length === 0 ? (
        <EmptyState
          title="No learning analyses match"
          body={
            analyses.length === 0
              ? "Learning Analysis will populate after an analyzer run has been persisted."
              : "Adjust the filters to show another persisted analysis."
          }
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[340px_minmax(0,1fr)]">
          <aside className="glass-panel h-fit p-3">
            <div className="px-2 pb-3 pt-1">
              <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                Latest analyses
              </p>
              <p className="mt-1 text-[11px] text-slate-400">Newest first</p>
            </div>
            <div className="space-y-2">
              {visibleAnalyses.map((analysis) => (
                <button
                  key={analysis.id}
                  type="button"
                  onClick={() => {
                    setSelectedId(analysis.id);
                    loadDetail(analysis.id).catch((reason) => {
                      setDetailLoading(false);
                      setError(
                        reason instanceof Error ? reason.message : "Learning analysis unavailable",
                      );
                    });
                  }}
                  className={
                    "w-full rounded-2xl border p-3 text-left transition " +
                    (selectedId === analysis.id
                      ? "border-cyan-300/20 bg-cyan-300/[0.07]"
                      : "border-white/[0.07] bg-white/[0.025] hover:bg-white/[0.045]")
                  }
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-white">
                        {analysis.lineage ?? "Unassigned lineage"}
                      </p>
                      <p className="mt-1 text-xs text-slate-300">{analysis.symbol ?? "All symbols"}</p>
                    </div>
                    <span
                      className={
                        "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                        evidenceClass(analysis.evidence_quality)
                      }
                    >
                      {analysis.evidence_quality}
                    </span>
                  </div>
                  <p className="mt-3 text-[11px] capitalize text-slate-300">
                    {sourceLabel(analysis.data_source)}
                  </p>
                  <div className="mt-2 flex items-center justify-between text-[11px] text-slate-300">
                    <span>{analysis.sample_size} samples</span>
                    <span>{analysis.windows_observed} windows</span>
                  </div>
                  <p className="mt-2 text-[10px] text-slate-400">{dateTime(analysis.created_at)}</p>
                </button>
              ))}
            </div>
          </aside>

          <div className="min-w-0 space-y-4">
            {detailLoading || !detail ? (
              <EmptyState title="Loading analysis" body="Reading findings and provenance." />
            ) : (
              <>
                <div className="glass-panel p-5">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-medium capitalize text-cyan-200">
                          {sourceLabel(detail.data_source)}
                        </span>
                        <span
                          className={
                            "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                            evidenceClass(detail.evidence_quality)
                          }
                        >
                          {detail.evidence_quality}
                        </span>
                      </div>
                      <h3 className="mt-2 text-xl font-semibold text-white">
                        {detail.lineage ?? "Learning analysis"}
                      </h3>
                      <p className="mt-1 text-sm text-slate-300">
                        {detail.symbol ?? "All symbols"} · {dateTime(detail.observation_start)} → {dateTime(detail.observation_end)}
                      </p>
                    </div>
                    <div className="text-right text-xs text-slate-300">
                      <p>Run {shortId(detail.id)}</p>
                      <p className="mt-1">{dateTime(detail.created_at)}</p>
                    </div>
                  </div>
                </div>

                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <Metric label="Samples" value={detail.sample_size} />
                  <Metric
                    label="Wins / losses"
                    value={`${detail.winner_count} / ${detail.loser_count}`}
                    hint={detail.flat_count ? `${detail.flat_count} flat` : undefined}
                  />
                  <Metric label="Windows observed" value={detail.windows_observed} />
                  <Metric
                    label="Feature comparisons"
                    value={detail.comparisons_performed}
                    hint={`${detail.features_tested} registered features`}
                  />
                </div>

                <div className="glass-panel p-5">
                  <p className="eyebrow">Provenance</p>
                  <h3 className="mt-1 text-lg font-semibold text-white">Where this result came from</h3>
                  <div className="mt-4 grid gap-2 md:grid-cols-4">
                    {[
                      {
                        label: "Research Experiment",
                        value:
                          detail.research_experiment_name ??
                          shortId(detail.research_experiment_id),
                        hint: detail.research_experiment_status ?? "not linked",
                      },
                      {
                        label: "Validation source",
                        value: sourceLabel(detail.data_source),
                        hint: "read-only input",
                      },
                      {
                        label: "Learning Analysis Run",
                        value: shortId(detail.id),
                        hint: detail.analysis_policy_version,
                      },
                      {
                        label: "Findings",
                        value: findings.length,
                        hint: "persisted feature rows",
                      },
                    ].map((step, index) => (
                      <div key={step.label} className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4">
                        <p className="text-[10px] font-semibold tracking-[0.14em] text-cyan-200">
                          {String(index + 1).padStart(2, "0")}
                        </p>
                        <p className="mt-2 text-xs text-slate-300">{step.label}</p>
                        <p className="mt-1 break-words text-sm font-medium text-white">{step.value}</p>
                        <p className="mt-1 text-[11px] text-slate-400">{step.hint}</p>
                      </div>
                    ))}
                  </div>
                  {detail.research_experiment_id ? (
                    <p className="mt-3 break-all text-[10px] text-slate-400">
                      Experiment ID: {detail.research_experiment_id}
                    </p>
                  ) : null}
                </div>

                <div className="glass-panel p-5">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <p className="eyebrow">Evidence Policy</p>
                      <h3 className="mt-1 text-lg font-semibold text-white">
                        Replication gate
                      </h3>
                      <p className="mt-1 max-w-3xl text-xs leading-5 text-slate-300">
                        evidence-policy-v1 requires independent same-symbol replication and
                        cross-symbol confirmation before descriptive findings can be marked
                        supported. Numeric thresholds remain intentionally unset in v1.
                      </p>
                    </div>
                    {policyEvaluation ? (
                      <span
                        className={
                          "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                          policyStatusClass(policyEvaluation.status)
                        }
                      >
                        {policyEvaluation.status.replaceAll("_", " ")}
                      </span>
                    ) : (
                      <span className="rounded-full border border-slate-300/15 bg-slate-300/[0.06] px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] text-slate-300">
                        Not evaluated
                      </span>
                    )}
                  </div>

                  {!policyEvaluation ? (
                    <div className="mt-4 rounded-2xl border border-white/[0.07] bg-white/[0.025] p-4 text-sm text-slate-300">
                      No immutable evidence-policy evaluation has been saved for this Learning Analysis yet.
                    </div>
                  ) : (
                    <>
                      <div className="mt-4 grid gap-3 sm:grid-cols-3">
                        <Metric
                          label="Same-symbol replications"
                          value={policyMetrics?.same_symbol_replications ?? 0}
                        />
                        <Metric
                          label="Cross-symbol confirmations"
                          value={policyMetrics?.cross_symbol_confirmations ?? 0}
                        />
                        <Metric
                          label="Supported features"
                          value={policyMetrics?.supported_feature_count ?? 0}
                        />
                      </div>

                      {policyReasons.length > 0 ? (
                        <div className="mt-4 space-y-2">
                          {policyReasons.map((reason) => (
                            <div
                              key={reason.code}
                              className="rounded-xl border border-white/[0.07] bg-white/[0.025] px-3 py-2"
                            >
                              <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-slate-400">
                                {reason.code.replaceAll("_", " ")}
                              </p>
                              <p className="mt-1 text-xs leading-5 text-slate-200">
                                {reason.message}
                              </p>
                            </div>
                          ))}
                        </div>
                      ) : null}

                      <p className="mt-4 text-[11px] leading-5 text-slate-400">
                        This evaluation is observation-only. It has no Strategy Proposal,
                        Challenger, PAPER, Risk Guard, Champion, promotion or LIVE authority.
                      </p>
                    </>
                  )}
                </div>

                <div className="glass-panel overflow-hidden">
                  <div className="border-b border-white/[0.07] px-5 py-4">
                    <p className="eyebrow">First-class diagnostic</p>
                    <h3 className="mt-1 text-lg font-semibold text-white">Failure Modes</h3>
                    <p className="mt-1 text-xs text-slate-300">
                      Descriptive observations only. Nothing here can disable, mutate, or route a strategy.
                    </p>
                  </div>
                  {failureModes.length === 0 ? (
                    <div className="px-5 py-6 text-sm text-slate-300">
                      No negative regime failure modes were recorded for this run.
                    </div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="min-w-[760px] w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-300">
                          <tr>
                            {["Regime", "Volatility", "Samples", "Wins", "Losses", "Win rate", "Mean return"].map(
                              (heading) => <th key={heading} className="px-4 py-3 font-medium">{heading}</th>,
                            )}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06] text-slate-100">
                          {failureModes.map((row, index) => (
                            <tr key={`${row.primary_regime ?? "unknown"}:${row.volatility_state ?? "unknown"}:${index}`}>
                              <td className="px-4 py-3 font-medium text-white">{row.primary_regime ?? "unknown"}</td>
                              <td className="px-4 py-3">{row.volatility_state ?? "unknown"}</td>
                              <td className="px-4 py-3">{row.samples ?? 0}</td>
                              <td className="px-4 py-3">{row.wins ?? 0}</td>
                              <td className="px-4 py-3">{row.losses ?? 0}</td>
                              <td className="px-4 py-3">{pct(row.win_rate_pct)}</td>
                              <td className="px-4 py-3">{pct(row.mean_return_pct)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                <div className="glass-panel overflow-hidden">
                  <div className="border-b border-white/[0.07] px-5 py-4">
                    <p className="eyebrow">Decision-time context</p>
                    <h3 className="mt-1 text-lg font-semibold text-white">Regime Summaries</h3>
                  </div>
                  {regimes.length === 0 ? (
                    <div className="px-5 py-6 text-sm text-slate-300">No regime summaries recorded.</div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="min-w-[900px] w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-300">
                          <tr>
                            {[
                              "Regime",
                              "Volatility",
                              "Samples",
                              "W/L",
                              "Win rate",
                              "Mean return",
                              "Mean MFE",
                              "Mean MAE",
                            ].map((heading) => <th key={heading} className="px-4 py-3 font-medium">{heading}</th>)}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06] text-slate-100">
                          {regimes.map((row, index) => (
                            <tr key={`${row.primary_regime ?? "unknown"}:${row.volatility_state ?? "unknown"}:${index}`}>
                              <td className="px-4 py-3 font-medium text-white">{row.primary_regime ?? "unknown"}</td>
                              <td className="px-4 py-3">{row.volatility_state ?? "unknown"}</td>
                              <td className="px-4 py-3">{row.samples ?? 0}</td>
                              <td className="px-4 py-3">{row.wins ?? 0}/{row.losses ?? 0}</td>
                              <td className="px-4 py-3">{pct(row.win_rate_pct)}</td>
                              <td className="px-4 py-3">{pct(row.mean_return_pct)}</td>
                              <td className="px-4 py-3">{pct(row.mean_mfe_pct)}</td>
                              <td className="px-4 py-3">{pct(row.mean_mae_pct)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                <div className="glass-panel overflow-hidden">
                  <div className="border-b border-white/[0.07] px-5 py-4">
                    <p className="eyebrow">Winner vs loser comparison</p>
                    <h3 className="mt-1 text-lg font-semibold text-white">Feature Comparisons</h3>
                    <p className="mt-1 text-xs text-slate-300">
                      v1 findings remain descriptive/unscored. Effect size is not a promotion signal.
                    </p>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="min-w-[1040px] w-full text-left text-xs">
                      <thead className="bg-white/[0.025] text-slate-300">
                        <tr>
                          {[
                            "Feature",
                            "Status",
                            "Winner mean",
                            "Loser mean",
                            "Effect",
                            "Direction",
                            "Consistency",
                            "Partitions",
                            "Samples W/L",
                          ].map((heading) => <th key={heading} className="px-3 py-3 font-medium">{heading}</th>)}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.06] text-slate-100">
                        {findings.map((finding) => (
                          <tr key={finding.id} className="hover:bg-white/[0.025]">
                            <td className="px-3 py-3 font-medium text-white">{finding.feature_name}</td>
                            <td className="px-3 py-3">{finding.status}</td>
                            <td className="px-3 py-3">{fixed(finding.winner_mean, 4)}</td>
                            <td className="px-3 py-3">{fixed(finding.loser_mean, 4)}</td>
                            <td className="px-3 py-3">{fixed(finding.effect_size, 3)}</td>
                            <td className="px-3 py-3">{directionLabel(finding.direction)}</td>
                            <td className="px-3 py-3">{consistency(finding.direction_consistency)}</td>
                            <td className="px-3 py-3">{finding.partitions_observed}</td>
                            <td className="px-3 py-3">{finding.winner_samples}/{finding.loser_samples}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="glass-panel p-5">
                  <p className="eyebrow">Versioned semantics</p>
                  <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                    <Metric label="Analyzer" value={detail.analyzer_version} />
                    <Metric label="Policy" value={detail.analysis_policy_version} />
                    <Metric label="Feature registry" value={detail.feature_registry_version} />
                    <Metric label="Strategy version" value={detail.strategy_version} />
                  </div>
                  <p className="mt-4 text-xs text-slate-300">
                    Multiple comparisons: {detail.multiple_comparisons_method}. Existing analysis runs are immutable;
                    changed analyzer, policy, or feature-registry semantics require a new version/run.
                  </p>
                  {warnings.length > 0 ? (
                    <div className="mt-4 rounded-2xl border border-amber-300/15 bg-amber-300/[0.04] p-4">
                      <p className="text-xs font-semibold uppercase tracking-[0.12em] text-amber-100">Analyzer warnings</p>
                      <ul className="mt-2 space-y-1 text-xs leading-5 text-slate-300">
                        {warnings.map((warning) => <li key={warning}>• {warning}</li>)}
                      </ul>
                    </div>
                  ) : null}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
