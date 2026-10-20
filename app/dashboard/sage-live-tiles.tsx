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
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";

import { createPortal } from "react-dom";
import { useRouter } from "next/navigation";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { SAGE, toneColor, usd, signUsd, plain, num, pct, signPp, tf } from "./sage-ui";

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

export function Bar({ value, tone = ACCENT }: { value: number; tone?: string }) {
  const w = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full" style={{ background: SURFACE_ALT }}>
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
  children,
}: {
  title: ReactNode;
  right?: ReactNode;
  defaultOpen?: boolean;
  /** Controlled open state (optional). */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  children: ReactNode;
}) {
  const [openState, setOpenState] = useState(defaultOpen);
  const open = openProp ?? openState;
  const toggle = () => {
    setOpenState(!open);
    onOpenChange?.(!open);
  };
  return (
    <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
      <button onClick={toggle} className="flex w-full items-center justify-between gap-2 text-left">
        <span className="flex min-w-0 flex-wrap items-center gap-2">{title}</span>
        <span className="flex shrink-0 items-center gap-2">
          {right}
          <span className="text-sm text-slate-500">{open ? "–" : "+"}</span>
        </span>
      </button>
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

type Loadable<T> = { data: T | null; error: string | null; loading: boolean };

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
            setState((s) => ({ ...s, error: e instanceof Error ? e.message : "Unavailable", loading: false }));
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

function Status({ s, empty }: { s: Loadable<unknown>; empty?: string }) {
  if (s.loading) return <Empty>Loading…</Empty>;
  if (s.error) return <Empty>Unavailable ({s.error}).</Empty>;
  return empty ? <Empty>{empty}</Empty> : null;
}

/* ============================== trade blotter ============================ */

type EpisodeSummary = {
  id: string;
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
  const s = useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const res = await apiGet<{ episodes?: EpisodeSummary[] }>(apiUrl, "/v1/agent-replay/trades?limit=12", token, force);
    return res.episodes ?? [];
  });
  const trades = s.data ?? [];
  return (
    <Tile id="sg-blotter" className="md:col-span-6 xl:col-span-12" maxH={maxH}>
      <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 flex items-center justify-between px-5 pb-3 pt-5" style={{ background: SURFACE }}>
        <TileTitle>Trade blotter — realized</TileTitle>
        <Chip>{trades.length} recent round trips</Chip>
      </div>
      {trades.length === 0 ? (
        <Status s={s} empty="No closed trades yet." />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="text-xs uppercase tracking-wide text-slate-500">
                <th className="py-2 pr-3 text-left font-medium">Symbol</th>
                <th className="px-3 py-2 text-left font-medium">Lineage</th>
                <th className="px-3 py-2 text-right font-medium">Entry → Exit</th>
                <th className="px-3 py-2 text-right font-medium">Realized</th>
                <th className="px-3 py-2 text-right font-medium">Return</th>
                <th className="px-3 py-2 text-right font-medium">Hold</th>
                <th className="px-3 py-2 text-right font-medium">Closed</th>
                <th className="pl-3 py-2 text-right font-medium">Exit</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((t) => {
                const pnl = num(t.net_trade_pnl_usd) ?? 0;
                const ret = num(t.net_return_pct) ?? 0;
                return (
                  <tr key={t.id} className="border-t" style={{ borderColor: BORDER }}>
                    <td className="py-2.5 pr-3 font-semibold text-slate-800">{t.symbol}</td>
                    <td className="px-3 py-2.5">
                      <Chip>{t.lineage}</Chip>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">
                      {plain(num(t.average_entry_price_usd) ?? 0, 2)} → {plain(num(t.average_exit_price_usd) ?? 0, 2)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: toneColor(pnl) }}>
                      {signUsd(pnl, 2)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: toneColor(ret) }}>
                      {pct(ret, 2)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{Math.round(t.holding_minutes)}m</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{t.closed_at.slice(0, 16).replace("T", " ")}</td>
                    <td className="pl-3 py-2.5 text-right">
                      <Chip tone={t.outcome === "win" ? "pos" : t.outcome === "loss" ? "neg" : "neutral"}>
                        {humanize(t.exit_reason)}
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
  strategy_return_pct?: string | null;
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
  const targetRaw = run.config_snapshot?.min_observations;
  const target = Number(targetRaw ?? 192) || 192;
  const progress = Math.min(100, Math.max(0, (run.observation_count / Math.max(1, target)) * 100));
  const r = run.latest_result;
  return {
    progress,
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
  const b = s.summary;
  const bench = [
    { k: "Strategy", d: b.strategy, adv: null as number | null },
    { k: "Buy & hold", d: b.buy_and_hold, adv: null },
    { k: "SMA", d: b.sma_trend, adv: null },
  ].filter((r) => r.d);
  const diag =
    b.direction_entries || b.exit_reason_counts || b.setup_rejection_counts
      ? { dir: b.direction_entries ?? {}, exits: b.exit_reason_counts ?? {}, rej: b.setup_rejection_counts ?? {} }
      : null;
  const sbe = b.selection_bias_evidence;
  if (s.windows.length === 0 && bench.length === 0 && !diag && !sbe) {
    return <p className="text-xs text-slate-400">No walk-forward, benchmark or diagnostics detail.</p>;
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
            <Label>Selection-bias check</Label>
            <Chip tone={sbe.status === "READY" ? "neutral" : "warn"}>{humanize(sbe.status).toLowerCase()}</Chip>
          </div>
          {sbe.status === "READY" ? (
            <div className="space-y-2">
              {sharpeGauge(
                "Deflated Sharpe (DSR)",
                num(sbe.deflated_sharpe_ratio ?? null),
                "Probability the Sharpe is real after correcting for how many variants were tried",
              )}
              {sharpeGauge(
                "Probabilistic Sharpe (PSR)",
                num(sbe.probabilistic_sharpe_ratio ?? null),
                "Probability the true Sharpe is above zero",
              )}
              <p className="text-xs tabular-nums text-slate-500">
                raw Sharpe {num(sbe.raw_sharpe_ratio ?? null)?.toFixed(2) ?? "—"} · {sbe.observation_count ?? 0} windows ·{" "}
                {sbe.trial_count ?? 1} trial{(sbe.trial_count ?? 1) === 1 ? "" : "s"} · line = 0.95
              </p>
            </div>
          ) : (
            <p className="text-xs text-slate-500">Not enough out-of-sample windows to judge selection bias.</p>
          )}
        </div>
      )}
      {s.windows.length > 0 && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>Walk-forward windows</Label>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-slate-500">
                  <th className="pb-1 text-left font-medium">#</th>
                  <th className="pb-1 text-left font-medium">Date range</th>
                  <th className="pb-1 text-right font-medium">Return</th>
                  <th className="pb-1 text-right font-medium">Trades</th>
                  <th className="pb-1 text-right font-medium">W / L</th>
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
          <Label>Benchmark comparison</Label>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-slate-500">
                  <th className="pb-1 text-left font-medium">Model</th>
                  <th className="pb-1 text-right font-medium">Return</th>
                  <th className="pb-1 text-right font-medium">Win</th>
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
                      <td className="py-0.5 font-medium text-slate-700">{r.k}</td>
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
          <Label>Experiment diagnostics</Label>
          <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <p className="text-xs text-slate-500">Entry directions</p>
              <div className="mt-1 flex gap-3 text-xs tabular-nums">
                {Object.entries(diag.dir).map(([k, v]) => (
                  <span key={k} style={{ color: k === "short" ? NEG : POS }}>{k} {v}</span>
                ))}
              </div>
            </div>
            <div>
              <p className="text-xs text-slate-500">Exit reasons</p>
              <div className="mt-1 space-y-0.5">
                {Object.entries(diag.exits).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between text-xs tabular-nums">
                    <span className="text-slate-600">{humanize(k)}</span>
                    <span className="text-slate-500">{v}</span>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <p className="text-xs text-slate-500">Setup rejections</p>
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

/** Strategy Lab + Champion & shadows + Challengers (demo order). */
export function ResearchTiles({
  apiUrl,
  maxH,
}: {
  apiUrl: string;
  maxH: { strategy?: number; champion?: number; challengers?: number };
}) {
  const strategies = useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const res = await apiGet<{ experiments: ResearchExperiment[] }>(
      apiUrl,
      "/v1/research/experiments?experiment_type=walk_forward&limit=6&offset=0",
      token,
      force,
    );
    const exps = res.experiments ?? [];
    return Promise.all(
      exps.map(async (e): Promise<StrategyRow> => {
        const w = await apiGet<{ windows: ResearchWindow[] }>(apiUrl, `/v1/research/experiments/${e.id}/windows`, token, force)
          .then((r) => r.windows ?? [])
          .catch(() => [] as ResearchWindow[]);
        return { ...e, windows: w, curve: curveFrom(w) };
      }),
    );
  });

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
  const latestChampion = ch.data?.history?.[0] ?? null;
  const challengers = ch.data?.challengers ?? [];
  const shadowed = challengers.filter((c) => c.paper_shadow_runs?.length > 0);

  return (
    <>
      {/* STRATEGY LAB — with sparklines */}
      <Tile id="sg-strategy" className="md:col-span-4 xl:col-span-8" maxH={maxH.strategy}>
        <div className="mb-3 flex items-center justify-between">
          <TileTitle>Strategy Lab</TileTitle>
          {latestChampion && (
            <span className="max-w-[60%] truncate" title={`${latestChampion.lineage} ${latestChampion.strategy_version}`}>
              <Chip tone="accent">champion {latestChampion.lineage}</Chip>
            </span>
          )}
        </div>
        <div className="space-y-2">
          {(strategies.data ?? []).length === 0 ? (
            <Status s={strategies} empty="No walk-forward experiments yet." />
          ) : (
            (strategies.data ?? []).map((s) => {
              const m = s.summary.strategy ?? {};
              const ret = num(m.compound_return_pct) ?? num(s.summary.return_pct) ?? 0;
              const win = num(m.win_rate_pct) ?? num(s.summary.win_rate_pct);
              const pf = num(m.profit_factor);
              const dd = num(m.worst_max_drawdown_pct) ?? num(s.summary.max_drawdown_pct);
              const trades = m.trade_count ?? s.summary.trade_count;
              const bmk = num(s.summary.paired_deltas?.strategy_minus_buy_and_hold_mean_pct);
              const sbe = s.summary.selection_bias_evidence;
              const dsr = sbe?.status === "READY" ? num(sbe.deflated_sharpe_ratio ?? null) : null;
              return (
                <Expandable
                  key={s.id}
                  title={
                    <>
                      <Sparkline points={s.curve} up={ret >= 0} />
                      <span className="min-w-0">
                        <span className="text-sm font-semibold text-slate-800">{s.name}</span>
                        <span className="block text-xs text-slate-500">
                          {s.symbol} · {humanize(s.strategy_type)} · {s.status}
                        </span>
                      </span>
                    </>
                  }
                  right={
                    <span className="hidden flex-wrap gap-x-3 text-xs tabular-nums text-slate-500 sm:flex">
                      <span style={{ color: toneColor(ret) }}>{pct(ret)}</span>
                      {win !== null && <span>win {win.toFixed(0)}%</span>}
                      {pf !== null && <span>PF {pf.toFixed(2)}</span>}
                      {dd !== null && <span style={{ color: NEG }}>{dd.toFixed(1)}%</span>}
                      {trades !== undefined && <span>{trades}t</span>}
                      {bmk !== null && <span style={{ color: toneColor(bmk) }}>bmk {pct(bmk)}</span>}
                      {dsr !== null && (
                        <span
                          style={{ color: dsr >= 0.95 ? POS : dsr >= 0.5 ? AMBER : NEG }}
                          title="Deflated Sharpe: probability the edge is real after correcting for the number of variants tried"
                        >
                          DSR {dsr.toFixed(2)}
                        </span>
                      )}
                    </span>
                  }
                >
                  <StrategyDetail s={s} />
                </Expandable>
              );
            })
          )}
        </div>

        {/* A/B experiments */}
        <div className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <Label>A/B experiments</Label>
            <Chip tone="neutral">observation only</Chip>
          </div>
          <div className="space-y-3">
            {(ab.data ?? []).length === 0 ? (
              <Status s={ab} empty="No paper experiments." />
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
                  { k: "Trading PnL", c: usd(n(control.net_trade_pnl_usd), 1), t: usd(n(treatment.net_trade_pnl_usd), 1), cv: n(control.net_trade_pnl_usd), tv: n(treatment.net_trade_pnl_usd) },
                  { k: "Win rate", c: `${n(control.win_rate_pct).toFixed(1)}%`, t: `${n(treatment.win_rate_pct).toFixed(1)}%`, cv: 0, tv: 0 },
                  { k: "Mean net", c: pct(n(control.mean_net_return_pct), 2), t: pct(n(treatment.mean_net_return_pct), 2), cv: 0, tv: 0 },
                  { k: "Fees / slip", c: `${usd(n(control.exchange_fee_usd), 1)} / ${usd(n(control.slippage_cost_usd), 1)}`, t: `${usd(n(treatment.exchange_fee_usd), 1)} / ${usd(n(treatment.slippage_cost_usd), 1)}`, cv: 0, tv: 0 },
                  { k: "MFE / MAE", c: `${pct(n(control.mean_mfe_pct), 2)} / ${pct(n(control.mean_mae_pct), 2)}`, t: `${pct(n(treatment.mean_mfe_pct), 2)} / ${pct(n(treatment.mean_mae_pct), 2)}`, cv: 0, tv: 0 },
                  { k: "Assign / expo / out", c: `${control.assignments}/${control.exposures}/${control.outcomes}`, t: `${treatment.assignments}/${treatment.exposures}/${treatment.outcomes}`, cv: 0, tv: 0 },
                ];
                return (
                  <div key={ex.id} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-800">{ex.name}</span>
                      <Chip tone={ex.status.toUpperCase() === "RUNNING" ? "accent" : "neutral"}>{ex.status.toLowerCase()}</Chip>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">{ex.hypothesis}</p>
                    <p className="mt-0.5 text-xs text-slate-400">observation only · fp {ex.definition_fingerprint.slice(0, 8)}</p>
                    <table className="mt-2 w-full text-xs">
                      <thead>
                        <tr className="text-slate-500">
                          <th className="pb-1 text-left font-medium">Metric</th>
                          <th className="pb-1 text-right font-medium">Control ({params(control.variant_key)})</th>
                          <th className="pb-1 text-right font-medium">Treatment ({params(treatment.variant_key)})</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((m) => {
                          const primary = m.k === "Economic PnL";
                          const winner = m.cv === m.tv ? null : m.tv > m.cv ? "t" : "c";
                          return (
                            <tr key={m.k} className={primary ? "font-semibold" : ""}>
                              <td className="py-0.5 text-slate-700">{m.k}</td>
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
            <Label>Indicator stability</Label>
            <Chip tone="neutral">observational</Chip>
          </div>
          {(stability.data ?? []).length === 0 ? (
            <Status s={stability} empty="Indicator stability is unavailable." />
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
                        <span className="text-sm font-medium text-slate-800">{row.symbol} · {row.interval_minutes}m</span>
                        <Chip tone={tone}>{row.status.toLowerCase()}</Chip>
                      </>
                    }
                    right={
                      <span className="text-xs tabular-nums text-slate-500">
                        {worst ? `max ${worst.indicator} ${worst.max_drift.toFixed(3)}` : "—"}
                      </span>
                    }
                  >
                    <div className="space-y-1.5">
                      {row.indicators.map((item) => (
                        <div key={item.indicator} className="flex items-center justify-between gap-3 text-xs">
                          <span className="text-slate-600">{item.indicator}</span>
                          <span className="flex items-center gap-2">
                            <span className="tabular-nums text-slate-500">
                              drift {item.max_drift.toFixed(4)} {item.scale === "points" ? "pt" : "% px"}
                            </span>
                            <Chip tone={item.status === "PASS" ? "pos" : item.status === "FAIL" ? "neg" : "warn"}>
                              {item.status.toLowerCase()}
                            </Chip>
                          </span>
                        </div>
                      ))}
                      <p className="pt-1 text-xs text-slate-400">
                        same Quant implementation · trailing 60/120/250/500/1000-candle histories · no execution authority
                      </p>
                    </div>
                  </Expandable>
                );
              })}
            </div>
          )}
        </div>
      </Tile>

      {/* CHAMPION & SHADOWS */}
      <Tile className="md:col-span-2 xl:col-span-4" maxH={maxH.champion}>
        <TileTitle>Champion &amp; shadows</TileTitle>
        <ChampionHealthPanel apiUrl={apiUrl} />
        {latestChampion ? (
          <div className="mt-3 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
            <Label>Latest champion event</Label>
            <p className="break-all text-sm font-semibold text-slate-800">
              {latestChampion.lineage} {latestChampion.strategy_version}
            </p>
            <p className="text-xs text-slate-500">
              {humanize(latestChampion.action)} · {latestChampion.created_at.slice(0, 10)}
            </p>
          </div>
        ) : (
          <div className="mt-3">
            <Status s={ch} empty="No champion history." />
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
                  <Chip tone={decision === "rejected" ? "neg" : decision === "promoted" ? "pos" : "neutral"}>{decision}</Chip>
                </div>
                <p className="text-xs tabular-nums text-slate-500">
                  champ {sh.champ !== null ? `${sh.champ.toFixed(0)}%` : "—"} · chal{" "}
                  <span style={{ color: sh.chal !== null && sh.champ !== null ? toneColor(sh.chal - sh.champ) : undefined }}>
                    {sh.chal !== null ? `${sh.chal.toFixed(0)}%` : "—"}
                  </span>{" "}
                  · {sh.signals ?? "—"} signals
                </p>
              </div>
            );
          })}
        </div>
      </Tile>

      {/* CHALLENGERS */}
      <Tile id="sg-challengers" className="md:col-span-6 xl:col-span-12" maxH={maxH.challengers}>
        <div className="mb-3 flex items-center justify-between">
          <TileTitle>Challengers</TileTitle>
          <Chip tone="neutral">observational</Chip>
        </div>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-2">
            {challengers.length === 0 ? (
              <Status s={ch} empty="No challengers." />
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
                    right={<Chip tone={gateTone}>{(decision || c.current_status).toLowerCase()}</Chip>}
                  >
                    <div className="space-y-3">
                      <p className="text-xs text-slate-500">
                        {humanize(c.source_kind)} · status {humanize(c.current_status)}
                      </p>
                      {sh && (
                        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
                          <div className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs tabular-nums text-slate-600">
                            <span>champ {sh.champ !== null ? `${sh.champ.toFixed(1)}%` : "—"}</span>
                            <span style={{ color: qDelta !== null ? toneColor(qDelta) : undefined }}>
                              chal {sh.chal !== null ? `${sh.chal.toFixed(1)}%` : "—"}
                              {qDelta !== null ? ` (${signPp(qDelta)})` : ""}
                            </span>
                            {sh.positive !== null && (
                              <span style={{ color: toneColor(sh.positive - 50) }}>positive {sh.positive.toFixed(1)}%</span>
                            )}
                            <span>{sh.signals ?? "—"} signals</span>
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
                          <Label>Lifecycle</Label>
                          <div className="mt-2">
                            <LifecycleTimeline
                              rows={c.events.slice(0, 6).map((e) => ({
                                label: humanize(e.event_type),
                                reason: humanize(e.reason_code ?? ""),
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
            <Label>Champion history</Label>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-slate-500">
                    <th className="pb-1 text-left font-medium">Version</th>
                    <th className="pb-1 text-left font-medium">Event</th>
                    <th className="pb-1 text-left font-medium">At</th>
                    <th className="pb-1 text-left font-medium">Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {(ch.data?.history ?? []).slice(0, 10).map((h) => (
                    <tr key={h.id}>
                      <td className="py-0.5 font-medium text-slate-700 tabular-nums">{h.strategy_version}</td>
                      <td className="py-0.5">
                        <span style={{ color: h.action.includes("rollback") ? NEG : POS }}>{humanize(h.action)}</span>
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

type EvidencePolicy = {
  status: string;
  result_json?: {
    supported_features?: string[];
    metrics?: {
      same_symbol_replications?: number;
      cross_symbol_confirmations?: number;
      supported_feature_count?: number;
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

type CapabilityNotice = {
  id: string;
  feature_key: string;
  feature_name: string;
  feature_name_sv?: string;
  source_label?: string | null;
  source_labels?: string[];
  occurrence_count?: number;
  state: "decision" | "definition" | "working" | "internal" | "done";
  message_sv: string;
  updated_at?: string | null;
};

/** Swedish 24h date + time, e.g. "7 okt 14:32" (adds the year when not current). */
function svDateTime(iso: string | null | undefined) {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return new Intl.DateTimeFormat("sv-SE", {
    day: "numeric",
    month: "short",
    ...(sameYear ? {} : { year: "numeric" }),
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d);
}

type CapabilityPayload = {
  notices: CapabilityNotice[];
  summary: {
    total: number;
    needs_decision: number;
    needs_definition: number;
    system_working: number;
    internal_error: number;
    done: number;
  };
};

const STAGES = ["ingest", "transcribe", "detect scenes", "analyze visuals", "extract rules", "backtest", "validate"];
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

/** Per-state colours for capability notices: bg tint, accent, and message text. */
const NOTICE_STYLE: Record<CapabilityNotice["state"], { label: string; bg: string; fg: string; text: string }> = {
  decision: { label: "Behöver beslut", bg: "#f7f0df", fg: AMBER, text: "#7a5b12" },
  definition: { label: "Behöver definition", bg: "#e6eef6", fg: "#3f6f99", text: "#365e82" },
  working: { label: "Systemet arbetar", bg: "#e2f1ea", fg: ACCENT, text: "#2f6b55" },
  internal: { label: "Internt fel", bg: "#f6e8e8", fg: NEG, text: "#8e3b3d" },
  done: { label: "Klar", bg: "#e4f0ea", fg: POS, text: "#2f6b55" },
};

const jobTitle = (j: ResearchJob) => j.title || j.original_filename || j.source_url || "Research source";

export function useCapabilities(apiUrl: string) {
  return useLoad(
    [apiUrl],
    async (getToken, force) =>
      apiGet<CapabilityPayload>(apiUrl, "/v1/research/capability-notices?limit=100", await getToken(), force),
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

function IngestionJob({ job }: { job: ResearchJob }) {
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
  const src = sourceStyle(job.source_type);
  const when = svDateTime(job.created_at);
  return (
    <div className="overflow-hidden rounded-xl border-l-4" style={{ background: SURFACE_ALT, borderLeftColor: src.fg }}>
      <button type="button" onClick={() => setOpen((o) => !o)} className="w-full p-3 text-left">
        <div className="flex items-start justify-between gap-2">
          <span className="flex min-w-0 items-start gap-2">
            <span className="min-w-0">
              <span className="block break-words text-sm font-medium text-slate-800">{jobTitle(job)}</span>
              <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-slate-500">
                <span style={{ color: src.fg }}>{src.label}</span>
                {when && <span className="tabular-nums">{when}</span>}
              </span>
            </span>
          </span>
          <span className="flex shrink-0 items-center gap-2">
            <span className="whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium" style={{ background: st.bg, color: st.fg }}>
              {st.label}
            </span>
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
              {st}
            </span>
          ))}
        </div>
        {job.error && <p className="text-xs" style={{ color: NEG }}>{job.error}</p>}
        {cand && (
          <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
            <div className="mb-1 flex flex-wrap items-center gap-2">
              <Label>Candidate</Label>
              <Chip tone={candTone}>{cand.status}</Chip>
              {vs?.feature_builder?.status && <Chip tone="neutral">builder {humanize(vs.feature_builder.status)}</Chip>}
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
                failed: {failed.map(humanize).join(", ")}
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
  if (finished || DONE_STATUSES.includes(v)) return { label: "Klar", bg: "#e4f0ea", fg: POS };
  if (v === "failed" || v === "error" || v === "rejected") return { label: "Fel", bg: "#f6e8e8", fg: NEG };
  if (v === "queued" || v === "pending") return { label: "I kö", bg: "#eef1f4", fg: "#64748b" };
  return { label: humanize(status), bg: "#e6eef6", fg: "#3f6f99" };
}

/** Source-type badge colours and icons. */
function sourceStyle(type: string | undefined) {
  const v = (type ?? "").toLowerCase();
  if (v.includes("youtube")) return { label: "YouTube", icon: "▶", bg: "#f6e8e8", fg: "#b4473f" };
  if (v.includes("image")) return { label: "Bild", icon: "🖼", bg: "#efe8f6", fg: "#7a4fa3" };
  if (v.includes("text")) return { label: "Text", icon: "✎", bg: "#e8edf2", fg: "#475569" };
  if (v.includes("url")) return { label: "URL", icon: "🔗", bg: "#e2f1ef", fg: "#2f7a72" };
  if (v.includes("upload") || v.includes("video")) return { label: "Video", icon: "🎬", bg: "#e6eef6", fg: "#3f6f99" };
  return { label: type ? humanize(type) : "Källa", icon: "•", bg: "#eef1f4", fg: "#64748b" };
}

const SOURCE_TYPES = ["YouTube", "URL", "Fil", "Text"] as const;
type SourceType = (typeof SOURCE_TYPES)[number];

/** Compact add-source form wired to the real upload / url endpoints. */
function AddSource({ apiUrl, onQueued }: { apiUrl: string; onQueued: () => void }) {
  const getToken = useToken();
  const [open, setOpen] = useState(false);
  const [type, setType] = useState<SourceType>("YouTube");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const ready =
    type === "Fil"
      ? Boolean(file) || notes.trim().length > 0
      : type === "Text"
      ? notes.trim().length > 0
      : url.trim().length > 0;

  async function submit() {
    if (!ready || busy) return;
    setBusy(true);
    setMsg(null);
    try {
      const token = await getToken();
      let res: Response;
      if (type === "Fil" || type === "Text") {
        const body = new FormData();
        if (type === "Fil" && file) body.append("file", file);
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
      if (!res.ok) throw new Error(payload?.detail || "Kunde inte lägga till källan");
      setUrl("");
      setFile(null);
      setNotes("");
      setMsg({ ok: true, text: "Källan är köad." });
      onQueued();
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : "Kunde inte lägga till källan" });
    } finally {
      setBusy(false);
    }
  }

  const placeholder = type === "YouTube" ? "Klistra in YouTube-länk…" : "https://…";

  return (
    <div className="mb-3 border-b pb-3" style={{ borderColor: BORDER }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between rounded-md px-1 py-1 text-sm transition-colors hover:bg-black/[0.03]"
        style={{ color: ACCENT }}
        aria-expanded={open}
      >
        <span className="font-medium">+ Lägg till källa</span>
        <span className="text-xs" style={{ color: "#64748b" }}>{open ? "▾" : "▸"}</span>
      </button>

      {open && (
        <div className="mt-2 space-y-2 rounded-lg border p-2.5" style={{ background: SURFACE_ALT, borderColor: BORDER }}>
          <div className="flex items-center gap-1">
            {SOURCE_TYPES.map((t) => {
              const on = t === type;
              return (
                <button
                  key={t}
                  type="button"
                  onClick={() => setType(t)}
                  className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
                  style={{ background: on ? ACCENT : SURFACE, color: on ? "#ffffff" : "#64748b" }}
                >
                  {t}
                </button>
              );
            })}
          </div>

          {type === "Text" ? (
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={4}
              placeholder="Beskriv strategin eller klistra in text…"
              className="w-full resize-y rounded-md border px-2.5 py-1.5 text-sm outline-none"
              style={{ background: SURFACE, borderColor: BORDER, color: "#334155" }}
            />
          ) : type === "Fil" ? (
            <>
              <input ref={fileRef} type="file" className="hidden" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
              <button
                type="button"
                onClick={() => fileRef.current?.click()}
                className="rounded-md border px-2.5 py-1.5 text-sm transition-colors hover:bg-black/[0.03]"
                style={{ background: SURFACE, borderColor: BORDER, color: "#475569" }}
              >
                📎 {file ? file.name : "Välj fil"}
              </button>
              <textarea
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                rows={4}
                placeholder="✎ Beskriv vad bilden/videon visar (valfritt)…"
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
              {busy ? "Lägger till…" : "Lägg till"}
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

/** Centred rank-IC bar (−0.3 … 0 … +0.3) with ICIR; hidden for pre-v1.3 runs. */
function RankIcBar({ finding }: { finding: Finding }) {
  const eff = finding.result_json?.effectiveness;
  const ic = eff?.status === "available" ? num(eff.rank_ic ?? null) : null;
  const icir = eff?.status === "available" ? num(eff.icir ?? null) : null;
  if (ic === null) return null;
  const w = Math.min(1, Math.abs(ic) / 0.3) * 50;
  return (
    <div className="mt-2" title="Rank IC: Spearman correlation between the feature and trade return">
      <div className="mb-1 flex items-center justify-between text-xs tabular-nums">
        <span className="text-slate-500">rank IC</span>
        <span>
          <span className="font-semibold" style={{ color: toneColor(ic) }}>
            {ic >= 0 ? "+" : ""}
            {ic.toFixed(3)}
          </span>
          {icir !== null && <span className="text-slate-500"> · ICIR {icir.toFixed(2)}</span>}
        </span>
      </div>
      <div className="relative h-2 w-full overflow-hidden rounded-full" style={{ background: SURFACE }}>
        <div className="absolute inset-y-0 left-1/2 w-px" style={{ background: BORDER }} />
        <div
          className="absolute inset-y-0 rounded-full"
          style={{ background: ic >= 0 ? POS : NEG, left: ic >= 0 ? "50%" : `${50 - w}%`, width: `${w}%` }}
        />
      </div>
    </div>
  );
}

/** Learning + Cost-drag + Research ingestion + Capability center (demo order). */
export function LearningTiles({
  apiUrl,
  maxH,
}: {
  apiUrl: string;
  maxH: { learning?: number; costDrag?: number; ingestion?: number; capability?: number };
}) {
  const analysis = useLoad([apiUrl], async (getToken, force) => {
    const token = await getToken();
    const list = await apiGet<{ analyses: AnalysisSummary[] }>(apiUrl, "/v1/learning/analyses?limit=20", token, force);
    const runs = list.analyses ?? [];
    const latest = runs[0];
    if (!latest) return null;
    // The newest runs can have no persisted findings; show the newest run that has some.
    let run = latest;
    let findings: Finding[] = [];
    for (const r of runs) {
      const f = await apiGet<{ findings: Finding[] }>(apiUrl, `/v1/learning/analyses/${r.id}/findings`, token, force)
        .then((x) => x.findings ?? [])
        .catch(() => [] as Finding[]);
      if (f.length > 0) {
        run = r;
        findings = f;
        break;
      }
    }
    const [detail, policy] = await Promise.all([
      apiGet<AnalysisDetail>(apiUrl, `/v1/learning/analyses/${run.id}`, token, force),
      apiGet<EvidencePolicy>(apiUrl, `/v1/learning/analyses/${run.id}/evidence-policy`, token, force).catch(() => null),
    ]);
    return { detail, findings, policy, run, latest };
  });
  const jobs = useJobs(apiUrl);
  const caps = useCapabilities(apiUrl);

  const a = analysis.data;
  const supported = new Set(a?.policy?.result_json?.supported_features ?? []);
  const metrics = a?.policy?.result_json?.metrics;
  const sampleSize = a?.detail.sample_size ?? 0;
  const absIc = (f: Finding) => Math.abs(num(f.result_json?.effectiveness?.rank_ic ?? null) ?? 0);
  // signal first, then no_signal, unscored, and features without data last
  const statusRank: Record<string, number> = { signal: 0, no_signal: 1, unscored: 2, no_data: 3 };
  const features = [...(a?.findings ?? [])]
    .sort(
      (x, y) =>
        (statusRank[x.status] ?? 2) - (statusRank[y.status] ?? 2) ||
        absIc(y) - absIc(x) ||
        Math.abs(num(y.effect_size) ?? 0) - Math.abs(num(x.effect_size) ?? 0),
    )
    .slice(0, 8);
  const regimes = a?.detail.result_json?.regime_summaries ?? [];
  const failures = a?.detail.result_json?.failure_modes ?? [];

  const cdRaw = a?.detail.result_json?.cost_drag_attribution;
  const raRaw = a?.detail.result_json?.return_attribution;
  const cd = (k: string) => num(cdRaw?.[k] ?? null);
  const ra = (k: string) => num(raRaw?.[k] ?? null);
  const dragSteps = [
    { k: "Market ref", v: cd("mean_market_reference_return_pct") },
    { k: "Slippage", v: cd("mean_slippage_drag_pct") },
    { k: "Fees", v: cd("mean_fee_drag_pct") },
    { k: "AI cost", v: cd("mean_ai_drag_pct") },
    { k: "Economic", v: cd("mean_economic_return_pct") },
  ];
  const hasDrag = dragSteps.some((s) => s.v !== null);
  const evidence = a?.policy?.status ?? null;

  const capSum = caps.data?.summary;
  const notices = caps.data?.notices ?? [];
  const [capFilter, setCapFilter] = useState<CapabilityNotice["state"] | null>(null);
  const [noticesOpen, setNoticesOpen] = useState(false);
  const shownNotices = capFilter ? notices.filter((n) => n.state === capFilter) : notices;
  const toggleCapFilter = (state: CapabilityNotice["state"]) => {
    const next = capFilter === state ? null : state;
    setCapFilter(next);
    if (next) setNoticesOpen(true);
  };

  return (
    <>
      {/* LEARNING — features */}
      <Tile id="sg-learning" className="md:col-span-3 xl:col-span-6 2xl:col-span-3" maxH={maxH.learning}>
        {/* fixed header: title + which run is shown stay visible while findings scroll */}
        <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 px-5 pb-1 pt-5" style={{ background: SURFACE }}>
          <div className="mb-2 flex items-center justify-between">
            <TileTitle>Learning — feature findings</TileTitle>
            {evidence && (
              <Chip tone={evidence === "EVIDENCE_SUPPORTED" ? "pos" : evidence === "DATA_QUALITY_BLOCKED" ? "neg" : "neutral"}>
                {humanize(evidence).toLowerCase()}
              </Chip>
            )}
          </div>
          {a && (
            <>
              <p className="mb-2 text-xs tabular-nums text-slate-500">
                run {a.run.created_at?.slice(0, 16).replace("T", " ") ?? "—"} · {humanize(a.run.data_source)}
                {a.run.symbol ? ` · ${a.run.symbol}` : ""}
                {a.run.lineage ? ` · ${a.run.lineage}` : ""} · n={a.run.sample_size}
              </p>
              {a.run.id !== a.latest.id && (
                <p className="mb-3 rounded-lg px-2.5 py-1.5 text-xs" style={{ background: "#f7f0df", color: "#7a5b12" }}>
                  Senaste analysen ({a.latest.created_at?.slice(0, 16).replace("T", " ") ?? "—"}) har inga sparade fynd — visar
                  senaste analys med fynd.
                </p>
              )}
            </>
          )}
        </div>
        {!a ? (
          <Status s={analysis} empty="No learning analysis yet." />
        ) : (
          <>
            {metrics && (
              <p className="mb-3 text-xs text-slate-500 tabular-nums">
                {metrics.supported_feature_count ?? 0} supported · {metrics.same_symbol_replications ?? 0} same-symbol ·{" "}
                {metrics.cross_symbol_confirmations ?? 0} cross-symbol
              </p>
            )}
            {features.length === 0 && <Empty>No feature findings in recent analyses.</Empty>}
            <div className="space-y-2">
              {features.map((f) => {
                const effect = num(f.effect_size);
                const consistency = (num(f.direction_consistency) ?? 0) * 100;
                const n = f.winner_samples + f.loser_samples;
                const coverage = sampleSize > 0 ? (n / sampleSize) * 100 : null;
                return (
                  <div key={f.id} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-medium text-slate-800">{humanize(f.feature_name)}</span>
                      <Chip tone={f.status === "signal" ? "pos" : "neutral"}>{humanize(f.status)}</Chip>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums text-slate-500">
                      {effect !== null && (
                        <span style={{ color: toneColor(effect) }}>
                          effect {effect >= 0 ? "+" : ""}
                          {effect.toFixed(2)}
                        </span>
                      )}
                      <span>{consistency.toFixed(0)}% consistent</span>
                      {coverage !== null && <span>coverage {coverage.toFixed(0)}%</span>}
                      <span>n={n}</span>
                    </div>
                    {supported.has(f.feature_name) && (
                      <div className="mt-1 flex flex-wrap gap-1.5">
                        <Chip tone="pos">✓ evidence supported</Chip>
                      </div>
                    )}
                    <div className="mt-1.5">
                      <Bar value={consistency} tone={f.status === "signal" ? ACCENT : "#94a3b8"} />
                    </div>
                    <RankIcBar finding={f} />
                  </div>
                );
              })}
            </div>

            {regimes.length > 0 && (
              <div className="mt-5">
                <Label>Performance by regime</Label>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-slate-500">
                        <th className="pb-1 text-left font-medium">Regime · vol</th>
                        <th className="pb-1 text-right font-medium">Win</th>
                        <th className="pb-1 text-right font-medium">Mean</th>
                        <th className="pb-1 text-right font-medium">MFE / MAE</th>
                        <th className="pb-1 text-right font-medium">n</th>
                      </tr>
                    </thead>
                    <tbody>
                      {regimes.map((r, i) => {
                        const mean = num(r.mean_return_pct) ?? 0;
                        return (
                          <tr key={i}>
                            <td className="py-0.5 text-slate-700">
                              {humanize(r.primary_regime)} · {humanize(r.volatility_state)}
                            </td>
                            <td className="py-0.5 text-right tabular-nums text-slate-600">{(num(r.win_rate_pct) ?? 0).toFixed(1)}%</td>
                            <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(mean) }}>{pct(mean, 2)}</td>
                            <td className="py-0.5 text-right tabular-nums">
                              <span style={{ color: POS }}>{pct(num(r.mean_mfe_pct) ?? 0, 2)}</span>
                              <span className="text-slate-400"> / </span>
                              <span style={{ color: NEG }}>{pct(num(r.mean_mae_pct) ?? 0, 2)}</span>
                            </td>
                            <td className="py-0.5 text-right tabular-nums text-slate-500">{r.samples ?? 0}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {failures.length > 0 && (
              <div className="mt-4 rounded-xl p-3" style={{ background: "#f6e8e8" }}>
                <Label>Where it loses</Label>
                <div className="mt-1.5 space-y-1">
                  {failures.map((fm, i) => (
                    <div key={i} className="flex items-center justify-between text-xs tabular-nums">
                      <span className="text-slate-700">
                        {humanize(fm.primary_regime)} · {humanize(fm.volatility_state)}
                      </span>
                      <span style={{ color: NEG }}>
                        {pct(num(fm.mean_return_pct) ?? 0, 2)} · {fm.wins ?? 0}W / {fm.losses ?? 0}L
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </Tile>

      {/* COST-DRAG ATTRIBUTION + sources */}
      <Tile className="md:col-span-3 xl:col-span-6 2xl:col-span-3" maxH={maxH.costDrag}>
        <TileTitle>Cost-drag attribution</TileTitle>
        {!hasDrag ? (
          <div className="mt-3">
            <Status s={analysis} empty="No cost-drag attribution in the latest analysis." />
          </div>
        ) : (
          <>
            <div className="mt-3 flex items-stretch gap-1">
              {dragSteps.map((step, i) => {
                const isAnchor = i === 0 || i === dragSteps.length - 1;
                const v = step.v;
                return (
                  <div key={step.k} className="flex flex-1 flex-col items-center">
                    <div
                      className="flex h-16 w-full items-end justify-center rounded-lg p-1"
                      style={{ background: isAnchor ? "#e2f1ea" : SURFACE_ALT }}
                    >
                      <span
                        className="text-sm font-semibold tabular-nums"
                        style={{ color: v === null ? "#94a3b8" : v >= 0 ? (isAnchor ? ACCENT : POS) : NEG }}
                      >
                        {v === null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`}
                      </span>
                    </div>
                    <span className="mt-1 text-center text-xs text-slate-500">{step.k}</span>
                  </div>
                );
              })}
            </div>
            {dragSteps[0].v !== null && dragSteps[4].v !== null && (
              <p className="mt-2 text-xs text-slate-500">
                Market reference {dragSteps[0].v.toFixed(2)}% net of slippage, fees and AI cost leaves an economic return of{" "}
                <span className="font-semibold" style={{ color: ACCENT }}>
                  {dragSteps[4].v.toFixed(2)}%
                </span>
                .
              </p>
            )}
          </>
        )}

        {raRaw && (
          <div className="mt-4">
            <div className="mb-2 flex items-center justify-between">
              <Label>Return attribution</Label>
              {ra("coverage_pct") !== null && (
                <span className="text-xs tabular-nums text-slate-500">coverage {ra("coverage_pct")!.toFixed(0)}%</span>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                { k: "Raw", v: ra("mean_raw_return_pct") },
                { k: "Net", v: ra("mean_net_return_pct") },
                { k: "Benchmark", v: ra("mean_benchmark_return_pct") },
                { k: "Excess", v: ra("mean_excess_return_pct") },
              ].map((x) => (
                <div key={x.k} className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                  <Label>{x.k}</Label>
                  <p
                    className="text-sm font-semibold tabular-nums"
                    style={{ color: x.v !== null && (x.k === "Excess" || x.k === "Net") ? toneColor(x.v) : "#334155" }}
                  >
                    {x.v !== null ? pct(x.v, 2) : "—"}
                  </p>
                </div>
              ))}
            </div>
            {ra("positive_excess_rate_pct") !== null && (
              <p className="mt-2 text-xs text-slate-500 tabular-nums">
                positive-excess rate{" "}
                <span className="font-semibold" style={{ color: toneColor(ra("positive_excess_rate_pct")! - 50) }}>
                  {ra("positive_excess_rate_pct")!.toFixed(1)}%
                </span>
              </p>
            )}
          </div>
        )}

        <div className="mt-4">
          <Label>Research sources</Label>
          <div className="mt-2 space-y-2">
            {(jobs.data ?? []).length === 0 ? (
              <Status s={jobs} empty="No research sources." />
            ) : (
              (jobs.data ?? []).slice(0, 4).map((j) => (
                <div key={j.id}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm text-slate-700">{jobTitle(j)}</span>
                    <span className="shrink-0 text-xs text-slate-500">{j.source_type ?? ""}</span>
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    <Bar value={j.progress_pct} tone={j.progress_pct >= 100 ? POS : ACCENT} />
                    <span className="w-10 shrink-0 text-right text-xs tabular-nums text-slate-500">{Math.round(j.progress_pct)}%</span>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </Tile>

      {/* RESEARCH INGESTION */}
      <Tile id="sg-ingestion" className="md:col-span-3 xl:col-span-6 2xl:col-span-3" maxH={maxH.ingestion}>
        {/* fixed header: title + add-source stay visible while the jobs scroll */}
        <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 px-5 pt-5" style={{ background: SURFACE }}>
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Research ingestion</TileTitle>
            <Chip tone="neutral">{(jobs.data ?? []).length} jobs</Chip>
          </div>
          <AddSource apiUrl={apiUrl} onQueued={jobs.reload} />
        </div>
        <div className="space-y-2">
          {(jobs.data ?? []).length === 0 ? (
            <Status s={jobs} empty="No ingestion jobs." />
          ) : (
            (jobs.data ?? []).map((job) => <IngestionJob key={job.id} job={job} />)
          )}
        </div>
      </Tile>

      {/* CAPABILITY CENTER */}
      <Tile id="sg-capability" className="md:col-span-3 xl:col-span-6 2xl:col-span-3" maxH={maxH.capability}>
        {/* fixed header: title + status filters stay visible while the notices scroll */}
        <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 px-5 pb-3 pt-5" style={{ background: SURFACE }}>
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Capability center</TileTitle>
            {capSum && <Chip tone={capSum.internal_error > 0 ? "neg" : "pos"}>{capSum.done} klara</Chip>}
          </div>
          {!capSum ? (
            <Status s={caps} />
          ) : (
            <div className="grid grid-cols-5 gap-1.5">
              {(
                [
                  { k: "Beslut", full: "Needs decision", v: capSum.needs_decision, state: "decision" },
                  { k: "Definition", full: "Needs definition", v: capSum.needs_definition, state: "definition" },
                  { k: "Pågår", full: "System working", v: capSum.system_working, state: "working" },
                  { k: "Fel", full: "Internal error", v: capSum.internal_error, state: "internal" },
                  { k: "Klar", full: "Done", v: capSum.done, state: "done" },
                ] as const
              ).map((c) => {
                const st = NOTICE_STYLE[c.state];
                const active = capFilter === c.state;
                const dimmed = capFilter !== null && !active;
                return (
                  <button
                    key={c.k}
                    type="button"
                    onClick={() => toggleCapFilter(c.state)}
                    aria-pressed={active}
                    title={active ? `${c.full} — klicka igen för att visa alla` : `${c.full}: ${c.v} — klicka för att filtrera`}
                    className="flex min-w-0 flex-col items-center justify-center rounded-lg px-1 py-2 text-center transition-opacity"
                    style={{
                      background: c.v > 0 || active ? st.bg : SURFACE_ALT,
                      boxShadow: active ? `inset 0 0 0 2px ${st.fg}` : undefined,
                      opacity: dimmed ? 0.45 : 1,
                    }}
                  >
                    <span
                      className="text-lg font-semibold leading-none tabular-nums"
                      style={{ color: c.v > 0 || active ? st.fg : "#94a3b8" }}
                    >
                      {c.v}
                    </span>
                    <span className="mt-1 w-full truncate text-xs text-slate-600">{c.k}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
        {capSum && (
          <>
            <div className="mt-3">
              <Expandable
                open={noticesOpen}
                onOpenChange={setNoticesOpen}
                title={
                  <>
                    <Label>
                      Notiser ({capFilter ? `${shownNotices.length} av ${notices.length}` : notices.length})
                    </Label>
                    {capFilter && (
                      <span
                        className="rounded-full px-2 py-0.5 text-xs font-medium"
                        style={{ background: NOTICE_STYLE[capFilter].bg, color: NOTICE_STYLE[capFilter].fg }}
                      >
                        {NOTICE_STYLE[capFilter].label}
                      </span>
                    )}
                  </>
                }
              >
                <div className="space-y-2">
                  {shownNotices.length === 0 && <Empty>Inga notiser med den statusen.</Empty>}
                  {shownNotices.map((n) => {
                    const st = NOTICE_STYLE[n.state] ?? NOTICE_STYLE.definition;
                    const sources = n.source_labels?.length ? n.source_labels : n.source_label ? [n.source_label] : [];
                    return (
                      <div
                        key={n.id}
                        className="min-w-0 overflow-hidden rounded-lg border-l-4 p-2.5"
                        style={{ background: SURFACE, borderLeftColor: st.fg }}
                      >
                        <div className="flex min-w-0 items-start justify-between gap-2">
                          <span className="min-w-0 break-words text-sm font-medium text-slate-800">
                            {n.feature_name_sv || n.feature_name}
                          </span>
                          <span
                            className="shrink-0 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium"
                            style={{ background: st.bg, color: st.fg }}
                          >
                            {st.label}
                          </span>
                        </div>
                        <p className="mt-1 break-words text-xs" style={{ color: st.text }}>
                          {n.message_sv}
                        </p>
                        <div className="mt-1 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-xs tabular-nums text-slate-500">
                          <span className="min-w-0 break-words">
                            {sources.join(", ")}
                            {n.occurrence_count ? `${sources.length ? " · " : ""}${n.occurrence_count}×` : ""}
                          </span>
                          {svDateTime(n.updated_at) && (
                            <span className="shrink-0 whitespace-nowrap text-slate-400" title={`Uppdaterad ${n.updated_at}`}>
                              {svDateTime(n.updated_at)}
                            </span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Expandable>
            </div>
          </>
        )}
      </Tile>
    </>
  );
}

/* =========================== buy / sell signals ========================== */

type ReplayCandle = { time: string; close: string };
type ReplayDecision = {
  id: string;
  lineage?: string | null;
  time: string | null;
  action: string;
  confidence: string | null;
  strategy_score: string | null;
  risk_approved: boolean | null;
  risk_reason: string | null;
  market_price_usd: string | null;
  regime: string | null;
  executed_trade_id: string | null;
};
type LiveReplay = { symbol: string; interval_minutes: number; candles: ReplayCandle[]; decisions: ReplayDecision[] };

const RANGES = [
  { k: "6h", minutes: 360, interval: 5 },
  { k: "24h", minutes: 1440, interval: 15 },
  { k: "3d", minutes: 4320, interval: 60 },
] as const;

/** Smooth path through points (Catmull-Rom → cubic Bézier). */
function smoothPath(pts: { x: number; y: number }[]) {
  if (pts.length === 0) return "";
  if (pts.length < 3) return pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  let d = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] ?? pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] ?? p2;
    const c1x = p1.x + (p2.x - p0.x) / 6;
    const c1y = p1.y + (p2.y - p0.y) / 6;
    const c2x = p2.x - (p3.x - p1.x) / 6;
    const c2y = p2.y - (p3.y - p1.y) / 6;
    d += ` C${c1x.toFixed(1)},${c1y.toFixed(1)} ${c2x.toFixed(1)},${c2y.toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)}`;
  }
  return d;
}

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((e) => setW(Math.floor(e[0].contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

type SignalKind = "buy" | "sell" | "hold";
const actionKind = (a: string): SignalKind => {
  const v = a.toLowerCase();
  return v === "buy" ? "buy" : v === "sell" ? "sell" : "hold";
};
type SignalOutcome = "executed" | "approved" | "blocked" | "unevaluated";
const signalOutcome = (d: { executed_trade_id: string | null; risk_approved: boolean | null }): SignalOutcome =>
  d.executed_trade_id ? "executed" : d.risk_approved === true ? "approved" : d.risk_approved === false ? "blocked" : "unevaluated";
const OUTCOME_STYLE: Record<SignalOutcome, { label: string; fg: string }> = {
  executed: { label: "Executed", fg: POS },
  approved: { label: "Approved", fg: "#3f6f99" },
  blocked: { label: "Blocked", fg: NEG },
  unevaluated: { label: "Ej utvärderad", fg: "#64748b" },
};

const counts_hold = (ds: { kind: SignalKind }[]) => ds.filter((d) => d.kind === "hold").length;
const hhmm = (iso: string) =>
  new Date(iso).toLocaleString("sv-SE", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });

/** Buy / Sell signals: price curve with signal markers, score curve and signal mix. */
export function SignalsChartTile({
  apiUrl,
  symbols,
  maxH,
  latestMaxH,
}: {
  apiUrl: string;
  symbols: string[];
  maxH?: number;
  /** Height of the separate "Latest buy / sell" tile rendered after the chart. */
  latestMaxH?: number;
}) {
  const [symbol, setSymbol] = useState<string>(symbols.includes("BTC/USD") ? "BTC/USD" : symbols[0] ?? "BTC/USD");
  const [rangeKey, setRangeKey] = useState<(typeof RANGES)[number]["k"]>("24h");
  const range = RANGES.find((r) => r.k === rangeKey)!;
  const s = useLoad(
    [apiUrl, symbol, rangeKey],
    async (getToken, force) =>
      apiGet<LiveReplay>(
        apiUrl,
        `/v1/agent-replay/live?symbol=${encodeURIComponent(symbol)}&interval_minutes=${range.interval}&minutes=${range.minutes}`,
        await getToken(),
        force,
      ),
    60_000,
  );

  const [wrapRef, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [latestFilter, setLatestFilter] = useState<"all" | "buy" | "sell">("all");
  const [statusFilter, setStatusFilter] = useState<"all" | SignalOutcome>("all");
  const [reasonFilter, setReasonFilter] = useState<string | null>(null);

  const candles = (s.data?.candles ?? [])
    .map((c) => ({ t: new Date(c.time).getTime(), v: num(c.close) }))
    .filter((c): c is { t: number; v: number } => c.v !== null && Number.isFinite(c.t));
  const decisions = (s.data?.decisions ?? [])
    .filter((d) => d.time)
    .map((d) => ({ ...d, t: new Date(d.time as string).getTime(), kind: actionKind(d.action) }))
    .sort((a, b) => a.t - b.t);

  const W = Math.max(width, 320);
  const PRICE_H = 190;
  const SCORE_H = 70;
  const padL = 8;
  const padR = 56;
  const times = [...candles.map((c) => c.t), ...decisions.map((d) => d.t)];
  const t0 = times.length ? Math.min(...times) : 0;
  const t1 = times.length ? Math.max(...times) : 1;
  const span = Math.max(1, t1 - t0);
  const xOf = (t: number) => padL + ((t - t0) / span) * (W - padL - padR);
  const vals = candles.map((c) => c.v);
  const vMin = vals.length ? Math.min(...vals) : 0;
  const vMax = vals.length ? Math.max(...vals) : 1;
  const vPad = (vMax - vMin || vMax * 0.01 || 1) * 0.12;
  const yOf = (v: number) => 12 + (1 - (v - (vMin - vPad)) / (vMax - vMin + 2 * vPad)) * (PRICE_H - 24);
  const priceAt = (t: number) => {
    if (candles.length === 0) return null;
    let best = candles[0];
    for (const c of candles) if (Math.abs(c.t - t) < Math.abs(best.t - t)) best = c;
    return best.v;
  };

  const pricePts = candles.map((c) => ({ x: xOf(c.t), y: yOf(c.v) }));
  const pricePath = smoothPath(pricePts);
  const areaPath = pricePts.length
    ? `${pricePath} L${pricePts[pricePts.length - 1].x.toFixed(1)},${PRICE_H} L${pricePts[0].x.toFixed(1)},${PRICE_H} Z`
    : "";
  const first = vals[0];
  const last = vals[vals.length - 1];
  const change = first && last ? ((last - first) / first) * 100 : null;

  const scored = decisions
    .map((d) => ({ d, sc: num(d.strategy_score) }))
    .filter((x): x is { d: (typeof decisions)[number]; sc: number } => x.sc !== null);
  // Average the score per candle interval so dense bursts of decisions read as one point.
  const bucketMs = range.interval * 60_000;
  const buckets = new Map<number, { sum: number; n: number }>();
  for (const { d, sc } of scored) {
    const k = Math.floor(d.t / bucketMs) * bucketMs;
    const b = buckets.get(k) ?? { sum: 0, n: 0 };
    b.sum += sc;
    b.n += 1;
    buckets.set(k, b);
  }
  const scoreSeries = [...buckets.entries()]
    .sort((x, y) => x[0] - y[0])
    .map(([k, b]) => ({ t: Math.min(t1, k + bucketMs / 2), v: b.sum / b.n }));
  const scMax = Math.max(0.25, ...scoreSeries.map((x) => Math.abs(x.v)));
  const ySc = (v: number) => SCORE_H / 2 - (v / scMax) * (SCORE_H / 2 - 6);
  const scorePts = scoreSeries.map((x) => ({ x: xOf(x.t), y: ySc(x.v) }));
  const showHolds = counts_hold(decisions) <= 40;
  const scorePath = smoothPath(scorePts);
  const scoreArea = scorePts.length
    ? `${scorePath} L${scorePts[scorePts.length - 1].x.toFixed(1)},${SCORE_H / 2} L${scorePts[0].x.toFixed(1)},${SCORE_H / 2} Z`
    : "";

  const counts = { buy: 0, sell: 0, hold: 0 };
  decisions.forEach((d) => (counts[d.kind] += 1));
  const total = decisions.length || 1;
  const executed = decisions.filter((d) => d.executed_trade_id).length;
  const blocked = decisions.filter((d) => d.kind !== "hold" && d.risk_approved === false).length;
  const confs = decisions.map((d) => num(d.confidence)).filter((c): c is number => c !== null);
  const avgConf = confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : null;

  const hd = hover !== null ? decisions[hover] : null;
  const onMove = (e: ReactMouseEvent<SVGSVGElement>) => {
    if (decisions.length === 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - rect.left) / rect.width) * W;
    let bi = 0;
    decisions.forEach((d, i) => {
      if (Math.abs(xOf(d.t) - x) < Math.abs(xOf(decisions[bi].t) - x)) bi = i;
    });
    setHover(Math.abs(xOf(decisions[bi].t) - x) < 24 ? bi : null);
  };

  const markerColor = (k: string) => (k === "buy" ? POS : k === "sell" ? NEG : "#94a3b8");

  // Latest buy / sell list: side filter -> status filter -> blocked-reason filter
  const actionable = decisions.filter((d) => (latestFilter === "all" ? d.kind !== "hold" : d.kind === latestFilter));
  const statusCounts: Record<SignalOutcome, number> = { executed: 0, approved: 0, blocked: 0, unevaluated: 0 };
  actionable.forEach((d) => (statusCounts[signalOutcome(d)] += 1));
  const byStatus = statusFilter === "all" ? actionable : actionable.filter((d) => signalOutcome(d) === statusFilter);
  const reasonCounts = new Map<string, number>();
  if (statusFilter === "blocked")
    byStatus.forEach((d) => {
      const r = d.risk_reason || "unknown";
      reasonCounts.set(r, (reasonCounts.get(r) ?? 0) + 1);
    });
  const shownSignals =
    statusFilter === "blocked" && reasonFilter ? byStatus.filter((d) => (d.risk_reason || "unknown") === reasonFilter) : byStatus;
  const ticks = [vMax, (vMax + vMin) / 2, vMin];

  return (
    <>
    <Tile id="sg-actions" className="md:col-span-4 xl:col-span-8" maxH={maxH}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <TileTitle>Buy / Sell signals</TileTitle>
        <div className="flex flex-wrap items-center gap-1">
          {symbols.map((sym) => (
            <button
              key={sym}
              onClick={() => setSymbol(sym)}
              className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
              style={{ background: sym === symbol ? ACCENT : SURFACE_ALT, color: sym === symbol ? "#fff" : "#64748b" }}
            >
              {sym}
            </button>
          ))}
          <span className="mx-1 h-4 w-px" style={{ background: BORDER }} />
          {RANGES.map((r) => (
            <button
              key={r.k}
              onClick={() => setRangeKey(r.k)}
              className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
              style={{ background: r.k === rangeKey ? "#e2f1ea" : "transparent", color: r.k === rangeKey ? ACCENT : "#64748b" }}
            >
              {r.k}
            </button>
          ))}
        </div>
      </div>

      {/* summary strip */}
      <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
          <Label>Price</Label>
          <p className="text-sm font-semibold tabular-nums text-slate-800">
            {last !== undefined ? plain(last, 2) : "—"}{" "}
            {change !== null && <span style={{ color: toneColor(change) }}>{pct(change, 2)}</span>}
          </p>
        </div>
        <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
          <Label>Signal mix</Label>
          <div className="mt-1.5 flex h-2 w-full overflow-hidden rounded-full" style={{ background: BORDER }}>
            <div style={{ width: `${(counts.buy / total) * 100}%`, background: POS }} />
            <div style={{ width: `${(counts.hold / total) * 100}%`, background: "#cbd5e1" }} />
            <div style={{ width: `${(counts.sell / total) * 100}%`, background: NEG }} />
          </div>
          <p className="mt-1 text-xs tabular-nums text-slate-500">
            <span style={{ color: POS }}>{counts.buy} buy</span> · {counts.hold} hold ·{" "}
            <span style={{ color: NEG }}>{counts.sell} sell</span>
          </p>
        </div>
        <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
          <Label>Avg confidence</Label>
          <p className="text-sm font-semibold tabular-nums text-slate-800">
            {avgConf !== null ? `${Math.round(avgConf * 100)}%` : "—"}
          </p>
          {avgConf !== null && (
            <div className="mt-1">
              <Bar value={avgConf * 100} tone={ACCENT} />
            </div>
          )}
        </div>
        <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
          <Label>Executed / blocked</Label>
          <p className="text-sm font-semibold tabular-nums text-slate-800">
            <span style={{ color: POS }}>{executed}</span> /{" "}
            <span style={{ color: blocked ? NEG : "#334155" }}>{blocked}</span>
          </p>
          <p className="mt-1 text-xs text-slate-500">by risk gate</p>
        </div>
      </div>

      <div ref={wrapRef} className="relative">
        {candles.length === 0 ? (
          <div
            className="flex items-center justify-center rounded-xl"
            style={{ height: PRICE_H + SCORE_H, background: SURFACE_ALT }}
          >
            <Status s={s} empty="No price data for this range." />
          </div>
        ) : (
          <>
            {/* price curve + signal markers */}
            <svg
              width={W}
              height={PRICE_H}
              viewBox={`0 0 ${W} ${PRICE_H}`}
              className="block cursor-pointer"
              onMouseMove={onMove}
              onMouseLeave={() => setHover(null)}
              onClick={() => {
                if (hover !== null) setSelectedId(decisions[hover].id);
              }}
            >
              <defs>
                <linearGradient id="sg-price-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={ACCENT} stopOpacity={0.22} />
                  <stop offset="100%" stopColor={ACCENT} stopOpacity={0} />
                </linearGradient>
              </defs>
              {ticks.map((v, i) => (
                <g key={i}>
                  <line x1={padL} x2={W - padR} y1={yOf(v)} y2={yOf(v)} stroke={BORDER} strokeDasharray="3 4" />
                  <text x={W - padR + 6} y={yOf(v) + 4} fontSize={11} fill="#64748b" className="tabular-nums">
                    {plain(v, v > 100 ? 0 : 2)}
                  </text>
                </g>
              ))}
              <path d={areaPath} fill="url(#sg-price-fill)" />
              <path d={pricePath} fill="none" stroke={ACCENT} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
              {hd && <line x1={xOf(hd.t)} x2={xOf(hd.t)} y1={0} y2={PRICE_H} stroke="#94a3b8" strokeDasharray="2 3" />}
              {decisions.map((d, i) => {
                const pv = num(d.market_price_usd) ?? priceAt(d.t);
                if (pv === null) return null;
                const x = xOf(d.t);
                const y = yOf(pv);
                const c = markerColor(d.kind);
                const active = hover === i;
                if (d.kind === "hold")
                  return showHolds || active ? <circle key={d.id} cx={x} cy={y} r={active ? 4 : 2.5} fill={c} opacity={0.7} /> : null;
                const up = d.kind === "buy";
                const sz = active ? 8 : 6;
                const ty = up ? y + 6 : y - 6;
                const tri = up
                  ? `${x},${ty} ${x - sz},${ty + sz * 1.5} ${x + sz},${ty + sz * 1.5}`
                  : `${x},${ty} ${x - sz},${ty - sz * 1.5} ${x + sz},${ty - sz * 1.5}`;
                return (
                  <g key={d.id}>
                    <polygon
                      points={tri}
                      fill={c}
                      stroke="#fff"
                      strokeWidth={1}
                      opacity={d.risk_approved === false ? 0.45 : 1}
                    />
                    {d.executed_trade_id && <circle cx={x} cy={y} r={3} fill="#fff" stroke={c} strokeWidth={2} />}
                  </g>
                );
              })}
            </svg>

            {/* strategy score curve */}
            <div className="mt-1 flex items-center justify-between">
              <Label>Strategy score</Label>
              <span className="text-xs text-slate-500">above 0 = bullish · below 0 = bearish</span>
            </div>
            <svg width={W} height={SCORE_H} viewBox={`0 0 ${W} ${SCORE_H}`} className="block">
              <defs>
                <clipPath id="sg-score-up">
                  <rect x={0} y={0} width={W} height={SCORE_H / 2} />
                </clipPath>
                <clipPath id="sg-score-down">
                  <rect x={0} y={SCORE_H / 2} width={W} height={SCORE_H / 2} />
                </clipPath>
              </defs>
              <line x1={padL} x2={W - padR} y1={SCORE_H / 2} y2={SCORE_H / 2} stroke={BORDER} />
              {scoreArea && (
                <>
                  <path d={scoreArea} fill={POS} opacity={0.18} clipPath="url(#sg-score-up)" />
                  <path d={scoreArea} fill={NEG} opacity={0.18} clipPath="url(#sg-score-down)" />
                  <path d={scorePath} fill="none" stroke="#475569" strokeWidth={1.5} />
                </>
              )}
              {scored
                .filter(({ d }) => d.kind !== "hold")
                .map(({ d, sc }) => (
                  <circle key={d.id} cx={xOf(d.t)} cy={ySc(sc)} r={2.5} fill={markerColor(d.kind)} />
                ))}
              {hd && <line x1={xOf(hd.t)} x2={xOf(hd.t)} y1={0} y2={SCORE_H} stroke="#94a3b8" strokeDasharray="2 3" />}
              <text x={W - padR + 6} y={10} fontSize={11} fill="#64748b">
                +{scMax.toFixed(2)}
              </text>
              <text x={W - padR + 6} y={SCORE_H / 2 + 4} fontSize={11} fill="#64748b">
                0
              </text>
              <text x={W - padR + 6} y={SCORE_H - 2} fontSize={11} fill="#64748b">
                −{scMax.toFixed(2)}
              </text>
            </svg>

            {/* hover card */}
            {hd && (
              <div
                className="pointer-events-none absolute top-2 z-10 w-56 rounded-xl border p-2.5 text-xs shadow-sm"
                style={{ background: SURFACE, borderColor: BORDER, left: Math.min(Math.max(0, xOf(hd.t) + 12), W - 240) }}
              >
                <div className="mb-1 flex items-center justify-between">
                  <Chip tone={hd.kind === "buy" ? "pos" : hd.kind === "sell" ? "neg" : "neutral"}>{hd.action}</Chip>
                  <span className="tabular-nums text-slate-500">{hhmm(hd.time as string)}</span>
                </div>
                <div className="space-y-0.5 tabular-nums text-slate-600">
                  {num(hd.market_price_usd) !== null && <p>price {plain(num(hd.market_price_usd)!, 2)}</p>}
                  {num(hd.strategy_score) !== null && (
                    <p style={{ color: toneColor(num(hd.strategy_score)!) }}>score {num(hd.strategy_score)!.toFixed(2)}</p>
                  )}
                  {num(hd.confidence) !== null && <p>confidence {Math.round(num(hd.confidence)! * 100)}%</p>}
                  {hd.regime && <p>regime {humanize(hd.regime)}</p>}
                  {hd.lineage && <p>agent {hd.lineage}</p>}
                  {hd.kind !== "hold" && (
                    <p style={{ color: hd.executed_trade_id ? POS : hd.risk_approved === false ? NEG : "#64748b" }}>
                      {hd.executed_trade_id
                        ? "executed"
                        : hd.risk_approved === false
                        ? `blocked · ${humanize(hd.risk_reason)}`
                        : "not executed"}
                    </p>
                  )}
                </div>
              </div>
            )}

            {/* legend */}
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
              <span className="inline-flex items-center gap-1">
                <span style={{ color: POS }}>▲</span> buy
              </span>
              <span className="inline-flex items-center gap-1">
                <span style={{ color: NEG }}>▼</span> sell
              </span>
              <span className="inline-flex items-center gap-1">
                <span style={{ color: "#94a3b8" }}>●</span> hold{showHolds ? "" : " (hidden, many)"}
              </span>
              <span className="inline-flex items-center gap-1">◎ executed</span>
              <span>faded = blocked by risk</span>
              <span>· click a signal for detail</span>
            </div>
          </>
        )}
      </div>

    </Tile>

      {selectedId && (
        <AgentModal onClose={() => setSelectedId(null)}>
          <DecisionDetail apiUrl={apiUrl} decisionId={selectedId} onClose={() => setSelectedId(null)} />
        </AgentModal>
      )}

      {/* LATEST BUY / SELL — own tile, follows the chart's symbol + range */}
      <Tile id="sg-latest" className="md:col-span-6 xl:col-span-12" maxH={latestMaxH}>
        <div
          className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 flex flex-wrap items-center justify-between gap-2 px-5 pb-3 pt-5"
          style={{ background: SURFACE }}
        >
          <span className="flex items-center gap-2">
            <TileTitle>Latest buy / sell</TileTitle>
            <Chip tone="accent">{symbol}</Chip>
            <Chip>{rangeKey}</Chip>
          </span>

          {/* all filters together, top right: side | status | blocked reason */}
          <div className="flex flex-wrap items-center justify-end gap-1">
            {(
              [
                { k: "all", label: "Alla", n: counts.buy + counts.sell, on: ACCENT, onBg: ACCENT },
                { k: "buy", label: "Buy", n: counts.buy, on: POS, onBg: POS },
                { k: "sell", label: "Sell", n: counts.sell, on: NEG, onBg: NEG },
              ] as const
            ).map((f) => {
              const active = latestFilter === f.k;
              return (
                <button
                  key={f.k}
                  type="button"
                  onClick={() => setLatestFilter(f.k)}
                  aria-pressed={active}
                  className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
                  style={{ background: active ? f.onBg : SURFACE_ALT, color: active ? "#fff" : f.k === "all" ? "#64748b" : f.on }}
                >
                  {f.label} <span className="tabular-nums opacity-80">{f.n}</span>
                </button>
              );
            })}

            {actionable.length > 0 && (
              <>
                <span className="mx-1.5 h-4 w-px" style={{ background: BORDER }} aria-hidden />
                <span className="mr-0.5 text-xs text-slate-500">Status</span>
                {(
                  [
                    { k: "all", label: "Alla", n: actionable.length },
                    { k: "executed", label: "Executed", n: statusCounts.executed },
                    { k: "approved", label: "Approved", n: statusCounts.approved },
                    { k: "blocked", label: "Blocked", n: statusCounts.blocked },
                    { k: "unevaluated", label: "Ej utvärderad", n: statusCounts.unevaluated },
                  ] as const
                )
                  .filter((f) => f.k !== "unevaluated" || f.n > 0)
                  .map((f) => {
                    const active = statusFilter === f.k;
                    const st = f.k === "all" ? { fg: ACCENT } : OUTCOME_STYLE[f.k];
                    return (
                      <button
                        key={f.k}
                        type="button"
                        onClick={() => {
                          setStatusFilter(f.k);
                          setReasonFilter(null);
                        }}
                        aria-pressed={active}
                        className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
                        style={{ background: active ? st.fg : SURFACE_ALT, color: active ? "#fff" : f.k === "all" ? "#64748b" : st.fg }}
                      >
                        {f.label} <span className="tabular-nums opacity-80">{f.n}</span>
                      </button>
                    );
                  })}
              </>
            )}

            {statusFilter === "blocked" && reasonCounts.size > 0 && (
              <>
                <span className="mx-1.5 h-4 w-px" style={{ background: BORDER }} aria-hidden />
                <span className="mr-0.5 text-xs text-slate-500">Orsak</span>
                {[...reasonCounts.entries()]
                  .sort((x, y) => y[1] - x[1])
                  .map(([r, n]) => {
                    const active = reasonFilter === r;
                    return (
                      <button
                        key={r}
                        type="button"
                        onClick={() => setReasonFilter(active ? null : r)}
                        aria-pressed={active}
                        className="rounded-full px-2 py-0.5 text-xs font-medium transition-colors"
                        style={{ background: active ? NEG : "#f6e8e8", color: active ? "#fff" : NEG }}
                      >
                        {humanize(r)} <span className="tabular-nums opacity-80">{n}</span>
                      </button>
                    );
                  })}
              </>
            )}
          </div>
        </div>
        {shownSignals.length === 0 ? (
          <Status
            s={s}
            empty={`No ${latestFilter === "all" ? "buy or sell" : latestFilter} signals${
              statusFilter === "all" ? "" : ` (${statusFilter})`
            } for ${symbol} in the last ${rangeKey}.`}
          />
        ) : (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
            {shownSignals
              .slice()
              .reverse()
              .map((d) => {
                const sc = num(d.strategy_score);
                const cf = num(d.confidence);
                const c = markerColor(d.kind);
                return (
                  <button
                    key={d.id}
                    type="button"
                    onClick={() => setSelectedId(d.id)}
                    className="flex items-center gap-3 rounded-xl p-2.5 text-left transition-colors hover:brightness-[0.98]"
                    style={{ background: SURFACE_ALT, outline: selectedId === d.id ? `2px solid ${ACCENT}` : undefined }}
                  >
                    <span
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-semibold"
                      style={{ background: d.kind === "buy" ? "#e4f0ea" : "#f6e8e8", color: c }}
                      aria-hidden
                    >
                      {d.kind === "buy" ? "▲" : "▼"}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold text-slate-800">
                        {d.action} <span className="font-normal text-slate-500">{hhmm(d.time as string)}</span>
                      </p>
                      <p className="truncate text-xs text-slate-500">
                        {d.lineage ?? "—"} ·{" "}
                        <span style={{ color: OUTCOME_STYLE[signalOutcome(d)].fg }}>
                          {OUTCOME_STYLE[signalOutcome(d)].label.toLowerCase()}
                          {signalOutcome(d) === "blocked" && d.risk_reason ? ` · ${humanize(d.risk_reason)}` : ""}
                        </span>
                      </p>
                      {cf !== null && (
                        <div className="mt-1 flex items-center gap-2" title="Konfidens: hur säker agenten är (0–100 %)">
                          <span className="shrink-0 text-xs text-slate-500">konfidens</span>
                          <Bar value={cf * 100} tone={c} />
                          <span className="w-9 shrink-0 text-right text-xs tabular-nums text-slate-500">
                            {Math.round(cf * 100)}%
                          </span>
                        </div>
                      )}
                    </div>
                    {sc !== null && (
                      <span
                        className="flex shrink-0 flex-col items-end leading-tight"
                        title="Strategipoäng: signalens styrka och riktning (−1 till +1)"
                      >
                        <span className="text-sm font-semibold tabular-nums" style={{ color: toneColor(sc) }}>
                          {sc >= 0 ? "+" : ""}
                          {sc.toFixed(2)}
                        </span>
                        <span className="text-xs text-slate-500">score</span>
                      </span>
                    )}
                  </button>
                );
              })}
          </div>
        )}
      </Tile>
    </>
  );
}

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

const scopeLabel = (s: CalibrationScope) => {
  if (!s.scope_type) return "All agents";
  const key = s.scope_key ?? {};
  if (s.scope_type === "lineage") return key.lineage ?? "—";
  if (s.scope_type === "symbol") return key.symbol ?? "—";
  if (s.scope_type === "regime") return humanize(key.primary_regime);
  return humanize(s.scope_type);
};

/** Calibration table for the Edge & calibration tile (lineage + global scopes). */
export function CalibrationTable({ apiUrl }: { apiUrl: string }) {
  const s = useLoad([apiUrl], async (getToken, force) =>
    apiGet<CalibrationRun>(apiUrl, "/v1/learning/confidence-calibration/latest", await getToken(), force),
  );
  const run = s.data;
  if (!run) {
    return (
      <Empty>
        {s.loading
          ? "Loading calibration…"
          : s.error === "HTTP 404"
          ? "No confidence calibration run yet."
          : `Calibration unavailable${s.error ? ` (${s.error})` : ""}.`}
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
              <th className="py-2 pr-3 text-left font-medium">Scope</th>
              <th className="px-3 py-2 text-right font-medium">Samples</th>
              <th className="px-3 py-2 text-right font-medium">Hit rate</th>
              <th className="px-3 py-2 text-right font-medium">Mean conf</th>
              <th className="px-3 py-2 text-right font-medium">Conf gap</th>
              <th className="px-3 py-2 text-right font-medium">Class support</th>
              <th className="px-3 py-2 text-right font-medium">Brier</th>
              <th className="px-3 py-2 text-right font-medium">ECE</th>
              <th className="px-3 py-2 text-center font-medium">Reliability</th>
              <th className="pl-3 py-2 text-right font-medium">Evidence</th>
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
                    {scopeLabel(r)}
                    {r.scope_type && r.scope_type !== "lineage" && (
                      <span className="block text-xs font-normal text-slate-500">{r.scope_type}</span>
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
                    title={gap !== null ? (gap > 0 ? "over-confident" : "under-confident") : undefined}
                  >
                    {gap !== null ? signPp(gap) : "—"}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-xs">
                    <span style={{ color: r.class_support_sufficient ? POS : AMBER }}>
                      {r.class_support_sufficient ? "ok" : "thin"}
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
                      {humanize(r.evidence_status).toLowerCase()}
                    </Chip>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Reliability bars show mean predicted confidence; dots show observed rate (green above / red below). Observational
        only · {run.observation_count} closed trades · {run.created_at.slice(0, 10)}.
      </p>
    </>
  );
}

type MarketRegime = {
  symbol: string;
  observed_at: string;
  regime: {
    primary_regime?: string;
    directional_state?: string;
    volatility_state?: string;
    volatility_ratio?: string | null;
    local_consensus?: string;
    macro_consensus?: string;
    trend_agreement?: boolean;
    local_bias?: string | number | null;
    macro_bias?: string | number | null;
  };
};

/** Regime tile: deterministic market regime from the latest decision, with a
 *  quant-derived fallback while the endpoint is unavailable. */
export function RegimeTile({
  apiUrl,
  symbol,
  fallback,
  newsRegime,
  maxH,
}: {
  apiUrl: string;
  symbol: string | null;
  fallback: { direction: string; agreement: number; timeframes: number };
  newsRegime?: string | null;
  maxH?: number;
}) {
  const s = useLoad(
    [apiUrl, symbol],
    async (getToken, force) =>
      symbol
        ? apiGet<MarketRegime>(apiUrl, `/v1/market-regime/latest?symbol=${encodeURIComponent(symbol)}`, await getToken(), force)
        : null,
    60_000,
  );
  const r = s.data?.regime;
  const dirTone = (d?: string | null): ChipTone => (d === "bullish" ? "pos" : d === "bearish" ? "neg" : "neutral");
  const biasBar = (label: string, v: number | null) =>
    v === null ? null : (
      <div>
        <div className="mb-1 flex items-center justify-between">
          <span className="text-sm text-slate-600">{label}</span>
          <span className="text-sm font-semibold tabular-nums" style={{ color: toneColor(v) }}>
            {v >= 0 ? "+" : ""}
            {v.toFixed(2)}
          </span>
        </div>
        {/* centred bias bar: −1 … 0 … +1 */}
        <div className="relative h-2 w-full overflow-hidden rounded-full" style={{ background: SURFACE_ALT }}>
          <div className="absolute inset-y-0 left-1/2 w-px" style={{ background: BORDER }} />
          <div
            className="absolute inset-y-0 rounded-full"
            style={{
              background: v >= 0 ? POS : NEG,
              left: v >= 0 ? "50%" : `${50 - Math.min(1, Math.abs(v)) * 50}%`,
              width: `${Math.min(1, Math.abs(v)) * 50}%`,
            }}
          />
        </div>
      </div>
    );

  return (
    <Tile className="md:col-span-2 xl:col-span-3" maxH={maxH}>
      <TileTitle>Regime</TileTitle>
      {!symbol ? (
        <div className="mt-3">
          <Empty>No market data.</Empty>
        </div>
      ) : r ? (
        <div className="mt-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-sm text-slate-600">Primary</span>
            <Chip tone="accent">{humanize(r.primary_regime)}</Chip>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-sm text-slate-600">Direction</span>
            <Chip tone={dirTone(r.directional_state)}>{humanize(r.directional_state)}</Chip>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-sm text-slate-600">Volatility</span>
            <Chip>
              {humanize(r.volatility_state)}
              {num(r.volatility_ratio ?? null) !== null ? ` · ×${num(r.volatility_ratio ?? null)!.toFixed(2)}` : ""}
            </Chip>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-sm text-slate-600">Trend agreement</span>
            <Chip tone={r.trend_agreement ? "pos" : "warn"}>
              {r.trend_agreement ? "local = macro" : `${r.local_consensus ?? "—"} / ${r.macro_consensus ?? "—"}`}
            </Chip>
          </div>
          {biasBar("Local bias", num(r.local_bias ?? null))}
          {biasBar("Macro bias", num(r.macro_bias ?? null))}
          <p className="text-xs text-slate-500 tabular-nums">
            {s.data?.symbol} · {s.data?.observed_at.slice(11, 16)} UTC
          </p>
        </div>
      ) : (
        <div className="mt-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-sm text-slate-600">Symbol</span>
            <Chip tone="accent">{symbol}</Chip>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-sm text-slate-600">Direction</span>
            <Chip tone={dirTone(fallback.direction)}>{fallback.direction}</Chip>
          </div>
          {newsRegime && (
            <div className="flex items-center justify-between">
              <span className="text-sm text-slate-600">News regime</span>
              <Chip>{humanize(newsRegime)}</Chip>
            </div>
          )}
          <div>
            <div className="mb-1 flex items-center justify-between">
              <span className="text-sm text-slate-600">Trend agreement</span>
              <span className="text-sm font-semibold tabular-nums text-slate-800">{Math.round(fallback.agreement * 100)}%</span>
            </div>
            <Bar value={fallback.agreement * 100} tone={ACCENT} />
            <p className="mt-1 text-xs text-slate-500">
              {fallback.timeframes} timeframes · quant bias{s.loading ? "" : " (regime endpoint unavailable)"}
            </p>
          </div>
        </div>
      )}
    </Tile>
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
  const h = s.data;
  if (!h) {
    return (
      <div className="mt-3 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
        <Label>Champion health</Label>
        <p className="mt-1 text-xs text-slate-500">
          {s.loading ? "Loading…" : `Unavailable${s.error ? ` (${s.error})` : ""}.`}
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
      <div className="flex items-center justify-between">
        <Label>Champion health</Label>
        <Chip tone={HEALTH_TONE[h.status] ?? "neutral"}>{humanize(h.status).toLowerCase()}</Chip>
      </div>
      <p className="mt-1 text-xs tabular-nums text-slate-500">
        last {h.recent_sample_size} of {h.recent_window} forward trades vs {h.prior_sample_size} before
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
        <Stat k="recent mean" v={recent !== null ? pct(recent, 2) : "—"} tone={recent !== null ? toneColor(recent) : undefined} />
        <Stat k="prior mean" v={prior !== null ? pct(prior, 2) : "—"} />
        <Stat k="Δ vs prior" v={delta !== null ? signPp(delta, 2) : "—"} tone={delta !== null ? toneColor(delta) : undefined} />
        <Stat k="excess" v={excess !== null ? pct(excess, 2) : "—"} tone={excess !== null ? toneColor(excess) : undefined} />
        <Stat k="trade PnL" v={tradePnl !== null ? signUsd(tradePnl, 2) : "—"} tone={tradePnl !== null ? toneColor(tradePnl) : undefined} />
        <Stat k="loss streak" v={streak ?? "—"} tone={streak !== null && streak >= 5 ? NEG : undefined} />
      </div>

      {posRate !== null && (
        <div className="mt-2">
          <div className="mb-1 flex items-center justify-between text-xs">
            <span className="text-slate-500">positive trades</span>
            <span className="tabular-nums text-slate-700">{Math.round(posRate * 100)}%</span>
          </div>
          <Bar value={posRate * 100} tone={posRate >= 0.5 ? POS : AMBER} />
        </div>
      )}

      {(h.reasons ?? []).length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {(h.reasons ?? []).map((r) => (
            <Chip key={r} tone={r === "forward_metrics_stable" ? "pos" : "neutral"}>
              {humanize(r)}
            </Chip>
          ))}
        </div>
      )}
      <p className="mt-2 text-xs text-slate-400">advisory only · no automatic rollback</p>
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
  const d = s.data;
  if (!d) {
    return (
      <div className="mt-4 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
        <Label>Correlated exposure</Label>
        <p className="mt-1 text-xs text-slate-500">
          {s.loading
            ? "Loading…"
            : s.error === "HTTP 404"
            ? "Not evaluated yet — computed on BUY decisions with open exposure."
            : `Unavailable${s.error ? ` (${s.error})` : ""}.`}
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
        <Label>Correlated exposure</Label>
        <span className="flex items-center gap-2">
          <span className="text-xs tabular-nums text-slate-500">{d.evaluated_at.slice(0, 16).replace("T", " ")}</span>
          <Chip tone={ready ? "neutral" : "warn"}>{humanize(c.status).toLowerCase()}</Chip>
        </span>
      </div>
      {ready ? (
        <div className="mt-2 grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="space-y-2">
            {[
              { k: "Raw exposure", v: raw, tone: ACCENT },
              { k: "Effective (correlation-adjusted)", v: eff, tone: eff !== null && raw !== null && eff > raw * 1.25 ? AMBER : ACCENT },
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
                <span className="text-xs text-slate-500">largest cluster</span>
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
              1h return correlation · cluster at ≥ {num(c.correlation_threshold ?? null)?.toFixed(2) ?? "0.70"}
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
            ? "Only one symbol with exposure — nothing to correlate."
            : "Not enough overlapping price history to correlate."}
          {raw !== null ? ` Raw exposure ${usd(raw, 2)}.` : ""}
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

const INTEGRITY_LABELS: [string, string][] = [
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
  const p = s.data;
  return (
    <div>
      <div className="flex items-center justify-between">
        <span className="text-lg font-semibold text-slate-800">Decision detail</span>
        <button onClick={onClose} className="rounded-md px-2 py-0.5 text-xs text-slate-500 hover:bg-black/[0.04]">
          stäng ✕
        </button>
      </div>
      {!p ? (
        <p className="mt-1 text-xs text-slate-500">{s.loading ? "Loading…" : `Unavailable${s.error ? ` (${s.error})` : ""}.`}</p>
      ) : (
        <DecisionDetailBody p={p} />
      )}
    </div>
  );
}

function DecisionDetailBody({ p }: { p: Provenance }) {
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
          {d.agent_number ? ` #${d.agent_number}` : ""} · {hhmm(d.created_at)}
        </span>
        {score !== null && (
          <span className="text-xs font-semibold tabular-nums" style={{ color: toneColor(score) }}>
            score {score >= 0 ? "+" : ""}
            {score.toFixed(2)}
          </span>
        )}
        {conf !== null && <span className="text-xs tabular-nums text-slate-500">conf {Math.round(conf * 100)}%</span>}
      </div>
      {d.rationale_summary && <p className="text-xs text-slate-500">{d.rationale_summary}</p>}

      {/* integrity checklist */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        <Chip tone={linked >= 4 ? "pos" : "neutral"}>
          {linked}/{INTEGRITY_LABELS.length} linked
        </Chip>
        {INTEGRITY_LABELS.map(([k, label]) => (
          <span key={k} className="tabular-nums" style={{ color: integ[k] ? POS : "#94a3b8" }}>
            {integ[k] ? "✓" : "—"} {label}
          </span>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {/* risk + freshness gate */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>Risk gate</Label>
          {risk ? (
            <>
              <p className="mt-1 text-xs tabular-nums text-slate-700">
                {req !== null ? usd(req, 2) : "—"} → <span className="font-semibold">{appr !== null ? usd(appr, 2) : "—"}</span>
              </p>
              <p className="text-xs" style={{ color: risk.approved ? POS : NEG }}>
                {risk.approved ? "approved" : "blocked"} · {humanize(risk.reason)}
              </p>
              {age !== null && (
                <div className="mt-2">
                  <div className="mb-1 flex items-center justify-between text-xs">
                    <span className="text-slate-500">quote age</span>
                    <span className="tabular-nums" style={{ color: maxAge !== null && age > maxAge ? NEG : "#334155" }}>
                      {age.toFixed(1)}s{maxAge !== null ? ` / ${maxAge}s` : ""}
                    </span>
                  </div>
                  {maxAge !== null && <Bar value={(age / maxAge) * 100} tone={age > maxAge ? NEG : ACCENT} />}
                </div>
              )}
            </>
          ) : (
            <p className="mt-1 text-xs text-slate-500">No risk evaluation.</p>
          )}
        </div>

        {/* experience recall */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <div className="flex items-center justify-between">
            <Label>Experience recall</Label>
            <span className="text-xs text-slate-500">{humanize(rec?.status)}</span>
          </div>
          {(rec?.recalled_count ?? 0) > 0 ? (
            <>
              <div className="mt-2 flex h-2 w-full overflow-hidden rounded-full" style={{ background: BORDER }}>
                <div style={{ width: `${(wins / tot) * 100}%`, background: POS }} />
                <div style={{ width: `${(flats / tot) * 100}%`, background: "#cbd5e1" }} />
                <div style={{ width: `${(losses / tot) * 100}%`, background: NEG }} />
              </div>
              <p className="mt-1 text-xs tabular-nums text-slate-500">
                <span style={{ color: POS }}>{wins}W</span> · {flats}F · <span style={{ color: NEG }}>{losses}L</span>
                {num(sum.mean_net_return_pct ?? null) !== null && (
                  <> · mean {pct(num(sum.mean_net_return_pct ?? null)!, 2)}</>
                )}
              </p>
              <div className="mt-1.5 space-y-0.5">
                {(rec?.recalled_outcomes ?? []).map((o) => {
                  const r = num(o.net_return_pct ?? null);
                  return (
                    <div key={o.outcome_id} className="flex items-center justify-between text-xs tabular-nums">
                      <span className="text-slate-600">
                        {o.closed_at?.slice(5, 10) ?? "—"} · {humanize(o.entry_primary_regime)}
                        {o.matches?.strategy_version ? " · same ver." : ""}
                      </span>
                      <span style={{ color: r !== null ? toneColor(r) : "#94a3b8" }}>{r !== null ? pct(r, 2) : "—"}</span>
                    </div>
                  );
                })}
              </div>
            </>
          ) : (
            <p className="mt-1 text-xs text-slate-500">No similar closed trades recalled.</p>
          )}
        </div>

        {/* AI grounding + order lifecycle */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <div className="flex items-center justify-between">
            <Label>AI grounding</Label>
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
                    <span className="truncate text-slate-600">{roleName(o.role)}</span>
                    <span style={{ color: o.status === "NOT_VERIFIABLE" ? AMBER : POS }}>{humanize(o.status).toLowerCase()}</span>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <p className="mt-1 text-xs text-slate-500">No AI outputs on this decision.</p>
          )}
          {(p.execution_order_events ?? []).length > 0 && (
            <div className="mt-2 border-t pt-2" style={{ borderColor: BORDER }}>
              <Label>Order lifecycle</Label>
              <div className="mt-1 flex flex-wrap items-center gap-1 text-xs">
                {(p.execution_order_events ?? []).map((e, i) => (
                  <span key={i} className="inline-flex items-center gap-1">
                    {i > 0 && <span className="text-slate-400">→</span>}
                    <Chip tone={e.status === "filled" ? "pos" : e.status === "rejected" || e.status === "cancelled" ? "neg" : "neutral"}>
                      {e.status}
                    </Chip>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
      <p className="text-xs text-slate-400">Read-only provenance · recall and grounding have no effect on the decision.</p>
    </div>
  );
}

const roleName = (r: string) =>
  r === "quant" ? "Quant" : r === "macro" ? "Macro" : r === "critic" ? "Critic" : r === "synthesis" ? "Synthesis" : humanize(r);

/* ============================== agent colony ============================= */

export type ColonyAgent = {
  id: string;
  agent_number: number;
  parent_id?: string | null;
  generation?: number;
  lineage: string;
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

const agentState = (a: ColonyAgent) => (a.lifecycle_state ?? a.status ?? "unknown").toLowerCase();
const isRetired = (a: ColonyAgent) => ["dead", "retired", "terminal"].includes(agentState(a)) || a.status === "dead";

/** Capability lamps use clear traffic-light colours (not the muted text tones). */
const LAMP = { green: "#22c55e", yellow: "#facc15", red: "#ef4444", off: "#cbd5e1" };
const CAP_STYLE: Record<string, { color: string; label: string }> = {
  READY: { color: LAMP.green, label: "Ready" },
  CURRENTLY_UNREACHABLE: { color: LAMP.yellow, label: "Currently unreachable" },
  INCOMPATIBLE_WITH_RUNTIME: { color: LAMP.red, label: "Incompatible with runtime" },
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

function relTime(iso: string | null | undefined, nowMs: number | null) {
  if (!iso || nowMs === null) return "—";
  const m = Math.max(0, Math.round((nowMs - new Date(iso).getTime()) / 60000));
  if (m < 60) return `${m}m`;
  const h = Math.round(m / 60);
  return h < 48 ? `${h}h` : `${Math.round(h / 24)}d`;
}

/** Agent colony: one card per agent (equity, P&L, risk, capability), click for lifecycle. */
export function ColonyTile({
  agents,
  capabilities,
  maxH,
}: {
  agents: ColonyAgent[];
  capabilities: ColonyCapability[];
  maxH?: number;
}) {
  const [filter, setFilter] = useState<ColonyFilter>("all");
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
    { k: "all", label: "Alla" },
    { k: "active", label: "Aktiva" },
    { k: "probation", label: "Probation" },
    { k: "retired", label: "Pensionerade" },
  ];

  return (
    <Tile id="sg-colony" className="md:col-span-6 xl:col-span-12" maxH={maxH}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2">
          <TileTitle>Agent colony</TileTitle>
          <button
            type="button"
            onClick={refresh}
            disabled={refreshing}
            title="Uppdatera agentdata"
            aria-label="Uppdatera agentdata"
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
              {new Date(refreshedAt).toLocaleTimeString("sv-SE", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
            </span>
          )}
        </span>
        <div className="flex flex-wrap items-center gap-1">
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
      </div>

      {agents.length === 0 ? (
        <Empty>No agents in the colony.</Empty>
      ) : (
        <>
          {selected && (
            <AgentModal onClose={() => setSelectedId(null)}>
              <ColonyAgentDetail agent={selected} capability={capBy.get(selected.lineage)} onClose={() => setSelectedId(null)} />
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
              const capStyle = cap ? CAP_STYLE[cap.status] ?? { color: "#94a3b8", label: humanize(cap.status) } : null;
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
                        title={cap ? `${capStyle?.label}: ${cap.reason}` : "Capability status unavailable"}
                      />
                      <span className="truncate text-sm font-semibold text-slate-800">{a.lineage}</span>
                    </span>
                    <Chip tone={st === "active" ? "pos" : st === "probation" ? "warn" : retired ? "neg" : "neutral"}>{st}</Chip>
                  </div>
                  <p className="mt-0.5 text-[11px] tabular-nums text-slate-400">
                    #{a.agent_number} · G{a.generation ?? 0}
                    {a.trading_style ? ` · ${humanize(a.trading_style)}` : ""}
                    {a.reproduction_count ? ` · ${a.reproduction_count} births` : ""}
                  </p>

                  {/* equity */}
                  <div className="mt-3">
                    <p className="text-2xl font-bold leading-none tracking-tight tabular-nums text-slate-900">{usd(equity, 2)}</p>
                    <p className="mt-1 text-xs tabular-nums" style={{ color: toneColor(pnl) }}>
                      {signUsd(pnl, 2)}
                      {pnlPct !== null ? ` (${pct(pnlPct, 1)})` : ""}
                      <span className="text-slate-400"> since birth</span>
                    </p>
                  </div>

                  {/* key figures */}
                  <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2.5 border-t pt-3" style={{ borderColor: BORDER }}>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">Expectancy</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: er !== null ? toneColor(er) : "#64748b" }}>
                        {er !== null ? `${er >= 0 ? "+" : ""}${er.toFixed(2)}R` : "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">Episodes</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900">{a.completed_episodes ?? 0}</dd>
                    </div>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">Drawdown</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: dd !== null && dd > 10 ? NEG : "#1f2937" }}>
                        {dd !== null ? `${dd.toFixed(1)}%` : "—"}
                        {rm !== null && <span className="text-xs font-normal text-slate-400"> ×{rm.toFixed(2)}</span>}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-400">Last trade</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: side === "buy" ? POS : side === "sell" ? NEG : "#64748b" }}>
                        {side ? (
                          <>
                            {side}
                            <span className="text-xs font-normal text-slate-400"> {relTime(a.last_trade_at, nowMs)} ago</span>
                          </>
                        ) : (
                          <span className="font-normal text-slate-400">none yet</span>
                        )}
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
                      {a.stalled && <Chip tone="warn">stalled</Chip>}
                      {a.execution_halted && <Chip tone="neg">halted</Chip>}
                      {(a.provider || a.model) && (
                        <span className="truncate text-slate-400">{[a.provider, a.model].filter(Boolean).join("/")}</span>
                      )}
                    </div>
                  )}
                </button>
              );
            })}
          </div>
          {shown.length === 0 && <Empty>No agents match this filter.</Empty>}
        </>
      )}
    </Tile>
  );
}

/** Centered modal rendered on document.body (escapes the tile's scroll clipping). */
function AgentModal({ onClose, children }: { onClose: () => void; children: ReactNode }) {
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
      className="fixed inset-0 z-[1000] flex items-center justify-center p-4"
      style={{ background: "rgba(15, 23, 42, 0.35)" }}
      onClick={onClose}
      role="dialog"
      aria-modal="true"
    >
      <div
        className="sage-scroll max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-2xl border p-5 shadow-2xl"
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
  agent: a,
  capability,
  onClose,
}: {
  agent: ColonyAgent;
  capability?: ColonyCapability;
  onClose: () => void;
}) {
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
  const capStyle = capability ? CAP_STYLE[capability.status] ?? { color: "#94a3b8", label: humanize(capability.status) } : null;
  const fmtR = (v: number | null) => (v !== null ? `${v >= 0 ? "+" : ""}${v.toFixed(2)}R` : "—");
  const modelLabel = [a.provider, a.model].filter(Boolean).join("/");

  return (
    <div className="space-y-3">
      {/* header */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-lg font-semibold text-slate-900">{a.lineage}</span>
            <Chip tone={st === "active" ? "pos" : st === "probation" ? "warn" : isRetired(a) ? "neg" : "neutral"}>{st}</Chip>
            {a.execution_halted && <Chip tone="neg">halted</Chip>}
            {a.stalled && <Chip tone="warn">stalled</Chip>}
          </div>
          <p className="mt-0.5 text-xs tabular-nums text-slate-400">
            #{a.agent_number} · G{a.generation ?? 0}
            {a.trading_style ? ` · ${humanize(a.trading_style)}` : ""}
            {a.born_at ? ` · born ${a.born_at.slice(0, 10)}` : ""}
            {modelLabel ? ` · ${modelLabel}` : ""}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Stäng"
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-slate-500 hover:bg-black/[0.05]"
        >
          ✕
        </button>
      </div>

      {/* capability */}
      {capability && (
        <div className="flex items-start gap-2 rounded-xl border p-3" style={{ borderColor: capStyle?.color ?? BORDER, background: SURFACE }}>
          <Lamp color={capStyle?.color ?? LAMP.off} className="mt-1" />
          <div className="min-w-0 text-xs">
            <p className="font-semibold text-slate-800">{capStyle?.label}</p>
            <p className="text-slate-600">{capability.reason}</p>
            {capability.current_state_max_score != null && capability.entry_threshold != null && (
              <p className="mt-0.5 tabular-nums text-slate-500">
                max reachable score {capability.current_state_max_score.toFixed(2)} vs entry threshold {capability.entry_threshold.toFixed(2)}
              </p>
            )}
          </div>
        </div>
      )}

      {/* capital + risk side by side */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <DetailSection title="Capital">
          <p className="text-2xl font-bold leading-none tracking-tight tabular-nums text-slate-900">{usd(equity, 2)}</p>
          <p className="mt-1 text-xs tabular-nums" style={{ color: toneColor(pnl) }}>
            {signUsd(pnl, 2)}
            {pnlPct !== null ? ` (${pct(pnlPct, 1)})` : ""}
            <span className="text-slate-400"> since birth</span>
          </p>
          <div className="mt-3 grid grid-cols-3 gap-2">
            <DetailFigure label="Birth" value={usd(birth, 2)} />
            <DetailFigure label="Peak" value={a.peak_net_equity_usd ? usd(num(a.peak_net_equity_usd) ?? 0, 2) : "—"} />
            <DetailFigure label="AI cost" value={usd(num(a.cumulative_ai_cost_usd ?? null) ?? 0, 2)} color="#64748b" />
          </div>
          <p className="mt-2 text-[11px] text-slate-400">AI cost is tracked separately and not deducted from equity.</p>
        </DetailSection>

        <DetailSection title="Risk & edge">
          <div className="grid grid-cols-3 gap-2">
            <DetailFigure label="Drawdown" value={dd !== null ? `${dd.toFixed(1)}%` : "—"} color={dd !== null && dd > 10 ? NEG : undefined} />
            <DetailFigure label="Risk ×" value={rm !== null ? rm.toFixed(2) : "—"} />
            <DetailFigure label="Episodes" value={`${a.completed_episodes ?? 0}`} />
          </div>
          {dd !== null && (
            <div className="mt-2">
              <Bar value={Math.min(100, dd * 4)} tone={dd > 10 ? NEG : dd > 5 ? AMBER : ACCENT} />
            </div>
          )}
          <p className="mt-3 text-[10px] font-medium uppercase tracking-wider text-slate-400">Expectancy</p>
          <div className="mt-0.5 grid grid-cols-3 gap-2">
            <DetailFigure label="Last 10" value={fmtR(e10)} color={e10 !== null ? toneColor(e10) : undefined} />
            <DetailFigure label="Last 20" value={fmtR(e20)} color={e20 !== null ? toneColor(e20) : undefined} />
            <DetailFigure label="Last 40" value={fmtR(e40)} color={e40 !== null ? toneColor(e40) : undefined} />
          </div>
          <p className="mt-2 text-[11px] text-slate-400">
            {a.reliable_lifecycle_episodes ?? 0} of {a.completed_episodes ?? 0} episodes count as reliable evidence.
          </p>
        </DetailSection>
      </div>

      {/* lifecycle */}
      <DetailSection title="Lifecycle">
        <div className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
          <DetailRow label="Lifecycle policy" value={a.lifecycle_policy_version ?? "legacy"} />
          <DetailRow label="Risk policy" value={a.risk_policy_version ?? "legacy"} />
          {a.last_trade_at && (
            <DetailRow
              label="Last trade"
              value={`${a.last_trade_side ?? ""} ${a.last_trade_at.slice(0, 16).replace("T", " ")}`.trim()}
              color={a.last_trade_side === "buy" ? POS : a.last_trade_side === "sell" ? NEG : undefined}
            />
          )}
          {a.probation_started_at && <DetailRow label="Probation since" value={a.probation_started_at.slice(0, 10)} color={AMBER} />}
          {a.reactivated_at && <DetailRow label="Reactivated" value={a.reactivated_at.slice(0, 10)} color={POS} />}
          {a.retired_at && <DetailRow label="Retired" value={a.retired_at.slice(0, 10)} color={NEG} />}
          {a.latest_lifecycle_reason && <DetailRow label="Latest reason" value={humanize(a.latest_lifecycle_reason)} />}
          {a.execution_halt_reason && <DetailRow label="Halt reason" value={a.execution_halt_reason} color={NEG} />}
          {a.death_reason && <DetailRow label="Death reason" value={a.death_reason} color={NEG} />}
        </div>
        {(a.lifecycle_history ?? []).length > 0 && (
          <div className="mt-3 border-t pt-3" style={{ borderColor: BORDER }}>
            <p className="text-[10px] font-medium uppercase tracking-wider text-slate-400">History</p>
            <div className="mt-2">
              <LifecycleTimeline
                rows={(a.lifecycle_history ?? []).slice(0, 12).map((h) => ({
                  label: `${h.from_state ?? "—"} → ${h.to_state}`,
                  reason: h.reason,
                  at: h.created_at,
                }))}
              />
            </div>
          </div>
        )}
      </DetailSection>
    </div>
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
