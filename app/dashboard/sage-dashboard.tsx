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
import {
  Tile,
  TileTitle,
  Label,
  Chip,
  Bar,
  Expandable,
  Stat,
  Empty,
  TradeBlotterTile,
  ResearchTiles,
  LearningTiles,
  SignalsChartTile,
  CalibrationTable,
  RegimeTile,
  CorrelatedExposurePanel,
  ColonyTile,
  type ColonyAgent,
  useCapabilities,
} from "./sage-live-tiles";
import { MobileDrawer, MobileMenuButton } from "./mobile-drawer";
import { StrategyAdvisorTile } from "./strategy-advisor-tile";
import type { PaperMonitoring } from "./paper-monitoring-section";
import { useT } from "@/app/i18n/useT";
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

type AgentRow = ColonyAgent;

/* Tile heights (px) measured from the demo at 1920px; overflow scrolls inside. */
const H = {
  portfolio: 246,
  regime: 246,
  fleet: 246,
  positions: 285,
  blotter: 399,
  colony: 440,
  advisor: 760,
  market: 302,
  intel: 278,
  signals: 480,
  actions: 480,
  latest: 280,
  edge: 658,
  strategy: 882,
  champion: 882,
  challengers: 210,
  learning: 784,
  costDrag: 784,
  ingestion: 784,
  capability: 784,
  utilization: 560,
  workers: 560,
  budgets: 560,
  aiAgents: 560,
  freshness: 560,
};

export type SageDashboardProps = {
  summary: OverviewSummary;
  monitoring: PaperMonitoring | null | undefined;
  positions: Position[];
  recentTrades: RecentTrade[];
  quantRows: QuantRow[];
  decisions: DecisionRow[];
  shadowRows: ShadowRow[];
  marketIntelligence: MarketIntelligenceSnapshot | null;
  /** Overview agents (lifecycle roster in the Utilization tile). */
  agents: AgentRow[];
  /** Runtime live-trading flag (kill-switch chip). */
  liveTradingEnabled: boolean | null;
  /** Trading API base URL for the client-fetched live tiles. */
  apiUrl: string;
  /** Header slots (reused from overview-content). */
  headerLeft: ReactNode;
  headerRight: ReactNode;
  /** Right system panel (SystemSidebar) rendered as-is. */
  systemSidebar: ReactNode;
};

/* ------------------------------- formatters -------------------------------- */
const pct = (n: number, d = 1) => `${n >= 0 ? "+" : ""}${n.toFixed(d)}%`;

/* --------------------------------- atoms ----------------------------------- */
// Tile / Chip / Bar / Expandable etc. are shared with the live tiles.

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

function useNow(intervalMs = 30_000) {
  const [nowMs, setNowMs] = useState<number | null>(null);
  useEffect(() => {
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return nowMs;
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
  { id: "sg-positions", label: "Open positions" },
  { id: "sg-blotter", label: "Trade blotter" },
  { id: "sg-colony", label: "Agent colony" },
  { id: "sg-advisor", label: "Strategy advisor" },
  { id: "sg-market", label: "Market" },
  { id: "sg-intel", label: "Market intelligence" },
  { id: "sg-signals", label: "Signals & accuracy" },
  { id: "sg-actions", label: "Buy / Sell signals" },
  { id: "sg-latest", label: "Latest buy / sell" },
  { id: "sg-strategy", label: "Strategy Lab" },
  { id: "sg-challengers", label: "Challengers" },
  { id: "sg-learning", label: "Learning" },
  { id: "sg-ingestion", label: "Research ingestion" },
  { id: "sg-capability", label: "Capability center" },
  { id: "sg-system", label: "System" },
  { id: "sg-ai-ops", label: "AI budget & data" },
] as const;

function SectionList({ active, onSelect }: { active: string; onSelect: (id: string) => void }) {
  return (
    <ol className="mt-3 space-y-1 pl-3">
      {SECTIONS.map((s, i) => {
        const on = active === s.id;
        return (
          <li key={s.id}>
            <button
              onClick={() => onSelect(s.id)}
              aria-current={on ? "true" : undefined}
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
  );
}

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
  agents,
  liveTradingEnabled,
  apiUrl,
  headerLeft,
  headerRight,
  systemSidebar,
}: SageDashboardProps) {
  const t = useT();
  const [active, setActive] = useState<string>("sg-portfolio");
  const [sectionsOpen, setSectionsOpen] = useState(false);
  const closeSections = useCallback(() => setSectionsOpen(false), []);

  const go = useCallback((id: string) => {
    setActive(id);
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  // Mobile: close the drawer first so the body scroll lock is released before
  // the smooth scroll starts.
  const goFromDrawer = useCallback(
    (id: string) => {
      setSectionsOpen(false);
      window.setTimeout(() => go(id), 20);
    },
    [go],
  );

  /* --- Portfolio (real) --- */
  const risk = monitoring?.risk;
  const budget = monitoring?.ai_budget;
  const equity = num(summary.total_net_equity_usd) ?? 0;
  const dayPnl = risk?.available ? num(risk.daily_pnl_usd) ?? 0 : null;
  const exposure = risk?.available ? num(risk.total_exposure_usd) : null;
  const exposureLimit = risk?.available ? num(risk.exposure_limit_usd) : null;
  const stopRisk = risk?.available ? num(risk.stop_risk_usd) : null;
  const portfolioHeat = risk?.available ? num(risk.portfolio_heat_pct) : null;
  const portfolioHeatStatus = risk?.available ? risk.portfolio_heat_status ?? null : null;
  const dailyLoss = risk?.available ? num(risk.daily_loss_usd) : null;
  const dailyLossLimit = risk?.available ? num(risk.daily_loss_limit_usd) : null;
  const dailyLossUtil = risk?.available ? num(risk.daily_loss_utilization_pct) : null;
  const startEquity = risk?.available ? num(risk.starting_net_equity_usd) : null;
  const dayPnlPct = dayPnl !== null && startEquity ? (dayPnl / startEquity) * 100 : null;
  const aiDay = budget?.available ? num(budget.daily_spend_usd) : null;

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

  /* --- System / utilization (real) --- */
  const exposureUtil = risk?.available ? num(risk.exposure_utilization_pct) : null;
  const dailyLossHeadroom =
    dailyLossLimit !== null && dailyLoss !== null ? Math.max(0, Math.abs(dailyLossLimit) - Math.abs(dailyLoss)) : null;
  const exposureHeadroom = exposureLimit !== null && exposure !== null ? Math.max(0, exposureLimit - exposure) : null;
  const ks = monitoring?.ai_kill_switches;
  const killSwitches = ks
    ? [
        { k: "quant", on: ks.deepseek_quant_enabled },
        { k: "macro", on: ks.claude_macro_enabled },
        { k: "critic", on: ks.claude_critic_enabled },
        { k: "synthesis", on: ks.openai_synthesis_enabled },
      ]
    : [];
  const workers = monitoring?.worker_health ?? [];
  const budgetProviders = monitoring?.ai_budget.providers ?? [];
  const globalHourSpend = budget?.available ? num(budget.hourly_spend_usd) ?? 0 : null;
  const globalDaySpend = budget?.available ? num(budget.daily_spend_usd) ?? 0 : null;
  const globalHourLimit = budget?.available ? num(budget.hourly_limit_usd) ?? 0 : null;
  const globalDayLimit = budget?.available ? num(budget.daily_limit_usd) ?? 0 : null;
  const globalBudgetEnabled =
    globalHourLimit !== null &&
    globalDayLimit !== null &&
    (globalHourLimit > 0 || globalDayLimit > 0);
  const globalBudgetBlocked = Boolean(budget?.available && budget.blocked_reason);
  const globalHourUtil =
    globalHourSpend !== null && globalHourLimit !== null && globalHourLimit > 0
      ? (globalHourSpend / globalHourLimit) * 100
      : 0;
  const globalDayUtil =
    globalDaySpend !== null && globalDayLimit !== null && globalDayLimit > 0
      ? (globalDaySpend / globalDayLimit) * 100
      : 0;
  const aiAgents = monitoring?.ai_agents ?? [];
  const freshness = monitoring?.freshness ?? {};
  const capSummary = useCapabilities(apiUrl).data?.summary ?? null;

  /* --- Regime (derived from the real multi-timeframe quant bias) --- */
  const regimeSymbol = symbols.includes("BTC/USD") ? "BTC/USD" : symbols[0] ?? null;
  const regimeRows = quantRows.filter((q) => q.symbol === regimeSymbol);
  const dirOf = (b: string | null | undefined) =>
    b && /up|bull|long/.test(b) ? "bullish" : b && /down|bear|short/.test(b) ? "bearish" : "neutral";
  const dirCounts = regimeRows.reduce<Record<string, number>>((acc, r) => {
    const d = dirOf(r.bias);
    acc[d] = (acc[d] ?? 0) + 1;
    return acc;
  }, {});
  const regimeDirection = Object.entries(dirCounts).sort((x, y) => y[1] - x[1])[0]?.[0] ?? "neutral";
  const trendAgreement = regimeRows.length > 0 ? (dirCounts[regimeDirection] ?? 0) / regimeRows.length : 0;

  /* --- Open positions: mark = latest close on the shortest timeframe --- */
  const markOf = (sym: string) => {
    const rows = quantRows.filter((q) => q.symbol === sym).sort((x, y) => x.interval_minutes - y.interval_minutes);
    return num(rows[0]?.close_price);
  };
  const nowMs = useNow();

  return (
    <div
      className="mx-auto max-w-[1400px] px-4 pb-6 md:px-0 md:pt-6 xl:max-w-[1680px] 2xl:max-w-[2100px] min-[1920px]:max-w-[2240px] min-[2400px]:max-w-[2480px]"
      style={{ color: "#1f2937", scrollBehavior: "smooth" }}
    >
      {/* slim top header: logo + lang/paper/sign-out. On mobile it is sticky with
          the section menu trigger far left and the main hamburger far right. */}
      <header
        className="sticky top-0 z-40 -mx-4 flex items-center gap-3 border-b bg-white/85 px-4 pb-3 pt-[max(0.75rem,env(safe-area-inset-top))] backdrop-blur-md md:static md:mx-0 md:flex-wrap md:justify-between md:bg-transparent md:px-0 md:pb-4 md:pt-0 md:backdrop-blur-none"
        style={{ borderColor: BORDER }}
      >
        <div className="md:hidden">
          <MobileMenuButton
            icon="sections"
            open={sectionsOpen}
            onClick={() => setSectionsOpen((v) => !v)}
            label={t.sidebar.openSections}
          />
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-3 md:flex-none">{headerLeft}</div>
        <div className="hidden items-center gap-2 md:flex">{headerRight}</div>
        {/* SystemSidebar portals the mobile hamburger trigger in here. */}
        <div id="mobile-menu-trigger" className="flex md:hidden" />
      </header>

      {/* ---------- MOBILE SECTION MENU ---------- */}
      <MobileDrawer
        open={sectionsOpen}
        onClose={closeSections}
        side="left"
        title={t.sidebar.sections}
        className="md:hidden"
      >
        <SectionList active={active} onSelect={goFromDrawer} />
      </MobileDrawer>

      <div className="flex gap-8">
        {/* ---------- LEFT SECTION NAV ---------- */}
        <nav className="hidden w-52 shrink-0 pt-10 md:block">
          <div className="sticky top-6">
            <p className="px-3 text-xs font-medium uppercase tracking-wide text-slate-500">Sections</p>
            <SectionList active={active} onSelect={go} />
          </div>
        </nav>

        {/* ---------- MAIN + RIGHT SYSTEM PANEL ---------- */}
        <div className="min-w-0 flex-1 pt-4 md:pt-6">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-6 xl:grid-cols-12 xl:gap-5">
            {/* 1. PORTFOLIO OVERVIEW — hero tile */}
            <Tile id="sg-portfolio" className="md:col-span-4 md:row-span-2 xl:col-span-6 xl:row-auto" maxH={H.portfolio}>
              <div className="mb-4 flex items-center justify-between">
                <TileTitle>Portfolio</TileTitle>
                <Chip tone="accent">{summary.active_agents} active agents</Chip>
              </div>

              <div className="mb-5 flex flex-wrap items-end gap-6">
                <div>
                  <Label>Total equity</Label>
                  <p className="text-lg font-semibold tabular-nums text-slate-800">{usd(equity, 2)}</p>
                </div>
                <div>
                  <Label>Day P&amp;L</Label>
                  {dayPnl !== null ? (
                    <p className="text-lg font-semibold tabular-nums" style={{ color: toneColor(dayPnl) }}>
                      {signUsd(dayPnl, 2)}
                      {dayPnlPct !== null && <span className="text-sm font-medium"> ({pct(dayPnlPct, 2)})</span>}
                    </p>
                  ) : (
                    <p className="text-lg font-semibold tabular-nums text-slate-500">—</p>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>Exposure</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">
                    {exposure !== null ? usd(exposure, 0) : "—"}
                    {exposureLimit !== null && <span className="font-medium text-slate-500"> / {usd(exposureLimit, 0)}</span>}
                  </p>
                  <div className="mt-2">
                    <Bar value={exposureUtil ?? 0} tone={ACCENT} />
                  </div>
                  <p className="mt-1 text-xs tabular-nums text-slate-500">
                    {exposureUtil !== null ? `${exposureUtil.toFixed(1)}% of limit` : "—"}
                  </p>
                  <p className="mt-1 text-xs tabular-nums text-slate-500">
                    {portfolioHeat !== null && stopRisk !== null
                      ? `Heat ${portfolioHeat.toFixed(2)}% · ${usd(stopRisk, 2)} to stops`
                      : portfolioHeatStatus
                      ? `Heat ${portfolioHeatStatus.toLowerCase().replace(/_/g, " ")}`
                      : "Heat —"}
                  </p>
                </div>

                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>Daily loss</Label>
                  <p className="text-sm font-semibold tabular-nums" style={{ color: dailyLoss !== null ? toneColor(-Math.abs(dailyLoss)) : "#334155" }}>
                    {dailyLoss !== null ? usd(dailyLoss, 0) : "—"}
                    {dailyLossLimit !== null && <span className="font-medium text-slate-500"> / {usd(dailyLossLimit, 0)}</span>}
                  </p>
                  <div className="mt-2">
                    <Bar value={dailyLossUtil ?? 0} tone={NEG} />
                  </div>
                  <p className="mt-1 text-xs tabular-nums text-slate-500">
                    {dailyLossUtil !== null ? `${dailyLossUtil.toFixed(1)}% of cap` : "—"}
                  </p>
                </div>

                <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <Label>AI cost / day</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">{aiDay !== null ? usd(aiDay, 2) : "—"}</p>
                  <p className="mt-2 text-xs text-slate-500 tabular-nums">
                    {summary.open_positions} open · {summary.dead_agents} retired · gen {summary.generations}
                  </p>
                </div>
              </div>
            </Tile>

            {/* Market regime quick tile — deterministic regime (quant-bias fallback) */}
            <RegimeTile
              apiUrl={apiUrl}
              symbol={regimeSymbol}
              fallback={{ direction: regimeDirection, agreement: trendAgreement, timeframes: regimeRows.length }}
              newsRegime={news.market_regime ?? null}
              maxH={H.regime}
            />

            {/* Fleet micro tile */}
            <Tile className="md:col-span-2 xl:col-span-3" maxH={H.fleet}>
              <TileTitle>Fleet</TileTitle>
              <div className="mt-3 grid grid-cols-2 gap-3">
                <div>
                  <Label>Active</Label>
                  <p className="text-lg font-semibold tabular-nums" style={{ color: ACCENT }}>{summary.active_agents}</p>
                </div>
                <div>
                  <Label>Retired</Label>
                  <p className="text-lg font-semibold tabular-nums text-slate-500">{summary.dead_agents}</p>
                </div>
                <div>
                  <Label>Generations</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">{summary.generations}</p>
                </div>
                <div>
                  <Label>Open risk</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">{summary.open_positions} pos</p>
                </div>
              </div>
            </Tile>

            {/* 2. OPEN POSITIONS — wide live-risk table */}
            <Tile id="sg-positions" className="md:col-span-6 xl:col-span-12" maxH={H.positions}>
              <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 flex items-center justify-between px-5 pb-3 pt-5" style={{ background: SURFACE }}>
                <TileTitle>Open positions — live risk</TileTitle>
                <Chip tone={positions.length > 0 ? "neg" : "neutral"}>
                  {positions.length > 0 ? "unrealized risk on the book" : "flat"}
                </Chip>
              </div>
              {positions.length === 0 ? (
                <Empty>No open positions.</Empty>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-sm">
                    <thead>
                      <tr className="text-xs uppercase tracking-wide text-slate-500">
                        <th className="py-2 pr-3 text-left font-medium">Symbol</th>
                        <th className="px-3 py-2 text-left font-medium">Side</th>
                        <th className="px-3 py-2 text-right font-medium">Qty</th>
                        <th className="px-3 py-2 text-right font-medium">Entry</th>
                        <th className="px-3 py-2 text-right font-medium">Mark</th>
                        <th className="px-3 py-2 text-right font-medium">Unreal. P&amp;L</th>
                        <th className="px-3 py-2 text-right font-medium">Notional</th>
                        <th className="px-3 py-2 text-right font-medium">Stop</th>
                        <th className="px-3 py-2 text-right font-medium">Target</th>
                        <th className="px-3 py-2 text-right font-medium">R:R</th>
                        <th className="pl-3 py-2 text-right font-medium">Hold / left</th>
                      </tr>
                    </thead>
                    <tbody>
                      {positions.map((p) => {
                        const qty = num(p.quantity) ?? 0;
                        const entry = num(p.average_entry_price_usd) ?? 0;
                        const mark = markOf(p.symbol);
                        const stop = num(p.stop_loss_price_usd);
                        const target = num(p.take_profit_price_usd);
                        const upnl = mark !== null ? (mark - entry) * qty : null;
                        const upnlPct = mark !== null && entry > 0 ? ((mark - entry) / entry) * 100 : null;
                        const rr = stop !== null && target !== null && entry - stop > 0 ? (target - entry) / (entry - stop) : null;
                        const holdMin = nowMs !== null ? Math.max(0, (nowMs - new Date(p.opened_at).getTime()) / 60000) : null;
                        const leftMin =
                          nowMs !== null && p.max_exit_at ? Math.max(0, (new Date(p.max_exit_at).getTime() - nowMs) / 60000) : null;
                        return (
                          <tr key={`${p.agent_id}-${p.symbol}`} className="border-t" style={{ borderColor: BORDER }}>
                            <td className="py-2.5 pr-3 font-semibold text-slate-800">{p.symbol}</td>
                            <td className="px-3 py-2.5">
                              <Chip tone="pos">long</Chip>
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{qty.toFixed(4)}</td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{plain(entry, 2)}</td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-slate-800">{mark !== null ? plain(mark, 2) : "—"}</td>
                            <td
                              className="px-3 py-2.5 text-right tabular-nums font-semibold"
                              style={{ color: upnl !== null ? toneColor(upnl) : "#64748b" }}
                            >
                              {upnl !== null ? signUsd(upnl, 2) : "—"}{" "}
                              {upnlPct !== null && <span className="font-medium">({pct(upnlPct, 2)})</span>}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{usd(entry * qty, 0)}</td>
                            <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: NEG }}>{stop !== null ? plain(stop, 2) : "—"}</td>
                            <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: POS }}>{target !== null ? plain(target, 2) : "—"}</td>
                            <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-800">{rr !== null ? rr.toFixed(1) : "—"}</td>
                            <td className="pl-3 py-2.5 text-right tabular-nums text-slate-500">
                              {holdMin !== null ? `${Math.round(holdMin)}m` : "—"}
                              {leftMin !== null && <span className="block text-xs text-slate-400">{Math.round(leftMin)}m left</span>}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <p className="mt-2 text-xs text-slate-500">Mark = latest quant close (shortest timeframe).</p>
                </div>
              )}
              <CorrelatedExposurePanel apiUrl={apiUrl} />
            </Tile>

            {/* 3. TRADE BLOTTER — realized round trips */}
            <TradeBlotterTile apiUrl={apiUrl} maxH={H.blotter} />

            {/* AGENT COLONY — one card per agent, grows with the colony (scrolls inside) */}
            <ColonyTile
              agents={agents}
              capabilities={monitoring?.genome_capability_statuses ?? []}
              maxH={H.colony}
            />

            {/* STRATEGY ADVISOR — why agents do not trade / do not profit, and what to fix */}
            <StrategyAdvisorTile apiUrl={apiUrl} maxH={H.advisor} />

            {/* 4. MARKET — real quant grid (per symbol / timeframe) */}
            <Tile id="sg-market" className="md:col-span-6 xl:col-span-12" maxH={H.market}>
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
            <Tile id="sg-intel" className="md:col-span-6 xl:col-span-12" maxH={H.intel}>
              <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 flex items-center justify-between px-5 pb-3 pt-5" style={{ background: SURFACE }}>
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
            <Tile id="sg-signals" className="md:col-span-2 md:row-span-1 xl:col-span-4" maxH={H.signals}>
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

            {/* BUY / SELL signals — price curve, signal markers, score curve */}
            <SignalsChartTile apiUrl={apiUrl} symbols={symbols} maxH={H.actions} latestMaxH={H.latest} />

            {/* AI shadow edge — real shadow_summary */}
            <Tile className="md:col-span-6 xl:col-span-12" maxH={H.edge}>
              <div className="sticky -top-5 z-10 -mx-5 -mt-5 mb-3 flex items-center justify-between px-5 pb-3 pt-5" style={{ background: SURFACE }}>
                <TileTitle>Edge &amp; calibration</TileTitle>
                <Chip tone="accent">accuracy vs baseline</Chip>
              </div>
              <CalibrationTable apiUrl={apiUrl} />

              {/* AI shadow edge sub-table */}
              <div className="mt-5">
              <div className="mb-2 flex items-center justify-between">
                <Label>AI shadow edge — model vs best naive</Label>
                <Chip tone="neutral">observational</Chip>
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
              </div>
            </Tile>

            {/* 6. STRATEGY LAB + CHAMPION & SHADOWS + CHALLENGERS */}
            <ResearchTiles apiUrl={apiUrl} maxH={{ strategy: H.strategy, champion: H.champion, challengers: H.challengers }} />

            {/* 7. LEARNING + COST-DRAG + INGESTION + CAPABILITY */}
            <LearningTiles
              apiUrl={apiUrl}
              maxH={{ learning: H.learning, costDrag: H.costDrag, ingestion: H.ingestion, capability: H.capability }}
            />

            {/* 8. SYSTEM — utilization */}
            <Tile id="sg-system" className="md:col-span-2 xl:col-span-4" maxH={H.utilization}>
              <TileTitle>Utilization</TileTitle>
              <div className="mt-3 space-y-3">
                {[
                  { k: "Exposure", v: exposureUtil },
                  { k: "Daily loss", v: dailyLossUtil },
                ].map((u) => (
                  <div key={u.k}>
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-sm text-slate-600">{u.k}</span>
                      <span className="text-sm font-semibold tabular-nums text-slate-800">
                        {u.v !== null ? `${u.v.toFixed(1)}%` : "—"}
                      </span>
                    </div>
                    <Bar value={u.v ?? 0} tone={(u.v ?? 0) > 70 ? NEG : (u.v ?? 0) > 40 ? "#d59f00" : ACCENT} />
                  </div>
                ))}
              </div>
              <div className="mt-4 grid grid-cols-2 gap-2">
                <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                  <Label>Daily-loss headroom</Label>
                  <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>
                    {dailyLossHeadroom !== null ? usd(dailyLossHeadroom) : "—"}
                  </p>
                </div>
                <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                  <Label>Exposure headroom</Label>
                  <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>
                    {exposureHeadroom !== null ? usd(exposureHeadroom) : "—"}
                  </p>
                </div>
              </div>

              <div className="mt-4 flex flex-wrap gap-2">
                {liveTradingEnabled !== null && (
                  <Chip tone={liveTradingEnabled ? "neg" : "pos"}>live exec {liveTradingEnabled ? "on" : "off"}</Chip>
                )}
                {killSwitches.map((k) => (
                  <Chip key={k.k} tone={k.on ? "accent" : "neg"}>
                    {k.k} {k.on ? "on" : "off"}
                  </Chip>
                ))}
              </div>

              {/* per-agent lifecycle roster — expandable detail */}
              <div className="mt-4">
                <div className="flex items-center justify-between">
                  <Label>Agent lifecycle roster</Label>
                  <span className="text-xs tabular-nums text-slate-500">{agents.length} agents</span>
                </div>
                {/* own scroll area so the roster can grow without pushing the tile */}
                <div className="sage-scroll mt-2 max-h-[248px] space-y-2 overflow-y-auto pr-1">
                  {agents.length === 0 ? (
                    <Empty>No agents.</Empty>
                  ) : (
                    agents.map((a) => {
                      const state = a.lifecycle_state ?? a.status;
                      const stateTone = state === "active" ? "pos" : state === "probation" ? "neg" : "neutral";
                      const dd = num(a.current_drawdown_pct);
                      const rm = num(a.risk_multiplier);
                      const e10 = num(a.expectancy_r_10);
                      const e20 = num(a.expectancy_r_20);
                      const e40 = num(a.expectancy_r_40);
                      const r = (n: number | null) => (n !== null ? n.toFixed(2) : "—");
                      return (
                        <Expandable
                          key={a.id}
                          title={
                            <>
                              <span className="text-sm font-medium text-slate-800">
                                {a.lineage} #{a.agent_number}
                              </span>
                              <Chip tone={stateTone}>{state}</Chip>
                            </>
                          }
                          right={
                            <span className="hidden gap-3 text-xs tabular-nums text-slate-500 sm:flex">
                              {dd !== null && <span style={{ color: NEG }}>dd {pct(dd, 1)}</span>}
                              {rm !== null && <span>×{rm.toFixed(2)}</span>}
                            </span>
                          }
                        >
                          <div className="space-y-3">
                            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                              <Stat k="lifecycle policy" v={a.lifecycle_policy_version ?? "—"} />
                              <Stat k="risk policy" v={a.risk_policy_version ?? "—"} />
                              <Stat k="episodes" v={`${a.completed_episodes ?? 0} (${a.reliable_lifecycle_episodes ?? 0} rel.)`} />
                              <Stat k="peak equity" v={a.peak_net_equity_usd ? usd(num(a.peak_net_equity_usd) ?? 0) : "—"} />
                              <Stat
                                k="exp R10 / R20 / R40"
                                v={`${r(e10)} / ${r(e20)} / ${r(e40)}`}
                                tone={e40 !== null ? toneColor(e40) : undefined}
                              />
                              <Stat k="birth capital" v={usd(num(a.birth_capital_usd) ?? 0)} />
                              <Stat k="drawdown" v={dd !== null ? pct(dd, 1) : "—"} tone={NEG} />
                              <Stat k="risk ×" v={rm !== null ? rm.toFixed(2) : "—"} />
                            </div>
                            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums text-slate-500">
                              {a.execution_halt_reason && <span style={{ color: NEG }}>halt: {a.execution_halt_reason}</span>}
                              {a.death_reason && <span style={{ color: NEG }}>death: {a.death_reason}</span>}
                              {a.probation_started_at && (
                                <span style={{ color: AMBER }}>probation {a.probation_started_at.slice(0, 10)}</span>
                              )}
                              {a.reactivated_at && <span style={{ color: POS }}>reactivated {a.reactivated_at.slice(0, 10)}</span>}
                            </div>
                            {(a.lifecycle_history ?? []).length > 0 && (
                              <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
                                <Label>Lifecycle history</Label>
                                <ol className="mt-2 space-y-1.5">
                                  {(a.lifecycle_history ?? []).slice(0, 8).map((h) => (
                                    <li key={h.id} className="flex gap-2 text-xs">
                                      <span className="mt-1 inline-block h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: ACCENT }} aria-hidden />
                                      <span className="min-w-0">
                                        <span className="font-medium text-slate-700 tabular-nums">
                                          {h.from_state ?? "—"} → {h.to_state}
                                        </span>
                                        <span className="text-slate-400"> · {h.created_at.slice(0, 10)}</span>
                                        <span className="block text-slate-500">{h.reason}</span>
                                      </span>
                                    </li>
                                  ))}
                                </ol>
                              </div>
                            )}
                          </div>
                        </Expandable>
                      );
                    })
                  )}
                </div>
              </div>
            </Tile>

            {/* workers */}
            <Tile className="md:col-span-2 xl:col-span-2" maxH={H.workers}>
              <TileTitle>Workers</TileTitle>
              <div className="mt-3 space-y-2">
                {workers.length === 0 ? (
                  <Empty>No worker health data.</Empty>
                ) : (
                  workers.map((w) => {
                    const ok = w.active_state === "active" || w.status === "ok";
                    return (
                      <div key={w.unit} className="flex items-center justify-between">
                        <span className="text-sm text-slate-700">{w.unit.replace(/\.service$/, "")}</span>
                        <Chip tone={ok ? "pos" : "neg"}>{w.active_state ?? w.status}</Chip>
                      </div>
                    );
                  })
                )}
              </div>
              {capSummary && (
                <div className="mt-4 grid grid-cols-2 gap-2">
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>Needs decision</Label>
                    <p className="text-sm font-semibold tabular-nums text-slate-800">{capSummary.needs_decision}</p>
                  </div>
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>Needs def.</Label>
                    <p className="text-sm font-semibold tabular-nums text-slate-800">{capSummary.needs_definition}</p>
                  </div>
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>Working</Label>
                    <p className="text-sm font-semibold tabular-nums text-slate-800">{capSummary.system_working}</p>
                  </div>
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>Done</Label>
                    <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>{capSummary.done}</p>
                  </div>
                </div>
              )}
            </Tile>

            {/* AI BUDGET — global guard + provider spend/guard telemetry */}
            <Tile id="sg-ai-ops" className="md:col-span-2 xl:col-span-2" maxH={H.budgets}>
              <TileTitle>AI budgets</TileTitle>
              <div className="mt-3 space-y-3">
                {budget?.available ? (
                  <div className="rounded-lg p-2.5" style={{ background: SURFACE_ALT }}>
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-sm font-semibold text-slate-800">global</span>
                      <Chip tone={globalBudgetBlocked ? "neg" : globalBudgetEnabled ? "pos" : "neutral"}>
                        {globalBudgetBlocked ? "blocked" : globalBudgetEnabled ? "ok" : "guard off"}
                      </Chip>
                    </div>
                    <div className="mb-1 flex items-center justify-between text-xs tabular-nums text-slate-500">
                      <span>day</span>
                      <span>
                        {usd(globalDaySpend ?? 0, 2)} / {usd(globalDayLimit ?? 0, 2)}
                      </span>
                    </div>
                    <Bar value={globalDayUtil} tone={globalDayUtil > 80 ? NEG : ACCENT} />
                    <div className="mb-1 mt-2 flex items-center justify-between text-xs tabular-nums text-slate-500">
                      <span>hour</span>
                      <span>
                        {usd(globalHourSpend ?? 0, 2)} / {usd(globalHourLimit ?? 0, 2)}
                      </span>
                    </div>
                    <Bar value={globalHourUtil} tone={globalBudgetBlocked || globalHourUtil > 80 ? NEG : ACCENT} />
                    {budget.blocked_reason ? (
                      <p className="mt-2 text-xs text-rose-600">{budget.blocked_reason}</p>
                    ) : null}
                  </div>
                ) : (
                  <Empty>Global budget unavailable.</Empty>
                )}

                {budget?.quant_reliability?.available ? (
                  <div className="rounded-lg p-2.5" style={{ background: SURFACE_ALT }}>
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-sm font-medium text-slate-700">DeepSeek Quant reliability</span>
                      <Chip tone={(budget.quant_reliability.invalid_output_fallbacks ?? 0) > 0 ? "warn" : "neutral"}>UTC day</Chip>
                    </div>
                    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums text-slate-600">
                      <span>first calls {budget.quant_reliability.first_calls ?? 0}</span>
                      <span>retries {budget.quant_reliability.retry_calls ?? 0}</span>
                      <span>retries/call {budget.quant_reliability.first_calls
                        ? ((100 * (budget.quant_reliability.retry_calls ?? 0)) / budget.quant_reliability.first_calls).toFixed(1)
                        : "0.0"}%</span>
                      <span>invalid fallbacks {budget.quant_reliability.invalid_output_fallbacks ?? 0}</span>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">
                      Recorded UTC-day events only; cost is estimated, not reconciled with provider billing.
                    </p>
                  </div>
                ) : null}

                {budgetProviders.length === 0 ? (
                  <Empty>No provider budget data.</Empty>
                ) : (
                  budgetProviders.map((b) => {
                    const daySpend = num(b.daily_spend_usd) ?? 0;
                    const dayWarn = num(b.daily_soft_limit_usd) ?? 0;
                    const dayStop = num(b.daily_hard_limit_usd) ?? 0;
                    const hourSpend = num(b.hourly_spend_usd) ?? 0;
                    const hourWarn = num(b.hourly_soft_limit_usd) ?? 0;
                    const hourStop = num(b.hourly_hard_limit_usd) ?? 0;
                    const dayUtil = dayStop > 0 ? (daySpend / dayStop) * 100 : 0;
                    const hourUtil = hourStop > 0 ? (hourSpend / hourStop) * 100 : 0;
                    const hardHour = hourStop > 0 && hourSpend >= hourStop;
                    const softHour = !hardHour && hourWarn > 0 && hourSpend >= hourWarn;
                    const softDay = dayWarn > 0 && daySpend >= dayWarn;
                    const statusTone = b.status === "ok" ? "pos" : b.status === "soft_limit" ? "neutral" : b.status === "disabled" ? "neutral" : "neg";
                    const statusLabel = b.status === "disabled" ? "guard off" : b.status.replace(/_/g, " ");
                    return (
                      <div key={b.provider} className="rounded-lg p-2.5" style={{ background: SURFACE_ALT }}>
                        <div className="mb-1 flex items-center justify-between">
                          <span className="text-sm font-medium text-slate-700">{b.provider}</span>
                          <Chip tone={statusTone}>{statusLabel}</Chip>
                        </div>
                        <div className="mb-1 flex items-center justify-between text-xs tabular-nums text-slate-500">
                          <span>day</span>
                          <span style={{ color: softDay ? AMBER : "#64748b" }}>
                            {usd(daySpend, 2)} · warn {usd(dayWarn, 1)} · stop {usd(dayStop, 1)}
                          </span>
                        </div>
                        <Bar value={dayUtil} tone={dayUtil > 80 ? NEG : softDay ? AMBER : ACCENT} />
                        <div className="mb-1 mt-2 flex items-center justify-between text-xs tabular-nums text-slate-500">
                          <span>hour</span>
                          <span style={{ color: hardHour ? NEG : softHour ? AMBER : "#64748b" }}>
                            {usd(hourSpend, 2)} · warn {usd(hourWarn, 2)} · stop {usd(hourStop, 2)}
                          </span>
                        </div>
                        <Bar value={hourUtil} tone={hardHour ? NEG : softHour ? AMBER : ACCENT} />
                      </div>
                    );
                  })
                )}

              </div>
            </Tile>

            {/* LIVE AI ROSTER */}
            <Tile className="md:col-span-2 xl:col-span-2" maxH={H.aiAgents}>
              <TileTitle>AI agents</TileTitle>
              <div className="mt-3 space-y-2">
                {aiAgents.length === 0 ? (
                  <Empty>No AI agent data.</Empty>
                ) : (
                  aiAgents.map((a, i) => {
                    const disabled = a.model === "kill-switch-v1" || a.model === "budget-guard-v1";
                    const status = disabled ? "disabled" : a.reused_cache ? "cached" : "fresh";
                    const tone = status === "fresh" ? "pos" : status === "cached" ? "neutral" : "neg";
                    return (
                      <div key={`${a.role}-${a.created_at}-${i}`} className="flex items-center justify-between gap-2">
                        <span className="min-w-0">
                          <span className="text-sm font-medium text-slate-700">{roleLabel(a.role)}</span>
                          <span className="block text-xs text-slate-500">
                            {a.provider}/{a.model}
                          </span>
                        </span>
                        <span className="flex shrink-0 items-center gap-2">
                          <span className="text-xs tabular-nums text-slate-500">{usd(num(a.estimated_cost_usd) ?? 0, 3)}</span>
                          <Chip tone={tone}>{status}</Chip>
                        </span>
                      </div>
                    );
                  })
                )}
              </div>
            </Tile>

            {/* DATA FRESHNESS */}
            <Tile className="md:col-span-2 xl:col-span-2" maxH={H.freshness}>
              <TileTitle>Data freshness</TileTitle>
              <div className="mt-3 space-y-2">
                {Object.keys(freshness).length === 0 ? (
                  <Empty>No freshness data.</Empty>
                ) : (
                  Object.entries(freshness).map(([name, f]) => {
                    const ageSec = f.age_seconds;
                    const age =
                      ageSec === null || ageSec === undefined
                        ? "—"
                        : ageSec >= 3600
                        ? `${(ageSec / 3600).toFixed(1)}h`
                        : ageSec >= 60
                        ? `${Math.round(ageSec / 60)}m`
                        : `${Math.round(ageSec)}s`;
                    const tone = f.status === "healthy" ? "pos" : f.status === "stale" ? "neg" : "neutral";
                    return (
                      <div key={name} className="flex items-center justify-between gap-2">
                        <span className="text-sm text-slate-700">{name.replace(/_/g, " ")}</span>
                        <span className="flex shrink-0 items-center gap-2">
                          <span
                            className="text-xs tabular-nums"
                            style={{ color: f.status === "stale" ? NEG : f.status === "delayed" ? AMBER : "#64748b" }}
                          >
                            {age}
                          </span>
                          <Chip tone={tone}>{f.status}</Chip>
                        </span>
                      </div>
                    );
                  })
                )}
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
