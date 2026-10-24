"use client";

// Research risk analysis panels: Risk Analysis (VaR/CVaR 95%), Liquidity
// Stress Testing and Regime Performance of one validation batch, plus the
// original-vs-improved comparison and what the batch AI read and cited.
// Shared by the Research Hub popup, Strategy Lab and the Strategy Advisor.
// Every figure is computed by the Python backend
// (research_risk_analysis.py); this file only presents it. Insufficient
// evidence shows no figure, stressed results are labelled as simulations,
// and nothing here calls the API.

import { useT } from "@/app/i18n/useT";
import { fill } from "@/app/i18n/labels";
import { SAGE } from "./sage-ui";
import { Chip, Label } from "./sage-live-tiles";
import { InfoPopover } from "./info-popover";
import {
  bestWorst,
  dataGaps,
  distributionBars,
  evidenceTone,
  fmtPct,
  fmtSignedPct,
  fmtSignedUsd,
  fmtUsd,
  proposalBasis,
  reasonText,
  regimeRows,
  riskFigures,
  stressBars,
  stressRows,
  type AiAnalysisBasis,
  type AiProposalBasis,
  type AiRisk,
  type AdvisorResearchAnalyses,
  type AnalysisComparison,
  type ResearchAnalysis,
  informativeRankings,
  profileName,
} from "./research-analysis-model";

const signColor = (v: number | null | undefined) =>
  v === null || v === undefined ? undefined : v >= 0 ? SAGE.POS : SAGE.NEG;

function useLabels() {
  return useT().researchAnalysis;
}

function Reasons({ reasons }: { reasons: string[] }) {
  const a = useLabels();
  if (!reasons.length) return null;
  return <p className="mt-1 text-xs text-slate-500">{reasons.map((r) => reasonText(r, a.reasons)).join(" · ")}</p>;
}

function StatusChip({ status }: { status: string }) {
  const a = useLabels();
  return <Chip tone={evidenceTone(status)}>{a.status[status] ?? status}</Chip>;
}

export function AnalysisWaiting({ done, total }: { done: number; total: number }) {
  const a = useLabels();
  return (
    <p data-testid="research-analysis-waiting" className="text-xs text-slate-500">
      {fill(a.waiting, { done, total })}
    </p>
  );
}

function RiskSection({ analysis }: { analysis: ResearchAnalysis }) {
  const a = useLabels();
  const risk = analysis.risk;
  const f = riskFigures(risk);
  const bars = distributionBars(risk);
  return (
    <div data-testid="research-analysis-risk" className="rounded-lg p-2" style={{ background: SAGE.SURFACE_ALT }}>
      <span className="flex flex-wrap items-center gap-2">
        <Label>{a.risk.title}</Label>
        <StatusChip status={f.status} />
        <Chip tone="neutral">{a.historical}</Chip>
      </span>
      {f.status === "ok" ? (
        <dl className="mt-1 grid grid-cols-2 gap-x-3 gap-y-0.5 text-xs tabular-nums text-slate-700 sm:grid-cols-4">
          {/* Click a figure for its explanation. */}
          <InfoPopover as="div" title={`${a.risk.var} · ${fmtPct(f.var95)}`} text={a.risk.info.var}>
            <dt className="text-slate-500">{a.risk.var}</dt>
            <dd className="font-semibold">{fmtPct(f.var95)} <span className="font-normal text-slate-400">{a.risk.perDay}</span></dd>
          </InfoPopover>
          <InfoPopover as="div" title={`${a.risk.cvar} · ${fmtPct(f.cvar95)}`} text={a.risk.info.cvar}>
            <dt className="text-slate-500">{a.risk.cvar}</dt>
            <dd className="font-semibold">{fmtPct(f.cvar95)} <span className="font-normal text-slate-400">{a.risk.perDay}</span></dd>
          </InfoPopover>
          {f.interval && (
            <InfoPopover
              as="div"
              title={`${a.risk.interval} · ${fmtPct(f.interval[0])} – ${fmtPct(f.interval[1])}`}
              text={a.risk.info.interval}
            >
              <dt className="text-slate-500">{a.risk.interval}</dt>
              <dd>
                {fmtPct(f.interval[0])} – {fmtPct(f.interval[1])}
              </dd>
            </InfoPopover>
          )}
          <InfoPopover as="div" title={`${a.risk.worstDay} · ${fmtPct(risk?.worst_day_pct)}`} text={a.risk.info.worstDay}>
            <dt className="text-slate-500">{a.risk.worstDay}</dt>
            <dd>{fmtPct(risk?.worst_day_pct)}</dd>
          </InfoPopover>
        </dl>
      ) : (
        <p className="mt-1 text-sm font-medium" style={{ color: SAGE.AMBER }}>
          {f.status === "insufficient_evidence" ? a.insufficientEvidence : a.status.unavailable}
        </p>
      )}
      {risk && (
        <p className="mt-1 text-xs text-slate-500 tabular-nums">
          {a.risk.observations}: {risk.observations} · {a.risk.activeDays}: {risk.active_days ?? "—"} · {a.risk.effective}:{" "}
          {risk.effective_observations ?? "—"}
        </p>
      )}
      {risk && f.status !== "ok" && <Reasons reasons={risk.reasons} />}
      {bars.length > 1 && (
        <figure className="mt-2" aria-label={a.risk.distribution}>
          <div className="flex h-12 items-end gap-0.5">
            {bars.map((b, i) => (
              <span
                key={i}
                title={`${fmtPct(b.from)} – ${fmtPct(b.to)}: ${b.count}`}
                className="flex-1 rounded-t"
                style={{ height: `${Math.max(2, b.height)}%`, background: b.tail ? SAGE.NEG : SAGE.ACCENT, opacity: b.tail ? 0.9 : 0.55 }}
              />
            ))}
          </div>
          <figcaption className="mt-0.5 flex justify-between text-[11px] text-slate-400 tabular-nums">
            <span>{fmtPct(bars[0].from)}</span>
            <span>
              {a.risk.distribution}
              {f.status === "ok" ? ` · ${a.risk.tail}` : ""}
            </span>
            <span>{fmtPct(bars[bars.length - 1].to)}</span>
          </figcaption>
        </figure>
      )}
      <p className="mt-1 text-[11px] text-slate-400">{a.risk.method} {a.notSafe}</p>
    </div>
  );
}

function assumptionsText(assumptions: Record<string, number> | undefined, labels: Record<string, string>): string {
  const defaults: Record<string, number> = {
    extra_spread_bps: 0,
    slippage_multiplier: 1,
    fee_multiplier: 1,
    volume_factor: 1,
    min_fill_fraction: 0,
    unfilled_exit_penalty_bps: 0,
  };
  return Object.entries(assumptions ?? {})
    .filter(([k, v]) => defaults[k] !== v)
    .map(([k, v]) => fill(labels[k] ?? `${k} {v}`, { v }))
    .join(", ");
}

function StressSection({ analysis }: { analysis: ResearchAnalysis }) {
  const a = useLabels();
  const stress = analysis.liquidity_stress;
  const rows = stressRows(stress);
  const bars = stressBars(rows);
  if (!stress) return null;
  return (
    <div data-testid="research-analysis-stress" className="rounded-lg p-2" style={{ background: SAGE.SURFACE_ALT }}>
      <span className="flex flex-wrap items-center gap-2">
        <Label>{a.stress.title}</Label>
        <StatusChip status={stress.status} />
        <Chip tone="warn">{a.simulated}</Chip>
        {stress.status === "ok" && stress.edge_survives_all !== null && (
          <Chip tone={stress.edge_survives_all ? "pos" : "neg"}>
            {stress.edge_survives_all ? a.stress.survives : a.stress.breaks}
          </Chip>
        )}
        {stress.status === "ok" && stress.edge_survives_all === null && <Chip tone="neutral">{a.stress.noEdge}</Chip>}
      </span>
      {stress.status !== "ok" && <Reasons reasons={stress.reasons} />}
      <div className="mt-1 overflow-x-auto">
        <table className="w-full min-w-[34rem] text-left text-xs tabular-nums">
          <thead className="text-slate-500">
            <tr>
              {/* Click a heading for its explanation. */}
              {(["scenario", "executable", "netPnl", "change", "maxDd", "costs"] as const).map((k, i, all) => (
                <th key={k} className={`py-0.5 font-medium ${i < all.length - 1 ? "pr-2" : ""}`}>
                  <InfoPopover title={a.stress[k]} text={a.stress.info[k]} className="hover:underline">
                    {a.stress[k]}
                  </InfoPopover>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="text-slate-700">
            {rows.map((r, i) => (
              <tr key={r.name} className="border-t" style={{ borderColor: SAGE.BORDER }}>
                <td className="py-0.5 pr-2">
                  <span className={r.baseline ? "font-semibold" : ""}>{a.stress.names[r.name] ?? r.name.replace(/_/g, " ")}</span>
                  {r.status === "insufficient_evidence" && (
                    <span className="ml-1">
                      <Chip tone="warn">{a.insufficientEvidence}</Chip>
                      <span className="block text-[11px] text-slate-400">{(r.reasons ?? []).map((x) => reasonText(x, a.reasons)).join(" · ")}</span>
                    </span>
                  )}
                  {!r.baseline && (
                    <span className="block text-[11px] text-slate-400">{assumptionsText(r.assumptions, a.stress.assumptions)}</span>
                  )}
                  <span className="mt-0.5 block h-1 rounded-full" style={{ width: `${bars[i].width}%`, background: bars[i].negative ? SAGE.NEG : SAGE.POS, opacity: 0.6 }} />
                </td>
                <td className="py-0.5 pr-2">
                  {r.trades.requested - r.trades.skipped}/{r.trades.requested}
                  {r.trades.partial > 0 && <span className="block text-[11px] text-slate-400">{fill(a.stress.partial, { n: r.trades.partial })}</span>}
                  {r.trades.skipped > 0 && <span className="block text-[11px] text-slate-400">{fill(a.stress.skipped, { n: r.trades.skipped })}</span>}
                </td>
                <td className="py-0.5 pr-2" style={{ color: signColor(r.net_pnl_usd) }}>{fmtUsd(r.net_pnl_usd)}</td>
                <td className="py-0.5 pr-2" style={{ color: r.baseline ? undefined : signColor(r.net_pnl_delta_usd) }}>
                  {r.baseline ? "—" : fmtSignedUsd(r.net_pnl_delta_usd)}
                </td>
                <td className="py-0.5 pr-2">{fmtPct(r.max_drawdown_pct)}</td>
                <td className="py-0.5">{fmtUsd(r.execution_cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-1 text-[11px] text-slate-400">{a.stress.note}</p>
    </div>
  );
}

function RegimeSection({ analysis }: { analysis: ResearchAnalysis }) {
  const a = useLabels();
  const rows = regimeRows(analysis);
  const { best, worst } = bestWorst(analysis);
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net_pnl_usd ?? 0)));
  const names = (list: string[]) => (list.length ? list.map((n) => a.regime.names[n] ?? n).join(", ") : a.regime.none);
  return (
    <div data-testid="research-analysis-regime" className="rounded-lg p-2" style={{ background: SAGE.SURFACE_ALT }}>
      <span className="flex flex-wrap items-center gap-2">
        <Label>{a.regime.title}</Label>
        <Chip tone="neutral">{a.historical}</Chip>
      </span>
      <p className="mt-1 text-xs text-slate-700">
        <span className="text-slate-500">{a.regime.best}:</span> <span style={{ color: best.length ? SAGE.POS : undefined }}>{names(best)}</span>
        {" · "}
        <span className="text-slate-500">{a.regime.worst}:</span> <span style={{ color: worst.length ? SAGE.NEG : undefined }}>{names(worst)}</span>
      </p>
      {rows.length > 0 && (
        <div className="mt-1 overflow-x-auto">
          <table className="w-full min-w-[36rem] text-left text-xs tabular-nums">
            <thead className="text-slate-500">
              <tr>
                {/* Click a heading for its explanation. */}
                {(["regime", "evidence", "trades", "netPnl", "meanTrade", "maxDd", "stability", "consistent"] as const).map(
                  (k, i, all) => (
                    <th key={k} className={`py-0.5 font-medium ${i < all.length - 1 ? "pr-2" : ""}`}>
                      <InfoPopover title={a.regime[k]} text={a.regime.info[k]} className="hover:underline">
                        {a.regime[k]}
                      </InfoPopover>
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="text-slate-700">
              {rows.map((r) => (
                <tr key={r.name} className="border-t align-top" style={{ borderColor: SAGE.BORDER }}>
                  <td className="py-0.5 pr-2">
                    {a.regime.names[r.name] ?? r.name.replace(/_/g, " ")}
                    <span
                      className="mt-0.5 block h-1 rounded-full"
                      style={{
                        width: `${Math.round((Math.abs(r.net_pnl_usd ?? 0) / max) * 100)}%`,
                        background: (r.net_pnl_usd ?? 0) < 0 ? SAGE.NEG : SAGE.POS,
                        opacity: 0.6,
                      }}
                    />
                  </td>
                  <td className="py-0.5 pr-2">
                    <Chip tone={evidenceTone(r.evidence)}>{a.regime.evidenceLabels[r.evidence] ?? r.evidence}</Chip>
                    <span className="mt-0.5 block text-[11px] text-slate-400">{r.reasons.map((x) => reasonText(x, a.reasons)).join(" · ")}</span>
                  </td>
                  <td className="py-0.5 pr-2">{r.trades}</td>
                  <td className="py-0.5 pr-2" style={{ color: signColor(r.net_pnl_usd) }}>{fmtUsd(r.net_pnl_usd)}</td>
                  <td className="py-0.5 pr-2">{fmtSignedPct(r.mean_trade_return_pct)}</td>
                  <td className="py-0.5 pr-2">{fmtPct(r.max_drawdown_pct)}</td>
                  <td className="py-0.5 pr-2">{r.stability === null ? "—" : `${Math.round(r.stability * 100)}% / ${r.windows_with_trades}`}</td>
                  <td className="py-0.5">
                    {r.consistent_across_blocks === null ? "—" : r.consistent_across_blocks ? a.regime.agree : a.regime.disagree}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-1 text-[11px] text-slate-400">{a.regime.note}</p>
    </div>
  );
}

function DataGapsLine({ analysis }: { analysis: ResearchAnalysis }) {
  const a = useLabels();
  const gaps = dataGaps(analysis);
  if (!gaps) return null;
  return (
    <p data-testid="research-analysis-data-gaps" className="text-xs" style={{ color: SAGE.AMBER }}>
      {(gaps.missingCandles > 0 || gaps.gapMarks > 0 || gaps.fillCandlesMissing > 0) &&
        fill(a.dataGaps, { candles: gaps.missingCandles, marks: gaps.gapMarks, fills: gaps.fillCandlesMissing })}
      {gaps.unknownBlocks.length > 0 && (
        <span className="block">{fill(a.dataGapsUnknown, { blocks: gaps.unknownBlocks.join(", ") })}</span>
      )}
    </p>
  );
}

/** The three analyses of one batch (development blocks only). */
export function ResearchAnalysisPanel({ analysis }: { analysis: ResearchAnalysis }) {
  const a = useLabels();
  return (
    <div data-testid="research-analysis" className="space-y-2">
      <p className="text-xs text-slate-500">{a.sourceNote}</p>
      {analysis.missing_blocks.length > 0 && (
        <p className="text-xs" style={{ color: SAGE.AMBER }}>
          {fill(a.missingBlocks, { blocks: analysis.missing_blocks.join(", ") })}
        </p>
      )}
      <DataGapsLine analysis={analysis} />
      <RiskSection analysis={analysis} />
      <StressSection analysis={analysis} />
      <RegimeSection analysis={analysis} />
    </div>
  );
}

/** The improved version against the original on the same blocks. */
export function AnalysisComparisonView({ comparison }: { comparison: AnalysisComparison | null | undefined }) {
  const a = useLabels();
  if (!comparison) return null;
  const c = a.comparison;
  return (
    <div data-testid="research-analysis-comparison" className="text-xs text-slate-600">
      <Label>{c.title}</Label>
      {!comparison.comparable ? (
        <p className="mt-1">{fill(c.notComparable, { reasons: (comparison.reasons ?? []).join(", ") })}</p>
      ) : (
        <ul className="mt-1 space-y-0.5 tabular-nums">
          <li>
            {comparison.cvar_95_pct
              ? `${c.cvar}: ${c.original} ${fmtPct(comparison.cvar_95_pct.parent)} → ${c.improved} ${fmtPct(comparison.cvar_95_pct.child)}`
              : c.cvarMissing}
          </li>
          {Object.entries(comparison.stress_net_pnl_usd ?? {})
            .filter(([name]) => name === "baseline" || name === "combined_severe")
            .map(([name, row]) => (
              <li key={name}>
                {fill(c.stress, { name: a.stress.names[name] ?? name })}: {fmtUsd(row.parent)} → {fmtUsd(row.child)}{" "}
                <span style={{ color: signColor(row.delta) }}>({fmtSignedUsd(row.delta)})</span>
              </li>
            ))}
          {Object.entries(comparison.regimes ?? {}).map(([name, row]) => (
            <li key={name}>
              {fill(c.regime, {
                name: a.regime.names[name] ?? name,
                parent: a.regime.evidenceLabels[row.parent ?? ""] ?? row.parent ?? "—",
                child: a.regime.evidenceLabels[row.child ?? ""] ?? row.child ?? "—",
              })}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-1 text-slate-400">{c.note}</p>
    </div>
  );
}

/** The analyses the batch AI read and the risks it named. */
export function AiAnalysisBasisView({
  basis,
  risks,
}: {
  basis: AiAnalysisBasis | null | undefined;
  risks: AiRisk[] | null | undefined;
}) {
  const a = useLabels();
  if (!basis && !(risks ?? []).length) return null;
  return (
    <div data-testid="research-analysis-ai" className="mt-2 space-y-1 text-xs text-slate-600">
      {basis && (
        <p className="flex flex-wrap items-center gap-1.5">
          <span className="font-medium text-slate-700">{a.ai.basisTitle}:</span>
          {(["risk", "liquidity_stress", "regime"] as const).map((key) =>
            basis[key] ? (
              <Chip key={key} tone={evidenceTone(basis[key])}>
                {a.ai.analyses[key]} · {a.status[basis[key] as string] ?? basis[key]}
              </Chip>
            ) : null,
          )}
        </p>
      )}
      <p className="font-medium text-slate-700">{a.ai.risksTitle}</p>
      {(risks ?? []).length === 0 ? (
        <p className="text-slate-500">{a.ai.noRisks}</p>
      ) : (
        <ul className="list-disc space-y-0.5 pl-4">
          {(risks ?? []).map((r, i) => (
            <li key={i}>
              {r.risk}
              {r.analysis && <span className="text-slate-400"> ({a.ai.analyses[r.analysis] ?? r.analysis})</span>}
              {r.grounded === false && <span style={{ color: SAGE.AMBER }}> · {a.ai.ungrounded}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Which analyses one AI proposal rests on. */
export function ProposalBasisLine({
  index,
  stored,
}: {
  index: number | null | undefined;
  stored: { proposals?: AiProposalBasis[] | null } | null | undefined;
}) {
  const a = useLabels();
  const { used, unsupported } = proposalBasis(index, stored);
  if (!used.length && !unsupported.length) return null;
  const names = (list: string[]) => list.map((n) => a.ai.analyses[n] ?? n).join(", ");
  return (
    <p data-testid="research-analysis-proposal-basis" className="mt-1 text-slate-500">
      {used.length > 0 && fill(a.ai.basedOn, { analyses: names(used) })}
      {unsupported.length > 0 && (
        <span className="block" style={{ color: SAGE.AMBER }}>
          {fill(a.ai.unsupported, { analyses: names(unsupported) })}
        </span>
      )}
    </p>
  );
}

function regimeWhy(
  analysis: ResearchAnalysis | null,
  name: string,
  labels: { reasons: Record<string, string>; advisor: { perTrade: string; trades: string } },
): string {
  const row = analysis?.regimes?.by_regime?.[name];
  if (!row) return "";
  const parts = row.reasons.map((r) => reasonText(r, labels.reasons));
  if (row.mean_trade_return_pct !== null) {
    parts.push(fill(labels.advisor.perTrade, { v: fmtSignedPct(row.mean_trade_return_pct) }));
  }
  parts.push(fill(labels.advisor.trades, { n: row.trades }));
  return parts.join(" · ");
}

/** Strategy Advisor: research strategies by market regime, their tail risk
 *  and liquidity sensitivity, what the AI named as risks and what its
 *  proposals rest on, and comparable strategies per regime. */
export function AdvisorResearchStrategies({ analyses }: { analyses: AdvisorResearchAnalyses | null | undefined }) {
  const a = useLabels();
  const ad = a.advisor;
  if (!analyses) return null;
  if (!analyses.available) {
    return <p className="mt-2 text-xs text-slate-500">{fill(ad.unavailable, { reason: analyses.reason ?? "—" })}</p>;
  }
  const rankings = informativeRankings(analyses);
  return (
    <div data-testid="advisor-research-strategies" className="mt-3 space-y-3">
      <p className="text-xs text-slate-500">{ad.intro}</p>
      {analyses.profiles.length === 0 && <p className="text-sm text-slate-500">{ad.empty}</p>}
      {analyses.profiles.map((p) => {
        const analysis = p.analysis;
        const { best, worst } = bestWorst(analysis);
        const risk = riskFigures(analysis?.risk);
        const stress = analysis?.liquidity_stress;
        return (
          <div key={p.batch_id} className="rounded-xl border bg-white p-3 text-xs text-slate-600" style={{ borderColor: SAGE.BORDER }}>
            <p className="flex flex-wrap items-center gap-1.5 text-sm text-slate-800">
              <span className="font-medium">{profileName(p)}</span>
              <span className="text-xs text-slate-500">
                {p.symbol} · {p.timeframe_minutes ? `${p.timeframe_minutes}m` : "—"} · {fill(ad.generation, { n: p.generation })}
                {p.development_period ? ` · ${p.development_period.start} – ${p.development_period.end}` : ""}
              </span>
            </p>
            <div className="mt-1 grid gap-1 sm:grid-cols-2">
              <div>
                <p>
                  <span className="text-slate-500">{a.regime.best}: </span>
                  {best.length ? best.map((n) => a.regime.names[n] ?? n).join(", ") : a.regime.none}
                </p>
                {best.map((n) => (
                  <p key={n} className="text-[11px] text-slate-400">
                    {ad.why} ({a.regime.names[n] ?? n}): {regimeWhy(analysis, n, a)}
                  </p>
                ))}
              </div>
              <div>
                <p>
                  <span className="text-slate-500">{a.regime.worst}: </span>
                  {worst.length ? worst.map((n) => a.regime.names[n] ?? n).join(", ") : a.regime.none}
                </p>
                {worst.map((n) => (
                  <p key={n} className="text-[11px] text-slate-400">
                    {ad.why} ({a.regime.names[n] ?? n}): {regimeWhy(analysis, n, a)}
                  </p>
                ))}
              </div>
            </div>
            <p className="mt-1 flex flex-wrap items-center gap-1.5">
              <span className="text-slate-500">{ad.tail}:</span>
              {risk.status === "ok" ? (
                <span className="tabular-nums">
                  {a.risk.cvar} {fmtPct(risk.cvar95)} · {a.risk.var} {fmtPct(risk.var95)}
                </span>
              ) : (
                <Chip tone="warn">{a.insufficientEvidence}</Chip>
              )}
              <span className="text-slate-500">{ad.liquidity}:</span>
              {!stress || stress.status !== "ok" ? (
                <Chip tone="warn">{a.insufficientEvidence}</Chip>
              ) : stress.edge_survives_all === null ? (
                <Chip tone="neutral">{a.stress.noEdge}</Chip>
              ) : (
                <Chip tone={stress.edge_survives_all ? "pos" : "neg"}>
                  {stress.edge_survives_all ? a.stress.survives : a.stress.breaks}
                </Chip>
              )}
            </p>
            {p.ai && (
              <>
                <AiAnalysisBasisView basis={p.ai.analysis_basis} risks={p.ai.risks} />
                {p.ai.proposals.length > 0 && (
                  <ul className="mt-1 space-y-0.5">
                    {p.ai.proposals.map((prop) => (
                      <li key={prop.index}>
                        {prop.parameter ?? "—"} → {prop.proposed_value ?? "—"}
                        <ProposalBasisLine index={prop.index} stored={p.ai} />
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
            {analysis && analysis.status !== "unavailable" && (
              <details className="mt-2">
                <summary className="cursor-pointer font-medium" style={{ color: SAGE.ACCENT }}>
                  {a.title}
                </summary>
                <div className="mt-1">
                  <ResearchAnalysisPanel analysis={analysis} />
                </div>
              </details>
            )}
          </div>
        );
      })}
      {rankings.length > 0 && (
        <div data-testid="advisor-regime-rankings" className="rounded-xl border p-3 text-xs text-slate-600" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE_ALT }}>
          <Label>{ad.rankingsTitle}</Label>
          <p className="mt-0.5 text-slate-500">{ad.rankingsNote}</p>
          {rankings.map((group) => (
            <div key={group.comparison_key} className="mt-2">
              <p className="font-medium text-slate-700">
                {group.symbol} · {group.timeframe_minutes ? `${group.timeframe_minutes}m` : "—"}
                {group.development_period ? ` · ${group.development_period.start} – ${group.development_period.end}` : ""}
              </p>
              <ul className="mt-0.5 space-y-0.5">
                {Object.entries(group.regimes)
                  .filter(([, r]) => r.fits.length || r.does_not_fit.length)
                  .map(([name, r]) => (
                    <li key={name}>
                      <span className="text-slate-500">{a.regime.names[name] ?? name}: </span>
                      {r.fits.length > 0 && (
                        <span style={{ color: SAGE.POS }}>
                          {ad.fits} {r.fits.map((i) => `${i.strategy ?? i.batch_id} (${fill(ad.generation, { n: i.generation })})`).join(", ")}
                        </span>
                      )}
                      {r.fits.length > 0 && r.does_not_fit.length > 0 && " · "}
                      {r.does_not_fit.length > 0 && (
                        <span style={{ color: SAGE.NEG }}>
                          {ad.doesNotFit} {r.does_not_fit.map((i) => `${i.strategy ?? i.batch_id} (${fill(ad.generation, { n: i.generation })})`).join(", ")}
                        </span>
                      )}
                    </li>
                  ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
