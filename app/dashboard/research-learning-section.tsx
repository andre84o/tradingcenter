"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { useT } from "@/app/i18n/useT";

type SourceMode = "upload" | "url";

type ValidationCheck = {
  passed?: boolean;
  actual?: number | string;
  actual_pct?: number | string;
  required?: number | string;
  maximum_pct?: number | string;
};

type ResearchCandidate = {
  id: string;
  status: string;
  strategy_type?: string;
  created_at?: string;
  genome?: {
    rule_spec?: {
      direction?: string;
    };
  };
  validation_summary?: {
    rejection_reason?: string;
    feature_gap?: {
      reason?: string;
      required_features?: string[];
      concept_evidence?: Array<{
        name?: string;
        description?: string;
        confidence?: number;
      }>;
      next_action?: string;
      resume_policy?: string;
      resolutions?: Array<{
        feature_key?: string;
        status?: string;
        kind?: string;
        reason?: string;
      }>;
    };
    feature_builder?: {
      status?: string;
      registry_version?: string;
      required_features_remaining?: string[];
      unresolved_rule_count?: number;
      resolved_adapter_count?: number;
      automatic_revalidation?: boolean;
      resolutions?: Array<{
        feature_key?: string;
        status?: string;
        kind?: string;
        reason?: string;
      }>;
    };
    challenger_eligibility?: {
      eligible?: boolean;
      reason?: string;
      checks?: Record<string, ValidationCheck>;
    };
  };
};

type ResearchJob = {
  id: string;
  source_id: string;
  status: string;
  stage: string;
  progress_pct: number;
  progress_detail?: {
    phase?: string;
    symbol?: string;
    symbol_index?: number;
    symbol_total?: number;
    window_index?: number;
    window_total?: number;
    window_status?: string;
    engine_phase?: string;
    engine_percent?: number;
    candidate_id?: string;
    candidate_index?: number;
    candidate_total?: number;
    candidate_status?: string;
    resumed_from_checkpoint?: boolean;
    checkpoint_count?: number;
  };
  error?: string | null;
  source_type?: string;
  source_url?: string | null;
  original_filename?: string | null;
  title?: string | null;
  size_bytes?: number | null;
  duration_seconds?: number | null;
  source_deleted_at?: string | null;
  created_at?: string;
  candidates?: ResearchCandidate[];
};

const stageIndex: Record<string, number> = {
  ingest: 0,
  transcribe: 1,
  detect_scenes: 2,
  analyze_visuals: 3,
  extract_rules: 4,
  backtest: 5,
  backtest_candidates: 5,
  validate: 6,
  candidate_validation: 6,
};

function jobLabel(job: ResearchJob) {
  return (
    job.title ||
    job.original_filename ||
    job.source_url ||
    "Research source"
  );
}

export function ResearchLearningSection({
  apiUrl,
  active = true,
}: {
  apiUrl: string;
  active?: boolean;
}) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);
  const [mode, setMode] = useState<SourceMode>("upload");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [sourceNotes, setSourceNotes] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [jobs, setJobs] = useState<ResearchJob[]>([]);
  const [activeJob, setActiveJob] = useState<ResearchJob | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const sourceReady = useMemo(
    () =>
      mode === "upload"
        ? Boolean(selectedFile) || sourceNotes.trim().length > 0
        : sourceUrl.trim().length > 0,
    [mode, selectedFile, sourceNotes, sourceUrl],
  );

  async function accessToken() {
    const {
      data: { session },
    } = await supabase.auth.getSession();
    if (!session?.access_token) {
      throw new Error("Authentication session is missing");
    }
    return session.access_token;
  }

  async function loadJobs() {
    if (!apiUrl) {
      setEnabled(false);
      return;
    }
    const token = await accessToken();
    const response = await fetch(
      `${apiUrl}/v1/research/jobs?limit=8`,
      {
        headers: {
          Authorization: `Bearer ${token}`,
        },
        cache: "no-store",
      },
    );
    if (!response.ok) {
      throw new Error("Could not load research jobs");
    }
    const payload = (await response.json()) as {
      enabled: boolean;
      jobs: ResearchJob[];
    };
    setEnabled(payload.enabled);
    setJobs(payload.jobs ?? []);
    setActiveJob((current) => {
      if (current) {
        return payload.jobs.find((job) => job.id === current.id) ?? current;
      }
      return payload.jobs[0] ?? null;
    });
  }

  async function refreshJob(jobId: string) {
    const token = await accessToken();
    const response = await fetch(
      `${apiUrl}/v1/research/jobs/${jobId}`,
      {
        headers: {
          Authorization: `Bearer ${token}`,
        },
        cache: "no-store",
      },
    );
    if (!response.ok) {
      return;
    }
    const job = (await response.json()) as ResearchJob;
    setActiveJob(job);
    setJobs((current) => [
      job,
      ...current.filter((item) => item.id !== job.id),
    ].slice(0, 8));
  }

  useEffect(() => {
    loadJobs().catch((reason) => {
      setEnabled(false);
      setError(reason instanceof Error ? reason.message : "Research jobs unavailable");
    });
  }, [apiUrl]);

  useEffect(() => {
    if (!active || !activeJob) {
      return;
    }
    const processing =
      [
        "queued",
        "downloading",
        "transcribing",
        "detecting_scenes",
        "analyzing_visuals",
        "extracting_rules",
        "backtesting",
        "validating",
      ].includes(activeJob.status) ||
      (
        activeJob.status === "ready_for_analysis" &&
        [
          "transcribe",
          "detect_scenes",
          "analyze_visuals",
          "extract_rules",
          "backtest_candidates",
        ].includes(activeJob.stage)
      );
    if (!processing) {
      return;
    }
    const timer = window.setInterval(() => {
      refreshJob(activeJob.id).catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [active, activeJob?.id, activeJob?.status, apiUrl]);

  async function submitSource() {
    if (!sourceReady || busy) return;
    if (!apiUrl) {
      setError("Trading API URL is not configured");
      return;
    }

    setBusy(true);
    setError("");
    try {
      const token = await accessToken();
      let response: Response;

      if (mode === "upload") {
        const body = new FormData();
        if (selectedFile) {
          body.append("file", selectedFile);
        }
        if (sourceNotes.trim()) {
          body.append("notes", sourceNotes.trim());
        }
        response = await fetch(
          `${apiUrl}/v1/research/sources/upload`,
          {
            method: "POST",
            headers: {
              Authorization: `Bearer ${token}`,
            },
            body,
          },
        );
      } else {
        response = await fetch(
          `${apiUrl}/v1/research/sources/url`,
          {
            method: "POST",
            headers: {
              Authorization: `Bearer ${token}`,
              "Content-Type": "application/json",
            },
            body: JSON.stringify({
              url: sourceUrl.trim(),
            }),
          },
        );
      }

      const payload = await response.json();
      if (!response.ok) {
        throw new Error(
          payload?.detail || "Unable to queue research source",
        );
      }

      const job = {
        ...payload.job,
        source_type: payload.source?.source_type ?? payload.job?.source_type,
        original_filename:
          payload.source?.original_filename ?? payload.job?.original_filename,
        title: payload.source?.title ?? payload.job?.title,
        size_bytes: payload.source?.size_bytes ?? payload.job?.size_bytes,
        duration_seconds:
          payload.source?.duration_seconds ?? payload.job?.duration_seconds,
      } as ResearchJob;
      setEnabled(true);
      setActiveJob(job);
      setJobs((current) => [
        job,
        ...current.filter((item) => item.id !== job.id),
      ].slice(0, 8));
      setSelectedFile(null);
      setSourceNotes("");
      setSourceUrl("");
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Research ingestion failed",
      );
    } finally {
      setBusy(false);
    }
  }

  const normalizedStage =
    activeJob?.stage === "backtest"
      ? "backtest_candidates"
      : activeJob?.stage === "candidate_validation"
        ? "validate"
        : activeJob?.stage;

  const pipelineStages =
    activeJob?.source_type === "image"
      ? ["ingest", "analyze_visuals", "extract_rules", "backtest_candidates", "validate"]
      : activeJob?.source_type === "text"
        ? ["ingest", "extract_rules", "backtest_candidates", "validate"]
        : ["ingest", "transcribe", "detect_scenes", "analyze_visuals", "extract_rules", "backtest_candidates", "validate"];

  const pipelineSteps =
    activeJob?.source_type === "image"
      ? t.learningSource.pipelineStepsImage
      : activeJob?.source_type === "text"
        ? t.learningSource.pipelineStepsText
        : t.learningSource.pipelineSteps;

  const currentStage = activeJob && normalizedStage
    ? pipelineStages.indexOf(normalizedStage)
    : -1;

  return (
    <section className="mt-1">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4 px-1">
        <div>
          <p className="eyebrow">{t.learningSource.eyebrow}</p>
          <h2 className="mt-1 text-2xl font-semibold tracking-tight text-white">
            {t.learningSource.title}
          </h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-300">
            {t.learningSource.description}
          </p>
        </div>
        <span className="status-pill border-violet-300/20 bg-violet-400/10 text-violet-200">
          {t.learningSource.researchOnly}
        </span>
      </div>

      <div className="grid gap-6 xl:grid-cols-[1.05fr_0.95fr]">
        <div className="glass-panel p-5 sm:p-6">
          <div className="flex rounded-2xl border border-white/[0.08] bg-black/15 p-1">
            <button
              type="button"
              onClick={() => setMode("upload")}
              className={
                "flex-1 rounded-xl px-4 py-2.5 text-sm font-medium transition " +
                (mode === "upload"
                  ? "bg-white/[0.09] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.09)]"
                  : "text-slate-300 hover:text-slate-200")
              }
            >
              {t.learningSource.uploadTab}
            </button>
            <button
              type="button"
              onClick={() => setMode("url")}
              className={
                "flex-1 rounded-xl px-4 py-2.5 text-sm font-medium transition " +
                (mode === "url"
                  ? "bg-white/[0.09] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.09)]"
                  : "text-slate-300 hover:text-slate-200")
              }
            >
              {t.learningSource.urlTab}
            </button>
          </div>

          <div className="mt-5">
            {mode === "upload" ? (
              <div className="space-y-4">
                <label className="group flex min-h-48 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-cyan-200/20 bg-cyan-300/[0.025] px-6 py-8 text-center transition hover:border-cyan-200/35 hover:bg-cyan-300/[0.045]">
                  <input
                    type="file"
                    accept="video/mp4,video/quicktime,video/webm,video/x-matroska,video/x-m4v,image/jpeg,image/png,image/webp"
                    className="sr-only"
                    onChange={(event) =>
                      setSelectedFile(event.target.files?.[0] ?? null)
                    }
                  />
                  <span className="flex h-11 w-11 items-center justify-center rounded-2xl border border-cyan-200/15 bg-cyan-300/[0.08] text-cyan-200">
                    <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none">
                      <path
                        d="M12 16V5m0 0L8.5 8.5M12 5l3.5 3.5M5 15.5v2A1.5 1.5 0 0 0 6.5 19h11a1.5 1.5 0 0 0 1.5-1.5v-2"
                        stroke="currentColor"
                        strokeWidth="1.6"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </span>
                  <p className="mt-4 text-sm font-medium text-white">
                    {selectedFile?.name || t.learningSource.dropzoneLabel}
                  </p>
                  <p className="mt-1 text-xs leading-5 text-slate-300">
                    {t.learningSource.dropzoneHint}
                  </p>
                </label>

                <div className="rounded-2xl border border-white/[0.08] bg-black/15 p-5">
                  <label
                    htmlFor="research-source-notes"
                    className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300"
                  >
                    {t.learningSource.notesLabel}
                  </label>
                  <textarea
                    id="research-source-notes"
                    value={sourceNotes}
                    onChange={(event) => setSourceNotes(event.target.value)}
                    maxLength={12000}
                    rows={6}
                    placeholder={t.learningSource.notesPlaceholder}
                    className="mt-3 w-full resize-y rounded-xl border border-white/[0.09] bg-black/15 px-4 py-3 text-sm text-white outline-none transition shadow-[inset_0_2px_8px_rgba(0,0,0,0.35)] placeholder:italic placeholder:text-slate-400/60 focus:border-cyan-300/30 focus:ring-2 focus:ring-cyan-300/10"
                  />
                  <div className="mt-3 flex items-start justify-between gap-4 text-xs leading-5 text-slate-300">
                    <p>{t.learningSource.notesHint}</p>
                    <span className="shrink-0">{sourceNotes.length.toLocaleString()}/12,000</span>
                  </div>
                </div>
              </div>
            ) : (
              <div className="rounded-2xl border border-white/[0.08] bg-black/15 p-5">
                <label
                  htmlFor="research-video-url"
                  className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300"
                >
                  {t.learningSource.urlLabel}
                </label>
                <input
                  id="research-video-url"
                  type="url"
                  value={sourceUrl}
                  onChange={(event) => setSourceUrl(event.target.value)}
                  placeholder="Klistra in YouTube-länk…"
                  className="mt-3 w-full rounded-xl border border-white/[0.09] bg-black/15 px-4 py-3 text-sm text-white outline-none transition shadow-[inset_0_2px_8px_rgba(0,0,0,0.35)] placeholder:italic placeholder:text-slate-400/60 focus:border-cyan-300/30 focus:ring-2 focus:ring-cyan-300/10"
                />
                <p className="mt-3 text-xs leading-5 text-slate-300">
                  {t.learningSource.urlHint}
                </p>
              </div>
            )}
          </div>

          <div className="mt-5 grid gap-3 sm:grid-cols-3">
            <div className="metric-card">
              <p className="metric-label">{t.learningSource.sourceRetentionLabel}</p>
              <p className="mt-2 text-sm font-medium text-white">
                {t.learningSource.sourceRetentionValue}
              </p>
            </div>
            <div className="metric-card">
              <p className="metric-label">{t.learningSource.failedJobsLabel}</p>
              <p className="mt-2 text-sm font-medium text-white">
                {t.learningSource.failedJobsValue}
              </p>
            </div>
            <div className="metric-card">
              <p className="metric-label">{t.learningSource.knowledgeLabel}</p>
              <p className="mt-2 text-sm font-medium text-cyan-100">
                {t.learningSource.knowledgeValue}
              </p>
            </div>
          </div>

          {error && (
            <div className="mt-4 rounded-xl border border-rose-300/15 bg-rose-300/[0.05] px-4 py-3 text-sm text-rose-100">
              {error}
            </div>
          )}

          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-3.5">
            <div className="flex items-center gap-2.5">
              <span
                className={
                  "status-dot " +
                  (sourceReady ? "bg-cyan-300" : "bg-slate-600")
                }
              />
              <div>
                <p className="text-sm font-medium text-white">
                  {enabled === false
                    ? t.learningSource.backendDisabled
                    : sourceReady
                      ? t.learningSource.sourceReady
                      : t.learningSource.addSource}
                </p>
                <p className="text-xs text-slate-300">
                  {t.learningSource.uploadsNote}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={submitSource}
              disabled={!sourceReady || busy || enabled === false}
              className={
                "rounded-xl border px-4 py-2.5 text-sm font-medium transition " +
                (!sourceReady || busy || enabled === false
                  ? "cursor-not-allowed border-white/[0.08] bg-white/[0.04] text-slate-300"
                  : "border-cyan-300/20 bg-cyan-300/[0.10] text-cyan-100 hover:bg-cyan-300/[0.15]")
              }
            >
              {busy ? t.learningSource.queuing : t.learningSource.startResearch}
            </button>
          </div>

          {jobs.length > 0 && (
            <div className="mt-5">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                {t.learningSource.recentSources}
              </p>
              <div className="space-y-2">
                {jobs.slice(0, 5).map((job) => (
                  <button
                    type="button"
                    key={job.id}
                    onClick={() => {
                      setActiveJob(job);
                      refreshJob(job.id).catch(() => undefined);
                    }}
                    className="environment-row w-full text-left"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium text-white">
                        {jobLabel(job)}
                      </p>
                      <p className="mt-0.5 text-xs text-slate-300">
                        {job.source_type} · {job.status}
                        {job.created_at && (
                          <span suppressHydrationWarning>
                            {" · "}
                            {new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeStyle: "short" }).format(new Date(job.created_at))}
                          </span>
                        )}
                      </p>
                    </div>
                    <span className="text-xs font-medium text-cyan-200">
                      {job.progress_pct ?? 0}%
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="glass-panel p-5 sm:p-6">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="eyebrow">{t.learningSource.pipelineEyebrow}</p>
              <h3 className="mt-1 text-lg font-semibold tracking-tight text-white">
                {t.learningSource.pipelineTitle}
              </h3>
              {activeJob && (
                <p className="mt-2 text-xs text-slate-300">
                  {jobLabel(activeJob)} · {activeJob.status}
                </p>
              )}
            </div>
            <span className="module-code">RL</span>
          </div>

          <div className="mt-4 flex flex-wrap gap-2">
            {pipelineSteps.map((step, index) => {
              const done =
                activeJob?.status === "completed" ||
                Boolean(activeJob && index < currentStage);
              const next =
                activeJob?.status === "ready_for_analysis" &&
                index === currentStage;
              const active =
                Boolean(activeJob) &&
                activeJob?.status !== "ready_for_analysis" &&
                index === currentStage &&
                !["completed", "failed"].includes(activeJob?.status ?? "");

              const dotClass = done
                ? "bg-emerald-400 shadow-[0_0_6px_2px_rgba(52,211,153,0.45)]"
                : active
                  ? "bg-cyan-400 shadow-[0_0_6px_2px_rgba(34,211,238,0.45)]"
                  : next
                    ? "bg-[#FFE46B] shadow-[0_0_6px_2px_rgba(255,228,107,0.4)]"
                    : "bg-slate-600";

              return (
                <div
                  key={step}
                  title={step}
                  className="flex items-center gap-1.5 rounded-lg border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5"
                >
                  <span className="text-[11px] font-semibold text-slate-300">{index + 1}</span>
                  <span className="text-[11px] font-light text-slate-300">{step}</span>
                  <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotClass}`} />
                </div>
              );
            })}
          </div>

          {activeJob && (
            <div className="mt-4 rounded-xl border border-white/[0.07] bg-white/[0.025] p-4">
              <div className="flex items-center justify-between gap-4">
                <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                  {t.learningSource.validationProgress}
                </p>
                <span className="text-sm font-semibold tabular-nums text-cyan-100">
                  {activeJob.progress_pct ?? 0}%
                </span>
              </div>
              <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                <div
                  className="h-full rounded-full bg-cyan-300/80 transition-[width] duration-500"
                  style={{
                    width: `${Math.max(
                      0,
                      Math.min(100, activeJob.progress_pct ?? 0),
                    )}%`,
                  }}
                />
              </div>

              {activeJob.progress_detail?.phase && (
                <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-300">
                  <span className="font-medium text-white">
                    {activeJob.progress_detail.phase === "historical_preflight"
                      ? t.learningSource.validationPreflight
                      : activeJob.progress_detail.phase === "historical_preflight_complete"
                        ? t.learningSource.validationPreflightComplete
                        : activeJob.progress_detail.phase === "walk_forward"
                          ? t.learningSource.validationWalkForward
                          : activeJob.progress_detail.phase === "challenger_eligibility"
                            ? t.learningSource.validationEligibility
                            : activeJob.progress_detail.phase === "candidate_complete"
                              ? t.learningSource.validationCandidateComplete
                              : activeJob.progress_detail.phase === "complete"
                                ? t.learningSource.done
                                : activeJob.progress_detail.phase}
                  </span>
                  {activeJob.progress_detail.symbol && (
                    <span>
                      {t.learningSource.validationSymbol}:{" "}
                      <span className="font-medium text-slate-100">
                        {activeJob.progress_detail.symbol}
                      </span>
                    </span>
                  )}
                  {activeJob.progress_detail.window_index != null &&
                    activeJob.progress_detail.window_total != null && (
                      <span>
                        {t.learningSource.validationWindow}:{" "}
                        <span className="font-medium tabular-nums text-slate-100">
                          {activeJob.progress_detail.window_index} /{" "}
                          {activeJob.progress_detail.window_total}
                        </span>
                      </span>
                    )}
                  {activeJob.progress_detail.candidate_index != null &&
                    activeJob.progress_detail.candidate_total != null && (
                      <span>
                        {t.learningSource.validationCandidate}:{" "}
                        <span className="font-medium tabular-nums text-slate-100">
                          {activeJob.progress_detail.candidate_index} /{" "}
                          {activeJob.progress_detail.candidate_total}
                        </span>
                      </span>
                    )}
                  {activeJob.progress_detail.resumed_from_checkpoint && (
                    <span className="font-medium text-emerald-200">
                      {t.learningSource.validationResumed}
                      {activeJob.progress_detail.checkpoint_count != null && (
                        <span className="ml-1 tabular-nums">
                          ({activeJob.progress_detail.checkpoint_count})
                        </span>
                      )}
                    </span>
                  )}
                  {activeJob.progress_detail.engine_phase && (
                    <span>
                      {activeJob.progress_detail.engine_phase === "quant_precompute"
                        ? t.learningSource.validationQuant
                        : activeJob.progress_detail.engine_phase === "strategy_replay"
                          ? t.learningSource.validationReplay
                          : activeJob.progress_detail.engine_phase}
                      {activeJob.progress_detail.engine_percent != null && (
                        <span className="ml-1 font-medium tabular-nums text-slate-100">
                          {Math.round(activeJob.progress_detail.engine_percent)}%
                        </span>
                      )}
                    </span>
                  )}
                </div>
              )}
            </div>
          )}

          {activeJob?.error && (
            <div className="mt-4 rounded-xl border border-rose-300/15 bg-rose-300/[0.05] p-4 text-sm text-rose-100">
              {activeJob.error}
            </div>
          )}

          {(activeJob?.candidates?.length ?? 0) > 0 && (
            <div className="mt-5">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                {t.learningSource.strategyCandidates}
              </p>
              <div className="rounded-xl border border-white/[0.07] bg-white/[0.02] px-3 py-1">
                {activeJob?.candidates?.map((candidate) => {
                  const summary = candidate.validation_summary;
                  const eligibility = summary?.challenger_eligibility;
                  const failedChecks = Object.entries(
                    eligibility?.checks ?? {},
                  ).filter(([, check]) => check?.passed === false);
                  const featureGap = summary?.feature_gap;
                  const featureBuilder = summary?.feature_builder;
                  const featureResolutions =
                    featureGap?.resolutions ??
                    featureBuilder?.resolutions ??
                    [];
                  const requiredFeatures =
                    featureGap?.required_features ?? [];
                  const reason =
                    candidate.status === "needs_feature"
                      ? t.learningSource.needsFeatureLabel
                      : summary?.rejection_reason ||
                        eligibility?.reason ||
                        (candidate.status === "validated"
                          ? "all_challenger_gates_passed"
                          : "Awaiting validation");
                  const direction =
                    candidate.genome?.rule_spec?.direction ?? "unknown";

                  const statusDot =
                    candidate.status === "validated"
                      ? "bg-emerald-400 shadow-[0_0_6px_2px_rgba(52,211,153,0.45)]"
                      : candidate.status === "rejected"
                        ? "bg-rose-400 shadow-[0_0_6px_2px_rgba(251,113,133,0.4)]"
                        : "bg-[#FFE46B] shadow-[0_0_6px_2px_rgba(255,228,107,0.4)]";

                  return (
                    <div
                      key={candidate.id}
                      className="flex items-start gap-3 border-b border-white/[0.05] py-2.5 last:border-0"
                    >
                      <span className={`mt-1 h-1.5 w-1.5 shrink-0 rounded-full ${statusDot}`} />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                          <p className="text-xs font-medium text-white">
                            {candidate.strategy_type || "Research strategy"}
                            <span className="ml-1.5 font-light text-slate-300">{direction.toUpperCase()}</span>
                          </p>
                          {candidate.created_at && (
                            <span className="text-[10px] text-slate-300" suppressHydrationWarning>
                              {new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeStyle: "short" }).format(new Date(candidate.created_at))}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-[11px] text-slate-300">
                          {reason}
                        </p>
                        {candidate.status === "needs_feature" && (
                          <div className="mt-2 rounded-lg border border-amber-300/15 bg-amber-300/[0.05] p-2.5">
                            <p className="text-[11px] leading-5 text-amber-100">
                              {t.learningSource.needsFeatureBody}
                            </p>
                            {requiredFeatures.length > 0 && (
                              <div className="mt-2 flex flex-wrap gap-1.5">
                                {requiredFeatures.map((feature) => (
                                  <span
                                    key={feature}
                                    className="rounded border border-amber-300/15 bg-amber-300/[0.07] px-1.5 py-0.5 text-[10px] font-medium text-amber-100"
                                  >
                                    {feature}
                                  </span>
                                ))}
                              </div>
                            )}
                            {(featureGap?.concept_evidence?.length ?? 0) > 0 && (
                              <div className="mt-2 space-y-1.5">
                                {featureGap?.concept_evidence?.map((item) => (
                                  <p
                                    key={item.name || item.description}
                                    className="text-[10px] leading-4 text-slate-300"
                                  >
                                    <span className="font-medium text-slate-200">
                                      {item.name || t.learningSource.featureConcept}:
                                    </span>{" "}
                                    {item.description}
                                  </p>
                                ))}
                              </div>
                            )}
                            {featureBuilder?.status && (
                              <div className="mt-2 rounded-md border border-white/[0.06] bg-black/10 px-2 py-1.5">
                                <p className="text-[10px] text-slate-300">
                                  <span className="font-medium text-slate-100">
                                    {t.learningSource.featureBuilder}:
                                  </span>{" "}
                                  {featureBuilder.status}
                                </p>
                                {featureBuilder.resolved_adapter_count != null && (
                                  <p className="mt-0.5 text-[10px] text-slate-400">
                                    {t.learningSource.featureAdapters}:{" "}
                                    {featureBuilder.resolved_adapter_count}
                                  </p>
                                )}
                              </div>
                            )}
                            {featureResolutions.length > 0 && (
                              <div className="mt-2 space-y-1">
                                {featureResolutions.map((resolution, index) => (
                                  <div
                                    key={`${resolution.feature_key ?? "feature"}-${index}`}
                                    className="flex flex-wrap items-center gap-1.5 text-[10px]"
                                  >
                                    <span className="font-medium text-slate-200">
                                      {resolution.feature_key ?? t.learningSource.featureConcept}
                                    </span>
                                    <span className="rounded border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 text-slate-300">
                                      {resolution.status ?? "pending"}
                                    </span>
                                    {resolution.kind && (
                                      <span className="text-slate-500">
                                        {resolution.kind}
                                      </span>
                                    )}
                                  </div>
                                ))}
                              </div>
                            )}
                            <p className="mt-2 text-[10px] text-slate-400">
                              {t.learningSource.featureNextAction}:{" "}
                              {featureGap?.next_action ??
                                "run_feature_builder"}
                            </p>
                          </div>
                        )}
                        {failedChecks.length > 0 && (
                          <div className="mt-1.5 flex flex-wrap gap-1.5">
                            {failedChecks.map(([name, check]) => {
                              const actual = check.actual_pct ?? check.actual ?? "n/a";
                              const target = check.required ?? check.maximum_pct ?? "n/a";
                              return (
                                <span
                                  key={name}
                                  className="rounded border border-rose-300/10 bg-rose-300/[0.05] px-1.5 py-0.5 text-[10px] text-rose-200"
                                >
                                  {name}: {String(actual)}/{String(target)}
                                </span>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div className="mt-5 rounded-2xl border border-emerald-300/10 bg-emerald-300/[0.035] p-4">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-emerald-200">
              {t.learningSource.safetyGateTitle}
            </p>
            <p className="mt-2 text-sm leading-6 text-slate-300">
              {t.learningSource.safetyGateBody}
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
