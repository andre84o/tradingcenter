"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type {
  IChartApi,
  ISeriesApi,
  SeriesMarker,
  UTCTimestamp,
} from "lightweight-charts";

import { apiGet, Chip, CollapsibleHeader, Tile, TileTitle, useLoad } from "./sage-live-tiles";
import { fill as fillText, useDateLocale } from "@/app/i18n/labels";
import { useT } from "@/app/i18n/useT";
import { CollapseChevron, usePersistentOpen } from "./use-persistent-open";

type Candle = {
  time: string;
  open: string;
  high: string;
  low: string;
  close: string;
};
type Execution = {
  id: string;
  agent_label: string;
  side: string;
  time: string | null;
  price_usd: string | null;
  quantity: string | null;
  exchange_fee_usd: string | null;
  realized_pnl_usd: string | null;
};
type IndicatorPoint = { time: string; value: number };
type LiveExecutionChart = {
  symbol: string;
  interval_minutes: number;
  generated_at: string;
  candles: Candle[];
  executions: Execution[];
  // Quant's own indicator code (app.services.quant.chart_indicator_series).
  indicators?: { version: string; series: Record<string, IndicatorPoint[]> };
};

type Point = { time: UTCTimestamp; value: number };
type IndicatorKey = "ema_20" | "ema_50" | "sma_200" | "adx_14";
// The strategies' indicators (EMA and SMA trend filters, ADX trend strength); RSI has
// its own pane and ATR (the stop and trail distance) is shown as a value.
const OVERLAYS: { key: IndicatorKey; label: string; color: string }[] = [
  { key: "ema_20", label: "EMA 20", color: "#f59e0b" },
  { key: "ema_50", label: "EMA 50", color: "#0ea5e9" },
  { key: "sma_200", label: "SMA 200", color: "#7c3aed" },
  { key: "adx_14", label: "ADX 14", color: "#475569" },
];
type IndicatorLines = Record<IndicatorKey | "rsi_14" | "atr_14", Point[]>;
type Hover = {
  time: number; open: number; high: number; low: number; close: number;
  values: Partial<Record<keyof IndicatorLines, number>>;
};

type Bar = {
  time: UTCTimestamp;
  open: number;
  high: number;
  low: number;
  close: number;
};
type Fill = Execution & { timestamp: number; price: number; quantityNumber: number; side: "buy" | "sell" };

const TIMEFRAMES = [
  { label: "5m", value: 5 },
  { label: "15m", value: 15 },
  { label: "1h", value: 60 },
  { label: "4h", value: 240 },
] as const;
const RANGES = [
  { label: "24h", minutes: 1440 },
  { label: "3d", minutes: 4320 },
  { label: "7d", minutes: 10080 },
] as const;

const number = (raw: string | null | undefined): number | null => {
  if (raw == null) return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
};

const money = (n: number) =>
  n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const moneyOrDash = (n: number | undefined) => (n === undefined ? "—" : money(n));
const fixed = (n: number | undefined, digits: number) => (n === undefined ? "—" : n.toFixed(digits));

function indicatorPoints(points: IndicatorPoint[] | undefined, cutoff: number): Point[] {
  const output: Point[] = [];
  for (const point of points ?? []) {
    const timestamp = Date.parse(point.time);
    if (!Number.isFinite(timestamp) || !Number.isFinite(point.value) || timestamp < cutoff) continue;
    output.push({ time: Math.floor(timestamp / 1000) as UTCTimestamp, value: point.value });
  }
  return output.sort((a, b) => Number(a.time) - Number(b.time));
}

const dateTime = (timestamp: number, locale: string = "en-GB") =>
  new Date(timestamp).toLocaleString(locale, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  }) + " UTC";

// Wilder RSI 14: warmup candles are fetched but never displayed.
function rsi14(bars: Bar[]): { time: UTCTimestamp; value: number }[] {
  const period = 14;
  if (bars.length <= period) return [];
  let gains = 0;
  let losses = 0;
  for (let i = 1; i <= period; i++) {
    const diff = bars[i].close - bars[i - 1].close;
    gains += Math.max(0, diff);
    losses += Math.max(0, -diff);
  }
  let avgGain = gains / period;
  let avgLoss = losses / period;
  const value = () =>
    avgLoss === 0 ? (avgGain === 0 ? 50 : 100) : 100 - 100 / (1 + avgGain / avgLoss);
  const output = [{ time: bars[period].time, value: value() }];
  for (let i = period + 1; i < bars.length; i++) {
    const diff = bars[i].close - bars[i - 1].close;
    avgGain = (avgGain * (period - 1) + Math.max(0, diff)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(0, -diff)) / period;
    output.push({ time: bars[i].time, value: value() });
  }
  return output;
}

function ExecutionChart({
  bars, lines, fills, intervalMinutes, context,
}: {
  bars: Bar[];
  lines: IndicatorLines;
  fills: Fill[];
  intervalMinutes: number;
  context: string;
}) {
  const mountRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candlesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const rsiRef = useRef<ISeriesApi<"Line"> | null>(null);
  const overlayRefs = useRef<Partial<Record<IndicatorKey, ISeriesApi<"Line">>>>({});
  const atrRef = useRef<Map<number, number>>(new Map());
  const [shown, setShown] = useState<Record<IndicatorKey, boolean>>({
    ema_20: true, ema_50: true, sma_200: true, adx_14: true,
  });
  const markersRef = useRef<{ setMarkers: (m: SeriesMarker<UTCTimestamp>[]) => void } | null>(null);
  const previousContext = useRef<string | null>(null);
  const [ready, setReady] = useState(false);
  const t = useT().portfolio.chart;
  const dateLocale = useDateLocale();
  const [hover, setHover] = useState<Hover | null>(null);

  useEffect(() => {
    let cancelled = false;
    let resize: ResizeObserver | undefined;
    (async () => {
      const lib = await import("lightweight-charts");
      if (cancelled || !mountRef.current) return;
      const chart = lib.createChart(mountRef.current, {
        width: mountRef.current.clientWidth || 320,
        height: 560,
        layout: { background: { type: lib.ColorType.Solid, color: "#ffffff" }, textColor: "#64748b", fontSize: 12 },
        grid: { vertLines: { color: "#f1f5f9" }, horzLines: { color: "#f1f5f9" } },
        crosshair: { mode: lib.CrosshairMode.Normal },
        rightPriceScale: { borderColor: "#e2e8f0" },
        timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#e2e8f0" },
        handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
        handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true },
      });
      const price = chart.addSeries(lib.CandlestickSeries, {
        upColor: "#18885a", downColor: "#cd4954",
        borderUpColor: "#18885a", borderDownColor: "#cd4954",
        wickUpColor: "#18885a", wickDownColor: "#cd4954",
        priceLineVisible: false,
      });
      const indicator = chart.addSeries(lib.LineSeries, {
        color: "#6366f1", lineWidth: 2, priceLineVisible: false,
        lastValueVisible: true,
      }, 1);
      indicator.createPriceLine({ price: 70, color: "#cd4954", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "70" });
      indicator.createPriceLine({ price: 30, color: "#18885a", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "30" });
      for (const overlay of OVERLAYS) {
        overlayRefs.current[overlay.key] = chart.addSeries(lib.LineSeries, {
          color: overlay.color,
          lineWidth: overlay.key === "adx_14" ? 2 : 1,
          priceLineVisible: false,
          lastValueVisible: overlay.key === "adx_14",
          crosshairMarkerVisible: false,
        }, overlay.key === "adx_14" ? 2 : 0);
      }
      // Price : RSI : ADX.
      chart.panes()[0].setStretchFactor(0.6);
      chart.panes()[1].setStretchFactor(0.2);
      chart.panes()[2]?.setStretchFactor(0.2);
      const markerPlugin = lib.createSeriesMarkers(price, []);
      chart.subscribeCrosshairMove((param) => {
        const candle = param.seriesData.get(price);
        if (typeof param.time === "number" && candle && "open" in candle && "high" in candle && "low" in candle && "close" in candle) {
          const values: Hover["values"] = {};
          const rsiPoint = param.seriesData.get(indicator);
          if (rsiPoint && "value" in rsiPoint) values.rsi_14 = rsiPoint.value;
          for (const overlay of OVERLAYS) {
            const series = overlayRefs.current[overlay.key];
            const point = series ? param.seriesData.get(series) : undefined;
            if (point && "value" in point && typeof point.value === "number") values[overlay.key] = point.value;
          }
          const atr = atrRef.current.get(param.time);
          if (atr !== undefined) values.atr_14 = atr;
          setHover({
            time: param.time * 1000,
            open: candle.open, high: candle.high, low: candle.low, close: candle.close,
            values,
          });
        } else {
          setHover(null);
        }
      });
      chartRef.current = chart;
      candlesRef.current = price;
      rsiRef.current = indicator;
      markersRef.current = { setMarkers: (markers) => markerPlugin.setMarkers(markers) };
      resize = new ResizeObserver(() => {
        if (mountRef.current) chart.applyOptions({ width: Math.max(300, mountRef.current.clientWidth) });
      });
      resize.observe(mountRef.current);
      setReady(true);
    })();
    return () => {
      cancelled = true;
      resize?.disconnect();
      chartRef.current?.remove();
      chartRef.current = null;
      candlesRef.current = null;
      rsiRef.current = null;
      overlayRefs.current = {};
      markersRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!ready) return;
    for (const overlay of OVERLAYS) {
      overlayRefs.current[overlay.key]?.applyOptions({ visible: shown[overlay.key] });
    }
  }, [ready, shown]);

  useEffect(() => {
    if (!ready || !chartRef.current || !candlesRef.current || !rsiRef.current) return;
    candlesRef.current.setData(bars);
    rsiRef.current.setData(lines.rsi_14);
    for (const overlay of OVERLAYS) overlayRefs.current[overlay.key]?.setData(lines[overlay.key]);
    atrRef.current = new Map(lines.atr_14.map((p) => [Number(p.time), p.value]));
    const candleTimes = new Set(bars.map((c) => Number(c.time)));
    const grouped = new Map<string, { time: UTCTimestamp; side: "buy" | "sell"; count: number }>();
    for (const fill of fills) {
      const bucket = Math.floor(fill.timestamp / (intervalMinutes * 60)) * intervalMinutes * 60;
      if (!candleTimes.has(bucket)) continue;
      const key = `${bucket}:${fill.side}`;
      const previous = grouped.get(key);
      grouped.set(key, { time: bucket as UTCTimestamp, side: fill.side, count: (previous?.count || 0) + 1 });
    }
    const markers: SeriesMarker<UTCTimestamp>[] = [...grouped.values()]
      .sort((a, b) => Number(a.time) - Number(b.time) || a.side.localeCompare(b.side))
      .map((m) => ({
        time: m.time,
        position: m.side === "buy" ? "belowBar" : "aboveBar",
        shape: m.side === "buy" ? "arrowUp" : "arrowDown",
        color: m.side === "buy" ? "#18885a" : "#cd4954",
        text: `${m.side.toUpperCase()}${m.count > 1 ? ` ×${m.count}` : ""}`,
      }));
    markersRef.current?.setMarkers(markers);
    if (context !== previousContext.current) {
      // Start with readable recent candles; older history is available by panning.
      if (bars.length > 130) {
        chartRef.current.timeScale().setVisibleLogicalRange({
          from: bars.length - 120,
          to: bars.length + 5,
        });
      } else {
        chartRef.current.timeScale().fitContent();
      }
      previousContext.current = context;
    }
  }, [ready, bars, lines, fills, intervalMinutes, context]);

  return (
    <div>
      <div className="mb-2 min-h-5 text-xs tabular-nums text-slate-500" aria-live="off">
        {hover ? (
          <span>
            {dateTime(hover.time, dateLocale)} · O {money(hover.open)} · H {money(hover.high)} · L {money(hover.low)} · C {money(hover.close)}
            {" · "}RSI {fixed(hover.values.rsi_14, 1)}
            {" · "}EMA 20 {moneyOrDash(hover.values.ema_20)} · EMA 50 {moneyOrDash(hover.values.ema_50)} · SMA 200 {moneyOrDash(hover.values.sma_200)}
            {" · "}ADX {fixed(hover.values.adx_14, 1)} · ATR {moneyOrDash(hover.values.atr_14)}
          </span>
        ) : <span>{t.hoverHelp}</span>}
      </div>
      <div ref={mountRef} className="w-full" aria-label={t.ariaChart} role="img" />
      <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-slate-500">
        <span><span className="font-semibold text-emerald-700">▲</span> {t.legendBuy}</span>
        <span><span className="font-semibold text-rose-600">▼</span> {t.legendSell}</span>
        <span><span className="font-semibold text-indigo-600">━</span> RSI (14) · 30 / 70</span>
        <span className="flex flex-wrap gap-1" aria-label={t.ariaIndicators}>
          {OVERLAYS.map((overlay) => (
            <button key={overlay.key} type="button" aria-pressed={shown[overlay.key]}
              onClick={() => setShown((current) => ({ ...current, [overlay.key]: !current[overlay.key] }))}
              className="rounded-md px-2 py-0.5 font-semibold"
              style={{
                background: shown[overlay.key] ? "#f1f5f9" : "transparent",
                color: shown[overlay.key] ? overlay.color : "#94a3b8",
                textDecoration: shown[overlay.key] ? "none" : "line-through",
              }}>
              ━ {overlay.label}
            </button>
          ))}
        </span>
        <span>{t.legendTimes}</span>
      </div>
    </div>
  );
}

/**
 * Mounts the chart tile (and so starts its candle/fill polling) only once the
 * reader has scrolled near it. Until then lightweight placeholders keep the
 * sg-actions / sg-latest anchors so the section nav can still jump here.
 * Flex column, not grid: the tiles' col-span classes must not add columns.
 */
export function DeferredExecutedTradesChartTile(props: Parameters<typeof ExecutedTradesChartTile>[0]) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const t = useT().portfolio.chart;

  useEffect(() => {
    const el = ref.current;
    if (visible || !el) return;
    if (typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) setVisible(true);
      },
      { rootMargin: "0px 0px 300px 0px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [visible]);

  return (
    <div ref={ref} className="flex flex-col gap-4 md:col-span-6 xl:col-span-12 xl:gap-5">
      {visible ? (
        <ExecutedTradesChartTile {...props} />
      ) : (
        <>
          <Tile id="sg-actions" maxH={props.maxH}>
            <TileTitle>{t.title}</TileTitle>
            <p className="mt-1 text-xs text-slate-500">{t.subtitle}</p>
            <p className="mt-6 text-sm text-slate-600">{t.loading}</p>
          </Tile>
          <Tile id="sg-latest">
            <TileTitle>{t.latestTitle}</TileTitle>
          </Tile>
        </>
      )}
    </div>
  );
}

export function ExecutedTradesChartTile({
  apiUrl, symbols, maxH, latestMaxH,
}: {
  apiUrl: string;
  symbols: string[];
  maxH?: number;
  latestMaxH?: number;
}) {
  const [symbol, setSymbol] = useState(symbols.includes("BTC/USD") ? "BTC/USD" : symbols[0] ?? "BTC/USD");
  const [latestOpen, toggleLatest] = usePersistentOpen("latest-trades-open");
  const [chartOpen, toggleChart] = usePersistentOpen("market-chart-open");
  const [interval, setInterval] = useState(15);
  const [rangeMinutes, setRangeMinutes] = useState(4320);
  const t = useT().portfolio.chart;
  const dateLocale = useDateLocale();

  // Extra historical bars keep the browser RSI fallback accurate at the window
  // start; the server adds its own warm-up for the strategy indicators.
  const fetchMinutes = rangeMinutes + 20 * interval;
  const state = useLoad<LiveExecutionChart>(
    [apiUrl, symbol, interval, fetchMinutes],
    async (getToken, force) =>
      apiGet<LiveExecutionChart>(
        apiUrl,
        `/v1/agent-replay/live?symbol=${encodeURIComponent(symbol)}&interval_minutes=${interval}&minutes=${fetchMinutes}&executions_only=true&indicators=true`,
        await getToken(),
        force,
      ),
    60_000,
  );

  const activeData = state.data?.symbol === symbol && state.data?.interval_minutes === interval ? state.data : null;
  const model = useMemo(() => {
    const generatedAt = Date.parse(activeData?.generated_at ?? "");
    const cutoff = (Number.isFinite(generatedAt) ? generatedAt : Date.now()) - rangeMinutes * 60_000;
    const raw = new Map<number, Bar>();
    for (const candle of activeData?.candles ?? []) {
      const timestamp = Date.parse(candle.time);
      const values = [candle.open, candle.high, candle.low, candle.close].map(Number);
      if (!Number.isFinite(timestamp) || values.some((v) => !Number.isFinite(v) || v <= 0)) continue;
      const [open, high, low, close] = values;
      if (high < Math.max(open, close) || low > Math.min(open, close) || high < low) continue;
      raw.set(Math.floor(timestamp / 1000), { time: (timestamp / 1000) as UTCTimestamp, open, high, low, close });
    }
    const allBars = [...raw.values()].sort((a, b) => Number(a.time) - Number(b.time));
    const bars = allBars.filter((b) => Number(b.time) * 1000 >= cutoff);
    const server = activeData?.indicators?.series;
    // RSI from Quant when the server sends it; the browser's Wilder RSI only
    // as a fallback for an API without indicators.
    const lines: IndicatorLines = {
      rsi_14: server ? indicatorPoints(server.rsi_14, cutoff)
        : rsi14(allBars).filter((p) => Number(p.time) * 1000 >= cutoff),
      ema_20: indicatorPoints(server?.ema_20, cutoff),
      ema_50: indicatorPoints(server?.ema_50, cutoff),
      sma_200: indicatorPoints(server?.sma_200, cutoff),
      adx_14: indicatorPoints(server?.adx_14, cutoff),
      atr_14: indicatorPoints(server?.atr_14, cutoff),
    };
    const fills: Fill[] = [];
    const seen = new Set<string>();
    for (const execution of activeData?.executions ?? []) {
      const timestamp = Date.parse(execution.time ?? "");
      const price = number(execution.price_usd);
      const quantity = number(execution.quantity);
      if (seen.has(execution.id) || (execution.side !== "buy" && execution.side !== "sell") ||
          !Number.isFinite(timestamp) || timestamp < cutoff || price === null || price <= 0 ||
          quantity === null || quantity <= 0) continue;
      seen.add(execution.id);
      fills.push({ ...execution, timestamp: Math.floor(timestamp / 1000), price, quantityNumber: quantity, side: execution.side });
    }
    fills.sort((a, b) => a.timestamp - b.timestamp || a.id.localeCompare(b.id));
    return { bars, lines, fills, serverIndicators: Boolean(server) };
  }, [activeData, rangeMinutes]);

  const latest = model.bars.at(-1);
  const latestRsi = model.lines.rsi_14.at(-1);
  const latestAdx = model.lines.adx_14.at(-1);
  const latestAtr = model.lines.atr_14.at(-1);
  const counts = {
    buy: model.fills.filter((f) => f.side === "buy").length,
    sell: model.fills.filter((f) => f.side === "sell").length,
  };
  const controls = (items: { label: string; value: number }[], selected: number, onSelect: (n: number) => void) =>
    items.map((item) => (
      <button key={item.value} type="button" onClick={() => onSelect(item.value)}
        aria-pressed={item.value === selected}
        className="rounded-md px-2.5 py-1.5 text-xs font-semibold transition-colors"
        style={{ background: selected === item.value ? "#216c50" : "#f1f5f9", color: selected === item.value ? "#fff" : "#475569" }}>
        {item.label}
      </button>
    ));

  return (
    <>
      <Tile id="sg-actions" className="md:col-span-6 xl:col-span-12" maxH={chartOpen ? maxH : undefined}>
        <CollapsibleHeader
          open={chartOpen}
          onToggle={toggleChart}
          title={t.title}
          className="flex-wrap"
          right={
            chartOpen && (
              <span className="flex flex-wrap items-center gap-1" onClick={(event) => event.stopPropagation()}>
                {symbols.map((sym) => (
                  <button key={sym} type="button" onClick={() => setSymbol(sym)}
                    aria-pressed={symbol === sym}
                    className="rounded-md px-2.5 py-1.5 text-xs font-semibold"
                    style={{ background: symbol === sym ? "#216c50" : "#f1f5f9", color: symbol === sym ? "#fff" : "#475569" }}>
                    {sym}
                  </button>
                ))}
              </span>
            )
          }
        />
        {chartOpen && (
        <>
        <p className="mb-3 mt-1 text-xs text-slate-500">{t.subtitle}</p>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1" aria-label={t.ariaTimeframe}>
            {controls(TIMEFRAMES.map((t) => ({ label: t.label, value: t.value })), interval, setInterval)}
          </div>
          <div className="flex flex-wrap gap-1" aria-label={t.ariaHistory}>
            {controls(RANGES.map((r) => ({ label: r.label, value: r.minutes })), rangeMinutes, setRangeMinutes)}
          </div>
        </div>
        <div className="mb-4 flex flex-wrap gap-2">
          <Chip>{fillText(t.close, { value: latest ? money(latest.close) : "—" })}</Chip>
          <Chip>RSI 14: {latestRsi ? latestRsi.value.toFixed(1) : "—"}</Chip>
          <Chip>ADX 14: {latestAdx ? latestAdx.value.toFixed(1) : "—"}</Chip>
          <Chip>ATR 14: {latestAtr ? money(latestAtr.value) : "—"}</Chip>
          <Chip tone="pos">{fillText(t.buys, { n: counts.buy })}</Chip>
          <Chip tone="neg">{fillText(t.sells, { n: counts.sell })}</Chip>
        </div>
        {state.error && <p className="mb-2 text-sm text-rose-600">{fillText(t.dataUnavailable, { error: state.error })}</p>}
        {activeData && !model.serverIndicators && <p className="mb-2 text-xs text-slate-500">{t.indicatorsUnavailable}</p>}
        {!activeData && !state.error ? (
          <p className="py-12 text-sm text-slate-500">{t.loading}</p>
        ) : model.bars.length ? (
          <ExecutionChart bars={model.bars} lines={model.lines} fills={model.fills}
            intervalMinutes={interval} context={`${symbol}:${interval}:${rangeMinutes}`} />
        ) : (
          <p className="py-12 text-sm text-slate-500">{t.noCandles}</p>
        )}
        </>
        )}
      </Tile>
      <Tile id="sg-latest" className="md:col-span-6 xl:col-span-12" maxH={latestOpen ? latestMaxH : undefined}>
        {/* Clicking the header opens or closes the tile, like the Strategy Advisor. */}
        <div
          className={`flex cursor-pointer flex-wrap items-center gap-2 ${latestOpen ? "mb-3" : ""}`}
          onClick={toggleLatest}
        >
          <span
            role="button"
            tabIndex={0}
            aria-expanded={latestOpen}
            aria-controls="sg-latest-body"
            aria-label={latestOpen ? t.latestCollapse : t.latestExpand}
            title={latestOpen ? t.latestCollapse : t.latestExpand}
            className="inline-flex items-center gap-1.5 rounded-md focus-visible:outline focus-visible:outline-2"
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                toggleLatest();
              }
            }}
          >
            <TileTitle>{t.latestTitle}</TileTitle>
            <CollapseChevron open={latestOpen} />
          </span>
          <Chip>{symbol}</Chip>
          <Chip>{fillText(model.fills.length === 1 ? t.fillsOne : t.fillsMany, { n: model.fills.length })}</Chip>
        </div>
        {!latestOpen ? null : model.fills.length === 0 ? (
          <p className="text-sm text-slate-500">{t.noFills}</p>
        ) : (
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
            {model.fills.slice(-12).reverse().map((fill) => (
              <div key={fill.id} className="rounded-xl border border-slate-100 bg-slate-50 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold" style={{ color: fill.side === "buy" ? "#18885a" : "#cd4954" }}>
                    {fill.side === "buy" ? "▲ BUY" : "▼ SELL"}
                  </span>
                  <span className="text-xs tabular-nums text-slate-500">{dateTime(fill.timestamp * 1000, dateLocale)}</span>
                </div>
                <p className="mt-1 text-sm font-medium tabular-nums text-slate-800">
                  {money(fill.price)} USD <span className="text-xs font-normal text-slate-500">· {fillText(t.qty, { n: fill.quantityNumber })}</span>
                </p>
                <p className="mt-1 truncate text-xs text-slate-500">{fill.agent_label}</p>
                {fill.side === "sell" && fill.realized_pnl_usd !== null && (
                  <p className="mt-1 text-xs tabular-nums text-slate-600">
                    {fillText(t.realizedPnl, { value: money(Number(fill.realized_pnl_usd)) })}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}
      </Tile>
    </>
  );
}
