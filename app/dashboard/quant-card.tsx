"use client";

import { usePanels } from "./panels-context";

type QuantRow = {
  symbol: string;
  interval_minutes: number;
  close_price: string;
  rsi_14: string;
  score: string;
  bias: string;
  calculated_at: string;
};

function timeframeLabel(minutes: number) {
  if (minutes === 1440) return "1d";
  if (minutes === 240) return "4h";
  if (minutes === 60) return "1h";
  return `${minutes}m`;
}

function biasColor(bias: string) {
  if (bias === "UP" || bias === "STRONG_UP") return "text-emerald-300";
  if (bias === "DOWN" || bias === "STRONG_DOWN") return "text-rose-300";
  return "text-slate-400";
}

export function QuantCard({ quantRows }: { quantRows: QuantRow[] }) {
  const { active, close } = usePanels();
  const isOpen = active === "quant";

  return (
    <>
      {isOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[2px]"
          onClick={close}
        />
      )}

      <div
        className={`fixed inset-y-0 right-0 z-50 flex w-[600px] max-w-[90vw] flex-col border-l border-[rgba(186,230,253,0.18)] shadow-2xl transition-transform duration-300 backdrop-blur-[34px] [background:linear-gradient(135deg,rgba(255,255,255,0.06)_0%,rgba(255,255,255,0.02)_16%,rgba(255,255,255,0.008)_34%,rgba(14,35,74,0.08)_65%,rgba(91,33,182,0.04)_100%),rgba(4,6,12,0.97)] ${
          isOpen ? "translate-x-0" : "translate-x-full"
        }`}
      >
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/50 to-violet-400/30" />

        <div className="flex shrink-0 items-center justify-between border-b border-white/[0.06] px-6 py-4">
          <div>
            <p className="eyebrow">Multi-timeframe quant</p>
            <h3 className="mt-0.5 text-base font-semibold text-white">Latest market state</h3>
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
          {quantRows.length === 0 ? (
            <p className="text-sm text-slate-400">No quant data available.</p>
          ) : (
            <table className="w-full text-left text-sm">
              <thead className="text-[11px] uppercase tracking-[0.12em] text-slate-500">
                <tr>
                  <th className="pb-3 pr-4 font-medium">Symbol</th>
                  <th className="pb-3 pr-4 font-medium">TF</th>
                  <th className="pb-3 pr-4 font-medium">Close</th>
                  <th className="pb-3 pr-4 font-medium">RSI</th>
                  <th className="pb-3 pr-4 font-medium">Score</th>
                  <th className="pb-3 font-medium">Bias</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                {quantRows.map((row) => (
                  <tr key={`${row.symbol}-${row.interval_minutes}`}>
                    <td className="py-3 pr-4 font-medium text-white">{row.symbol}</td>
                    <td className="py-3 pr-4 text-slate-400">{timeframeLabel(row.interval_minutes)}</td>
                    <td className="py-3 pr-4 font-mono text-slate-300">
                      {Number(row.close_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                    </td>
                    <td className="py-3 pr-4 text-slate-300">{Number(row.rsi_14).toFixed(1)}</td>
                    <td className="py-3 pr-4 text-slate-300">{Number(row.score).toFixed(3)}</td>
                    <td className={`py-3 text-xs font-semibold ${biasColor(row.bias)}`}>{row.bias}</td>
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
