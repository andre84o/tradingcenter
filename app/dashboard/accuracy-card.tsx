"use client";

import { useState } from "react";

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
  const [open, setOpen] = useState(false);

  return (
    <article
      className="glass-panel overflow-hidden p-4 cursor-pointer select-none transition-colors hover:bg-white/[0.04]"
      onClick={() => setOpen((v) => !v)}
    >
      <div className="mb-3">
        <p className="eyebrow">AI shadow evaluation</p>
        <h3 className="mt-0.5 text-base font-semibold text-white">Accuracy versus naive baseline</h3>
      </div>

      {open && (
        <>
          <div className="max-h-[400px] overflow-y-auto [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[850px] text-left text-sm">
              <thead className="text-[11px] uppercase tracking-[0.12em] text-slate-400">
                <tr>
                  <th className="pb-3 pr-4 font-medium">Agent</th>
                  <th className="pb-3 pr-4 font-medium">Horizon</th>
                  <th className="pb-3 pr-4 font-medium">Samples</th>
                  <th className="pb-3 pr-4 font-medium">Coverage</th>
                  <th className="pb-3 pr-4 font-medium">Accuracy</th>
                  <th className="pb-3 pr-4 font-medium">Baseline</th>
                  <th className="pb-3 font-medium">Edge</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06]">
                {shadowRows.map((row) => {
                  const hasEdge =
                    row.edge_vs_best_naive_pp !== null &&
                    row.edge_vs_best_naive_pp !== undefined;
                  const edge = hasEdge ? Number(row.edge_vs_best_naive_pp) : 0;
                  return (
                    <tr key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}`}>
                      <td className="py-3 pr-4">
                        <p className="font-medium text-white">{roleLabel(row.role)}</p>
                        <p className="text-xs text-slate-400">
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
                        <span className="ml-1 text-xs text-slate-500">
                          {row.best_naive_strategy?.replaceAll("_", " ")}
                        </span>
                      </td>
                      <td
                        className={
                          "py-3 font-semibold " +
                          (hasEdge && edge > 0
                            ? "text-emerald-200"
                            : hasEdge && edge < 0
                              ? "text-rose-200"
                              : "text-slate-300")
                        }
                      >
                        {hasEdge ? <>{edge > 0 ? "+" : ""}{pct(edge)}</> : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          </div>

          {shadowRows.length === 0 && (
            <p className="mt-4 text-sm text-slate-400">No shadow labels are available yet.</p>
          )}
        </>
      )}
    </article>
  );
}
