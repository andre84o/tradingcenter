"use client";

import { useEffect, useMemo, useState } from "react";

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
      decision: 0,
      definition: 1,
      internal: 2,
      working: 3,
      done: 4,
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

  const summaryCards = [
    {
      label: ui.summary.needsDefinition,
      value: summary.needs_definition,
      state: "definition" as const,
    },
    {
      label: ui.summary.needsDecision,
      value: summary.needs_decision,
      state: "decision" as const,
    },
    {
      label: ui.summary.systemWorking,
      value: summary.system_working,
      state: "working" as const,
    },
    {
      label: ui.summary.internalError,
      value: summary.internal_error,
      state: "internal" as const,
    },
    {
      label: ui.summary.done,
      value: summary.done,
      state: "done" as const,
    },
  ];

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
              className="rounded-xl border border-white/[0.10] bg-white/[0.04] px-3 py-2 text-xs font-medium text-slate-300 transition hover:bg-white/[0.07] hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              {loading ? ui.refreshing : ui.refresh}
            </button>
          </div>
        </div>

        <div className="grid gap-2 p-4 sm:grid-cols-2 xl:grid-cols-5 sm:p-5">
          {summaryCards.map((card) => {
            const style = stateClasses(card.state);
            return (
              <div
                key={card.state}
                className={`rounded-2xl border px-4 py-3 ${style.border} ${style.bg}`}
              >
                <p
                  className={`text-[10px] font-semibold uppercase tracking-[0.14em] ${style.label}`}
                >
                  {card.label}
                </p>
                <p
                  className={`mt-1 text-2xl font-bold tabular-nums ${style.count}`}
                >
                  {card.value}
                </p>
              </div>
            );
          })}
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
        <div className="space-y-3">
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
                    className={`mt-2 h-2 w-2 shrink-0 rounded-full ${style.dot}`}
                    aria-hidden="true"
                  />

                  <div className="min-w-0 flex-1">
                    <h3 className="text-sm font-semibold text-white">
                      {capabilityTitle(notice)}
                    </h3>

                    <p className="mt-1 text-xs text-slate-400">
                      {ruleUsage(count)}
                    </p>

                    <p className="mt-3 text-sm leading-6 text-slate-100">
                      {notice.message_sv}
                    </p>

                    {sources ? (
                      <p className="mt-3 text-xs leading-5 text-slate-400">
                        <span className="font-medium text-slate-300">
                          {(notice.source_labels?.length ?? 0) > 1
                            ? ui.sources
                            : ui.source}
                        </span>{" "}
                        {sources}
                      </p>
                    ) : null}

                    <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-white/[0.06] pt-3">
                      <p className="text-[11px] text-slate-400">
                        <span className="font-medium text-slate-300">
                          {ui.status}
                        </span>{" "}
                        <span className={style.label}>
                          {stateLabel(notice.state)}
                        </span>
                      </p>

                      {notice.updated_at ? (
                        <span
                          suppressHydrationWarning
                          className="text-[11px] tabular-nums text-slate-500"
                        >
                          {formattedTime(notice.updated_at)}
                        </span>
                      ) : null}
                    </div>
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
