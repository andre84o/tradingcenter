"use client";

import {
  CandlestickSeries,
  ColorType,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";

import { createClient } from "@/lib/supabase/client";
import { useT } from "@/app/i18n/useT";

type EpisodeSummary = {
  id: string;
  agent_id: string;
  lineage: string;
  generation: number;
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

type Candle = {
  time: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume_base?: string | null;
  trade_count?: number;
  source?: "live" | "historical" | null;
};

type Decision = {
  id: string;
  agent_id: string;
  lineage?: string | null;
  generation?: number | null;
  time: string | null;
  action: string;
  confidence: string | null;
  strategy_score: string | null;
  rationale: string | null;
  risk_approved: boolean | null;
  risk_reason: string | null;
  stop_loss_price_usd: string | null;
  take_profit_price_usd: string | null;
  market_price_usd: string | null;
  regime: string | null;
  components: Record<string, number>;
  critic_risk_level?: string | null;
  critic_block_entry?: boolean;
  critic_warning?: string | null;
  event_risk?: number | string | null;
  executed_trade_id: string | null;
  executed_side: string | null;
  execution_price_usd: string | null;
  execution_at: string | null;
  execution_realized_pnl_usd: string | null;
};

type StructureLevel = {
  kind: "support" | "resistance";
  timeframe_minutes: number;
  price_usd: string;
  strength: string | null;
  distance_pct: string | null;
};

type ResearchTarget = {
  variant_id: string;
  research_only: boolean;
  break_even_mfe_pct: string;
  target_multiplier: string;
  target_return_pct: string;
  target_price_usd: string;
  semantics: string;
};

type EpisodeReplay = {
  version: string;
  mode: "replay";
  episode: {
    id: string;
    agent_id: string;
    agent_label: string;
    lineage: string;
    generation: number;
    symbol: string;
    opened_at: string;
    closed_at: string;
    holding_minutes: number;
    entry_price_usd: string;
    exit_price_usd: string;
    net_return_pct: string;
    net_pnl_usd: string;
    outcome: string;
    exit_reason: string;
    entry_decision_id: string | null;
    exit_decision_id: string | null;
    entry_score: string | null;
    entry_confidence: string | null;
    entry_rationale: string | null;
    exit_score: string | null;
    exit_confidence: string | null;
    exit_rationale: string | null;
    entry_regime: string | null;
  };
  interval_minutes: number;
  candles: Candle[];
  decisions: Decision[];
  price_lines: {
    actual_stop_loss_usd: string | null;
    actual_take_profit_usd: string | null;
    research_take_profit: ResearchTarget | null;
    structure_levels: StructureLevel[];
  };
};

type LivePosition = {
  agent_id: string;
  agent_label: string;
  lineage: string;
  generation: number;
  symbol: string;
  quantity: string | null;
  entry_price_usd: string | null;
  stop_loss_price_usd: string | null;
  take_profit_price_usd: string | null;
  opened_at: string | null;
  max_exit_at: string | null;
};

type LiveReplay = {
  version: string;
  mode: "live";
  symbol: string;
  interval_minutes: number;
  generated_at: string;
  candles: Candle[];
  decisions: Decision[];
  positions: LivePosition[];
};

type ReplayPayload = EpisodeReplay | LiveReplay;
type Mode = "live" | "replay";

const TIMEFRAMES = [1, 5, 15, 60] as const;
const SYMBOLS = ["BTC/USD", "ETH/USD"] as const;
const RANGE_OPTIONS = [
  { label: "4h", minutes: 240 },
  { label: "24h", minutes: 1440 },
  { label: "7d", minutes: 10080 },
  { label: "30d", minutes: 43200 },
] as const;
const MAX_LIVE_CANDLES = 12000;

function numberValue(value: string | number | null | undefined) {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function price(value: string | number | null | undefined) {
  const parsed = numberValue(value);
  if (parsed === null) return "—";
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(parsed);
}

function pct(value: string | number | null | undefined) {
  const parsed = numberValue(value);
  return parsed === null ? "—" : `${parsed.toFixed(2)}%`;
}

function score(value: string | number | null | undefined) {
  const parsed = numberValue(value);
  return parsed === null ? "—" : parsed.toFixed(3);
}

function utcTime(iso: string): UTCTimestamp {
  return Math.floor(new Date(iso).getTime() / 1000) as UTCTimestamp;
}

function bucketTime(iso: string, intervalMinutes: number): UTCTimestamp {
  const seconds = Math.floor(new Date(iso).getTime() / 1000);
  const bucket = intervalMinutes * 60;
  return (Math.floor(seconds / bucket) * bucket) as UTCTimestamp;
}

function localTime(iso: string | null | undefined) {
  if (!iso) return "—";
  return new Intl.DateTimeFormat("sv-SE", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(iso));
}

function outcomeClass(value: string | undefined) {
  if (value === "win") return "text-emerald-300";
  if (value === "loss") return "text-rose-300";
  return "text-slate-300";
}

function actionClass(action: string) {
  if (action === "buy") return "text-emerald-300";
  if (["sell", "close", "reduce"].includes(action)) return "text-rose-300";
  return "text-slate-300";
}

function AgentChart({
  payload,
  activeDecision,
  fillHeight = false,
  measureMode = false,
}: {
  payload: ReplayPayload;
  activeDecision: Decision | null;
  fillHeight?: boolean;
  measureMode?: boolean;
}) {
  const host = useRef<HTMLDivElement>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const chartRef = useRef<any>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const seriesRef = useRef<any>(null);
  const markersApiRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const priceLineRefs = useRef<any[]>([]);
  const baseMarkersRef = useRef<SeriesMarker<UTCTimestamp>[]>([]);
  const intervalRef = useRef<number>(1);
  const availableTimesRef = useRef<Set<number>>(new Set());
  const fittedRef = useRef(false);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const measureStartLineRef = useRef<any>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const measureEndLineRef = useRef<any>(null);
  const measureStartPriceRef = useRef<number | null>(null);
  const measureLockedRef = useRef(false);
  const measurePanelRef = useRef<HTMLDivElement>(null);

  // Effect 1 — create chart once; only rebuild if fillHeight prop changes
  useEffect(() => {
    const element = host.current;
    if (!element) return;

    const chart = createChart(element, {
      width: element.clientWidth,
      height: fillHeight ? element.clientHeight : 520,
      layout: {
        background: { type: ColorType.Solid, color: "rgba(3, 7, 18, 0)" },
        textColor: "#94a3b8",
        attributionLogo: true,
      },
      grid: {
        vertLines: { color: "rgba(148,163,184,0.07)" },
        horzLines: { color: "rgba(148,163,184,0.07)" },
      },
      rightPriceScale: { borderColor: "rgba(148,163,184,0.16)" },
      timeScale: {
        borderColor: "rgba(148,163,184,0.16)",
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 4,
      },
      crosshair: {
        vertLine: { color: "rgba(148,163,184,0.35)" },
        horzLine: { color: "rgba(148,163,184,0.35)" },
      },
    });

    const candles = chart.addSeries(CandlestickSeries, {
      upColor: "#34d399",
      downColor: "#fb7185",
      borderUpColor: "#34d399",
      borderDownColor: "#fb7185",
      wickUpColor: "#6ee7b7",
      wickDownColor: "#fda4af",
      priceLineVisible: false,
      lastValueVisible: true,
    });

    chartRef.current = chart;
    seriesRef.current = candles;
    markersApiRef.current = createSeriesMarkers(candles, []);
    fittedRef.current = false;

    const resize = new ResizeObserver(() => {
      chart.applyOptions({
        width: element.clientWidth,
        ...(fillHeight ? { height: element.clientHeight } : {}),
      });
    });
    resize.observe(element);

    return () => {
      chartRef.current = null;
      seriesRef.current = null;
      markersApiRef.current = null;
      priceLineRefs.current = [];
      fittedRef.current = false;
      resize.disconnect();
      chart.remove();
    };
  }, [fillHeight]);

  // Effect 2 — update data in-place when payload changes; no chart rebuild
  useEffect(() => {
    const candles = seriesRef.current;
    if (!candles || payload.candles.length === 0) return;

    const seriesData = payload.candles
      .map((row) => ({
        time: utcTime(row.time),
        open: Number(row.open),
        high: Number(row.high),
        low: Number(row.low),
        close: Number(row.close),
      }))
      .filter(
        (row) =>
          Number.isFinite(row.open) &&
          Number.isFinite(row.high) &&
          Number.isFinite(row.low) &&
          Number.isFinite(row.close),
      )
      .sort((a, b) => Number(a.time) - Number(b.time));

    candles.setData(seriesData);

    const availableTimes = new Set(seriesData.map((row) => Number(row.time)));
    availableTimesRef.current = availableTimes;
    intervalRef.current = payload.interval_minutes;

    // Remove previous price lines before adding new ones
    for (const pl of priceLineRefs.current) candles.removePriceLine(pl);
    priceLineRefs.current = [];

    const addLine = (raw: string | null, title: string, color: string, lineStyle: LineStyle) => {
      const value = numberValue(raw);
      if (value === null) return;
      priceLineRefs.current.push(candles.createPriceLine({ price: value, color, lineWidth: 1, lineStyle, axisLabelVisible: true, title }));
    };

    const markers: SeriesMarker<UTCTimestamp>[] = [];

    for (const decision of payload.decisions) {
      if (!decision.time || decision.action === "hold") continue;
      const time = bucketTime(decision.time, payload.interval_minutes);
      if (!availableTimes.has(Number(time))) continue;
      const isBuy = decision.action === "buy";
      markers.push({
        time,
        position: isBuy ? "belowBar" : "aboveBar",
        color: isBuy ? "#34d399" : "#fb7185",
        shape: isBuy ? "arrowUp" : "arrowDown",
        text: decision.action.toUpperCase(),
      });
    }

    if (payload.mode === "replay") {
      const entryTime = bucketTime(payload.episode.opened_at, payload.interval_minutes);
      const exitTime = bucketTime(payload.episode.closed_at, payload.interval_minutes);
      if (availableTimes.has(Number(entryTime)))
        markers.push({ time: entryTime, position: "belowBar", color: "#22d3ee", shape: "arrowUp", text: "ENTRY" });
      if (availableTimes.has(Number(exitTime)))
        markers.push({ time: exitTime, position: "aboveBar", color: "#f472b6", shape: "arrowDown", text: "EXIT" });

      addLine(payload.price_lines.actual_stop_loss_usd, "SL", "#fb7185", LineStyle.Dashed);
      addLine(payload.price_lines.actual_take_profit_usd, "TP", "#34d399", LineStyle.Dashed);
      addLine(payload.price_lines.research_take_profit?.target_price_usd ?? null, "Research TP t1.50", "#22d3ee", LineStyle.Dotted);
      for (const level of payload.price_lines.structure_levels) {
        addLine(
          level.price_usd,
          `${level.kind === "support" ? "S" : "R"} ${level.timeframe_minutes}m`,
          level.kind === "support" ? "#a78bfa" : "#f59e0b",
          LineStyle.SparseDotted,
        );
      }
    } else {
      for (const position of payload.positions) {
        const suffix = position.agent_label;
        const addLiveLine = (raw: string | null, title: string, color: string, style: LineStyle) => {
          const value = numberValue(raw);
          if (value === null) return;
          priceLineRefs.current.push(candles.createPriceLine({ price: value, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title: `${title} · ${suffix}` }));
        };
        addLiveLine(position.entry_price_usd, "ENTRY", "#22d3ee", LineStyle.Dotted);
        addLiveLine(position.stop_loss_price_usd, "SL", "#fb7185", LineStyle.Dashed);
        addLiveLine(position.take_profit_price_usd, "TP", "#34d399", LineStyle.Dashed);
      }
    }

    const sorted = markers.sort((a, b) => Number(a.time) - Number(b.time));
    baseMarkersRef.current = sorted;
    markersApiRef.current?.setMarkers(sorted);

    if (!fittedRef.current) {
      chartRef.current?.timeScale().fitContent();
      fittedRef.current = true;
    }
  }, [payload]);

  // Effect 3 — update only the SELECTED marker when activeDecision changes
  useEffect(() => {
    const api = markersApiRef.current;
    if (!api) return;
    const all = [...baseMarkersRef.current];
    if (activeDecision?.time) {
      const activeTime = bucketTime(activeDecision.time, intervalRef.current);
      if (availableTimesRef.current.has(Number(activeTime))) {
        all.push({ time: activeTime, position: "aboveBar", color: "#ffffff", shape: "circle", text: "SELECTED" });
      }
    }
    api.setMarkers(all.sort((a, b) => Number(a.time) - Number(b.time)));
  }, [activeDecision]);

  // Effect 4 — measure tool
  useEffect(() => {
    const chart = chartRef.current;
    const series = seriesRef.current;
    const panel = measurePanelRef.current;
    if (!chart || !series || !panel) return;

    if (!measureMode) {
      panel.style.display = "none";
      if (measureStartLineRef.current) { series.removePriceLine(measureStartLineRef.current); measureStartLineRef.current = null; }
      if (measureEndLineRef.current) { series.removePriceLine(measureEndLineRef.current); measureEndLineRef.current = null; }
      measureStartPriceRef.current = null;
      measureLockedRef.current = false;
      return;
    }

    panel.style.display = "flex";
    panel.innerHTML = `<span style="color:rgba(148,163,184,0.7)">Klicka för att sätta startpunkt</span>`;

    function fmtPrice(n: number) {
      return n >= 10000 ? n.toFixed(0) : n >= 100 ? n.toFixed(1) : n.toFixed(2);
    }

    function updatePanel(currentPrice: number) {
      const startPrice = measureStartPriceRef.current;
      if (startPrice == null) {
        panel!.innerHTML = `<span style="color:rgba(148,163,184,0.7)">Klicka för att sätta startpunkt</span>`;
        return;
      }
      const pct = ((currentPrice - startPrice) / startPrice) * 100;
      const usd = currentPrice - startPrice;
      const sign = pct >= 0 ? "+" : "";
      const color = pct >= 0 ? "#34d399" : "#fb7185";
      panel!.innerHTML = `
        <span style="color:${color};font-weight:700;font-size:13px;letter-spacing:-0.01em">${sign}${pct.toFixed(2)}%</span>
        <span style="color:rgba(148,163,184,0.3);margin:0 8px">|</span>
        <span style="color:${color};font-weight:600">${sign}$${Math.abs(usd).toFixed(usd < 100 ? 2 : 0)}</span>
        <span style="color:rgba(148,163,184,0.3);margin:0 8px">|</span>
        <span style="color:rgba(148,163,184,0.55);font-size:10px">${fmtPrice(startPrice)} → ${fmtPrice(currentPrice)}</span>
      `;
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    function handleCrosshair(param: any) {
      if (measureLockedRef.current || !param.point) return;
      const p = series.coordinateToPrice(param.point.y);
      if (p == null) return;
      updatePanel(Number(p));
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    function handleClick(param: any) {
      if (!param.point) return;
      const p = series.coordinateToPrice(param.point.y);
      if (p == null) return;
      const clickPrice = Number(p);

      if (measureLockedRef.current) {
        // Third click — reset
        measureLockedRef.current = false;
        if (measureStartLineRef.current) { series.removePriceLine(measureStartLineRef.current); measureStartLineRef.current = null; }
        if (measureEndLineRef.current) { series.removePriceLine(measureEndLineRef.current); measureEndLineRef.current = null; }
        measureStartPriceRef.current = null;
        panel!.innerHTML = `<span style="color:rgba(148,163,184,0.7)">Klicka för att sätta startpunkt</span>`;
        return;
      }

      if (measureStartPriceRef.current == null) {
        // First click — set start line
        measureStartPriceRef.current = clickPrice;
        measureStartLineRef.current = series.createPriceLine({
          price: clickPrice,
          color: "#94a3b8",
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: "▶ START",
        });
      } else {
        // Second click — add end line and lock
        measureLockedRef.current = true;
        measureEndLineRef.current = series.createPriceLine({
          price: clickPrice,
          color: "#94a3b8",
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: "◀ END",
        });
        updatePanel(clickPrice);
      }
    }

    chart.subscribeCrosshairMove(handleCrosshair);
    chart.subscribeClick(handleClick);

    return () => {
      chart.unsubscribeCrosshairMove(handleCrosshair);
      chart.unsubscribeClick(handleClick);
      if (panel) panel.style.display = "none";
      if (measureStartLineRef.current && series) { series.removePriceLine(measureStartLineRef.current); measureStartLineRef.current = null; }
      if (measureEndLineRef.current && series) { series.removePriceLine(measureEndLineRef.current); measureEndLineRef.current = null; }
      measureStartPriceRef.current = null;
      measureLockedRef.current = false;
    };
  }, [measureMode]);

  return (
    <div className={`relative ${fillHeight ? "h-full" : "h-[520px]"} w-full`}>
      <div ref={host} className="h-full w-full" />
      <div
        ref={measurePanelRef}
        className="pointer-events-none absolute bottom-10 left-1/2 hidden -translate-x-1/2 items-center gap-1 rounded-xl border border-white/[0.12] bg-[#060d1f]/90 px-4 py-2 text-xs backdrop-blur-sm"
        style={{ display: "none" }}
      />
    </div>
  );
}

function Metric({
  label,
  value,
  valueClass = "text-white",
}: {
  label: string;
  value: string;
  valueClass?: string;
}) {
  return (
    <div className="rounded-xl border border-white/[0.06] bg-black/20 px-3 py-2.5">
      <p className="text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-300">
        {label}
      </p>
      <p className={`mt-1 text-sm font-semibold ${valueClass}`}>{value}</p>
    </div>
  );
}

function Select({
  value,
  onChange,
  options,
  className,
}: {
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("click", handleClick);
    return () => document.removeEventListener("click", handleClick);
  }, []);

  function handleToggle() {
    if (!open && ref.current) {
      const rect = ref.current.getBoundingClientRect();
      setPos({ top: rect.bottom + 4, left: rect.left, width: rect.width });
    }
    setOpen((v) => !v);
  }

  const selected = options.find((o) => o.value === value);

  return (
    <div ref={ref} className={`relative ${className ?? ""}`}>
      <button
        type="button"
        onClick={handleToggle}
        className="flex w-full items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-slate-950/80 px-3 py-2 text-xs text-white outline-none"
      >
        <span className="truncate">{selected?.label ?? value}</span>
        <svg viewBox="0 0 16 16" className={`h-3 w-3 shrink-0 text-slate-300 transition-transform ${open ? "rotate-180" : ""}`} fill="none">
          <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
        </svg>
      </button>
      {open && pos && createPortal(
        <div
          style={{ position: "fixed", top: pos.top, left: pos.left, width: pos.width, zIndex: 9999 }}
          className="overflow-hidden rounded-xl border border-white/[0.1] bg-slate-900/95 py-1 shadow-xl backdrop-blur"
        >
          {options.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => { onChange(opt.value); setOpen(false); }}
              className={`w-full truncate px-3 py-2 text-left text-xs transition hover:bg-white/[0.06] ${opt.value === value ? "text-cyan-200" : "text-slate-200"}`}
            >
              {opt.label}
            </button>
          ))}
        </div>,
        document.body
      )}
    </div>
  );
}

export function TradingChartSection({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);
  const [mode, setMode] = useState<Mode>("live");
  const [symbol, setSymbol] = useState<(typeof SYMBOLS)[number]>("BTC/USD");
  const [timeframe, setTimeframe] = useState<(typeof TIMEFRAMES)[number]>(1);
  const [rangeMinutes, setRangeMinutes] = useState(1440);
  const [episodes, setEpisodes] = useState<EpisodeSummary[]>([]);
  const [episodeId, setEpisodeId] = useState("");
  const [selectedAgentId, setSelectedAgentId] = useState("all");
  const [payload, setPayload] = useState<ReplayPayload | null>(null);
  const [activeDecision, setActiveDecision] = useState<Decision | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [sideOpen, setSideOpen] = useState(true);
  const [fullscreen, setFullscreen] = useState(false);
  const [measureMode, setMeasureMode] = useState(false);

  async function accessToken() {
    const {
      data: { session },
    } = await supabase.auth.getSession();
    if (!session?.access_token) {
      throw new Error("Authentication session is missing");
    }
    return session.access_token;
  }

  async function apiFetch(path: string) {
    if (!apiUrl) throw new Error("Trading API URL is not configured");
    const token = await accessToken();
    const response = await fetch(`${apiUrl}${path}`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      throw new Error(body?.detail ?? `Request failed (${response.status})`);
    }
    return response;
  }

  async function loadEpisodes() {
    const response = await apiFetch(
      `/v1/agent-replay/trades?symbol=${encodeURIComponent(symbol)}&limit=40`,
    );
    const data = (await response.json()) as { episodes?: EpisodeSummary[] };
    const rows = data.episodes ?? [];
    setEpisodes(rows);
    setEpisodeId((current) => {
      if (current && rows.some((row) => row.id === current)) return current;
      return rows[0]?.id ?? "";
    });
  }

  async function loadLive() {
    const response = await apiFetch(
      `/v1/agent-replay/live?symbol=${encodeURIComponent(symbol)}&interval_minutes=${timeframe}&minutes=${rangeMinutes}`,
    );
    const next = (await response.json()) as LiveReplay;
    setPayload(next);
  }

  async function loadReplay() {
    if (!episodeId) {
      setPayload(null);
      return;
    }
    const response = await apiFetch(
      `/v1/agent-replay/trades/${episodeId}?interval_minutes=${timeframe}&padding_minutes=60`,
    );
    const next = (await response.json()) as EpisodeReplay;
    setPayload(next);
    const entryDecision =
      next.decisions.find((row) => row.action === "buy") ??
      next.decisions[0] ??
      null;
    setActiveDecision(entryDecision);
  }

  useEffect(() => {
    loadEpisodes().catch((reason) => {
      setError(reason instanceof Error ? reason.message : "Replay list unavailable");
    });
  }, [apiUrl, symbol]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");

    const run = async () => {
      try {
        if (mode === "live") {
          await loadLive();
        } else {
          await loadReplay();
        }
      } catch (reason) {
        if (!cancelled) {
          setError(reason instanceof Error ? reason.message : "Chart data unavailable");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    run();

    if (mode !== "live") {
      return () => {
        cancelled = true;
      };
    }

    const refreshSeconds =
      rangeMinutes <= 1440 ? 15 : rangeMinutes <= 10080 ? 30 : 60;
    const timer = window.setInterval(run, refreshSeconds * 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [apiUrl, mode, symbol, timeframe, episodeId, rangeMinutes]);

  const replayEpisode = payload?.mode === "replay" ? payload.episode : null;
  const replayPriceLines = payload?.mode === "replay" ? payload.price_lines : null;
  const rawLivePositions = payload?.mode === "live" ? payload.positions : [];
  const rawDecisions = payload?.decisions ?? [];

  const liveAgents = useMemo(() => {
    const agents = new Map<string, string>();

    for (const position of rawLivePositions) {
      agents.set(position.agent_id, position.agent_label);
    }

    for (const decision of rawDecisions) {
      if (!decision.agent_id) continue;
      const label =
        decision.lineage && decision.generation !== null && decision.generation !== undefined
          ? `${decision.lineage} · G${decision.generation}`
          : decision.lineage ?? decision.agent_id.slice(0, 8);
      if (!agents.has(decision.agent_id)) {
        agents.set(decision.agent_id, label);
      }
    }

    return Array.from(agents.entries())
      .map(([id, label]) => ({ id, label }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [rawDecisions, rawLivePositions]);

  useEffect(() => {
    if (mode !== "live") return;
    if (
      selectedAgentId !== "all" &&
      !liveAgents.some((agent) => agent.id === selectedAgentId)
    ) {
      setSelectedAgentId("all");
    }
  }, [liveAgents, mode, selectedAgentId]);

  const livePositions = useMemo(
    () =>
      mode === "live" && selectedAgentId !== "all"
        ? rawLivePositions.filter(
            (position) => position.agent_id === selectedAgentId,
          )
        : rawLivePositions,
    [mode, rawLivePositions, selectedAgentId],
  );

  const decisions = useMemo(
    () =>
      mode === "live" && selectedAgentId !== "all"
        ? rawDecisions.filter(
            (decision) => decision.agent_id === selectedAgentId,
          )
        : rawDecisions,
    [mode, rawDecisions, selectedAgentId],
  );

  const chartPayload = useMemo<ReplayPayload | null>(() => {
    if (!payload) return null;
    if (payload.mode !== "live") return payload;
    return {
      ...payload,
      decisions,
      positions: livePositions,
    };
  }, [payload, decisions, livePositions]);

  useEffect(() => {
    if (!chartPayload) {
      setActiveDecision(null);
      return;
    }

    const visibleDecisions = chartPayload.decisions;
    setActiveDecision((current) => {
      if (
        current &&
        visibleDecisions.some((decision) => decision.id === current.id)
      ) {
        return current;
      }
      return visibleDecisions.at(-1) ?? null;
    });
  }, [chartPayload]);

  const researchTarget =
    payload?.mode === "replay" ? payload.price_lines.research_take_profit : null;

  function decisionConsequence(decision: Decision) {
    const isReplayEntry =
      replayEpisode?.entry_decision_id === decision.id;
    const isReplayExit =
      replayEpisode?.exit_decision_id === decision.id;
    const executed = Boolean(decision.executed_trade_id);
    const executedSide = decision.executed_side?.toLowerCase() ?? null;

    if (decision.action === "buy" && decision.risk_approved === false) {
      return {
        tone: "blocked" as const,
        label: t.tradingChart.riskBlocked,
        detail: t.tradingChart.noTradeOpened,
        price: null,
        result: null,
      };
    }

    if (executed || isReplayEntry || isReplayExit) {
      const isEntry = executedSide === "buy" || isReplayEntry;
      const executionPrice =
        decision.execution_price_usd ??
        (isEntry
          ? replayEpisode?.entry_price_usd
          : replayEpisode?.exit_price_usd) ??
        null;

      return {
        tone: isEntry ? ("entry" as const) : ("exit" as const),
        label: isEntry
          ? t.tradingChart.entryOpened
          : t.tradingChart.exitClosed,
        detail:
          decision.risk_approved === true
            ? t.tradingChart.riskApproved
            : null,
        price: executionPrice,
        result:
          isReplayExit && replayEpisode
            ? {
                returnPct: replayEpisode.net_return_pct,
                outcome: replayEpisode.outcome,
                exitReason: replayEpisode.exit_reason,
              }
            : null,
      };
    }

    if (decision.action === "buy" && decision.risk_approved === true) {
      return {
        tone: "pending" as const,
        label: t.tradingChart.riskApproved,
        detail: t.tradingChart.approvedNoExecution,
        price: null,
        result: null,
      };
    }

    return null;
  }

  return (
    <>
    <section className="space-y-4">
      <div className="glass-panel overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 border-b border-white/[0.06] px-4 py-3 sm:px-5">
          <div className="mr-auto">
            <p className="text-[9px] font-semibold uppercase tracking-[0.16em] text-cyan-300/80">
              {t.tradingChart.eyebrow}
            </p>
            <h2 className="mt-1 text-lg font-semibold text-white">
              {t.tradingChart.title}
            </h2>
          </div>

          <button
            type="button"
            onClick={() => setMeasureMode((v) => !v)}
            className={"rounded-lg border p-2 transition " + (measureMode ? "border-cyan-300/30 bg-cyan-300/[0.1] text-cyan-200" : "border-white/[0.08] text-slate-300 hover:bg-white/[0.06] hover:text-white")}
            title="Mätverktyg"
          >
            <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
              <rect x="1" y="5" width="14" height="6" rx="1"/>
              <path d="M4 5v2M7 5v3M10 5v2M13 5v3"/>
            </svg>
          </button>

          <button
            type="button"
            onClick={() => { setFullscreen(true); setMeasureMode(false); }}
            className="rounded-lg border border-white/[0.08] p-2 text-slate-300 transition hover:bg-white/[0.06] hover:text-white"
            title="Fullskärm"
          >
            <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none">
              <path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>

          <div className="flex rounded-xl border border-white/[0.08] bg-black/25 p-1">
            {(["live", "replay"] as const).map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => {
                  if (
                    item === "live" &&
                    Math.ceil(rangeMinutes / timeframe) > MAX_LIVE_CANDLES
                  ) {
                    setTimeframe(
                      TIMEFRAMES.find(
                        (candidate) =>
                          Math.ceil(rangeMinutes / candidate) <=
                          MAX_LIVE_CANDLES,
                      ) ?? 60,
                    );
                  }
                  setMode(item);
                }}
                className={
                  "rounded-lg px-3 py-1.5 text-xs font-medium transition " +
                  (mode === item
                    ? "bg-cyan-400/[0.14] text-cyan-100"
                    : "text-slate-400 hover:text-white")
                }
              >
                {item === "live" ? t.tradingChart.live : t.tradingChart.replay}
              </button>
            ))}
          </div>

          <Select
            value={symbol}
            onChange={(v) => setSymbol(v as (typeof SYMBOLS)[number])}
            options={SYMBOLS.map((s) => ({ value: s, label: s }))}
            className="min-w-[120px]"
          />

          {mode === "live" && (
            <Select
              value={selectedAgentId}
              onChange={setSelectedAgentId}
              className="min-w-[220px]"
              options={[
                { value: "all", label: t.tradingChart.allAgents },
                ...liveAgents.map((a) => ({ value: a.id, label: a.label })),
              ]}
            />
          )}

          <div className="flex rounded-xl border border-white/[0.08] bg-black/25 p-1">
            {TIMEFRAMES.map((item) => {
              const disabled =
                mode === "live" &&
                Math.ceil(rangeMinutes / item) > MAX_LIVE_CANDLES;

              return (
                <button
                  key={item}
                  type="button"
                  disabled={disabled}
                  onClick={() => setTimeframe(item)}
                  className={
                    "rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition " +
                    (disabled
                      ? "cursor-not-allowed text-slate-700"
                      : timeframe === item
                        ? "bg-white/[0.10] text-white"
                        : "text-slate-300 hover:text-slate-200")
                  }
                >
                  {item < 60 ? `${item}m` : "1h"}
                </button>
              );
            })}
          </div>

          {mode === "live" && (
            <div
              className="flex rounded-xl border border-white/[0.08] bg-black/25 p-1"
              aria-label={t.tradingChart.range}
            >
              {RANGE_OPTIONS.map((item) => (
                <button
                  key={item.minutes}
                  type="button"
                  onClick={() => {
                    const compatibleTimeframe =
                      TIMEFRAMES.find(
                        (candidate) =>
                          Math.ceil(item.minutes / candidate) <=
                          MAX_LIVE_CANDLES,
                      ) ?? 60;
                    if (
                      Math.ceil(item.minutes / timeframe) >
                      MAX_LIVE_CANDLES
                    ) {
                      setTimeframe(compatibleTimeframe);
                    }
                    setRangeMinutes(item.minutes);
                  }}
                  className={
                    "rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition " +
                    (rangeMinutes === item.minutes
                      ? "bg-cyan-400/[0.12] text-cyan-100"
                      : "text-slate-300 hover:text-white")
                  }
                >
                  {item.label}
                </button>
              ))}
            </div>
          )}
        </div>

        {mode === "replay" && (
          <div className="border-b border-white/[0.06] px-4 py-3 sm:px-5">
            <Select
              value={episodeId}
              onChange={setEpisodeId}
              options={
                episodes.length === 0
                  ? [{ value: "", label: t.tradingChart.noTrades }]
                  : episodes.map((row) => ({
                      value: row.id,
                      label: `${row.symbol} · ${row.lineage} · ${localTime(row.opened_at)} · ${pct(row.net_return_pct)}`,
                    }))
              }
            />
          </div>
        )}

        {error && (
          <div className="border-b border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-sm text-rose-100">
            {error}
          </div>
        )}

        <div className={`grid min-h-[560px] ${sideOpen ? "lg:grid-cols-[minmax(0,1fr)_320px]" : "lg:grid-cols-[minmax(0,1fr)_32px]"}`}>
          <div className="relative min-w-0 border-b border-white/[0.06] lg:border-b-0 lg:border-r">
            {loading && !payload ? (
              <div className="flex h-[520px] items-center justify-center text-sm text-slate-300">
                {t.tradingChart.loading}
              </div>
            ) : chartPayload?.candles.length ? (
              <>
                <AgentChart payload={chartPayload} activeDecision={activeDecision} measureMode={measureMode} />
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-white/[0.05] px-4 py-2 text-[10px] text-slate-300">
                  <span><span className="text-emerald-300">▲</span> BUY / ENTRY</span>
                  <span><span className="text-rose-300">▼</span> SELL / EXIT</span>
                  <span className="text-rose-300">--- SL</span>
                  <span className="text-emerald-300">--- TP</span>
                  {mode === "replay" && (
                    <span className="text-cyan-300">··· Research TP t1.50</span>
                  )}
                  <a
                    href="https://www.tradingview.com/"
                    target="_blank"
                    rel="noreferrer"
                    className="ml-auto text-slate-600 hover:text-slate-300"
                  >
                    Charts by TradingView
                  </a>
                </div>
              </>
            ) : (
              <div className="flex h-[520px] items-center justify-center text-sm text-slate-300">
                {t.tradingChart.noCandles}
              </div>
            )}
          </div>

          <aside className={`border-l border-white/[0.06] ${sideOpen ? "p-4" : "flex items-start justify-center pt-3"}`}>
            {sideOpen ? (
              <div className="flex items-center justify-between">
                <p className="text-[9px] font-semibold uppercase tracking-[0.15em] text-slate-300">
                  {t.tradingChart.agentDecision}
                </p>
                <button
                  type="button"
                  onClick={() => setSideOpen(false)}
                  className="rounded-md p-1 text-slate-300 transition hover:bg-white/[0.06] hover:text-white"
                  title="Stäng panel"
                >
                  <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                    <path d="M6 3l5 5-5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
                  </svg>
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => setSideOpen(true)}
                className="flex h-7 w-7 items-center justify-center rounded-lg text-slate-300 transition hover:bg-white/[0.06] hover:text-white"
                title="Öppna panel"
              >
                <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                  <path d="M10 3l-5 5 5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              </button>
            )}

            {sideOpen && <>
            {activeDecision ? (
              <div className="mt-3 space-y-3">
                <div className="flex items-center justify-between">
                  <span className={`text-base font-semibold uppercase ${actionClass(activeDecision.action)}`}>
                    {activeDecision.action}
                  </span>
                  <span className="text-[10px] text-slate-300">
                    {localTime(activeDecision.time)}
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <Metric label="Score" value={score(activeDecision.strategy_score)} />
                  <Metric label={t.tradingChart.confidence} value={score(activeDecision.confidence)} />
                  <Metric label="Regime" value={activeDecision.regime ?? "—"} />
                  <Metric
                    label="Risk Guard"
                    value={activeDecision.risk_reason ?? "—"}
                    valueClass={
                      activeDecision.risk_approved === false
                        ? "text-rose-300"
                        : "text-emerald-300"
                    }
                  />
                </div>

                <div className="rounded-xl border border-white/[0.06] bg-black/20 p-3">
                  <p className="text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-300">
                    {t.tradingChart.why}
                  </p>
                  <p className="mt-2 text-xs leading-relaxed text-slate-300">
                    {activeDecision.rationale || "—"}
                  </p>
                </div>

                <div className="space-y-1.5">
                  {Object.entries(activeDecision.components ?? {}).map(([key, value]) => (
                    <div key={key} className="flex items-center justify-between text-xs">
                      <span className="capitalize text-slate-300">{key}</span>
                      <span className={numberValue(value) !== null && Number(value) >= 0 ? "text-emerald-300" : "text-rose-300"}>
                        {score(value)}
                      </span>
                    </div>
                  ))}
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-300">Event risk</span>
                    <span className="text-slate-300">{score(activeDecision.event_risk)}</span>
                  </div>
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-300">Critic</span>
                    <span className={activeDecision.critic_block_entry ? "text-rose-300" : "text-slate-300"}>
                      {activeDecision.critic_risk_level ?? "—"}
                    </span>
                  </div>
                </div>
              </div>
            ) : (
              <p className="mt-3 text-xs text-slate-300">
                {t.tradingChart.noDecision}
              </p>
            )}

            <div className="mt-5 border-t border-white/[0.06] pt-4">
              <p className="text-[9px] font-semibold uppercase tracking-[0.15em] text-slate-300">
                {mode === "live" ? t.tradingChart.openPositions : t.tradingChart.tradeResult}
              </p>

              {mode === "live" ? (
                <div className="mt-3 space-y-2">
                  {livePositions.length === 0 && (
                    <p className="text-xs text-slate-300">{t.tradingChart.noOpenPositions}</p>
                  )}
                  {livePositions.map((position) => (
                    <div key={position.agent_id} className="rounded-xl border border-white/[0.06] bg-black/20 p-3">
                      <div className="flex justify-between text-xs">
                        <span className="font-medium text-white">{position.agent_label}</span>
                        <span className="text-cyan-300">{price(position.entry_price_usd)}</span>
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-2 text-[10px]">
                        <span className="text-slate-300">SL <strong className="text-rose-300">{price(position.stop_loss_price_usd)}</strong></span>
                        <span className="text-slate-300">TP <strong className="text-emerald-300">{price(position.take_profit_price_usd)}</strong></span>
                      </div>
                    </div>
                  ))}
                </div>
              ) : replayEpisode ? (
                <div className="mt-3 grid grid-cols-2 gap-2">
                  <Metric label="Entry" value={price(replayEpisode.entry_price_usd)} />
                  <Metric label="Exit" value={price(replayEpisode.exit_price_usd)} />
                  <Metric
                    label={t.tradingChart.return}
                    value={pct(replayEpisode.net_return_pct)}
                    valueClass={outcomeClass(replayEpisode.outcome)}
                  />
                  <Metric label="Regime" value={replayEpisode.entry_regime ?? "—"} />
                  <Metric
                    label="SL"
                    value={price(replayPriceLines?.actual_stop_loss_usd)}
                    valueClass="text-rose-300"
                  />
                  <Metric
                    label="TP"
                    value={price(replayPriceLines?.actual_take_profit_usd)}
                    valueClass="text-emerald-300"
                  />
                </div>
              ) : null}

              {mode === "replay" && researchTarget && (
                <div className="mt-3 rounded-xl border border-cyan-300/15 bg-cyan-300/[0.05] p-3">
                  <div className="flex items-center justify-between">
                    <p className="text-[10px] font-semibold text-cyan-100">
                      Research · {researchTarget.variant_id}
                    </p>
                    <span className="rounded-full border border-cyan-300/20 px-2 py-0.5 text-[9px] text-cyan-200">
                      {t.tradingChart.researchOnly}
                    </span>
                  </div>
                  <p className="mt-2 text-xl font-semibold text-cyan-200">
                    {price(researchTarget.target_price_usd)}
                  </p>
                  <p className="mt-1 text-[10px] leading-relaxed text-slate-300">
                    {pct(researchTarget.target_return_pct)} från entry-fill. {t.tradingChart.notProductionTp}
                  </p>
                </div>
              )}
            </div>
            </>}
          </aside>
        </div>
      </div>

      <div className="glass-panel p-4 sm:p-5">
        <div className="mb-3 flex items-center justify-between">
          <div>
            <p className="text-[9px] font-semibold uppercase tracking-[0.15em] text-slate-300">
              {t.tradingChart.timeline}
            </p>
            <p className="mt-1 text-xs text-slate-300">
              {t.tradingChart.timelineHint}
            </p>
          </div>
          {mode === "live" && payload?.mode === "live" && (
            <span className="text-[10px] text-emerald-300">
              ● {t.tradingChart.autoRefresh}
            </span>
          )}
        </div>

        <div className="max-h-64 overflow-y-auto rounded-xl border border-white/[0.05]">
          {decisions.length === 0 ? (
            <p className="p-4 text-xs text-slate-300">{t.tradingChart.noDecision}</p>
          ) : (
            decisions.slice().reverse().map((decision) => {
              const consequence = decisionConsequence(decision);
              const isHold = decision.action === "hold";

              return (
                <div
                  key={decision.id}
                  onClick={() => setActiveDecision(decision)}
                  className={
                    "w-full cursor-pointer border-b border-white/[0.04] px-3 py-3 text-left transition last:border-0 " +
                    (activeDecision?.id === decision.id
                      ? "bg-white/[0.07]"
                      : isHold
                        ? "bg-black/10 hover:bg-white/[0.025]"
                        : "hover:bg-white/[0.04]")
                  }
                >
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px]">
                    <span className="w-[82px] shrink-0 text-slate-400">
                      {localTime(decision.time)}
                    </span>
                    <span className={`min-w-[54px] font-semibold uppercase ${actionClass(decision.action)}`}>
                      {decision.action}
                    </span>
                    <span className="font-mono text-slate-300">
                      score {score(decision.strategy_score)}
                    </span>
                    <span className="text-slate-400">
                      {decision.regime ?? "—"}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-slate-400">
                      {decision.rationale ?? "—"}
                    </span>
                  </div>

                  {consequence && (
                    <div className="ml-[94px] mt-2 flex flex-wrap items-center gap-2 text-[10px]">
                      <span
                        className={
                          "rounded-full border px-2 py-1 font-semibold uppercase tracking-[0.08em] " +
                          (consequence.tone === "blocked"
                            ? "border-rose-300/20 bg-rose-300/[0.08] text-rose-200"
                            : consequence.tone === "entry"
                              ? "border-cyan-300/20 bg-cyan-300/[0.08] text-cyan-200"
                              : consequence.tone === "exit"
                                ? "border-violet-300/20 bg-violet-300/[0.08] text-violet-200"
                                : "border-amber-300/20 bg-amber-300/[0.08] text-amber-200")
                        }
                      >
                        {consequence.label}
                      </span>

                      {consequence.detail && (
                        <span className="text-slate-300">
                          → {consequence.detail}
                        </span>
                      )}

                      {consequence.price && (
                        <span className="font-mono font-semibold text-white">
                          @ {price(consequence.price)}
                        </span>
                      )}

                      {consequence.result && (
                        <>
                          <span className="text-slate-500">→</span>
                          <span className={`font-semibold ${outcomeClass(consequence.result.outcome)}`}>
                            {t.tradingChart.result} {pct(consequence.result.returnPct)}
                          </span>
                          <span className="text-slate-500">
                            · {consequence.result.exitReason}
                          </span>
                        </>
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </section>

    {fullscreen && (<>
      <div className="fixed inset-0 z-50 flex flex-col bg-[#060d1f] text-white">
        <div className="flex flex-wrap items-center gap-2 border-b border-white/[0.06] px-4 py-2">
          <p className="mr-1 text-sm font-semibold text-white">{t.tradingChart.title}</p>

          <div className="flex rounded-xl border border-white/[0.08] bg-black/25 p-1">
            {(["live", "replay"] as const).map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => {
                  if (item === "live" && Math.ceil(rangeMinutes / timeframe) > MAX_LIVE_CANDLES) {
                    setTimeframe(TIMEFRAMES.find((c) => Math.ceil(rangeMinutes / c) <= MAX_LIVE_CANDLES) ?? 60);
                  }
                  setMode(item);
                }}
                className={"rounded-lg px-3 py-1.5 text-xs font-medium transition " + (mode === item ? "bg-cyan-400/[0.14] text-cyan-100" : "text-slate-300 hover:text-white")}
              >
                {item === "live" ? t.tradingChart.live : t.tradingChart.replay}
              </button>
            ))}
          </div>

          <Select
            value={symbol}
            onChange={(v) => setSymbol(v as (typeof SYMBOLS)[number])}
            options={SYMBOLS.map((s) => ({ value: s, label: s }))}
            className="min-w-[110px]"
          />

          {mode === "live" && (
            <Select
              value={selectedAgentId}
              onChange={setSelectedAgentId}
              className="min-w-[180px]"
              options={[{ value: "all", label: t.tradingChart.allAgents }, ...liveAgents.map((a) => ({ value: a.id, label: a.label }))]}
            />
          )}

          {mode === "replay" && (
            <Select
              value={episodeId}
              onChange={setEpisodeId}
              className="min-w-[220px]"
              options={episodes.length === 0
                ? [{ value: "", label: t.tradingChart.noTrades }]
                : episodes.map((row) => ({ value: row.id, label: `${row.symbol} · ${row.lineage} · ${localTime(row.opened_at)} · ${pct(row.net_return_pct)}` }))}
            />
          )}

          <div className="flex rounded-xl border border-white/[0.08] bg-black/25 p-1">
            {TIMEFRAMES.map((item) => {
              const disabled = mode === "live" && Math.ceil(rangeMinutes / item) > MAX_LIVE_CANDLES;
              return (
                <button
                  key={item}
                  type="button"
                  disabled={disabled}
                  onClick={() => setTimeframe(item)}
                  className={"rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition " + (timeframe === item ? "bg-white/[0.10] text-white" : disabled ? "cursor-not-allowed text-slate-600" : "text-slate-300 hover:text-white")}
                >
                  {item < 60 ? `${item}m` : "1h"}
                </button>
              );
            })}
          </div>

          {mode === "live" && (
            <div className="flex rounded-xl border border-white/[0.08] bg-black/25 p-1">
              {RANGE_OPTIONS.map((item) => (
                <button
                  key={item.minutes}
                  type="button"
                  onClick={() => {
                    const compatibleTimeframe = TIMEFRAMES.find((c) => Math.ceil(item.minutes / c) <= MAX_LIVE_CANDLES) ?? 60;
                    if (Math.ceil(item.minutes / timeframe) > MAX_LIVE_CANDLES) setTimeframe(compatibleTimeframe);
                    setRangeMinutes(item.minutes);
                  }}
                  className={"rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition " + (rangeMinutes === item.minutes ? "bg-cyan-400/[0.12] text-cyan-100" : "text-slate-300 hover:text-white")}
                >
                  {item.label}
                </button>
              ))}
            </div>
          )}

          {activeDecision && (
            <span className="rounded-full border border-cyan-300/20 bg-cyan-300/[0.08] px-2.5 py-0.5 text-[11px] text-cyan-200">
              {activeDecision.lineage ?? activeDecision.agent_id.slice(0, 8)}
              {activeDecision.generation != null && ` · G${activeDecision.generation}`}
            </span>
          )}

          <button
            type="button"
            onClick={() => setMeasureMode((v) => !v)}
            className={"rounded-lg border p-2 transition " + (measureMode ? "border-cyan-300/30 bg-cyan-300/[0.1] text-cyan-200" : "border-white/[0.08] text-slate-300 hover:bg-white/[0.06] hover:text-white")}
            title="Mätverktyg"
          >
            <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
              <rect x="1" y="5" width="14" height="6" rx="1"/>
              <path d="M4 5v2M7 5v3M10 5v2M13 5v3"/>
            </svg>
          </button>

          <button
            type="button"
            onClick={() => { setFullscreen(false); setMeasureMode(false); }}
            className="ml-auto rounded-lg border border-white/[0.08] p-2 text-slate-300 transition hover:bg-white/[0.06] hover:text-white"
            title="Stäng fullskärm"
          >
            <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none">
              <path d="M6 2v4H2M14 6h-4V2M10 14v-4h4M2 10h4v4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
        </div>
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="min-w-0 flex-1 overflow-hidden border-r border-white/[0.06]">
            {chartPayload?.candles.length ? (
              <AgentChart payload={chartPayload} activeDecision={activeDecision} fillHeight measureMode={measureMode} />
            ) : (
              <div className="flex h-full items-center justify-center text-sm text-slate-300">
                {loading ? t.tradingChart.loading : t.tradingChart.noCandles}
              </div>
            )}
          </div>
          <div className="flex w-[380px] shrink-0 flex-col overflow-hidden text-white">
            <div className="border-b border-white/[0.08] bg-white/[0.03] px-4 py-3">
              <p className="text-[9px] font-semibold uppercase tracking-[0.15em] text-slate-300">
                {t.tradingChart.timeline}
              </p>
            </div>
            <div className="flex-1 overflow-y-auto">
              {decisions.length === 0 ? (
                <p className="p-4 text-xs text-slate-300">{t.tradingChart.noDecision}</p>
              ) : (
                decisions.slice().reverse().map((decision) => {
                  const isHold = decision.action === "hold";
                  const consequence = decisionConsequence(decision);
                  return (
                    <div
                      key={decision.id}
                      onClick={() => setActiveDecision(decision)}
                      className={
                        "w-full cursor-pointer border-b border-white/[0.04] px-3 py-3 text-left transition last:border-0 " +
                        (activeDecision?.id === decision.id
                          ? "bg-white/[0.07]"
                          : isHold
                            ? "bg-black/10 hover:bg-white/[0.025]"
                            : "hover:bg-white/[0.04]")
                      }
                    >
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px]">
                        <span className="w-[82px] shrink-0 text-slate-400">
                          {localTime(decision.time)}
                        </span>
                        <span className={`min-w-[54px] font-semibold uppercase ${actionClass(decision.action)}`}>
                          {decision.action}
                        </span>
                        <span className="font-mono text-slate-300">
                          score {score(decision.strategy_score)}
                        </span>
                        <span className="text-slate-400">
                          {decision.regime ?? "—"}
                        </span>
                        <span className="min-w-0 flex-1 truncate text-slate-400">
                          {decision.rationale ?? "—"}
                        </span>
                      </div>
                      {consequence && (
                        <div className="ml-[94px] mt-2 flex flex-wrap items-center gap-2 text-[10px]">
                          <span
                            className={
                              "rounded-full border px-2 py-1 font-semibold uppercase tracking-[0.08em] " +
                              (consequence.tone === "blocked"
                                ? "border-rose-300/20 bg-rose-300/[0.08] text-rose-200"
                                : consequence.tone === "entry"
                                  ? "border-cyan-300/20 bg-cyan-300/[0.08] text-cyan-200"
                                  : consequence.tone === "exit"
                                    ? "border-violet-300/20 bg-violet-300/[0.08] text-violet-200"
                                    : "border-amber-300/20 bg-amber-300/[0.08] text-amber-200")
                            }
                          >
                            {consequence.label}
                          </span>
                          {consequence.detail && (
                            <span className="text-slate-300">→ {consequence.detail}</span>
                          )}
                          {consequence.price && (
                            <span className="font-mono font-semibold text-white">@ {price(consequence.price)}</span>
                          )}
                          {consequence.result && (
                            <>
                              <span className="text-slate-300">→</span>
                              <span className={`font-semibold ${outcomeClass(consequence.result.outcome)}`}>
                                {t.tradingChart.result} {pct(consequence.result.returnPct)}
                              </span>
                              <span className="text-slate-300">· {consequence.result.exitReason}</span>
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>
      </div>
    </> )}
    </>
  );
}
