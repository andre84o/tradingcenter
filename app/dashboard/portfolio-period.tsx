"use client";

import { useCallback, useMemo, useState } from "react";
import { CalendarIcon } from "lucide-react";
import type { DateRange } from "react-day-picker";
import { Calendar } from "@/components/ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { enUS, sv } from "react-day-picker/locale";
import { useLang } from "@/app/i18n/context";
import { fill, useDateLocale } from "@/app/i18n/labels";
import { useT } from "@/app/i18n/useT";
import { SAGE, pct, signUsd, toneColor, usd } from "./sage-ui";
import { Bar, Label, apiGet, useLoad } from "./sage-live-tiles";

/* ----------------------------------------------------------------------------
 * Period model. Dates are YYYY-MM-DD in UTC because the backend measures
 * colony equity against UTC start-of-day baselines.
 * ------------------------------------------------------------------------- */

export type PeriodKind = "day" | "week" | "month" | "custom";
export type Period = { kind: PeriodKind; start: string; end: string };

const PRESETS: { kind: Exclude<PeriodKind, "custom"> }[] = [{ kind: "day" }, { kind: "week" }, { kind: "month" }];

const isoUtc = (d: Date) => d.toISOString().slice(0, 10);
const isoLocal = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** Preset boundaries on the UTC calendar: today, Monday of this week, 1st of this month. */
export function presetPeriod(kind: Exclude<PeriodKind, "custom">, now = new Date()): Period {
  const today = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  const end = isoUtc(today);
  if (kind === "day") return { kind, start: end, end };
  if (kind === "week") {
    const dow = (today.getUTCDay() + 6) % 7; // Monday = 0
    const monday = new Date(today);
    monday.setUTCDate(today.getUTCDate() - dow);
    return { kind, start: isoUtc(monday), end };
  }
  return { kind, start: isoUtc(new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), 1))), end };
}

const fmtDay = (iso: string, locale: string = "en-GB") => {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString(locale, { day: "numeric", month: "short", timeZone: "UTC" });
};

/** Short human range: "19 Oct", "13–19 Oct", "28 Sep – 4 Oct". */
export function periodRangeLabel(p: Period, locale: string = "en-GB"): string {
  if (p.start === p.end) return fmtDay(p.start, locale);
  const a = fmtDay(p.start, locale);
  const b = fmtDay(p.end, locale);
  const sameMonth = p.start.slice(0, 7) === p.end.slice(0, 7);
  return sameMonth ? `${a.split(" ")[0]}–${b}` : `${a} – ${b}`;
}

export function usePortfolioPeriod() {
  const [period, setPeriod] = useState<Period>(() => presetPeriod("day"));
  const setPreset = useCallback((kind: Exclude<PeriodKind, "custom">) => setPeriod(presetPeriod(kind)), []);
  const setCustom = useCallback((start: string, end: string) => {
    const [a, b] = start <= end ? [start, end] : [end, start];
    setPeriod({ kind: "custom", start: a, end: b });
  }, []);
  return { period, setPreset, setCustom };
}

/* ----------------------------------------------------------------------------
 * Data: one request per period from /v1/portfolio/pnl. Day keeps the live
 * monitoring snapshot (identical calculation, no extra request).
 * ------------------------------------------------------------------------- */

type WorstDay = {
  date: string;
  change_usd: string;
  loss_usd: string;
  start_equity_usd: string;
  cap_usd: string;
  cap_utilization_pct: string | null;
  is_live: boolean;
};

export type PeriodData = {
  status: "ok" | "insufficient_history";
  reason: string | null;
  pnl_usd: string | null;
  pnl_pct: string | null;
  used: { start: string | null; end: string | null; end_is_live: boolean };
  loss:
    | {
        available: true;
        days_measured: number;
        gaps: number;
        max_daily_loss_pct: string;
        worst_day: WorstDay | null;
        max_drawdown_usd: string;
        max_drawdown_pct: string | null;
        max_drawdown_peak_at: string;
        max_drawdown_trough_at: string;
      }
    | { available: false; reason: string };
  exposure:
    | {
        available: true;
        basis: string;
        peak_usd: string;
        peak_at: string | null;
        end_usd: string;
        fills_considered: number;
        fills_in_period: number;
        open_lots_at_end: number;
        current_usd?: string;
        limit_usd?: string;
        max_exposure_pct: string;
      }
    | { available: false; reason: string };
  ai_cost: { available: true; cost_usd: string; from: string; to: string } | { available: false; reason: string };
};

export type PeriodState = { period: Period; remote: boolean; data: PeriodData | null; loading: boolean; error: string | null };

export function usePortfolioPeriodData(apiUrl: string, period: Period): PeriodState {
  const remote = period.kind !== "day";
  const s = useLoad<PeriodData | null>(
    [apiUrl, period.start, period.end, remote],
    async (getToken, force) =>
      remote
        ? apiGet<PeriodData>(apiUrl, `/v1/portfolio/pnl?start=${period.start}&end=${period.end}`, await getToken(), force)
        : null,
    remote ? 120_000 : undefined,
  );
  return { period, remote, data: s.data, loading: remote && s.loading, error: remote ? s.error : null };
}

/* ----------------------------------------------------------------------------
 * Control: Day / Week / Month pills plus a calendar button that opens a
 * range picker in a popover. Hidden until clicked.
 * ------------------------------------------------------------------------- */

export function PortfolioPeriodControl({
  period,
  onPreset,
  onCustom,
}: {
  period: Period;
  onPreset: (kind: Exclude<PeriodKind, "custom">) => void;
  onCustom: (start: string, end: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<DateRange | undefined>(undefined);
  const today = useMemo(() => new Date(), []);
  const t = useT().portfolio.period;
  const { lang } = useLang();
  const dateLocale = useDateLocale();

  const apply = () => {
    if (!draft?.from) return;
    onCustom(isoLocal(draft.from), isoLocal(draft.to ?? draft.from));
    setOpen(false);
  };

  const pill = (active: boolean) =>
    `rounded-full px-2.5 py-1 text-xs font-medium transition-colors ${active ? "" : "text-slate-600 hover:bg-black/[0.04]"}`;

  return (
    <div className="flex items-center gap-1 rounded-full border p-0.5" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
      {PRESETS.map((p) => {
        const active = period.kind === p.kind;
        return (
          <button
            key={p.kind}
            type="button"
            onClick={() => onPreset(p.kind)}
            aria-pressed={active}
            className={pill(active)}
            style={active ? { background: "#e2f1ea", color: SAGE.ACCENT } : undefined}
          >
            {t.presets[p.kind]}
          </button>
        );
      })}
      <Popover
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (next) setDraft(period.kind === "custom" ? { from: fromIso(period.start), to: fromIso(period.end) } : undefined);
        }}
      >
        <PopoverTrigger
          aria-label={t.choose}
          title={period.kind === "custom" ? periodRangeLabel(period, dateLocale) : t.choose}
          className={`inline-flex h-6 items-center gap-1 rounded-full px-2 text-xs font-medium transition-colors ${
            period.kind === "custom" ? "" : "text-slate-600 hover:bg-black/[0.04]"
          }`}
          style={period.kind === "custom" ? { background: "#e2f1ea", color: SAGE.ACCENT } : undefined}
        >
          <CalendarIcon className="size-3.5" aria-hidden />
          {period.kind === "custom" && <span className="tabular-nums">{periodRangeLabel(period, dateLocale)}</span>}
        </PopoverTrigger>
        <PopoverContent
          align="end"
          sideOffset={8}
          // Below md the calendar fills the screen with square edges; the
          // !important utilities override Base UI's inline anchor position.
          positionerClassName="max-md:fixed! max-md:inset-0! max-md:transform-none! max-md:translate-none!"
          className="w-auto rounded-2xl border p-3 shadow-lg ring-0 max-md:h-full max-md:w-full max-md:rounded-none max-md:border-0 max-md:px-4 max-md:pb-[max(1rem,env(safe-area-inset-bottom))] max-md:pt-[max(1rem,env(safe-area-inset-top))]"
          style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER, color: "#1f2937" }}
        >
          <Calendar
            mode="range"
            locale={lang === "sv" ? sv : enUS}
            selected={draft}
            onSelect={setDraft}
            defaultMonth={draft?.from ?? today}
            disabled={{ after: today }}
            weekStartsOn={1}
            numberOfMonths={1}
            showOutsideDays={false}
            className="sage-calendar p-0"
          />
          <div className="mt-2 flex items-center justify-between gap-3 border-t pt-2" style={{ borderColor: SAGE.BORDER }}>
            <span className="text-xs tabular-nums text-slate-600">
              {draft?.from
                ? `${isoLocal(draft.from)}${draft.to ? ` → ${isoLocal(draft.to)}` : ""}`
                : t.pickRange}
            </span>
            <div className="flex gap-1.5">
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="rounded-lg border px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50"
                style={{ borderColor: SAGE.BORDER }}
              >
                {t.cancel}
              </button>
              <button
                type="button"
                onClick={apply}
                disabled={!draft?.from}
                className="rounded-lg px-2.5 py-1 text-xs font-medium text-white disabled:opacity-50"
                style={{ background: SAGE.ACCENT }}
              >
                {t.apply}
              </button>
            </div>
          </div>
        </PopoverContent>
      </Popover>
    </div>
  );
}

function fromIso(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

/* ----------------------------------------------------------------------------
 * Headline P&L for the period.
 * ------------------------------------------------------------------------- */

const n = (v: string | null | undefined): number | null => {
  if (v === null || v === undefined || v === "") return null;
  const x = Number(v);
  return Number.isFinite(x) ? x : null;
};

// The stat boxes use SURFACE_ALT, the Bar's default track colour, so the
// empty part of a bar would be invisible on them.
const BAR_TRACK = "#d9e5db";

function Suffix({ period }: { period: Period }) {
  const dateLocale = useDateLocale();
  return <span className="normal-case tracking-normal text-slate-400"> · {periodRangeLabel(period, dateLocale)}</span>;
}

export function PortfolioPnlStat({
  state,
  dayPnl,
  dayPnlPct,
}: {
  state: PeriodState;
  dayPnl: number | null;
  dayPnlPct: number | null;
}) {
  const { period, remote, data, loading, error } = state;
  const tr = useT();
  const t = tr.portfolio.period;
  const dateLocale = useDateLocale();
  let value: number | null = dayPnl;
  let valuePct: number | null = dayPnlPct;
  let note: string | null = null;
  if (remote) {
    if (loading || !data) {
      value = null;
      note = error ? fill(tr.common.unavailableWith, { error }) : null;
    } else if (data.status !== "ok" || data.pnl_usd === null) {
      value = null;
      note = data.reason === "no_baseline_on_or_after_start" ? t.noHistoryForPeriod : t.notEnoughHistory;
    } else {
      value = n(data.pnl_usd);
      valuePct = n(data.pnl_pct);
      if (data.used.start && data.used.start !== period.start) note = fill(t.fromFirstDay, { date: fmtDay(data.used.start, dateLocale) });
    }
  }

  return (
    <div>
      <Label>
        {t.title[period.kind]}
        <Suffix period={period} />
      </Label>
      {value !== null ? (
        <p className="text-lg font-semibold tabular-nums" style={{ color: toneColor(value) }} title={note ?? undefined}>
          {signUsd(value, 2)}
          {valuePct !== null && <span className="text-sm font-medium"> ({pct(valuePct, 2)})</span>}
        </p>
      ) : (
        <p className="text-lg font-semibold tabular-nums text-slate-500" title={note ?? undefined}>
          {remote && loading ? "…" : "—"}
        </p>
      )}
    </div>
  );
}

/* ----------------------------------------------------------------------------
 * The three boxes: exposure, loss and AI cost. Day shows the live Risk Guard
 * numbers the tile always had; other periods show measured figures from the
 * persisted ledgers. Nothing is estimated: a missing source shows "—" with
 * the reason as a tooltip.
 * ------------------------------------------------------------------------- */

export type LiveBoxValues = {
  exposure: number | null;
  exposureLimit: number | null;
  exposureUtil: number | null;
  heatLine: string;
  dailyLoss: number | null;
  dailyLossLimit: number | null;
  dailyLossUtil: number | null;
  aiDay: number | null;
  aiDayLimit: number | null;
  aiBlocked: string | null;
  /** Opens the full AI budget (providers, hourly meters, reliability). */
  onAiDetails: () => void;
  footer: string;
};

export function PortfolioPeriodBoxes({ state, live }: { state: PeriodState; live: LiveBoxValues }) {
  const { period, remote, data, loading, error } = state;
  const tr = useT();
  const t = tr.portfolio.period;
  const dateLocale = useDateLocale();
  const box = "rounded-xl p-3";
  const boxStyle = { background: SAGE.SURFACE_ALT };
  const pending = remote && (loading || (!data && !error));
  // The AI box opens the AI budget popup in both views; same box size as its neighbours.
  const aiButton = `${box} text-left transition-shadow hover:shadow-sm focus-visible:outline focus-visible:outline-2`;
  const aiDetailsLink = (
    <span className="shrink-0 font-medium" style={{ color: SAGE.ACCENT }}>
      {t.aiDetails} ›
    </span>
  );
  const dash = (title?: string) => (
    <p className="text-sm font-semibold tabular-nums text-slate-500" title={title}>
      {pending ? "…" : "—"}
    </p>
  );

  /* ---------------- Day: live snapshot ---------------- */
  if (!remote) {
    const aiUtil = live.aiDay !== null && live.aiDayLimit ? (live.aiDay / live.aiDayLimit) * 100 : null;
    return (
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
        <div className={box} style={boxStyle}>
          <Label>{t.exposure}</Label>
          <p className="text-sm font-semibold tabular-nums text-slate-800">
            {live.exposure !== null ? usd(live.exposure, 0) : "—"}
            {live.exposureLimit !== null && <span className="font-medium text-slate-500"> / {usd(live.exposureLimit, 0)}</span>}
          </p>
          <div className="mt-2">
            <Bar value={live.exposureUtil ?? 0} tone={SAGE.ACCENT} track={BAR_TRACK} />
          </div>
          <p className="mt-1 text-xs tabular-nums text-slate-500">
            {live.exposureUtil !== null ? fill(t.ofLimit, { pct: live.exposureUtil.toFixed(1) }) : "—"}
          </p>
          <p className="mt-1 text-xs tabular-nums text-slate-500">{live.heatLine}</p>
        </div>

        <div className={box} style={boxStyle}>
          <Label>{t.dailyLoss}</Label>
          <p className="text-sm font-semibold tabular-nums" style={{ color: live.dailyLoss !== null ? toneColor(-Math.abs(live.dailyLoss)) : "#334155" }}>
            {live.dailyLoss !== null ? usd(live.dailyLoss, 0) : "—"}
            {live.dailyLossLimit !== null && <span className="font-medium text-slate-500"> / {usd(live.dailyLossLimit, 0)}</span>}
          </p>
          <div className="mt-2">
            <Bar value={live.dailyLossUtil ?? 0} tone={SAGE.NEG} track={BAR_TRACK} />
          </div>
          <p className="mt-1 text-xs tabular-nums text-slate-500">
            {live.dailyLossUtil !== null ? fill(t.ofCap, { pct: live.dailyLossUtil.toFixed(1) }) : "—"}
          </p>
        </div>

        <button type="button" onClick={live.onAiDetails} title={t.aiDetailsTitle} className={aiButton} style={boxStyle}>
          <Label>{t.aiCostDay}</Label>
          <p className="text-sm font-semibold tabular-nums" style={{ color: live.aiBlocked ? SAGE.NEG : "#1e293b" }}>
            {live.aiDay !== null ? usd(live.aiDay, 2) : "—"}
            {live.aiDayLimit !== null && <span className="font-medium text-slate-500"> / {usd(live.aiDayLimit, 2)}</span>}
          </p>
          <div className="mt-2">
            <Bar value={aiUtil ?? 0} tone={live.aiBlocked ? SAGE.NEG : SAGE.ACCENT} track={BAR_TRACK} />
          </div>
          <p className="mt-1 flex justify-between gap-2 text-xs tabular-nums text-slate-500">
            <span className="truncate" style={live.aiBlocked ? { color: SAGE.NEG } : undefined}>
              {live.aiBlocked ?? (aiUtil !== null ? fill(t.ofCap, { pct: aiUtil.toFixed(1) }) : tr.portfolio.ai.noDailyCap)}
            </span>
            {aiDetailsLink}
          </p>
          <p className="mt-1 text-xs text-slate-500 tabular-nums">{live.footer}</p>
        </button>
      </div>
    );
  }

  /* ---------------- Period: measured from the ledgers ---------------- */
  const exposure = data?.exposure;
  const loss = data?.loss;
  const ai = data?.ai_cost;
  const errTitle = error ? fill(tr.common.unavailableWith, { error }) : undefined;

  const peak = exposure?.available ? n(exposure.peak_usd) : null;
  const expLimit = exposure?.available ? n(exposure.limit_usd ?? null) : null;
  const expCurrent = exposure?.available ? n(exposure.current_usd ?? null) : null;
  const peakUtil = peak !== null && expLimit ? (peak / expLimit) * 100 : null;

  const worst = loss?.available ? loss.worst_day : null;
  const worstLoss = worst ? n(worst.loss_usd) : null;
  const worstCap = worst ? n(worst.cap_usd) : null;
  const worstUtil = worst ? n(worst.cap_utilization_pct) : null;
  const maxDd = loss?.available ? n(loss.max_drawdown_usd) : null;
  const maxDdPct = loss?.available ? n(loss.max_drawdown_pct) : null;

  const cost = ai?.available ? n(ai.cost_usd) : null;

  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
      <div className={box} style={boxStyle}>
        <Label>
          {t.peakExposure}
          <Suffix period={period} />
        </Label>
        {peak !== null ? (
          <p className="text-sm font-semibold tabular-nums text-slate-800" title={exposure?.available && exposure.peak_at ? fill(t.peakAt, { time: new Date(exposure.peak_at).toLocaleString(dateLocale) }) : undefined}>
            {usd(peak, 0)}
            {expLimit !== null && <span className="font-medium text-slate-500"> / {usd(expLimit, 0)}</span>}
          </p>
        ) : (
          dash(exposure && !exposure.available ? exposure.reason : errTitle)
        )}
        <div className="mt-2">
          <Bar value={peakUtil ?? 0} tone={SAGE.ACCENT} track={BAR_TRACK} />
        </div>
        <p className="mt-1 text-xs tabular-nums text-slate-500">
          {peakUtil !== null ? fill(t.ofCurrentLimit, { pct: peakUtil.toFixed(1) }) : exposure?.available ? t.atEntryCost : "—"}
        </p>
        <p className="mt-1 text-xs tabular-nums text-slate-500">
          {exposure?.available
            ? `${expCurrent !== null ? `${fill(t.now, { value: usd(expCurrent, 0) })} · ` : ""}${fill(exposure.fills_in_period === 1 ? t.fillsOne : t.fillsMany, { n: exposure.fills_in_period })}`
            : "—"}
        </p>
      </div>

      <div className={box} style={boxStyle}>
        <Label>
          {t.worstDay}
          <Suffix period={period} />
        </Label>
        {worstLoss !== null ? (
          <p className="text-sm font-semibold tabular-nums" style={{ color: worstLoss > 0 ? SAGE.NEG : SAGE.POS }} title={worst ? `${fmtDay(worst.date, dateLocale)}${worst.is_live ? t.todayLive : ""}` : undefined}>
            {worstLoss > 0 ? `−${usd(worstLoss, 0)}` : t.noLosingDay}
            {worstCap !== null && worstCap > 0 && <span className="font-medium text-slate-500"> / {usd(worstCap, 0)}</span>}
          </p>
        ) : (
          dash(loss && !loss.available ? loss.reason : errTitle)
        )}
        <div className="mt-2">
          <Bar value={worstUtil ?? 0} tone={SAGE.NEG} track={BAR_TRACK} />
        </div>
        <p className="mt-1 text-xs tabular-nums text-slate-500">
          {worst ? `${fmtDay(worst.date, dateLocale)}${worstUtil !== null ? ` · ${fill(t.ofCap, { pct: worstUtil.toFixed(1) })}` : ""}` : "—"}
        </p>
        <p className="mt-1 text-xs tabular-nums" style={{ color: maxDd && maxDd > 0 ? SAGE.NEG : "#64748b" }}>
          {maxDd !== null
            ? `${fill(t.maxDrawdown, { value: usd(maxDd, 0) })}${maxDdPct !== null ? ` (−${maxDdPct.toFixed(2)}%)` : ""}`
            : "—"}
        </p>
      </div>

      <button type="button" onClick={live.onAiDetails} title={t.aiDetailsTitle} className={aiButton} style={boxStyle}>
        <Label>
          {t.aiCost}
          <Suffix period={period} />
        </Label>
        {cost !== null ? (
          <p className="text-sm font-semibold tabular-nums text-slate-800">{usd(cost, 2)}</p>
        ) : (
          dash(ai && !ai.available ? ai.reason : errTitle)
        )}
        <p className="mt-2 flex justify-between gap-2 text-xs text-slate-500 tabular-nums">
          <span className="truncate">{live.footer}</span>
          {aiDetailsLink}
        </p>
      </button>
    </div>
  );
}
