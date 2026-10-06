"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { translations } from "@/app/i18n/translations";
import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";

type CapabilityNoticeState =
  | "decision"
  | "definition"
  | "working"
  | "internal"
  | "done";

type CapabilityNotice = {
  id: string;
  candidate_id?: string | null;
  feature_key: string;
  feature_name: string;
  feature_name_sv?: string;
  source_id?: string | null;
  source_label?: string | null;
  source_labels?: string[];
  occurrence_count?: number;
  state: CapabilityNoticeState;
  requires_operator_action: boolean;
  message_sv: string;
  message_en: string;
  updated_at?: string | null;
};

type CapabilitySummary = {
  total: number;
  needs_decision: number;
  needs_definition: number;
  system_working: number;
  internal_error: number;
  done: number;
};

type CapabilityPayload = {
  enabled: boolean;
  notices: CapabilityNotice[];
  summary: CapabilitySummary;
};

let capabilityCache: CapabilityPayload | null = null;

const ui = translations.sv.capabilityCenter;

function stateClasses(state: CapabilityNoticeState) {
  if (state === "decision") {
    return {
      dot: "bg-amber-300 shadow-[0_0_7px_rgba(252,211,77,0.55)]",
      border: "border-amber-300/20",
      bg: "bg-amber-300/[0.045]",
      label: "text-amber-200",
      count: "text-amber-100",
    };
  }
  if (state === "definition") {
    return {
      dot: "bg-violet-300 shadow-[0_0_7px_rgba(196,181,253,0.5)]",
      border: "border-violet-300/20",
      bg: "bg-violet-300/[0.045]",
      label: "text-violet-200",
      count: "text-violet-100",
    };
  }
  if (state === "internal") {
    return {
      dot: "bg-rose-400 shadow-[0_0_7px_rgba(251,113,133,0.45)]",
      border: "border-rose-300/20",
      bg: "bg-rose-300/[0.045]",
      label: "text-rose-200",
      count: "text-rose-100",
    };
  }
  if (state === "working") {
    return {
      dot: "bg-cyan-300 shadow-[0_0_7px_rgba(103,232,249,0.5)]",
      border: "border-cyan-300/20",
      bg: "bg-cyan-300/[0.045]",
      label: "text-cyan-200",
      count: "text-cyan-100",
    };
  }
  return {
    dot: "bg-emerald-300 shadow-[0_0_7px_rgba(110,231,183,0.5)]",
    border: "border-emerald-300/20",
    bg: "bg-emerald-300/[0.045]",
    label: "text-emerald-200",
    count: "text-emerald-100",
  };
}

function formattedTime(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";

  const parts = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Europe/Stockholm",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);

  const part = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((item) => item.type === type)?.value ?? "";

  return (
    `${part("year")}-${part("month")}-${part("day")} ` +
    `${part("hour")}:${part("minute")}`
  );
}

function sourceSummary(notice: CapabilityNotice) {
  const labels = (
    notice.source_labels?.length
      ? notice.source_labels
      : notice.source_label
        ? [notice.source_label]
        : []
  ).filter(Boolean);

  if (labels.length === 0) return "";
  if (labels.length <= 3) return labels.join(", ");
  return `${labels.slice(0, 3).join(", ")} +${labels.length - 3}`;
}

function capabilityTitle(notice: CapabilityNotice) {
  const value = (
    notice.feature_name_sv ||
    notice.feature_name ||
    notice.feature_key
  ).trim();
  if (!value) return "Research-behov";
  return value.charAt(0).toLocaleUpperCase("sv-SE") + value.slice(1);
}

function ruleUsage(count: number) {
  if (count === 1) return ui.oneRule;
  return `${count} ${ui.manyRules}`;
}

export function CapabilityCenterSection({
  apiUrl,
  active = true,
}: {
  apiUrl: string;
  active?: boolean;
}) {
  const supabase = useMemo(() => createClient(), []);
  const [payload, setPayload] = useState<CapabilityPayload | null>(capabilityCache);
  const [loading, setLoading] = useState(!capabilityCache);
  const [error, setError] = useState("");
  const [activeFilter, setActiveFilter] = useState<CapabilityNoticeState | null>(null);
  const [renderCount, setRenderCount] = useState(15);
  const sentinelRef = useRef<HTMLDivElement>(null);

  async function load(silent = false) {
    if (!apiUrl) {
      setError(ui.apiMissing);
      setLoading(false);
      return;
    }
    if (!silent) setLoading(true);

    try {
      const token = await requireAccessToken(supabase);
      const response = await fetch(
        `${apiUrl}/v1/research/capability-notices?limit=100`,
        {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
        },
      );
      if (!response.ok) {
        throw new Error(ui.loadError);
      }

      const next = (await response.json()) as CapabilityPayload;
      capabilityCache = next;
      setPayload(next);
      setError("");
    } catch (exc) {
      setError(
        exc instanceof Error
          ? exc.message
          : ui.loadError,
      );
    } finally {
      if (!silent) setLoading(false);
    }
  }

  useEffect(() => {
    if (!active) return;

    void load(Boolean(capabilityCache));
    const timer = window.setInterval(() => {
      void load(true);
    }, 30_000);

    return () => window.clearInterval(timer);
  }, [active, apiUrl]);

  const notices = useMemo(() => {
    const rows = payload?.notices ?? [];
    const priority: Record<CapabilityNoticeState, number> = {
      decision: 0,
      definition: 1,
      internal: 2,
      working: 3,
      done: 4,
    };

    return [...rows].sort((a, b) => {
      const byState = priority[a.state] - priority[b.state];
      if (byState !== 0) return byState;

      const aTime = a.updated_at ? new Date(a.updated_at).getTime() : 0;
      const bTime = b.updated_at ? new Date(b.updated_at).getTime() : 0;

      return bTime - aTime;
    });
  }, [payload]);

  const filteredNotices = useMemo(
    () => activeFilter ? notices.filter((n) => n.state === activeFilter) : notices,
    [notices, activeFilter],
  );

  useEffect(() => {
    setRenderCount(15);
  }, [activeFilter, notices]);

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting) setRenderCount((n) => n + 10);
      },
      { threshold: 0.1 },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [filteredNotices.length]);

  const visibleNotices = filteredNotices.slice(0, renderCount);

  const summary = payload?.summary ?? {
    total: 0,
    needs_decision: 0,
    needs_definition: 0,
    system_working: 0,
    internal_error: 0,
    done: 0,
  };

  function stateLabel(state: CapabilityNoticeState) {
    if (state === "decision") return ui.states.decision;
    if (state === "definition") return ui.states.definition;
    if (state === "internal") return ui.states.internal;
    if (state === "working") return ui.states.working;
    return ui.states.done;
  }

  return (
    <section>
      <div className="overflow-hidden rounded-2xl border border-white/[0.07] bg-black/20 shadow-[0_20px_80px_rgba(0,0,0,1),0_8px_30px_rgba(0,0,0,0.8),0_0_0_1px_rgba(255,255,255,0.22),0_0_50px_rgba(255,255,255,0.14)]">

        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.06] px-4 py-2.5">
          <p className="text-[9px] font-semibold uppercase tracking-[0.16em] text-slate-500">
            {ui.eyebrow}
          </p>
          <div className="flex items-center gap-1.5">
            {(
              [
                { state: "decision"   as const, count: summary.needs_decision,   dot: "bg-amber-300 shadow-[0_0_5px_rgba(252,211,77,0.5)]",   text: "text-amber-300"   },
                { state: "definition" as const, count: summary.needs_definition, dot: "bg-violet-300 shadow-[0_0_5px_rgba(196,181,253,0.5)]",  text: "text-violet-300"  },
                { state: "internal"   as const, count: summary.internal_error,   dot: "bg-rose-400 shadow-[0_0_6px_rgba(251,113,133,0.45)]",   text: "text-rose-300"    },
                { state: "working"    as const, count: summary.system_working,   dot: "bg-cyan-300 shadow-[0_0_5px_rgba(103,232,249,0.5)]",    text: "text-cyan-300"    },
                { state: "done"       as const, count: summary.done,             dot: "bg-emerald-300 shadow-[0_0_5px_rgba(110,231,183,0.5)]", text: "text-emerald-300" },
              ] as const
            )
              .filter((c) => c.count > 0)
              .map(({ state, count, dot, text }) => {
                const active = activeFilter === state;
                return (
                  <button
                    key={state}
                    type="button"
                    onClick={() => setActiveFilter(active ? null : state)}
                    className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[9px] tabular-nums transition-all ${
                      active
                        ? `${text} bg-white/[0.10] ring-1 ring-white/[0.14]`
                        : `${text}/60 hover:${text}/90 hover:bg-white/[0.05]`
                    }`}
                  >
                    <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
                    <span className="font-medium uppercase tracking-[0.1em]">{stateLabel(state)}</span>
                    <span className="opacity-60">{count}</span>
                  </button>
                );
              })}
            <span className="mx-1 h-3 w-px bg-white/[0.08]" />
            <span className="text-[9px] text-slate-300">
              {activeFilter ? `${filteredNotices.length}/${notices.length}` : notices.length}
            </span>
            <button
              type="button"
              onClick={() => void load(false)}
              disabled={loading}
              title={loading ? ui.refreshing : ui.refresh}
              className="flex h-5 w-5 items-center justify-center rounded-md text-slate-300 transition-all hover:text-white disabled:opacity-40"
            >
              <svg
                viewBox="0 0 16 16"
                className={`h-3 w-3 transition-transform duration-500 ${loading ? "animate-spin" : ""}`}
                fill="none"
              >
                <path d="M13.5 8A5.5 5.5 0 1 1 10 3.07" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M10 1v2.5H12.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
        </div>

        {/* Column labels — desktop */}
        <div className="hidden items-center gap-3 border-b border-white/[0.04] px-4 py-1.5 text-[9px] font-medium uppercase tracking-[0.14em] text-slate-300 sm:flex">
          <span className="h-1.5 w-1.5 shrink-0" />
          <span className="flex-1 min-w-0">Feature</span>
          <div className="flex shrink-0 items-center gap-5">
            <span className="w-20">{ui.status}</span>
            <span className="w-28 text-right">{ui.sources}</span>
            <span className="w-28 text-right">Uppdaterad</span>
          </div>
        </div>
        {/* Column labels — mobile */}
        <div className="grid grid-cols-[1fr_auto] gap-x-3 border-b border-white/[0.04] px-4 py-1.5 text-[9px] font-medium uppercase tracking-[0.14em] text-slate-300 sm:hidden">
          <span>Feature</span>
          <span className="text-right">{ui.status}</span>
        </div>

        {/* Rows */}
        <div className="overflow-y-auto h-[calc(100svh-220px)] [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]">
          {loading && notices.length === 0 && (
            <div className="flex items-center justify-center py-10">
              <span className="text-[10px] text-slate-300">{ui.loading}</span>
            </div>
          )}
          {!loading && notices.length === 0 && !error && (
            <div className="flex items-center justify-center py-10">
              <span className="text-[10px] text-slate-300">{ui.emptyTitle}</span>
            </div>
          )}
          {!loading && notices.length > 0 && filteredNotices.length === 0 && (
            <div className="flex items-center justify-center py-10">
              <span className="text-[10px] text-slate-300">Inga resultat för valt filter</span>
            </div>
          )}

          {error && (
            <div className="px-4 py-3 text-[10px] text-rose-300">{error}</div>
          )}

          {visibleNotices.map((notice) => {
            const style = stateClasses(notice.state);
            const sources = sourceSummary(notice);
            const count = notice.occurrence_count ?? 1;

            return (
              <div
                key={notice.id}
                className="w-full border-b border-white/[0.04] px-4 py-3 last:border-0 shadow-[0_4px_12px_rgba(0,0,0,0.1),0_1px_0_rgba(255,255,255,0.09)]"
              >
                {/* Desktop row */}
                <div className="hidden items-start gap-3 sm:flex">
                  <span className={`mt-1 h-1.5 w-1.5 shrink-0 rounded-full ${style.dot}`} aria-hidden="true" />
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <div className="flex items-baseline gap-2">
                      <span className="truncate text-xs font-medium text-slate-200">
                        {capabilityTitle(notice)}
                      </span>
                      {count > 1 && (
                        <span className="shrink-0 text-[10px] text-slate-300">{ruleUsage(count)}</span>
                      )}
                    </div>
                    <span className="text-[10px] leading-5 text-slate-400">{notice.message_sv}</span>
                  </div>
                  <div className="flex shrink-0 items-start gap-5 pt-0.5">
                    <span className={`w-20 text-[10px] font-semibold uppercase tracking-wide ${style.label}`}>
                      {stateLabel(notice.state)}
                    </span>
                    <span aria-label={ui.source} className="w-28 text-right text-[10px] text-slate-500 truncate">{sources}</span>
                    <span suppressHydrationWarning className="w-28 text-right text-[10px] tabular-nums text-slate-300">
                      {formattedTime(notice.updated_at)}
                    </span>
                  </div>
                </div>

                {/* Mobile row */}
                <div className="sm:hidden">
                  <div className="mb-1 flex items-center gap-2">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${style.dot}`} aria-hidden="true" />
                    <span className="truncate text-[11px] font-medium text-slate-200">
                      {capabilityTitle(notice)}
                    </span>
                    <span className={`ml-auto shrink-0 text-[10px] font-semibold uppercase tracking-wide ${style.label}`}>
                      {stateLabel(notice.state)}
                    </span>
                  </div>
                  <p className="pl-3.5 text-[10px] leading-5 text-slate-400">{notice.message_sv}</p>
                  {sources && (
                    <p aria-label={ui.source} className="pl-3.5 mt-0.5 text-[10px] text-slate-300">{sources}</p>
                  )}
                </div>
              </div>
            );
          })}

          {renderCount < filteredNotices.length && (
            <div ref={sentinelRef} className="h-6" />
          )}
        </div>
      </div>
    </section>
  );
}
