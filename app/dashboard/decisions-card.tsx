"use client";

import { usePanels } from "./panels-context";

type DecisionRow = {
  id: string;
  agent_name: string;
  symbol: string;
  action: string;
  confidence: string | null;
  strategy_score: string | null;
  created_at: string;
};

function actionColor(action: string) {
  const a = action.toUpperCase();
  if (a === "BUY" || a === "LONG") return "text-emerald-300";
  if (a === "SELL" || a === "SHORT") return "text-rose-300";
  return "text-slate-400";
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
        className={`fixed inset-y-0 right-0 z-50 flex w-[700px] max-w-[90vw] flex-col border-l border-[rgba(186,230,253,0.18)] shadow-2xl transition-transform duration-300 backdrop-blur-[34px] [background:linear-gradient(135deg,rgba(255,255,255,0.06)_0%,rgba(255,255,255,0.02)_16%,rgba(255,255,255,0.008)_34%,rgba(14,35,74,0.08)_65%,rgba(91,33,182,0.04)_100%),rgba(4,6,12,0.97)] ${
          isOpen ? "translate-x-0" : "translate-x-full"
        }`}
      >
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/50 to-violet-400/30" />

        <div className="flex shrink-0 items-center justify-between border-b border-white/[0.06] px-6 py-4">
          <div>
            <p className="eyebrow">Agent decisions</p>
            <h3 className="mt-0.5 text-base font-semibold text-white">Latest signals</h3>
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

        <div className="flex-1 overflow-auto px-6 py-4 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {decisions.length === 0 ? (
            <p className="text-sm text-slate-400">No decisions available.</p>
          ) : (
            <table className="w-full min-w-[580px] text-left text-sm">
              <thead className="text-[11px] uppercase tracking-[0.12em] text-slate-500">
                <tr>
                  <th className="pb-3 pr-4 font-medium">Agent</th>
                  <th className="pb-3 pr-4 font-medium">Market</th>
                  <th className="pb-3 pr-4 font-medium">Action</th>
                  <th className="pb-3 pr-4 font-medium">Score</th>
                  <th className="pb-3 pr-4 font-medium">Confidence</th>
                  <th className="pb-3 font-medium">When</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                {decisions.map((d) => (
                  <tr key={d.id}>
                    <td className="py-3 pr-4 text-slate-300">{d.agent_name}</td>
                    <td className="py-3 pr-4 font-medium text-white">{d.symbol}</td>
                    <td className={`py-3 pr-4 text-xs font-semibold uppercase ${actionColor(d.action)}`}>{d.action}</td>
                    <td className="py-3 pr-4 text-slate-400">{Number(d.strategy_score ?? 0).toFixed(3)}</td>
                    <td className="py-3 pr-4 text-slate-400">{(Number(d.confidence ?? 0) * 100).toFixed(0)}%</td>
                    <td className="py-3 text-[11px] text-slate-500">{timeAgo(d.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
