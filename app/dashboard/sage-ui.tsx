"use client";

// Shared Sage design system for the TradingCenter dashboard.
// Single source of truth for the light "Sage Garden" look: palette tokens,
// number formatters and presentational primitives (Tile, Chip, Bar, Sparkline,
// Section, Stat, Expandable, ReadinessDot). Real dashboard components import
// from here so the whole app shares one consistent, minimalist light theme.
// Font sizes are restricted to L/S/XS → text-lg / text-sm / text-xs.

import { useState, type ReactNode } from "react";

/* ----------------------------- palette tokens ----------------------------- */
export const SAGE = {
  ACCENT: "#059669",
  POS: "#047857",
  NEG: "#c2585a",
  AMBER: "#9a6a00",
  SURFACE: "#f2f7f3",
  SURFACE_ALT: "#e9f1ea",
  BORDER: "#dce7dd",
  PAGE: "#ffffff",
} as const;

export const toneColor = (n: number) => (n >= 0 ? SAGE.POS : SAGE.NEG);

/* ------------------------------- formatters -------------------------------- */
export const usd = (n: number, d = 0) =>
  `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  })}`;

export const signUsd = (n: number, d = 0) =>
  `${n >= 0 ? "+" : "-"}$${Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  })}`;

export const pct = (n: number, d = 1) => `${n >= 0 ? "+" : ""}${n.toFixed(d)}%`;
export const signPp = (n: number, d = 1) => `${n >= 0 ? "+" : ""}${n.toFixed(d)}pp`;
export const plain = (n: number, d = 0) =>
  n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
export const tf = (b: boolean) => (b ? "✓" : "—");

/** Parse a backend numeric that may arrive as a string ("1.92000000") or null. */
export function num(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/* --------------------------------- atoms ----------------------------------- */
export function Tile({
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
      style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}
    >
      {children}
    </section>
  );
}

export function TileTitle({ children }: { children: ReactNode }) {
  return <h2 className="text-lg font-semibold tracking-tight text-slate-800">{children}</h2>;
}

export function Label({ children }: { children: ReactNode }) {
  return (
    <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{children}</p>
  );
}

export type Tone = "neutral" | "pos" | "neg" | "accent" | "warn";

export function Chip({ children, tone = "neutral" }: { children: ReactNode; tone?: Tone }) {
  const styles: Record<Tone, { bg: string; fg: string }> = {
    neutral: { bg: SAGE.SURFACE_ALT, fg: "#475569" },
    pos: { bg: "#e4f0ea", fg: SAGE.POS },
    neg: { bg: "#f6e8e8", fg: SAGE.NEG },
    accent: { bg: "#e2f1ea", fg: SAGE.ACCENT },
    warn: { bg: "#f7f0df", fg: SAGE.AMBER },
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

/** Tiny utilization / progress bar. value is a percentage (0-100). */
export function Bar({ value, tone = SAGE.ACCENT }: { value: number; tone?: string }) {
  const w = Math.max(0, Math.min(100, value));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full" style={{ background: SAGE.SURFACE_ALT }}>
      <div className="h-full rounded-full" style={{ width: `${w}%`, background: tone }} />
    </div>
  );
}

/** Inline equity-curve sparkline. */
export function Sparkline({
  points,
  up,
  width = 72,
  height = 22,
}: {
  points: number[];
  up?: boolean;
  width?: number;
  height?: number;
}) {
  if (!points || points.length < 2) return null;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const d = points
    .map((p, i) => {
      const x = (i / (points.length - 1)) * width;
      const y = height - ((p - min) / span) * height;
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const rising = up ?? points[points.length - 1] >= points[0];
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="overflow-visible">
      <path
        d={d}
        fill="none"
        stroke={rising ? SAGE.POS : SAGE.NEG}
        strokeWidth={1.5}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}

/** A labelled stat cell (XS label + S/L value). */
export function Stat({
  label,
  value,
  tone,
  hint,
}: {
  label: ReactNode;
  value: ReactNode;
  tone?: number;
  hint?: ReactNode;
}) {
  return (
    <div className="min-w-0">
      <Label>{label}</Label>
      <p
        className="mt-0.5 text-sm font-semibold tabular-nums text-slate-800"
        style={tone !== undefined ? { color: toneColor(tone) } : undefined}
      >
        {value}
      </p>
      {hint ? <p className="mt-0.5 text-xs text-slate-500">{hint}</p> : null}
    </div>
  );
}

/** Lifecycle / readiness dot: ok=green, warn=amber, bad=red. */
export function ReadinessDot({ state }: { state: "ok" | "warn" | "bad" }) {
  const color = state === "ok" ? SAGE.POS : state === "warn" ? SAGE.AMBER : SAGE.NEG;
  return <span className="inline-block h-2 w-2 rounded-full" style={{ background: color }} />;
}

/** Click-to-expand row. Keeps dense detail hidden until requested. */
export function Expandable({
  summary,
  children,
  defaultOpen = false,
}: {
  summary: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="border-b last:border-0" style={{ borderColor: SAGE.BORDER }}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-3 py-2.5 text-left"
      >
        <span
          className="text-xs tabular-nums text-slate-400 transition-transform"
          style={{ transform: open ? "rotate(90deg)" : "none" }}
        >
          ▸
        </span>
        <div className="min-w-0 flex-1">{summary}</div>
      </button>
      {open && <div className="pb-4 pl-6 pr-1">{children}</div>}
    </div>
  );
}
