"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { createClient } from "@/lib/supabase/client";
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
      <p className="mt-2 text-base font-semibold text-white sm:text-xl">{value}</p>
      {hint ? <p className="mt-1 text-xs text-slate-300">{hint}</p> : null}
    </div>
  );
}

function EmptyState({ title, body }: { title: string; body: string }) {
  return (
    <div className="glass-panel flex min-h-56 items-center justify-center p-8 text-center">
      <div className="max-w-xl">
        <p className="text-xs font-semibold text-white sm:text-sm">{title}</p>
        <p className="mt-2 text-xs leading-5 text-slate-300 sm:text-sm sm:leading-6">{body}</p>
      </div>
    </div>
  );
}

function evidenceSwedish(v: EvidenceQuality) {
  if (v === "strong") return "Stark evidens";
  if (v === "medium") return "Medel evidens";
  if (v === "weak") return "Svag evidens";
  return "Otillräcklig";
}

function evidenceDotClass(v: EvidenceQuality) {
  if (v === "strong") return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
  if (v === "medium") return "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.45)]";
  if (v === "weak") return "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
  return "bg-slate-500";
}

function evidenceTextClass(v: EvidenceQuality) {
  if (v === "strong") return "text-emerald-300";
  if (v === "medium") return "text-cyan-300";
  if (v === "weak") return "text-amber-300";
  return "text-slate-300";
}

function dataSourceSwedish(v: DataSource) {
  if (v === "historical_discovery") return "Historisk sökning";
  if (v === "historical_validation") return "Historisk validering";
  if (v === "paper") return "Paper trading";
  return v;
}

function findingDotClass(status: Finding["status"]) {
  if (status === "signal") return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
  if (status === "no_signal") return "bg-slate-600";
  return "bg-slate-700";
}

function directionSwedish(v: string | null | undefined) {
  if (v === "higher_in_wins") return "Högre vid vinst";
  if (v === "lower_in_wins") return "Lägre vid vinst";
  if (v === "equal") return "Ingen skillnad";
  return "";
}

function policyLabelSwedish(v: EvidencePolicyStatus) {
  if (v === "EVIDENCE_SUPPORTED") return "Godkänd";
  if (v === "NOT_ENOUGH_EVIDENCE") return "Ej tillräcklig evidens";
  if (v === "DATA_QUALITY_BLOCKED") return "Blockerad — datakvalitet";
  return "Ej utvärderad";
}

function policyExplanation(v: EvidencePolicyStatus) {
  if (v === "EVIDENCE_SUPPORTED") return "Tillräckligt många oberoende test bekräftar mönstret.";
  if (v === "NOT_ENOUGH_EVIDENCE") return "Fler replikeringar krävs innan mönstret anses tillförlitligt.";
  if (v === "DATA_QUALITY_BLOCKED") return "Datakvaliteten uppfyller inte kraven för en giltig bedömning.";
  return "Ingen bedömning har körts ännu.";
}

function policyBgClass(v: EvidencePolicyStatus) {
  if (v === "EVIDENCE_SUPPORTED") return "border-emerald-400/30 bg-emerald-400/10";
  if (v === "DATA_QUALITY_BLOCKED") return "border-rose-400/30 bg-rose-400/10";
  return "border-amber-400/30 bg-amber-400/10";
}

function policyDotClass(v: EvidencePolicyStatus) {
  if (v === "EVIDENCE_SUPPORTED") return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
  if (v === "DATA_QUALITY_BLOCKED") return "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]";
  return "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
}

function policyTextClass(v: EvidencePolicyStatus) {
  if (v === "EVIDENCE_SUPPORTED") return "text-emerald-300";
  if (v === "DATA_QUALITY_BLOCKED") return "text-rose-300";
  return "text-amber-300";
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
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function handleClickOutside(event: MouseEvent) {
      const target = event.target as Node;
      if (
        !buttonRef.current?.contains(target) &&
        !dropdownRef.current?.contains(target)
      ) {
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

// Module-level cache — persists across navigations
let analysisListCache: { analyses: AnalysisSummary[] } | null = null;

export function LearningAnalysisSection({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const la = t.learningAnalysis;
  const supabase = useMemo(() => createClient(), []);
  const [analyses, setAnalyses] = useState<AnalysisSummary[]>(analysisListCache?.analyses ?? []);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<AnalysisDetail | null>(null);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [policyEvaluation, setPolicyEvaluation] = useState<EvidencePolicyEvaluation | null>(null);
  const [loading, setLoading] = useState(!analysisListCache);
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

  async function loadAnalyses(silent = false) {
    if (!apiUrl) {
      setError("Trading API URL is not configured");
      setLoading(false);
      return;
    }
    if (!silent) { setLoading(true); setError(""); }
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
    const nextAnalyses = payload.analyses ?? [];
    analysisListCache = { analyses: nextAnalyses };
    setAnalyses(nextAnalyses);
    if (!silent) setLoading(false);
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
    loadAnalyses(!!analysisListCache).catch((reason) => {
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
            <p className="eyebrow">{la.eyebrow}</p>
            <h2 className="mt-1 text-base font-semibold text-white sm:text-xl">{la.title}</h2>
            <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-300 sm:text-sm sm:leading-6">
              {la.description}
            </p>
          </div>
          <div className="rounded-xl border border-amber-300/15 bg-amber-300/[0.05] px-3 py-2 text-xs text-amber-100">
            {la.observerBadge}
          </div>
        </div>

        <div className="mt-5 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          <FilterSelect
            value={evidenceFilter}
            onChange={setEvidenceFilter}
            options={[
              { value: "all", label: la.filterAllEvidence },
              ...evidenceOptions.map((v) => ({ value: v, label: v })),
            ]}
          />
          <FilterSelect
            value={sourceFilter}
            onChange={setSourceFilter}
            options={[
              { value: "all", label: la.filterAllSources },
              ...sourceOptions.map((v) => ({ value: v, label: sourceLabel(v) })),
            ]}
          />
          <FilterSelect
            value={symbolFilter}
            onChange={setSymbolFilter}
            options={[
              { value: "all", label: la.filterAllSymbols },
              ...symbolOptions.map((v) => ({ value: v, label: v })),
            ]}
          />
          <FilterSelect
            value={lineageFilter}
            onChange={setLineageFilter}
            options={[
              { value: "all", label: la.filterAllLineages },
              ...lineageOptions.map((v) => ({ value: v, label: v })),
            ]}
          />
        </div>
      </div>

      {error ? (
        <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-xs text-rose-100 sm:text-sm">
          {error}
        </div>
      ) : null}

      {loading ? (
        <EmptyState title={la.loadingTitle} body={la.loadingBody} />
      ) : visibleAnalyses.length === 0 ? (
        <EmptyState
          title={la.noMatchTitle}
          body={
            analyses.length === 0
              ? la.noMatchBodyEmpty
              : la.noMatchBodyFilter
          }
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[340px_minmax(0,1fr)]">
          <aside className="glass-panel h-fit p-3">
            <div className="px-2 pb-3 pt-1">
              <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                {la.sidebarHeading}
              </p>
            </div>
            <div className="space-y-2">
              {visibleAnalyses.map((analysis) => {
                const eColor = evidenceDotClass(analysis.evidence_quality);
                const signals = analysis.winner_count;
                return (
                  <button
                    key={analysis.id}
                    type="button"
                    onClick={() => {
                      setSelectedId(analysis.id);
                      loadDetail(analysis.id).catch((reason) => {
                        setDetailLoading(false);
                        setError(reason instanceof Error ? reason.message : "Learning analysis unavailable");
                      });
                    }}
                    className={
                      "w-full rounded-2xl border p-3 text-left transition " +
                      (selectedId === analysis.id
                        ? "border-cyan-300/20 bg-cyan-300/[0.07]"
                        : "border-white/[0.07] bg-white/[0.025] hover:bg-white/[0.045]")
                    }
                  >
                    <div className="flex items-center gap-2">
                      <span className={`h-2 w-2 shrink-0 rounded-full ${eColor}`} />
                      <p className="truncate text-xs font-semibold text-white sm:text-sm">
                        {analysis.lineage ?? la.noStrategy}
                      </p>
                    </div>
                    <p className="mt-0.5 pl-4 text-[11px] text-slate-300">
                      {analysis.symbol ?? la.allSymbols}
                    </p>
                    <div className="mt-2 pl-4 flex items-center justify-between">
                      <span className={`text-xs font-medium ${evidenceTextClass(analysis.evidence_quality)}`}>
                        {evidenceSwedish(analysis.evidence_quality)}
                      </span>
                      <span className="text-[11px] text-slate-300">
                        <span className="text-white">{signals}</span> {la.signals}
                      </span>
                    </div>
                    <p className="mt-1.5 pl-4 text-[10px] text-slate-300">{dateTime(analysis.created_at)}</p>
                  </button>
                );
              })}
            </div>
          </aside>

          <div className="min-w-0 space-y-4">
            {detailLoading || !detail ? (
              <EmptyState title={la.detailLoadingTitle} body={la.detailLoadingBody} />
            ) : (
              <>
                {/* Header */}
                <div className="glass-panel p-5">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-medium capitalize text-cyan-200">{dataSourceSwedish(detail.data_source)}</span>
                        <span className={`text-xs font-semibold ${evidenceTextClass(detail.evidence_quality)}`}>{evidenceSwedish(detail.evidence_quality)}</span>
                      </div>
                      <h3 className="mt-2 text-base font-semibold text-white sm:text-xl">{detail.lineage ?? la.title}</h3>
                      <p className="mt-1 text-xs text-slate-300 sm:text-sm">
                        {detail.symbol ?? la.allSymbols} · {dateTime(detail.observation_start)} → {dateTime(detail.observation_end)}
                      </p>
                    </div>
                    <div className="text-right text-xs text-slate-300">
                      <p>{la.runPrefix} {shortId(detail.id)}</p>
                      <p className="mt-1">{dateTime(detail.created_at)}</p>
                    </div>
                  </div>
                </div>

                {/* Nyckeltal */}
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  {[
                    { label: la.metrics.samples, value: detail.sample_size, hint: undefined },
                    { label: la.metrics.winnersLosers, value: `${detail.winner_count} / ${detail.loser_count}`, hint: detail.flat_count ? `${detail.flat_count} flat` : undefined },
                    { label: la.metrics.windowsObserved, value: detail.windows_observed, hint: undefined },
                    { label: la.metrics.featureComparisons, value: detail.comparisons_performed, hint: `${detail.features_tested} ${la.metrics.registeredFeaturesHint}` },
                  ].map((m) => (
                    <div key={m.label} className="rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4">
                      <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-300">{m.label}</p>
                      <p className="mt-2 text-base font-semibold text-white sm:text-xl">{m.value}</p>
                      {m.hint ? <p className="mt-1 text-xs text-slate-300">{m.hint}</p> : null}
                    </div>
                  ))}
                </div>

                {/* Var kom datan ifrån? */}
                <div className="glass-panel p-5">
                  <p className="eyebrow">{la.origin.eyebrow}</p>
                  <h3 className="mt-1 text-sm font-semibold text-white sm:text-lg">{la.origin.title}</h3>
                  <div className="mt-4 grid gap-2 md:grid-cols-4">
                    {[
                      {
                        label: la.origin.researchExperiment,
                        value: detail.research_experiment_name ?? shortId(detail.research_experiment_id),
                        hint: detail.research_experiment_status ?? la.origin.notLinked,
                      },
                      {
                        label: la.origin.dataSource,
                        value: dataSourceSwedish(detail.data_source),
                        hint: la.origin.readOnlyInput,
                      },
                      {
                        label: la.origin.analysisRun,
                        value: shortId(detail.id),
                        hint: detail.analysis_policy_version,
                      },
                      {
                        label: la.origin.findings,
                        value: findings.length,
                        hint: la.origin.savedFeaturesHint,
                      },
                    ].map((step, index) => (
                      <div key={step.label} className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4">
                        <p className="text-[10px] font-semibold tracking-[0.14em] text-cyan-200">
                          {String(index + 1).padStart(2, "0")}
                        </p>
                        <p className="mt-2 text-xs text-slate-300">{step.label}</p>
                        <p className="mt-1 break-words text-xs font-medium text-white sm:text-sm">{step.value}</p>
                        <p className="mt-1 text-[11px] text-slate-300">{step.hint}</p>
                      </div>
                    ))}
                  </div>
                  {detail.research_experiment_id ? (
                    <p className="mt-3 break-all text-[10px] text-slate-300">
                      {la.origin.experimentIdPrefix} {detail.research_experiment_id}
                    </p>
                  ) : null}
                </div>

                {/* Feature-jämförelser */}
                <div className="glass-panel overflow-hidden">
                  <div className="border-b border-white/[0.07] px-5 py-4">
                    <p className="eyebrow">{la.featureComparisons.eyebrow}</p>
                    <h3 className="mt-1 text-sm font-semibold text-white sm:text-lg">{la.featureComparisons.title}</h3>
                    <p className="mt-1 text-xs text-slate-300">
                      {la.featureComparisons.description}
                    </p>
                  </div>
                  {/* Desktop */}
                  <div className="hidden overflow-auto max-h-[440px] sm:block [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-white/[0.025] text-slate-300">
                        <tr>
                          {[la.featureComparisons.cols.feature, la.featureComparisons.cols.status, la.featureComparisons.cols.winnerMean, la.featureComparisons.cols.loserMean, la.featureComparisons.cols.effect, la.featureComparisons.cols.direction, la.featureComparisons.cols.consistency, la.featureComparisons.cols.partitions, la.featureComparisons.cols.samplesWL].map((h) => (
                            <th key={h} className="px-3 py-3 font-medium">{h}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.06]">
                        {findings.map((finding) => (
                          <tr key={finding.id} className="hover:bg-white/[0.025]">
                            <td className="px-3 py-3 font-medium text-white capitalize">
                              <div className="flex items-center gap-2">
                                <span className={`h-2 w-2 shrink-0 rounded-full ${findingDotClass(finding.status)}`} />
                                {finding.feature_name.replaceAll("_", " ")}
                              </div>
                            </td>
                            <td className={`px-3 py-3 ${finding.status === "signal" ? "text-emerald-300 font-medium" : "text-slate-400"}`}>{finding.status === "signal" ? la.featureComparisons.statusSignal : finding.status === "no_signal" ? la.featureComparisons.statusNoSignal : finding.status === "unscored" ? la.featureComparisons.statusUnscored : la.featureComparisons.statusNoData}</td>
                            <td className="px-3 py-3 tabular-nums text-slate-300">{fixed(finding.winner_mean, 4)}</td>
                            <td className="px-3 py-3 tabular-nums text-slate-300">{fixed(finding.loser_mean, 4)}</td>
                            <td className="px-3 py-3 tabular-nums text-slate-300">{fixed(finding.effect_size, 3)}</td>
                            <td className="px-3 py-3 text-slate-300">{directionSwedish(finding.direction)}</td>
                            <td className="px-3 py-3 tabular-nums text-slate-300">{consistency(finding.direction_consistency)}</td>
                            <td className="px-3 py-3 tabular-nums text-slate-300">{finding.partitions_observed}</td>
                            <td className="px-3 py-3 tabular-nums text-slate-300">{finding.winner_samples}/{finding.loser_samples}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {/* Mobile */}
                  <div className="max-h-[360px] overflow-y-auto sm:hidden [scrollbar-width:none]">
                    <div className="grid grid-cols-[1fr_auto_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
                      <span>Feature</span>
                      <span>Effect</span>
                      <span className="text-right">W/L</span>
                    </div>
                    {findings.map((finding) => (
                      <div key={finding.id} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                        <div className="flex items-center gap-2 mb-1">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${findingDotClass(finding.status)}`} />
                          <span className="truncate text-[11px] font-semibold text-white capitalize">{finding.feature_name.replaceAll("_", " ")}</span>
                          <span className="flex-1" />
                          <span className={`shrink-0 text-[10px] font-medium ${finding.status === "signal" ? "text-emerald-300" : "text-slate-500"}`}>
                            {finding.status === "signal" ? la.featureComparisons.statusSignal : finding.status === "no_signal" ? la.featureComparisons.statusNoSignal : finding.status === "unscored" ? la.featureComparisons.statusUnscored : la.featureComparisons.statusNoData}
                          </span>
                        </div>
                        <div className="grid grid-cols-[1fr_auto_auto] items-center gap-x-3 pl-3">
                          <span className="text-[10px] text-slate-500 truncate">{directionSwedish(finding.direction)} · {consistency(finding.direction_consistency)} kons.</span>
                          <span className="text-[10px] tabular-nums text-slate-400">{fixed(finding.effect_size, 3)}</span>
                          <span className="text-right text-[10px] tabular-nums text-slate-500">{finding.winner_samples}/{finding.loser_samples}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Varningszoner (Failure Modes) */}
                <div className="glass-panel overflow-hidden">
                  <div className="border-b border-white/[0.07] px-5 py-4">
                    <p className="eyebrow">{la.warningZones.eyebrow}</p>
                    <h3 className="mt-1 text-sm font-semibold text-white sm:text-lg">{la.warningZones.title}</h3>
                    <p className="mt-1 text-xs text-slate-300">
                      {la.warningZones.description}
                    </p>
                  </div>
                  {failureModes.length === 0 ? (
                    <div className="px-5 py-6 text-xs text-slate-300 sm:text-sm">
                      {la.warningZones.emptyState}
                    </div>
                  ) : (
                    <>
                    <div className="hidden overflow-x-auto sm:block [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-300">
                          <tr>
                            {[la.warningZones.cols.trend, la.warningZones.cols.volatility, la.warningZones.cols.samples, la.warningZones.cols.winners, la.warningZones.cols.losers, la.warningZones.cols.winRate, la.warningZones.cols.avgReturn].map((h) => (
                              <th key={h} className="px-4 py-3 font-medium">{h}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06]">
                          {failureModes.map((row, index) => (
                            <tr key={`${row.primary_regime ?? ""}:${row.volatility_state ?? ""}:${index}`} className="hover:bg-white/[0.025]">
                              <td className="px-4 py-3 font-medium text-white">{row.primary_regime ?? "—"}</td>
                              <td className="px-4 py-3 text-slate-300">{row.volatility_state ?? "—"}</td>
                              <td className="px-4 py-3 tabular-nums text-slate-300">{row.samples ?? 0}</td>
                              <td className="px-4 py-3 tabular-nums text-emerald-300">{row.wins ?? 0}</td>
                              <td className="px-4 py-3 tabular-nums text-rose-300">{row.losses ?? 0}</td>
                              <td className="px-4 py-3 tabular-nums text-rose-300">{pct(row.win_rate_pct)}</td>
                              <td className="px-4 py-3 tabular-nums text-rose-300">{pct(row.mean_return_pct)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    {/* Mobile */}
                    <div className="sm:hidden">
                      <div className="grid grid-cols-[1fr_auto_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
                        <span>Trend · Volatilitet</span>
                        <span>W%</span>
                        <span className="text-right">Avk.</span>
                      </div>
                      {failureModes.map((row, index) => (
                        <div key={`${row.primary_regime ?? ""}:${row.volatility_state ?? ""}:${index}`} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                          <div className="flex items-center gap-2 mb-1">
                            <span className="truncate text-[11px] font-semibold text-white">{row.primary_regime ?? "—"}</span>
                            <span className="flex-1" />
                            <span className="shrink-0 text-[10px] tabular-nums text-rose-300">{pct(row.win_rate_pct)}</span>
                          </div>
                          <div className="grid grid-cols-[1fr_auto] gap-x-3 pl-0">
                            <span className="text-[10px] text-slate-500">{row.volatility_state ?? "—"} · {row.samples ?? 0} smp · <span className="text-emerald-300">{row.wins ?? 0}W</span>/<span className="text-rose-300">{row.losses ?? 0}L</span></span>
                            <span className="text-right text-[10px] tabular-nums text-rose-300">{pct(row.mean_return_pct)}</span>
                          </div>
                        </div>
                      ))}
                    </div>
                    </>
                  )}
                </div>

                {/* Regimöversikt */}
                <div className="glass-panel overflow-hidden">
                  <div className="border-b border-white/[0.07] px-5 py-4">
                    <p className="eyebrow">{la.regimeOverview.eyebrow}</p>
                    <h3 className="mt-1 text-sm font-semibold text-white sm:text-lg">{la.regimeOverview.title}</h3>
                    <p className="mt-1 text-xs text-slate-300">
                      {la.regimeOverview.description}
                    </p>
                  </div>
                  {regimes.length === 0 ? (
                    <div className="px-5 py-6 text-xs text-slate-300 sm:text-sm">{la.regimeOverview.emptyState}</div>
                  ) : (
                    <>
                    <div className="hidden overflow-x-auto sm:block [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-300">
                          <tr>
                            {[la.regimeOverview.cols.trend, la.regimeOverview.cols.volatility, la.regimeOverview.cols.samples, la.regimeOverview.cols.wl, la.regimeOverview.cols.winRate, la.regimeOverview.cols.avgReturn, la.regimeOverview.cols.bestMove, la.regimeOverview.cols.worstMove].map((h) => (
                              <th key={h} className="px-4 py-3 font-medium">{h}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06]">
                          {regimes.map((row, index) => {
                            const wr = numeric(row.win_rate_pct);
                            const mr = numeric(row.mean_return_pct);
                            return (
                              <tr key={`${row.primary_regime ?? ""}:${row.volatility_state ?? ""}:${index}`} className="hover:bg-white/[0.025]">
                                <td className="px-4 py-3 font-medium text-white">{row.primary_regime ?? "—"}</td>
                                <td className="px-4 py-3 text-slate-300">{row.volatility_state ?? "—"}</td>
                                <td className="px-4 py-3 tabular-nums text-slate-300">{row.samples ?? 0}</td>
                                <td className="px-4 py-3 tabular-nums"><span className="text-emerald-300">{row.wins ?? 0}</span><span className="text-slate-500">/</span><span className="text-rose-300">{row.losses ?? 0}</span></td>
                                <td className={`px-4 py-3 tabular-nums font-medium ${wr !== null && wr >= 50 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.win_rate_pct)}</td>
                                <td className={`px-4 py-3 tabular-nums font-medium ${mr !== null && mr >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.mean_return_pct)}</td>
                                <td className="px-4 py-3 tabular-nums text-slate-300">{pct(row.mean_mfe_pct)}</td>
                                <td className="px-4 py-3 tabular-nums text-slate-300">{pct(row.mean_mae_pct)}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                    {/* Mobile */}
                    <div className="sm:hidden">
                      <div className="grid grid-cols-[1fr_auto_auto_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
                        <span>Trend</span>
                        <span>W/L</span>
                        <span>W%</span>
                        <span className="text-right">Avk.</span>
                      </div>
                      {regimes.map((row, index) => {
                        const wr = numeric(row.win_rate_pct);
                        const mr = numeric(row.mean_return_pct);
                        return (
                          <div key={`${row.primary_regime ?? ""}:${row.volatility_state ?? ""}:${index}`} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                            <div className="grid grid-cols-[1fr_auto_auto_auto] items-center gap-x-3 mb-1">
                              <span className="truncate text-[11px] font-semibold text-white">{row.primary_regime ?? "—"}</span>
                              <span className="text-[10px] tabular-nums"><span className="text-emerald-300">{row.wins ?? 0}</span><span className="text-slate-600">/</span><span className="text-rose-300">{row.losses ?? 0}</span></span>
                              <span className={`text-[10px] tabular-nums font-medium ${wr !== null && wr >= 50 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.win_rate_pct)}</span>
                              <span className={`text-right text-[10px] tabular-nums font-medium ${mr !== null && mr >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(row.mean_return_pct)}</span>
                            </div>
                            <div className="text-[10px] text-slate-500">{row.volatility_state ?? "—"} · {row.samples ?? 0} smp · bäst {pct(row.mean_mfe_pct)} / sämst {pct(row.mean_mae_pct)}</div>
                          </div>
                        );
                      })}
                    </div>
                    </>
                  )}
                </div>

                {/* Godkänd för vidare test? */}
                <div className="glass-panel p-5">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <p className="eyebrow">{la.evidenceGate.eyebrow}</p>
                      <h3 className="mt-1 text-sm font-semibold text-white sm:text-lg">{la.evidenceGate.title}</h3>
                      <p className="mt-1 max-w-3xl text-xs leading-5 text-slate-300">
                        {la.evidenceGate.description}
                      </p>
                    </div>
                    {policyEvaluation ? (
                      <span className={`rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] ${policyStatusClass(policyEvaluation.status)}`}>
                        {policyLabelSwedish(policyEvaluation.status)}
                      </span>
                    ) : (
                      <span className="rounded-full border border-slate-300/15 bg-slate-300/[0.06] px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] text-slate-300">
                        {la.evidenceGate.notEvaluated}
                      </span>
                    )}
                  </div>

                  {!policyEvaluation ? (
                    <div className="mt-4 rounded-2xl border border-white/[0.08] bg-white/[0.025] px-4 py-4">
                      <div className="flex items-center gap-2">
                        <span className="h-2 w-2 rounded-full bg-slate-600" />
                        <p className="text-xs font-medium text-slate-300 sm:text-sm">{la.evidenceGate.notYetEvaluatedTitle}</p>
                      </div>
                      <p className="mt-2 text-xs leading-5 text-slate-300">
                        {la.evidenceGate.notYetEvaluatedBody}
                      </p>
                    </div>
                  ) : (
                    <>
                      <div className="mt-4 grid gap-3 sm:grid-cols-3">
                        {[
                          { label: la.evidenceGate.metrics.sameSymbolReplications, value: policyMetrics?.same_symbol_replications ?? 0 },
                          { label: la.evidenceGate.metrics.crossSymbolConfirmations, value: policyMetrics?.cross_symbol_confirmations ?? 0 },
                          { label: la.evidenceGate.metrics.supportedFeatures, value: policyMetrics?.supported_feature_count ?? 0 },
                        ].map((m) => (
                          <div key={m.label} className="rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4">
                            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-300">{m.label}</p>
                            <p className="mt-2 text-base font-semibold text-white sm:text-xl">{m.value}</p>
                          </div>
                        ))}
                      </div>
                      {policyReasons.length > 0 ? (
                        <div className="mt-4 space-y-2">
                          {policyReasons.map((reason) => (
                            <div key={reason.code} className="rounded-xl border border-white/[0.07] bg-white/[0.025] px-3 py-2">
                              <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-slate-300">
                                {reason.code.replaceAll("_", " ")}
                              </p>
                              <p className="mt-1 text-xs leading-5 text-slate-200">{reason.message}</p>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </>
                  )}
                </div>

                {/* Versionsinfo */}
                <div className="glass-panel p-5">
                  <p className="eyebrow">{la.versionInfo.eyebrow}</p>
                  <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                    {[
                      { label: "Analyzer", value: detail.analyzer_version },
                      { label: "Policy", value: detail.analysis_policy_version },
                      { label: "Feature registry", value: detail.feature_registry_version },
                      { label: la.versionInfo.strategyVersion, value: detail.strategy_version },
                    ].map((m) => (
                      <div key={m.label} className="rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4">
                        <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-300">{m.label}</p>
                        <p className="mt-2 text-xs font-semibold text-white break-all sm:text-sm">{m.value}</p>
                      </div>
                    ))}
                  </div>
                  <p className="mt-4 text-xs text-slate-300">
                    {la.versionInfo.comparisonMethodPrefix} {detail.multiple_comparisons_method}{la.versionInfo.comparisonMethodSuffix}
                  </p>
                  {warnings.length > 0 ? (
                    <div className="mt-4 rounded-2xl border border-amber-300/15 bg-amber-300/[0.04] p-4">
                      <p className="text-xs font-semibold uppercase tracking-[0.12em] text-amber-100">{la.versionInfo.analyzerWarnings}</p>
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
