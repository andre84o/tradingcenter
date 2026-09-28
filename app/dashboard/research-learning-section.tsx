"use client";

import { useMemo, useState } from "react";

type SourceMode = "upload" | "url";

const pipelineSteps = [
  "Ingest source",
  "Transcribe",
  "Detect scenes",
  "Analyze charts",
  "Extract rules",
  "Backtest",
  "Validate",
] as const;

export function ResearchLearningSection() {
  const [mode, setMode] = useState<SourceMode>("upload");
  const [fileName, setFileName] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");

  const sourceReady = useMemo(
    () => (mode === "upload" ? Boolean(fileName) : sourceUrl.trim().length > 0),
    [fileName, mode, sourceUrl],
  );

  return (
    <section id="research-learning" className="mt-6 scroll-mt-6">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-4 px-1">
        <div>
          <p className="eyebrow">Research Learning</p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
            Teach the colony from video
          </h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-400">
            Feed trading education into the research pipeline. Sources become
            testable hypotheses before anything can influence paper or live trading.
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
                  : "text-slate-400 hover:text-slate-200")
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
                  : "text-slate-400 hover:text-slate-200")
              }
            >
              Video URL
            </button>
          </div>

          <div className="mt-5">
            {mode === "upload" ? (
              <label className="group flex min-h-48 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-cyan-200/20 bg-cyan-300/[0.025] px-6 py-8 text-center transition hover:border-cyan-200/35 hover:bg-cyan-300/[0.045]">
                <input
                  type="file"
                  accept="video/mp4,video/quicktime,video/webm,video/x-matroska"
                  className="sr-only"
                  onChange={(event) =>
                    setFileName(event.target.files?.[0]?.name ?? "")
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
                  {fileName || "Choose a trading video"}
                </p>
                <p className="mt-1 text-xs leading-5 text-slate-400">
                  MP4, MOV, WebM or MKV. The original source is temporary.
                </p>
              </label>
            ) : (
              <div className="rounded-2xl border border-white/[0.08] bg-black/15 p-5">
                <label
                  htmlFor="research-video-url"
                  className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300"
                >
                  YouTube or video URL
                </label>
                <div className="mt-3 flex gap-3">
                  <input
                    id="research-video-url"
                    type="url"
                    value={sourceUrl}
                    onChange={(event) => setSourceUrl(event.target.value)}
                    placeholder="https://www.youtube.com/watch?v=..."
                    className="min-w-0 flex-1 rounded-xl border border-white/[0.09] bg-black/20 px-4 py-3 text-sm text-white outline-none transition placeholder:text-slate-600 focus:border-cyan-300/30 focus:ring-2 focus:ring-cyan-300/10"
                  />
                </div>
                <p className="mt-3 text-xs leading-5 text-slate-400">
                  Publicly accessible sources can be downloaded temporarily for
                  research processing. Protected content is not bypassed.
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
              <p className="metric-label">Frames</p>
              <p className="mt-2 text-sm font-medium text-white">
                Delete after vision
              </p>
            </div>
            <div className="metric-card">
              <p className="metric-label">Knowledge</p>
              <p className="mt-2 text-sm font-medium text-cyan-100">
                Keep + validate
              </p>
            </div>
          </div>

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
                  {sourceReady ? "Source ready" : "Add a source"}
                </p>
                <p className="text-xs text-slate-400">
                  Processing will run on the TradingCenter backend worker.
                </p>
              </div>
            </div>
            <button
              type="button"
              disabled
              className="rounded-xl border border-white/[0.08] bg-white/[0.04] px-4 py-2.5 text-sm font-medium text-slate-500"
              title="Research ingestion backend is the next build step"
            >
              Analyze source
            </button>
          </div>
        </div>

        <div className="glass-panel p-5 sm:p-6">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="eyebrow">Learning pipeline</p>
              <h3 className="mt-1 text-lg font-semibold tracking-tight text-white">
                From source to validated knowledge
              </h3>
            </div>
            <span className="module-code">RL</span>
          </div>

          <div className="mt-5 space-y-2">
            {pipelineSteps.map((step, index) => (
              <div key={step} className="environment-row">
                <span className="environment-icon border-cyan-300/10 bg-cyan-300/[0.06] text-cyan-100">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">{step}</p>
                  <p className="mt-0.5 text-xs text-slate-400">
                    {index < 4
                      ? "Multimodal source processing"
                      : index < 6
                        ? "Deterministic strategy testing"
                        : "Eligible for research library"}
                  </p>
                </div>
                <span className="text-[11px] font-medium text-slate-500">
                  Pending
                </span>
              </div>
            ))}
          </div>

          <div className="mt-5 rounded-2xl border border-emerald-300/10 bg-emerald-300/[0.035] p-4">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-emerald-200">
              Safety gate
            </p>
            <p className="mt-2 text-sm leading-6 text-slate-300">
              Raw course claims never reach execution. Extracted rules must survive
              deterministic backtests and walk-forward validation before paper agents
              can use them.
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
