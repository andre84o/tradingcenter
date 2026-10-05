"use client";

import { useState } from "react";
import { usePanels } from "./panels-context";
import { providerDotClass } from "./provider-colors";
import { useT } from "@/app/i18n/useT";

function ColTip({ label, tip, align = "left" }: { label: string; tip?: string; align?: "left" | "right" }) {
  const [show, setShow] = useState(false);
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

type DecisionRow = {
  id: string;
  agent_name: string;
  provider?: string | null;
  model?: string | null;
  symbol: string;
  action: string;
  confidence: string | null;
  strategy_score: string | null;
  created_at: string;
};

function actionBadge(action: string) {
  const a = action.toUpperCase();
  if (a === "BUY"  || a === "LONG")  return "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300";
  if (a === "SELL" || a === "SHORT") return "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300";
  return "border-white/[0.08] bg-white/[0.04] text-slate-400";
}

function scoreBadge(value: string | null) {
  const s = Number(value ?? 0);
  if (s > 0) return { label: `+${s.toFixed(3)}`, cls: "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300" };
  if (s < 0) return { label: s.toFixed(3),        cls: "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300" };
  return       { label: s.toFixed(3),             cls: "border-white/[0.08] bg-white/[0.04] text-slate-400" };
}


function timeAgo(isoString: string) {
  const diff = Date.now() - new Date(isoString).getTime();
  const m = Math.floor(diff / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  return `${Math.floor(m / 60)}h ago`;
}

export function DecisionsCard({ decisions }: { decisions: DecisionRow[] }) {
  const { active, close } = usePanels();
  const t = useT();
  const isOpen = active === "decisions";

  return (
    <>
      {isOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[2px]"
          onClick={close}
        />
      )}

      <div
        className={`fixed inset-y-0 right-0 z-50 flex w-full sm:w-[700px] sm:max-w-[90vw] 2xl:w-[840px] 3xl:w-[980px] flex-col border-l border-[rgba(186,230,253,0.18)] shadow-2xl transition-transform duration-300 backdrop-blur-[34px] [background:linear-gradient(135deg,rgba(255,255,255,0.06)_0%,rgba(255,255,255,0.02)_16%,rgba(255,255,255,0.008)_34%,rgba(14,35,74,0.08)_65%,rgba(91,33,182,0.04)_100%),rgba(4,6,12,0.97)] ${
          isOpen ? "translate-x-0" : "translate-x-full"
        }`}
      >
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/50 to-violet-400/30" />

        <div className="flex shrink-0 items-center justify-between border-b border-white/[0.06] px-6 py-4">
          <div>
            <p className="eyebrow">{t.decisions.eyebrow}</p>
            <h3 className="mt-0.5 text-base font-semibold text-white">{t.decisions.title}</h3>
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


        <div className="flex-1 overflow-auto px-5 py-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {decisions.length === 0 ? (
            <p className="text-sm text-slate-400">No decisions available.</p>
          ) : (
            <div className="overflow-hidden rounded-2xl border border-white/[0.07] [background:linear-gradient(160deg,rgba(255,255,255,0.04)_0%,rgba(255,255,255,0.01)_50%,rgba(14,35,74,0.06)_100%)]">

              {/* ── Desktop: table ── */}
              <table className="hidden w-full text-left text-sm sm:table">
                <thead>
                  <tr className="border-b border-white/[0.06] bg-white/[0.03] text-[9.5px] font-semibold uppercase tracking-[0.14em] text-slate-600">
                    <th className="px-4 py-2.5 font-semibold">Agent · <ColTip label={t.decisions.cols.market} tip={t.decisions.colTips.market} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.action} tip={t.decisions.colTips.action} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.score} tip={t.decisions.colTips.score} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.confidence} tip={t.decisions.colTips.confidence} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.when} tip={t.decisions.colTips.when} align="right" /></th>
                  </tr>
                </thead>
                <tbody>
                  {decisions.map((d, i) => (
                    <tr key={d.id} className={`transition-colors hover:bg-white/[0.03] ${i < decisions.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(d.provider, d.agent_name)}`} />
                          <div className="min-w-0">
                            <p className="truncate text-xs font-semibold text-white">{d.agent_name}</p>
                            <p className="mt-0.5 truncate text-[10px] text-slate-500">{d.provider && d.model ? `${d.provider} · ${d.model}` : d.symbol}</p>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3"><span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${actionBadge(d.action)}`}>{d.action}</span></td>
                      <td className="px-4 py-3">{(() => { const s = scoreBadge(d.strategy_score); return <span className={`inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-[11px] font-semibold ${s.cls}`}>{s.label}</span>; })()}</td>
                      <td className="px-4 py-3"><span className="inline-flex items-center rounded-full border border-sky-400/[0.22] bg-sky-500/[0.1] px-2 py-0.5 text-[11px] font-semibold text-sky-200">{(Number(d.confidence ?? 0) * 100).toFixed(0)}%</span></td>
                      <td suppressHydrationWarning className="px-4 py-3 text-[11px] text-slate-600">{timeAgo(d.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {/* ── Mobile: 2-line cards ── */}
              <div className="sm:hidden">
                <div className="grid grid-cols-[1fr_auto_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
                  <span>Agent</span>
                  <span>Score</span>
                  <span className="text-right">Tid</span>
                </div>
                {decisions.map((d, i) => {
                  const s = scoreBadge(d.strategy_score);
                  const isLast = i === decisions.length - 1;
                  return (
                    <div key={d.id} className={`px-4 py-3 transition-colors hover:bg-white/[0.03] ${!isLast ? "border-b border-white/[0.04]" : ""}`}>
                      {/* Line 1: agent | action */}
                      <div className="flex items-center gap-2 mb-1.5">
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(d.provider, d.agent_name)}`} />
                        <span className="truncate text-[11px] font-semibold text-white leading-none">{d.agent_name}</span>
                        <span className="flex-1" />
                        <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${actionBadge(d.action)}`}>{d.action}</span>
                      </div>
                      {/* Line 2: provider · score · conf | time */}
                      <div className="grid grid-cols-[1fr_auto_auto] items-center gap-x-3 pl-3">
                        <span className="truncate text-[10px] text-slate-500">{d.provider && d.model ? `${d.provider} · ${d.model}` : d.symbol} · {(Number(d.confidence ?? 0) * 100).toFixed(0)}%</span>
                        <span className={`inline-flex shrink-0 items-center rounded-full border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${s.cls}`}>{s.label}</span>
                        <span suppressHydrationWarning className="text-right text-[10px] text-slate-500 whitespace-nowrap">{timeAgo(d.created_at)}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
