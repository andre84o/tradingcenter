"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";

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
  genome?: {
    rule_spec?: {
      direction?: string;
    };
  };
  validation_summary?: {
    rejection_reason?: string;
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

const pipelineSteps = [
  "Ingest source",
  "Transcribe",
  "Detect scenes",
  "Analyze charts",
  "Extract rules",
  "Backtest",
  "Validate",
] as const;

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
}: {
  apiUrl: string;
}) {
  const supabase = useMemo(() => createClient(), []);
  const [mode, setMode] = useState<SourceMode>("upload");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [sourceUrl, setSourceUrl] = useState("");
  const [jobs, setJobs] = useState<ResearchJob[]>([]);
  const [activeJob, setActiveJob] = useState<ResearchJob | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const sourceReady = useMemo(
    () => (mode === "upload" ? Boolean(selectedFile) : sourceUrl.trim().length > 0),
    [mode, selectedFile, sourceUrl],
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
    if (!activeJob) {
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
  }, [activeJob?.id, activeJob?.status, apiUrl]);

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
        if (!selectedFile) return;
        const body = new FormData();
        body.append("file", selectedFile);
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

      const job = payload.job as ResearchJob;
      setEnabled(true);
      setActiveJob(job);
      setJobs((current) => [
        job,
        ...current.filter((item) => item.id !== job.id),
      ].slice(0, 8));
      setSelectedFile(null);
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

  const currentStage = activeJob
    ? stageIndex[activeJob.stage] ?? 0
    : -1;

  return (
    <section className="mt-1">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4 px-1">
        <div>
          <p className="eyebrow">Research Learning</p>
          <h2 className="mt-1 text-2xl font-semibold tracking-tight text-white">
            Teach the colony from video
          </h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-300">
            Upload trading education or queue a YouTube source. The raw material
            stays isolated from PAPER until deterministic validation approves the
            extracted strategy.
          </p>
        </div>
        <span className="status-pill border-violet-300/20 bg-violet-400/10 text-violet-200">
          Research only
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
              Upload video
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
              YouTube URL
            </button>
          </div>

          <div className="mt-5">
            {mode === "upload" ? (
              <label className="group flex min-h-48 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-cyan-200/20 bg-cyan-300/[0.025] px-6 py-8 text-center transition hover:border-cyan-200/35 hover:bg-cyan-300/[0.045]">
                <input
                  type="file"
                  accept="video/mp4,video/quicktime,video/webm,video/x-matroska,video/x-m4v"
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
                  {selectedFile?.name || "Choose a trading video"}
                </p>
                <p className="mt-1 text-xs leading-5 text-slate-300">
                  MP4, MOV, WebM, MKV or M4V. The source is temporary.
                </p>
              </label>
            ) : (
              <div className="rounded-2xl border border-white/[0.08] bg-black/15 p-5">
                <label
                  htmlFor="research-video-url"
                  className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300"
                >
                  YouTube URL
                </label>
                <input
                  id="research-video-url"
                  type="url"
                  value={sourceUrl}
                  onChange={(event) => setSourceUrl(event.target.value)}
                  placeholder="https://www.youtube.com/watch?v=..."
                  className="mt-3 w-full rounded-xl border border-white/[0.09] bg-black/20 px-4 py-3 text-sm text-white outline-none transition placeholder:text-slate-600 focus:border-cyan-300/30 focus:ring-2 focus:ring-cyan-300/10"
                />
                <p className="mt-3 text-xs leading-5 text-slate-300">
                  This first ingestion version accepts public HTTPS YouTube links.
                  It does not bypass login, DRM or access controls.
                </p>
              </div>
            )}
          </div>

          <div className="mt-5 grid gap-3 sm:grid-cols-3">
            <div className="metric-card">
              <p className="metric-label">Source retention</p>
              <p className="mt-2 text-sm font-medium text-white">
                Delete after processing
              </p>
            </div>
            <div className="metric-card">
              <p className="metric-label">Failed jobs</p>
              <p className="mt-2 text-sm font-medium text-white">
                Keep 24h for retry
              </p>
            </div>
            <div className="metric-card">
              <p className="metric-label">Knowledge</p>
              <p className="mt-2 text-sm font-medium text-cyan-100">
                Keep + validate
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
                    ? "Research backend disabled"
                    : sourceReady
                      ? "Source ready"
                      : "Add a source"}
                </p>
                <p className="text-xs text-slate-300">
                  Uploads are stored directly on the TradingCenter VPS.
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
                  ? "cursor-not-allowed border-white/[0.08] bg-white/[0.04] text-slate-500"
                  : "border-cyan-300/20 bg-cyan-300/[0.10] text-cyan-100 hover:bg-cyan-300/[0.15]")
              }
            >
              {busy ? "Queuing..." : "Start research"}
            </button>
          </div>

          {jobs.length > 0 && (
            <div className="mt-5">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                Recent sources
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
              <p className="eyebrow">Learning pipeline</p>
              <h3 className="mt-1 text-lg font-semibold tracking-tight text-white">
                From source to validated knowledge
              </h3>
              {activeJob && (
                <p className="mt-2 text-xs text-slate-300">
                  {jobLabel(activeJob)} · {activeJob.status}
                </p>
              )}
            </div>
            <span className="module-code">RL</span>
          </div>

          <div className="mt-5 space-y-2">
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

              return (
                <div key={step} className="environment-row">
                  <span className="environment-icon border-cyan-300/10 bg-cyan-300/[0.06] text-cyan-100">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-white">{step}</p>
                    <p className="mt-0.5 text-xs text-slate-300">
                      {index < 4
                        ? "Multimodal source processing"
                        : index < 6
                          ? "Deterministic strategy testing"
                          : "Eligible for research library"}
                    </p>
                  </div>
                  <span
                    className={
                      "text-[11px] font-medium " +
                      (done
                        ? "text-emerald-200"
                        : active
                          ? "text-cyan-200"
                          : next
                            ? "text-amber-200"
                            : "text-slate-500")
                    }
                  >
                    {done ? "Done" : active ? "Active" : next ? "Next" : "Pending"}
                  </span>
                </div>
              );
            })}
          </div>

          {activeJob?.error && (
            <div className="mt-4 rounded-xl border border-rose-300/15 bg-rose-300/[0.05] p-4 text-sm text-rose-100">
              {activeJob.error}
            </div>
          )}

          {(activeJob?.candidates?.length ?? 0) > 0 && (
            <div className="mt-5">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                Strategy candidates
              </p>
              <div className="space-y-2">
                {activeJob?.candidates?.map((candidate) => {
                  const summary = candidate.validation_summary;
                  const eligibility = summary?.challenger_eligibility;
                  const failedChecks = Object.entries(
                    eligibility?.checks ?? {},
                  ).filter(([, check]) => check?.passed === false);
                  const reason =
                    summary?.rejection_reason ||
                    eligibility?.reason ||
                    (candidate.status === "validated"
                      ? "all_challenger_gates_passed"
                      : "Awaiting validation");
                  const direction =
                    candidate.genome?.rule_spec?.direction ?? "unknown";

                  return (
                    <div
                      key={candidate.id}
                      className="rounded-2xl border border-white/[0.07] bg-black/15 p-4"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <p className="text-sm font-medium text-white">
                            {candidate.strategy_type || "Research strategy"}
                          </p>
                          <p className="mt-1 text-xs text-slate-300">
                            {direction.toUpperCase()} · {candidate.id.slice(0, 8)}
                          </p>
                        </div>
                        <span
                          className={
                            "status-pill " +
                            (candidate.status === "validated"
                              ? "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200"
                              : candidate.status === "rejected"
                                ? "border-rose-300/20 bg-rose-300/[0.08] text-rose-200"
                                : "border-amber-300/20 bg-amber-300/[0.08] text-amber-200")
                          }
                        >
                          {candidate.status}
                        </span>
                      </div>
                      <p className="mt-3 text-xs leading-5 text-slate-300">
                        Reason: <span className="text-slate-100">{reason}</span>
                      </p>
                      {failedChecks.length > 0 && (
                        <div className="mt-3 flex flex-wrap gap-2">
                          {failedChecks.map(([name, check]) => {
                            const actual =
                              check.actual_pct ?? check.actual ?? "n/a";
                            const target =
                              check.required ?? check.maximum_pct ?? "n/a";
                            return (
                              <span
                                key={name}
                                className="rounded-lg border border-rose-300/10 bg-rose-300/[0.05] px-2.5 py-1.5 text-[11px] text-rose-100"
                              >
                                {name}: {String(actual)} / {String(target)}
                              </span>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div className="mt-5 rounded-2xl border border-emerald-300/10 bg-emerald-300/[0.035] p-4">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-emerald-200">
              Safety gate
            </p>
            <p className="mt-2 text-sm leading-6 text-slate-300">
              Raw course claims never reach execution. Video-derived rules become
              strategy candidates and must survive deterministic backtests and
              walk-forward validation before they can reach PAPER.
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
