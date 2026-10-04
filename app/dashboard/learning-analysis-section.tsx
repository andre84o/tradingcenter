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
  return "text-slate-400";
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
            <p className="eyebrow">Lärlingsanalys · observatör</p>
            <h2 className="mt-1 text-xl font-semibold text-white">Learning Analysis</h2>
            <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-300">
              Visar vad systemet lärde sig från historiska test eller paper trading. Kan inte påverka handel — bara observera och rapportera.
            </p>
          </div>
          <div className="rounded-xl border border-amber-300/15 bg-amber-300/[0.05] px-3 py-2 text-xs text-amber-100">
            Observatör · kan ej handla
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
        <EmptyState title="Laddar analyser" body="Läser sparade analyskörningar." />
      ) : visibleAnalyses.length === 0 ? (
        <EmptyState
          title="Inga analyser matchar"
          body={
            analyses.length === 0
              ? "Analyser visas här efter att en analyskörning sparats."
              : "Justera filtren för att se andra analyser."
          }
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[340px_minmax(0,1fr)]">
          <aside className="glass-panel h-fit p-3">
            <div className="px-2 pb-3 pt-1">
              <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                Analyser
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
                      <p className="truncate text-sm font-semibold text-white">
                        {analysis.lineage ?? "Utan strategi"}
                      </p>
                    </div>
                    <p className="mt-0.5 pl-4 text-[11px] text-slate-500">
                      {analysis.symbol ?? "Alla symboler"}
                    </p>
                    <div className="mt-2 pl-4 flex items-center justify-between">
                      <span className={`text-xs font-medium ${evidenceTextClass(analysis.evidence_quality)}`}>
                        {evidenceSwedish(analysis.evidence_quality)}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        <span className="text-white">{signals}</span> signaler
                      </span>
                    </div>
                    <p className="mt-1.5 pl-4 text-[10px] text-slate-600">{dateTime(analysis.created_at)}</p>
                  </button>
                );
              })}
            </div>
          </aside>

          <div className="min-w-0 space-y-4">
            {detailLoading || !detail ? (
              <EmptyState title="Laddar analys" body="Läser fynd och bedömning." />
            ) : (
              <>
                {/* BLOCK 1: Vad analyserades? */}
                <div className="glass-panel p-5">
                  <p className="eyebrow">Block 1 av 4</p>
                  <h3 className="mt-1 text-lg font-semibold text-white">Vad analyserades?</h3>
                  <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-3">
                      <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-500">Prover</p>
                      <p className="mt-2 text-xl font-semibold text-white">{detail.sample_size}</p>
                      <p className="mt-1 text-xs text-slate-400">{detail.windows_observed} fönster</p>
                    </div>
                    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-3">
                      <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-500">Vinnare / Förlorare</p>
                      <p className="mt-2 text-xl font-semibold">
                        <span className="text-emerald-300">{detail.winner_count}</span>
                        <span className="text-slate-500"> / </span>
                        <span className="text-rose-300">{detail.loser_count}</span>
                      </p>
                      <p className="mt-1 text-xs text-slate-400">{detail.flat_count} flat</p>
                    </div>
                    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-3">
                      <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-500">Features testade</p>
                      <p className="mt-2 text-xl font-semibold text-white">{detail.features_tested}</p>
                      <p className="mt-1 text-xs text-slate-400">{detail.comparisons_performed} jämförelser</p>
                    </div>
                    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-3">
                      <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-500">Datakvalitet</p>
                      <p className={`mt-2 text-xl font-semibold ${evidenceTextClass(detail.evidence_quality)}`}>
                        {evidenceSwedish(detail.evidence_quality)}
                      </p>
                      <p className="mt-1 text-xs text-slate-400 capitalize">{dataSourceSwedish(detail.data_source)}</p>
                    </div>
                  </div>
                </div>

                {/* BLOCK 2: Vad hittades? */}
                <div className="glass-panel p-5">
                  <p className="eyebrow">Block 2 av 4</p>
                  <h3 className="mt-1 text-lg font-semibold text-white">Vad hittades?</h3>
                  {(() => {
                    const signalCount = findings.filter((f) => f.status === "signal").length;
                    return (
                      <p className="mt-1 text-sm text-slate-300">
                        <span className={`font-semibold ${signalCount > 0 ? "text-emerald-300" : "text-slate-400"}`}>{signalCount}</span>
                        {" av "}
                        <span className="font-semibold text-white">{findings.length}</span>
                        {" testade features visade en signal."}
                      </p>
                    );
                  })()}
                  {findings.length === 0 ? (
                    <p className="mt-4 text-sm text-slate-400">Inga fynd sparade för denna analys.</p>
                  ) : (
                    <>
                      <div className="mt-3 grid grid-cols-[1fr_80px_80px_80px_90px] gap-x-3 px-3 pb-1 text-[9px] font-semibold uppercase tracking-[0.12em] text-slate-500">
                        <span>Feature</span>
                        <span className="text-right">Vinnare</span>
                        <span className="text-right">Förlorare</span>
                        <span className="text-right">Effekt</span>
                        <span className="text-right">Status</span>
                      </div>
                      <div className="max-h-[440px] overflow-y-auto space-y-1 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                        {[...findings]
                          .sort((a, b) => {
                            const order = { signal: 0, no_signal: 1, unscored: 2, no_data: 3 };
                            return (order[a.status] ?? 9) - (order[b.status] ?? 9);
                          })
                          .map((finding) => (
                            <div
                              key={finding.id}
                              className="grid grid-cols-[1fr_80px_80px_80px_90px] gap-x-3 items-center rounded-xl border border-white/[0.05] bg-white/[0.02] px-3 py-2"
                            >
                              <div className="flex items-center gap-2 min-w-0">
                                <span className={`h-2 w-2 shrink-0 rounded-full ${findingDotClass(finding.status)}`} />
                                <span className="truncate text-xs text-slate-300 capitalize">
                                  {finding.feature_name.replaceAll("_", " ")}
                                </span>
                              </div>
                              <span className="text-right text-[11px] tabular-nums text-slate-400">
                                {fixed(finding.winner_mean, 3)}
                              </span>
                              <span className="text-right text-[11px] tabular-nums text-slate-400">
                                {fixed(finding.loser_mean, 3)}
                              </span>
                              <span className="text-right text-[11px] tabular-nums text-slate-300">
                                {fixed(finding.effect_size, 3)}
                              </span>
                              <span className={`text-right text-[11px] font-medium ${finding.status === "signal" ? "text-emerald-300" : "text-slate-600"}`}>
                                {finding.status === "signal" ? "Signal" : finding.status === "no_signal" ? "Ingen signal" : finding.status === "unscored" ? "Ej poängsatt" : "Ingen data"}
                              </span>
                            </div>
                          ))}
                      </div>
                    </>
                  )}
                </div>

                {/* BLOCK 3: Regimer */}
                {regimes.length > 0 && (
                  <div className="glass-panel overflow-hidden">
                    <div className="border-b border-white/[0.07] px-5 py-4">
                      <p className="eyebrow">Block 3 av 4</p>
                      <h3 className="mt-1 text-lg font-semibold text-white">Hur gick det per marknadsregim?</h3>
                      <p className="mt-0.5 text-xs text-slate-400">Varje rad visar prestanda i en specifik marknadstyp — t.ex. upptrend med hög volatilitet.</p>
                    </div>
                    <div className="overflow-x-auto [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-300">
                          <tr>
                            {["Trend", "Volatilitet", "Prover", "Vann / Förlorade", "Vinstfrekvens", "Snittavkastning"].map((h) => (
                              <th key={h} className="px-4 py-3 font-medium">{h}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06]">
                          {regimes.map((row, i) => {
                            const wr = numeric(row.win_rate_pct);
                            const mr = numeric(row.mean_return_pct);
                            return (
                              <tr key={`${row.primary_regime ?? ""}:${row.volatility_state ?? ""}:${i}`} className="hover:bg-white/[0.025]">
                                <td className="px-4 py-3 font-medium text-white">{row.primary_regime ?? "—"}</td>
                                <td className="px-4 py-3 text-slate-300">{row.volatility_state ?? "—"}</td>
                                <td className="px-4 py-3 tabular-nums text-slate-300">{row.samples ?? 0}</td>
                                <td className="px-4 py-3 tabular-nums">
                                  <span className="text-emerald-300">{row.wins ?? 0}</span>
                                  <span className="text-slate-500"> / </span>
                                  <span className="text-rose-300">{row.losses ?? 0}</span>
                                </td>
                                <td className={`px-4 py-3 tabular-nums font-medium ${wr !== null && wr >= 50 ? "text-emerald-300" : "text-rose-300"}`}>
                                  {pct(row.win_rate_pct)}
                                </td>
                                <td className={`px-4 py-3 tabular-nums font-medium ${mr !== null && mr >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                                  {pct(row.mean_return_pct)}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* BLOCK 4: Godkänd? */}
                <div className="glass-panel p-5">
                  <p className="eyebrow">{regimes.length > 0 ? "Block 4 av 4" : "Block 3 av 3"}</p>
                  <h3 className="mt-1 text-lg font-semibold text-white">Godkänd för vidare test?</h3>
                  <p className="mt-1 text-sm text-slate-400">
                    Systemet kontrollerar om tillräckligt många oberoende test bekräftar samma mönster.
                  </p>
                  {!policyEvaluation ? (
                    <div className="mt-4 rounded-2xl border border-white/[0.08] bg-white/[0.025] px-4 py-4">
                      <div className="flex items-center gap-2">
                        <span className="h-2 w-2 rounded-full bg-slate-600" />
                        <p className="text-sm font-medium text-slate-300">Ännu ej utvärderad</p>
                      </div>
                      <p className="mt-2 text-xs leading-5 text-slate-500">
                        Bedömningen körs som ett separat steg efter analysen. Den kontrollerar om samma mönster hittats i tillräckligt många oberoende test — från olika tidsperioder eller symboler — innan det räknas som tillförlitligt.
                      </p>
                    </div>
                  ) : (
                    <>
                      <div className={`mt-4 flex items-center gap-3 rounded-2xl border px-4 py-3 ${policyBgClass(policyEvaluation.status)}`}>
                        <span className={`h-3 w-3 shrink-0 rounded-full ${policyDotClass(policyEvaluation.status)}`} />
                        <div>
                          <p className={`text-sm font-semibold ${policyTextClass(policyEvaluation.status)}`}>
                            {policyLabelSwedish(policyEvaluation.status)}
                          </p>
                          <p className="mt-0.5 text-xs text-slate-400">
                            {policyExplanation(policyEvaluation.status)}
                          </p>
                        </div>
                      </div>
                      {policyMetrics && (
                        <div className="mt-3 grid gap-3 sm:grid-cols-3">
                          {[
                            { label: "Samma symbol (replikationer)", value: policyMetrics.same_symbol_replications ?? 0 },
                            { label: "Andra symboler (bekräftelser)", value: policyMetrics.cross_symbol_confirmations ?? 0 },
                            { label: "Godkända features", value: policyMetrics.supported_feature_count ?? 0 },
                          ].map((m) => (
                            <div key={m.label} className="rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-3">
                              <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-500">{m.label}</p>
                              <p className="mt-2 text-xl font-semibold text-white">{m.value}</p>
                            </div>
                          ))}
                        </div>
                      )}
                      {policyReasons.length > 0 ? (
                        <div className="mt-3 space-y-2">
                          {policyReasons.map((reason) => (
                            <div key={reason.code} className="rounded-xl border border-white/[0.05] bg-white/[0.02] px-3 py-2">
                              <p className="text-xs leading-5 text-slate-300">{reason.message}</p>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
