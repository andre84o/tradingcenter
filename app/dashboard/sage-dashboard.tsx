"use client";

// Real /dashboard rendered as the approved "Sage Garden" bento layout.
// Visual layout is ported 1:1 from app/design-demos/variants/sage-garden.tsx
// (sticky left section-nav + bento mosaic tiles + Sage palette + L/S/XS type),
// but every tile is fed REAL data via props. Data-heavy interactive sections
// (chart, research, learning, challengers) arrive as render-prop node slots so
// they keep full functionality; those slots are lazy-mounted on first
// scroll-into-view / nav activation for performance.

import {
  useState,
  useEffect,
  useRef,
  useCallback,
  type ReactNode,
} from "react";

import { SAGE, toneColor, usd, signUsd, plain, num } from "./sage-ui";
import type { PaperMonitoring } from "./paper-monitoring-section";
import type { MarketIntelligenceSnapshot } from "./market-intelligence-card";

/* ----------------------------- palette tokens ----------------------------- */
const ACCENT = SAGE.ACCENT;
const POS = SAGE.POS;
const NEG = SAGE.NEG;
const AMBER = SAGE.AMBER;
const SURFACE = SAGE.SURFACE;
const SURFACE_ALT = SAGE.SURFACE_ALT;
const BORDER = SAGE.BORDER;

/* ------------------------------ real data types ---------------------------- */
type OverviewSummary = {
  active_agents: number;
  dead_agents: number;
  total_agents_created: number;
  generations: number;
  total_net_equity_usd: string;
  total_ai_cost_usd: string;
  open_positions: number;
  reproductions: number;
};

type Position = {
  agent_id: string;
  symbol: string;
  quantity: string;
  average_entry_price_usd: string;
  stop_loss_price_usd: string | null;
  take_profit_price_usd: string | null;
  opened_at: string;
  max_exit_at: string | null;
  updated_at: string;
};

type RecentTrade = {
  id: string;
  agent_id: string;
  agent_name: string;
  symbol: string;
  side: string;
  quantity: string;
  average_price: string;
  realized_pnl_usd: string;
  exchange_fee_usd: string;
  slippage_cost_usd: string;
  created_at: string;
};

type QuantRow = {
  symbol: string;
  interval_minutes: number;
  close_price: string;
  rsi_14: string;
  score: string;
  bias: string;
  calculated_at: string;
};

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

type ShadowRow = PaperMonitoring["shadow_summary"][number];

export type SageDashboardProps = {
  summary: OverviewSummary;
  monitoring: PaperMonitoring | null | undefined;
  positions: Position[];
  recentTrades: RecentTrade[];
  quantRows: QuantRow[];
  decisions: DecisionRow[];
  shadowRows: ShadowRow[];
  marketIntelligence: MarketIntelligenceSnapshot | null;
  /** Full OverviewContent block (portfolio + positions + trade blotter + fleet w/ slide-over). */
  overviewSlot: ReactNode;
  /** TradingChartSection. */
  chartSlot: ReactNode;
  /** ResearchSection (sub-tabs + ExperimentPopup). */
  researchSlot: ReactNode;
  /** Learning + research-learning + capability sections. */
  learningSlot: ReactNode;
  /** ChallengerHistorySection. */
  challengerSlot: ReactNode;
  /** Header slots (reused from overview-content). */
  headerLeft: ReactNode;
  headerRight: ReactNode;
  /** Right system panel (SystemSidebar) rendered as-is. */
  systemSidebar: ReactNode;
  /** Optional backtest block. */
  backtestSlot?: ReactNode;
};

/* ------------------------------- formatters -------------------------------- */
const pct = (n: number, d = 1) => `${n >= 0 ? "+" : ""}${n.toFixed(d)}%`;

/* --------------------------------- atoms ----------------------------------- */
function Tile({
  className = "",
  id,
  children,
}: {
  className?: string;
  id?: string;
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      className={`scroll-mt-6 rounded-2xl border p-5 ${className}`}
      style={{ background: SURFACE, borderColor: BORDER }}
    >
      {children}
    </section>
  );
}

function TileTitle({ children }: { children: ReactNode }) {
  return <h2 className="text-lg font-semibold tracking-tight text-slate-800">{children}</h2>;
}

function Label({ children }: { children: ReactNode }) {
  return <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{children}</p>;
}

function Chip({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "pos" | "neg" | "accent" | "warn";
}) {
  const styles: Record<string, { bg: string; fg: string }> = {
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

function Bar({ value, tone = ACCENT }: { value: number; tone?: string }) {
  const w = Math.max(0, Math.min(100, value));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full" style={{ background: SURFACE_ALT }}>
      <div className="h-full rounded-full" style={{ width: `${w}%`, background: tone }} />
    </div>
  );
}

/** Lazy slot: only mounts its children once scrolled into view (or forced). */
function LazySlot({
  children,
  forceMount = false,
  minHeight = 240,
}: {
  children: ReactNode;
  forceMount?: boolean;
  minHeight?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    if (mounted || forceMount) return;
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      setMounted(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setMounted(true);
          observer.disconnect();
        }
      },
      { rootMargin: "300px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [mounted, forceMount]);

  return (
    <div ref={ref}>
      {mounted || forceMount ? (
        children
      ) : (
        <div
          className="flex items-center justify-center rounded-xl text-xs text-slate-400"
          style={{ minHeight, background: SURFACE_ALT }}
        >
          Loading…
        </div>
      )}
    </div>
  );
}

/* --------------------------- derived helpers ------------------------------- */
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
  if (role === "synthesis") return "OpenAI Synthesis";
  return role;
}

function tfLabel(minutes: number) {
  return `${minutes}m`;
}

function timeAgo(value: string, nowMs: number): string {
  const parsed = new Date(value).getTime();
  if (Number.isNaN(parsed)) return "—";
  const diffSec = Math.max(0, Math.floor((nowMs - parsed) / 1000));
  if (diffSec < 60) return `${diffSec}s`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h`;
  return `${Math.floor(diffHr / 24)}d`;
}

function TimeAgo({ value }: { value: string }) {
  const [nowMs, setNowMs] = useState<number | null>(null);
  useEffect(() => {
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);
  if (nowMs === null) return null;
  return <>{timeAgo(value, nowMs)}</>;
}

/* --------------------------- left-nav sections ----------------------------- */
const SECTIONS = [
  { id: "sg-portfolio", label: "Portfolio" },
  { id: "sg-market", label: "Market" },
  { id: "sg-intel", label: "Market intelligence" },
  { id: "sg-signals", label: "Signals & accuracy" },
  { id: "sg-actions", label: "Buy / Sell signals" },
  { id: "sg-chart", label: "Trading chart" },
  { id: "sg-research", label: "Strategy Lab" },
  { id: "sg-challengers", label: "Challengers" },
  { id: "sg-learning", label: "Learning" },
  { id: "sg-system", label: "System" },
] as const;

/* ------------------------------- component --------------------------------- */
export function SageDashboard({
  summary,
  monitoring,
  positions,
  recentTrades,
  quantRows,
  decisions,
  shadowRows,
  marketIntelligence,
  overviewSlot,
  chartSlot,
  researchSlot,
  learningSlot,
  challengerSlot,
  headerLeft,
  headerRight,
  systemSidebar,
  backtestSlot,
}: SageDashboardProps) {
  const [active, setActive] = useState<string>("sg-portfolio");
  // Slots that have been activated via the nav are force-mounted immediately.
  const [forced, setForced] = useState<Record<string, boolean>>({});

  const go = useCallback((id: string) => {
    setActive(id);
    setForced((prev) => (prev[id] ? prev : { ...prev, [id]: true }));
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  /* --- Portfolio (real) --- */
  const risk = monitoring?.risk;
  const budget = monitoring?.ai_budget;
  const equity = num(summary.total_net_equity_usd) ?? 0;
  const dayPnl = risk?.available ? num(risk.daily_pnl_usd) ?? 0 : null;
  const exposure = risk?.available ? num(risk.total_exposure_usd) : null;
  const exposureLimit = risk?.available ? num(risk.exposure_limit_usd) : null;
  const exposurePct = risk?.available ? num(risk.exposure_pct) : null;
  const dailyLoss = risk?.available ? num(risk.daily_loss_usd) : null;
  const dailyLossLimit = risk?.available ? num(risk.daily_loss_limit_usd) : null;
  const dailyLossUtil = risk?.available ? num(risk.daily_loss_utilization_pct) : null;
  const aiDay = budget?.available ? num(budget.daily_spend_usd) : null;
  const aiHour = budget?.available ? num(budget.hourly_spend_usd) : null;

  /* --- Market (real quant grid) --- */
  const symbols = Array.from(new Set(quantRows.map((q) => q.symbol)));

  /* --- Market intelligence (real snapshot) --- */
  const news = marketIntelligence?.news_context ?? {};
  const macro = marketIntelligence?.macro_context ?? {};
  const intelEvents = news.events ?? [];
  const eventRiskNum = num(news.event_risk);
  const eventRiskLevel = news.event_risk_level ?? null;
  const eventRiskTone =
    eventRiskLevel === "high" ? "neg" : eventRiskLevel === "medium" ? "warn" : "pos";

  /* --- Buy / Sell signals derived from decisions --- */
  const actionDecisions = decisions.filter((d) => {
    const a = d.action?.toLowerCase();
    return a === "buy" || a === "sell" || a === "hold";
  });

  /* --- System / utilization (real) --- */
  const riskUtil = risk?.available ? num(risk.daily_loss_utilization_pct) : null;
  const exposureUtil = risk?.available ? num(risk.exposure_utilization_pct) : null;
  const workers = monitoring?.worker_health ?? [];
  const budgetProviders = monitoring?.ai_budget.providers ?? [];
  const aiAgents = monitoring?.ai_agents ?? [];
  const freshness = monitoring?.freshness ?? {};

  return (
    <div
      className="mx-auto max-w-[1400px] py-6 xl:max-w-[1680px] 2xl:max-w-[2100px] min-[1920px]:max-w-[2240px] min-[2400px]:max-w-[2480px]"
      style={{ color: "#1f2937", scrollBehavior: "smooth" }}
    >
      {/* slim top header: logo + lang/paper/sign-out */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b pb-4" style={{ borderColor: BORDER }}>
        <div className="flex items-center gap-3">{headerLeft}</div>
        <div className="flex items-center gap-2">{headerRight}</div>
      </header>

      <div className="flex gap-8">
        {/* ---------- LEFT SECTION NAV ---------- */}
        <nav className="hidden w-52 shrink-0 pt-10 md:block">
          <div className="sticky top-6">
            <p className="px-3 text-xs font-medium uppercase tracking-wide text-slate-500">Sections</p>
            <ol className="mt-3 space-y-1 pl-3">
              {SECTIONS.map((s, i) => {
                const on = active === s.id;
                return (
                  <li key={s.id}>
                    <button
                      onClick={() => go(s.id)}
                      className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm transition-colors"
                      style={{
                        background: on ? SURFACE_ALT : "transparent",
                        color: on ? ACCENT : "#64748b",
                        fontWeight: on ? 600 : 400,
                      }}
                    >
                      <span
                        className="inline-flex h-5 w-5 items-center justify-center rounded-md text-xs tabular-nums"
                        style={{ background: on ? ACCENT : SURFACE, color: on ? "#fff" : "#94a3b8" }}
                      >
                        {i + 1}
                      </span>
                      {s.label}
                    </button>
                  </li>
                );
              })}
            </ol>
          </div>
        </nav>

        {/* ---------- MAIN + RIGHT SYSTEM PANEL ---------- */}
        <div className="min-w-0 flex-1 pt-6">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-6 xl:grid-cols-12 xl:gap-5">
            {/* 1. PORTFOLIO — real summary + monitoring; full OverviewContent block */}
            <Tile id="sg-portfolio" className="md:col-span-6 xl:col-span-12">
              <div className="mb-4 flex items-center justify-between">
                <TileTitle>Portfolio</TileTitle>
                <Chip tone="accent">{summary.active_agents} active agents</Chip>
              </div>

              <div className="mb-5 flex flex-wrap items-end gap-6">
                <div>
                  <Label>Total equity</Label>
                  <p className="text-lg font-semibold tabular-nums text-slate-800">{usd(equity, 2)}</p>
                </div>
                {dayPnl !== null && (
                  <div>
                    <Label>Day P&amp;L</Label>
                    <p className="text-lg font-semibold tabular-nums" style={{ color: toneColor(dayPnl) }}>
                      {signUsd(dayPnl, 2)}
                    </p>
                  </div>
                )}
                <div>
                  <Label>AI cost (lifetime)</Label>
                  <p className="text-lg font-semibold tabular-nums text-slate-800">
                    {usd(num(summary.total_ai_cost_usd) ?? 0, 2)}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>Exposure</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">
                    {exposure !== null ? usd(exposure, 0) : "—"}
                    {exposureLimit !== null && (
                      <span className="font-medium text-slate-500"> / {usd(exposureLimit, 0)}</span>
                    )}
                  </p>
                  {exposurePct !== null && (
                    <>
                      <div className="mt-2">
                        <Bar value={exposurePct} tone={ACCENT} />
                      </div>
                      <p className="mt-1 text-xs tabular-nums text-slate-500">{exposurePct.toFixed(1)}% of limit</p>
                    </>
                  )}
                </div>

                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>Daily loss</Label>
                  <p className="text-sm font-semibold tabular-nums" style={{ color: dailyLoss !== null ? toneColor(dailyLoss) : "#334155" }}>
                    {dailyLoss !== null ? usd(dailyLoss, 0) : "—"}
                    {dailyLossLimit !== null && (
                      <span className="font-medium text-slate-500"> / {usd(dailyLossLimit, 0)}</span>
                    )}
                  </p>
                  {dailyLossUtil !== null && (
                    <>
                      <div className="mt-2">
                        <Bar value={dailyLossUtil} tone={NEG} />
                      </div>
                      <p className="mt-1 text-xs tabular-nums text-slate-500">{dailyLossUtil.toFixed(1)}% of cap</p>
                    </>
                  )}
                </div>

                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>AI cost / day</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">
                    {aiDay !== null ? usd(aiDay, 2) : "—"}
                  </p>
                  <p className="mt-2 text-xs text-slate-500 tabular-nums">
                    {aiHour !== null ? `${usd(aiHour, 2)} / hr` : ""}
                  </p>
                </div>

                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>Fleet</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">
                    {summary.open_positions} open · {summary.dead_agents} retired
                  </p>
                  <p className="mt-2 text-xs text-slate-500 tabular-nums">
                    gen {summary.generations} · {summary.reproductions} births
                  </p>
                </div>
              </div>

              {/* Full real overview block: open positions + trade blotter + fleet w/ slide-over */}
              <div className="mt-5">{overviewSlot}</div>
              {backtestSlot ? <div className="mt-4">{backtestSlot}</div> : null}
            </Tile>

            {/* 4. MARKET — real quant grid (per symbol / timeframe) */}
            <Tile id="sg-market" className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Market — timeframe scan</TileTitle>
                <Chip tone="accent">{quantRows.length} rows</Chip>
              </div>
              {symbols.length === 0 ? (
                <p className="text-sm text-slate-500">No quant data.</p>
              ) : (
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
                  {symbols.map((sym) => {
                    const rows = quantRows
                      .filter((q) => q.symbol === sym)
                      .sort((a, b) => a.interval_minutes - b.interval_minutes);
                    const close = num(rows[0]?.close_price) ?? 0;
                    return (
                      <div key={sym} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                        <div className="mb-2 flex items-baseline justify-between">
                          <span className="text-sm font-semibold text-slate-800">{sym}</span>
                          <span className="text-sm font-semibold tabular-nums text-slate-800">{plain(close)}</span>
                        </div>
                        <div className="overflow-x-auto">
                          <table className="w-full text-xs">
                            <thead>
                              <tr className="text-slate-500">
                                <th className="pb-1 text-left font-medium">TF</th>
                                <th className="pb-1 text-right font-medium">Close</th>
                                <th className="pb-1 text-right font-medium">RSI</th>
                                <th className="pb-1 text-right font-medium">Score</th>
                                <th className="pb-1 text-right font-medium">Bias</th>
                              </tr>
                            </thead>
                            <tbody>
                              {rows.map((r) => {
                                const score = num(r.score) ?? 0;
                                return (
                                  <tr key={r.interval_minutes}>
                                    <td className="py-0.5 font-medium text-slate-700">{tfLabel(r.interval_minutes)}</td>
                                    <td className="py-0.5 text-right tabular-nums text-slate-600">{plain(num(r.close_price) ?? 0)}</td>
                                    <td className="py-0.5 text-right tabular-nums text-slate-600">{(num(r.rsi_14) ?? 0).toFixed(0)}</td>
                                    <td className="py-0.5 text-right tabular-nums font-medium" style={{ color: toneColor(score) }}>
                                      {score >= 0 ? "+" : ""}{score.toFixed(2)}
                                    </td>
                                    <td className="py-0.5 text-right">
                                      <span
                                        style={{
                                          color: r.bias?.includes("up")
                                            ? POS
                                            : r.bias?.includes("down")
                                            ? NEG
                                            : "#64748b",
                                        }}
                                      >
                                        {r.bias?.replace(/_/g, " ") ?? "—"}
                                      </span>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </Tile>

            {/* 4b. MARKET INTELLIGENCE — real snapshot */}
            <Tile id="sg-intel" className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Market intelligence</TileTitle>
                {marketIntelligence ? (
                  <div className="flex items-center gap-2">
                    {news.market_regime && (
                      <Chip tone={news.market_regime === "risk_on" ? "pos" : news.market_regime === "risk_off" ? "neg" : "neutral"}>
                        news {news.market_regime.replace(/_/g, " ")}
                      </Chip>
                    )}
                    {eventRiskLevel && (
                      <Chip tone={eventRiskTone as "pos" | "neg" | "warn"}>
                        event risk {eventRiskLevel}
                        {eventRiskNum !== null ? ` · ${(eventRiskNum * 100).toFixed(0)}%` : ""}
                      </Chip>
                    )}
                    <Chip tone={marketIntelligence.is_fresh ? "pos" : "warn"}>
                      {marketIntelligence.is_fresh ? "fresh" : "stale"}
                    </Chip>
                  </div>
                ) : null}
              </div>
              {!marketIntelligence ? (
                <p className="text-sm text-slate-500">Market intelligence unavailable.</p>
              ) : (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                  <div className="md:col-span-2 space-y-2">
                    {intelEvents.length === 0 ? (
                      <p className="text-sm text-slate-500">No recent events.</p>
                    ) : (
                      intelEvents.slice(0, 4).map((e, i) => (
                        <div key={i} className="rounded-xl p-2.5" style={{ background: SURFACE_ALT }}>
                          <div className="flex items-start justify-between gap-2">
                            <span className="text-sm text-slate-700">{e.headline ?? "—"}</span>
                            {e.impact && (
                              <Chip tone={e.impact === "bullish" ? "pos" : e.impact === "bearish" ? "neg" : "neutral"}>
                                {e.impact}
                              </Chip>
                            )}
                          </div>
                          <p className="mt-1 text-xs text-slate-500 tabular-nums">
                            {[e.category, e.source].filter(Boolean).join(" · ")}
                          </p>
                        </div>
                      ))
                    )}
                  </div>
                  <div className="space-y-3">
                    <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                      <Label>Macro</Label>
                      <p className="text-sm font-semibold tabular-nums text-slate-800">
                        {macro.series_count ?? 0} series
                      </p>
                      <p className="text-xs text-slate-500 tabular-nums">
                        {macro.vintage_date ? `vintage ${macro.vintage_date}` : ""}
                        {macro.point_in_time ? " · point-in-time" : ""}
                      </p>
                    </div>
                    <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                      <Label>Snapshot</Label>
                      <p className="mt-1 text-xs text-slate-500 tabular-nums">
                        fp {marketIntelligence.snapshot_fingerprint?.slice(0, 8) ?? "—"}
                      </p>
                    </div>
                  </div>
                </div>
              )}
            </Tile>

            {/* 5. SIGNALS & ACCURACY — recent decisions */}
            <Tile id="sg-signals" className="md:col-span-2 xl:col-span-4">
              <TileTitle>Signals &amp; accuracy</TileTitle>
              <div className="mt-3 space-y-2">
                {decisions.length === 0 ? (
                  <p className="text-sm text-slate-500">No recent decisions.</p>
                ) : (
                  decisions.slice(0, 6).map((d) => {
                    const score = num(d.strategy_score);
                    const conf = num(d.confidence);
                    const a = d.action?.toLowerCase();
                    return (
                      <div key={d.id} className="rounded-xl p-2.5" style={{ background: SURFACE_ALT }}>
                        <div className="flex items-center justify-between">
                          <span className="text-sm font-semibold text-slate-800">{d.agent_name}</span>
                          <Chip tone={a === "buy" ? "pos" : a === "sell" ? "neg" : "neutral"}>{d.action}</Chip>
                        </div>
                        <p className="mt-1 text-xs text-slate-600">{d.symbol}</p>
                        <div className="mt-1 flex gap-3 text-xs tabular-nums text-slate-500">
                          {score !== null && (
                            <span style={{ color: toneColor(score) }}>score {score >= 0 ? "+" : ""}{score.toFixed(2)}</span>
                          )}
                          {conf !== null && <span>conf {Math.round(conf * 100)}%</span>}
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </Tile>

            {/* BUY / SELL signals — derived from decisions */}
            <Tile id="sg-actions" className="md:col-span-4 xl:col-span-8">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Buy / Sell signals</TileTitle>
                <Chip tone="accent">{actionDecisions.length}</Chip>
              </div>
              <div className="space-y-2">
                {actionDecisions.length === 0 ? (
                  <p className="text-sm text-slate-500">No buy/sell signals.</p>
                ) : (
                  actionDecisions.slice(0, 8).map((d) => {
                    const a = d.action?.toLowerCase();
                    const cfg =
                      a === "buy"
                        ? { arrow: "▲", color: POS, bg: "#e4f0ea", chip: "pos" as const }
                        : a === "sell"
                        ? { arrow: "▼", color: NEG, bg: "#f6e8e8", chip: "neg" as const }
                        : { arrow: "●", color: "#64748b", bg: SURFACE_ALT, chip: "neutral" as const };
                    const score = num(d.strategy_score);
                    return (
                      <div key={d.id} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                        <div className="flex items-center gap-3">
                          <span
                            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold"
                            style={{ background: cfg.bg, color: cfg.color }}
                            aria-hidden
                          >
                            {cfg.arrow}
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <Chip tone={cfg.chip}>{d.action}</Chip>
                              <span className="text-sm font-semibold text-slate-800">{d.symbol}</span>
                            </div>
                            <p className="mt-1 text-xs text-slate-500 tabular-nums">
                              {d.agent_name}
                              {d.provider ? ` · ${d.provider}` : ""} · <TimeAgo value={d.created_at} /> ago
                            </p>
                          </div>
                          {score !== null && (
                            <span className="shrink-0 text-lg font-semibold tabular-nums" style={{ color: cfg.color }}>
                              {score >= 0 ? "+" : ""}{score.toFixed(2)}
                            </span>
                          )}
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </Tile>

            {/* AI shadow edge — real shadow_summary */}
            <Tile className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Edge &amp; calibration</TileTitle>
                <Chip tone="accent">accuracy vs baseline</Chip>
              </div>
              {shadowRows.length === 0 ? (
                <p className="text-sm text-slate-500">No shadow evaluation data.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-sm">
                    <thead>
                      <tr className="text-xs uppercase tracking-wide text-slate-500">
                        <th className="py-2 pr-3 text-left font-medium">Role</th>
                        <th className="px-3 py-2 text-left font-medium">Model</th>
                        <th className="px-3 py-2 text-left font-medium">Horizon</th>
                        <th className="px-3 py-2 text-right font-medium">Samples</th>
                        <th className="px-3 py-2 text-right font-medium">Accuracy</th>
                        <th className="px-3 py-2 text-right font-medium">Baseline</th>
                        <th className="px-3 py-2 text-right font-medium">Edge</th>
                        <th className="pl-3 py-2 text-right font-medium">Fresh / reused</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shadowRows.map((s, i) => {
                        const acc = num(s.accuracy);
                        const base = num(s.best_naive_accuracy);
                        const edge = num(s.edge_vs_best_naive_pp);
                        return (
                          <tr key={i} className="border-t" style={{ borderColor: BORDER }}>
                            <td className="py-2.5 pr-3 font-semibold text-slate-800">{roleLabel(s.role)}</td>
                            <td className="px-3 py-2.5 text-slate-600">{s.provider}/{s.model}</td>
                            <td className="px-3 py-2.5 text-slate-600">{horizonLabel(s.horizon_minutes)}</td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{s.samples}</td>
                            <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-800">
                              {acc !== null ? `${(acc * 100).toFixed(1)}%` : "—"}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">
                              {base !== null ? `${(base * 100).toFixed(1)}%` : "—"}
                              {s.best_naive_strategy ? <span className="text-xs text-slate-400"> {s.best_naive_strategy}</span> : null}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: edge !== null ? toneColor(edge) : "#64748b" }}>
                              {edge !== null ? `${edge >= 0 ? "+" : ""}${edge.toFixed(1)}pp` : "—"}
                            </td>
                            <td className="pl-3 py-2.5 text-right tabular-nums text-xs text-slate-500">
                              <span style={{ color: POS }}>{s.fresh_samples}</span> / {s.reused_samples}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Tile>

            {/* 6. TRADING CHART (embedded, lazy) */}
            <Tile id="sg-chart" className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Trading chart</TileTitle>
                <Chip tone="neutral">live</Chip>
              </div>
              <LazySlot forceMount={forced["sg-chart"]} minHeight={420}>
                {chartSlot}
              </LazySlot>
            </Tile>

            {/* 7. STRATEGY LAB — research (embedded, lazy) */}
            <Tile id="sg-research" className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Strategy Lab</TileTitle>
                <Chip tone="neutral">walk-forward · experiments</Chip>
              </div>
              <LazySlot forceMount={forced["sg-research"]} minHeight={360}>
                {researchSlot}
              </LazySlot>
            </Tile>

            {/* CHALLENGERS (embedded, lazy) */}
            <Tile id="sg-challengers" className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Challengers</TileTitle>
                <Chip tone="neutral">shadow runs · promotion gates</Chip>
              </div>
              <LazySlot forceMount={forced["sg-challengers"]} minHeight={300}>
                {challengerSlot}
              </LazySlot>
            </Tile>

            {/* 8. LEARNING (embedded, lazy) */}
            <Tile id="sg-learning" className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>Learning</TileTitle>
                <Chip tone="neutral">analysis · ingestion · capabilities</Chip>
              </div>
              <LazySlot forceMount={forced["sg-learning"]} minHeight={360}>
                {learningSlot}
              </LazySlot>
            </Tile>

            {/* 9. SYSTEM — real utilization + workers + budgets + ai agents + freshness */}
            <Tile id="sg-system" className="md:col-span-6 xl:col-span-12">
              <div className="mb-3 flex items-center justify-between">
                <TileTitle>System</TileTitle>
                <Chip tone="neutral">risk · budgets · workers</Chip>
              </div>
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 xl:grid-cols-4">
                {/* utilization */}
                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>Utilization</Label>
                  <div className="mt-3 space-y-3">
                    {[
                      { k: "Daily loss", v: riskUtil },
                      { k: "Exposure", v: exposureUtil },
                    ].map((u) => (
                      <div key={u.k}>
                        <div className="mb-1 flex items-center justify-between">
                          <span className="text-sm text-slate-600">{u.k}</span>
                          <span className="text-sm font-semibold tabular-nums text-slate-800">
                            {u.v !== null && u.v !== undefined ? `${u.v.toFixed(1)}%` : "—"}
                          </span>
                        </div>
                        <Bar value={u.v ?? 0} tone={(u.v ?? 0) > 70 ? NEG : (u.v ?? 0) > 40 ? "#d59f00" : ACCENT} />
                      </div>
                    ))}
                  </div>
                </div>

                {/* AI budgets */}
                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>AI budgets</Label>
                  <div className="mt-3 space-y-2">
                    {budgetProviders.length === 0 ? (
                      <p className="text-xs text-slate-500">No budget data.</p>
                    ) : (
                      budgetProviders.map((b) => {
                        const daySpend = num(b.daily_spend_usd) ?? 0;
                        const dayStop = num(b.daily_hard_limit_usd) ?? 0;
                        const util = dayStop > 0 ? (daySpend / dayStop) * 100 : 0;
                        const tone =
                          b.status === "ok" ? "pos" : b.status === "soft_limit" ? "warn" : b.status === "hard_limit" ? "neg" : "neutral";
                        return (
                          <div key={b.provider}>
                            <div className="mb-1 flex items-center justify-between text-xs">
                              <span className="font-medium text-slate-700">{b.provider}</span>
                              <Chip tone={tone as "pos" | "neg" | "warn" | "neutral"}>{b.status.replace(/_/g, " ")}</Chip>
                            </div>
                            <Bar value={util} tone={util > 80 ? NEG : util > 60 ? AMBER : ACCENT} />
                            <p className="mt-0.5 text-xs tabular-nums text-slate-500">
                              {usd(daySpend, 2)} / {usd(dayStop, 2)} day
                            </p>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>

                {/* workers */}
                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>Workers</Label>
                  <div className="mt-3 space-y-2">
                    {workers.length === 0 ? (
                      <p className="text-xs text-slate-500">No worker health data.</p>
                    ) : (
                      workers.map((w, i) => {
                        const ok = w.status === "ok" || w.active_state === "active";
                        return (
                          <div key={i} className="flex items-center justify-between">
                            <span className="text-sm text-slate-700">{w.unit.replace(/\.service$/, "")}</span>
                            <Chip tone={ok ? "pos" : "neg"}>{w.active_state ?? w.status}</Chip>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>

                {/* AI agents + data freshness */}
                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>AI agents</Label>
                  <div className="mt-3 space-y-2">
                    {aiAgents.length === 0 ? (
                      <p className="text-xs text-slate-500">No AI agent data.</p>
                    ) : (
                      aiAgents.slice(0, 5).map((a, i) => (
                        <div key={i} className="flex items-center justify-between gap-2">
                          <span className="min-w-0">
                            <span className="text-sm font-medium text-slate-700">{a.role}</span>
                            <span className="block text-xs text-slate-500">{a.provider}/{a.model}</span>
                          </span>
                          <span className="flex shrink-0 items-center gap-2">
                            <span className="text-xs tabular-nums text-slate-500">{usd(num(a.estimated_cost_usd) ?? 0, 3)}</span>
                            <Chip tone={a.reused_cache ? "neutral" : "pos"}>{a.reused_cache ? "cached" : "fresh"}</Chip>
                          </span>
                        </div>
                      ))
                    )}
                  </div>
                  {Object.keys(freshness).length > 0 && (
                    <div className="mt-3 border-t pt-3" style={{ borderColor: BORDER }}>
                      <Label>Data freshness</Label>
                      <div className="mt-2 space-y-1">
                        {Object.entries(freshness).slice(0, 4).map(([name, f]) => {
                          const ageSec = f.age_seconds;
                          const ageText =
                            ageSec === null || ageSec === undefined
                              ? "—"
                              : ageSec >= 3600
                              ? `${(ageSec / 3600).toFixed(1)}h`
                              : ageSec >= 60
                              ? `${Math.round(ageSec / 60)}m`
                              : `${Math.round(ageSec)}s`;
                          const stale = f.status === "stale";
                          return (
                            <div key={name} className="flex items-center justify-between gap-2 text-xs">
                              <span className="text-slate-700">{name.replace(/_/g, " ")}</span>
                              <span className="flex shrink-0 items-center gap-2">
                                <span className="tabular-nums" style={{ color: stale ? NEG : "#64748b" }}>{ageText}</span>
                                <Chip tone={stale ? "neg" : f.status === "healthy" ? "pos" : "neutral"}>{f.status}</Chip>
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </Tile>
          </div>
        </div>

        {/* ---------- RIGHT SYSTEM PANEL (unchanged) ---------- */}
        {systemSidebar}
      </div>
    </div>
  );
}
