"use client";

// Strategy Comparison (backend app/services/strategy_comparison.py): a
// finished Strategy Lab test next to earlier strategies on exactly the same
// conditions. Read-only: a suggested matching test links to the Research
// Hub, where the operator queues it; nothing here starts a test. A higher
// return is never shown as "better" on its own; the verdict also weighs
// drawdown and trade count, and historical data always needs confirmation.

import { useT } from "@/app/i18n/useT";
import { fill } from "@/app/i18n/labels";
import { SAGE } from "./sage-ui";
import { hubHash } from "./research-hub-model";
import { blockerKey, comparisonRows, type ComparisonBlock } from "./strategy-lab-proposals-model";

function signed(value: number | null, metric: string): string {
  if (value === null) return "—";
  const digits = metric === "trade_count" ? 0 : 2;
  const unit = metric.endsWith("_pct") ? " pp" : metric.endsWith("_usd") ? " USD" : "";
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)}${unit}`;
}

export function StrategyComparison({ block }: { block: ComparisonBlock | null | undefined }) {
  const t = useT();
  const c = t.lab.workflow.results.compare;
  if (!block) return null;
  const blockerText = (b: string) => (c.blocker as Record<string, string>)[blockerKey(b)] ?? b;
  const empty = block.comparisons.length === 0 && block.not_comparable.length === 0 && block.suggestions.length === 0;

  return (
    <div data-testid="strategy-comparison" className="mt-1.5 rounded-lg border p-2" style={{ borderColor: SAGE.BORDER }}>
      <p className="font-medium text-slate-700">{c.title}</p>
      {empty && <p className="text-slate-400">{c.none}</p>}
      {block.comparisons.map((cmp) => (
        <div key={cmp.old_job_id} className="mt-1">
          <p className="text-slate-600">
            {fill(c.vs, { name: cmp.old_strategy ?? cmp.old_job_id })}{" "}
            <a href={hubHash({ job: cmp.old_job_id })} className="font-medium" style={{ color: SAGE.ACCENT }}>
              ↗
            </a>
          </p>
          <ul className="tabular-nums text-slate-600">
            {comparisonRows(cmp).map((row) => (
              <li key={row.metric}>
                {(c.metric as Record<string, string>)[row.metric] ?? row.metric}: {row.new ?? "—"} / {row.old ?? "—"} (
                {signed(row.deltaNumber, row.metric)}
                {row.better ? `, ${c.better[row.better]}` : ""})
              </li>
            ))}
          </ul>
          {cmp.benchmark_buy_hold_mean_return_pct && (
            <p className="text-slate-500">{fill(c.benchmark, { v: `${cmp.benchmark_buy_hold_mean_return_pct}%` })}</p>
          )}
          {cmp.evidence && (
            <p className="text-slate-500">
              {fill(c.evidence, {
                newTrades: cmp.evidence.new_trades ?? "—",
                oldTrades: cmp.evidence.old_trades ?? "—",
                newGrade: c.grade[cmp.evidence.new_grade],
                oldGrade: c.grade[cmp.evidence.old_grade],
              })}
            </p>
          )}
          {cmp.verdict && (
            <p className="text-slate-700">{(c.verdict as Record<string, string>)[cmp.verdict] ?? cmp.verdict}</p>
          )}
          {cmp.needs_verification && <p style={{ color: SAGE.AMBER }}>{c.needsVerification}</p>}
        </div>
      ))}
      {block.not_comparable.map((n) => (
        <p key={n.old_job_id} className="mt-1 text-slate-400">
          {fill(c.notComparable, { name: n.old_strategy ?? n.old_job_id, reasons: n.blockers.map(blockerText).join(", ") })}
        </p>
      ))}
      {block.suggestions.map((s) => (
        <a
          key={`${s.profile}-${s.step}`}
          href={hubHash({ profile: s.profile })}
          className="mt-1 block font-medium"
          style={{ color: SAGE.ACCENT }}
        >
          {fill(c.suggestion, { name: s.strategy ?? s.profile })}
        </a>
      ))}
    </div>
  );
}
