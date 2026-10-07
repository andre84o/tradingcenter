"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";
import { Tile } from "@/app/dashboard/sage-ui";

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

  async function loadJobs() {
    if (!apiUrl) {
      setEnabled(false);
      return;
    }
    const token = await requireAccessToken(supabase);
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
    const token = await requireAccessToken(supabase);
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
    setJobs((current) =>
      current.map((item) => item.id === job.id ? job : item)
    );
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
      const token = await requireAccessToken(supabase);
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

      <div className="mb-5 flex flex-wrap items-center gap-2 px-1">
        <span className="inline-flex items-center rounded-full bg-[#e2f1ea] px-2.5 py-0.5 text-xs font-medium text-[#059669]">
          {t.learningSource.researchOnly}
        </span>
        <div className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-white px-3 py-1.5">
          <span className="h-1.5 w-1.5 rounded-full bg-slate-400" />
          <span className="text-xs font-medium text-slate-600">{t.learningSource.sourceRetentionValue}</span>
        </div>
        <div className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-white px-3 py-1.5">
          <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
          <span className="text-xs font-medium text-[#9a6a00]">{t.learningSource.failedJobsValue}</span>
        </div>
        <div className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-white px-3 py-1.5">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
          <span className="text-xs font-medium text-[#059669]">{t.learningSource.knowledgeValue}</span>
        </div>
      </div>

      <div className="grid gap-6 xl:grid-cols-[1.05fr_0.95fr]">
        <Tile>
          <div className="flex rounded-2xl border border-slate-200 bg-slate-50 p-1">
            <button
              type="button"
              onClick={() => setMode("upload")}
              className={
                "flex-1 rounded-xl px-4 py-2.5 text-xs font-medium transition sm:text-sm " +
                (mode === "upload"
                  ? "bg-[#e2f1ea] text-[#059669]"
                  : "text-slate-600 hover:bg-slate-50")
              }
            >
              {t.learningSource.uploadTab}
            </button>
            <button
              type="button"
              onClick={() => setMode("url")}
              className={
                "flex-1 rounded-xl px-4 py-2.5 text-xs font-medium transition sm:text-sm " +
                (mode === "url"
                  ? "bg-[#e2f1ea] text-[#059669]"
                  : "text-slate-600 hover:bg-slate-50")
              }
            >
              {t.learningSource.urlTab}
            </button>
          </div>

          <div className="mt-5">
            {mode === "upload" ? (
              <div className="space-y-4">
                <label className="group flex min-h-48 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-slate-50 px-6 py-8 text-center transition hover:border-emerald-400 hover:bg-[#e2f1ea]">
                  <input
                    type="file"
                    accept="video/mp4,video/quicktime,video/webm,video/x-matroska,video/x-m4v,image/jpeg,image/png,image/webp"
                    className="sr-only"
                    onChange={(event) =>
                      setSelectedFile(event.target.files?.[0] ?? null)
                    }
                  />
                  <span className="flex h-11 w-11 items-center justify-center rounded-2xl border border-emerald-200 bg-[#e2f1ea] text-[#059669]">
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
                  <p className="mt-4 text-xs font-medium text-slate-800 sm:text-sm">
                    {selectedFile?.name || t.learningSource.dropzoneLabel}
                  </p>
                  <p className="mt-1 text-xs leading-5 text-slate-600">
                    {t.learningSource.dropzoneHint}
                  </p>
                </label>

                <div className="rounded-2xl border border-slate-200 bg-white p-5">
                  <label
                    htmlFor="research-source-notes"
                    className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-500"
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
                    className="mt-3 w-full resize-y rounded-xl border border-slate-300 bg-white px-4 py-3 text-sm text-slate-800 outline-none transition placeholder:italic placeholder:text-slate-400 focus:border-emerald-400 focus:ring-2 focus:ring-emerald-500/15"
                  />
                  <div className="mt-3 flex items-start justify-between gap-4 text-xs leading-5 text-slate-600">
                    <p>{t.learningSource.notesHint}</p>
                    <span className="shrink-0 tabular-nums">{sourceNotes.length.toLocaleString()}/12,000</span>
                  </div>
                </div>
              </div>
            ) : (
              <div className="rounded-2xl border border-slate-200 bg-white p-5">
                <label
                  htmlFor="research-video-url"
                  className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-500"
                >
                  {t.learningSource.urlLabel}
                </label>
                <input
                  id="research-video-url"
                  type="url"
                  value={sourceUrl}
                  onChange={(event) => setSourceUrl(event.target.value)}
                  placeholder="Klistra in YouTube-länk…"
                  className="mt-3 w-full rounded-xl border border-slate-300 bg-white px-4 py-3 text-sm text-slate-800 outline-none transition placeholder:italic placeholder:text-slate-400 focus:border-emerald-400 focus:ring-2 focus:ring-emerald-500/15"
                />
                <p className="mt-3 text-xs leading-5 text-slate-600">
                  {t.learningSource.urlHint}
                </p>
              </div>
            )}
          </div>

          {error && (
            <div className="mt-4 rounded-xl border border-[#e4c3c3] bg-[#f6e8e8] px-4 py-3 text-xs text-[#c2585a] sm:text-sm">
              {error}
            </div>
          )}

          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3.5">
            <div className="flex items-center gap-2.5">
              <span
                className={
                  "inline-block h-2 w-2 rounded-full " +
                  (sourceReady ? "bg-emerald-500" : "bg-slate-300")
                }
              />
              <div>
                <p className="text-xs font-medium text-slate-800 sm:text-sm">
                  {enabled === false
                    ? t.learningSource.backendDisabled
                    : sourceReady
                      ? t.learningSource.sourceReady
                      : t.learningSource.addSource}
                </p>
                <p className="text-xs text-slate-600">
                  {t.learningSource.uploadsNote}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={submitSource}
              disabled={!sourceReady || busy || enabled === false}
              className={
                "rounded-xl border px-4 py-2.5 text-xs font-medium transition sm:text-sm " +
                (!sourceReady || busy || enabled === false
                  ? "cursor-not-allowed border-slate-200 bg-slate-100 text-slate-500"
                  : "border-emerald-200 bg-[#e2f1ea] text-[#059669] hover:bg-[#d6ebe0]")
              }
            >
              {busy ? t.learningSource.queuing : t.learningSource.startResearch}
            </button>
          </div>

          {jobs.length > 0 && (
            <div className="mt-5">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">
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
                    className={
                      "flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition " +
                      (activeJob?.id === job.id
                        ? "border-emerald-200 bg-[#e2f1ea]"
                        : "border-slate-200 bg-white hover:bg-slate-50")
                    }
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-medium text-slate-800 sm:text-sm">
                        {jobLabel(job)}
                      </p>
                      <p className="mt-0.5 text-xs text-slate-600">
                        {job.source_type} · {job.status}
                        {job.created_at && (
                          <span suppressHydrationWarning>
                            {" · "}
                            {new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeStyle: "short" }).format(new Date(job.created_at))}
                          </span>
                        )}
                      </p>
                    </div>
                    <span className="text-xs font-medium tabular-nums text-[#059669]">
                      {job.progress_pct ?? 0}%
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </Tile>

        <Tile>
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{t.learningSource.pipelineEyebrow}</p>
            <h3 className="mt-1 text-sm font-semibold tracking-tight text-slate-800 sm:text-lg">
              {t.learningSource.pipelineTitle}
            </h3>
            {activeJob && (
              <p className="mt-2 text-xs text-slate-600">
                {jobLabel(activeJob)} · {activeJob.status}
              </p>
            )}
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
                ? "bg-emerald-500"
                : active
                  ? "bg-[#059669]"
                  : next
                    ? "bg-amber-500"
                    : "bg-slate-300";

              return (
                <div
                  key={step}
                  title={step}
                  className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
                >
                  <span className="text-xs font-semibold tabular-nums text-slate-500">{index + 1}</span>
                  <span className="text-xs font-light text-slate-600">{step}</span>
                  <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotClass}`} />
                </div>
              );
            })}
          </div>

          {activeJob && (
            <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex items-center justify-between gap-4">
                <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">
                  {t.learningSource.validationProgress}
                </p>
                <span className="text-xs font-semibold tabular-nums text-[#059669] sm:text-sm">
                  {activeJob.progress_pct ?? 0}%
                </span>
              </div>
              <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[#e9f1ea]">
                <div
                  className="h-full rounded-full bg-[#059669] transition-[width] duration-500"
                  style={{
                    width: `${Math.max(
                      0,
                      Math.min(100, activeJob.progress_pct ?? 0),
                    )}%`,
                  }}
                />
              </div>

              {activeJob.progress_detail?.phase && (
                <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
                  <span className="font-medium text-slate-800">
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
                      <span className="font-medium text-slate-700">
                        {activeJob.progress_detail.symbol}
                      </span>
                    </span>
                  )}
                  {activeJob.progress_detail.window_index != null &&
                    activeJob.progress_detail.window_total != null && (
                      <span>
                        {t.learningSource.validationWindow}:{" "}
                        <span className="font-medium tabular-nums text-slate-700">
                          {activeJob.progress_detail.window_index} /{" "}
                          {activeJob.progress_detail.window_total}
                        </span>
                      </span>
                    )}
                  {activeJob.progress_detail.candidate_index != null &&
                    activeJob.progress_detail.candidate_total != null && (
                      <span>
                        {t.learningSource.validationCandidate}:{" "}
                        <span className="font-medium tabular-nums text-slate-700">
                          {activeJob.progress_detail.candidate_index} /{" "}
                          {activeJob.progress_detail.candidate_total}
                        </span>
                      </span>
                    )}
                  {activeJob.progress_detail.resumed_from_checkpoint && (
                    <span className="font-medium text-[#059669]">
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
                        <span className="ml-1 font-medium tabular-nums text-slate-700">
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
            <div className="mt-4 rounded-xl border border-[#e4c3c3] bg-[#f6e8e8] p-4 text-xs text-[#c2585a] sm:text-sm">
              {activeJob.error}
            </div>
          )}

          {(activeJob?.candidates?.length ?? 0) > 0 && (
            <div className="mt-5">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">
                {t.learningSource.strategyCandidates}
              </p>
              <div className="rounded-xl border border-slate-200 bg-white px-3 py-1">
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
                      ? "bg-emerald-500"
                      : candidate.status === "rejected"
                        ? "bg-[#c2585a]"
                        : "bg-amber-500";

                  return (
                    <div
                      key={candidate.id}
                      className="flex items-start gap-3 border-b border-slate-200 py-2.5 last:border-0"
                    >
                      <span className={`mt-1 h-1.5 w-1.5 shrink-0 rounded-full ${statusDot}`} />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                          <p className="text-xs font-medium text-slate-800">
                            {candidate.strategy_type || "Research strategy"}
                            <span className="ml-1.5 font-light text-slate-600">{direction.toUpperCase()}</span>
                          </p>
                          {candidate.created_at && (
                            <span className="text-xs text-slate-500" suppressHydrationWarning>
                              {new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeStyle: "short" }).format(new Date(candidate.created_at))}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-xs text-slate-600">
                          {reason}
                        </p>
                        {candidate.status === "needs_feature" && (
                          <div className="mt-2 rounded-lg border border-[#ecdcb0] bg-[#f7f0df] p-2.5">
                            <p className="text-xs leading-5 text-[#9a6a00]">
                              {t.learningSource.needsFeatureBody}
                            </p>
                            {requiredFeatures.length > 0 && (
                              <div className="mt-2 flex flex-wrap gap-1.5">
                                {requiredFeatures.map((feature) => (
                                  <span
                                    key={feature}
                                    className="rounded border border-[#ecdcb0] bg-white px-1.5 py-0.5 text-xs font-medium text-[#9a6a00]"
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
                                    className="text-xs leading-4 text-slate-600"
                                  >
                                    <span className="font-medium text-slate-700">
                                      {item.name || t.learningSource.featureConcept}:
                                    </span>{" "}
                                    {item.description}
                                  </p>
                                ))}
                              </div>
                            )}
                            {featureBuilder?.status && (
                              <div className="mt-2 rounded-md border border-slate-200 bg-white px-2 py-1.5">
                                <p className="text-xs text-slate-600">
                                  <span className="font-medium text-slate-700">
                                    {t.learningSource.featureBuilder}:
                                  </span>{" "}
                                  {featureBuilder.status}
                                </p>
                                {featureBuilder.resolved_adapter_count != null && (
                                  <p className="mt-0.5 text-xs text-slate-500">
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
                                    className="flex flex-wrap items-center gap-1.5 text-xs"
                                  >
                                    <span className="font-medium text-slate-700">
                                      {resolution.feature_key ?? t.learningSource.featureConcept}
                                    </span>
                                    <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-slate-600">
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
                            <p className="mt-2 text-xs text-slate-500">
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
                                  className="rounded border border-[#e4c3c3] bg-[#f6e8e8] px-1.5 py-0.5 text-xs text-[#c2585a]"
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

          <div className="mt-5 rounded-2xl border border-emerald-200 bg-[#e2f1ea] p-4">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-[#059669]">
              {t.learningSource.safetyGateTitle}
            </p>
            <p className="mt-2 text-xs leading-5 text-slate-600 sm:text-sm sm:leading-6">
              {t.learningSource.safetyGateBody}
            </p>
          </div>
        </Tile>
      </div>
    </section>
  );
}
