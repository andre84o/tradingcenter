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

import { SAGE, toneColor, usd, signUsd, plain, num, pct } from "./sage-ui";
import {
  Tile,
  TileTitle,
  Label,
  Chip,
  Bar,
  Expandable,
  Stat,
  Empty,
  ResearchTiles,
  LearningTiles,
  CalibrationTable,
  RegimeTile,
  CorrelatedExposurePanel,
  ColonyTile,
  type ColonyAgent,
  useCapabilities,
} from "./sage-live-tiles";
import { ResearchHub } from "./research-hub";
import { ExecutedTradesChartTile } from "./executed-trades-chart";
import { CollapseChevron, usePersistentOpen } from "./use-persistent-open";
import { MobileDrawer, MobileMenuButton } from "./mobile-drawer";
import { StrategyAdvisorTile } from "./strategy-advisor-tile";
import { AiBudgetTile } from "./ai-budget-tile";
import {
  PortfolioPeriodBoxes,
  PortfolioPeriodControl,
  PortfolioPnlStat,
  usePortfolioPeriod,
  usePortfolioPeriodData,
} from "./portfolio-period";
import type { PaperMonitoring } from "./paper-monitoring-section";
import { agentDisplayName, agentLineageLabel } from "./agent-identity";
import { useT } from "@/app/i18n/useT";
import { fill, labelFor } from "@/app/i18n/labels";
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
  portfolio: 300,
  regime: 300,
  fleet: 300,
  positions: 285,
  colony: 440,
  advisor: 720,
  intel: 278,
  actions: 780,
  latest: 400,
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

/* --------------------------------- atoms ----------------------------------- */
// Tile / Chip / Bar / Expandable etc. are shared with the live tiles.

/* --------------------------- derived helpers ------------------------------- */
function horizonLabel(minutes: number) {
  if (minutes === 1440) return "24h";
  if (minutes === 240) return "4h";
  if (minutes === 60) return "1h";
  return `${minutes}m`;
}

function roleLabel(
  role: string,
  labels: { quant: string; macro: string; critic: string; synthesis: string },
) {
  if (role === "quant") return labels.quant;
  if (role === "macro") return labels.macro;
  if (role === "critic") return labels.critic;
  if (role === "synthesis") return labels.synthesis;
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
  { id: "sg-portfolio", key: "portfolio" },
  { id: "sg-positions", key: "positions" },
  { id: "sg-colony", key: "colony" },
  { id: "sg-advisor", key: "advisor" },
  { id: "sg-intel", key: "intel" },
  { id: "sg-actions", key: "actions" },
  { id: "sg-latest", key: "latest" },
  { id: "sg-strategy", key: "strategy" },
  { id: "sg-challengers", key: "challengers" },
  { id: "sg-research-hub", key: "researchHub" },
  { id: "sg-learning", key: "learning" },
  { id: "sg-ingestion", key: "ingestion" },
  { id: "sg-capability", key: "capability" },
  { id: "sg-system", key: "system" },
  { id: "sg-ai-ops", key: "aiOps" },
] as const;

function SectionList({ active, onSelect }: { active: string; onSelect: (id: string) => void }) {
  const labels = useT().dashboard.sections;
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
              {labels[s.key]}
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
  const d = t.dashboard;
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
  const { period, setPreset, setCustom } = usePortfolioPeriod();
  const periodState = usePortfolioPeriodData(apiUrl, period);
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

  /* --- Open positions: owning agent, by id from the colony roster --- */
  const agentById = new Map(agents.map((a) => [a.id, a]));
  const agentName = (id: string) => {
    const a = agentById.get(id);
    return a ? `${agentDisplayName(a)}${a.agent_number ? ` #${a.agent_number}` : ""}` : id.slice(0, 8);
  };

  /* --- Open positions: mark = latest close on the shortest timeframe --- */
  const markOf = (sym: string) => {
    const rows = quantRows.filter((q) => q.symbol === sym).sort((x, y) => x.interval_minutes - y.interval_minutes);
    return num(rows[0]?.close_price);
  };
  const nowMs = useNow();
  const [edgeOpen, toggleEdge] = usePersistentOpen("edge-open");
  const [intelOpen, toggleIntel] = usePersistentOpen("intel-open");
  const [positionsOpen, togglePositions] = usePersistentOpen("positions-open");

  return (
    <div
      className="mx-auto max-w-[1400px] px-4 pb-6 md:px-0 md:pt-6 xl:max-w-[1680px] 2xl:max-w-[2100px] min-[1920px]:max-w-[2240px] min-[2400px]:max-w-[2480px]"
      style={{ color: "#1f2937", scrollBehavior: "smooth" }}
    >
      {/* slim top header: logo + lang/paper/sign-out. On mobile it is sticky with
          the section menu trigger far left and the main hamburger far right. */}
      <header
        className="sticky top-0 z-40 -mx-4 flex items-center gap-3 border-b bg-white/85 px-4 pb-3 pt-[max(0.75rem,env(safe-area-inset-top))] backdrop-blur-md md:static md:mx-0 md:flex-wrap md:justify-between md:bg-transparent md:px-5 md:pb-4 md:pt-0 md:backdrop-blur-none xl:px-6"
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
            <p className="px-3 text-xs font-medium uppercase tracking-wide text-slate-500">{t.sidebar.sections}</p>
            <SectionList active={active} onSelect={go} />
          </div>
        </nav>

        {/* ---------- MAIN + RIGHT SYSTEM PANEL ---------- */}
        <div className="min-w-0 flex-1 pt-4 md:pt-6">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-6 xl:grid-cols-12 xl:gap-5">
            {/* 1. PORTFOLIO OVERVIEW — hero tile */}
            <Tile id="sg-portfolio" className="md:col-span-4 md:row-span-2 xl:col-span-12 xl:row-auto min-[1920px]:col-span-6" maxH={H.portfolio}>
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <TileTitle>{d.portfolio.title}</TileTitle>
                <div className="flex flex-wrap items-center gap-2">
                  <PortfolioPeriodControl period={period} onPreset={setPreset} onCustom={setCustom} />
                  <Chip tone="accent">{fill(d.portfolio.activeAgents, { n: summary.active_agents })}</Chip>
                </div>
              </div>

              <div className="mb-5 flex flex-wrap items-end gap-6">
                <div>
                  <Label>{d.portfolio.totalEquity}</Label>
                  <p className="text-lg font-semibold tabular-nums text-slate-800">{usd(equity, 2)}</p>
                </div>
                <PortfolioPnlStat state={periodState} dayPnl={dayPnl} dayPnlPct={dayPnlPct} />
              </div>

              <PortfolioPeriodBoxes
                state={periodState}
                live={{
                  exposure,
                  exposureLimit,
                  exposureUtil,
                  heatLine:
                    portfolioHeat !== null && stopRisk !== null
                      ? fill(d.portfolio.heatLine, { pct: portfolioHeat.toFixed(2), usd: usd(stopRisk, 2) })
                      : portfolioHeatStatus
                      ? fill(d.portfolio.heatStatus, {
                          status: labelFor(d.enums.heatStatus, portfolioHeatStatus.toLowerCase()),
                        })
                      : d.portfolio.heatNone,
                  dailyLoss,
                  dailyLossLimit,
                  dailyLossUtil,
                  aiDay,
                  footer: fill(d.portfolio.footer, {
                    open: summary.open_positions,
                    retired: summary.dead_agents,
                    gen: summary.generations,
                  }),
                }}
              />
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
            <Tile className="md:col-span-2 xl:col-span-6 min-[1920px]:col-span-3" maxH={H.fleet}>
              <TileTitle>{d.fleet.title}</TileTitle>
              <div className="mt-3 grid grid-cols-2 gap-3">
                <div>
                  <Label>{d.fleet.active}</Label>
                  <p className="text-lg font-semibold tabular-nums" style={{ color: ACCENT }}>{summary.active_agents}</p>
                </div>
                <div>
                  <Label>{d.fleet.retired}</Label>
                  <p className="text-lg font-semibold tabular-nums text-slate-500">{summary.dead_agents}</p>
                </div>
                <div>
                  <Label>{d.fleet.generations}</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">{summary.generations}</p>
                </div>
                <div>
                  <Label>{d.fleet.openRisk}</Label>
                  <p className="text-sm font-semibold tabular-nums text-slate-800">{fill(d.fleet.pos, { n: summary.open_positions })}</p>
                </div>
              </div>
            </Tile>

            {/* 2. OPEN POSITIONS — wide live-risk table */}
            <Tile id="sg-positions" className="md:col-span-6 xl:col-span-12">
              {/* Clicking the header opens or closes the tile, like the Strategy Advisor. */}
              <div
                className={`flex cursor-pointer items-center justify-between ${positionsOpen ? "mb-3" : ""}`}
                onClick={togglePositions}
              >
                <span
                  role="button"
                  tabIndex={0}
                  aria-expanded={positionsOpen}
                  aria-controls="sg-positions-body"
                  aria-label={positionsOpen ? d.positions.collapse : d.positions.expand}
                  title={positionsOpen ? d.positions.collapse : d.positions.expand}
                  className="inline-flex items-center gap-1.5 rounded-md focus-visible:outline focus-visible:outline-2"
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      togglePositions();
                    }
                  }}
                >
                  <TileTitle>{d.positions.title}</TileTitle>
                  <CollapseChevron open={positionsOpen} />
                </span>
                <Chip tone={positions.length > 0 ? "neg" : "neutral"}>
                  {positions.length > 0 ? d.positions.riskOnBook : d.positions.flat}
                </Chip>
              </div>
              {positionsOpen && (
              <div id="sg-positions-body">
              {positions.length === 0 ? (
                <Empty>{d.positions.empty}</Empty>
              ) : (
                <div className="sage-scroll max-h-[168px] overflow-auto pr-3">
                  <table className="w-full border-collapse text-sm">
                    {/* Column names stay pinned while the rows scroll in this box. */}
                    <thead className="sticky top-0 z-[1]" style={{ background: SURFACE }}>
                      <tr className="text-xs uppercase tracking-wide text-slate-500">
                        <th className="py-2 pr-3 text-left font-medium">{d.positions.cols.symbol}</th>
                        <th className="px-3 py-2 text-left font-medium">{d.positions.cols.agent}</th>
                        <th className="px-3 py-2 text-left font-medium">{d.positions.cols.side}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.qty}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.entry}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.mark}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.upnl}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.notional}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.stop}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.target}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.positions.cols.rr}</th>
                        <th className="pl-3 py-2 text-right font-medium">{d.positions.cols.hold}</th>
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
                            <td className="px-3 py-2.5 text-slate-700">
                              {agentName(p.agent_id)}
                            </td>
                            <td className="px-3 py-2.5">
                              <Chip tone="pos">{d.positions.long}</Chip>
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
                              {holdMin !== null ? fill(d.units.m, { n: Math.round(holdMin) }) : "—"}
                              {leftMin !== null && (
                                <span className="block text-xs text-slate-400">
                                  {fill(d.positions.left, { time: fill(d.units.m, { n: Math.round(leftMin) }) })}
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <p className="mt-2 text-xs text-slate-500">{d.positions.markNote}</p>
                </div>
              )}
              <CorrelatedExposurePanel apiUrl={apiUrl} />
              </div>
              )}
            </Tile>

            {/* AGENT COLONY — one card per agent, grows with the colony (scrolls inside) */}
            <ColonyTile
              apiUrl={apiUrl}
              agents={agents}
              capabilities={monitoring?.genome_capability_statuses ?? []}
              maxH={H.colony}
            />

            {/* STRATEGY ADVISOR — why agents do not trade / do not profit, and what to fix */}
            <StrategyAdvisorTile apiUrl={apiUrl} maxH={H.advisor} />

            {/* 4b. MARKET INTELLIGENCE — real snapshot */}
            <Tile id="sg-intel" className="md:col-span-6 xl:col-span-12" maxH={intelOpen ? H.intel : undefined}>
              {/* Clicking the header opens or closes the tile, like the Strategy Advisor. */}
              <div
                className={`flex cursor-pointer items-center justify-between ${
                  intelOpen ? "sticky -top-5 z-10 -mx-5 -mt-5 mb-3 px-5 pb-3 pt-5" : ""
                }`}
                style={{ background: SURFACE }}
                onClick={toggleIntel}
              >
                <span
                  role="button"
                  tabIndex={0}
                  aria-expanded={intelOpen}
                  aria-controls="sg-intel-body"
                  aria-label={intelOpen ? d.intel.collapse : d.intel.expand}
                  title={intelOpen ? d.intel.collapse : d.intel.expand}
                  className="inline-flex items-center gap-1.5 rounded-md focus-visible:outline focus-visible:outline-2"
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      toggleIntel();
                    }
                  }}
                >
                  <TileTitle>{d.intel.title}</TileTitle>
                  <CollapseChevron open={intelOpen} />
                </span>
                {marketIntelligence ? (
                  <div className="flex items-center gap-2">
                    {news.market_regime && (
                      <Chip tone={news.market_regime === "risk_on" ? "pos" : news.market_regime === "risk_off" ? "neg" : "neutral"}>
                        {fill(d.intel.news, { regime: labelFor(d.enums.newsRegime, news.market_regime) })}
                      </Chip>
                    )}
                    {eventRiskLevel && (
                      <Chip tone={eventRiskTone as "pos" | "neg" | "warn"}>
                        {fill(d.intel.eventRisk, { level: labelFor(d.enums.eventRisk, eventRiskLevel) })}
                        {eventRiskNum !== null ? ` · ${(eventRiskNum * 100).toFixed(0)}%` : ""}
                      </Chip>
                    )}
                    <Chip tone={marketIntelligence.is_fresh ? "pos" : "warn"}>
                      {marketIntelligence.is_fresh ? t.common.enums.freshness.fresh : t.common.enums.freshness.stale}
                    </Chip>
                  </div>
                ) : null}
              </div>
              {!intelOpen ? null : !marketIntelligence ? (
                <p className="text-sm text-slate-500">{d.intel.unavailable}</p>
              ) : (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                  <div className="md:col-span-2 space-y-2">
                    {intelEvents.length === 0 ? (
                      <p className="text-sm text-slate-500">{d.intel.noEvents}</p>
                    ) : (
                      intelEvents.slice(0, 4).map((e, i) => (
                        <div key={i} className="rounded-xl p-2.5" style={{ background: SURFACE_ALT }}>
                          <div className="flex items-start justify-between gap-2">
                            <span className="text-sm text-slate-700">{e.headline ?? "—"}</span>
                            {e.impact && (
                              <Chip tone={e.impact === "bullish" ? "pos" : e.impact === "bearish" ? "neg" : "neutral"}>
                                {labelFor(t.common.enums.direction, e.impact)}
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
                      <Label>{d.intel.macro}</Label>
                      <p className="text-sm font-semibold tabular-nums text-slate-800">
                        {fill(d.intel.series, { n: macro.series_count ?? 0 })}
                      </p>
                      <p className="text-xs text-slate-500 tabular-nums">
                        {macro.vintage_date ? fill(d.intel.vintage, { date: macro.vintage_date }) : ""}
                        {macro.point_in_time ? d.intel.pointInTime : ""}
                      </p>
                    </div>
                    <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                      <Label>{d.intel.snapshot}</Label>
                      <p className="mt-1 text-xs text-slate-500 tabular-nums">
                        {fill(d.intel.fingerprint, { id: marketIntelligence.snapshot_fingerprint?.slice(0, 8) ?? "—" })}
                      </p>
                    </div>
                  </div>
                </div>
              )}
            </Tile>

            {/* Real market candles, RSI and executed PAPER fills only */}
            <ExecutedTradesChartTile apiUrl={apiUrl} symbols={symbols} maxH={H.actions} latestMaxH={H.latest} />

            {/* AI shadow edge — real shadow_summary */}
            <Tile className="md:col-span-6 xl:col-span-12" maxH={edgeOpen ? H.edge : undefined}>
              {/* Clicking the header opens or closes the tile, like the Strategy Advisor. */}
              <div
                className={`flex cursor-pointer items-center justify-between ${
                  edgeOpen ? "sticky -top-5 z-10 -mx-5 -mt-5 mb-3 px-5 pb-3 pt-5" : ""
                }`}
                style={{ background: SURFACE }}
                onClick={toggleEdge}
              >
                <span
                  role="button"
                  tabIndex={0}
                  aria-expanded={edgeOpen}
                  aria-controls="sg-edge-body"
                  aria-label={edgeOpen ? d.edge.collapse : d.edge.expand}
                  title={edgeOpen ? d.edge.collapse : d.edge.expand}
                  className="inline-flex items-center gap-1.5 rounded-md focus-visible:outline focus-visible:outline-2"
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      toggleEdge();
                    }
                  }}
                >
                  <TileTitle>{d.edge.title}</TileTitle>
                  <CollapseChevron open={edgeOpen} />
                </span>
                <Chip tone="accent">{d.edge.accuracyVsBaseline}</Chip>
              </div>
              {edgeOpen && (
              <div id="sg-edge-body">
              <CalibrationTable apiUrl={apiUrl} />

              {/* AI shadow edge sub-table */}
              <div className="mt-5">
              <div className="mb-2 flex items-center justify-between">
                <Label>{d.edge.shadowLabel}</Label>
                <Chip tone="neutral">{d.edge.observational}</Chip>
              </div>
              {shadowRows.length === 0 ? (
                <p className="text-sm text-slate-500">{d.edge.empty}</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-sm">
                    <thead>
                      <tr className="text-xs uppercase tracking-wide text-slate-500">
                        <th className="py-2 pr-3 text-left font-medium">{d.edge.cols.role}</th>
                        <th className="px-3 py-2 text-left font-medium">{d.edge.cols.model}</th>
                        <th className="px-3 py-2 text-left font-medium">{d.edge.cols.horizon}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.edge.cols.samples}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.edge.cols.accuracy}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.edge.cols.baseline}</th>
                        <th className="px-3 py-2 text-right font-medium">{d.edge.cols.edge}</th>
                        <th className="pl-3 py-2 text-right font-medium">{d.edge.cols.freshReused}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shadowRows.map((s, i) => {
                        const acc = num(s.accuracy);
                        const base = num(s.best_naive_accuracy);
                        const edge = num(s.edge_vs_best_naive_pp);
                        return (
                          <tr key={i} className="border-t" style={{ borderColor: BORDER }}>
                            <td className="py-2.5 pr-3 font-semibold text-slate-800">{roleLabel(s.role, d.aiAgents.roles)}</td>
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
              </div>
              )}
            </Tile>

            {/* 6. STRATEGY LAB + CHAMPION & SHADOWS + CHALLENGERS */}
            <ResearchTiles apiUrl={apiUrl} maxH={{ strategy: H.strategy, champion: H.champion, challengers: H.challengers }} />

            {/* 6b. RESEARCH HUB — research test cards, detail popup and AI explanation */}
            <ResearchHub apiUrl={apiUrl} />

            {/* 7. LEARNING + COST-DRAG + INGESTION + CAPABILITY */}
            <LearningTiles
              apiUrl={apiUrl}
              maxH={{ learning: H.learning, costDrag: H.costDrag, ingestion: H.ingestion, capability: H.capability }}
            />

            {/* 8. SYSTEM — utilization */}
            <Tile id="sg-system" className="md:col-span-3 xl:col-span-4" maxH={H.utilization}>
              <div className="sticky -top-5 z-10 -mx-5 -mt-5 px-5 pb-3 pt-5" style={{ background: SURFACE }}>
                <TileTitle>{d.utilization.title}</TileTitle>
              </div>
              <div className="space-y-3">
                {[
                  { k: "exposure", label: d.utilization.exposure, v: exposureUtil },
                  { k: "daily-loss", label: d.utilization.dailyLoss, v: dailyLossUtil },
                ].map((u) => (
                  <div key={u.k}>
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-sm text-slate-600">{u.label}</span>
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
                  <Label>{d.utilization.dailyLossHeadroom}</Label>
                  <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>
                    {dailyLossHeadroom !== null ? usd(dailyLossHeadroom) : "—"}
                  </p>
                </div>
                <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                  <Label>{d.utilization.exposureHeadroom}</Label>
                  <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>
                    {exposureHeadroom !== null ? usd(exposureHeadroom) : "—"}
                  </p>
                </div>
              </div>

              <div className="mt-4 flex flex-wrap gap-2">
                {liveTradingEnabled !== null && (
                  <Chip tone={liveTradingEnabled ? "neg" : "pos"}>
                    {fill(d.utilization.liveExec, { state: liveTradingEnabled ? d.utilization.on : d.utilization.off })}
                  </Chip>
                )}
                {killSwitches.map((k) => (
                  <Chip key={k.k} tone={k.on ? "accent" : "neg"}>
                    {fill(d.utilization.killSwitch, {
                      name: d.utilization.switchNames[k.k as keyof typeof d.utilization.switchNames],
                      state: k.on ? d.utilization.on : d.utilization.off,
                    })}
                  </Chip>
                ))}
              </div>

              {/* per-agent lifecycle roster — expandable detail */}
              <div className="mt-4">
                <div className="flex items-center justify-between">
                  <Label>{d.utilization.roster}</Label>
                  <span className="text-xs tabular-nums text-slate-500">{fill(d.utilization.agentsCount, { n: agents.length })}</span>
                </div>
                {/* own scroll area so the roster can grow without pushing the tile */}
                <div className="sage-scroll mt-2 max-h-[248px] space-y-2 overflow-y-auto pr-1">
                  {agents.length === 0 ? (
                    <Empty>{d.utilization.noAgents}</Empty>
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
                                {agentDisplayName(a)} #{a.agent_number}
                              </span>
                              <span className="text-xs text-slate-400">{agentLineageLabel(a)}</span>
                              <Chip tone={stateTone}>{labelFor(t.common.enums.lifecycle, state)}</Chip>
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
                              <Stat k={d.utilization.stats.lifecyclePolicy} v={a.lifecycle_policy_version ?? "—"} />
                              <Stat k={d.utilization.stats.riskPolicy} v={a.risk_policy_version ?? "—"} />
                              <Stat
                                k={d.utilization.stats.episodes}
                                v={fill(d.utilization.stats.episodesValue, {
                                  n: a.completed_episodes ?? 0,
                                  rel: a.reliable_lifecycle_episodes ?? 0,
                                })}
                              />
                              <Stat k={d.utilization.stats.peakEquity} v={a.peak_net_equity_usd ? usd(num(a.peak_net_equity_usd) ?? 0) : "—"} />
                              <Stat
                                k={d.utilization.stats.expectancy}
                                v={`${r(e10)} / ${r(e20)} / ${r(e40)}`}
                                tone={e40 !== null ? toneColor(e40) : undefined}
                              />
                              <Stat k={d.utilization.stats.birthCapital} v={usd(num(a.birth_capital_usd) ?? 0)} />
                              <Stat k={d.utilization.stats.drawdown} v={dd !== null ? pct(dd, 1) : "—"} tone={NEG} />
                              <Stat k={d.utilization.stats.risk} v={rm !== null ? rm.toFixed(2) : "—"} />
                            </div>
                            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums text-slate-500">
                              {a.execution_halt_reason && (
                                <span style={{ color: NEG }}>{fill(d.utilization.halt, { reason: a.execution_halt_reason })}</span>
                              )}
                              {a.death_reason && <span style={{ color: NEG }}>{fill(d.utilization.death, { reason: a.death_reason })}</span>}
                              {a.probation_started_at && (
                                <span style={{ color: AMBER }}>
                                  {fill(d.utilization.probation, { date: a.probation_started_at.slice(0, 10) })}
                                </span>
                              )}
                              {a.reactivated_at && (
                                <span style={{ color: POS }}>
                                  {fill(d.utilization.reactivated, { date: a.reactivated_at.slice(0, 10) })}
                                </span>
                              )}
                            </div>
                            {(a.lifecycle_history ?? []).length > 0 && (
                              <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
                                <Label>{d.utilization.history}</Label>
                                <ol className="mt-2 space-y-1.5">
                                  {(a.lifecycle_history ?? []).slice(0, 8).map((h) => (
                                    <li key={h.id} className="flex gap-2 text-xs">
                                      <span className="mt-1 inline-block h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: ACCENT }} aria-hidden />
                                      <span className="min-w-0">
                                        <span className="font-medium text-slate-700 tabular-nums">
                                          {labelFor(t.common.enums.lifecycle, h.from_state)} → {labelFor(t.common.enums.lifecycle, h.to_state)}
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
            <Tile className="md:col-span-3 xl:col-span-4 min-[1920px]:col-span-2" maxH={H.workers}>
              <TileTitle>{d.workers.title}</TileTitle>
              <div className="mt-3 space-y-2">
                {workers.length === 0 ? (
                  <Empty>{d.workers.empty}</Empty>
                ) : (
                  workers.map((w) => {
                    const ok = w.active_state === "active" || w.status === "ok";
                    return (
                      <div key={w.unit} className="flex items-center justify-between gap-2">
                        <span className="min-w-0 truncate text-sm text-slate-700" title={w.unit}>
                          {w.unit.replace(/\.service$/, "")}
                        </span>
                        <Chip tone={ok ? "pos" : "neg"}>{labelFor(d.enums.worker, w.active_state ?? w.status)}</Chip>
                      </div>
                    );
                  })
                )}
              </div>
              {capSummary && (
                <div className="mt-4 grid grid-cols-2 gap-2">
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>{d.workers.needsDecision}</Label>
                    <p className="text-sm font-semibold tabular-nums text-slate-800">{capSummary.needs_decision}</p>
                  </div>
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>{d.workers.needsDefinition}</Label>
                    <p className="text-sm font-semibold tabular-nums text-slate-800">{capSummary.needs_definition}</p>
                  </div>
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>{d.workers.working}</Label>
                    <p className="text-sm font-semibold tabular-nums text-slate-800">{capSummary.system_working}</p>
                  </div>
                  <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                    <Label>{d.workers.done}</Label>
                    <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>{capSummary.done}</p>
                  </div>
                </div>
              )}
            </Tile>

            {/* AI BUDGET — global guard + provider spend/guard telemetry */}
            <AiBudgetTile budget={budget} maxH={H.budgets} />

            {/* LIVE AI ROSTER */}
            <Tile className="md:col-span-3 xl:col-span-6 min-[1920px]:col-span-2" maxH={H.aiAgents}>
              <TileTitle>{d.aiAgents.title}</TileTitle>
              <div className="mt-3 space-y-2">
                {aiAgents.length === 0 ? (
                  <Empty>{d.aiAgents.empty}</Empty>
                ) : (
                  aiAgents.map((a, i) => {
                    const disabled = a.model === "kill-switch-v1" || a.model === "budget-guard-v1";
                    const status = disabled ? "disabled" : a.reused_cache ? "cached" : "fresh";
                    const tone = status === "fresh" ? "pos" : status === "cached" ? "neutral" : "neg";
                    return (
                      <div key={`${a.role}-${a.created_at}-${i}`} className="flex items-center justify-between gap-2">
                        <span className="min-w-0">
                          <span className="text-sm font-medium text-slate-700">{roleLabel(a.role, d.aiAgents.roles)}</span>
                          <span className="block text-xs text-slate-500">
                            {a.provider}/{a.model}
                          </span>
                        </span>
                        <span className="flex shrink-0 items-center gap-2">
                          <span className="text-xs tabular-nums text-slate-500">{usd(num(a.estimated_cost_usd) ?? 0, 3)}</span>
                          <Chip tone={tone}>{t.common.enums.freshness[status]}</Chip>
                        </span>
                      </div>
                    );
                  })
                )}
              </div>
            </Tile>

            {/* DATA FRESHNESS */}
            <Tile className="md:col-span-6 xl:col-span-6 min-[1920px]:col-span-2" maxH={H.freshness}>
              <TileTitle>{d.freshness.title}</TileTitle>
              <div className="mt-3 space-y-2">
                {Object.keys(freshness).length === 0 ? (
                  <Empty>{d.freshness.empty}</Empty>
                ) : (
                  Object.entries(freshness).map(([name, f]) => {
                    const ageSec = f.age_seconds;
                    const age =
                      ageSec === null || ageSec === undefined
                        ? "—"
                        : ageSec >= 3600
                        ? fill(d.units.h, { n: (ageSec / 3600).toFixed(1) })
                        : ageSec >= 60
                        ? fill(d.units.m, { n: Math.round(ageSec / 60) })
                        : fill(d.units.s, { n: Math.round(ageSec) });
                    const tone = f.status === "healthy" ? "pos" : f.status === "stale" ? "neg" : "neutral";
                    return (
                      <div key={name} className="flex items-center justify-between gap-2">
                        <span className="text-sm text-slate-700">{labelFor(t.system.enums.freshnessSource, name)}</span>
                        <span className="flex shrink-0 items-center gap-2">
                          <span
                            className="text-xs tabular-nums"
                            style={{ color: f.status === "stale" ? NEG : f.status === "delayed" ? AMBER : "#64748b" }}
                          >
                            {age}
                          </span>
                          <Chip tone={tone}>{labelFor(d.enums.dataFreshness, f.status)}</Chip>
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
