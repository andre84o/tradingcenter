"use client";

import { useState } from "react";
import { usePanels } from "./panels-context";
import { SlideOverPanel } from "./slide-over-panel";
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
        <span className={`pointer-events-none absolute top-full z-50 mt-2 w-60 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-normal normal-case leading-relaxed tracking-normal text-slate-600 shadow-lg ${align === "right" ? "right-0" : "left-0"}`}>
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
  if (a === "BUY"  || a === "LONG")  return "border-emerald-200 bg-emerald-50 text-[#047857]";
  if (a === "SELL" || a === "SHORT") return "border-[#eecccd] bg-[#f6e8e8] text-[#c2585a]";
  return "border-slate-200 bg-slate-50 text-slate-500";
}

function scoreBadge(value: string | null) {
  const s = Number(value ?? 0);
  if (s > 0) return { label: `+${s.toFixed(3)}`, cls: "border-emerald-200 bg-emerald-50 text-[#047857]" };
  if (s < 0) return { label: s.toFixed(3),        cls: "border-[#eecccd] bg-[#f6e8e8] text-[#c2585a]" };
  return       { label: s.toFixed(3),             cls: "border-slate-200 bg-slate-50 text-slate-500" };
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
    <SlideOverPanel isOpen={isOpen} onClose={close} size="fullscreen">

        <div className="flex shrink-0 items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <p className="eyebrow">{t.decisions.eyebrow}</p>
            <h3 className="mt-0.5 text-base font-semibold text-slate-800">{t.decisions.title}</h3>
          </div>
          <button
            onClick={close}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-500 transition-colors hover:bg-slate-50 hover:text-slate-800"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>


        <div className="flex-1 overflow-y-auto px-5 py-5 [scrollbar-width:thin]">
          {decisions.length === 0 ? (
            <p className="text-sm text-slate-600">No decisions available.</p>
          ) : (
            <div className="overflow-hidden rounded-2xl border border-slate-200 bg-[#f2f7f3]">

              {/* ── Desktop: table ── */}
              <table className="hidden w-full text-left text-sm sm:table">
                <thead>
                  <tr className="border-b border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">
                    <th className="px-4 py-2.5 font-semibold">Agent · <ColTip label={t.decisions.cols.market} tip={t.decisions.colTips.market} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.action} tip={t.decisions.colTips.action} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.score} tip={t.decisions.colTips.score} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.confidence} tip={t.decisions.colTips.confidence} /></th>
                    <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.when} tip={t.decisions.colTips.when} align="right" /></th>
                  </tr>
                </thead>
                <tbody>
                  {decisions.map((d, i) => (
                    <tr key={d.id} className={`transition-colors hover:bg-slate-50 ${i < decisions.length - 1 ? "border-b border-slate-200" : ""}`}>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(d.provider, d.agent_name)}`} />
                          <div className="min-w-0">
                            <p className="truncate text-xs font-semibold text-slate-800">{d.agent_name}</p>
                            <p className="mt-0.5 truncate text-xs text-slate-500">{d.provider && d.model ? `${d.provider} · ${d.model}` : d.symbol}</p>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3"><span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-semibold uppercase ${actionBadge(d.action)}`}>{d.action}</span></td>
                      <td className="px-4 py-3">{(() => { const s = scoreBadge(d.strategy_score); return <span className={`inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-xs font-semibold tabular-nums ${s.cls}`}>{s.label}</span>; })()}</td>
                      <td className="px-4 py-3"><span className="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-xs font-semibold tabular-nums text-[#047857]">{(Number(d.confidence ?? 0) * 100).toFixed(0)}%</span></td>
                      <td suppressHydrationWarning className="px-4 py-3 text-xs text-slate-500 tabular-nums">{timeAgo(d.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {/* ── Mobile: 2-line cards ── */}
              <div className="sm:hidden">
                <div className="grid grid-cols-[1fr_auto_auto] gap-x-3 border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs font-semibold uppercase tracking-[0.13em] text-slate-500">
                  <span>Agent</span>
                  <span>Score</span>
                  <span className="text-right">Tid</span>
                </div>
                {decisions.map((d, i) => {
                  const s = scoreBadge(d.strategy_score);
                  const isLast = i === decisions.length - 1;
                  return (
                    <div key={d.id} className={`px-4 py-3 transition-colors hover:bg-slate-50 ${!isLast ? "border-b border-slate-200" : ""}`}>
                      {/* Line 1: agent | action */}
                      <div className="flex items-center gap-2 mb-1.5">
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(d.provider, d.agent_name)}`} />
                        <span className="truncate text-xs font-semibold text-slate-800 leading-none">{d.agent_name}</span>
                        <span className="flex-1" />
                        <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-xs font-semibold uppercase ${actionBadge(d.action)}`}>{d.action}</span>
                      </div>
                      {/* Line 2: provider · score · conf | time */}
                      <div className="grid grid-cols-[1fr_auto_auto] items-center gap-x-3 pl-3">
                        <span className="truncate text-xs text-slate-500">{d.provider && d.model ? `${d.provider} · ${d.model}` : d.symbol} · {(Number(d.confidence ?? 0) * 100).toFixed(0)}%</span>
                        <span className={`inline-flex shrink-0 items-center rounded-full border px-1.5 py-0.5 font-mono text-xs font-semibold tabular-nums ${s.cls}`}>{s.label}</span>
                        <span suppressHydrationWarning className="text-right text-xs text-slate-500 whitespace-nowrap tabular-nums">{timeAgo(d.created_at)}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
    </SlideOverPanel>
  );
}
