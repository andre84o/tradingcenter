"use client";

import { useCallback, useMemo, useState } from "react";
import { CalendarIcon } from "lucide-react";
import type { DateRange } from "react-day-picker";
import { Calendar } from "@/components/ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { SAGE, pct, signUsd, toneColor } from "./sage-ui";
import { Label, apiGet, useLoad } from "./sage-live-tiles";

/* ----------------------------------------------------------------------------
 * Period model. Dates are YYYY-MM-DD in UTC because the backend measures
 * colony equity against UTC start-of-day baselines.
 * ------------------------------------------------------------------------- */

export type PeriodKind = "day" | "week" | "month" | "custom";
export type Period = { kind: PeriodKind; start: string; end: string };

const PRESETS: { kind: Exclude<PeriodKind, "custom">; label: string }[] = [
  { kind: "day", label: "Day" },
  { kind: "week", label: "Week" },
  { kind: "month", label: "Month" },
];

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

const fmtDay = (iso: string) => {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
};

/** Short human range: "19 Oct", "13–19 Oct", "28 Sep – 4 Oct". */
export function periodRangeLabel(p: Period): string {
  if (p.start === p.end) return fmtDay(p.start);
  const a = fmtDay(p.start);
  const b = fmtDay(p.end);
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
            {p.label}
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
          aria-label="Choose period"
          title={period.kind === "custom" ? periodRangeLabel(period) : "Choose period"}
          className={`inline-flex h-6 items-center gap-1 rounded-full px-2 text-xs font-medium transition-colors ${
            period.kind === "custom" ? "" : "text-slate-600 hover:bg-black/[0.04]"
          }`}
          style={period.kind === "custom" ? { background: "#e2f1ea", color: SAGE.ACCENT } : undefined}
        >
          <CalendarIcon className="size-3.5" aria-hidden />
          {period.kind === "custom" && <span className="tabular-nums">{periodRangeLabel(period)}</span>}
        </PopoverTrigger>
        <PopoverContent
          align="end"
          sideOffset={8}
          className="w-auto rounded-2xl border p-3 shadow-lg ring-0"
          style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER, color: "#1f2937" }}
        >
          <Calendar
            mode="range"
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
                : "Pick a start and end day"}
            </span>
            <div className="flex gap-1.5">
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="rounded-lg border px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50"
                style={{ borderColor: SAGE.BORDER }}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={apply}
                disabled={!draft?.from}
                className="rounded-lg px-2.5 py-1 text-xs font-medium text-white disabled:opacity-50"
                style={{ background: SAGE.ACCENT }}
              >
                Apply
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
 * Value: Day uses the live risk snapshot the tile already has (identical to
 * the daily loss guard); other periods ask /v1/portfolio/pnl.
 * ------------------------------------------------------------------------- */

type PeriodPnl = {
  status: "ok" | "insufficient_history";
  reason: string | null;
  pnl_usd: string | null;
  pnl_pct: string | null;
  used: { start: string | null; end: string | null; end_is_live: boolean };
};

const PERIOD_TITLE: Record<PeriodKind, string> = { day: "Day P&L", week: "Week P&L", month: "Month P&L", custom: "Period P&L" };

export function PortfolioPnlStat({
  apiUrl,
  period,
  dayPnl,
  dayPnlPct,
}: {
  apiUrl: string;
  period: Period;
  dayPnl: number | null;
  dayPnlPct: number | null;
}) {
  const remote = period.kind !== "day";
  const s = useLoad<PeriodPnl | null>(
    [apiUrl, period.start, period.end, remote],
    async (getToken, force) =>
      remote
        ? apiGet<PeriodPnl>(apiUrl, `/v1/portfolio/pnl?start=${period.start}&end=${period.end}`, await getToken(), force)
        : null,
    remote ? 120_000 : undefined,
  );

  let value: number | null = dayPnl;
  let valuePct: number | null = dayPnlPct;
  let note: string | null = null;
  if (remote) {
    const r = s.data;
    if (s.loading || !r) {
      value = null;
      note = s.error ? `Unavailable (${s.error})` : null;
    } else if (r.status !== "ok" || r.pnl_usd === null) {
      value = null;
      note = r.reason === "no_baseline_on_or_after_start" ? "No equity history yet for this period" : "Not enough equity history";
    } else {
      value = Number(r.pnl_usd);
      valuePct = r.pnl_pct !== null ? Number(r.pnl_pct) : null;
      if (r.used.start && r.used.start !== period.start) note = `from ${fmtDay(r.used.start)} (first recorded day)`;
    }
  }

  return (
    <div>
      <Label>
        {PERIOD_TITLE[period.kind]}
        <span className="normal-case tracking-normal text-slate-400"> · {periodRangeLabel(period)}</span>
      </Label>
      {value !== null ? (
        <p className="text-lg font-semibold tabular-nums" style={{ color: toneColor(value) }} title={note ?? undefined}>
          {signUsd(value, 2)}
          {valuePct !== null && <span className="text-sm font-medium"> ({pct(valuePct, 2)})</span>}
        </p>
      ) : (
        <p className="text-lg font-semibold tabular-nums text-slate-500" title={note ?? undefined}>
          {remote && s.loading ? "…" : "—"}
        </p>
      )}
    </div>
  );
}
