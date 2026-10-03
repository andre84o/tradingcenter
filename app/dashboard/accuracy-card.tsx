"use client";

import { useState } from "react";
import { usePanels } from "./panels-context";

const COL_TIPS: Record<string, string> = {
  Horizon:  "Hur långt efter AI:ns analys vi kollar om den hade rätt. Exempel: 15 min, 1 timme eller 24 timmar senare.",
  Samples:  "Hur många AI-analyser som har hunnit utvärderas. Fler samples = mer pålitlig statistik.",
  Coverage: "Hur stor del av analyserna som faktiskt gick att bedöma. 100% betyder att alla kunde utvärderas.",
  Accuracy: "Hur ofta AI:n hade rätt. 60% betyder rätt 6 av 10 gånger.",
  Baseline: "Hur bra en väldigt enkel regel hade klarat sig utan AI, t.ex. att alltid gissa UP.",
  Edge:     "Hur mycket bättre eller sämre AI:n är jämfört med baseline.",
};

function ColTip({ label, align = "left" }: { label: string; align?: "left" | "right" }) {
  const [show, setShow] = useState(false);
  const tip = COL_TIPS[label];
  return (
    <span
      className="relative inline-flex cursor-default"
      onMouseEnter={() => setShow(true)}
      onMouseLeave={() => setShow(false)}
    >
      {label}
      {show && tip && (
        <span className={`pointer-events-none absolute top-full z-50 mt-2 w-60 rounded-xl border border-white/[0.09] bg-[#0a0c14] px-3 py-2 text-[11px] font-normal normal-case leading-relaxed tracking-normal text-slate-300 shadow-xl ${align === "right" ? "right-0" : "left-0"}`}>
          {tip}
        </span>
      )}
    </span>
  );
}

type ShadowRow = {
  role: string;
  provider: string;
  model: string;
  horizon_minutes: number;
  samples: number;
  scored_samples: number;
  accuracy: string | null;
  scoring_coverage: string | null;
  best_naive_strategy: string | null;
  best_naive_accuracy: string | null;
  edge_vs_best_naive_pp: string | null;
  latest_labeled_at: string | null;
  fresh_samples: number;
  reused_samples: number;
};

function pct(value: string | number | null | undefined, digits = 1) {
  const parsed = Number(value ?? 0);
  return `${Number.isFinite(parsed) ? parsed.toFixed(digits) : "0.0"}%`;
}

function ratioPct(value: string | number | null | undefined, digits = 1) {
  if (value === null || value === undefined) return "—";
  return pct(Number(value) * 100, digits);
}

function horizonLabel(minutes: number) {
  if (minutes === 1440) return "24h";
  if (minutes === 240) return "4h";
  if (minutes === 60) return "1h";
  return `${minutes}m`;
}

function roleLabel(role: string) {
  if (role === "quant") return "DeepSeek Quant";
  if (role === "macro") return "Macro Agent";
  if (role === "critic") return "Critic Agent";
  return role;
}

function roleDot(role: string) {
  if (role === "quant")  return "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.4)]";
  if (role === "macro")  return "bg-violet-400 shadow-[0_0_5px_2px_rgba(167,139,250,0.4)]";
  if (role === "critic") return "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.35)]";
  return "bg-slate-500";
}

export function AccuracyCard({ shadowRows }: { shadowRows: ShadowRow[] }) {
  const { active, close } = usePanels();
  const isOpen = active === "accuracy";

  return (
    <>
      {isOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[2px]"
          onClick={close}
        />
      )}

      <div
        className={`fixed inset-y-0 right-0 z-50 flex w-[700px] 2xl:w-[840px] 3xl:w-[980px] max-w-[90vw] flex-col border-l border-[rgba(186,230,253,0.18)] shadow-2xl transition-transform duration-300 backdrop-blur-[34px] [background:linear-gradient(135deg,rgba(255,255,255,0.06)_0%,rgba(255,255,255,0.02)_16%,rgba(255,255,255,0.008)_34%,rgba(14,35,74,0.08)_65%,rgba(91,33,182,0.04)_100%),rgba(4,6,12,0.97)] ${
          isOpen ? "translate-x-0" : "translate-x-full"
        }`}
      >
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/50 to-violet-400/30" />

        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-white/[0.06] px-6 py-4">
          <div>
            <p className="eyebrow">AI shadow evaluation</p>
            <h3 className="mt-0.5 text-base font-semibold text-white">Accuracy versus naive baseline</h3>
          </div>
          <button
            onClick={close}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.08] text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-auto px-5 py-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {shadowRows.length === 0 ? (
            <p className="text-sm text-slate-400">No shadow labels are available yet.</p>
          ) : (
            <div className="overflow-hidden rounded-2xl border border-white/[0.07] [background:linear-gradient(160deg,rgba(255,255,255,0.04)_0%,rgba(255,255,255,0.01)_50%,rgba(14,35,74,0.06)_100%)]">

              {/* Column headers */}
              <div className="grid grid-cols-[1.6fr_0.5fr_0.6fr_0.7fr_0.8fr_0.9fr_0.7fr] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2.5 text-[9.5px] font-semibold uppercase tracking-[0.14em] text-slate-600">
                <span>Agent</span>
                <span><ColTip label="Horizon" /></span>
                <span><ColTip label="Samples" /></span>
                <span><ColTip label="Coverage" /></span>
                <span><ColTip label="Accuracy" /></span>
                <span><ColTip label="Baseline" /></span>
                <span className="text-right"><ColTip label="Edge" align="right" /></span>
              </div>

              {/* Rows */}
              {shadowRows.map((row, i) => {
                const hasEdge = row.edge_vs_best_naive_pp !== null && row.edge_vs_best_naive_pp !== undefined;
                const edge = hasEdge ? Number(row.edge_vs_best_naive_pp) : 0;
                const isLast = i === shadowRows.length - 1;
                return (
                  <div
                    key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}`}
                    className={`grid grid-cols-[1.6fr_0.5fr_0.6fr_0.7fr_0.8fr_0.9fr_0.7fr] items-center gap-x-3 px-4 py-3 transition-colors hover:bg-white/[0.03] ${!isLast ? "border-b border-white/[0.04]" : ""}`}
                  >
                    {/* Agent */}
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${roleDot(row.role)}`} />
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-white">{roleLabel(row.role)}</p>
                        <p className="mt-0.5 truncate text-[10px] text-slate-500">{row.provider} · {row.model}</p>
                      </div>
                    </div>

                    {/* Horizon */}
                    <span className="inline-flex items-center rounded-md border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-300 w-fit">
                      {horizonLabel(row.horizon_minutes)}
                    </span>

                    {/* Samples */}
                    <span className="text-xs text-slate-400">{row.samples}</span>

                    {/* Coverage */}
                    <span className="text-xs text-slate-400">{ratioPct(row.scoring_coverage)}</span>

                    {/* Accuracy */}
                    <span className="inline-flex items-center rounded-full border border-sky-400/[0.22] bg-sky-500/[0.1] px-2 py-0.5 text-[11px] font-semibold text-sky-200 w-fit">
                      {ratioPct(row.accuracy)}
                    </span>

                    {/* Baseline */}
                    <div>
                      <span className="text-xs text-slate-400">{ratioPct(row.best_naive_accuracy)}</span>
                      {row.best_naive_strategy && (
                        <p className="mt-0.5 text-[9px] text-slate-600 leading-none">{row.best_naive_strategy.replaceAll("_", " ")}</p>
                      )}
                    </div>

                    {/* Edge */}
                    <div className="flex justify-end">
                      {hasEdge ? (
                        <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold w-fit ${
                          edge > 0
                            ? "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300"
                            : edge < 0
                            ? "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300"
                            : "border-white/[0.08] bg-white/[0.04] text-slate-400"
                        }`}>
                          {edge > 0 ? "+" : ""}{pct(edge)}
                        </span>
                      ) : (
                        <span className="text-xs text-slate-600">—</span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
