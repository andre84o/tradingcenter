"use client";

import { useEffect, useState } from "react";
import { useAccuracy } from "./accuracy-context";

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

export function AccuracyCard({ shadowRows }: { shadowRows: ShadowRow[] }) {
  const { open, setOpen } = useAccuracy();

  useEffect(() => {
    document.body.style.overflow = open ? "hidden" : "";
    return () => { document.body.style.overflow = ""; };
  }, [open]);

  return (
    <>
      {/* Backdrop */}
      {open && (
        <div
          className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[2px]"
          onClick={() => setOpen(false)}
        />
      )}

      {/* Side panel */}
      <div
        className={`fixed inset-y-0 right-0 z-50 flex w-[700px] max-w-[90vw] flex-col border-l border-[rgba(186,230,253,0.18)] shadow-2xl transition-transform duration-300 backdrop-blur-[34px] [background:linear-gradient(135deg,rgba(255,255,255,0.06)_0%,rgba(255,255,255,0.02)_16%,rgba(255,255,255,0.008)_34%,rgba(14,35,74,0.08)_65%,rgba(91,33,182,0.04)_100%),rgba(4,6,12,0.97)] ${
          open ? "translate-x-0" : "translate-x-full"
        }`}
      >
        {/* Top highlight line matching glass-panel */}
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/50 to-violet-400/30" />

        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-white/[0.06] px-6 py-4">
          <div>
            <p className="eyebrow">AI shadow evaluation</p>
            <h3 className="mt-0.5 text-base font-semibold text-white">Accuracy versus naive baseline</h3>
          </div>
          <button
            onClick={() => setOpen(false)}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.08] text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* Table */}
        <div className="flex-1 overflow-auto px-6 py-4 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {shadowRows.length === 0 ? (
            <p className="text-sm text-slate-400">No shadow labels are available yet.</p>
          ) : (
            <table className="w-full min-w-[600px] text-left text-sm">
              <thead className="text-[11px] uppercase tracking-[0.12em] text-slate-500">
                <tr>
                  <th className="pb-3 pr-4 font-medium">Agent</th>
                  <th className="pb-3 pr-4 font-medium"><ColTip label="Horizon" /></th>
                  <th className="pb-3 pr-4 font-medium"><ColTip label="Samples" /></th>
                  <th className="pb-3 pr-4 font-medium"><ColTip label="Coverage" /></th>
                  <th className="pb-3 pr-4 font-medium"><ColTip label="Accuracy" /></th>
                  <th className="pb-3 pr-4 font-medium"><ColTip label="Baseline" align="right" /></th>
                  <th className="pb-3 font-medium"><ColTip label="Edge" align="right" /></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                {shadowRows.map((row) => {
                  const hasEdge = row.edge_vs_best_naive_pp !== null && row.edge_vs_best_naive_pp !== undefined;
                  const edge = hasEdge ? Number(row.edge_vs_best_naive_pp) : 0;
                  return (
                    <tr key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}`}>
                      <td className="py-3 pr-4">
                        <p className="font-medium text-white">{roleLabel(row.role)}</p>
                        <p className="text-[10px] text-slate-400">
                          {row.provider} · {row.model}
                          {row.provider === "kimi" ? " · historical" : ""}
                        </p>
                      </td>
                      <td className="py-3 pr-4 text-slate-300">{horizonLabel(row.horizon_minutes)}</td>
                      <td className="py-3 pr-4 text-slate-300">{row.samples}</td>
                      <td className="py-3 pr-4 text-slate-300">{ratioPct(row.scoring_coverage)}</td>
                      <td className="py-3 pr-4 text-white">{ratioPct(row.accuracy)}</td>
                      <td className="py-3 pr-4 text-slate-300">
                        {ratioPct(row.best_naive_accuracy)}
                        <span className="ml-1 text-[10px] text-slate-500">
                          {row.best_naive_strategy?.replaceAll("_", " ")}
                        </span>
                      </td>
                      <td className={`py-3 font-semibold ${
                        hasEdge && edge > 0 ? "text-emerald-300" : hasEdge && edge < 0 ? "text-rose-300" : "text-slate-300"
                      }`}>
                        {hasEdge ? <>{edge > 0 ? "+" : ""}{pct(edge)}</> : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
