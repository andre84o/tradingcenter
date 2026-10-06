"use client";

import { useEffect, useMemo, useState } from "react";

import { translations } from "@/app/i18n/translations";
import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";

type CapabilityNoticeState =
  | "attention"
  | "definition"
  | "working"
  | "done"
  | "blocked"
  | "info";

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
  needs_attention: number;
  needs_definition: number;
  system_working: number;
  done: number;
  blocked: number;
};

type CapabilityPayload = {
  enabled: boolean;
  notices: CapabilityNotice[];
  summary: CapabilitySummary;
};

let capabilityCache: CapabilityPayload | null = null;

const ui = translations.sv.capabilityCenter;

function stateClasses(state: CapabilityNoticeState) {
  if (state === "attention") {
    return {
      dot: "bg-amber-300 shadow-[0_0_7px_rgba(252,211,77,0.55)]",
      border: "border-amber-300/20",
      bg: "bg-amber-300/[0.045]",
      label: "text-amber-200",
    };
  }
  if (state === "definition") {
    return {
      dot: "bg-violet-300 shadow-[0_0_7px_rgba(196,181,253,0.5)]",
      border: "border-violet-300/20",
      bg: "bg-violet-300/[0.045]",
      label: "text-violet-200",
    };
  }
  if (state === "working") {
    return {
      dot: "bg-cyan-300 shadow-[0_0_7px_rgba(103,232,249,0.5)]",
      border: "border-cyan-300/20",
      bg: "bg-cyan-300/[0.045]",
      label: "text-cyan-200",
    };
  }
  if (state === "done") {
    return {
      dot: "bg-emerald-300 shadow-[0_0_7px_rgba(110,231,183,0.5)]",
      border: "border-emerald-300/20",
      bg: "bg-emerald-300/[0.045]",
      label: "text-emerald-200",
    };
  }
  if (state === "blocked") {
    return {
      dot: "bg-rose-400 shadow-[0_0_7px_rgba(251,113,133,0.45)]",
      border: "border-rose-300/20",
      bg: "bg-rose-300/[0.045]",
      label: "text-rose-200",
    };
  }
  return {
    dot: "bg-slate-400",
    border: "border-white/[0.08]",
    bg: "bg-white/[0.025]",
    label: "text-slate-300",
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
  if (labels.length <= 2) return labels.join(", ");
  return `${labels.slice(0, 2).join(", ")} +${labels.length - 2}`;
}

export function CapabilityCenterSection({
  apiUrl,
  active = true,
}: {
  apiUrl: string;
  active?: boolean;
}) {
  const supabase = useMemo(() => createClient(), []);
  const [payload, setPayload] = useState<CapabilityPayload | null>(
    capabilityCache,
  );
  const [loading, setLoading] = useState(!capabilityCache);
  const [error, setError] = useState("");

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
      attention: 0,
      definition: 1,
      blocked: 2,
      working: 3,
      info: 4,
      done: 5,
    };
    return [...rows].sort((a, b) => {
      const byState = priority[a.state] - priority[b.state];
      if (byState !== 0) return byState;
      const aTime = a.updated_at
        ? new Date(a.updated_at).getTime()
        : 0;
      const bTime = b.updated_at
        ? new Date(b.updated_at).getTime()
        : 0;
      return bTime - aTime;
    });
  }, [payload]);

  const summary = payload?.summary ?? {
    total: 0,
    needs_attention: 0,
    needs_definition: 0,
    system_working: 0,
    done: 0,
    blocked: 0,
  };

  function stateLabel(state: CapabilityNoticeState) {
    if (state === "attention") return ui.states.attention;
    if (state === "definition") return ui.states.definition;
    if (state === "working") return ui.states.working;
    if (state === "done") return ui.states.done;
    if (state === "blocked") return ui.states.blocked;
    return ui.states.info;
  }

  return (
    <section className="space-y-5">
      <div className="glass-panel overflow-hidden">
        <div className="border-b border-white/[0.07] px-5 py-4 sm:px-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="max-w-2xl">
              <p className="eyebrow">{ui.eyebrow}</p>
              <h2 className="mt-1 text-xl font-bold tracking-tight text-white">
                {ui.title}
              </h2>
              <p className="mt-2 text-sm leading-6 text-slate-300">
                {ui.description}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void load(false)}
              disabled={loading}
              title={loading ? ui.refreshing : ui.refresh}
              className="flex h-6 w-6 items-center justify-center rounded-lg text-slate-500 transition-all hover:text-slate-300 disabled:opacity-40"
            >
              <svg
                viewBox="0 0 16 16"
                className={`h-3.5 w-3.5 transition-transform duration-500 ${loading ? "animate-spin" : ""}`}
                fill="none"
              >
                <path d="M13.5 8A5.5 5.5 0 1 1 10 3.07" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M10 1v2.5H12.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
        </div>

        <div className="grid gap-2 p-4 sm:grid-cols-2 lg:grid-cols-4 sm:p-5">
          <div className="rounded-2xl border border-amber-300/15 bg-amber-300/[0.04] px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-amber-200/70">
              {ui.summary.needsYou}
            </p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-amber-100">
              {summary.needs_attention}
            </p>
          </div>
          <div className="rounded-2xl border border-violet-300/15 bg-violet-300/[0.04] px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-violet-200/70">
              {ui.summary.needsDefinition}
            </p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-violet-100">
              {summary.needs_definition}
            </p>
          </div>
          <div className="rounded-2xl border border-cyan-300/15 bg-cyan-300/[0.04] px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-cyan-200/70">
              {ui.summary.systemWorking}
            </p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-cyan-100">
              {summary.system_working}
            </p>
          </div>
          <div className="rounded-2xl border border-emerald-300/15 bg-emerald-300/[0.04] px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-200/70">
              {ui.summary.done}
            </p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-emerald-100">
              {summary.done}
            </p>
          </div>
        </div>
      </div>

      {error ? (
        <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-sm text-rose-100">
          {error}
        </div>
      ) : null}

      {loading && !payload ? (
        <div className="glass-panel flex min-h-52 items-center justify-center p-8 text-center">
          <p className="text-sm text-slate-400">{ui.loading}</p>
        </div>
      ) : notices.length === 0 ? (
        <div className="glass-panel flex min-h-52 items-center justify-center p-8 text-center">
          <div className="max-w-lg">
            <p className="text-sm font-semibold text-white">
              {ui.emptyTitle}
            </p>
            <p className="mt-2 text-sm leading-6 text-slate-300">
              {ui.emptyBody}
            </p>
          </div>
        </div>
      ) : (
        <div className="space-y-2.5">
          {notices.map((notice) => {
            const style = stateClasses(notice.state);
            const sources = sourceSummary(notice);
            const count = notice.occurrence_count ?? 1;

            return (
              <article
                key={notice.id}
                className={`rounded-2xl border px-4 py-4 sm:px-5 ${style.border} ${style.bg}`}
              >
                <div className="flex items-start gap-3">
                  <span
                    className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${style.dot}`}
                    aria-hidden="true"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span
                        className={`text-[10px] font-semibold uppercase tracking-[0.12em] ${style.label}`}
                      >
                        {stateLabel(notice.state)}
                      </span>
                      {count > 1 ? (
                        <span className="text-[10px] text-slate-500">
                          {count} researchregler
                        </span>
                      ) : null}
                      {notice.updated_at ? (
                        <span
                          suppressHydrationWarning
                          className="ml-auto text-[10px] tabular-nums text-slate-600"
                        >
                          {formattedTime(notice.updated_at)}
                        </span>
                      ) : null}
                    </div>

                    <p className="mt-1.5 text-sm leading-6 text-slate-100">
                      {notice.message_sv}
                    </p>

                    {sources ? (
                      <p className="mt-1 text-[10px] leading-5 text-slate-500">
                        {ui.from} {sources}
                      </p>
                    ) : null}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
