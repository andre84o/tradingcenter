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
import { requireAccessToken } from "@/lib/supabase/access-token";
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
  market_bid_price_usd: string | null;
  market_ask_price_usd: string | null;
  execution_reference_side: "bid" | "ask" | "market" | null;
  execution_reference_price_usd: string | null;
  execution_price_usd: string | null;
  execution_gross_notional_usd: string | null;
  execution_fee_usd: string | null;
  execution_slippage_cost_usd: string | null;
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
type PositionToolMode = "off" | "long" | "short";

type PositionDrawing = {
  side: Exclude<PositionToolMode, "off">;
  entry: number;
  target: number;
  stop: number;
  startLogical: number;
  endLogical: number;
  locked: boolean;
};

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

function localDayStartIso() {
  const now = new Date();
  return new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate(),
  ).toISOString();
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
  positionToolMode = "off",
}: {
  payload: ReplayPayload;
  activeDecision: Decision | null;
  fillHeight?: boolean;
  positionToolMode?: PositionToolMode;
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
  const [positionDrawing, setPositionDrawing] = useState<PositionDrawing | null>(null);
  const positionDrawingRef = useRef<PositionDrawing | null>(null);
  const [positionOverlayTick, setPositionOverlayTick] = useState(0);
  const positionRafRef = useRef<number | null>(null);
  const [positionRiskUsd, setPositionRiskUsd] = useState(100);

  function commitPositionDrawing(next: PositionDrawing | null) {
    if (positionRafRef.current !== null) {
      cancelAnimationFrame(positionRafRef.current);
      positionRafRef.current = null;
    }
    positionDrawingRef.current = next;
    setPositionDrawing(next);
  }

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

  // Effect 4 — TradingView-style Long / Short Position drawing tool.
  useEffect(() => {
    const chart = chartRef.current;
    const series = seriesRef.current;
    if (!chart || !series) return;

    if (positionToolMode === "off") {
      commitPositionDrawing(null);
      return;
    }

    commitPositionDrawing(null);
    const activeSide: Exclude<PositionToolMode, "off"> =
      positionToolMode === "long" ? "long" : "short";

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    function pointPrice(param: any) {
      if (!param.point) return null;
      const value = series.coordinateToPrice(param.point.y);
      return value == null ? null : Number(value);
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    function pointLogical(param: any) {
      if (!param.point) return null;
      const value = chart.timeScale().coordinateToLogical(param.point.x);
      return value == null ? null : Number(value);
    }

    function normalizedTarget(
      side: Exclude<PositionToolMode, "off">,
      entry: number,
      rawPrice: number,
    ) {
      const distance = Math.max(Math.abs(rawPrice - entry), entry * 0.0005);
      return side === "long" ? entry + distance : entry - distance;
    }

    function stopForTarget(
      side: Exclude<PositionToolMode, "off">,
      entry: number,
      target: number,
    ) {
      const rewardDistance = Math.abs(target - entry);
      const riskDistance = Math.max(rewardDistance / 2, entry * 0.00025);
      return side === "long" ? entry - riskDistance : entry + riskDistance;
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    function handleCrosshair(param: any) {
      const current = positionDrawingRef.current;
      if (!current || current.locked) return;

      const nextPrice = pointPrice(param);
      const nextLogical = pointLogical(param);
      if (nextPrice == null || nextLogical == null) return;

      const target = normalizedTarget(current.side, current.entry, nextPrice);
      positionDrawingRef.current = {
        ...current,
        target,
        stop: stopForTarget(current.side, current.entry, target),
        endLogical: nextLogical,
      };
      if (positionRafRef.current === null) {
        positionRafRef.current = requestAnimationFrame(() => {
          positionRafRef.current = null;
          setPositionOverlayTick((t) => t + 1);
        });
      }
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    function handleClick(param: any) {
      const clickPrice = pointPrice(param);
      const logical = pointLogical(param);
      if (clickPrice == null || logical == null) return;

      const current = positionDrawingRef.current;

      if (current?.locked) return;

      if (!current) {
        const side = activeSide;
        const initialDistance = clickPrice * 0.005;
        const target =
          side === "long"
            ? clickPrice + initialDistance
            : clickPrice - initialDistance;
        const stop =
          side === "long"
            ? clickPrice - initialDistance / 2
            : clickPrice + initialDistance / 2;

        commitPositionDrawing({
          side,
          entry: clickPrice,
          target,
          stop,
          startLogical: logical,
          endLogical: logical + 8,
          locked: false,
        });
        return;
      }

      const target = normalizedTarget(
        current.side,
        current.entry,
        clickPrice,
      );
      commitPositionDrawing({
        ...current,
        target,
        stop: stopForTarget(current.side, current.entry, target),
        endLogical:
          Math.abs(logical - current.startLogical) < 2
            ? current.startLogical + 8
            : logical,
        locked: true,
      });
    }

    chart.subscribeCrosshairMove(handleCrosshair);
    chart.subscribeClick(handleClick);

    const handleRangeChange = () => {
      setPositionOverlayTick((value) => value + 1);
    };
    chart
      .timeScale()
      .subscribeVisibleLogicalRangeChange(handleRangeChange);

    return () => {
      if (positionRafRef.current !== null) {
        cancelAnimationFrame(positionRafRef.current);
        positionRafRef.current = null;
      }
      chart.unsubscribeCrosshairMove(handleCrosshair);
      chart.unsubscribeClick(handleClick);
      chart
        .timeScale()
        .unsubscribeVisibleLogicalRangeChange(handleRangeChange);
      commitPositionDrawing(null);
    };
  }, [positionToolMode]);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if ((e.key === "Delete" || e.key === "Backspace" || e.key === "Escape") && positionDrawingRef.current) {
        commitPositionDrawing(null);
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, []);

  function updatePositionFromPointer(
    handle: "target" | "entry" | "stop" | "end",
    clientX: number,
    clientY: number,
  ) {
    const chart = chartRef.current;
    const series = seriesRef.current;
    const element = host.current;
    const current = positionDrawingRef.current;
    if (!chart || !series || !element || !current) return;

    const rect = element.getBoundingClientRect();

    if (handle === "end") {
      const logical = chart
        .timeScale()
        .coordinateToLogical(clientX - rect.left);
      if (logical == null) return;
      commitPositionDrawing({
        ...current,
        endLogical: Math.max(
          current.startLogical + 2,
          Number(logical),
        ),
        locked: true,
      });
      return;
    }

    const rawPrice = series.coordinateToPrice(clientY - rect.top);
    if (rawPrice == null) return;
    const nextPrice = Number(rawPrice);

    if (handle === "entry") {
      const delta = nextPrice - current.entry;
      commitPositionDrawing({
        ...current,
        entry: nextPrice,
        target: current.target + delta,
        stop: current.stop + delta,
        locked: true,
      });
      return;
    }

    if (handle === "target") {
      const target =
        current.side === "long"
          ? Math.max(nextPrice, current.entry * 1.00001)
          : Math.min(nextPrice, current.entry * 0.99999);
      commitPositionDrawing({
        ...current,
        target,
        locked: true,
      });
      return;
    }

    const stop =
      current.side === "long"
        ? Math.min(nextPrice, current.entry * 0.99999)
        : Math.max(nextPrice, current.entry * 1.00001);
    commitPositionDrawing({
      ...current,
      stop,
      locked: true,
    });
  }

  function startPositionMove(event: React.PointerEvent) {
    event.preventDefault();
    event.stopPropagation();

    const chart = chartRef.current;
    const series = seriesRef.current;
    const element = host.current;
    const initial = positionDrawingRef.current;
    if (!chart || !series || !element || !initial) return;

    const rect = element.getBoundingClientRect();
    const startPriceRaw = series.coordinateToPrice(event.clientY - rect.top);
    const startLogicalRaw = chart.timeScale().coordinateToLogical(event.clientX - rect.left);
    if (startPriceRaw == null || startLogicalRaw == null) return;

    const startPrice = Number(startPriceRaw);
    const startLogical = Number(startLogicalRaw);
    const { entry: initEntry, target: initTarget, stop: initStop, startLogical: initStart, endLogical: initEnd } = initial;

    const move = (e: PointerEvent) => {
      const r = element.getBoundingClientRect();
      const cp = series.coordinateToPrice(e.clientY - r.top);
      const cl = chart.timeScale().coordinateToLogical(e.clientX - r.left);
      if (cp == null || cl == null) return;
      const priceDelta = Number(cp) - startPrice;
      const logicalDelta = Number(cl) - startLogical;
      commitPositionDrawing({
        ...initial,
        entry: initEntry + priceDelta,
        target: initTarget + priceDelta,
        stop: initStop + priceDelta,
        startLogical: initStart + logicalDelta,
        endLogical: initEnd + logicalDelta,
        locked: true,
      });
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  function startPositionDrag(
    handle: "target" | "entry" | "stop" | "end",
    event: React.PointerEvent,
  ) {
    event.preventDefault();
    event.stopPropagation();

    const move = (pointerEvent: PointerEvent) => {
      updatePositionFromPointer(
        handle,
        pointerEvent.clientX,
        pointerEvent.clientY,
      );
    };
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
    };

    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
  }

  function positionGeometry() {
    const chart = chartRef.current;
    const series = seriesRef.current;
    const drawing = positionDrawingRef.current;
    if (!chart || !series || !drawing) return null;

    const x1 = chart
      .timeScale()
      .logicalToCoordinate(drawing.startLogical);
    const x2 = chart
      .timeScale()
      .logicalToCoordinate(drawing.endLogical);
    const yEntry = series.priceToCoordinate(drawing.entry);
    const yTarget = series.priceToCoordinate(drawing.target);
    const yStop = series.priceToCoordinate(drawing.stop);

    if (
      x1 == null ||
      x2 == null ||
      yEntry == null ||
      yTarget == null ||
      yStop == null
    ) {
      return null;
    }

    const left = Math.min(Number(x1), Number(x2));
    const rawRight = Math.max(Number(x1), Number(x2));
    const right = Math.max(rawRight, left + 96);
    const width = right - left;
    const entryY = Number(yEntry);
    const targetY = Number(yTarget);
    const stopY = Number(yStop);

    const riskPerUnit = Math.abs(drawing.entry - drawing.stop);
    const rewardPerUnit = Math.abs(drawing.target - drawing.entry);
    const riskReward =
      riskPerUnit > 0 ? rewardPerUnit / riskPerUnit : 0;
    const riskUsd = Math.max(0, positionRiskUsd);
    const quantity =
      riskPerUnit > 0 ? riskUsd / riskPerUnit : 0;
    const rewardUsd = quantity * rewardPerUnit;
    const targetPct =
      drawing.entry > 0
        ? (rewardPerUnit / drawing.entry) * 100
        : 0;
    const stopPct =
      drawing.entry > 0
        ? (riskPerUnit / drawing.entry) * 100
        : 0;

    return {
      left,
      right,
      width,
      entryY,
      targetY,
      stopY,
      targetTop: Math.min(entryY, targetY),
      targetHeight: Math.max(1, Math.abs(entryY - targetY)),
      stopTop: Math.min(entryY, stopY),
      stopHeight: Math.max(1, Math.abs(entryY - stopY)),
      riskReward,
      riskUsd,
      rewardUsd,
      quantity,
      targetPct,
      stopPct,
    };
  }

  const positionOverlay = positionGeometry();
  void positionOverlayTick;

  return (
    <div className={`relative ${fillHeight ? "min-h-0 flex-1" : "h-[520px]"} w-full`}>
      <div ref={host} className="h-full w-full" />

      {positionToolMode !== "off" && (
        <div className="pointer-events-auto absolute left-3 top-3 z-20 flex items-center gap-2 rounded-lg border border-white/[0.12] bg-[#111827]/95 px-2.5 py-2 text-[10px] text-slate-300 shadow-xl backdrop-blur">
          <span
            className={
              "rounded px-1.5 py-0.5 font-semibold uppercase " +
              (positionToolMode === "long"
                ? "bg-emerald-400/15 text-emerald-200"
                : "bg-rose-400/15 text-rose-200")
            }
          >
            {positionToolMode} position
          </span>
          <label className="flex items-center gap-1">
            <span className="text-slate-300">Risk $</span>
            <input
              type="number"
              min="0"
              step="10"
              value={positionRiskUsd}
              onChange={(event) =>
                setPositionRiskUsd(
                  Math.max(0, Number(event.target.value) || 0),
                )
              }
              className="w-20 rounded border border-white/[0.08] bg-black/30 px-1.5 py-1 text-right font-mono text-white outline-none focus:border-cyan-300/30"
            />
          </label>
          <span className="text-slate-300">
            {positionDrawing
              ? positionDrawing.locked
                ? "Drag handles to adjust"
                : "Click target to place"
              : "Click chart for entry"}
          </span>
        </div>
      )}

      {positionDrawing && positionOverlay && (
        <div className="pointer-events-none absolute inset-0 z-10 overflow-hidden">
          <div
            className="absolute border border-emerald-300/70 bg-emerald-500/20"
            style={{
              left: positionOverlay.left,
              top: positionOverlay.targetTop,
              width: positionOverlay.width,
              height: positionOverlay.targetHeight,
            }}
          >
            <div className="absolute left-1.5 top-1.5 rounded bg-emerald-950/90 px-2 py-1 font-mono text-[10px] leading-4 text-emerald-100 shadow">
              <div>
                Target: {price(positionDrawing.target)} ({positionOverlay.targetPct.toFixed(2)}%)
              </div>
              <div>
                Profit: +${positionOverlay.rewardUsd.toFixed(2)} · Qty {positionOverlay.quantity.toFixed(6)}
              </div>
            </div>
          </div>

          <div
            className="absolute border border-rose-300/70 bg-rose-500/20"
            style={{
              left: positionOverlay.left,
              top: positionOverlay.stopTop,
              width: positionOverlay.width,
              height: positionOverlay.stopHeight,
            }}
          >
            <div className="absolute bottom-1.5 left-1.5 rounded bg-rose-950/90 px-2 py-1 font-mono text-[10px] leading-4 text-rose-100 shadow">
              <div>
                Stop: {price(positionDrawing.stop)} (-{positionOverlay.stopPct.toFixed(2)}%)
              </div>
              <div>
                Risk: -${positionOverlay.riskUsd.toFixed(2)} · R:R {positionOverlay.riskReward.toFixed(2)}
              </div>
            </div>
          </div>

          <div
            className="absolute h-px bg-white/90"
            style={{
              left: positionOverlay.left,
              top: positionOverlay.entryY,
              width: positionOverlay.width,
            }}
          />

          <div
            className="absolute -translate-y-1/2 rounded border border-white/15 bg-[#111827]/95 px-2 py-1 font-mono text-[10px] text-white shadow"
            style={{
              left: positionOverlay.left + 6,
              top: positionOverlay.entryY,
            }}
          >
            Entry: {price(positionDrawing.entry)} · Risk ${positionOverlay.riskUsd.toFixed(2)}
          </div>

          {positionDrawing.locked && (() => {
            const boxTop = Math.min(positionOverlay.targetTop, positionOverlay.stopTop);
            const boxBottom = Math.max(
              positionOverlay.targetTop + positionOverlay.targetHeight,
              positionOverlay.stopTop + positionOverlay.stopHeight,
            );
            return (
              <div
                className="pointer-events-auto absolute cursor-grab active:cursor-grabbing"
                style={{
                  left: positionOverlay.left,
                  top: boxTop,
                  width: positionOverlay.width - 14,
                  height: boxBottom - boxTop,
                }}
                onPointerDown={startPositionMove}
              />
            );
          })()}

          {positionDrawing.locked && (<>
          <button
            type="button"
            aria-label="Move target"
            onPointerDown={(event) => startPositionDrag("target", event)}
            className="pointer-events-auto absolute h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-emerald-400 shadow"
            style={{
              left: positionOverlay.right,
              top: positionOverlay.targetY,
            }}
          />
          <button
            type="button"
            aria-label="Move entry"
            onPointerDown={(event) => startPositionDrag("entry", event)}
            className="pointer-events-auto absolute h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-slate-400 shadow"
            style={{
              left: positionOverlay.right,
              top: positionOverlay.entryY,
            }}
          />
          <button
            type="button"
            aria-label="Move stop"
            onPointerDown={(event) => startPositionDrag("stop", event)}
            className="pointer-events-auto absolute h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-rose-400 shadow"
            style={{
              left: positionOverlay.right,
              top: positionOverlay.stopY,
            }}
          />
          <button
            type="button"
            aria-label="Resize position duration"
            onPointerDown={(event) => startPositionDrag("end", event)}
            className="pointer-events-auto absolute top-1/2 h-8 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-white/40 bg-white/80 shadow"
            style={{
              left: positionOverlay.right,
              top:
                (Math.min(
                  positionOverlay.targetTop,
                  positionOverlay.stopTop,
                ) +
                  Math.max(
                    positionOverlay.targetTop +
                      positionOverlay.targetHeight,
                    positionOverlay.stopTop +
                      positionOverlay.stopHeight,
                  )) /
                2,
            }}
          />
          </>)}
        </div>
      )}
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
      <p className={`mt-1 break-words text-sm font-semibold ${valueClass}`}>{value}</p>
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
    function handleScroll() { setOpen(false); }
    document.addEventListener("click", handleClick);
    window.addEventListener("scroll", handleScroll, true);
    return () => {
      document.removeEventListener("click", handleClick);
      window.removeEventListener("scroll", handleScroll, true);
    };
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
        className="flex w-full items-center justify-between gap-1.5 rounded-lg border border-white/[0.07] bg-white/[0.04] px-2 py-0.5 text-[10px] text-slate-300 outline-none transition hover:border-white/[0.12] hover:text-white"
      >
        <span className="truncate">{selected?.label ?? value}</span>
        <svg viewBox="0 0 16 16" className={`h-2.5 w-2.5 shrink-0 opacity-50 transition-transform ${open ? "rotate-180" : ""}`} fill="none">
          <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
        </svg>
      </button>
      {open && pos && createPortal(
        <div
          style={{ position: "fixed", top: pos.top, left: pos.left, width: pos.width, zIndex: 9999 }}
          className="overflow-hidden rounded-lg border border-white/[0.12] bg-[#1e2d4a]/95 py-1 shadow-2xl backdrop-blur-sm"
        >
          {options.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => { onChange(opt.value); setOpen(false); }}
              className={`w-full truncate px-2.5 py-1.5 text-left text-[10px] transition hover:bg-white/[0.05] ${opt.value === value ? "text-cyan-200" : "text-slate-300"}`}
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
  const [symbol, setSymbol] = useState<(typeof SYMBOLS)[number] | "all">("BTC/USD");
  const chartSymbol = symbol === "all" ? SYMBOLS[0] : symbol;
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
  const [timelineFilter, setTimelineFilter] = useState<"all" | "buy" | "sell" | "hold">("all");
  const [timelineDecisions, setTimelineDecisions] = useState<Decision[]>([]);
  const [positionToolMode, setPositionToolMode] =
    useState<PositionToolMode>("off");

  async function apiFetch(path: string) {
    if (!apiUrl) throw new Error("Trading API URL is not configured");
    const token = await requireAccessToken(supabase);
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
      `/v1/agent-replay/trades?symbol=${encodeURIComponent(chartSymbol)}&limit=40`,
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
      `/v1/agent-replay/live?symbol=${encodeURIComponent(chartSymbol)}&interval_minutes=${timeframe}&minutes=${rangeMinutes}`,
    );
    const next = (await response.json()) as LiveReplay;
    setPayload(next);
  }

  async function loadTimeline() {
    const params = new URLSearchParams({
      action: timelineFilter,
      day_start: localDayStartIso(),
      limit: "200",
    });
    if (symbol !== "all") {
      params.set("symbol", symbol);
    }
    if (selectedAgentId !== "all") {
      params.set("agent_id", selectedAgentId);
    }
    const response = await apiFetch(
      `/v1/agent-replay/timeline?${params.toString()}`,
    );
    const data = (await response.json()) as { decisions?: Decision[] };
    setTimelineDecisions(data.decisions ?? []);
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

  useEffect(() => {
    if (mode !== "live") {
      setTimelineDecisions([]);
      return;
    }

    let cancelled = false;
    const run = async () => {
      try {
        await loadTimeline();
      } catch (reason) {
        if (!cancelled) {
          setError(
            reason instanceof Error
              ? reason.message
              : "Decision timeline unavailable",
          );
        }
      }
    };

    run();
    const timer = window.setInterval(run, 15000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [apiUrl, mode, symbol, selectedAgentId, timelineFilter]);

  const replayEpisode = payload?.mode === "replay" ? payload.episode : null;
  const replayPriceLines = payload?.mode === "replay" ? payload.price_lines : null;
  const rawLivePositions = payload?.mode === "live" ? payload.positions : [];
  const rawDecisions = payload?.decisions ?? [];

  const liveAgents = useMemo(() => {
    const agents = new Map<string, string>();

    for (const position of rawLivePositions) {
      agents.set(position.agent_id, position.agent_label);
    }

    for (const decision of [...rawDecisions, ...timelineDecisions]) {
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
  }, [rawDecisions, rawLivePositions, timelineDecisions]);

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

  const timelineRows =
    mode === "live" ? timelineDecisions : decisions;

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

    const visibleDecisions =
      mode === "live"
        ? [...chartPayload.decisions, ...timelineDecisions]
        : chartPayload.decisions;
    setActiveDecision((current) => {
      if (
        current &&
        visibleDecisions.some((decision) => decision.id === current.id)
      ) {
        return current;
      }
      return visibleDecisions.at(-1) ?? null;
    });
  }, [chartPayload, mode, timelineDecisions]);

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
        executionReferenceSide: null,
        executionReferencePrice: null,
        fee: null,
        slippage: null,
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
        executionReferenceSide: decision.execution_reference_side,
        executionReferencePrice: decision.execution_reference_price_usd,
        fee: decision.execution_fee_usd,
        slippage: decision.execution_slippage_cost_usd,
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
        executionReferenceSide: null,
        executionReferencePrice: null,
        fee: null,
        slippage: null,
        result: null,
      };
    }

    return null;
  }

  return (
    <>
    <section className="space-y-4">
      <div className="glass-panel overflow-hidden">
        <div className="flex flex-wrap items-center gap-x-1 gap-y-1 border-b border-white/[0.06] px-4 py-2 sm:px-5">
          <p className="mr-8 text-xs font-semibold text-white">{t.tradingChart.title}</p>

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
              className={
                "rounded-md px-2 py-0.5 text-[10px] font-medium transition " +
                (mode === item ? "bg-cyan-400/[0.12] text-cyan-100" : "text-slate-300 hover:text-white")
              }
            >
              {item === "live" ? (
                <span className="flex items-center gap-1">
                  <svg viewBox="0 0 16 16" className="h-3 w-3 shrink-0" fill="none">
                    <circle cx="8" cy="8" r="2.5" fill="currentColor"/>
                    <path d="M5 5a4.2 4.2 0 0 0 0 6M11 5a4.2 4.2 0 0 1 0 6" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round"/>
                  </svg>
                  {t.tradingChart.live}
                </span>
              ) : (
                <span className="flex items-center gap-1">
                  <svg viewBox="0 0 16 16" className="h-3 w-3 shrink-0" fill="none">
                    <path d="M3.5 8a4.5 4.5 0 1 0 1-2.8" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
                    <polyline points="1.5,3.5 4,6.5 6.5,4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
                  </svg>
                  {t.tradingChart.replay}
                </span>
              )}
            </button>
          ))}

          <span className="mx-1 flex self-center">
            <span className="h-3.5 w-px bg-slate-600/60" />
            <span className="h-3.5 w-px bg-white/[0.18]" />
          </span>

          <Select
            value={symbol}
            onChange={(v) => setSymbol(v as (typeof SYMBOLS)[number] | "all")}
            options={[{ value: "all", label: "Alla" }, ...SYMBOLS.map((s) => ({ value: s, label: s }))]}
            className="min-w-[100px]"
          />

          {mode === "live" && (
            <Select
              value={selectedAgentId}
              onChange={setSelectedAgentId}
              className="min-w-[180px]"
              options={[
                { value: "all", label: t.tradingChart.allAgents },
                ...liveAgents.map((a) => ({ value: a.id, label: a.label })),
              ]}
            />
          )}

          <span className="mx-1 flex self-center">
            <span className="h-3.5 w-px bg-slate-600/60" />
            <span className="h-3.5 w-px bg-white/[0.18]" />
          </span>

          {TIMEFRAMES.map((item) => {
            const disabled = mode === "live" && Math.ceil(rangeMinutes / item) > MAX_LIVE_CANDLES;
            return (
              <button
                key={item}
                type="button"
                disabled={disabled}
                onClick={() => setTimeframe(item)}
                className={
                  "rounded-md px-2 py-0.5 text-[10px] font-medium transition " +
                  (disabled
                    ? "cursor-not-allowed text-slate-700"
                    : timeframe === item
                      ? "bg-white/[0.10] text-white"
                      : "text-slate-300 hover:text-white")
                }
              >
                {item < 60 ? `${item}m` : "1h"}
              </button>
            );
          })}

          {mode === "live" && (<>
            <span className="mx-0.5 h-3.5 w-px self-center bg-white/[0.12]" />
            {RANGE_OPTIONS.map((item) => (
              <button
                key={item.minutes}
                type="button"
                onClick={() => {
                  const compatibleTimeframe = TIMEFRAMES.find((c) => Math.ceil(item.minutes / c) <= MAX_LIVE_CANDLES) ?? 60;
                  if (Math.ceil(item.minutes / timeframe) > MAX_LIVE_CANDLES) setTimeframe(compatibleTimeframe);
                  setRangeMinutes(item.minutes);
                }}
                className={
                  "rounded-md px-2 py-0.5 text-[10px] font-medium transition " +
                  (rangeMinutes === item.minutes ? "bg-cyan-400/[0.10] text-cyan-100" : "text-slate-300 hover:text-white")
                }
              >
                {item.label}
              </button>
            ))}
          </>)}

          <span className="mx-1 h-3.5 w-px self-center bg-white/[0.12]" />

          <button
            type="button"
            onClick={() => setPositionToolMode((c) => c === "long" ? "off" : "long")}
            className={
              "rounded-md px-2 py-0.5 text-[10px] font-semibold transition " +
              (positionToolMode === "long" ? "bg-emerald-400/[0.12] text-emerald-200" : "text-slate-300 hover:text-white")
            }
            title="Long Position"
          >
            LONG
          </button>
          <button
            type="button"
            onClick={() => setPositionToolMode((c) => c === "short" ? "off" : "short")}
            className={
              "rounded-md px-2 py-0.5 text-[10px] font-semibold transition " +
              (positionToolMode === "short" ? "bg-rose-400/[0.12] text-rose-200" : "text-slate-300 hover:text-white")
            }
            title="Short Position"
          >
            SHORT
          </button>

          <button
            type="button"
            onClick={() => { setFullscreen(true); setPositionToolMode("off"); }}
            className="ml-auto rounded-md p-1 text-slate-300 transition hover:bg-white/[0.06] hover:text-white"
            title="Fullskärm"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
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

        <div className={`grid h-[600px] ${sideOpen ? "lg:grid-cols-[minmax(0,1fr)_320px]" : "lg:grid-cols-[minmax(0,1fr)_32px]"}`}>
          <div className="relative flex min-w-0 flex-col border-b border-white/[0.06] lg:border-b-0 lg:border-r">
            {loading && !payload ? (
              <div className="flex flex-1 items-center justify-center text-sm text-slate-300">
                {t.tradingChart.loading}
              </div>
            ) : chartPayload?.candles.length ? (
              <>
                <AgentChart payload={chartPayload} activeDecision={activeDecision} positionToolMode={positionToolMode} fillHeight />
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
              <div className="flex flex-1 items-center justify-center text-sm text-slate-300">
                {t.tradingChart.noCandles}
              </div>
            )}
          </div>

          <aside className={`border-l border-white/[0.06] ${sideOpen ? "h-full overflow-y-auto p-4" : "flex items-start justify-center pt-3"}`}>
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
        <div className="mb-3 flex items-center justify-between gap-2">
          <div>
            <p className="text-[9px] font-semibold uppercase tracking-[0.15em] text-slate-300">
              {t.tradingChart.timeline}
            </p>
            <p className="mt-1 text-xs text-slate-300">
              {t.tradingChart.timelineHint}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <div className="flex gap-0.5">
              {(["all", "buy", "sell", "hold"] as const).map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setTimelineFilter(f)}
                  className={
                    "rounded-md px-2 py-0.5 text-[10px] font-medium uppercase transition " +
                    (timelineFilter === f
                      ? f === "buy"
                        ? "bg-emerald-400/[0.12] text-emerald-200"
                        : f === "sell"
                          ? "bg-rose-400/[0.12] text-rose-200"
                          : f === "hold"
                            ? "bg-amber-400/[0.12] text-amber-200"
                            : "bg-white/[0.10] text-white"
                      : "text-slate-300 hover:text-white")
                  }
                >
                  {f}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="max-h-64 overflow-y-auto rounded-xl border border-white/[0.05]">
          {timelineRows.length === 0 ? (
            <p className="p-4 text-xs text-slate-300">{t.tradingChart.noDecision}</p>
          ) : (
            timelineRows.slice().reverse().filter((d) => timelineFilter === "all" || d.action === timelineFilter).map((decision) => {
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
                    <span className="w-[82px] shrink-0 text-slate-300">
                      {localTime(decision.time)}
                    </span>
                    <span className={`min-w-[54px] font-semibold uppercase ${actionClass(decision.action)}`}>
                      {decision.action}
                    </span>
                    <span className="font-mono text-slate-300">
                      score {score(decision.strategy_score)}
                    </span>
                    <span className="text-slate-300">
                      {decision.regime ?? "—"}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-slate-300">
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

                      {consequence.executionReferenceSide && consequence.executionReferencePrice && (
                        <span className="text-slate-300">
                          · {t.tradingChart.executionReference}{" "}
                          {consequence.executionReferenceSide.toUpperCase()}{" "}
                          <span className="font-mono">{price(consequence.executionReferencePrice)}</span>
                        </span>
                      )}

                      {consequence.fee && (
                        <span className="text-slate-300">
                          · {t.tradingChart.executionFee}{" "}
                          <span className="font-mono">{price(consequence.fee)}</span>
                        </span>
                      )}

                      {consequence.slippage && (
                        <span className="text-slate-300">
                          · {t.tradingChart.executionSlippage}{" "}
                          <span className="font-mono">{price(consequence.slippage)}</span>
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
        <div className="flex flex-wrap items-center gap-x-1 gap-y-1 border-b border-white/[0.06] px-4 py-2">
          <p className="mr-8 text-xs font-semibold text-white">{t.tradingChart.title}</p>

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
              className={"rounded-md px-2 py-0.5 text-[10px] font-medium transition " + (mode === item ? "bg-cyan-400/[0.12] text-cyan-100" : "text-slate-300 hover:text-white")}
            >
              {item === "live" ? (
                <span className="flex items-center gap-1">
                  <svg viewBox="0 0 16 16" className="h-3 w-3 shrink-0" fill="none">
                    <circle cx="8" cy="8" r="2.5" fill="currentColor"/>
                    <path d="M5 5a4.2 4.2 0 0 0 0 6M11 5a4.2 4.2 0 0 1 0 6" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round"/>
                  </svg>
                  {t.tradingChart.live}
                </span>
              ) : (
                <span className="flex items-center gap-1">
                  <svg viewBox="0 0 16 16" className="h-3 w-3 shrink-0" fill="none">
                    <path d="M3.5 8a4.5 4.5 0 1 0 1-2.8" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
                    <polyline points="1.5,3.5 4,6.5 6.5,4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
                  </svg>
                  {t.tradingChart.replay}
                </span>
              )}
            </button>
          ))}

          <span className="mx-1 flex self-center">
            <span className="h-3.5 w-px bg-slate-600/60" />
            <span className="h-3.5 w-px bg-white/[0.18]" />
          </span>

          <Select
            value={symbol}
            onChange={(v) => setSymbol(v as (typeof SYMBOLS)[number] | "all")}
            options={[{ value: "all", label: "Alla" }, ...SYMBOLS.map((s) => ({ value: s, label: s }))]}
            className="min-w-[100px]"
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

          <span className="mx-1 flex self-center">
            <span className="h-3.5 w-px bg-slate-600/60" />
            <span className="h-3.5 w-px bg-white/[0.18]" />
          </span>

          {TIMEFRAMES.map((item) => {
            const disabled = mode === "live" && Math.ceil(rangeMinutes / item) > MAX_LIVE_CANDLES;
            return (
              <button
                key={item}
                type="button"
                disabled={disabled}
                onClick={() => setTimeframe(item)}
                className={"rounded-md px-2 py-0.5 text-[10px] font-medium transition " + (timeframe === item ? "bg-white/[0.10] text-white" : disabled ? "cursor-not-allowed text-slate-600" : "text-slate-300 hover:text-white")}
              >
                {item < 60 ? `${item}m` : "1h"}
              </button>
            );
          })}

          {mode === "live" && (<>
            <span className="mx-0.5 h-3.5 w-px self-center bg-white/[0.12]" />
            {RANGE_OPTIONS.map((item) => (
              <button
                key={item.minutes}
                type="button"
                onClick={() => {
                  const compatibleTimeframe = TIMEFRAMES.find((c) => Math.ceil(item.minutes / c) <= MAX_LIVE_CANDLES) ?? 60;
                  if (Math.ceil(item.minutes / timeframe) > MAX_LIVE_CANDLES) setTimeframe(compatibleTimeframe);
                  setRangeMinutes(item.minutes);
                }}
                className={"rounded-md px-2 py-0.5 text-[10px] font-medium transition " + (rangeMinutes === item.minutes ? "bg-cyan-400/[0.10] text-cyan-100" : "text-slate-300 hover:text-white")}
              >
                {item.label}
              </button>
            ))}
          </>)}

          {activeDecision && (<>
            <span className="mx-1 h-3.5 w-px self-center bg-white/[0.12]" />
            <span className="rounded-full border border-cyan-300/20 bg-cyan-300/[0.08] px-2 py-0.5 text-[10px] text-cyan-200">
              {activeDecision.lineage ?? activeDecision.agent_id.slice(0, 8)}
              {activeDecision.generation != null && ` · G${activeDecision.generation}`}
            </span>
          </>)}

          <span className="mx-1 h-3.5 w-px self-center bg-white/[0.12]" />

          <button
            type="button"
            onClick={() => setPositionToolMode((c) => c === "long" ? "off" : "long")}
            className={"rounded-md px-2 py-0.5 text-[10px] font-semibold transition " + (positionToolMode === "long" ? "bg-emerald-400/[0.12] text-emerald-200" : "text-slate-300 hover:text-white")}
            title="Long Position"
          >
            LONG
          </button>
          <button
            type="button"
            onClick={() => setPositionToolMode((c) => c === "short" ? "off" : "short")}
            className={"rounded-md px-2 py-0.5 text-[10px] font-semibold transition " + (positionToolMode === "short" ? "bg-rose-400/[0.12] text-rose-200" : "text-slate-300 hover:text-white")}
            title="Short Position"
          >
            SHORT
          </button>

          <button
            type="button"
            onClick={() => { setFullscreen(false); setPositionToolMode("off"); }}
            className="ml-auto rounded-md p-1 text-slate-300 transition hover:bg-white/[0.06] hover:text-white"
            title="Stäng fullskärm"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M6 2v4H2M14 6h-4V2M10 14v-4h4M2 10h4v4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
        </div>
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden border-r border-white/[0.06]">
            {chartPayload?.candles.length ? (
              <AgentChart payload={chartPayload} activeDecision={activeDecision} fillHeight positionToolMode={positionToolMode} />
            ) : (
              <div className="flex h-full items-center justify-center text-sm text-slate-300">
                {loading ? t.tradingChart.loading : t.tradingChart.noCandles}
              </div>
            )}
          </div>
          <div className="flex w-[380px] shrink-0 flex-col overflow-hidden bg-white/[0.04] text-white">
            <div className="border-b border-white/[0.08] bg-white/[0.03] px-4 py-3">
              <div className="flex items-center justify-between gap-2">
                <p className="text-[9px] font-semibold uppercase tracking-[0.15em] text-slate-300">
                  {t.tradingChart.timeline}
                </p>
                <div className="flex gap-0.5">
                  {(["all", "buy", "sell", "hold"] as const).map((f) => (
                    <button
                      key={f}
                      type="button"
                      onClick={() => setTimelineFilter(f)}
                      className={
                        "rounded-md px-2 py-0.5 text-[10px] font-medium uppercase transition " +
                        (timelineFilter === f
                          ? f === "buy"
                            ? "bg-emerald-400/[0.12] text-emerald-200"
                            : f === "sell"
                              ? "bg-rose-400/[0.12] text-rose-200"
                              : f === "hold"
                                ? "bg-amber-400/[0.12] text-amber-200"
                                : "bg-white/[0.10] text-white"
                          : "text-slate-300 hover:text-white")
                      }
                    >
                      {f}
                    </button>
                  ))}
                </div>
              </div>
            </div>
            <div className="flex-1 overflow-y-auto">
              {timelineRows.length === 0 ? (
                <p className="p-4 text-xs text-slate-300">{t.tradingChart.noDecision}</p>
              ) : (
                timelineRows
                  .slice()
                  .reverse()
                  .filter((d) => timelineFilter === "all" || d.action === timelineFilter)
                  .map((decision) => {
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
                        <span className="w-[82px] shrink-0 text-slate-300">
                          {localTime(decision.time)}
                        </span>
                        <span className={`min-w-[54px] font-semibold uppercase ${actionClass(decision.action)}`}>
                          {decision.action}
                        </span>
                        <span className="font-mono text-slate-300">
                          score {score(decision.strategy_score)}
                        </span>
                        <span className="text-slate-300">
                          {decision.regime ?? "—"}
                        </span>
                      </div>
                      {decision.rationale && (
                        <div className="mt-1.5 pl-[94px] text-[11px] leading-snug text-slate-300">
                          {decision.rationale}
                        </div>
                      )}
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
                          {consequence.executionReferenceSide && consequence.executionReferencePrice && (
                            <span className="text-slate-300">
                              · {t.tradingChart.executionReference} {consequence.executionReferenceSide.toUpperCase()}{" "}
                              <span className="font-mono">{price(consequence.executionReferencePrice)}</span>
                            </span>
                          )}
                          {consequence.fee && (
                            <span className="text-slate-300">
                              · {t.tradingChart.executionFee} <span className="font-mono">{price(consequence.fee)}</span>
                            </span>
                          )}
                          {consequence.slippage && (
                            <span className="text-slate-300">
                              · {t.tradingChart.executionSlippage} <span className="font-mono">{price(consequence.slippage)}</span>
                            </span>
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
