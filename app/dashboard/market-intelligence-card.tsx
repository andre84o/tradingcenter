import { SAGE, Chip } from "./sage-ui";

type MarketIntelligenceEvent = {
  headline?: string;
  source?: string;
  category?: string;
  severity?: string;
  impact?: string;
  event_time?: string | null;
};

export type MarketIntelligenceSnapshot = {
  id: string;
  schema_version: string;
  observed_at: string;
  available_at: string;
  snapshot_fingerprint: string;
  freshness_seconds?: number | null;
  is_fresh?: boolean;
  source_manifest?: Array<Record<string, unknown>>;
  news_context?: {
    market_regime?: string;
    event_risk?: number | string | null;
    event_risk_level?: string;
    events?: MarketIntelligenceEvent[];
  };
  macro_context?: {
    provider?: string;
    point_in_time?: boolean;
    available?: boolean;
    partial?: boolean;
    series_count?: number;
    vintage_date?: string;
  };
};

function pct(value: number | string | null | undefined) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? `${(parsed * 100).toFixed(0)}%` : "—";
}

function age(value: number | null | undefined) {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  if (value < 60) return `${Math.round(value)}s`;
  if (value < 3600) return `${Math.round(value / 60)}m`;
  return `${(value / 3600).toFixed(1)}h`;
}

function dateTime(value: string | null | undefined) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    timeZone: "UTC",
  }).format(new Date(value));
}

export function MarketIntelligenceCard({
  snapshot,
}: {
  snapshot: MarketIntelligenceSnapshot;
}) {
  const news = snapshot.news_context ?? {};
  const macro = snapshot.macro_context ?? {};
  const events = news.events ?? [];
  const sources = snapshot.source_manifest?.length ?? 0;

  return (
    <section className="mt-4">
      <article className="glass-panel p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="eyebrow">Market intelligence</p>
            <h3 className="mt-0.5 text-base font-semibold text-slate-800">
              Persisted snapshot
            </h3>
            <p className="mt-1 text-xs text-slate-500">
              Read-only event and point-in-time macro context used by Intelligence.
            </p>
          </div>
          <Chip tone={snapshot.is_fresh ? "pos" : "warn"}>
            {snapshot.is_fresh ? "Fresh" : "Stale"} · {age(snapshot.freshness_seconds)}
          </Chip>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
          {[
            {
              label: "Regime",
              value: String(news.market_regime ?? "neutral").replaceAll("_", " "),
            },
            {
              label: "Event risk",
              value: `${String(news.event_risk_level ?? "none")} · ${pct(news.event_risk)}`,
            },
            {
              label: "Events",
              value: events.length,
            },
            {
              label: "Macro series",
              value: macro.series_count ?? 0,
            },
            {
              label: "Sources",
              value: sources,
            },
          ].map((item) => (
            <div
              key={item.label}
              className="rounded-xl border border-slate-200 p-3"
              style={{ background: SAGE.SURFACE_ALT }}
            >
              <p className="text-xs uppercase tracking-[0.12em] text-slate-500">
                {item.label}
              </p>
              <p className="mt-1 break-words text-sm font-semibold capitalize text-slate-800 tabular-nums">
                {item.value}
              </p>
            </div>
          ))}
        </div>

        {events.length > 0 && (
          <div className="mt-3 grid gap-2 lg:grid-cols-2">
            {events.slice(0, 4).map((event, index) => (
              <div
                key={`${event.headline ?? "event"}-${index}`}
                className="rounded-xl border border-slate-200 p-3"
                style={{ background: SAGE.SURFACE_ALT }}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <Chip tone="accent">{event.category ?? "event"}</Chip>
                  <Chip
                    tone={
                      (event.impact ?? "neutral") === "bullish"
                        ? "pos"
                        : (event.impact ?? "neutral") === "bearish"
                          ? "neg"
                          : "neutral"
                    }
                  >
                    {event.severity ?? "—"} · {event.impact ?? "neutral"}
                  </Chip>
                </div>
                <p className="mt-1.5 text-xs font-medium text-slate-700">
                  {event.headline ?? "Untitled market event"}
                </p>
                <p className="mt-1 text-xs text-slate-500 tabular-nums">
                  {event.source ?? "unknown"} · {dateTime(event.event_time)}
                </p>
              </div>
            ))}
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3 text-xs text-slate-500">
          <span suppressHydrationWarning>
            Observed {dateTime(snapshot.observed_at)} UTC
          </span>
          <span className="font-mono tabular-nums">
            {snapshot.snapshot_fingerprint.slice(0, 12)}
          </span>
        </div>
      </article>
    </section>
  );
}
