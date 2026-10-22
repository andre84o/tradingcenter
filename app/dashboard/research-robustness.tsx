"use client";

// Research Hub popup section: the stored Volatility Intelligence profile and
// Monte Carlo stress report of each experiment of a finished test, plus the
// BTC/ETH joint report (GET /v1/research/experiments/{id}/robustness).
// Read-only: the reports are computed offline by the Test-Robot; opening the
// section only reads them. Research only, never a trading decision.

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";
import { fill } from "@/app/i18n/labels";
import { SAGE, usd } from "./sage-ui";
import { Chip, Label, apiGet, type ChipTone } from "./sage-live-tiles";
import { timeframeLabel } from "./strategy-lab-model";
import {
  jointSummary,
  probabilityText,
  reportOfKind,
  robustnessPath,
  scenarioRows,
  shortFingerprint,
  stateRows,
  type ReportStatus,
  type RobustnessReport,
  type RobustnessResponse,
} from "./research-robustness-model";

const STATUS_TONE: Record<ReportStatus, ChipTone> = {
  READY: "accent",
  INSUFFICIENT_DATA: "warn",
  LIMIT_EXCEEDED: "warn",
};

const num = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "—" : v.toFixed(d));
const signed = (v: number | null | undefined) => (v === null || v === undefined ? "—" : usd(v, 2));
const tone = (v: number | null | undefined) => (v === null || v === undefined ? undefined : v >= 0 ? SAGE.POS : SAGE.NEG);

export function ResearchRobustness({ apiUrl, experimentIds }: { apiUrl: string; experimentIds: string[] }) {
  const t = useT().researchHub.robustness;
  const supabase = useMemo(() => createClient(), []);
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<{ loading: boolean; error: string | null; data: RobustnessResponse[] }>({
    loading: false,
    error: null,
    data: [],
  });
  const key = experimentIds.join(",");

  useEffect(() => {
    if (!open || !key) return;
    let cancelled = false;
    setState({ loading: true, error: null, data: [] });
    (async () => {
      try {
        const token = await requireAccessToken(supabase);
        const data = await Promise.all(
          key.split(",").map((id) => apiGet<RobustnessResponse>(apiUrl, robustnessPath(id), token)),
        );
        if (!cancelled) setState({ loading: false, error: null, data });
      } catch (err) {
        if (!cancelled) setState({ loading: false, error: err instanceof Error ? err.message : String(err), data: [] });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, key, apiUrl, supabase]);

  if (!experimentIds.length) return null;
  const joint = state.data.map((d) => reportOfKind(d.reports, "joint_stress")).find((r) => r) ?? null;

  return (
    <div data-testid="research-hub-robustness" className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between text-left"
      >
        <Label>{t.title}</Label>
        <span className="text-xs text-slate-500" aria-hidden>
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open && (
        <div className="mt-2 space-y-3 text-xs text-slate-600">
          <p>{t.intro}</p>
          {state.loading && <p>{t.loading}</p>}
          {state.error && <p style={{ color: SAGE.NEG }}>{fill(t.unavailable, { error: state.error })}</p>}
          {state.data.map((d) => (
            <ExperimentReports key={d.experiment_id} response={d} />
          ))}
          {joint && <JointReport report={joint} />}
        </div>
      )}
    </div>
  );
}

function StatusChip({ status }: { status: ReportStatus }) {
  const t = useT().researchHub.robustness;
  return <Chip tone={STATUS_TONE[status] ?? "neutral"}>{t.status[status] ?? status}</Chip>;
}

function Provenance({ report }: { report: RobustnessReport }) {
  const t = useT().researchHub.robustness;
  return (
    <p className="text-[11px] text-slate-400">
      {fill(t.version, { version: report.report_version, fingerprint: shortFingerprint(report.input_fingerprint) })}
    </p>
  );
}

function ExperimentReports({ response }: { response: RobustnessResponse }) {
  const t = useT().researchHub.robustness;
  const profile = reportOfKind(response.reports, "volatility_profile");
  const stress = reportOfKind(response.reports, "monte_carlo_stress");
  const symbol = profile?.symbol ?? stress?.symbol ?? response.experiment_id;
  if (!profile && !stress) return <p>{fill(t.none, { symbol })}</p>;
  const holdout = (profile ?? stress)?.report.evidence_partition?.holdout;
  return (
    <div className="space-y-3">
      <p className="font-medium text-slate-700">{symbol}</p>
      {holdout && <p style={{ color: SAGE.AMBER }}>{t.holdout}</p>}
      {profile && <VolatilityReport report={profile} />}
      {stress && <StressReport report={stress} />}
    </div>
  );
}

function VolatilityReport({ report }: { report: RobustnessReport }) {
  const t = useT().researchHub.robustness;
  const v = t.volatility;
  const rows = stateRows(report);
  const end = report.report.period_end_observation;
  const stateName = (s: string) => (v.states as Record<string, string>)[s] ?? s;
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-700">
          {fill(v.title, { timeframe: timeframeLabel(report.timeframe_minutes) ?? "—" })}
        </span>
        <StatusChip status={report.status} />
      </div>
      <p className="text-slate-500">{v.realizedOnly}</p>
      {end && end.volatility_20_pct !== null && (
        <p>
          {fill(v.periodEnd, {
            bar: num(end.volatility_20_pct, 3),
            daily: num(end.volatility_daily_pct, 2),
            annual: num(end.volatility_annualized_pct, 1),
            percentile: num(end.volatility_percentile, 0),
            state: stateName(end.state),
          })}
        </p>
      )}
      {report.status !== "READY" && (report.report.reasons ?? []).length > 0 && (
        <p style={{ color: SAGE.AMBER }}>{fill(t.reasons, { reasons: (report.report.reasons ?? []).join(", ") })}</p>
      )}
      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] tabular-nums">
            <thead>
              <tr className="text-slate-500">
                <th className="pb-1 text-left font-medium">{v.state}</th>
                <th className="pb-1 text-right font-medium">{v.trades}</th>
                <th className="pb-1 text-right font-medium">{v.netPnl}</th>
                <th className="pb-1 text-right font-medium">{v.winRate}</th>
                <th className="pb-1 text-right font-medium">{v.profitFactor}</th>
                <th className="pb-1 text-right font-medium">{v.meanTrade}</th>
                <th className="pb-1 text-right font-medium">{v.drawdown}</th>
                <th className="pb-1 text-right font-medium">{v.positiveWindows}</th>
                <th className="pb-1 text-right font-medium">{v.marketShare}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.state} className={r.sufficient ? "" : "text-slate-400"}>
                  <td className="py-0.5">{stateName(r.state)}</td>
                  <td className="py-0.5 text-right">{r.trades}</td>
                  <td className="py-0.5 text-right" style={{ color: tone(r.netPnlUsd) }}>
                    {signed(r.netPnlUsd)}
                  </td>
                  <td className="py-0.5 text-right">{r.winRatePct === null ? "—" : `${r.winRatePct.toFixed(1)}%`}</td>
                  <td className="py-0.5 text-right">{num(r.profitFactor)}</td>
                  <td className="py-0.5 text-right">
                    {r.meanTradeReturnPct === null ? "—" : `${r.meanTradeReturnPct.toFixed(3)}%`}
                  </td>
                  <td className="py-0.5 text-right">{r.drawdownUsd === null ? "—" : usd(r.drawdownUsd, 2)}</td>
                  <td className="py-0.5 text-right">{r.positiveWindows}</td>
                  <td className="py-0.5 text-right">{r.marketShare === null ? "—" : `${(r.marketShare * 100).toFixed(0)}%`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-slate-400">{v.thin}</p>
        </div>
      )}
      {(report.report.states_worked ?? []).length > 0 && (
        <p>
          {v.worked}: {(report.report.states_worked ?? []).map(stateName).join(", ")}
        </p>
      )}
      {(report.report.states_failed ?? []).length > 0 && (
        <p>
          {v.failed}: {(report.report.states_failed ?? []).map(stateName).join(", ")}
        </p>
      )}
      <Provenance report={report} />
    </div>
  );
}

function StressReport({ report }: { report: RobustnessReport }) {
  const t = useT().researchHub.robustness;
  const s = t.stress;
  const rows = scenarioRows(report);
  const mtm = report.report.observed_mark_to_market?.worst_window_drawdown_pct ?? null;
  const intra = report.report.intra_trade_estimate_available === true;
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-700">{s.title}</span>
        <StatusChip status={report.status} />
      </div>
      {report.status !== "READY" && (
        <p style={{ color: SAGE.AMBER }}>{fill(t.reasons, { reasons: (report.report.reasons ?? []).join(", ") || "—" })}</p>
      )}
      {rows.length > 0 && (
        <>
          <p className="text-slate-500">
            {fill(s.method, {
              n: report.sample_size ?? "—",
              block: report.report.block_length ?? "—",
              sims: report.simulations ?? "—",
              seed: report.seed ?? "—",
            })}
          </p>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[520px] tabular-nums">
              <thead>
                <tr className="text-slate-500">
                  <th className="pb-1 text-left font-medium">{s.scenario}</th>
                  <th className="pb-1 text-right font-medium">{s.observed}</th>
                  <th className="pb-1 text-right font-medium">{s.pNegative}</th>
                  <th className="pb-1 text-right font-medium">{s.pnlP5}</th>
                  <th className="pb-1 text-right font-medium">{s.pnlMedian}</th>
                  <th className="pb-1 text-right font-medium">{s.drawdownP95}</th>
                  {intra && <th className="pb-1 text-right font-medium">{s.intraDrawdownP95}</th>}
                  <th className="pb-1 text-right font-medium">{s.streakP95}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.scenario}>
                    <td className="py-0.5">{(s.scenarios as Record<string, string>)[r.scenario] ?? r.scenario}</td>
                    <td className="py-0.5 text-right" style={{ color: tone(r.observedPnl) }}>
                      {signed(r.observedPnl)}
                    </td>
                    <td className="py-0.5 text-right">{probabilityText(r.probabilityNegative)}</td>
                    <td className="py-0.5 text-right" style={{ color: tone(r.pnlP5) }}>
                      {signed(r.pnlP5)}
                    </td>
                    <td className="py-0.5 text-right" style={{ color: tone(r.pnlMedian) }}>
                      {signed(r.pnlMedian)}
                    </td>
                    <td className="py-0.5 text-right">{r.drawdownP95 === null ? "—" : `${r.drawdownP95.toFixed(2)}%`}</td>
                    {intra && (
                      <td className="py-0.5 text-right">
                        {r.intraDrawdownP95 === null ? "—" : `${r.intraDrawdownP95.toFixed(2)}%`}
                      </td>
                    )}
                    <td className="py-0.5 text-right">{num(r.streakP95, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {mtm !== null && <p>{fill(s.observedMtm, { value: `${mtm.toFixed(2)}%` })}</p>}
          {intra && <p className="text-slate-500">{s.intraNote}</p>}
        </>
      )}
      <Provenance report={report} />
    </div>
  );
}

function JointReport({ report }: { report: RobustnessReport }) {
  const t = useT().researchHub.robustness;
  const j = t.joint;
  const summary = jointSummary(report);
  if (!summary) return null;
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-700">{j.title}</span>
        <StatusChip status={report.status} />
      </div>
      {!summary.ready && summary.reasons.length > 0 && (
        <p style={{ color: SAGE.AMBER }}>{fill(t.reasons, { reasons: summary.reasons.join(", ") })}</p>
      )}
      {summary.ready && <p>{fill(j.pNegative, { value: probabilityText(summary.probabilityNegative) })}</p>}
      {summary.ready && <p>{fill(j.pBoth, { value: probabilityText(summary.probabilityBothNegative) })}</p>}
      {summary.overlappingTrades !== null &&
        (summary.overlappingTrades > 0 ? (
          <p>{fill(j.concurrency, { pairs: summary.overlappingTrades, hours: summary.concurrentHours ?? "—" })}</p>
        ) : (
          <p>{j.noConcurrent}</p>
        ))}
      {summary.correlation !== null && <p>{fill(j.correlation, { value: summary.correlation.toFixed(2) })}</p>}
      <Provenance report={report} />
    </div>
  );
}
