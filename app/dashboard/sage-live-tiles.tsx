"use client";

// Demo-faithful Sage tiles that fetch their own REAL data client-side.
// Visual structure is ported from app/design-demos/variants/sage-garden.tsx;
// demo fields that the backend does not serve are omitted rather than faked.

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  useTransition,
  type CSSProperties,
  type ReactNode,
} from "react";

import { createPortal } from "react-dom";
import { useRouter } from "next/navigation";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { SAGE, toneColor, usd, signUsd, plain, num, pct, signPp, tf } from "./sage-ui";
import { useT } from "@/app/i18n/useT";
import { fill, labelFor, useDateLocale } from "@/app/i18n/labels";
import { agentDisplayName, agentFullLabel, agentLineageLabel } from "./agent-identity";
import {
  strategyCopyText,
  archivePath,
  archiveSuggested,
  unarchivePath,
  ideaReason,
  ideasBySource,
  strategyIdeasPath,
  STRATEGY_IDEAS_PAGE_SIZE,
  type StrategyIdea,
  type StrategyIdeasPage,
  challengerPreviewPath,
  challengerReasonText,
  paperOnlyBlockers,
  challengerStep,
  fullValidationPath,
  promoteChallengerPath,
  type ChallengerPreview,
  hubLink,
  hubOutcomes,
  hubOutcomeTone,
  labStrategyName,
  latestRun,
  qualifyingSymbolsText,
  periodLabel,
  reusabilityTone,
  splitReason,
  strategiesPath,
  timeframeLabel,
  STRATEGY_LAB_PAGE_SIZE,
  type LabPage,
  type LabRun,
  type LabStrategy,
  missingTests,
} from "./strategy-lab-model";
import {
  HUB_QUEUE_PATH,
  TEST_FINISHED_EVENT,
  jobRunNow,
  openInResearchHub,
  runNowPath,
  variantSymbolPath,
} from "./research-hub-model";
import { RunNowControl } from "./research-hub-run-now";
import { CAPABILITY_PATH, type CapabilityPayload } from "./capability-center-model";
import { CollapseChevron, usePersistentOpen } from "./use-persistent-open";
import { DeleteControl } from "./delete-control";
import { InfoPopover } from "./info-popover";
import { useDialog } from "./dialog";
import { CopyName } from "./copy-name";
import { openSymbolsByAgent } from "./colony-positions";
import { deleteRequest, sourceDeletePath, strategyDeletePath, type Deletion } from "./delete-model";
import {
  agentPlanPath,
  decisionOutcome,
  decisionWhy,
  strategyHeadline,
  planItemText,
  timeframeLabel as planTimeframeLabel,
  type AgentPlan,
  type AgentPlanResponse,
  type PlanItem,
} from "./agent-plan-model";

const ACCENT = SAGE.ACCENT;
const POS = SAGE.POS;
const NEG = SAGE.NEG;
const AMBER = SAGE.AMBER;
const SURFACE = SAGE.SURFACE;
const SURFACE_ALT = SAGE.SURFACE_ALT;
const BORDER = SAGE.BORDER;

/* ================================ atoms ================================== */

/** Bento tile. `maxH` fixes the height (px) to the demo's and scrolls overflow,
 *  so real data keeps the demo layout regardless of row counts. On mobile
 *  (single column) the tile shrinks to its content, capped at `maxH` or 70% of
 *  the viewport, whichever is taller. */
export function Tile({
  className = "",
  id,
  maxH,
  children,
}: {
  className?: string;
  id?: string;
  maxH?: number;
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      className={`sage-scroll scroll-mt-20 rounded-2xl border p-5 md:scroll-mt-6 ${maxH ? "max-h-[max(var(--tile-h),70svh)] overflow-y-auto md:max-h-none md:h-(--tile-h)" : ""} ${className}`}
      style={{ background: SURFACE, borderColor: BORDER, ...(maxH ? { "--tile-h": `${maxH}px` } : {}) } as CSSProperties}
    >
      {children}
    </section>
  );
}

export function TileTitle({ children }: { children: ReactNode }) {
  return <h2 className="text-lg font-semibold tracking-tight text-slate-800">{children}</h2>;
}

/** Header row of a tile opened/closed via usePersistentOpen: the whole row
 *  toggles, the title (with chevron) is the keyboard target, `right` holds
 *  non-interactive chips. Interactive controls belong below the row. */
export function CollapsibleHeader({
  open,
  onToggle,
  title,
  titleExtra,
  right,
  className = "",
}: {
  open: boolean;
  onToggle: () => void;
  title: string;
  /** Controls next to the title (e.g. a refresh button); clicks on them do not toggle. */
  titleExtra?: ReactNode;
  right?: ReactNode;
  className?: string;
}) {
  const t = useT().common;
  const hint = fill(open ? t.collapseTile : t.expandTile, { title });
  return (
    <div className={`flex cursor-pointer items-center justify-between gap-2 ${className}`} onClick={onToggle} title={hint}>
      <span className="flex min-w-0 items-center gap-2">
        <span
          role="button"
          tabIndex={0}
          aria-expanded={open}
          aria-label={hint}
          className="inline-flex items-center gap-1.5 rounded-md focus-visible:outline focus-visible:outline-2"
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              onToggle();
            }
          }}
        >
          <TileTitle>{title}</TileTitle>
          <CollapseChevron open={open} />
        </span>
        {titleExtra && (
          <span className="flex items-center gap-2" onClick={(event) => event.stopPropagation()}>
            {titleExtra}
          </span>
        )}
      </span>
      {right}
    </div>
  );
}

/** Pinned header band for an open, scrolling tile. A closed tile gets none:
 *  it does not scroll, and the band's negative margins would paint over the
 *  tile's rounded top border. */
export function stickyHeader(open: boolean, extra = "") {
  return open ? `sticky -top-5 z-10 -mx-5 -mt-5 px-5 pt-5 ${extra}` : "";
}

export function Label({ children }: { children: ReactNode }) {
  return <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{children}</p>;
}

export type ChipTone = "neutral" | "pos" | "neg" | "accent" | "warn";

export function Chip({ children, tone = "neutral" }: { children: ReactNode; tone?: ChipTone }) {
  const styles: Record<ChipTone, { bg: string; fg: string }> = {
    neutral: { bg: SURFACE_ALT, fg: "#475569" },
    pos: { bg: "#e4f0ea", fg: POS },
    neg: { bg: "#f6e8e8", fg: NEG },
    accent: { bg: "#e2f1ea", fg: ACCENT },
    warn: { bg: "#f7f0df", fg: AMBER },
  };
  const s = styles[tone];
  return (
    <span
      className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium tabular-nums"
      style={{ background: s.bg, color: s.fg }}
    >
      {children}
    </span>
  );
}

export function Bar({
  value,
  tone = ACCENT,
  track = SURFACE_ALT,
}: {
  value: number;
  tone?: string;
  /** Track colour; pass a darker one when the bar sits on a SURFACE_ALT box. */
  track?: string;
}) {
  const w = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full" style={{ background: track }}>
      <div className="h-full rounded-full" style={{ width: `${w}%`, background: tone }} />
    </div>
  );
}

export function Sparkline({ points, up }: { points: number[]; up: boolean }) {
  const w = 72;
  const h = 22;
  if (points.length < 2) {
    return <span className="inline-block shrink-0" style={{ width: w, height: h }} aria-hidden />;
  }
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const d = points
    .map((p, i) => {
      const x = (i / (points.length - 1)) * w;
      const y = h - ((p - min) / span) * h;
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="shrink-0 overflow-visible">
      <path d={d} fill="none" stroke={up ? POS : NEG} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

export function Expandable({
  title,
  right,
  defaultOpen = false,
  open: openProp,
  onOpenChange,
  card = false,
  accent,
  surface = "#ffffff",
  children,
}: {
  title: ReactNode;
  right?: ReactNode;
  defaultOpen?: boolean;
  /** Controlled open state (optional). */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Separate card: surface, border and shadow (default: flat). */
  card?: boolean;
  /** Left edge colour of a card, e.g. by severity. */
  accent?: string;
  /** Card background (default white). */
  surface?: string;
  children: ReactNode;
}) {
  const [openState, setOpenState] = useState(defaultOpen);
  const open = openProp ?? openState;
  const toggle = () => {
    setOpenState(!open);
    onOpenChange?.(!open);
  };
  return (
    <div
      className={card ? "rounded-xl border p-3.5 shadow-sm" : "rounded-xl p-3"}
      style={
        card
          ? {
              background: surface,
              borderColor: BORDER,
              borderLeftWidth: accent ? 4 : 1,
              borderLeftColor: accent ?? BORDER,
            }
          : { background: SURFACE_ALT }
      }
    >
      {/* Not a <button>: text inside a button cannot be selected or copied.
          A click after selecting text does not toggle (2026-10-24). */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={() => {
          if (window.getSelection()?.toString()) return;
          toggle();
        }}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            toggle();
          }
        }}
        className="flex w-full cursor-pointer select-text items-center justify-between gap-2 text-left"
      >
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-2">{title}</span>
        <span className="flex shrink-0 items-center gap-2">
          {right}
          <span className="text-sm text-slate-500">{open ? "–" : "+"}</span>
        </span>
      </div>
      {open && <div className="mt-3">{children}</div>}
    </div>
  );
}

export function Stat({ k, v, tone }: { k: string; v: ReactNode; tone?: string }) {
  return (
    <div>
      <p className="text-xs text-slate-500">{k}</p>
      <p className="text-sm font-semibold tabular-nums" style={{ color: tone ?? "#334155" }}>
        {v}
      </p>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="text-sm text-slate-500">{children}</p>;
}

function LifecycleTimeline({ rows }: { rows: { label: string; reason: string; at: string }[] }) {
  return (
    <ol className="space-y-1.5">
      {rows.map((r, i) => (
        <li key={i} className="flex gap-2 text-xs">
          <span className="mt-1 inline-block h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: ACCENT }} aria-hidden />
          <span className="min-w-0">
            <span className="font-medium text-slate-700 tabular-nums">{r.label}</span>
            <span className="text-slate-400"> · {r.at.slice(0, 10)}</span>
            {r.reason ? <span className="block text-slate-500">{r.reason}</span> : null}
          </span>
        </li>
      ))}
    </ol>
  );
}

const humanize = (s: string | null | undefined) => (s ? s.replace(/_/g, " ") : "—");

/* ============================== data access ============================== */

// Small shared cache so tiles that need the same endpoint share one request.
const cache = new Map<string, { at: number; promise: Promise<unknown> }>();
const TTL_MS = 15_000;

export async function apiGet<T>(apiUrl: string, path: string, token: string, force = false): Promise<T> {
  const key = `${apiUrl}${path}`;
  const hit = cache.get(key);
  if (!force && hit && Date.now() - hit.at < TTL_MS) return hit.promise as Promise<T>;
  const promise = fetch(key, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }).then(
    async (res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    },
  );
  cache.set(key, { at: Date.now(), promise });
  promise.catch(() => cache.delete(key));
  return promise as Promise<T>;
}

function useToken() {
  const supabase = useMemo(() => createClient(), []);
  return () => requireAccessToken(supabase);
}

export type Loadable<T> = { data: T | null; error: string | null; loading: boolean };

/**
 * Runs `load` on mount (and every `pollMs`), exposing loading/error state.
 * `refreshing` is true only while a manual `reload()` is in flight, so a
 * tile can show a spinner without clearing the data it already renders.
 */
export function useLoad<T>(
  deps: unknown[],
  load: (getToken: () => Promise<string>, force: boolean, manual: boolean) => Promise<T>,
  pollMs?: number,
): Loadable<T> & { reload: () => void; refreshing: boolean } {
  const getToken = useToken();
  const t = useT();
  const unavailableRef = useRef(t.common.unavailable);
  unavailableRef.current = t.common.unavailable;
  const [state, setState] = useState<Loadable<T>>({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const loadRef = useRef(load);
  loadRef.current = load;
  const manualRunRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    const run = (force: boolean, manual = false) => {
      const runId = manual ? ++manualRunRef.current : 0;
      if (manual) setRefreshing(true);
      return loadRef
        .current(getToken, force, manual)
        .then((data) => {
          if (!cancelled) setState({ data, error: null, loading: false });
        })
        .catch((e: unknown) => {
          if (!cancelled)
            setState((s) => ({ ...s, error: e instanceof Error ? e.message : unavailableRef.current, loading: false }));
        })
        .finally(() => {
          // Only the latest manual run may clear the spinner.
          if (manual && runId === manualRunRef.current) setRefreshing(false);
        });
    };
    run(tick > 0, tick > 0);
    const id = pollMs ? window.setInterval(() => run(true), pollMs) : undefined;
    return () => {
      cancelled = true;
      if (id) window.clearInterval(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick, pollMs]);

  return { ...state, refreshing, reload: () => setTick((t) => t + 1) };
}

export function Status({ s, empty }: { s: Loadable<unknown>; empty?: string }) {
  const t = useT();
  if (s.loading) return <Empty>{t.common.loading}</Empty>;
  if (s.error) return <Empty>{fill(t.common.unavailableWith, { error: s.error })}</Empty>;
  return empty ? <Empty>{empty}</Empty> : null;
}

/* ============================== trade blotter ============================ */

type EpisodeSummary = {
  id: string;
  agent_id?: string | null;
  lineage: string;
  symbol: string;
  opened_at: string;
  closed_at: string;
  holding_minutes: number;
  average_entry_price_usd: string;
  average_exit_price_usd: string;
  net_trade_pnl_usd: string;
  net_return_pct: string;
  outcome: string;
  exit_reason: string;
};

export function TradeBlotterTile({ apiUrl, maxH }: { apiUrl: string; maxH?: number }) {
  const t = useT();
  const s = useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const res = await apiGet<{ episodes?: EpisodeSummary[] }>(apiUrl, "/v1/agent-replay/trades?limit=12", token, force);
    return res.episodes ?? [];
  });
  const trades = s.data ?? [];
  return (
    <Tile id="sg-blotter" className="md:col-span-6 xl:col-span-12" maxH={maxH}>
      <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 flex items-center justify-between px-5 pb-3 pt-5" style={{ background: SURFACE }}>
        <TileTitle>{t.lab.blotter.title}</TileTitle>
        <Chip>{fill(t.lab.blotter.roundTrips, { n: trades.length })}</Chip>
      </div>
      {trades.length === 0 ? (
        <Status s={s} empty={t.lab.blotter.empty} />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="text-xs uppercase tracking-wide text-slate-500">
                <th className="py-2 pr-3 text-left font-medium">{t.lab.blotter.symbol}</th>
                <th className="px-3 py-2 text-left font-medium">{t.lab.blotter.lineage}</th>
                <th className="px-3 py-2 text-right font-medium">{t.lab.blotter.entryExit}</th>
                <th className="px-3 py-2 text-right font-medium">{t.lab.blotter.realized}</th>
                <th className="px-3 py-2 text-right font-medium">{t.lab.blotter.return}</th>
                <th className="px-3 py-2 text-right font-medium">{t.lab.blotter.hold}</th>
                <th className="px-3 py-2 text-right font-medium">{t.lab.blotter.closed}</th>
                <th className="pl-3 py-2 text-right font-medium">{t.lab.blotter.exit}</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((trade) => {
                const pnl = num(trade.net_trade_pnl_usd) ?? 0;
                const ret = num(trade.net_return_pct) ?? 0;
                return (
                  <tr key={trade.id} className="border-t" style={{ borderColor: BORDER }}>
                    <td className="py-2.5 pr-3 font-semibold text-slate-800">{trade.symbol}</td>
                    <td className="px-3 py-2.5">
                      <Chip>{trade.lineage}</Chip>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">
                      {plain(num(trade.average_entry_price_usd) ?? 0, 2)} → {plain(num(trade.average_exit_price_usd) ?? 0, 2)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: toneColor(pnl) }}>
                      {signUsd(pnl, 2)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: toneColor(ret) }}>
                      {pct(ret, 2)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{fill(t.lab.minutes, { n: Math.round(trade.holding_minutes) })}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{trade.closed_at.slice(0, 16).replace("T", " ")}</td>
                    <td className="pl-3 py-2.5 text-right">
                      <Chip tone={trade.outcome === "win" ? "pos" : trade.outcome === "loss" ? "neg" : "neutral"}>
                        {labelFor(t.common.enums.exitReason, trade.exit_reason)}
                      </Chip>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Tile>
  );
}

/* ============================== research ================================= */

type SummaryMetric = {
  compound_return_pct?: string | null;
  worst_max_drawdown_pct?: string | null;
  trade_count?: number;
  win_rate_pct?: string | null;
  profit_factor?: string | null;
};

type ResearchExperiment = {
  id: string;
  name: string;
  experiment_type: string;
  status: string;
  symbol: string;
  lineage: string;
  strategy_type: string;
  strategy_full_name?: string | null;
  strategy_number?: number | null;
  experiment_number?: number | null;
  summary: {
    strategy?: SummaryMetric;
    buy_and_hold?: SummaryMetric;
    sma_trend?: SummaryMetric;
    paired_deltas?: { strategy_minus_buy_and_hold_mean_pct?: string | null };
    return_pct?: string | null;
    max_drawdown_pct?: string | null;
    trade_count?: number;
    win_rate_pct?: string | null;
    direction_entries?: Record<string, number>;
    exit_reason_counts?: Record<string, number>;
    setup_rejection_counts?: Record<string, number>;
    selection_bias_evidence?: {
      status?: string;
      trial_count?: number;
      observation_count?: number;
      raw_sharpe_ratio?: string | number | null;
      probabilistic_sharpe_ratio?: string | number | null;
      deflated_sharpe_ratio?: string | number | null;
    };
  };
};

type ResearchWindow = {
  window_index: number;
  test_start: string;
  test_end: string;
  strategy_return_pct?: string | number | null;
  trade_count: number;
  wins: number;
  losses: number;
};

type StrategyRow = ResearchExperiment & { windows: ResearchWindow[]; curve: number[] };

type VariantMetric = {
  variant_key: string;
  assignments: number;
  exposures: number;
  outcomes: number;
  win_rate_pct: number | string | null;
  mean_net_return_pct: number | string | null;
  economic_pnl_after_entry_ai_cost_usd: number | string | null;
  net_trade_pnl_usd: number | string | null;
  mean_mfe_pct: number | string | null;
  mean_mae_pct: number | string | null;
  exchange_fee_usd: number | string | null;
  slippage_cost_usd: number | string | null;
};

type PaperExperiment = {
  id: string;
  name: string;
  hypothesis: string;
  status: string;
  definition_fingerprint: string;
  variants: Array<{ key: string; parameters?: Record<string, unknown> }>;
  variant_metrics: VariantMetric[];
};

type ChallengerSummary = {
  id: string;
  source_kind: string;
  lineage: string;
  strategy_version: string;
  strategy_type: string;
  current_status: string;
  shadow_run_count: number;
};

type ShadowRun = {
  observation_count: number;
  config_snapshot: Record<string, unknown>;
  latest_result?: {
    champion_metrics: Record<string, unknown>;
    challenger_metrics: Record<string, unknown>;
  } | null;
};

type GateDecision = {
  decision: string;
  reason_code: string;
  reason_codes?: string[];
  provenance: Record<string, unknown>;
};

type ChallengerDetail = ChallengerSummary & {
  events: { event_type: string; reason_code?: string | null; created_at: string }[];
  paper_shadow_runs: ShadowRun[];
  promotion_gate_decisions: GateDecision[];
};

type ChampionHistory = {
  id: number;
  action: string;
  strategy_version: string;
  lineage: string;
  reason_code?: string | null;
  created_at: string;
};

type IndicatorStabilityResult = {
  version: string;
  status: string;
  symbol: string;
  interval_minutes: number;
  available_candles: number;
  baseline_history_candles?: number;
  source_candle_open_time?: string;
  indicators: Array<{
    indicator: string;
    status: string;
    scale: string;
    max_drift: number;
    warning_threshold: number;
    fail_threshold: number;
  }>;
};

/** Equity curve from compounding the walk-forward window test returns. */
function curveFrom(windows: ResearchWindow[]) {
  const sorted = [...windows].sort((a, b) => a.window_index - b.window_index);
  const pts = [100];
  for (const w of sorted) pts.push(pts[pts.length - 1] * (1 + (num(w.strategy_return_pct) ?? 0) / 100));
  return pts;
}

function useChallengers(apiUrl: string) {
  return useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const [list, hist] = await Promise.all([
      apiGet<{ challengers: ChallengerSummary[] }>(apiUrl, "/v1/research/challengers?limit=100", token, force),
      apiGet<{ history: ChampionHistory[] }>(apiUrl, "/v1/research/champion-history?limit=100", token, force),
    ]);
    const top = (list.challengers ?? []).slice(0, 6);
    const details = await Promise.all(
      top.map((c) =>
        apiGet<ChallengerDetail>(apiUrl, `/v1/research/challengers/${c.id}`, token, force).catch(() => null),
      ),
    );
    return {
      challengers: details.filter((d): d is ChallengerDetail => d !== null),
      history: hist.history ?? [],
    };
  });
}

function metricNum(m: Record<string, unknown> | undefined, key: string) {
  return num(m?.[key] as string | number | null | undefined);
}

function shadowOf(c: ChallengerDetail) {
  const run = c.paper_shadow_runs?.[0];
  if (!run) return null;
  // The run's frozen floor; an older snapshot without it falls back to its
  // policy's default (daily 60, otherwise 192; backend paper_shadow.py).
  const snapshot = run.config_snapshot as Record<string, unknown> | null | undefined;
  const fallback = snapshot?.shadow_policy_version === "paper-shadow-daily-v1" ? 60 : 192;
  const target = Number(snapshot?.min_observations ?? fallback) || fallback;
  const progress = Math.min(100, Math.max(0, (run.observation_count / Math.max(1, target)) * 100));
  const r = run.latest_result;
  return {
    progress,
    observations: run.observation_count,
    target,
    hasResult: Boolean(r),
    champ: metricNum(r?.champion_metrics, "mean_action_quality_pct"),
    chal: metricNum(r?.challenger_metrics, "mean_action_quality_pct"),
    positive: metricNum(r?.challenger_metrics, "positive_action_rate_pct"),
    signals: metricNum(r?.challenger_metrics, "actionable_signals"),
  };
}

function gateOf(c: ChallengerDetail) {
  const g = c.promotion_gate_decisions?.[0];
  if (!g) return null;
  const raw =
    (g.provenance?.policy_result as { checks?: Record<string, unknown> } | undefined)?.checks ?? {};
  const checks = Object.entries(raw).map(([name, v]) => ({
    name,
    pass: typeof v === "boolean" ? v : Boolean((v as { passed?: boolean } | null)?.passed),
  }));
  return { decision: g.decision, reasonCodes: g.reason_codes ?? [g.reason_code], checks };
}

function StrategyDetail({ s }: { s: StrategyRow }) {
  const t = useT();
  const b = s.summary;
  const bench = [
    { k: "Strategy", label: t.lab.detail.bench.strategy, d: b.strategy, adv: null as number | null },
    { k: "Buy & hold", label: t.lab.detail.bench.buyHold, d: b.buy_and_hold, adv: null },
    { k: "SMA", label: t.lab.detail.bench.sma, d: b.sma_trend, adv: null },
  ].filter((r) => r.d);
  const diag =
    b.direction_entries || b.exit_reason_counts || b.setup_rejection_counts
      ? { dir: b.direction_entries ?? {}, exits: b.exit_reason_counts ?? {}, rej: b.setup_rejection_counts ?? {} }
      : null;
  const sbe = b.selection_bias_evidence;
  if (s.windows.length === 0 && bench.length === 0 && !diag && !sbe) {
    return <p className="text-xs text-slate-400">{t.lab.detail.none}</p>;
  }
  const sharpeTone = (v: number | null) => (v === null ? "#cbd5e1" : v >= 0.95 ? POS : v >= 0.5 ? AMBER : NEG);
  const sharpeGauge = (label: string, v: number | null, hint: string) => (
    <div title={hint}>
      <div className="mb-1 flex items-center justify-between text-xs">
        <span className="text-slate-500">{label}</span>
        <span className="tabular-nums font-semibold" style={{ color: v === null ? "#94a3b8" : sharpeTone(v) }}>
          {v === null ? "—" : v.toFixed(3)}
        </span>
      </div>
      <div className="relative">
        <Bar value={(v ?? 0) * 100} tone={sharpeTone(v)} />
        <span className="absolute inset-y-0 w-px" style={{ left: "95%", background: "#475569" }} aria-hidden />
      </div>
    </div>
  );
  return (
    <div className="space-y-3">
      {sbe && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <div className="mb-2 flex items-center justify-between">
            <Label>{t.lab.detail.selectionBias}</Label>
            <Chip tone={sbe.status === "READY" ? "neutral" : "warn"}>{labelFor(t.lab.enums.selectionBiasStatus, sbe.status).toLowerCase()}</Chip>
          </div>
          {sbe.status === "READY" ? (
            <div className="space-y-2">
              {sharpeGauge(
                "Deflated Sharpe (DSR)",
                num(sbe.deflated_sharpe_ratio ?? null),
                t.lab.detail.dsrHint,
              )}
              {sharpeGauge(
                "Probabilistic Sharpe (PSR)",
                num(sbe.probabilistic_sharpe_ratio ?? null),
                t.lab.detail.psrHint,
              )}
              <p className="text-xs tabular-nums text-slate-500">
                {fill(t.lab.detail.sbeLine, {
                  sharpe: num(sbe.raw_sharpe_ratio ?? null)?.toFixed(2) ?? "—",
                  windows: sbe.observation_count ?? 0,
                  trials: fill((sbe.trial_count ?? 1) === 1 ? t.lab.detail.trialOne : t.lab.detail.trialMany, {
                    n: sbe.trial_count ?? 1,
                  }),
                })}
              </p>
            </div>
          ) : (
            <p className="text-xs text-slate-500">{t.lab.detail.notEnoughWindows}</p>
          )}
        </div>
      )}
      {s.windows.length > 0 && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>{t.lab.detail.walkForwardWindows}</Label>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-slate-500">
                  <th className="pb-1 text-left font-medium">#</th>
                  <th className="pb-1 text-left font-medium">{t.lab.detail.dateRange}</th>
                  <th className="pb-1 text-right font-medium">{t.lab.detail.return}</th>
                  <th className="pb-1 text-right font-medium">{t.lab.detail.trades}</th>
                  <th className="pb-1 text-right font-medium">{t.lab.detail.winLoss}</th>
                </tr>
              </thead>
              <tbody>
                {s.windows.map((w) => {
                  const r = num(w.strategy_return_pct) ?? 0;
                  return (
                    <tr key={w.window_index}>
                      <td className="py-0.5 font-medium text-slate-700 tabular-nums">{w.window_index}</td>
                      <td className="py-0.5 text-slate-600 tabular-nums">
                        {w.test_start.slice(0, 10)} → {w.test_end.slice(0, 10)}
                      </td>
                      <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(r) }}>{pct(r)}</td>
                      <td className="py-0.5 text-right tabular-nums text-slate-500">{w.trade_count}</td>
                      <td className="py-0.5 text-right tabular-nums">
                        <span style={{ color: POS }}>{w.wins}</span>
                        <span className="text-slate-400"> / </span>
                        <span style={{ color: NEG }}>{w.losses}</span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {bench.length > 1 && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>{t.lab.detail.benchmarkComparison}</Label>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-slate-500">
                  <th className="pb-1 text-left font-medium">{t.lab.detail.model}</th>
                  <th className="pb-1 text-right font-medium">{t.lab.detail.return}</th>
                  <th className="pb-1 text-right font-medium">{t.lab.detail.win}</th>
                  <th className="pb-1 text-right font-medium">Max DD</th>
                </tr>
              </thead>
              <tbody>
                {bench.map((r) => {
                  const ret = num(r.d?.compound_return_pct);
                  const win = num(r.d?.win_rate_pct);
                  const dd = num(r.d?.worst_max_drawdown_pct);
                  return (
                    <tr key={r.k}>
                      <td className="py-0.5 font-medium text-slate-700">{r.label}</td>
                      <td className="py-0.5 text-right tabular-nums" style={{ color: ret !== null ? toneColor(ret) : "#94a3b8" }}>
                        {ret !== null ? pct(ret) : "—"}
                      </td>
                      <td className="py-0.5 text-right tabular-nums text-slate-600">{win !== null ? `${win.toFixed(1)}%` : "—"}</td>
                      <td className="py-0.5 text-right tabular-nums" style={{ color: NEG }}>{dd !== null ? `${dd.toFixed(1)}%` : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {diag && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>{t.lab.detail.diagnostics}</Label>
          <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <p className="text-xs text-slate-500">{t.lab.detail.entryDirections}</p>
              <div className="mt-1 flex gap-3 text-xs tabular-nums">
                {Object.entries(diag.dir).map(([k, v]) => (
                  <span key={k} style={{ color: k === "short" ? NEG : POS }}>{k} {v}</span>
                ))}
              </div>
            </div>
            <div>
              <p className="text-xs text-slate-500">{t.lab.detail.exitReasons}</p>
              <div className="mt-1 space-y-0.5">
                {Object.entries(diag.exits).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between text-xs tabular-nums">
                    <span className="text-slate-600">{labelFor(t.common.enums.exitReason, k)}</span>
                    <span className="text-slate-500">{v}</span>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <p className="text-xs text-slate-500">{t.lab.detail.setupRejections}</p>
              <div className="mt-1 space-y-0.5">
                {Object.entries(diag.rej).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between text-xs tabular-nums">
                    <span className="text-slate-600">{humanize(k)}</span>
                    <span style={{ color: NEG }}>{v}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** A Strategy Lab run in the shape the existing run detail (StrategyDetail) reads. */
function runAsStrategyRow(run: LabRun): StrategyRow {
  return {
    id: run.id,
    name: run.name,
    experiment_type: run.experiment_type,
    status: run.status,
    symbol: run.symbol,
    lineage: run.lineage,
    strategy_type: run.strategy_type,
    experiment_number: run.experiment_number,
    summary: run.summary as ResearchExperiment["summary"],
    windows: run.windows,
    curve: curveFrom(run.windows),
  };
}

/** Return, win rate, PF, drawdown, trades, benchmark delta and DSR of one run
 *  (the same figures the Strategy Lab row always showed). */
function RunMetrics({ run }: { run: LabRun }) {
  const t = useT();
  const m = run.metrics;
  const ret = num(m.return_pct);
  const win = num(m.win_rate_pct);
  const pf = num(m.profit_factor);
  const dd = num(m.max_drawdown_pct);
  const net = num(m.net_pnl_usd);
  const summary = run.summary as ResearchExperiment["summary"];
  const bmk = num(summary.paired_deltas?.strategy_minus_buy_and_hold_mean_pct ?? null);
  const sbe = summary.selection_bias_evidence;
  const dsr = sbe?.status === "READY" ? num(sbe.deflated_sharpe_ratio ?? null) : null;
  const ls = t.lab.strategy;
  if (m.trade_count === 0) {
    return <span className="block text-xs italic text-slate-500">{ls.noTradesRun}</span>;
  }
  // Value over label in the cost-drag box style (tile surface, grey border, thin
  // top accent: coloured for metrics whose sign matters, grey otherwise);
  // 4 per row in a narrow tile, 8 when the Strategy Lab tile is wide.
  const stats: { k: keyof typeof ls.metricInfo; label: string; value: string; color?: string }[] = [];
  if (ret !== null) stats.push({ k: "ret", label: ls.metric.ret, value: pct(ret), color: toneColor(ret) });
  if (net !== null)
    stats.push({ k: "net", label: ls.metric.net, value: signUsd(net, 0), color: toneColor(net) });
  if (win !== null) stats.push({ k: "win", label: ls.metric.win, value: `${win.toFixed(0)}%` });
  if (pf !== null) stats.push({ k: "pf", label: ls.metric.pf, value: pf.toFixed(2), color: pf >= 1 ? POS : NEG });
  if (dd !== null) stats.push({ k: "dd", label: ls.metric.dd, value: `${dd.toFixed(1)}%`, color: NEG });
  if (m.trade_count !== null && m.trade_count !== undefined)
    stats.push({ k: "trades", label: ls.metric.trades, value: String(m.trade_count) });
  if (bmk !== null) stats.push({ k: "bmk", label: ls.metric.bmk, value: pct(bmk), color: toneColor(bmk) });
  if (dsr !== null)
    stats.push({
      k: "dsr",
      label: ls.metric.dsr,
      value: dsr.toFixed(2),
      color: dsr >= 0.95 ? POS : dsr >= 0.5 ? AMBER : NEG,
    });
  return (
    <span className="grid grid-cols-4 gap-1.5 @2xl:grid-cols-8">
      {stats.map((s) => (
        // Click a figure for its explanation (inside the card's clickable header).
        <InfoPopover
          key={s.k}
          title={`${s.label} · ${s.value}`}
          text={ls.metricInfo[s.k]}
          className="flex min-w-0 flex-col items-center justify-center rounded-md border border-t-2 px-1 py-1.5 text-center hover:bg-black/[0.03]"
          style={{ background: SURFACE, borderColor: BORDER, borderTopColor: s.color ?? "#cbd5e1" }}
        >
          <span className="text-xs font-semibold leading-none tabular-nums" style={{ color: s.color ?? "#334155" }}>
            {s.value}
          </span>
          <span className="mt-1 w-full truncate text-[10px] leading-none text-slate-500">{s.label}</span>
        </InfoPopover>
      ))}
    </span>
  );
}


/** One strategy: identity, status and latest run; runs and origin inside. */
function LabStrategyRow({ s, apiUrl, onDeleted }: { s: LabStrategy; apiUrl: string; onDeleted: () => void }) {
  const t = useT();
  const getToken = useToken();
  const ls = t.lab.strategy;
  const locale = useDateLocale();
  const run = latestRun(s);
  const ret = run ? num(run.metrics.return_pct) : null;
  const runs =
    s.history.run_count === 0
      ? ls.untested
      : s.history.single_run
        ? ls.singleRun
        : fill(ls.runs, { n: s.history.run_count });
  const createdIso = s.created_at ?? s.origin.created_at;
  const created = createdIso
    ? fill(ls.createdOn, {
        date: new Date(createdIso).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" }),
      })
    : null;
  const meta = [s.lineage, s.history.symbols.join(", ") || null, runs, created].filter(Boolean).join(" · ");
  const outcomes = hubOutcomes(s);
  return (
    <Expandable
      card
      surface={SURFACE_ALT}
      accent={ret === null || run?.metrics.trade_count === 0 ? BORDER : toneColor(ret)}
      title={
        // Three rows so the card stays compact at any tile width: identity +
        // status, one truncated meta line, then the run metrics. The identity
        // row wraps as two blocks: sparkline + name keep at least 12rem (the
        // name breaks over lines inside it), and the status chip with the
        // archive/delete controls moves to its own line when they do not fit
        // beside it (mobile), instead of squeezing the name.
        <span className="flex w-full min-w-0 flex-col gap-1.5">
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1.5">
            {/* Only the name copies; the free space after it opens the card. */}
            <span className="flex min-w-[12rem] flex-1 items-center gap-2">
              <Sparkline points={run ? curveFrom(run.windows) : [100, 100]} up={(ret ?? 0) >= 0} />
              {/* Clicking the name copies name, number and strategy (lineage);
                  it does not open the card (CopyName). */}
              <CopyName
                text={strategyCopyText(s)}
                hint={ls.copyName}
                copiedLabel={ls.copied}
                wrap
                className="text-sm font-semibold text-slate-800"
              >
                {labStrategyName(s)}
                {s.strategy_number ? (
                  <span className="ml-1.5 whitespace-nowrap font-normal tabular-nums text-slate-400">#{s.strategy_number}</span>
                ) : null}
              </CopyName>
            </span>
            <span className="ml-auto flex shrink-0 items-center gap-2">
              <Chip tone={reusabilityTone(s.reusability.status)}>
                {labelFor(ls.enums.reusability, s.reusability.status)}
              </Chip>
              {s.archive && s.candidate_id && (s.archive.archived || s.archive.allowed) && (
                <ArchiveToggle
                  archived={s.archive.archived}
                  onToggle={async () => {
                    await labPost(
                      `${apiUrl}${(s.archive?.archived ? unarchivePath : archivePath)(s.candidate_id!)}`,
                      await getToken(),
                    );
                    onDeleted();
                  }}
                />
              )}
              {/* Inside the Expandable's clickable header: a span trigger, clicks stopped. */}
              <DeleteControl
                nested
                deletion={s.deletion}
                what={t.common.delete.what.strategy}
                onDelete={async () => {
                  await deleteRequest(`${apiUrl}${strategyDeletePath(s.id)}`, await getToken(), t.common.delete);
                  onDeleted();
                }}
              />
            </span>
          </span>
          <span className="block truncate text-xs text-slate-500" title={meta}>
            {meta}
          </span>
          {/* How the strategy's Research Hub tests went (development blocks,
              newest generation per symbol); not the candidate status. */}
          {outcomes.length > 0 && (
            <span className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
              <span>{ls.hubOutcome.title}</span>
              {outcomes.map((b) => (
                <Chip key={b.batch_id} tone={hubOutcomeTone(b.classification)}>
                  {fill(ls.hubOutcome.chip, {
                    symbol: b.symbol ?? "—",
                    outcome: labelFor(ls.hubOutcome.short, b.classification ?? "incomplete"),
                  })}
                </Chip>
              ))}
            </span>
          )}
          {/* "Klarar kraven" view: what the order rests on. */}
          {s.passed && (
            <span className="block text-xs font-medium tabular-nums" style={{ color: ACCENT }}>
              {fill(ls.passed.rank, {
                sharpe: s.passed.min_window_sharpe === null ? "—" : s.passed.min_window_sharpe.toFixed(2),
                trades: s.passed.trade_count,
              })}
            </span>
          )}
          {run && <RunMetrics run={run} />}
        </span>
      }
    >
      <LabStrategyDetail s={s} />
      <ChallengerPath s={s} apiUrl={apiUrl} getToken={getToken} onChanged={onDeleted} />
    </Expandable>
  );
}

/**
 * "Körningar utan strategi" at the bottom of the strategy library
 * (2026-10-24): baselines and agents' genomes (lineage items without a
 * candidate), collapsed and only loaded when opened, so the library lists
 * strategies only.
 */
function RunsWithoutStrategy({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const lw = t.lab.strategy.withoutStrategy;
  const [open, setOpen] = useState(false);
  const runs = useLoad([apiUrl, open], async (getToken, force) =>
    open ? apiGet<LabPage>(apiUrl, strategiesPath(0, false, 100, false, true), await getToken(), force) : null,
  );
  const rows = runs.data?.strategies ?? [];
  return (
    <div className="mt-4 border-t pt-3" style={{ borderColor: BORDER }}>
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex w-full items-center justify-between text-left text-xs font-semibold text-slate-600"
      >
        <span>{runs.data ? fill(lw.count, { n: runs.data.total }) : lw.title}</span>
        <span className="text-sm text-slate-500">{open ? "–" : "+"}</span>
      </button>
      {open && (
        <div className="mt-2">
          <p className="mb-2 text-xs text-slate-500">{lw.hint}</p>
          <div className="space-y-2">
            {rows.length === 0 ? (
              <Status s={runs} empty={lw.empty} />
            ) : (
              rows.map((s) => <LabStrategyRow key={s.id} s={s} apiUrl={apiUrl} onDeleted={runs.reload} />)
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * Strategy Lab "Idéer från forskning": candidates never tested (mostly
 * rules extracted from research sources), grouped by source, each with why
 * it is not tested. Kept out of the strategy library (2026-10-24).
 */
function StrategyIdeasList({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const li = t.lab.strategy.ideas;
  const locale = useDateLocale();
  const getToken = useToken();
  const [offset, setOffset] = useState(0);
  const ideas = useLoad([apiUrl, offset], async (token, force) =>
    apiGet<StrategyIdeasPage>(apiUrl, strategyIdeasPath(offset), await token(), force),
  );
  const rows = ideas.data?.ideas ?? [];
  const reasonText = (idea: StrategyIdea) => {
    const reason = ideaReason(idea);
    if (reason === "needs_feature") {
      return fill(li.reason.needs_feature, { features: idea.required_features.slice(0, 4).join(", ") || "—" });
    }
    if (reason === "rejected") return fill(li.reason.rejected, { reason: humanize(idea.rejection_reason) });
    if (reason === "draft") return li.reason.draft;
    return fill(li.reason.other, { status: humanize(idea.status) });
  };
  return (
    <div>
      <p className="mb-2 text-xs text-slate-500">{li.hint}</p>
      {rows.length === 0 ? (
        <Status s={ideas} empty={li.empty} />
      ) : (
        <div className="space-y-3">
          {ideasBySource(rows).map((group) => (
            <div key={group.key} className="rounded-xl border p-2.5" style={{ borderColor: BORDER, background: SURFACE_ALT }}>
              <p className="mb-1.5 flex items-center justify-between gap-2 text-xs font-semibold text-slate-700">
                <span className="truncate" title={group.title ?? undefined}>{group.title ?? li.noSource}</span>
                <span className="shrink-0 font-normal text-slate-500">{fill(li.count, { n: group.ideas.length })}</span>
              </p>
              <ul className="space-y-1">
                {group.ideas.map((idea) => (
                  <li key={idea.id} className="flex items-start justify-between gap-2 rounded-lg bg-white/70 px-2.5 py-1.5 text-xs">
                    <span className="min-w-0">
                      <span className="block font-medium text-slate-800">
                        {idea.full_name ?? idea.title ?? idea.lineage}
                        {idea.strategy_number ? <span className="ml-1 font-normal text-slate-500">#{idea.strategy_number}</span> : null}
                      </span>
                      <span className="block break-words text-slate-600">{reasonText(idea)}</span>
                      {idea.created_at && (
                        <span className="block text-[11px] text-slate-500">
                          {new Date(idea.created_at).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" })}
                        </span>
                      )}
                    </span>
                    {idea.deletion && (
                      <DeleteControl
                        deletion={idea.deletion}
                        what={t.common.delete.what.strategy}
                        onDelete={async () => {
                          await deleteRequest(`${apiUrl}${strategyDeletePath(idea.id)}`, await getToken(), t.common.delete);
                          ideas.reload();
                        }}
                      />
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
      {(ideas.data?.total ?? 0) > STRATEGY_IDEAS_PAGE_SIZE && (
        <div className="mt-2 flex items-center justify-end gap-2 text-xs text-slate-500">
          <span className="tabular-nums">
            {fill(t.lab.strategy.page, {
              from: offset + 1,
              to: Math.min(offset + rows.length, ideas.data?.total ?? 0),
              total: ideas.data?.total ?? 0,
            })}
          </span>
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - STRATEGY_IDEAS_PAGE_SIZE))}
            className="rounded-md px-2 py-1 hover:bg-black/[0.05] disabled:opacity-40">{t.lab.strategy.prev}</button>
          <button type="button" disabled={!ideas.data?.has_more} onClick={() => setOffset(offset + STRATEGY_IDEAS_PAGE_SIZE)}
            className="rounded-md px-2 py-1 hover:bg-black/[0.05] disabled:opacity-40">{t.lab.strategy.next}</button>
        </div>
      )}
    </div>
  );
}

/** "Arkivera" / "Återställ" inside the strategy row's clickable Expandable header:
 *  a span role="button", clicks stopped so the card does not toggle. */
function ArchiveToggle({ archived, onToggle }: { archived: boolean; onToggle: () => Promise<void> }) {
  const t = useT();
  const la = t.lab.strategy.archive;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (e: { stopPropagation: () => void; preventDefault: () => void }) => {
    e.stopPropagation();
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await onToggle();
    } catch (err) {
      const code = err instanceof Error ? err.message : String(err);
      setError(fill(la.refused, { reason: (la.reasons as Record<string, string>)[code] ?? code }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <span
      role="button"
      tabIndex={0}
      onClick={(e) => void run(e)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") void run(e);
      }}
      title={error ?? undefined}
      className="shrink-0 cursor-pointer rounded-md px-1.5 py-0.5 text-[11px] font-medium text-slate-500 hover:bg-black/[0.05] hover:text-slate-800"
    >
      {error ? "!" : archived ? la.restore : la.archive}
    </span>
  );
}

async function labPost(url: string, token: string, body?: unknown): Promise<unknown> {
  const res = await fetch(url, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const json = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = json?.detail;
    throw new Error(
      detail && typeof detail === "object" && Array.isArray(detail.refusals)
        ? detail.refusals.join(", ")
        : detail && typeof detail === "object" && typeof detail.reason === "string"
          ? detail.reason
          : detail
            ? String(detail)
            : `HTTP ${res.status}`,
    );
  }
  return json;
}

/**
 * "Vägen till Challenger" (operator decisions 2026-10-24): a strategy that
 * passed in the Research Hub on BTC/USD and ETH/USD gets "Kör full
 * validering" (it only queues; the Test-Robot runs it); a validated one a
 * preview and "Befordra till Challenger" (the existing operator path, only
 * CHALLENGER_APPROVER_EMAILS). The backend re-checks everything.
 */
function ChallengerPath({
  s,
  apiUrl,
  getToken,
  onChanged,
}: {
  s: LabStrategy;
  apiUrl: string;
  getToken: () => Promise<string>;
  onChanged: () => void;
}) {
  const t = useT();
  const cp = t.lab.strategy.challengerPath;
  const short = t.lab.strategy.hubOutcome.short as Record<string, string>;
  const step = challengerStep(s);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [preview, setPreview] = useState<ChallengerPreview | null>(null);
  const [motivation, setMotivation] = useState("");
  // "Kör nu" for the queued full validation, right here: its Research Hub
  // card is an older-style card far down the list, hard to find on a phone.
  const [runNowSent, setRunNowSent] = useState<string | null>(null);
  const [runNowSending, setRunNowSending] = useState(false);
  // The missing BTC/USD or ETH/USD test right here: its Research Hub card
  // can sit under another strategy's name, or under "Visa validerade".
  const [vsBusy, setVsBusy] = useState<string | null>(null);
  if (step === "none" || s.candidate_id === null) return null;
  const offers = step === "challenger" || step === "promote" ? [] : missingTests(s);
  const id = s.candidate_id;

  const reasonText = (code: string) => challengerReasonText(code, cp.reasons as Record<string, string>, short);
  const paperBlockers = paperOnlyBlockers(s.promotion?.full_validation_refusals ?? []);
  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setMessage(null);
    try {
      await work();
    } catch (err) {
      setMessage(fill(cp.error, { error: err instanceof Error ? err.message : String(err) }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-4 rounded-xl border p-3" style={{ borderColor: BORDER, background: SURFACE }}>
      <Label>{cp.title}</Label>
      <p className="mb-2 text-xs text-slate-600">{cp.intro}</p>
      {step === "challenger" && <p className="text-sm text-slate-700">{cp.isChallenger}</p>}
      {step === "queued" && s.promotion?.full_validation_entry && (
        <p className="text-sm text-slate-700">
          {fill(s.promotion.full_validation_entry.status === "running" ? cp.validating : cp.queued, {
            entry: s.promotion.full_validation_entry.id,
          })}
        </p>
      )}
      {step === "queued" && s.promotion?.full_validation_entry && (() => {
        const entry = s.promotion.full_validation_entry;
        const view = jobRunNow(
          {
            id: entry.id,
            status: entry.status,
            can_run_now: entry.status === "pending",
            run_now_requested_at: entry.run_now_requested_at ?? null,
            current_step: null,
          },
          new Set(runNowSent ? [runNowSent] : []),
        );
        return (
          <div className="-mx-3 mt-2 -mb-3">
            <RunNowControl
              view={view}
              sending={runNowSending}
              disabled={busy}
              onRunNow={async () => {
                setRunNowSending(true);
                setMessage(null);
                try {
                  await labPost(`${apiUrl}${runNowPath(entry.id)}`, await getToken());
                  setRunNowSent(entry.id);
                  onChanged();
                } catch (err) {
                  setMessage(fill(cp.error, { error: err instanceof Error ? err.message : String(err) }));
                } finally {
                  setRunNowSending(false);
                }
              }}
            />
          </div>
        );
      })()}
      {step === "offered" && (
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const res = (await labPost(`${apiUrl}${fullValidationPath(id)}`, await getToken())) as {
                entry: { id: string };
              };
              setMessage(fill(cp.queuedNow, { entry: res.entry.id }));
              onChanged();
            })
          }
          className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
          style={{ background: ACCENT }}
        >
          {busy ? cp.running : cp.runFull}
        </button>
      )}
      {step === "refused" && paperBlockers && (
        // Only PAPER stops it: say so where "Kör full validering" would be.
        // What PAPER lacks is in the tooltip.
        <span
          className="inline-block rounded-lg px-3 py-1.5 text-sm font-medium"
          style={{ background: "#f7f0df", color: AMBER }}
          title={paperBlockers.length > 0 ? fill(cp.paperMissing, { v: paperBlockers.join(", ") }) : undefined}
        >
          {cp.paperBlocked}
        </span>
      )}
      {step === "refused" && !paperBlockers && (
        <div className="text-xs text-slate-600">
          <p>{cp.notOffered}</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {(s.promotion?.full_validation_refusals ?? []).map((code) => (
              <li key={code} title={code}>{reasonText(code)}</li>
            ))}
          </ul>
        </div>
      )}
      {offers.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <p className="w-full text-xs text-slate-600">{cp.testOnSymbolIntro}</p>
          {offers.map((o) => (
            <button
              key={o.symbol}
              type="button"
              disabled={busy || vsBusy !== null}
              onClick={() => {
                setVsBusy(o.symbol);
                void run(async () => {
                  try {
                    // A variant repeats its batch on the symbol; an original
                    // gets "Starta test" for that one symbol.
                    const url =
                      o.kind === "variant" ? `${apiUrl}${variantSymbolPath(o.batchId)}` : `${apiUrl}${HUB_QUEUE_PATH}`;
                    const body = o.kind === "variant" ? { symbol: o.symbol } : { profile: o.profile, symbol: o.symbol };
                    const res = (await labPost(url, await getToken(), body)) as { entry: { id: string } };
                    setMessage(fill(cp.testOnSymbolQueued, { symbol: o.symbol, entry: res.entry.id }));
                    onChanged();
                  } finally {
                    setVsBusy(null);
                  }
                });
              }}
              className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
              style={{ background: ACCENT }}
            >
              {vsBusy === o.symbol
                ? cp.running
                : fill(o.kind === "variant" ? cp.testOnSymbol : cp.testOriginalOnSymbol, { symbol: o.symbol })}
            </button>
          ))}
        </div>
      )}
      {step === "promote" && (
        <div className="space-y-2 text-sm text-slate-700">
          {!preview && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  setPreview(await apiGet<ChallengerPreview>(apiUrl, challengerPreviewPath(id), await getToken(), true));
                })
              }
              className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
              style={{ background: ACCENT }}
            >
              {busy ? cp.previewing : cp.preview}
            </button>
          )}
          {preview && (
            <>
              {preview.allowed ? (
                <p>{fill(cp.allowed, { symbols: qualifyingSymbolsText(preview.qualifying_symbols) || "—" })}</p>
              ) : (
                <div className="text-xs">
                  <p>{cp.refused}</p>
                  <ul className="mt-1 list-disc space-y-0.5 pl-5">
                    {preview.refusals.map((code) => (
                      <li key={code} title={code}>{reasonText(code)}</li>
                    ))}
                  </ul>
                </div>
              )}
              {(preview.validation_context?.holdout_independent === false ||
                s.validation.validation_context?.holdout_independent === false) && (
                <p className="text-xs text-slate-600">{cp.holdout}</p>
              )}
              {preview.allowed && !preview.can_promote && <p className="text-xs text-slate-600">{cp.notApprover}</p>}
              {preview.allowed && preview.can_promote && (
                <div className="flex flex-col gap-2">
                  <textarea
                    value={motivation}
                    onChange={(e) => setMotivation(e.target.value)}
                    placeholder={cp.motivation}
                    rows={2}
                    className="w-full rounded-lg border bg-white px-2.5 py-1.5 text-sm"
                    style={{ borderColor: BORDER }}
                  />
                  <button
                    type="button"
                    disabled={busy || motivation.trim().length < 10}
                    onClick={() =>
                      void run(async () => {
                        await labPost(`${apiUrl}${promoteChallengerPath(id)}`, await getToken(), {
                          motivation: motivation.trim(),
                          evidence_fingerprint: preview.evidence_fingerprint,
                        });
                        setMessage(cp.promoted);
                        setPreview(null);
                        onChanged();
                      })
                    }
                    className="self-start rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                    style={{ background: ACCENT }}
                  >
                    {busy ? cp.promoting : cp.promote}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}
      {message && <p className="mt-2 text-xs text-slate-700">{message}</p>}
    </div>
  );
}

function LabStrategyDetail({ s }: { s: LabStrategy }) {
  const t = useT();
  const ls = t.lab.strategy;
  const locale = useDateLocale();
  const o = s.origin;
  const unknown = ls.unknown;
  const date = (iso: string | null | undefined) =>
    iso ? new Date(iso).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" }) : unknown;
  const reason = (code: string) => {
    const { key, value } = splitReason(code);
    const template = (ls.enums.reason as Record<string, string>)[key];
    return template ? fill(template, { v: value ?? "" }) : humanize(code);
  };
  const source = o.source as { title?: string | null; url?: string | null; filename?: string | null } | null;
  const sourceText = source?.title || source?.filename || null;
  const link = hubLink(s);
  const outcomes = hubOutcomes(s);
  const classification = t.researchHub.batch.classification as Record<string, string>;
  const rows: { k: string; v: ReactNode }[] = [
    {
      k: ls.origin.createdBy,
      v: (
        <>
          {labelFor(ls.enums.creator, o.creator)}
          {o.creator_detail ? ` · ${labelFor(ls.enums.creatorDetail, o.creator_detail)}` : ""}
        </>
      ),
    },
    {
      k: ls.origin.source,
      v: (
        <>
          {labelFor(ls.enums.sourceKind, o.source_kind)}
          {sourceText ? ` · ${sourceText}` : ""}
          {source?.url && /^https?:\/\//.test(source.url) ? (
            <>
              {" · "}
              <a href={source.url} target="_blank" rel="noreferrer" className="underline" style={{ color: ACCENT }}>
                {source.url}
              </a>
            </>
          ) : null}
        </>
      ),
    },
    { k: ls.origin.hypothesis, v: o.hypothesis ?? unknown },
    ...(o.hypothesis_source ? [{ k: ls.origin.hypothesisSource, v: o.hypothesis_source }] : []),
    ...(o.parent_candidate_id ? [{ k: ls.origin.parent, v: <code>{o.parent_candidate_id}</code> }] : []),
    { k: ls.origin.created, v: date(o.created_at) },
    { k: ls.origin.runner, v: o.runner ? <code>{o.runner.script}</code> : unknown },
    {
      k: ls.origin.ruleDefinition,
      v: o.rule_definition
        ? [o.rule_definition.strategy_type, o.rule_definition.spec_version].filter(Boolean).join(" · ")
        : unknown,
    },
    ...(o.approved_by ? [{ k: ls.origin.approvedBy, v: labelFor(ls.enums.creator, o.approved_by) }] : []),
  ];
  const r = s.reusability;
  const paperRuntime =
    r.paper_runtime_compatible === null ? unknown : r.paper_runtime_compatible ? ls.reusability.yes : ls.reusability.no;
  return (
    <div className="space-y-4">
      {/* Origin */}
      <div>
        <Label>{ls.sections.origin}</Label>
        {s.candidate_id === null && <p className="mb-1 text-xs text-slate-500">{ls.origin.noCandidate}</p>}
        <dl className="grid grid-cols-1 gap-x-4 gap-y-1 text-xs sm:grid-cols-[max-content_1fr]">
          {rows.map((row) => (
            <div key={row.k} className="contents">
              <dt className="text-slate-500">{row.k}</dt>
              <dd className="min-w-0 break-words text-slate-700">{row.v}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-1 text-[11px] text-slate-400">
          {ls.origin.basis}: {o.basis.join(", ")}
        </p>
      </div>

      {/* Reusability: status and the backend's reasons */}
      <div>
        <Label>{ls.sections.reusability}</Label>
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <Chip tone={reusabilityTone(r.status)}>{labelFor(ls.enums.reusability, r.status)}</Chip>
          <span>{fill(ls.reusability.paperRuntime, { v: paperRuntime })}</span>
          {s.candidate_status && <span>{fill(ls.reusability.candidateStatus, { status: humanize(s.candidate_status) })}</span>}
          {s.challenger && (
            <span>
              {fill(ls.reusability.challenger, {
                version: s.challenger.strategy_version ?? "—",
                event: humanize(s.challenger.promotion_decision ?? s.challenger.latest_event),
              })}
            </span>
          )}
        </div>
        {/* Tested only in the Research Hub: no full candidate validation, so
            the outcome comes from the Hub tests (row chips and below). */}
        {outcomes.length > 0 && (s.candidate_status === "draft" || s.candidate_status === null) && (
          <p className="mt-1 text-xs text-slate-600">{ls.hubOutcome.noFullValidation}</p>
        )}
        {r.reasons.length > 0 && (
          <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-xs text-slate-600">
            {r.reasons.map((code) => (
              <li key={code} title={code}>{reason(code)}</li>
            ))}
          </ul>
        )}
        <p className="mt-1.5 text-[11px] text-slate-400">{ls.reusability.paperNote}</p>
      </div>

      {/* Research Hub: links only; tests and approvals stay in the Hub */}
      <div>
        <Label>{ls.sections.researchHub}</Label>
        {outcomes.length > 0 && (
          <ul className="mb-2 space-y-1 text-xs text-slate-600">
            {outcomes.map((b) => (
              <li key={b.batch_id} className="flex flex-wrap items-center gap-2">
                <Chip tone={hubOutcomeTone(b.classification)}>{b.symbol ?? "—"}</Chip>
                <span>{b.classification ? (classification[b.classification] ?? b.classification) : "—"}</span>
                <span className="text-slate-500">
                  {fill(ls.hubOutcome.detail, {
                    generation: b.generation,
                    blocks: b.development_blocks.join("–") || "—",
                  })}
                </span>
              </li>
            ))}
          </ul>
        )}
        {link.kind === "jobs" && (
          <div className="flex flex-wrap gap-2">
            {link.jobs.map((job) => (
              <button
                key={job.id}
                type="button"
                onClick={() => openInResearchHub({ job: job.id })}
                className="rounded-lg border px-2.5 py-1 text-left text-xs hover:bg-black/[0.03]"
                style={{ borderColor: BORDER, background: SURFACE }}
                title={job.id}
              >
                <span className="font-medium" style={{ color: ACCENT }}>{ls.hub.openJob}</span>
                <span className="ml-1.5 text-slate-500">
                  {fill(ls.hub.jobLine, { status: humanize(job.status), symbols: job.symbols.join(", ") })}
                  {job.step !== null && job.step !== undefined ? ` · ${fill(ls.hub.step, { n: job.step })}` : ""}
                </span>
              </button>
            ))}
          </div>
        )}
        {link.kind === "profile" && s.research_hub.profile && (
          <div className="space-y-1 text-xs text-slate-600">
            <p>
              {link.exact
                ? ls.hub.noTest
                : fill(ls.hub.otherVersion, { spec: s.research_hub.profile.spec_version })}
            </p>
            <button
              type="button"
              onClick={() => openInResearchHub({ profile: link.profileKey })}
              className="rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-black/[0.03]"
              style={{ borderColor: BORDER, background: SURFACE, color: ACCENT }}
            >
              {fill(ls.hub.openProfile, { label: s.research_hub.profile.label })}
            </button>
          </div>
        )}
        {link.kind === "none" && <p className="text-xs text-slate-600">{ls.hub.none}</p>}
        {link.kind === "unavailable" && <p className="text-xs text-slate-600">{ls.hub.unavailable}</p>}
        <p className="mt-1 text-[11px] text-slate-400">{ls.hub.note}</p>
      </div>

      {/* Test history: every saved run of this strategy, newest first */}
      <div>
        <Label>{ls.sections.history}</Label>
        <p className="mb-1.5 text-xs text-slate-500">
          {s.history.run_count === 0
            ? ls.history.noRuns
            : s.history.single_run
              ? ls.history.oneRun
              : fill(ls.history.manyRuns, { n: s.history.run_count, symbols: s.history.symbols.join(", ") })}
        </p>
        <div className="space-y-1.5">
          {s.history.runs.map((run) => (
            <LabRunRow key={run.id} run={run} />
          ))}
        </div>
      </div>
    </div>
  );
}

function LabRunRow({ run }: { run: LabRun }) {
  const t = useT();
  const ls = t.lab.strategy;
  const locale = useDateLocale();
  const tested = run.created_at
    ? new Date(run.created_at).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" })
    : ls.unknown;
  const failed = run.status === "failed" || run.status === "interrupted";
  const tone: ChipTone =
    run.evidence_level === "REJECTED" || failed ? "neg" : run.status === "running" ? "accent" : "neutral";
  const change = run.parameter_overrides
    ? Object.entries(run.parameter_overrides).map(([k, v]) => `${k}=${v}`).join(", ")
    : null;
  const meta = [
    fill(ls.history.tested, { date: tested }),
    run.experiment_number ? fill(ls.run, { n: run.experiment_number }) : null,
    run.spec_version,
    change ? fill(ls.history.change, { change }) : null,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <Expandable
      card
      // Stacked like the strategy card: run identity + status, one meta line,
      // then the metrics at full width. Nothing wide goes in the `right` slot:
      // it does not shrink and would squeeze the text into a narrow column.
      title={
        <span className="flex w-full min-w-0 flex-col gap-1.5">
          <span className="flex min-w-0 items-center gap-2">
            <span className="min-w-0 flex-1 truncate text-xs font-semibold text-slate-800" title={run.name}>
              {[run.symbol, timeframeLabel(run.timeframe_minutes) ?? ls.unknown, periodLabel(run) ?? ls.unknown].join(" · ")}
            </span>
            <span className="shrink-0">
              <Chip tone={tone}>{(run.evidence_level ?? run.status).toLowerCase()}</Chip>
            </span>
          </span>
          <span className="block break-words text-[11px] leading-snug text-slate-500">{meta}</span>
          <RunMetrics run={run} />
        </span>
      }
    >
      {run.rejection_reason && (
        <p className="mb-2 text-xs" style={{ color: NEG }}>
          {fill(ls.history.rejected, { reason: humanize(run.rejection_reason) })}
        </p>
      )}
      {run.error_reason && (
        <p className="mb-2 text-xs" style={{ color: NEG }}>
          {fill(ls.history.failed, { reason: run.error_reason })}
        </p>
      )}
      <StrategyDetail s={runAsStrategyRow(run)} />
    </Expandable>
  );
}

/** Strategy Lab + Champion & shadows, then `beforeChallengers`, then Challengers. */
/** Strategy Lab tile (strategy library, A/B experiments, indicator
 *  stability). Champion & shadows and Challengers are ChampionChallengersTiles,
 *  placed separately on the page. */
export function StrategyLabTile({
  apiUrl,
  maxH,
  className = "md:col-span-6 xl:col-span-6",
}: {
  apiUrl: string;
  maxH?: number;
  className?: string;
}) {
  const t = useT();
  // Strategy Lab: one entry per strategy with every run, one request per
  // server page (GET /v1/research/strategies).
  const [labOffset, setLabOffset] = useState(0);
  // The library lists tested strategies only; never-tested research ideas
  // have their own view (GET /v1/research/strategy-ideas).
  const [labView, setLabView] = useState<"tested" | "passed" | "ideas" | "archived">("tested");
  const strategies = useLoad([apiUrl, labOffset, labView], async (getToken, force) => {
    const token = await getToken();
    return apiGet<LabPage>(
      apiUrl,
      strategiesPath(labOffset, false, STRATEGY_LAB_PAGE_SIZE, labView === "archived", false, labView === "passed"),
      token,
      force,
    );
  });
  // No polling: re-read when the Research Hub sees a test finish, so its
  // new figures, graph and outcome show up then.
  const reloadStrategies = useRef(strategies.reload);
  reloadStrategies.current = strategies.reload;
  useEffect(() => {
    const reload = () => reloadStrategies.current();
    window.addEventListener(TEST_FINISHED_EVENT, reload);
    return () => window.removeEventListener(TEST_FINISHED_EVENT, reload);
  }, []);
  const archiveToken = useToken();
  const [archiveDialog, askArchive] = useDialog();
  const [archiveMessage, setArchiveMessage] = useState<string | null>(null);
  const redRows = (strategies.data?.strategies ?? []).filter(archiveSuggested);
  const archiveAllRed = async () => {
    const answer = await askArchive({
      message: fill(t.lab.strategy.archive.confirmAll, { n: redRows.length }),
      confirmLabel: t.lab.strategy.archive.archive,
    });
    if (answer === null) return;
    const token = await archiveToken();
    let done = 0;
    for (const row of redRows) {
      if (!row.candidate_id) continue;
      try {
        await labPost(`${apiUrl}${archivePath(row.candidate_id)}`, token);
        done += 1;
      } catch {
        // Refused (e.g. a test started meanwhile): it stays in the list.
      }
    }
    setArchiveMessage(fill(t.lab.strategy.archive.done, { n: done }));
    strategies.reload();
  };
  const labRows = strategies.data?.strategies ?? [];
  const labTotal = strategies.data?.total ?? 0;

  const ab = useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const res = await apiGet<{ experiments: PaperExperiment[] }>(apiUrl, "/v1/research/paper-experiments?limit=50", token, force);
    return (res.experiments ?? []).slice(0, 3);
  });

  const stability = useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const active = await apiGet<{ symbols: string[] }>(
      apiUrl, "/v1/market-data/active", token, force,
    ).catch(() => ({ symbols: ["BTC/USD", "ETH/USD"] }));
    const symbols = active.symbols;
    const rows = await Promise.all(
      symbols.map((symbol) =>
        apiGet<IndicatorStabilityResult>(
          apiUrl,
          `/v1/research/indicator-stability?symbol=${encodeURIComponent(symbol)}&interval_minutes=60`,
          token,
          force,
        ).catch(() => null),
      ),
    );
    return rows.filter((row): row is IndicatorStabilityResult => row !== null);
  });

  const ch = useChallengers(apiUrl);
  const [strategyOpen, toggleStrategy] = usePersistentOpen("strategy-lab-open");
  const latestChampion = ch.data?.history?.[0] ?? null;

  return (
    <>
      {/* STRATEGY LAB — with sparklines */}
      <Tile
        id="sg-strategy"
        className={`@container ${className}${strategyOpen ? "" : " self-start"}`}
        maxH={strategyOpen ? maxH : undefined}
      >
        <div className={stickyHeader(strategyOpen, "mb-3 pb-3")} style={{ background: SURFACE }}>
          <CollapsibleHeader
            open={strategyOpen}
            onToggle={toggleStrategy}
            title="Strategy Lab"
            titleExtra={
            /* Soft refresh: the current rows stay visible until the reload lands. */
            <button
              type="button"
              onClick={strategies.reload}
              disabled={strategies.refreshing}
              title={t.lab.strategy.refresh}
              aria-label={t.lab.strategy.refresh}
              className="inline-flex h-7 w-7 items-center justify-center rounded-md transition-colors hover:bg-black/[0.05] disabled:opacity-60"
              style={{ color: ACCENT }}
            >
              <svg
                viewBox="0 0 16 16"
                className={`h-3.5 w-3.5 ${strategies.refreshing ? "animate-spin" : ""}`}
                fill="none"
                stroke="currentColor"
                strokeWidth={1.6}
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden
              >
                <path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9" />
                <path d="M13.5 2.5v3h-3" />
              </svg>
            </button>
            }
            right={
              latestChampion && (
                <span className="max-w-[60%] truncate" title={`${latestChampion.lineage} ${latestChampion.strategy_version}`}>
                  <Chip tone="accent">champion {latestChampion.lineage}</Chip>
                </span>
              )
            }
          />
        </div>
        {strategyOpen && (
        <>
        {/* Filter tabs ("Alla" + steps) at the top; the strategy library
            follows, and the AI research workflow (the proposals the tabs
            filter) sits below the library. */}
        <div className="mb-2">
          <Label>{t.lab.workflow.library}</Label>
          <p className="mt-0.5 text-xs text-slate-500">{t.lab.workflow.libraryHint}</p>
        </div>
        <div role="tablist" className="mb-2 inline-flex rounded-lg border p-0.5 text-xs" style={{ borderColor: BORDER }}>
          {(["tested", "passed", "ideas", "archived"] as const).map((view) => (
            <button
              key={view}
              type="button"
              role="tab"
              aria-selected={labView === view}
              onClick={() => {
                setLabView(view);
                setLabOffset(0);
                setArchiveMessage(null);
              }}
              className="rounded-md px-2.5 py-1 font-medium transition-colors"
              style={{
                background: labView === view ? ACCENT : "transparent",
                color: labView === view ? "#ffffff" : "#475569",
              }}
            >
              {t.lab.strategy.view[view]}
            </button>
          ))}
        </div>
        {archiveDialog}
        {labView === "ideas" ? (
          <StrategyIdeasList apiUrl={apiUrl} />
        ) : (
        <>
        {labView === "archived" && <p className="mb-2 text-xs text-slate-500">{t.lab.strategy.archive.hint}</p>}
        {labView === "passed" && <p className="mb-2 text-xs text-slate-500">{t.lab.strategy.passed.hint}</p>}
        {labView === "tested" && redRows.length > 0 && (
          <button
            type="button"
            onClick={() => void archiveAllRed()}
            className="mb-2 ml-2 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-black/[0.03]"
            style={{ borderColor: BORDER, color: NEG }}
          >
            {fill(t.lab.strategy.archive.all, { n: redRows.length })}
          </button>
        )}
        {archiveMessage && <p className="mb-2 text-xs text-slate-600">{archiveMessage}</p>}
        <div className="space-y-2">
          {labRows.length === 0 ? (
            <Status s={strategies} empty={t.lab.strategy.empty} />
          ) : (
            labRows.map((s) => <LabStrategyRow key={s.id} s={s} apiUrl={apiUrl} onDeleted={strategies.reload} />)
          )}
        </div>
        {labTotal > STRATEGY_LAB_PAGE_SIZE && (
          <div className="mt-2 flex items-center justify-end gap-2 text-xs text-slate-500">
            <span className="tabular-nums">
              {fill(t.lab.strategy.page, {
                from: labOffset + 1,
                to: Math.min(labOffset + labRows.length, labTotal),
                total: labTotal,
              })}
            </span>
            <button
              type="button"
              disabled={labOffset === 0 || strategies.loading}
              onClick={() => setLabOffset(Math.max(0, labOffset - STRATEGY_LAB_PAGE_SIZE))}
              className="rounded-md px-2 py-1 hover:bg-black/[0.05] disabled:opacity-40"
            >
              {t.lab.strategy.prev}
            </button>
            <button
              type="button"
              disabled={!strategies.data?.has_more || strategies.loading}
              onClick={() => setLabOffset(labOffset + STRATEGY_LAB_PAGE_SIZE)}
              className="rounded-md px-2 py-1 hover:bg-black/[0.05] disabled:opacity-40"
            >
              {t.lab.strategy.next}
            </button>
          </div>
        )}
        {labView === "tested" && <RunsWithoutStrategy apiUrl={apiUrl} />}
        </>
        )}


        {/* A/B experiments */}
        <div className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <Label>{t.lab.ab.title}</Label>
            <Chip tone="neutral">{t.lab.ab.observationOnly}</Chip>
          </div>
          <div className="space-y-3">
            {(ab.data ?? []).length === 0 ? (
              <Status s={ab} empty={t.lab.ab.empty} />
            ) : (
              (ab.data ?? []).map((ex) => {
                const vm = (k: string) => ex.variant_metrics.find((v) => v.variant_key === k);
                const control = vm("control") ?? ex.variant_metrics[0];
                const treatment = vm("treatment") ?? ex.variant_metrics[1];
                const params = (k: string) => {
                  const p = ex.variants.find((v) => v.key === k)?.parameters;
                  return p && Object.keys(p).length ? Object.entries(p).map(([a, b]) => `${a}=${String(b)}`).join(", ") : k;
                };
                if (!control || !treatment) return null;
                const n = (v: number | string | null) => num(v) ?? 0;
                const rows = [
                  { k: "Trading PnL", label: t.lab.ab.rows.tradingPnl, c:usd(n(control.net_trade_pnl_usd), 1), t: usd(n(treatment.net_trade_pnl_usd), 1), cv: n(control.net_trade_pnl_usd), tv: n(treatment.net_trade_pnl_usd) },
                  { k: "Win rate", label: t.lab.ab.rows.winRate, c:`${n(control.win_rate_pct).toFixed(1)}%`, t: `${n(treatment.win_rate_pct).toFixed(1)}%`, cv: 0, tv: 0 },
                  { k: "Mean net", label: t.lab.ab.rows.meanNet, c:pct(n(control.mean_net_return_pct), 2), t: pct(n(treatment.mean_net_return_pct), 2), cv: 0, tv: 0 },
                  { k: "Fees / slip", label: t.lab.ab.rows.feesSlip, c:`${usd(n(control.exchange_fee_usd), 1)} / ${usd(n(control.slippage_cost_usd), 1)}`, t: `${usd(n(treatment.exchange_fee_usd), 1)} / ${usd(n(treatment.slippage_cost_usd), 1)}`, cv: 0, tv: 0 },
                  { k: "MFE / MAE", label: t.lab.ab.rows.mfeMae, c:`${pct(n(control.mean_mfe_pct), 2)} / ${pct(n(control.mean_mae_pct), 2)}`, t: `${pct(n(treatment.mean_mfe_pct), 2)} / ${pct(n(treatment.mean_mae_pct), 2)}`, cv: 0, tv: 0 },
                  { k: "Assign / expo / out", label: t.lab.ab.rows.assignExpoOut, c:`${control.assignments}/${control.exposures}/${control.outcomes}`, t: `${treatment.assignments}/${treatment.exposures}/${treatment.outcomes}`, cv: 0, tv: 0 },
                ];
                return (
                  <div key={ex.id} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-800">{ex.name}</span>
                      <Chip tone={ex.status.toUpperCase() === "RUNNING" ? "accent" : "neutral"}>{ex.status.toLowerCase()}</Chip>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">{ex.hypothesis}</p>
                    <p className="mt-0.5 text-xs text-slate-400">{fill(t.lab.ab.fingerprint, { fp: ex.definition_fingerprint.slice(0, 8) })}</p>
                    <table className="mt-2 w-full text-xs">
                      <thead>
                        <tr className="text-slate-500">
                          <th className="pb-1 text-left font-medium">{t.lab.ab.metric}</th>
                          <th className="pb-1 text-right font-medium">{fill(t.lab.ab.control, { p: params(control.variant_key) })}</th>
                          <th className="pb-1 text-right font-medium">{fill(t.lab.ab.treatment, { p: params(treatment.variant_key) })}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((m) => {
                          const primary = m.k === "Economic PnL";
                          const winner = m.cv === m.tv ? null : m.tv > m.cv ? "t" : "c";
                          return (
                            <tr key={m.k} className={primary ? "font-semibold" : ""}>
                              <td className="py-0.5 text-slate-700">{m.label}</td>
                              <td className="py-0.5 text-right tabular-nums" style={{ color: primary && winner === "c" ? POS : "#64748b" }}>{m.c}</td>
                              <td className="py-0.5 text-right tabular-nums" style={{ color: primary ? (winner === "t" ? POS : "#64748b") : "#475569" }}>{m.t}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                );
              })
            )}
          </div>
        </div>

        <div className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <Label>{t.lab.stability.title}</Label>
            <Chip tone="neutral">{t.lab.observational}</Chip>
          </div>
          {(stability.data ?? []).length === 0 ? (
            <Status s={stability} empty={t.lab.stability.empty} />
          ) : (
            <div className="space-y-2">
              {(stability.data ?? []).map((row) => {
                const tone: ChipTone =
                  row.status === "PASS" ? "pos" : row.status === "FAIL" ? "neg" : "warn";
                const affected = row.indicators
                  .filter((item) => item.status !== "PASS")
                  .sort((a, b) => b.max_drift - a.max_drift);
                const worst = affected[0] ?? row.indicators.slice().sort((a, b) => b.max_drift - a.max_drift)[0];
                return (
                  <Expandable
                    key={`${row.symbol}-${row.interval_minutes}`}
                    title={
                      <>
                        <span className="text-sm font-medium text-slate-800">{row.symbol} · {fill(t.lab.minutes, { n: row.interval_minutes })}</span>
                        <Chip tone={tone}>{labelFor(t.lab.enums.stabilityStatus, row.status).toLowerCase()}</Chip>
                      </>
                    }
                    right={
                      <span className="text-xs tabular-nums text-slate-500">
                        {worst ? fill(t.lab.stability.max, { indicator: worst.indicator, drift: worst.max_drift.toFixed(3) }) : "—"}
                      </span>
                    }
                  >
                    <div className="space-y-1.5">
                      {row.indicators.map((item) => (
                        <div key={item.indicator} className="flex items-center justify-between gap-3 text-xs">
                          <span className="text-slate-600">{item.indicator}</span>
                          <span className="flex items-center gap-2">
                            <span className="tabular-nums text-slate-500">
                              {fill(t.lab.stability.drift, {
                                drift: item.max_drift.toFixed(4),
                                unit: item.scale === "points" ? t.lab.stability.points : t.lab.stability.pctPx,
                              })}
                            </span>
                            <Chip tone={item.status === "PASS" ? "pos" : item.status === "FAIL" ? "neg" : "warn"}>
                              {labelFor(t.lab.enums.stabilityStatus, item.status).toLowerCase()}
                            </Chip>
                          </span>
                        </div>
                      ))}
                      <p className="pt-1 text-xs text-slate-400">
                        {t.lab.stability.footer}
                      </p>
                    </div>
                  </Expandable>
                );
              })}
            </div>
          )}
        </div>
        </>
        )}
      </Tile>
    </>
  );
}

/** Champion & shadows (one third) beside Challengers (two thirds). */
export function ChampionChallengersTiles({
  apiUrl,
  maxH,
}: {
  apiUrl: string;
  maxH: { champion?: number; challengers?: number };
}) {
  const t = useT();
  const ch = useChallengers(apiUrl);
  const [championOpen, toggleChampion] = usePersistentOpen("champion-open");
  const [challengersOpen, toggleChallengers] = usePersistentOpen("challengers-open");
  const latestChampion = ch.data?.history?.[0] ?? null;
  const challengers = ch.data?.challengers ?? [];
  const shadowed = challengers.filter((c) => c.paper_shadow_runs?.length > 0);
  // Display labels for gate decisions and challenger statuses (lower-case keys).
  const statusLabels: Record<string, string> = { ...t.lab.enums.challengerEvent, ...t.lab.enums.gateDecision };

  return (
    <>
      {/* CHAMPION & SHADOWS */}
      <Tile
        className={`md:col-span-6 xl:col-span-4${championOpen ? "" : " self-start"}`}
        maxH={championOpen ? maxH.champion : undefined}
      >
        <CollapsibleHeader open={championOpen} onToggle={toggleChampion} title="Champion & shadows" />
        {championOpen && (
        <>
        <ChampionHealthPanel apiUrl={apiUrl} />
        {latestChampion ? (
          <div className="mt-3 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
            <Label>{t.lab.champion.latestEvent}</Label>
            <p className="break-all text-sm font-semibold text-slate-800">
              {latestChampion.lineage} {latestChampion.strategy_version}
            </p>
            <p className="text-xs text-slate-500">
              {labelFor(t.lab.enums.championAction, latestChampion.action)} · {latestChampion.created_at.slice(0, 10)}
            </p>
          </div>
        ) : (
          <div className="mt-3">
            <Status s={ch} empty={t.lab.champion.empty} />
          </div>
        )}
        <div className="mt-3 space-y-2">
          {shadowed.map((c) => {
            const sh = shadowOf(c);
            const gate = gateOf(c);
            if (!sh) return null;
            const decision = gate?.decision.toLowerCase() ?? c.current_status;
            return (
              <div key={c.id}>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-slate-700">{c.strategy_version}</span>
                  <Chip tone={decision === "rejected" ? "neg" : decision === "promoted" ? "pos" : "neutral"}>
                    {labelFor(statusLabels, decision, "")}
                  </Chip>
                </div>
                {sh.hasResult ? (
                  <p className="text-xs tabular-nums text-slate-500">
                    {fill(t.lab.champion.champ, { v: sh.champ !== null ? `${sh.champ.toFixed(0)}%` : "—" })} · {t.lab.champion.chal}{" "}
                    <span style={{ color: sh.chal !== null && sh.champ !== null ? toneColor(sh.chal - sh.champ) : undefined }}>
                      {sh.chal !== null ? `${sh.chal.toFixed(0)}%` : "—"}
                    </span>{" "}
                    · {fill(t.lab.signals, { n: sh.signals ?? "—" })}
                  </p>
                ) : (
                  // While the shadow run is collecting observations there is no
                  // result yet: show how far it has come instead of dashes.
                  <div className="mt-1 space-y-1">
                    <Bar value={sh.progress} tone={ACCENT} />
                    <p className="text-xs tabular-nums text-slate-500">
                      {fill(t.lab.champion.inProgress, { n: sh.observations, target: sh.target })}
                    </p>
                  </div>
                )}
              </div>
            );
          })}
        </div>
        </>
        )}
      </Tile>

      {/* CHALLENGERS */}
      <Tile
        id="sg-challengers"
        className={`md:col-span-6 xl:col-span-8${challengersOpen ? "" : " self-start"}`}
        maxH={challengersOpen ? maxH.challengers : undefined}
      >
        <CollapsibleHeader
          open={challengersOpen}
          onToggle={toggleChallengers}
          title="Challengers"
          className={challengersOpen ? "mb-3" : ""}
          right={<Chip tone="neutral">{t.lab.observational}</Chip>}
        />
        {challengersOpen && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-2">
            {challengers.length === 0 ? (
              <Status s={ch} empty={t.lab.challengers.empty} />
            ) : (
              challengers.map((c) => {
                const sh = shadowOf(c);
                const gate = gateOf(c);
                const decision = gate?.decision ?? "";
                const gateTone: ChipTone = decision === "PROMOTED" ? "pos" : decision === "REJECTED" ? "neg" : "neutral";
                const qDelta = sh && sh.chal !== null && sh.champ !== null ? sh.chal - sh.champ : null;
                return (
                  <Expandable
                    key={c.id}
                    title={
                      <>
                        <span className="text-sm font-medium text-slate-800">{c.strategy_version}</span>
                        <Chip tone="neutral">{c.lineage}</Chip>
                      </>
                    }
                    right={<Chip tone={gateTone}>{labelFor(statusLabels, (decision || c.current_status).toLowerCase(), "").toLowerCase()}</Chip>}
                  >
                    <div className="space-y-3">
                      <p className="text-xs text-slate-500">
                        {fill(t.lab.challengers.sourceStatus, {
                          source: labelFor(t.lab.enums.sourceKind, c.source_kind),
                          status: labelFor(statusLabels, c.current_status),
                        })}
                      </p>
                      {sh && (
                        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
                          <div className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs tabular-nums text-slate-600">
                            <span>{fill(t.lab.champion.champ, { v: sh.champ !== null ? `${sh.champ.toFixed(1)}%` : "—" })}</span>
                            <span style={{ color: qDelta !== null ? toneColor(qDelta) : undefined }}>
                              {t.lab.champion.chal} {sh.chal !== null ? `${sh.chal.toFixed(1)}%` : "—"}
                              {qDelta !== null ? ` (${signPp(qDelta)})` : ""}
                            </span>
                            {sh.positive !== null && (
                              <span style={{ color: toneColor(sh.positive - 50) }}>{fill(t.lab.challengers.positive, { n: sh.positive.toFixed(1) })}</span>
                            )}
                            <span>{fill(t.lab.signals, { n: sh.signals ?? "—" })}</span>
                          </div>
                          <div className="flex items-center gap-2">
                            <Bar value={sh.progress} tone={sh.progress >= 100 ? POS : ACCENT} />
                            <span className="w-10 shrink-0 text-right text-xs tabular-nums text-slate-500">{Math.round(sh.progress)}%</span>
                          </div>
                        </div>
                      )}
                      {gate && (
                        <div>
                          <div className="mb-1 flex flex-wrap items-center gap-2">
                            <Label>Promotion gate</Label>
                            {gate.reasonCodes.map((rc) => (
                              <Chip key={rc} tone={decision === "PROMOTED" ? "pos" : "neutral"}>
                                {humanize(rc).toLowerCase()}
                              </Chip>
                            ))}
                          </div>
                          <div className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
                            {gate.checks.map((ck) => (
                              <div key={ck.name} className="flex items-center justify-between text-xs">
                                <span className="text-slate-600">{humanize(ck.name)}</span>
                                <span style={{ color: ck.pass ? POS : NEG }}>{ck.pass ? "✓" : "✗"}</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                      {c.events?.length > 0 && (
                        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
                          <Label>{t.lab.challengers.lifecycle}</Label>
                          <div className="mt-2">
                            <LifecycleTimeline
                              rows={c.events.slice(0, 6).map((e) => ({
                                label: labelFor(t.lab.enums.challengerEvent, e.event_type),
                                reason: labelFor(t.lab.enums.challengerReason, e.reason_code ?? ""),
                                at: e.created_at,
                              }))}
                            />
                          </div>
                        </div>
                      )}
                    </div>
                  </Expandable>
                );
              })
            )}
          </div>

          <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
            <Label>{t.lab.challengers.history}</Label>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-slate-500">
                    <th className="pb-1 text-left font-medium">{t.lab.challengers.version}</th>
                    <th className="pb-1 text-left font-medium">{t.lab.challengers.event}</th>
                    <th className="pb-1 text-left font-medium">{t.lab.challengers.at}</th>
                    <th className="pb-1 text-left font-medium">{t.lab.challengers.reason}</th>
                  </tr>
                </thead>
                <tbody>
                  {(ch.data?.history ?? []).slice(0, 10).map((h) => (
                    <tr key={h.id}>
                      <td className="py-0.5 font-medium text-slate-700 tabular-nums">{h.strategy_version}</td>
                      <td className="py-0.5">
                        <span style={{ color: h.action.includes("rollback") ? NEG : POS }}>{labelFor(t.lab.enums.championAction, h.action)}</span>
                      </td>
                      <td className="py-0.5 text-slate-500 tabular-nums">{h.created_at.slice(0, 10)}</td>
                      <td className="py-0.5 text-slate-500">{humanize(h.reason_code ?? "")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
        )}
      </Tile>
    </>
  );
}

/* ============================== learning ================================= */

type AnalysisSummary = {
  id: string;
  sample_size: number;
  created_at?: string;
  data_source?: string;
  symbol?: string | null;
  lineage?: string | null;
  features_tested?: number;
};

type RegimeSummary = {
  primary_regime?: string;
  volatility_state?: string;
  samples?: number;
  wins?: number;
  losses?: number;
  win_rate_pct?: string | number | null;
  mean_return_pct?: string | number | null;
  mean_mfe_pct?: string | number | null;
  mean_mae_pct?: string | number | null;
};

type AnalysisDetail = AnalysisSummary & {
  result_json?: {
    regime_summaries?: RegimeSummary[];
    failure_modes?: RegimeSummary[];
    cost_drag_attribution?: Record<string, string | number | null>;
    return_attribution?: Record<string, string | number | null>;
  };
};

type Finding = {
  id: number;
  feature_name: string;
  status: string;
  winner_samples: number;
  loser_samples: number;
  effect_size?: string | number | null;
  direction_consistency?: string | number | null;
  result_json?: {
    effectiveness?: {
      status?: string;
      rank_ic?: string | number | null;
      icir?: string | number | null;
      sample_count?: number;
    };
  };
};

type ResearchJob = {
  id: string;
  status: string;
  stage: string;
  progress_pct: number;
  error?: string | null;
  source_type?: string;
  source_url?: string | null;
  original_filename?: string | null;
  title?: string | null;
  created_at?: string;
  /** The research source the job reads; the delete removes the source. */
  source_id?: string | null;
  /** Operator delete decision (docs/deletion.md); absent on older APIs. */
  deletion?: Deletion;
  candidates?: Array<{
    id: string;
    status: string;
    strategy_type?: string;
    genome?: { rule_spec?: { direction?: string } };
    validation_summary?: {
      feature_gap?: { required_features?: string[] };
      feature_builder?: { status?: string; required_features_remaining?: string[] };
      challenger_eligibility?: { checks?: Record<string, { passed?: boolean }> };
    };
  }>;
};

/** Swedish 24h date + time, e.g. "7 okt 14:32" (adds the year when not current). */
function svDateTime(iso: string | null | undefined, locale: string = "sv-SE") {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return new Intl.DateTimeFormat(locale, {
    day: "numeric",
    month: "short",
    ...(sameYear ? {} : { year: "numeric" }),
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d);
}

// Stage keys in pipeline order; labels come from t.learning.ingestion.stages.
const STAGES = ["ingest", "transcribe", "detect_scenes", "analyze_visuals", "extract_rules", "backtest", "validate"] as const;
const STAGE_INDEX: Record<string, number> = {
  ingest: 0,
  transcribe: 1,
  detect_scenes: 2,
  analyze_visuals: 3,
  extract_rules: 4,
  backtest: 5,
  backtest_candidates: 5,
  validate: 6,
  candidate_validation: 6,
};
const DONE_STATUSES = ["completed", "done", "ready", "succeeded"];

const jobTitle = (j: ResearchJob, fallback: string) => j.title || j.original_filename || j.source_url || fallback;

/** Capability Center issues (shared by the tile and the Workers summary). */
export function useCapabilities(apiUrl: string) {
  return useLoad(
    [apiUrl],
    async (getToken, force) => apiGet<CapabilityPayload>(apiUrl, CAPABILITY_PATH, await getToken(), force),
    30_000,
  );
}

function useJobs(apiUrl: string) {
  return useLoad(
    [apiUrl],
    async (getToken, force) => {
      const res = await apiGet<{ enabled: boolean; jobs: ResearchJob[] }>(apiUrl, "/v1/research/jobs?limit=8", await getToken(), force);
      return res.jobs ?? [];
    },
    10_000,
  );
}

function IngestionJob({ job, apiUrl, onDeleted }: { job: ResearchJob; apiUrl: string; onDeleted: () => void }) {
  const t = useT();
  const getToken = useToken();
  const sourceId = job.source_id;
  const dateLocale = useDateLocale();
  const idx = STAGE_INDEX[job.stage] ?? -1;
  const finished = DONE_STATUSES.includes(job.status) || job.progress_pct >= 100;
  const stageColor = (i: number) => (finished || i < idx ? POS : i === idx ? ACCENT : "#cbd5e1");
  const cand = job.candidates?.[0];
  const vs = cand?.validation_summary;
  const required = vs?.feature_gap?.required_features ?? [];
  const gaps = vs?.feature_builder?.required_features_remaining ?? required;
  const failed = Object.entries(vs?.challenger_eligibility?.checks ?? {})
    .filter(([, v]) => v?.passed === false)
    .map(([k]) => k);
  const candTone: ChipTone = cand?.status === "blocked" || cand?.status === "rejected" ? "neg" : cand?.status === "pending" ? "neutral" : "pos";
  const [open, setOpen] = useState(false);
  const st = jobStatusStyle(job.status, finished);
  const stLabel = st.kind === "other" ? labelFor(t.learning.enums.jobStatus, job.status) : t.learning.ingestion.jobStatus[st.kind];
  const src = sourceStyle(job.source_type);
  const srcLabel =
    src.kind === "other" ? (job.source_type ? humanize(job.source_type) : t.learning.ingestion.sourceTypes.other) : t.learning.ingestion.sourceTypes[src.kind];
  const when = svDateTime(job.created_at, dateLocale);
  return (
    <div className="overflow-hidden rounded-xl border-l-4" style={{ background: SURFACE_ALT, borderLeftColor: src.fg }}>
      <button type="button" onClick={() => setOpen((o) => !o)} className="w-full p-3 text-left">
        <div className="flex items-start justify-between gap-2">
          <span className="flex min-w-0 items-start gap-2">
            <span className="min-w-0">
              <span className="block break-words text-sm font-medium text-slate-800">{jobTitle(job, t.learning.ingestion.sourceFallback)}</span>
              <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-slate-500">
                <span style={{ color: src.fg }}>{srcLabel}</span>
                {when && <span className="tabular-nums">{when}</span>}
              </span>
            </span>
          </span>
          <span className="flex shrink-0 items-center gap-2">
            <span className="whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium" style={{ background: st.bg, color: st.fg }}>
              {stLabel}
            </span>
            {sourceId && (
              <DeleteControl
                nested
                deletion={job.deletion}
                what={t.common.delete.what.source}
                onDelete={async () => {
                  await deleteRequest(`${apiUrl}${sourceDeletePath(sourceId)}`, await getToken(), t.common.delete);
                  onDeleted();
                }}
              />
            )}
            <span className="text-sm text-slate-500">{open ? "–" : "+"}</span>
          </span>
        </div>
        <div className="mt-2 flex items-center gap-2">
          <div className="h-1.5 w-full overflow-hidden rounded-full" style={{ background: SURFACE }}>
            <div className="h-full rounded-full" style={{ width: `${Math.max(0, Math.min(100, job.progress_pct))}%`, background: st.fg }} />
          </div>
          <span className="w-9 shrink-0 text-right text-xs tabular-nums text-slate-500">{Math.round(job.progress_pct)}%</span>
        </div>
      </button>
      {open && (
      <div className="space-y-3 px-3 pb-3">
        <div className="flex flex-wrap gap-x-3 gap-y-1">
          {STAGES.map((st, i) => (
            <span key={st} className="inline-flex items-center gap-1 text-xs text-slate-600">
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: stageColor(i) }} aria-hidden />
              {t.learning.ingestion.stages[st]}
            </span>
          ))}
        </div>
        {job.error && <p className="text-xs" style={{ color: NEG }}>{job.error}</p>}
        {cand && (
          <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
            <div className="mb-1 flex flex-wrap items-center gap-2">
              <Label>{t.learning.ingestion.candidate}</Label>
              <Chip tone={candTone}>{labelFor(t.learning.enums.candidateStatus, cand.status, "")}</Chip>
              {vs?.feature_builder?.status && (
                <Chip tone="neutral">{fill(t.learning.ingestion.builder, { status: humanize(vs.feature_builder.status) })}</Chip>
              )}
            </div>
            <p className="text-xs text-slate-600 tabular-nums">
              {humanize(cand.strategy_type)} · {cand.genome?.rule_spec?.direction ?? "—"}
            </p>
            {required.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {required.map((rf) => {
                  const gap = gaps.includes(rf);
                  return (
                    <span
                      key={rf}
                      className="inline-flex items-center rounded-full px-2 py-0.5 text-xs"
                      style={{ background: gap ? "#f6e8e8" : SURFACE_ALT, color: gap ? NEG : "#475569" }}
                    >
                      {gap ? "✗ " : "✓ "}
                      {humanize(rf)}
                    </span>
                  );
                })}
              </div>
            )}
            {failed.length > 0 && (
              <p className="mt-2 text-xs" style={{ color: NEG }}>
                {fill(t.learning.ingestion.failedChecks, { checks: failed.map(humanize).join(", ") })}
              </p>
            )}
          </div>
        )}
      </div>
      )}
    </div>
  );
}

/** Status colours for ingestion jobs: done green, running blue, failed red, queued grey. */
function jobStatusStyle(status: string, finished: boolean) {
  const v = status.toLowerCase();
  if (finished || DONE_STATUSES.includes(v)) return { kind: "done" as const, bg: "#e4f0ea", fg: POS };
  if (v === "failed" || v === "error" || v === "rejected") return { kind: "failed" as const, bg: "#f6e8e8", fg: NEG };
  if (v === "queued" || v === "pending") return { kind: "queued" as const, bg: "#eef1f4", fg: "#64748b" };
  return { kind: "other" as const, bg: "#e6eef6", fg: "#3f6f99" };
}

/** Source-type badge colours and icons. */
function sourceStyle(type: string | undefined) {
  const v = (type ?? "").toLowerCase();
  if (v.includes("youtube")) return { kind: "youtube" as const, icon: "▶", bg: "#f6e8e8", fg: "#b4473f" };
  if (v.includes("image")) return { kind: "image" as const, icon: "🖼", bg: "#efe8f6", fg: "#7a4fa3" };
  if (v.includes("text")) return { kind: "text" as const, icon: "✎", bg: "#e8edf2", fg: "#475569" };
  if (v.includes("url")) return { kind: "url" as const, icon: "🔗", bg: "#e2f1ef", fg: "#2f7a72" };
  if (v.includes("upload") || v.includes("video")) return { kind: "video" as const, icon: "🎬", bg: "#e6eef6", fg: "#3f6f99" };
  return { kind: "other" as const, icon: "•", bg: "#eef1f4", fg: "#64748b" };
}

// Stable form keys; labels come from t.learning.ingestion.sourceTypes.
const SOURCE_TYPES = ["youtube", "url", "file", "text"] as const;
type SourceType = (typeof SOURCE_TYPES)[number];
// Mirrors the video/image allow-lists and PDF support in backend research_ingestion.
const UPLOAD_ACCEPT = [
  ".mp4,.mov,.webm,.mkv,.m4v,video/mp4,video/quicktime,video/webm,video/x-matroska,video/x-m4v",
  ".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp",
  ".pdf,application/pdf,.epub,application/epub+zip",
].join(",");

/** Compact add-source form wired to the real upload / url endpoints. */
function AddSource({ apiUrl, onQueued }: { apiUrl: string; onQueued: () => void }) {
  const getToken = useToken();
  const t = useT();
  const [open, setOpen] = useState(false);
  const [type, setType] = useState<SourceType>("youtube");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const ready =
    type === "file"
      ? Boolean(file) || notes.trim().length > 0
      : type === "text"
      ? notes.trim().length > 0
      : url.trim().length > 0;

  async function submit() {
    if (!ready || busy) return;
    setBusy(true);
    setMsg(null);
    try {
      const token = await getToken();
      let res: Response;
      if (type === "file" || type === "text") {
        const body = new FormData();
        if (type === "file" && file) body.append("file", file);
        if (notes.trim()) body.append("notes", notes.trim());
        res = await fetch(`${apiUrl}/v1/research/sources/upload`, {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body,
        });
      } else {
        res = await fetch(`${apiUrl}/v1/research/sources/url`, {
          method: "POST",
          headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
          body: JSON.stringify({ url: url.trim() }),
        });
      }
      const payload = await res.json().catch(() => null);
      if (!res.ok) {
        const detail = payload?.detail;
        throw new Error(typeof detail === "string" && detail ? detail : t.learning.addSource.addFailed);
      }
      setUrl("");
      setFile(null);
      setNotes("");
      setMsg({ ok: true, text: t.learning.addSource.queued });
      onQueued();
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : t.learning.addSource.addFailed });
    } finally {
      setBusy(false);
    }
  }

  const placeholder = type === "youtube" ? t.learning.addSource.youtubePlaceholder : "https://…";

  return (
    <div className="mb-3 border-b pb-3" style={{ borderColor: BORDER }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between rounded-md px-1 py-1 text-sm transition-colors hover:bg-black/[0.03]"
        style={{ color: ACCENT }}
        aria-expanded={open}
      >
        <span className="font-medium">{t.learning.addSource.toggle}</span>
        <span className="text-xs" style={{ color: "#64748b" }}>{open ? "▾" : "▸"}</span>
      </button>

      {open && (
        <div className="mt-2 space-y-2 rounded-lg border p-2.5" style={{ background: SURFACE_ALT, borderColor: BORDER }}>
          <div className="flex items-center gap-1">
            {SOURCE_TYPES.map((key) => {
              const on = key === type;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setType(key)}
                  className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
                  style={{ background: on ? ACCENT : SURFACE, color: on ? "#ffffff" : "#64748b" }}
                >
                  {t.learning.ingestion.sourceTypes[key]}
                </button>
              );
            })}
          </div>

          {type === "text" ? (
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={4}
              placeholder={t.learning.addSource.textPlaceholder}
              className="w-full resize-y rounded-md border px-2.5 py-1.5 text-sm outline-none"
              style={{ background: SURFACE, borderColor: BORDER, color: "#334155" }}
            />
          ) : type === "file" ? (
            <>
              <input
                ref={fileRef}
                type="file"
                accept={UPLOAD_ACCEPT}
                className="hidden"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
              <button
                type="button"
                onClick={() => fileRef.current?.click()}
                className="rounded-md border px-2.5 py-1.5 text-sm transition-colors hover:bg-black/[0.03]"
                style={{ background: SURFACE, borderColor: BORDER, color: "#475569" }}
              >
                📎 {file ? file.name : t.learning.addSource.chooseFile}
              </button>
              <p className="text-xs" style={{ color: "#475569" }}>{t.learning.addSource.fileHint}</p>
              <textarea
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                rows={4}
                placeholder={t.learning.addSource.filePlaceholder}
                className="w-full resize-y rounded-md border px-2.5 py-1.5 text-sm outline-none"
                style={{ background: SURFACE, borderColor: BORDER, color: "#334155" }}
              />
            </>
          ) : (
            <input
              type="text"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder={placeholder}
              className="w-full rounded-md border px-2.5 py-1.5 text-sm outline-none"
              style={{ background: SURFACE, borderColor: BORDER, color: "#334155" }}
            />
          )}

          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={submit}
              disabled={!ready || busy}
              className="rounded-md px-3 py-1.5 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50"
              style={{ background: ACCENT }}
            >
              {busy ? t.learning.addSource.adding : t.learning.addSource.add}
            </button>
          </div>
          {msg && (
            <p className="text-xs" style={{ color: msg.ok ? POS : NEG }}>
              {msg.text}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/** Cost-drag + Research ingestion (the Capability center tile is
 *  CapabilityCenterTile in capability-center.tsx, rendered right after). */
export function LearningTiles({
  apiUrl,
  maxH,
}: {
  apiUrl: string;
  maxH: { ingestion?: number };
}) {
  const t = useT();
  const dateLocale = useDateLocale();
  const analysis = useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const list = await apiGet<{ analyses: AnalysisSummary[] }>(apiUrl, "/v1/learning/analyses?limit=20", token, force);
    const runs = list.analyses ?? [];
    const latest = runs[0];
    if (!latest) return null;
    // The newest runs can have no persisted findings; cost-drag reads the newest run that has some.
    let run = latest;
    for (const r of runs) {
      const f = await apiGet<{ findings: Finding[] }>(apiUrl, `/v1/learning/analyses/${r.id}/findings`, token, force)
        .then((x) => x.findings ?? [])
        .catch(() => [] as Finding[]);
      if (f.length > 0) {
        run = r;
        break;
      }
    }
    const detail = await apiGet<AnalysisDetail>(apiUrl, `/v1/learning/analyses/${run.id}`, token, force);
    return { detail, run, latest };
  });
  const jobs = useJobs(apiUrl);

  const a = analysis.data;
  const cdRaw = a?.detail.result_json?.cost_drag_attribution;
  const raRaw = a?.detail.result_json?.return_attribution;
  const cd = (k: string) => num(cdRaw?.[k] ?? null);
  const ra = (k: string) => num(raRaw?.[k] ?? null);
  const dragSteps = [
    { k: "market", label: t.learning.costDrag.steps.market, v: cd("mean_market_reference_return_pct") },
    { k: "slippage", label: t.learning.costDrag.steps.slippage, v: cd("mean_slippage_drag_pct") },
    { k: "fees", label: t.learning.costDrag.steps.fees, v: cd("mean_fee_drag_pct") },
    { k: "ai", label: t.learning.costDrag.steps.ai, v: cd("mean_ai_drag_pct") },
    { k: "economic", label: t.learning.costDrag.steps.economic, v: cd("mean_economic_return_pct") },
  ];
  const hasDrag = dragSteps.some((s) => s.v !== null);

  const [costDragOpen, toggleCostDrag] = usePersistentOpen("cost-drag-open");
  const [ingestionOpen, toggleIngestion] = usePersistentOpen("ingestion-open");

  // Closed tiles show only their header; self-start keeps a closed tile from
  // stretching to the height of open neighbours in the same grid row.
  const closedCls = (open: boolean) => (open ? "" : " self-start");

  return (
    <>
      {/* COST-DRAG ATTRIBUTION: no fixed height of its own; the grid row
          stretches it to the height of its neighbours (ingestion,
          capability). Closed, it shrinks to its header like the others. */}
      <Tile id="sg-cost-drag" className={`md:col-span-3 xl:col-span-4${closedCls(costDragOpen)}`}>

        <CollapsibleHeader open={costDragOpen} onToggle={toggleCostDrag} title={t.learning.costDrag.title} />
        {costDragOpen && (
        <>
        {!hasDrag ? (
          <div className="mt-3">
            <Status s={analysis} empty={t.learning.costDrag.empty} />
          </div>
        ) : (
          <>
            <div className="mt-3 flex items-stretch gap-1.5">
              {dragSteps.map((step, i) => {
                const isAnchor = i === 0 || i === dragSteps.length - 1;
                // Anchors are returns; the steps between are costs (drag),
                // shown as what they take away: −x%.
                const shown = step.v === null ? null : isAnchor ? step.v : -step.v;
                // Value and label inside one centred box (like the Capability
                // Center buckets). Neutral surface and border; colour only in
                // the value and a thin top accent (returns by sign, costs grey).
                const valueColor =
                  shown === null ? "#94a3b8" : isAnchor ? toneColor(shown) : shown < 0 ? "#a35d5d" : POS;
                const accent = shown === null || !isAnchor ? "#cbd5e1" : toneColor(shown);
                return (
                  <div
                    key={step.k}
                    className="flex min-w-0 flex-1 flex-col items-center justify-center rounded-lg border border-t-[3px] bg-white px-1 py-2 text-center"
                    style={{ borderColor: BORDER, borderTopColor: accent }}
                    title={step.label}
                  >
                    <span className="text-sm font-semibold leading-none tabular-nums" style={{ color: valueColor }}>
                      {shown === null ? "—" : `${shown > 0 ? "+" : shown < 0 ? "−" : ""}${Math.abs(shown).toFixed(2)}%`}
                    </span>
                    <span className="mt-1 w-full truncate text-[11px] text-slate-600">{step.label}</span>
                  </div>
                );
              })}
            </div>
            {dragSteps[0].v !== null && dragSteps[4].v !== null && (
              <p className="mt-2 text-xs text-slate-500">
                {fill(t.learning.costDrag.summaryPrefix, { market: dragSteps[0].v.toFixed(2) })}
                <span className="font-semibold" style={{ color: toneColor(dragSteps[4].v) }}>
                  {dragSteps[4].v.toFixed(2)}%
                </span>
                {t.learning.costDrag.summarySuffix}
              </p>
            )}
          </>
        )}

        {raRaw && (
          <div className="mt-4">
            <div className="mb-2 flex items-center justify-between">
              <Label>{t.learning.costDrag.returnAttribution}</Label>
              {ra("coverage_pct") !== null && (
                <span className="text-xs tabular-nums text-slate-500">
                  {fill(t.learning.costDrag.coverage, { n: ra("coverage_pct")!.toFixed(0) })}
                </span>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2">
              {[
                { k: "Raw", label: t.learning.costDrag.returns.raw, v: ra("mean_raw_return_pct") },
                { k: "Net", label: t.learning.costDrag.returns.net, v: ra("mean_net_return_pct") },
                { k: "Benchmark", label: t.learning.costDrag.returns.benchmark, v: ra("mean_benchmark_return_pct") },
                { k: "Excess", label: t.learning.costDrag.returns.excess, v: ra("mean_excess_return_pct") },
              ].map((x) => {
                // Same box style as the cost steps: neutral surface, colour
                // only in the value and the top accent (net/excess by sign).
                const signed = x.v !== null && (x.k === "Excess" || x.k === "Net");
                const color = x.v === null ? "#94a3b8" : signed ? toneColor(x.v) : "#334155";
                return (
                  <div
                    key={x.k}
                    className="flex min-w-0 flex-col items-center justify-center rounded-lg border border-t-[3px] bg-white px-1 py-2 text-center"
                    style={{ borderColor: BORDER, borderTopColor: signed ? color : "#cbd5e1" }}
                    title={x.label}
                  >
                    <span className="text-sm font-semibold leading-none tabular-nums" style={{ color }}>
                      {x.v !== null ? pct(x.v, 2) : "—"}
                    </span>
                    <span className="mt-1 w-full truncate text-[11px] text-slate-600">{x.label}</span>
                  </div>
                );
              })}
            </div>
            {ra("positive_excess_rate_pct") !== null && (
              <p className="mt-2 text-xs text-slate-500 tabular-nums">
                {t.learning.costDrag.positiveExcessRate}{" "}
                <span className="font-semibold" style={{ color: toneColor(ra("positive_excess_rate_pct")! - 50) }}>
                  {ra("positive_excess_rate_pct")!.toFixed(1)}%
                </span>
              </p>
            )}
          </div>
        )}

        </>
        )}
      </Tile>

      {/* RESEARCH INGESTION */}
      <Tile
        id="sg-ingestion"
        className={`md:col-span-3 xl:col-span-4${closedCls(ingestionOpen)}`}
        maxH={ingestionOpen ? maxH.ingestion : undefined}
      >
        {/* fixed header: title + add-source stay visible while the jobs scroll */}
        <div className={stickyHeader(ingestionOpen, "mb-3")} style={{ background: SURFACE }}>
          <CollapsibleHeader
            open={ingestionOpen}
            onToggle={toggleIngestion}
            title={t.learning.ingestion.title}
            className={ingestionOpen ? "mb-3" : ""}
            right={<Chip tone="neutral">{fill(t.learning.ingestion.jobs, { n: (jobs.data ?? []).length })}</Chip>}
          />
          {ingestionOpen && <AddSource apiUrl={apiUrl} onQueued={jobs.reload} />}
        </div>
        {ingestionOpen && (
          <div className="space-y-2">
            {(jobs.data ?? []).length === 0 ? (
              <Status s={jobs} empty={t.learning.ingestion.empty} />
            ) : (
              (jobs.data ?? []).map((job) => (
                <IngestionJob key={job.id} job={job} apiUrl={apiUrl} onDeleted={jobs.reload} />
              ))
            )}
          </div>
        )}
      </Tile>
    </>
  );
}

/* =========================== buy / sell signals ========================== */

// Used by the separate decision-history timeline.
const actionKind = (action: string): "buy" | "sell" | "hold" => {
  const normalized = action.toLowerCase();
  return normalized === "buy" || normalized === "sell" ? normalized : "hold";
};
const hhmm = (iso: string, locale = "sv-SE") =>
  new Date(iso).toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });

/* ====================== calibration + market regime ====================== */

type ReliabilityBin = { mean_confidence: string; observed_success_rate: string; sample_size: number };
type CalibrationScope = {
  scope_type?: string;
  scope_key?: Record<string, string>;
  sample_size: number;
  success_count: number;
  failure_count: number;
  class_support_sufficient: boolean;
  evidence_status: string;
  mean_confidence: string | null;
  observed_success_rate: string | null;
  brier_score: string | null;
  expected_calibration_error: string | null;
  reliability_bins: ReliabilityBin[];
};
type CalibrationRun = {
  created_at: string;
  observation_count: number;
  global: CalibrationScope;
  scopes: CalibrationScope[];
};

/** Tiny reliability diagram: predicted confidence (bars) vs observed rate (dots). */
function Reliability({ bins }: { bins: ReliabilityBin[] }) {
  const w = 84;
  const h = 26;
  if (bins.length === 0) return <span className="text-xs text-slate-400">—</span>;
  const n = bins.length;
  const bw = w / n;
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="overflow-visible">
      {bins.map((b, i) => {
        const conf = num(b.mean_confidence) ?? 0;
        const obs = num(b.observed_success_rate) ?? 0;
        const x = i * bw + bw * 0.2;
        const barW = bw * 0.6;
        return (
          <g key={i}>
            <rect x={x} y={h - conf * h} width={barW} height={conf * h} rx={1} fill={SURFACE_ALT} stroke={BORDER} strokeWidth={0.5} />
            <circle cx={x + barW / 2} cy={h - obs * h} r={1.8} fill={obs >= conf ? POS : NEG} />
          </g>
        );
      })}
    </svg>
  );
}

const scopeLabel = (s: CalibrationScope, allLabel: string) => {
  if (!s.scope_type) return allLabel;
  const key = s.scope_key ?? {};
  if (s.scope_type === "lineage") return key.lineage ?? "—";
  if (s.scope_type === "symbol") return key.symbol ?? "—";
  if (s.scope_type === "regime") return humanize(key.primary_regime);
  return humanize(s.scope_type);
};

/** Calibration table for the Edge & calibration tile (lineage + global scopes). */
export function CalibrationTable({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const s = useLoad([apiUrl], async (getToken, force) =>
    apiGet<CalibrationRun>(apiUrl, "/v1/learning/confidence-calibration/latest", await getToken(), force),
  );
  const run = s.data;
  if (!run) {
    return (
      <Empty>
        {s.loading
          ? t.learning.calibration.loading
          : s.error === "HTTP 404"
          ? t.learning.calibration.none
          : s.error
          ? fill(t.learning.calibration.unavailableWith, { error: s.error })
          : t.learning.calibration.unavailable}
      </Empty>
    );
  }
  const rows: CalibrationScope[] = [
    run.global,
    ...run.scopes.filter((x) => x.scope_type === "lineage"),
    ...run.scopes.filter((x) => x.scope_type === "regime"),
  ].filter((x) => x && x.sample_size > 0);

  return (
    <>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="text-xs uppercase tracking-wide text-slate-500">
              <th className="py-2 pr-3 text-left font-medium">{t.learning.calibration.cols.scope}</th>
              <th className="px-3 py-2 text-right font-medium">{t.learning.calibration.cols.samples}</th>
              <th className="px-3 py-2 text-right font-medium">{t.learning.calibration.cols.hitRate}</th>
              <th className="px-3 py-2 text-right font-medium">{t.learning.calibration.cols.meanConf}</th>
              <th className="px-3 py-2 text-right font-medium">{t.learning.calibration.cols.confGap}</th>
              <th className="px-3 py-2 text-right font-medium">{t.learning.calibration.cols.classSupport}</th>
              <th className="px-3 py-2 text-right font-medium">{t.learning.calibration.cols.brier}</th>
              <th className="px-3 py-2 text-right font-medium">{t.learning.calibration.cols.ece}</th>
              <th className="px-3 py-2 text-center font-medium">{t.learning.calibration.cols.reliability}</th>
              <th className="pl-3 py-2 text-right font-medium">{t.learning.calibration.cols.evidence}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const hit = num(r.observed_success_rate);
              const conf = num(r.mean_confidence);
              const gap = hit !== null && conf !== null ? (conf - hit) * 100 : null;
              const brier = num(r.brier_score);
              const ece = num(r.expected_calibration_error);
              return (
                <tr key={i} className="border-t" style={{ borderColor: BORDER }}>
                  <td className="py-2.5 pr-3 font-semibold text-slate-800">
                    {scopeLabel(r, t.learning.calibration.allAgents)}
                    {r.scope_type && r.scope_type !== "lineage" && (
                      <span className="block text-xs font-normal text-slate-500">
                        {labelFor(t.learning.enums.scopeType, r.scope_type)}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{r.sample_size}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-800">
                    {hit !== null ? `${(hit * 100).toFixed(1)}%` : "—"}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">
                    {conf !== null ? `${(conf * 100).toFixed(1)}%` : "—"}
                  </td>
                  <td
                    className="px-3 py-2.5 text-right tabular-nums"
                    style={{ color: gap === null ? "#94a3b8" : gap > 0 ? AMBER : POS }}
                    title={
                      gap !== null ? (gap > 0 ? t.learning.calibration.overConfident : t.learning.calibration.underConfident) : undefined
                    }
                  >
                    {gap !== null ? signPp(gap) : "—"}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-xs">
                    <span style={{ color: r.class_support_sufficient ? POS : AMBER }}>
                      {r.class_support_sufficient ? t.learning.calibration.supportOk : t.learning.calibration.supportThin}
                    </span>
                    <span className="block text-slate-400">
                      <span style={{ color: POS }}>{r.success_count}</span>/<span style={{ color: NEG }}>{r.failure_count}</span>
                    </span>
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{brier !== null ? brier.toFixed(3) : "—"}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">
                    {ece !== null ? `${(ece * 100).toFixed(1)}%` : "—"}
                  </td>
                  <td className="px-3 py-2.5 text-center">
                    <div className="inline-flex">
                      <Reliability bins={r.reliability_bins ?? []} />
                    </div>
                  </td>
                  <td className="pl-3 py-2.5 text-right">
                    <Chip tone={r.evidence_status === "OBSERVATIONAL" ? "neutral" : "neg"}>
                      {labelFor(t.learning.enums.calibrationEvidence, r.evidence_status).toLowerCase()}
                    </Chip>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs text-slate-500">
        {fill(t.learning.calibration.footnote, { n: run.observation_count, date: run.created_at.slice(0, 10) })}
      </p>
    </>
  );
}

/* ============================= champion health =========================== */

type ChampionHealth = {
  status: "HEALTHY" | "WATCH" | "DEGRADED" | "INSUFFICIENT_EVIDENCE" | "NO_CHAMPION" | string;
  sample_size: number;
  recent_sample_size: number;
  prior_sample_size: number;
  min_sample_size: number;
  recent_window: number;
  metrics?: {
    recent_mean_net_return_pct?: string | null;
    prior_mean_net_return_pct?: string | null;
    recent_vs_prior_return_delta_pct?: string | null;
    recent_mean_excess_return_pct?: string | null;
    recent_trade_pnl_usd?: string | null;
    recent_economic_pnl_after_ai_cost_usd?: string | null;
    recent_positive_return_rate?: string | null;
    max_consecutive_losses?: number | null;
  };
  reasons?: string[];
  champion?: { champion_since?: string | null; lineage?: string | null; strategy_version?: string | null } | null;
};

const HEALTH_TONE: Record<string, ChipTone> = {
  HEALTHY: "pos",
  WATCH: "warn",
  DEGRADED: "neg",
  INSUFFICIENT_EVIDENCE: "neutral",
  NO_CHAMPION: "neutral",
};

/** Forward-performance health of the active champion (advisory only). */
function ChampionHealthPanel({ apiUrl }: { apiUrl: string }) {
  const s = useLoad(
    [apiUrl],
    async (getToken, force) => apiGet<ChampionHealth>(apiUrl, "/v1/champion-health/current", await getToken(), force),
    60_000,
  );
  const t = useT();
  const tc = t.colony;
  const h = s.data;
  if (!h) {
    return (
      <div className="mt-3 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
        <Label>{tc.health.title}</Label>
        <p className="mt-1 text-xs text-slate-500">
          {s.loading ? t.common.loading : s.error ? fill(t.common.unavailableWith, { error: s.error }) : `${t.common.unavailable}.`}
        </p>
      </div>
    );
  }
  const m = h.metrics ?? {};
  const recent = num(m.recent_mean_net_return_pct ?? null);
  const prior = num(m.prior_mean_net_return_pct ?? null);
  const delta = num(m.recent_vs_prior_return_delta_pct ?? null);
  const excess = num(m.recent_mean_excess_return_pct ?? null);
  const tradePnl = num(m.recent_trade_pnl_usd ?? null);
  const posRate = num(m.recent_positive_return_rate ?? null);
  const streak = m.max_consecutive_losses ?? null;
  const evidencePct = Math.min(100, (h.sample_size / Math.max(1, h.min_sample_size)) * 100);

  return (
    <div className="mt-3 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
      <div className="flex items-center justify-between gap-2">
        <Label>{tc.health.title}</Label>
        <Chip tone={HEALTH_TONE[h.status] ?? "neutral"}>{labelFor(tc.enums.healthStatus, h.status).toLowerCase()}</Chip>
      </div>
      <p className="mt-1 text-xs tabular-nums text-slate-500">
        {fill(tc.health.window, { recent: h.recent_sample_size, window: h.recent_window, prior: h.prior_sample_size })}
      </p>

      {h.status === "INSUFFICIENT_EVIDENCE" && (
        <div className="mt-2 flex items-center gap-2">
          <Bar value={evidencePct} tone={ACCENT} />
          <span className="w-16 shrink-0 text-right text-xs tabular-nums text-slate-500">
            {h.sample_size}/{h.min_sample_size}
          </span>
        </div>
      )}

      <div className="mt-2 grid grid-cols-2 gap-2">
        <Stat k={tc.health.recentMean} v={recent !== null ? pct(recent, 2) : "—"} tone={recent !== null ? toneColor(recent) : undefined} />
        <Stat k={tc.health.priorMean} v={prior !== null ? pct(prior, 2) : "—"} />
        <Stat k={tc.health.deltaVsPrior} v={delta !== null ? signPp(delta, 2) : "—"} tone={delta !== null ? toneColor(delta) : undefined} />
        <Stat k={tc.health.excess} v={excess !== null ? pct(excess, 2) : "—"} tone={excess !== null ? toneColor(excess) : undefined} />
        <Stat k={tc.health.tradePnl} v={tradePnl !== null ? signUsd(tradePnl, 2) : "—"} tone={tradePnl !== null ? toneColor(tradePnl) : undefined} />
        <Stat k={tc.health.lossStreak} v={streak ?? "—"} tone={streak !== null && streak >= 5 ? NEG : undefined} />
      </div>

      {posRate !== null && (
        <div className="mt-2">
          <div className="mb-1 flex items-center justify-between text-xs">
            <span className="text-slate-500">{tc.health.positiveTrades}</span>
            <span className="tabular-nums text-slate-700">{Math.round(posRate * 100)}%</span>
          </div>
          <Bar value={posRate * 100} tone={posRate >= 0.5 ? POS : AMBER} />
        </div>
      )}

      {(h.reasons ?? []).length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {(h.reasons ?? []).map((r) => (
            <Chip key={r} tone={r === "forward_metrics_stable" ? "pos" : "neutral"}>
              {labelFor(tc.enums.healthReason, r)}
            </Chip>
          ))}
        </div>
      )}
      <p className="mt-2 text-xs text-slate-400">{tc.health.advisory}</p>
    </div>
  );
}

/* =========================== correlated exposure ========================= */

type CorrelatedExposure = {
  symbol: string;
  evaluated_at: string;
  context: {
    status?: string;
    correlation_threshold?: string | number | null;
    raw_total_exposure_usd?: string | number | null;
    effective_correlated_exposure_usd?: string | number | null;
    correlation_weighted_overlap_usd?: string | number | null;
    largest_correlated_cluster?: string[];
    largest_correlated_cluster_exposure_usd?: string | number | null;
    pairwise_correlations?: { left_symbol: string; right_symbol: string; correlation: string | number | null; overlap_count?: number }[];
  };
};

/** Hidden concentration: raw vs correlation-adjusted exposure from the latest risk evaluation. */
export function CorrelatedExposurePanel({ apiUrl }: { apiUrl: string }) {
  const s = useLoad(
    [apiUrl],
    async (getToken, force) =>
      apiGet<CorrelatedExposure>(apiUrl, "/v1/risk/correlated-exposure/latest", await getToken(), force),
    60_000,
  );
  const t = useT();
  const tc = t.colony;
  const d = s.data;
  if (!d) {
    return (
      <div className="mt-4 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
        <Label>{tc.exposure.title}</Label>
        <p className="mt-1 text-xs text-slate-500">
          {s.loading
            ? t.common.loading
            : s.error === "HTTP 404"
            ? tc.exposure.notEvaluated
            : s.error
            ? fill(t.common.unavailableWith, { error: s.error })
            : `${t.common.unavailable}.`}
        </p>
      </div>
    );
  }
  const c = d.context;
  const raw = num(c.raw_total_exposure_usd ?? null);
  const eff = num(c.effective_correlated_exposure_usd ?? null);
  const cluster = c.largest_correlated_cluster ?? [];
  const clusterUsd = num(c.largest_correlated_cluster_exposure_usd ?? null);
  const scale = Math.max(raw ?? 0, eff ?? 0, 1);
  const ready = c.status === "READY";
  return (
    <div className="mt-4 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
      <div className="flex items-center justify-between">
        <Label>{tc.exposure.title}</Label>
        <span className="flex items-center gap-2">
          <span className="text-xs tabular-nums text-slate-500">{d.evaluated_at.slice(0, 16).replace("T", " ")}</span>
          <Chip tone={ready ? "neutral" : "warn"}>{labelFor(tc.enums.exposureStatus, c.status).toLowerCase()}</Chip>
        </span>
      </div>
      {ready ? (
        <div className="mt-2 grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-2">
            {[
              { k: tc.exposure.raw, v: raw, tone: ACCENT },
              { k: tc.exposure.effective, v: eff, tone: eff !== null && raw !== null && eff > raw * 1.25 ? AMBER : ACCENT },
            ].map((r) => (
              <div key={r.k}>
                <div className="mb-1 flex items-center justify-between text-xs">
                  <span className="text-slate-600">{r.k}</span>
                  <span className="font-semibold tabular-nums text-slate-800">{r.v !== null ? usd(r.v, 2) : "—"}</span>
                </div>
                <Bar value={((r.v ?? 0) / scale) * 100} tone={r.tone} />
              </div>
            ))}
            {cluster.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                <span className="text-xs text-slate-500">{tc.exposure.largestCluster}</span>
                {cluster.map((sym) => (
                  <Chip key={sym} tone="accent">
                    {sym}
                  </Chip>
                ))}
                {clusterUsd !== null && <span className="text-xs tabular-nums text-slate-500">{usd(clusterUsd, 2)}</span>}
              </div>
            )}
          </div>
          <div>
            <p className="mb-1 text-xs text-slate-500">
              {fill(tc.exposure.correlationNote, { threshold: num(c.correlation_threshold ?? null)?.toFixed(2) ?? "0.70" })}
            </p>
            <div className="space-y-1.5">
              {(c.pairwise_correlations ?? []).map((p) => {
                const r = num(p.correlation ?? null) ?? 0;
                const w = Math.min(1, Math.abs(r)) * 50;
                return (
                  <div key={`${p.left_symbol}-${p.right_symbol}`} className="flex items-center gap-2 text-xs">
                    <span className="w-32 shrink-0 text-slate-700">
                      {p.left_symbol} ↔ {p.right_symbol}
                    </span>
                    <div className="relative h-2 flex-1 overflow-hidden rounded-full" style={{ background: SURFACE }}>
                      <div className="absolute inset-y-0 left-1/2 w-px" style={{ background: BORDER }} />
                      <div
                        className="absolute inset-y-0 rounded-full"
                        style={{ background: Math.abs(r) >= 0.7 ? AMBER : ACCENT, left: r >= 0 ? "50%" : `${50 - w}%`, width: `${w}%` }}
                      />
                    </div>
                    <span className="w-10 shrink-0 text-right tabular-nums text-slate-700">{r.toFixed(2)}</span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      ) : (
        <p className="mt-1 text-xs text-slate-500">
          {c.status === "INSUFFICIENT_SYMBOLS"
            ? tc.exposure.onlyOneSymbol
            : tc.exposure.notEnoughHistory}
          {raw !== null ? fill(tc.exposure.rawSuffix, { usd: usd(raw, 2) }) : ""}
        </p>
      )}
    </div>
  );
}

/* ============================ decision drill-down ======================== */

type Provenance = {
  decision: {
    id: string;
    lineage?: string | null;
    agent_number?: number | null;
    symbol: string;
    action: string;
    confidence?: string | number | null;
    strategy_score?: string | number | null;
    rationale_summary?: string | null;
    created_at: string;
  };
  risk?: {
    approved?: boolean;
    reason?: string;
    requested_notional_usd?: string | number | null;
    approved_notional_usd?: string | number | null;
    snapshot?: {
      market_reference_age_seconds?: string | number | null;
      entry_market_reference_max_age_seconds?: string | number | null;
    } | null;
  } | null;
  runtime_experience_recall?: {
    status?: string;
    candidate_count?: number;
    recalled_count?: number;
    recalled_outcomes?: {
      outcome_id: string;
      closed_at?: string | null;
      outcome?: string | null;
      net_return_pct?: string | number | null;
      entry_primary_regime?: string | null;
      matches?: { strategy_version?: boolean; genome_fingerprint?: boolean; primary_regime?: boolean };
    }[];
    summary?: { wins?: number; losses?: number; flats?: number; mean_net_return_pct?: string | number | null };
  } | null;
  runtime_intelligence?: {
    grounding?: {
      linked_output_count?: number;
      output_count?: number;
      explanation_sv?: string | null;
      outputs?: { role: string; provider?: string | null; model?: string | null; status: string; explanation_sv?: string | null }[];
    } | null;
  } | null;
  execution_order_events?: { status: string; occurred_at?: string | null; source?: string | null }[];
  integrity?: Record<string, boolean>;
};

// Second element is a key into t.colony.decision.integrity (resolved in the component).
const INTEGRITY_LABELS: [string, "intel" | "grounding" | "risk" | "recall" | "order" | "fill" | "trade" | "outcome"][] = [
  ["runtime_intelligence_linked", "intel"],
  ["ai_grounding_linked", "grounding"],
  ["risk_evaluation_linked", "risk"],
  ["experience_recall_linked", "recall"],
  ["execution_order_linked", "order"],
  ["execution_fill_linked", "fill"],
  ["trade_linked", "trade"],
  ["outcome_linked", "outcome"],
];

/** Read-only drill-down for one decision via /v1/decision-provenance/{id}. */
export function DecisionDetail({ apiUrl, decisionId, onClose }: { apiUrl: string; decisionId: string; onClose: () => void }) {
  const s = useLoad([apiUrl, decisionId], async (getToken, force) =>
    apiGet<Provenance>(apiUrl, `/v1/decision-provenance/${decisionId}`, await getToken(), force),
  );
  const t = useT();
  const p = s.data;
  return (
    <div>
      <div className="flex items-center justify-between">
        <span className="text-lg font-semibold text-slate-800">{t.colony.decision.title}</span>
        <button onClick={onClose} className="rounded-md px-2 py-0.5 text-xs text-slate-500 hover:bg-black/[0.04]">
          {t.colony.decision.close}
        </button>
      </div>
      {!p ? (
        <p className="mt-1 text-xs text-slate-500">
          {s.loading ? t.common.loading : s.error ? fill(t.common.unavailableWith, { error: s.error }) : `${t.common.unavailable}.`}
        </p>
      ) : (
        <DecisionDetailBody p={p} />
      )}
    </div>
  );
}

function DecisionDetailBody({ p }: { p: Provenance }) {
  const t = useT();
  const td = t.colony.decision;
  const te = t.colony.enums;
  const dateLocale = useDateLocale();
  const d = p.decision;
  const kind = actionKind(d.action);
  const conf = num(d.confidence ?? null);
  const score = num(d.strategy_score ?? null);
  const integ = p.integrity ?? {};
  const linked = INTEGRITY_LABELS.filter(([k]) => integ[k]).length;

  const risk = p.risk;
  const req = num(risk?.requested_notional_usd ?? null);
  const appr = num(risk?.approved_notional_usd ?? null);
  const age = num(risk?.snapshot?.market_reference_age_seconds ?? null);
  const maxAge = num(risk?.snapshot?.entry_market_reference_max_age_seconds ?? null);

  const rec = p.runtime_experience_recall;
  const sum = rec?.summary ?? {};
  const wins = sum.wins ?? 0;
  const losses = sum.losses ?? 0;
  const flats = sum.flats ?? 0;
  const tot = Math.max(1, wins + losses + flats);

  const g = p.runtime_intelligence?.grounding;
  const gLinked = g?.linked_output_count ?? 0;
  const gTotal = g?.output_count ?? 0;

  return (
    <div className="mt-2 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone={kind === "buy" ? "pos" : kind === "sell" ? "neg" : "neutral"}>{d.action}</Chip>
        <span className="text-sm font-semibold text-slate-800">{d.symbol}</span>
        <span className="text-xs tabular-nums text-slate-500">
          {d.lineage ?? "—"}
          {d.agent_number ? ` #${d.agent_number}` : ""} · {hhmm(d.created_at, dateLocale)}
        </span>
        {score !== null && (
          <span className="text-xs font-semibold tabular-nums" style={{ color: toneColor(score) }}>
            {fill(td.score, { score: `${score >= 0 ? "+" : ""}${score.toFixed(2)}` })}
          </span>
        )}
        {conf !== null && <span className="text-xs tabular-nums text-slate-500">{fill(td.conf, { n: Math.round(conf * 100) })}</span>}
      </div>
      {d.rationale_summary && <p className="text-xs text-slate-500">{d.rationale_summary}</p>}

      {/* integrity checklist */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        <Chip tone={linked >= 4 ? "pos" : "neutral"}>
          {fill(td.linked, { n: linked, total: INTEGRITY_LABELS.length })}
        </Chip>
        {INTEGRITY_LABELS.map(([k, label]) => (
          <span key={k} className="tabular-nums" style={{ color: integ[k] ? POS : "#94a3b8" }}>
            {integ[k] ? "✓" : "—"} {td.integrity[label]}
          </span>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {/* risk + freshness gate */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>{td.riskGate}</Label>
          {risk ? (
            <>
              <p className="mt-1 text-xs tabular-nums text-slate-700">
                {req !== null ? usd(req, 2) : "—"} → <span className="font-semibold">{appr !== null ? usd(appr, 2) : "—"}</span>
              </p>
              <p className="text-xs" style={{ color: risk.approved ? POS : NEG }}>
                {risk.approved ? td.approved : td.blocked} · {labelFor(te.riskReason, risk.reason)}
              </p>
              {age !== null && (
                <div className="mt-2">
                  <div className="mb-1 flex items-center justify-between text-xs">
                    <span className="text-slate-500">{td.quoteAge}</span>
                    <span className="tabular-nums" style={{ color: maxAge !== null && age > maxAge ? NEG : "#334155" }}>
                      {age.toFixed(1)}s{maxAge !== null ? ` / ${maxAge}s` : ""}
                    </span>
                  </div>
                  {maxAge !== null && <Bar value={(age / maxAge) * 100} tone={age > maxAge ? NEG : ACCENT} />}
                </div>
              )}
            </>
          ) : (
            <p className="mt-1 text-xs text-slate-500">{td.noRisk}</p>
          )}
        </div>

        {/* experience recall */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <div className="flex items-center justify-between">
            <Label>{td.experienceRecall}</Label>
            <span className="text-xs text-slate-500">{labelFor(te.recallStatus, rec?.status)}</span>
          </div>
          {(rec?.recalled_count ?? 0) > 0 ? (
            <>
              <div className="mt-2 flex h-2 w-full overflow-hidden rounded-full" style={{ background: BORDER }}>
                <div style={{ width: `${(wins / tot) * 100}%`, background: POS }} />
                <div style={{ width: `${(flats / tot) * 100}%`, background: "#cbd5e1" }} />
                <div style={{ width: `${(losses / tot) * 100}%`, background: NEG }} />
              </div>
              <p className="mt-1 text-xs tabular-nums text-slate-500">
                <span style={{ color: POS }}>{wins}{td.winAbbr}</span> · {flats}{td.flatAbbr} · <span style={{ color: NEG }}>{losses}{td.lossAbbr}</span>
                {num(sum.mean_net_return_pct ?? null) !== null && (
                  <> · {fill(td.mean, { v: pct(num(sum.mean_net_return_pct ?? null)!, 2) })}</>
                )}
              </p>
              <div className="mt-1.5 space-y-0.5">
                {(rec?.recalled_outcomes ?? []).map((o) => {
                  const r = num(o.net_return_pct ?? null);
                  return (
                    <div key={o.outcome_id} className="flex items-center justify-between text-xs tabular-nums">
                      <span className="text-slate-600">
                        {o.closed_at?.slice(5, 10) ?? "—"} · {humanize(o.entry_primary_regime)}
                        {o.matches?.strategy_version ? td.sameVersion : ""}
                      </span>
                      <span style={{ color: r !== null ? toneColor(r) : "#94a3b8" }}>{r !== null ? pct(r, 2) : "—"}</span>
                    </div>
                  );
                })}
              </div>
            </>
          ) : (
            <p className="mt-1 text-xs text-slate-500">{td.noRecall}</p>
          )}
        </div>

        {/* AI grounding + order lifecycle */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <div className="flex items-center justify-between">
            <Label>{td.aiGrounding}</Label>
            {gTotal > 0 && (
              <span className="text-xs font-semibold tabular-nums" style={{ color: gLinked === gTotal ? POS : AMBER }}>
                {gLinked}/{gTotal}
              </span>
            )}
          </div>
          {gTotal > 0 ? (
            <>
              <div className="mt-1">
                <Bar value={(gLinked / gTotal) * 100} tone={gLinked === gTotal ? POS : AMBER} />
              </div>
              <div className="mt-1.5 space-y-0.5">
                {(g?.outputs ?? []).map((o, i) => (
                  <div key={`${o.role}-${i}`} className="flex items-center justify-between gap-2 text-xs" title={o.explanation_sv ?? undefined}>
                    <span className="truncate text-slate-600">{labelFor(te.role, o.role)}</span>
                    <span style={{ color: o.status === "NOT_VERIFIABLE" ? AMBER : POS }}>{labelFor(te.groundingStatus, o.status).toLowerCase()}</span>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <p className="mt-1 text-xs text-slate-500">{td.noAi}</p>
          )}
          {(p.execution_order_events ?? []).length > 0 && (
            <div className="mt-2 border-t pt-2" style={{ borderColor: BORDER }}>
              <Label>{td.orderLifecycle}</Label>
              <div className="mt-1 flex flex-wrap items-center gap-1 text-xs">
                {(p.execution_order_events ?? []).map((e, i) => (
                  <span key={i} className="inline-flex items-center gap-1">
                    {i > 0 && <span className="text-slate-400">→</span>}
                    <Chip tone={e.status === "filled" ? "pos" : e.status === "rejected" || e.status === "cancelled" ? "neg" : "neutral"}>
                      {labelFor(te.orderStatus, e.status)}
                    </Chip>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
      <p className="text-xs text-slate-400">{td.footer}</p>
    </div>
  );
}

/* ============================== agent colony ============================= */

export type ColonyAgent = {
  id: string;
  agent_number: number;
  parent_id?: string | null;
  generation?: number;
  lineage: string;
  first_name?: string | null;
  last_name?: string | null;
  full_name?: string | null;
  provider?: string | null;
  model?: string | null;
  net_equity_usd: string;
  peak_net_equity_usd?: string;
  birth_capital_usd: string;
  status: string;
  trading_style?: string | null;
  reproduction_count?: number;
  cumulative_ai_cost_usd?: string | null;
  born_at?: string | null;
  lifecycle_state?: string | null;
  lifecycle_policy_version?: string | null;
  risk_policy_version?: string | null;
  current_drawdown_pct?: string | null;
  risk_multiplier?: string | null;
  completed_episodes?: number;
  reliable_lifecycle_episodes?: number;
  expectancy_r?: string | null;
  expectancy_r_10?: string | null;
  expectancy_r_20?: string | null;
  expectancy_r_40?: string | null;
  /** Mean net trade PnL (USD) of the same episodes as the R figures. */
  expectancy_usd_10?: string | null;
  expectancy_usd_20?: string | null;
  expectancy_usd_40?: string | null;
  probation_started_at?: string | null;
  retired_at?: string | null;
  death_reason?: string | null;
  reactivated_at?: string | null;
  execution_halted?: boolean;
  execution_halt_reason?: string | null;
  stalled?: boolean;
  latest_lifecycle_reason?: string | null;
  last_trade_at?: string | null;
  last_trade_side?: string | null;
  lifecycle_history?: Array<{ id: string; created_at: string; from_state: string | null; to_state: string; reason: string }>;
};

export type ColonyCapability = {
  lineage: string;
  status: "READY" | "CURRENTLY_UNREACHABLE" | "INCOMPATIBLE_WITH_RUNTIME" | string;
  reason: string;
  current_state_max_score?: number | null;
  entry_threshold?: number | null;
};

type ColonyFilter = "all" | "active" | "probation" | "retired";

// An operator pause (status "paused") keeps a v1 agent's lifecycle_state, e.g.
// ACTIVE; show the pause. A RETIRED agent is also "paused" and stays retired.
const agentState = (a: ColonyAgent) =>
  (a.status === "paused" && (a.lifecycle_state ?? "").toUpperCase() !== "RETIRED"
    ? "paused"
    : a.lifecycle_state ?? a.status ?? "unknown"
  ).toLowerCase();
// An operator-paused agent no longer trades and is not re-seeded, so it is
// shown like a retired one (dimmed, red chip, "Pensionerade" filter); the chip
// still says "paused" because its lifecycle_state is not RETIRED.
const isRetired = (a: ColonyAgent) =>
  ["dead", "retired", "terminal", "paused"].includes(agentState(a)) || a.status === "dead";

/** Capability lamps use clear traffic-light colours (not the muted text tones). */
const LAMP = { green: "#22c55e", yellow: "#facc15", red: "#ef4444", off: "#cbd5e1" };
// Labels are resolved in the components via t.colony.enums.capability.
const CAP_STYLE: Record<string, { color: string }> = {
  READY: { color: LAMP.green },
  CURRENTLY_UNREACHABLE: { color: LAMP.yellow },
  INCOMPATIBLE_WITH_RUNTIME: { color: LAMP.red },
};

function Lamp({ color, title, className = "" }: { color: string; title?: string; className?: string }) {
  return (
    <span
      className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${className}`}
      style={{ background: color, boxShadow: `0 0 0 2px ${color}33` }}
      title={title}
    />
  );
}

function relTime(
  iso: string | null | undefined,
  nowMs: number | null,
  units: { relMin: string; relHour: string; relDay: string },
) {
  if (!iso || nowMs === null) return "—";
  const m = Math.max(0, Math.round((nowMs - new Date(iso).getTime()) / 60000));
  if (m < 60) return fill(units.relMin, { n: m });
  const h = Math.round(m / 60);
  return h < 48 ? fill(units.relHour, { n: h }) : fill(units.relDay, { n: Math.round(h / 24) });
}

/** Agent colony: one card per agent (equity, P&L, risk, capability), click for lifecycle. */
export function ColonyTile({
  apiUrl,
  agents,
  capabilities,
  positions = [],
  maxH,
}: {
  apiUrl: string;
  agents: ColonyAgent[];
  capabilities: ColonyCapability[];
  /** The colony's open PAPER positions (overview); each card shows its agent's. */
  positions?: { agent_id: string; symbol: string }[];
  maxH?: number;
}) {
  const t = useT();
  const tt = t.colony.tile;
  const openBy = openSymbolsByAgent(positions);
  const te = t.colony.enums;
  const dateLocale = useDateLocale();
  const [open, toggleOpen] = usePersistentOpen("colony-open");
  const [filter, setFilter] = useState<ColonyFilter>("active");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // Soft refresh: re-fetch server data (overview) without reloading the page or losing UI state.
  const router = useRouter();
  const [refreshing, startRefresh] = useTransition();
  const [refreshedAt, setRefreshedAt] = useState<number | null>(null);
  const refresh = () =>
    startRefresh(() => {
      router.refresh();
      setRefreshedAt(Date.now());
    });
  const [nowMs, setNowMs] = useState<number | null>(null);
  useEffect(() => {
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const capBy = new Map(capabilities.map((c) => [c.lineage, c]));
  const counts = {
    all: agents.length,
    active: agents.filter((a) => agentState(a) === "active").length,
    probation: agents.filter((a) => agentState(a) === "probation").length,
    retired: agents.filter(isRetired).length,
  };
  const shown = agents
    .filter((a) =>
      filter === "all" ? true : filter === "retired" ? isRetired(a) : agentState(a) === filter,
    )
    .sort((x, y) => Number(isRetired(x)) - Number(isRetired(y)) || x.agent_number - y.agent_number);
  const selected = agents.find((a) => a.id === selectedId) ?? null;

  const filters: { k: ColonyFilter; label: string }[] = [
    { k: "all", label: tt.filters.all },
    { k: "active", label: tt.filters.active },
    { k: "probation", label: tt.filters.probation },
    { k: "retired", label: tt.filters.retired },
  ];

  return (
    <Tile id="sg-colony" className="md:col-span-6 xl:col-span-12" maxH={open ? maxH : undefined}>
      {/* Clicking the header opens or closes the tile, like the Strategy Advisor. */}
      <div
        className={`flex cursor-pointer flex-wrap items-center justify-between gap-2 ${
          open ? "sticky -top-5 z-10 -mx-5 -mt-5 mb-3 px-5 pb-3 pt-5" : ""
        }`}
        style={{ background: SURFACE }}
        onClick={toggleOpen}
      >
        <span className="flex items-center gap-2">
          <span
            role="button"
            tabIndex={0}
            aria-expanded={open}
            aria-controls="sg-colony-body"
            aria-label={open ? tt.collapse : tt.expand}
            title={open ? tt.collapse : tt.expand}
            className="inline-flex items-center gap-1.5 rounded-md focus-visible:outline focus-visible:outline-2"
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                toggleOpen();
              }
            }}
          >
            <TileTitle>{tt.title}</TileTitle>
            <CollapseChevron open={open} />
          </span>
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              refresh();
            }}
            disabled={refreshing}
            title={tt.refresh}
            aria-label={tt.refresh}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md transition-colors hover:bg-black/[0.05] disabled:opacity-60"
            style={{ color: ACCENT }}
          >
            <svg
              viewBox="0 0 16 16"
              className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
              fill="none"
              stroke="currentColor"
              strokeWidth={1.6}
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden
            >
              <path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9" />
              <path d="M13.5 2.5v3h-3" />
            </svg>
          </button>
          {refreshedAt !== null && !refreshing && (
            <span className="text-xs tabular-nums text-slate-400">
              {new Date(refreshedAt).toLocaleTimeString(dateLocale, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
            </span>
          )}
        </span>
        {open && (
          <div className="flex flex-wrap items-center gap-1" onClick={(event) => event.stopPropagation()}>
            {filters.map((f) => (
              <button
                key={f.k}
                type="button"
                onClick={() => setFilter(f.k)}
                className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
                style={{ background: filter === f.k ? ACCENT : SURFACE_ALT, color: filter === f.k ? "#fff" : "#64748b" }}
              >
                {f.label} <span className="tabular-nums opacity-80">{counts[f.k]}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {!open ? null : agents.length === 0 ? (
        <Empty>{tt.noAgents}</Empty>
      ) : (
        <>
          {selected && (
            <AgentModal onClose={() => setSelectedId(null)}>
              <ColonyAgentDetail key={selected.id} apiUrl={apiUrl} agent={selected} capability={capBy.get(selected.lineage)} onClose={() => setSelectedId(null)} />
            </AgentModal>
          )}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 2xl:grid-cols-6">
            {shown.map((a) => {
              const equity = num(a.net_equity_usd) ?? 0;
              const birth = num(a.birth_capital_usd) ?? 0;
              const pnl = equity - birth;
              const pnlPct = birth > 0 ? (pnl / birth) * 100 : null;
              const dd = num(a.current_drawdown_pct ?? null);
              const rm = num(a.risk_multiplier ?? null);
              const er = num(a.expectancy_r ?? a.expectancy_r_40 ?? null);
              const st = agentState(a);
              const retired = isRetired(a);
              const cap = capBy.get(a.lineage);
              const capStyle = cap
                ? { color: CAP_STYLE[cap.status]?.color ?? "#94a3b8", label: labelFor(te.capability, cap.status) }
                : null;
              const side = a.last_trade_side?.toLowerCase();
              const active = selectedId === a.id;
              return (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => setSelectedId(active ? null : a.id)}
                  className="flex h-full flex-col rounded-xl p-3 text-left transition-shadow hover:shadow-sm"
                  style={{
                    background: SURFACE_ALT,
                    opacity: retired ? 0.6 : 1,
                    boxShadow: active ? `inset 0 0 0 2px ${ACCENT}` : undefined,
                  }}
                >
                  {/* header: lamp + lineage, lifecycle state */}
                  <div className="flex items-start justify-between gap-2">
                    <span className="flex min-w-0 items-center gap-2">
                      <Lamp
                        color={capStyle?.color ?? LAMP.off}
                        title={cap ? fill(tt.capTitle, { label: capStyle?.label ?? "", reason: cap.reason }) : tt.capUnavailable}
                      />
                      <span className="truncate text-sm font-semibold text-slate-800" title={agentFullLabel(a)}>
                        {agentDisplayName(a)}
                      </span>
                    </span>
                    <Chip tone={st === "active" ? "pos" : st === "probation" ? "warn" : retired ? "neg" : "neutral"}>
                      {labelFor(t.common.enums.lifecycle, st)}
                    </Chip>
                  </div>
                  <p className="mt-0.5 text-[11px] tabular-nums text-slate-400">
                    #{a.agent_number} · {agentLineageLabel(a)}
                    {a.trading_style ? ` · ${labelFor(te.tradingStyle, a.trading_style)}` : ""}
                    {a.reproduction_count ? ` · ${fill(tt.births, { n: a.reproduction_count })}` : ""}
                  </p>

                  {/* equity */}
                  <div className="mt-3">
                    <p className="text-2xl font-bold leading-none tracking-tight tabular-nums text-slate-900">{usd(equity, 2)}</p>
                    <p className="mt-1 text-xs tabular-nums" style={{ color: toneColor(pnl) }}>
                      {signUsd(pnl, 2)}
                      {pnlPct !== null ? ` (${pct(pnlPct, 1)})` : ""}
                      <span className="text-slate-400">{tt.sinceBirth}</span>
                    </p>
                  </div>

                  {/* key figures */}
                  <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2.5 border-t pt-3" style={{ borderColor: BORDER }}>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{tt.expectancy}</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: er !== null ? toneColor(er) : "#64748b" }}>
                        {er !== null ? `${er >= 0 ? "+" : ""}${er.toFixed(2)}R` : "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{tt.episodes}</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900">{a.completed_episodes ?? 0}</dd>
                    </div>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{tt.drawdown}</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: dd !== null && dd > 10 ? NEG : "#1f2937" }}>
                        {dd !== null ? `${dd.toFixed(1)}%` : "—"}
                        {rm !== null && <span className="text-xs font-normal text-slate-400"> ×{rm.toFixed(2)}</span>}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{tt.lastTrade}</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: side === "buy" ? POS : side === "sell" ? NEG : "#64748b" }}>
                        {side ? (
                          <>
                            {labelFor(t.common.enums.side, side)}
                            <span className="text-xs font-normal text-slate-400">
                              {" "}
                              {fill(t.common.ago, { time: relTime(a.last_trade_at, nowMs, tt) })}
                            </span>
                          </>
                        ) : (
                          <span className="font-normal text-slate-400">{tt.noneYet}</span>
                        )}
                        {/* Whether that trade left a position open now. */}
                        <span className="mt-0.5 block text-[11px] font-normal" style={{ color: (openBy.get(a.id) ?? []).length ? POS : "#64748b" }}>
                          {(openBy.get(a.id) ?? []).length
                            ? fill(tt.openNow, { n: (openBy.get(a.id) ?? []).length })
                            : tt.noOpenPosition}
                        </span>
                      </dd>
                    </div>
                  </dl>
                  {dd !== null && (
                    <div className="mt-2">
                      <Bar value={Math.min(100, dd * 4)} tone={dd > 10 ? NEG : dd > 5 ? AMBER : ACCENT} />
                    </div>
                  )}

                  {/* footer: flags and model */}
                  {(a.stalled || a.execution_halted || a.provider || a.model) && (
                    <div className="mt-auto flex flex-wrap items-center gap-1.5 border-t pt-2 text-[11px]" style={{ borderColor: BORDER, marginTop: "auto" }}>
                      {a.stalled && <Chip tone="warn">{tt.stalled}</Chip>}
                      {a.execution_halted && <Chip tone="neg">{tt.halted}</Chip>}
                      {(a.provider || a.model) && (
                        <span className="truncate text-slate-400">{[a.provider, a.model].filter(Boolean).join("/")}</span>
                      )}
                    </div>
                  )}
                </button>
              );
            })}
          </div>
          {shown.length === 0 && <Empty>{tt.noMatch}</Empty>}
        </>
      )}
    </Tile>
  );
}

/** Modal rendered on document.body (escapes the tile's scroll clipping):
 *  full screen with square edges below md, a centered rounded card from md up.
 *  Also used by the Research Hub (research-hub.tsx). */
export function AgentModal({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    setMounted(true);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [onClose]);
  if (!mounted) return null;
  return createPortal(
    <div
      className="fixed inset-0 z-[1000] flex items-center justify-center md:p-4"
      style={{ background: "rgba(15, 23, 42, 0.35)" }}
      onClick={onClose}
      role="dialog"
      aria-modal="true"
    >
      {/* The modal is portaled to <body>, outside .sage-dashboard; the class is
          repeated here so the scoped Sage scrollbar styling applies inside. */}
      <div
        className="sage-dashboard flex h-[100dvh] w-full flex-col overflow-hidden px-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-[max(1.25rem,env(safe-area-inset-top))] shadow-2xl md:h-[min(85vh,760px)] md:max-w-2xl md:rounded-2xl md:border md:p-5"
        style={{ background: SURFACE, borderColor: BORDER, color: "#1f2937" }}
        onClick={(e) => e.stopPropagation()}
      >
        {children}
      </div>
    </div>,
    document.body,
  );
}

function ColonyAgentDetail({
  apiUrl,
  agent: a,
  capability,
  onClose,
}: {
  apiUrl: string;
  agent: ColonyAgent;
  capability?: ColonyCapability;
  onClose: () => void;
}) {
  const t = useT();
  const ta = t.colony.agent;
  const tt = t.colony.tile;
  const te = t.colony.enums;
  const lc = t.common.enums.lifecycle;
  const [tab, setTab] = useState<"overview" | "plan" | "trades">("overview");
  const equity = num(a.net_equity_usd) ?? 0;
  const birth = num(a.birth_capital_usd) ?? 0;
  const pnl = equity - birth;
  const pnlPct = birth > 0 ? (pnl / birth) * 100 : null;
  const dd = num(a.current_drawdown_pct ?? null);
  const rm = num(a.risk_multiplier ?? null);
  const e10 = num(a.expectancy_r_10 ?? null);
  const e20 = num(a.expectancy_r_20 ?? null);
  const e40 = num(a.expectancy_r_40 ?? null);
  const st = agentState(a);
  const capStyle = capability
    ? { color: CAP_STYLE[capability.status]?.color ?? "#94a3b8", label: labelFor(te.capability, capability.status) }
    : null;
  const fmtR = (v: number | null) => (v !== null ? `${v >= 0 ? "+" : ""}${v.toFixed(2)}R` : "—");
  // R with its USD equivalent beneath (the same episodes, mean net PnL).
  const fmtRUsd = (r: number | null, usdValue: string | null | undefined) => {
    const u = num(usdValue ?? null);
    return (
      <>
        {fmtR(r)}
        {u !== null && (
          <span className="block text-[11px] font-normal text-slate-500">
            {fill(ta.perTradeUsd, { usd: signUsd(u, 2) })}
          </span>
        )}
      </>
    );
  };
  const modelLabel = [a.provider, a.model].filter(Boolean).join("/");

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      {/* header */}
      <div className="flex shrink-0 items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-lg font-semibold text-slate-900">{agentDisplayName(a)}</span>
            <Chip tone={st === "active" ? "pos" : st === "probation" ? "warn" : isRetired(a) ? "neg" : "neutral"}>
              {labelFor(lc, st)}
            </Chip>
            {a.execution_halted && <Chip tone="neg">{tt.halted}</Chip>}
            {a.stalled && <Chip tone="warn">{tt.stalled}</Chip>}
          </div>
          <p className="mt-0.5 text-xs tabular-nums text-slate-400">
            #{a.agent_number} · {agentLineageLabel(a)}
            {a.trading_style ? ` · ${labelFor(te.tradingStyle, a.trading_style)}` : ""}
            {a.born_at ? fill(ta.born, { date: a.born_at.slice(0, 10) }) : ""}
            {modelLabel ? ` · ${modelLabel}` : ""}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label={t.common.close}
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-slate-500 hover:bg-black/[0.05]"
        >
          ✕
        </button>
      </div>

      {/* Same popup, two views. Existing agent metrics remain unchanged. */}
      <div className="flex shrink-0 gap-1 rounded-lg p-1" style={{ background: SURFACE_ALT }} role="tablist" aria-label={ta.tabsAria}>
        {([
          { key: "overview", label: ta.overview },
          { key: "plan", label: ta.plan.tab },
          { key: "trades", label: ta.trades },
        ] as const).map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            id={`agent-tab-${item.key}`}
            aria-selected={tab === item.key}
            aria-controls="agent-tab-content"
            onClick={() => setTab(item.key)}
            className="rounded-md px-3 py-2 text-sm font-medium transition-colors"
            style={{
              background: tab === item.key ? SURFACE : "transparent",
              color: tab === item.key ? "#1f2937" : "#64748b",
              boxShadow: tab === item.key ? "0 1px 3px rgba(0,0,0,.07)" : "none",
            }}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div
        id="agent-tab-content"
        role="tabpanel"
        aria-labelledby={`agent-tab-${tab}`}
        className="sage-scroll -mr-3 min-h-0 flex-1 overflow-y-auto pr-3"
      >
        {tab === "trades" ? (
          <ColonyAgentHistory apiUrl={apiUrl} agentId={a.id} lineage={a.lineage} />
        ) : tab === "plan" ? (
          <ColonyAgentPlan apiUrl={apiUrl} agentId={a.id} />
        ) : (
          <div className="space-y-3">
      {/* capability */}
      {capability && (
        <div className="flex items-start gap-2 rounded-xl border p-3" style={{ borderColor: capStyle?.color ?? BORDER, background: SURFACE }}>
          <Lamp color={capStyle?.color ?? LAMP.off} className="mt-1" />
          <div className="min-w-0 text-xs">
            <p className="font-semibold text-slate-800">{capStyle?.label}</p>
            <p className="text-slate-600">{capability.reason}</p>
            {capability.current_state_max_score != null && capability.entry_threshold != null && (
              <p className="mt-0.5 tabular-nums text-slate-500">
                {fill(ta.maxScore, {
                  score: capability.current_state_max_score.toFixed(2),
                  threshold: capability.entry_threshold.toFixed(2),
                })}
              </p>
            )}
          </div>
        </div>
      )}

      {/* capital + risk side by side */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <DetailSection title={ta.capital}>
          <p className="text-2xl font-bold leading-none tracking-tight tabular-nums text-slate-900">{usd(equity, 2)}</p>
          <p className="mt-1 text-xs tabular-nums" style={{ color: toneColor(pnl) }}>
            {signUsd(pnl, 2)}
            {pnlPct !== null ? ` (${pct(pnlPct, 1)})` : ""}
            <span className="text-slate-400">{tt.sinceBirth}</span>
          </p>
          <div className="mt-3 grid grid-cols-3 gap-2">
            <DetailFigure label={ta.birth} value={usd(birth, 2)} />
            <DetailFigure label={ta.peak} value={a.peak_net_equity_usd ? usd(num(a.peak_net_equity_usd) ?? 0, 2) : "—"} />
            <DetailFigure label={ta.aiCost} value={usd(num(a.cumulative_ai_cost_usd ?? null) ?? 0, 2)} color="#64748b" />
          </div>
          <p className="mt-2 text-[11px] text-slate-400">{ta.aiCostNote}</p>
        </DetailSection>

        <DetailSection title={ta.riskEdge}>
          <div className="grid grid-cols-3 gap-2">
            <DetailFigure label={tt.drawdown} value={dd !== null ? `${dd.toFixed(1)}%` : "—"} color={dd !== null && dd > 10 ? NEG : undefined} />
            <DetailFigure label={ta.riskX} value={rm !== null ? rm.toFixed(2) : "—"} />
            <DetailFigure label={tt.episodes} value={`${a.completed_episodes ?? 0}`} />
          </div>
          {dd !== null && (
            <div className="mt-2">
              <Bar value={Math.min(100, dd * 4)} tone={dd > 10 ? NEG : dd > 5 ? AMBER : ACCENT} />
            </div>
          )}
          <p className="mt-3 text-[10px] font-medium uppercase tracking-wider text-slate-400">{tt.expectancy}</p>
          <div className="mt-0.5 grid grid-cols-3 gap-2">
            <DetailFigure label={fill(ta.lastN, { n: 10 })} value={fmtRUsd(e10, a.expectancy_usd_10)} color={e10 !== null ? toneColor(e10) : undefined} />
            <DetailFigure label={fill(ta.lastN, { n: 20 })} value={fmtRUsd(e20, a.expectancy_usd_20)} color={e20 !== null ? toneColor(e20) : undefined} />
            <DetailFigure label={fill(ta.lastN, { n: 40 })} value={fmtRUsd(e40, a.expectancy_usd_40)} color={e40 !== null ? toneColor(e40) : undefined} />
          </div>
          <p className="mt-2 text-[11px] text-slate-400">
            {fill(ta.reliable, { reliable: a.reliable_lifecycle_episodes ?? 0, total: a.completed_episodes ?? 0 })}
          </p>
        </DetailSection>
      </div>

      {/* lifecycle */}
      <DetailSection title={ta.lifecycle}>
        <div className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
          <DetailRow label={ta.lifecyclePolicy} value={a.lifecycle_policy_version ?? ta.legacy} />
          <DetailRow label={ta.riskPolicy} value={a.risk_policy_version ?? ta.legacy} />
          {a.last_trade_at && (
            <DetailRow
              label={tt.lastTrade}
              value={`${a.last_trade_side ? labelFor(t.common.enums.side, a.last_trade_side) : ""} ${a.last_trade_at.slice(0, 16).replace("T", " ")}`.trim()}
              color={a.last_trade_side === "buy" ? POS : a.last_trade_side === "sell" ? NEG : undefined}
            />
          )}
          {a.probation_started_at && <DetailRow label={ta.probationSince} value={a.probation_started_at.slice(0, 10)} color={AMBER} />}
          {a.reactivated_at && <DetailRow label={ta.reactivated} value={a.reactivated_at.slice(0, 10)} color={POS} />}
          {a.retired_at && <DetailRow label={ta.retired} value={a.retired_at.slice(0, 10)} color={NEG} />}
          {a.latest_lifecycle_reason && <DetailRow label={ta.latestReason} value={humanize(a.latest_lifecycle_reason)} />}
          {a.execution_halt_reason && <DetailRow label={ta.haltReason} value={a.execution_halt_reason} color={NEG} />}
          {a.death_reason && <DetailRow label={ta.deathReason} value={a.death_reason} color={NEG} />}
        </div>
        {(a.lifecycle_history ?? []).length > 0 && (
          <div className="mt-3 border-t pt-3" style={{ borderColor: BORDER }}>
            <p className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{ta.history}</p>
            <div className="mt-2">
              <LifecycleTimeline
                rows={(a.lifecycle_history ?? []).slice(0, 12).map((h) => ({
                  label: `${labelFor(lc, h.from_state)} → ${labelFor(lc, h.to_state)}`,
                  reason: h.reason,
                  at: h.created_at,
                }))}
              />
            </div>
          </div>
        )}
      </DetailSection>
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * "Plan" tab of an agent (GET /v1/agents/{id}/plan): how the agent trades,
 * explained from the genome it runs (strategy, when it buys, when it sells,
 * risk) and its latest decisions with their reasons. Read-only.
 */
function ColonyAgentPlan({ apiUrl, agentId }: { apiUrl: string; agentId: string }) {
  const t = useT();
  const tp = t.colony.agent.plan;
  const dateLocale = useDateLocale();
  const result = useLoad([apiUrl, agentId], async (getToken, force) =>
    apiGet<AgentPlanResponse>(apiUrl, agentPlanPath(agentId), await getToken(), force),
  );
  if (result.loading && !result.data) return <p className="text-xs text-slate-500">{tp.loading}</p>;
  if (result.error || !result.data) {
    return <p className="text-xs" style={{ color: NEG }}>{fill(tp.error, { error: result.error ?? "—" })}</p>;
  }
  const { agent, plan, decisions, strategy } = result.data;
  const headline = strategyHeadline(strategy);
  const whyWords = {
    failed: tp.why.failed,
    exitFired: tp.why.exitFired,
    belowThreshold: tp.why.belowThreshold,
    components: tp.why.components,
    blocked: tp.why.blocked as Record<string, string>,
  };
  return (
    <div className="space-y-3">
      {headline && (
        <div className="rounded-lg px-3 py-2 text-xs" style={{ background: SURFACE_ALT }}>
          <p className="font-semibold text-slate-800">
            {strategy?.number ? "" : `${tp.seed}: `}
            {headline}
          </p>
          {strategy?.assigned_by && (
            <p className="text-slate-500">
              {fill(tp.assigned, {
                who: strategy.assigned_by,
                date: strategy.assigned_at ? new Date(strategy.assigned_at).toLocaleDateString(dateLocale) : "",
              })}
            </p>
          )}
        </div>
      )}
      <AgentPlanSections plan={plan} role={agent.execution_role} />
      <DetailSection title={tp.decisions}>
        {decisions.length === 0 ? (
          <p className="text-xs text-slate-500">{tp.noDecisions}</p>
        ) : (
          <ul className="space-y-1.5 text-xs">
            {decisions.map((d, i) => (
              <li key={`${d.created_at}-${i}`} className="text-slate-700">
                <span className="tabular-nums text-slate-500">
                  {d.created_at ? new Date(d.created_at).toLocaleString(dateLocale, { dateStyle: "short", timeStyle: "short" }) : "—"}
                </span>{" "}
                <span className="font-medium">
                  {d.symbol ?? "—"} · {labelFor(tp.action, d.action ?? "")}
                </span>
                {d.score !== null ? <span className="tabular-nums text-slate-500"> · {fill(tp.score, { score: d.score.toFixed(2) })}</span> : null}
                {(() => {
                  const outcome = decisionOutcome(d, {
                    done: tp.outcome.done,
                    doneAmount: tp.outcome.doneAmount,
                    refused: tp.outcome.refused,
                    reason: tp.outcome.reason as Record<string, string>,
                  });
                  return outcome ? (
                    <span className="ml-1.5 inline-block">
                      <Chip tone={outcome.tone}>{outcome.text}</Chip>
                    </span>
                  ) : null;
                })()}
                {d.rationale ? <p className="text-slate-600">{d.rationale}</p> : null}
                {decisionWhy(d, whyWords).map((line, j) => (
                  <p key={j} className="text-slate-500">
                    {line}
                  </p>
                ))}
              </li>
            ))}
          </ul>
        )}
      </DetailSection>
    </div>
  );
}

function AgentPlanSections({ plan, role, side }: { plan: AgentPlan; role?: string; side?: "long" | "short" }) {
  const t = useT();
  const tp = t.colony.agent.plan;
  const words = { item: tp.item as Record<string, string>, bias: tp.bias as Record<string, string>, or: tp.or };
  const list = (items: PlanItem[]) => (
    <ul className="list-disc space-y-0.5 pl-4 text-xs text-slate-700">
      {items.map((item, i) => (
        <li key={`${item.code}-${i}`}>{planItemText(item, words)}</li>
      ))}
    </ul>
  );
  const kindText =
    plan.kind === "other"
      ? fill(tp.kind.other, { type: plan.strategy_type ?? "—" })
      : (tp.kind as Record<string, string>)[plan.kind] ?? plan.kind;
  const tf = plan.timeframes;
  if (plan.kind === "two_sided" && plan.sides) {
    return (
      <div className="space-y-3">
        <DetailSection title={tp.strategy}>
          <p className="text-xs text-slate-700">{kindText}</p>
        </DetailSection>
        {(["long", "short"] as const).map((s) =>
          plan.sides?.[s] ? (
            <div key={s} className="space-y-3">
              <p className="text-xs font-semibold text-slate-800">{tp.side[s]}</p>
              <AgentPlanSections plan={plan.sides[s]!} side={s} />
            </div>
          ) : null,
        )}
        {plan.risk.length > 0 && <DetailSection title={tp.risk}>{list(plan.risk)}</DetailSection>}
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {!side && (
        <DetailSection title={tp.strategy}>
          <p className="text-xs text-slate-700">{kindText}</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {plan.direction && <Chip tone={plan.direction === "short" ? "warn" : "neutral"}>{tp.direction[plan.direction]}</Chip>}
            {plan.market && <Chip>{tp.market[plan.market]}</Chip>}
            {role && <Chip tone={role === "champion" ? "accent" : "neutral"}>{labelFor(tp.role, role)}</Chip>}
          </div>
          {tf?.primary ? (
            <p className="mt-1.5 text-xs text-slate-600">
              {fill(tp.timeframes, {
                primary: planTimeframeLabel(tf.primary),
                confirm: tf.confirmation.length > 0 ? fill(tp.confirm, { list: tf.confirmation.map(planTimeframeLabel).join(", ") }) : "",
              })}
            </p>
          ) : null}
          {plan.uses_ai != null && <p className="mt-0.5 text-xs text-slate-600">{plan.uses_ai ? tp.usesAi : tp.noAi}</p>}
        </DetailSection>
      )}
      {plan.entry.length > 0 && (
        <DetailSection title={tp.buy}>
          <p className="mb-1 text-[11px] text-slate-500">{plan.entry_logic === "any" ? tp.anyRule : tp.allRules}</p>
          {list(plan.entry)}
        </DetailSection>
      )}
      {plan.exit.length > 0 && <DetailSection title={tp.sell}>{list(plan.exit)}</DetailSection>}
      {!side && plan.risk.length > 0 && <DetailSection title={tp.risk}>{list(plan.risk)}</DetailSection>}
      {Object.keys(plan.parameters ?? {}).length > 0 && (
        <DetailSection title={tp.parameters}>
          <p className="text-xs text-slate-600">
            {Object.entries(plan.parameters).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}
          </p>
        </DetailSection>
      )}
    </div>
  );
}

function ColonyAgentHistory({
  apiUrl,
  agentId,
  lineage,
}: {
  apiUrl: string;
  agentId: string;
  lineage: string;
}) {
  const t = useT();
  const th = t.colony.history;
  const dateLocale = useDateLocale();
  const result = useLoad(
    [apiUrl, agentId, lineage],
    async (getToken, force) => {
      const payload = await apiGet<{ episodes: EpisodeSummary[] }>(
        apiUrl,
        `/v1/agent-replay/trades?agent_id=${encodeURIComponent(agentId)}&lineage=${encodeURIComponent(lineage)}&limit=100`,
        await getToken(),
        force,
      );
      const rows = payload.episodes ?? [];
      // Fail closed if a lagging backend ignores the agent_id query parameter.
      // Never show another agent's trades, even for the same lineage.
      return {
        episodes: rows.filter((trade) => trade.agent_id === agentId),
        rejectedForeignRows: rows.some((trade) => trade.agent_id !== agentId),
      };
    },
  );
  if (result.loading && !result.data) {
    return <p className="py-6 text-sm text-slate-500">{th.loading}</p>;
  }
  if (result.error) {
    return <p role="alert" className="py-6 text-sm text-rose-700">{fill(th.error, { error: result.error })}</p>;
  }
  const episodes = result.data?.episodes ?? [];
  if (episodes.length === 0) {
    return (
      <p className="py-6 text-sm text-slate-500">
        {result.data?.rejectedForeignRows
          ? th.foreignHidden
          : th.noTrades}
      </p>
    );
  }

  const wins = episodes.filter((trade) => trade.outcome === "win").length;
  const totalPnl = episodes.reduce((sum, trade) => sum + (num(trade.net_trade_pnl_usd) ?? 0), 0);
  const fmtClosed = (iso: string) =>
    new Date(iso).toLocaleString(dateLocale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const fmtHold = (minutes: number) => {
    const m = Math.round(minutes);
    if (m < 60) return fill(th.holdMin, { m });
    const h = Math.floor(m / 60);
    return h < 48 ? fill(th.holdHours, { h, m: m % 60 }) : fill(th.holdDays, { d: Math.round(h / 24) });
  };

  return (
    <section aria-label={th.sectionAria} className="space-y-2">
      {result.data?.rejectedForeignRows && (
        <p role="status" className="text-xs text-amber-700">
          {th.foreignFiltered}
        </p>
      )}

      {/* summary strip */}
      <div className="grid grid-cols-3 gap-2 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
        <div>
          <p className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{th.trades}</p>
          <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900">{episodes.length}</p>
          <p className="text-[11px] text-slate-400">{episodes.length === 100 ? th.latest100 : th.closed}</p>
        </div>
        <div>
          <p className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{th.winRate}</p>
          <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900">
            {fill(th.winRatePct, { n: Math.round((100 * wins) / episodes.length) })}
          </p>
          <p className="text-[11px] tabular-nums text-slate-400">
            {fill(wins === 1 ? th.winOne : th.winMany, { wins, n: episodes.length })}
          </p>
        </div>
        <div>
          <p className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{th.netAfterFees}</p>
          <p className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: toneColor(totalPnl) }}>{signUsd(totalPnl, 2)}</p>
          <p className="text-[11px] text-slate-400">{th.listSum}</p>
        </div>
      </div>

      {/* one compact row per trade, no horizontal scrolling */}
      <ul className="divide-y rounded-xl border" style={{ borderColor: BORDER }}>
        {episodes.map((trade) => {
          const pnl = num(trade.net_trade_pnl_usd);
          const ret = num(trade.net_return_pct);
          const entry = num(trade.average_entry_price_usd);
          const exit = num(trade.average_exit_price_usd);
          const tone = trade.outcome === "win" ? POS : trade.outcome === "loss" ? NEG : "#64748b";
          return (
            <li key={trade.id} className="flex items-center gap-3 px-3 py-2.5" style={{ borderColor: BORDER }}>
              <span className="h-8 w-1 shrink-0 rounded-full" style={{ background: tone }} aria-hidden />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold text-slate-900">{trade.symbol}</span>
                  <span className="truncate text-xs text-slate-500">{labelFor(t.common.enums.exitReason, trade.exit_reason)}</span>
                </div>
                <p className="mt-0.5 truncate text-xs tabular-nums text-slate-500">
                  {entry !== null && exit !== null ? `${plain(entry, 2)} → ${plain(exit, 2)}` : "—"}
                  {" · "}
                  {fmtHold(trade.holding_minutes)}
                  {" · "}
                  {fmtClosed(trade.closed_at)}
                </p>
              </div>
              <div className="shrink-0 text-right">
                <p className="text-sm font-semibold tabular-nums" style={{ color: pnl !== null ? toneColor(pnl) : "#64748b" }}>
                  {pnl !== null ? signUsd(pnl, 2) : "—"}
                </p>
                <p className="text-xs tabular-nums" style={{ color: ret !== null ? toneColor(ret) : "#94a3b8" }}>
                  {ret !== null ? pct(ret, 2) : "—"}
                </p>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function DetailSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
      <p className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{title}</p>
      <div className="mt-2">{children}</div>
    </section>
  );
}

function DetailFigure({ label, value, color }: { label: string; value: ReactNode; color?: string }) {
  return (
    <div>
      <p className="text-[10px] font-medium uppercase tracking-wider text-slate-400">{label}</p>
      <p className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: color ?? "#0f172a" }}>
        {value}
      </p>
    </div>
  );
}

function DetailRow({ label, value, color }: { label: string; value: ReactNode; color?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 text-xs">
      <span className="text-slate-500">{label}</span>
      <span className="text-right font-medium tabular-nums" style={{ color: color ?? "#1f2937" }}>
        {value}
      </span>
    </div>
  );
}
