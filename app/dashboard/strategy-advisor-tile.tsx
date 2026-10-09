"use client";

// Strategy advisor: deterministic diagnosis of why agents do not trade or do
// not make money, and what is broken in the flow. Read-only; the backend
// report carries no execution authority and calls no AI provider.

import { useMemo, useState } from "react";

import { useLang } from "../i18n/context";
import { useT } from "../i18n/useT";
import {
  Chip,
  Empty,
  Expandable,
  Label,
  Stat,
  Tile,
  TileTitle,
  apiGet,
  useLoad,
  type ChipTone,
} from "./sage-live-tiles";
import { SAGE, num, signUsd, toneColor } from "./sage-ui";

type LocalText = { sv: string; en: string };

type Severity = "critical" | "warning" | "info";
type Category = "flow" | "no_trades" | "profitability" | "learning" | "research";
type ReportStatus = "CRITICAL" | "ATTENTION" | "INCOMPLETE" | "OK";

type AdvisorFinding = {
  id: string;
  code: string;
  severity: Severity;
  category: Category;
  scope: Record<string, unknown>;
  title: LocalText;
  detail: LocalText;
  action: LocalText;
  evidence: Record<string, unknown>;
  evidence_strength: string | null;
  hypothesis_family: string | null;
  validation_path: string[] | null;
};

type AdvisorAgentRow = {
  agent_id: string;
  agent_number: number | null;
  lineage: string | null;
  lifecycle_state: string | null;
  execution_halted: boolean;
  evaluations: number | null;
  buy_requests: number | null;
  approved_entries: number | null;
  submitted_buy_orders: number | null;
  filled_buy_decisions: number | null;
  top_rejection_reason: string | null;
  outcomes: number | null;
  win_rate_pct: number | null;
  net_pnl_usd: number | string | null;
  primary_issue: string | null;
};

export type AdvisorReport = {
  version: string;
  generated_at: string;
  window: { decision_hours: number; outcome_days: number };
  status: ReportStatus;
  headline: LocalText;
  summary: {
    critical: number;
    warning: number;
    info: number;
    agents_total: number;
    agents_with_entries: number | null;
    agents_with_buy_fills: number | null;
    agents_profitable: number;
    closed_outcomes: number | null;
    net_pnl_usd: number | string | null;
    friction_usd: number | string | null;
    break_even_move_pct: number | string | null;
  };
  findings: AdvisorFinding[];
  agents: AdvisorAgentRow[];
  evidence_fingerprint: string;
  limitations: LocalText[];
};

const CATEGORIES: Category[] = ["flow", "no_trades", "profitability", "learning", "research"];

const SEVERITY_TONE: Record<Severity, ChipTone> = {
  critical: "neg",
  warning: "warn",
  info: "neutral",
};

const STATUS_TONE: Record<ReportStatus, ChipTone> = {
  CRITICAL: "neg",
  ATTENTION: "warn",
  INCOMPLETE: "warn",
  OK: "pos",
};

const humanize = (value: string | null | undefined) => (value ? value.replace(/_/g, " ") : "—");

/** Evidence is shown verbatim, with long floats rounded for readability. */
function formatEvidence(evidence: Record<string, unknown>): string {
  return JSON.stringify(
    evidence,
    (_key, value) =>
      typeof value === "number" && !Number.isInteger(value) ? Math.round(value * 10_000) / 10_000 : value,
    2,
  );
}

function FindingCard({ finding, lang }: { finding: AdvisorFinding; lang: "sv" | "en" }) {
  const t = useT().advisor;
  const severityLabel = (t.severity as Record<string, string>)[finding.severity] ?? finding.severity;
  return (
    <Expandable
      defaultOpen={finding.severity === "critical"}
      title={
        <>
          <Chip tone={SEVERITY_TONE[finding.severity] ?? "neutral"}>{severityLabel}</Chip>
          <span className="text-sm font-medium text-slate-700">{finding.title[lang]}</span>
        </>
      }
    >
      <div className="space-y-2 text-sm">
        <p className="text-slate-600">{finding.detail[lang]}</p>
        <div className="rounded-lg border px-3 py-2" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
          <Label>{t.action}</Label>
          <p className="mt-1 text-slate-700">{finding.action[lang]}</p>
        </div>
        {(finding.hypothesis_family || finding.evidence_strength) && (
          <div className="flex flex-wrap gap-1.5">
            {finding.hypothesis_family && (
              <Chip tone="accent">
                {t.hypothesis}: {humanize(finding.hypothesis_family)}
              </Chip>
            )}
            {finding.evidence_strength && (
              <Chip>
                {t.strength}:{" "}
                {(t.strengthLabels as Record<string, string>)[finding.evidence_strength] ??
                  humanize(finding.evidence_strength)}
              </Chip>
            )}
          </div>
        )}
        {finding.validation_path && (
          <p className="text-xs text-slate-500">
            {t.validation}: {finding.validation_path.map(humanize).join(" → ")}
          </p>
        )}
        {Object.keys(finding.evidence ?? {}).length > 0 && (
          <details className="text-xs">
            <summary className="cursor-pointer text-slate-500">{t.evidence}</summary>
            <pre
              className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap break-all rounded-lg p-2 text-slate-600"
              style={{ background: SAGE.SURFACE }}
            >
              {formatEvidence(finding.evidence)}
            </pre>
          </details>
        )}
      </div>
    </Expandable>
  );
}

function AgentTable({ rows }: { rows: AdvisorAgentRow[] }) {
  const t = useT().advisor;
  if (rows.length === 0) return null;
  return (
    <div className="mt-4">
      <Label>{t.agents}</Label>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full min-w-[850px] text-left text-xs tabular-nums">
          <thead className="text-slate-500">
            <tr>
              <th className="py-1 pr-3 font-medium">{t.columns.agent}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.evaluations}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.buys}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.approved}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.orders}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.fills}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.topBlock}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.trades}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.winRate}</th>
              <th className="py-1 pr-3 font-medium">{t.columns.netPnl}</th>
              <th className="py-1 font-medium">{t.columns.issue}</th>
            </tr>
          </thead>
          <tbody className="text-slate-700">
            {rows.map((row) => {
              const net = num(row.net_pnl_usd);
              return (
                <tr key={row.agent_id} className="border-t" style={{ borderColor: SAGE.BORDER }}>
                  <td className="py-1.5 pr-3 font-medium">
                    {row.agent_number !== null ? `#${row.agent_number} ` : ""}
                    {row.lineage ?? "—"}
                    {row.execution_halted ? " ⏸" : ""}
                  </td>
                  <td className="py-1.5 pr-3">{row.evaluations ?? "—"}</td>
                  <td className="py-1.5 pr-3">{row.buy_requests ?? "—"}</td>
                  <td className="py-1.5 pr-3" style={{ color: row.buy_requests !== null && row.buy_requests > 0 && row.approved_entries === 0 ? SAGE.NEG : undefined }}>
                    {row.approved_entries ?? "—"}
                  </td>
                  <td className="py-1.5 pr-3">{row.submitted_buy_orders ?? "—"}</td>
                  <td className="py-1.5 pr-3">{row.filled_buy_decisions ?? "—"}</td>
                  <td className="py-1.5 pr-3">{humanize(row.top_rejection_reason)}</td>
                  <td className="py-1.5 pr-3">{row.outcomes ?? "—"}</td>
                  <td className="py-1.5 pr-3">{row.win_rate_pct !== null ? `${row.win_rate_pct.toFixed(0)}%` : "—"}</td>
                  <td className="py-1.5 pr-3" style={{ color: net !== null && row.outcomes !== null && row.outcomes > 0 ? toneColor(net) : undefined }}>
                    {net !== null && row.outcomes !== null && row.outcomes > 0 ? signUsd(net, 2) : "—"}
                  </td>
                  <td className="py-1.5">{humanize(row.primary_issue)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function StrategyAdvisorTile({ apiUrl, maxH }: { apiUrl: string; maxH?: number }) {
  const s = useLoad(
    [apiUrl],
    async (getToken, force) => apiGet<AdvisorReport>(apiUrl, "/v1/advisor/report", await getToken(), force),
    120_000,
  );
  return (
    <StrategyAdvisorView
      report={s.data}
      loading={s.loading}
      error={s.error}
      onRefresh={s.reload}
      maxH={maxH}
    />
  );
}

/** Presentational advisor tile; data loading lives in StrategyAdvisorTile. */
export function StrategyAdvisorView({
  report,
  loading,
  error,
  onRefresh,
  maxH,
}: {
  report: AdvisorReport | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  maxH?: number;
}) {
  const t = useT().advisor;
  const { lang } = useLang();
  const [category, setCategory] = useState<Category | "all">("all");

  const counts = useMemo(() => {
    const byCategory: Partial<Record<Category, number>> = {};
    for (const finding of report?.findings ?? []) {
      byCategory[finding.category] = (byCategory[finding.category] ?? 0) + 1;
    }
    return byCategory;
  }, [report]);

  const visible = (report?.findings ?? []).filter((finding) => category === "all" || finding.category === category);
  const net = num(report?.summary.net_pnl_usd ?? null);
  const friction = num(report?.summary.friction_usd ?? null);
  const breakEven = num(report?.summary.break_even_move_pct ?? null);

  return (
    <Tile id="sg-advisor" className="md:col-span-6 xl:col-span-12" maxH={maxH}>
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <TileTitle>{t.title}</TileTitle>
          {report && (
            <Chip tone={STATUS_TONE[report.status] ?? "neutral"}>
              {(t.status as Record<string, string>)[report.status] ?? report.status}
            </Chip>
          )}
        </div>
        <button
          onClick={onRefresh}
          className="rounded-lg border px-3 py-1 text-xs text-slate-600 hover:bg-slate-50"
          style={{ borderColor: SAGE.BORDER }}
        >
          {t.refresh}
        </button>
      </div>
      <p className="text-xs text-slate-500">{t.subtitle}</p>

      {!report && (
        <div className="mt-4">
          <Empty>{loading ? t.loading : `${t.unavailable}${error ? ` (${error})` : ""}.`}</Empty>
        </div>
      )}

      {report && (
        <>
          <p className="mt-1 text-xs tabular-nums text-slate-400">
            {t.updated} {new Date(report.generated_at).toLocaleString(lang === "sv" ? "sv-SE" : "en-GB")} · {t.window}{" "}
            {report.window.decision_hours} {t.hours} · {t.outcomesWindow} {report.window.outcome_days} {t.days}
          </p>

          <p className="mt-3 text-sm font-medium text-slate-800">{report.headline[lang]}</p>

          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-7">
            <Stat
              k={t.agents}
              v={`${report.summary.agents_with_entries ?? "—"}/${report.summary.agents_total} ${t.withEntries}`}
            />
            <Stat k={t.withFills} v={`${report.summary.agents_with_buy_fills ?? "—"}/${report.summary.agents_total}`} />
            <Stat k={t.profitable} v={`${report.summary.agents_profitable}/${report.summary.agents_total}`} />
            <Stat k={t.closedTrades} v={report.summary.closed_outcomes ?? "—"} />
            <Stat k={t.netPnl} v={net !== null ? signUsd(net, 2) : "—"} tone={net !== null ? toneColor(net) : undefined} />
            <Stat k={t.friction} v={friction !== null ? signUsd(-friction, 2) : "—"} tone={friction ? SAGE.NEG : undefined} />
            <Stat k={t.breakEven} v={breakEven !== null ? `${breakEven.toFixed(2)}%` : "—"} />
          </div>

          <div className="mt-4 flex flex-wrap gap-1.5" role="tablist">
            {(["all", ...CATEGORIES] as const).map((key) => {
              const count = key === "all" ? report.findings.length : counts[key] ?? 0;
              if (key !== "all" && count === 0) return null;
              const on = category === key;
              return (
                <button
                  key={key}
                  role="tab"
                  aria-selected={on}
                  onClick={() => setCategory(key)}
                  className="rounded-full px-3 py-1 text-xs font-medium transition-colors"
                  style={{
                    background: on ? SAGE.ACCENT : SAGE.SURFACE_ALT,
                    color: on ? "#fff" : "#475569",
                  }}
                >
                  {key === "all" ? t.all : (t.category as Record<string, string>)[key]} · {count}
                </button>
              );
            })}
          </div>

          <div className="mt-3 space-y-2">
            {visible.length === 0 ? (
              <Empty>{t.noFindings}</Empty>
            ) : (
              visible.map((finding) => <FindingCard key={finding.id} finding={finding} lang={lang} />)
            )}
          </div>

          <AgentTable rows={report.agents} />

          <div className="mt-4 space-y-1 text-xs text-slate-400">
            <p className="font-medium">{t.limitations}</p>
            {report.limitations.map((item, index) => (
              <p key={index}>{item[lang]}</p>
            ))}
            <p className="break-all">
              {t.fingerprint}: {report.evidence_fingerprint.slice(0, 16)} · {report.version}
            </p>
          </div>
        </>
      )}
    </Tile>
  );
}
