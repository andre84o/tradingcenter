"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";
import { SAGE, Chip, type Tone } from "@/app/dashboard/sage-ui";

type ChallengerSummary = {
  id: string;
  created_at: string;
  source_kind: string;
  lineage: string;
  strategy_version: string;
  strategy_type: string;
  parent_champion_version?: string | null;
  current_status:
    | "draft"
    | "validating"
    | "validated"
    | "eligible"
    | "shadow"
    | "shadow_completed"
    | "deferred"
    | "invalidated"
    | "rejected"
    | "promoted"
    | "archived";
  latest_event_at?: string | null;
  linked_experiment_count: number;
  shadow_run_count: number;
};

type ChallengerEvent = {
  id: number;
  event_type: string;
  reason_code?: string | null;
  reason_details: Record<string, unknown>;
  source: string;
  created_at: string;
};

type ResearchExperiment = {
  research_experiment_id: string;
  name: string;
  experiment_type: string;
  status: string;
  symbol: string;
  strategy_version?: string | null;
  purpose: string;
  created_at: string;
};

type ShadowResult = {
  evaluator_version: string;
  champion_metrics: Record<string, unknown>;
  challenger_metrics: Record<string, unknown>;
  comparison_metrics: Record<string, unknown>;
  created_at: string;
};

type ShadowRun = {
  id: string;
  created_at: string;
  execution_authority: boolean;
  champion_strategy_version: string;
  challenger_strategy_version: string;
  current_status: string;
  latest_event_at?: string | null;
  observation_count: number;
  config_snapshot: Record<string, unknown>;
  latest_result?: ShadowResult | null;
};

type PromotionGateDecision = {
  id: number;
  policy_version: string;
  decision: "PROMOTED" | "REJECTED" | "DEFERRED" | "INVALIDATED";
  reason_code: string;
  primary_reason_code?: string | null;
  reason_codes?: string[];
  reason_details?: Record<string, unknown>;
  next_evaluation_condition?: Record<string, unknown>;
  evaluation_sequence_number?: number;
  previous_evaluation_id?: number | null;
  promotion_evidence_snapshot_id?: number | null;
  execution_authority: boolean;
  policy_snapshot: Record<string, unknown>;
  metrics_snapshot: Record<string, unknown>;
  provenance: Record<string, unknown>;
  created_at: string;
};

type ChallengerDetail = ChallengerSummary & {
  strategy_version_id: string;
  source_candidate_id?: string | null;
  source_learning_analysis_run_id?: string | null;
  config_snapshot: Record<string, unknown>;
  hypothesis: Record<string, unknown>;
  provenance: Record<string, unknown>;
  events: ChallengerEvent[];
  research_experiments: ResearchExperiment[];
  paper_shadow_runs: ShadowRun[];
  promotion_gate_decisions: PromotionGateDecision[];
};

type ChampionHistory = {
  id: number;
  action: string;
  strategy_version: string;
  lineage: string;
  previous_champion_version?: string | null;
  challenger_id?: string | null;
  reason_code?: string | null;
  created_at: string;
};

function dateTime(value?: string | null) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(new Date(value));
}

function shortId(value?: string | null) {
  return value ? value.slice(0, 8) : "—";
}

function statusTone(status: string): Tone {
  if (status === "promoted" || status === "eligible") return "pos";
  if (status === "rejected" || status === "archived") return "neg";
  if (
    status.includes("shadow") ||
    status === "validating" ||
    status === "deferred" ||
    status === "invalidated"
  )
    return "warn";
  return "accent";
}

function statusDotColor(status: string) {
  if (status === "promoted" || status === "eligible") return SAGE.POS;
  if (status === "rejected" || status === "archived") return SAGE.NEG;
  if (
    status.includes("shadow") ||
    status === "validating" ||
    status === "deferred" ||
    status === "invalidated"
  )
    return SAGE.AMBER;
  return SAGE.ACCENT;
}

function eventDotColor(eventType: string) {
  if (eventType.includes("promot")) return SAGE.POS;
  if (eventType.includes("reject") || eventType.includes("invalid")) return SAGE.NEG;
  if (eventType.includes("shadow")) return SAGE.AMBER;
  if (eventType.includes("valid")) return SAGE.ACCENT;
  return "#94a3b8";
}

function metric(source: Record<string, unknown> | undefined, key: string) {
  const value = source?.[key];
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
}

// Module-level cache — persists across navigations
let challengerCache: {
  challengers: ChallengerSummary[];
  history: ChampionHistory[];
} | null = null;

export function ChallengerHistorySection({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);
  const [challengers, setChallengers] = useState<ChallengerSummary[]>(challengerCache?.challengers ?? []);
  const [history, setHistory] = useState<ChampionHistory[]>(challengerCache?.history ?? []);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ChallengerDetail | null>(null);
  const [loading, setLoading] = useState(!challengerCache);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");

  async function loadDetail(id: string) {
    setDetailLoading(true);
    const token = await requireAccessToken(supabase, "Authentication session unavailable");
    const response = await fetch(apiUrl + "/v1/research/challengers/" + id, {
      headers: { Authorization: "Bearer " + token },
      cache: "no-store",
    });
    if (!response.ok) throw new Error("Could not load challenger detail");
    setDetail((await response.json()) as ChallengerDetail);
    setDetailLoading(false);
  }

  useEffect(() => {
    let cancelled = false;
    async function load() {
      if (!apiUrl) throw new Error("Trading API URL is not configured");
      const silent = !!challengerCache;
      if (!silent) setLoading(true);
      const token = await requireAccessToken(supabase, "Authentication session unavailable");
      const [challengersResponse, historyResponse] = await Promise.all([
        fetch(apiUrl + "/v1/research/challengers?limit=100", {
          headers: { Authorization: "Bearer " + token },
          cache: "no-store",
        }),
        fetch(apiUrl + "/v1/research/champion-history?limit=100", {
          headers: { Authorization: "Bearer " + token },
          cache: "no-store",
        }),
      ]);
      if (!challengersResponse.ok || !historyResponse.ok)
        throw new Error("Could not load challenger registry");
      const challengersPayload = (await challengersResponse.json()) as { challengers: ChallengerSummary[] };
      const historyPayload = (await historyResponse.json()) as { history: ChampionHistory[] };
      if (cancelled) return;
      const items = challengersPayload.challengers ?? [];
      const nextHistory = historyPayload.history ?? [];
      challengerCache = { challengers: items, history: nextHistory };
      setChallengers(items);
      setHistory(nextHistory);
      setLoading(false);
      if (items[0]?.id) {
        setSelectedId(items[0].id);
        await loadDetail(items[0].id);
      }
    }
    load().catch((reason) => {
      if (!cancelled) {
        setLoading(false);
        setDetailLoading(false);
        setError(reason instanceof Error ? reason.message : "Challenger registry unavailable");
      }
    });
    return () => { cancelled = true; };
  }, [apiUrl, supabase]);

  if (loading) {
    return (
      <div className="rounded-2xl border p-6 text-sm text-slate-600" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>{t.challenger.status.loading}</div>
    );
  }

  if (error) {
    return (
      <div className="rounded-2xl border px-4 py-3 text-sm" style={{ background: "#f6e8e8", borderColor: "#e9cccc", color: SAGE.NEG }}>
        {error}
      </div>
    );
  }

  const currentChampion = history[0] ?? null;

  if (challengers.length === 0) {
    return (
      <div className="space-y-4">
        <div className="rounded-2xl border p-6" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
          <p className="eyebrow">{t.challenger.observationOnly}</p>
          <h2 className="mt-1 text-lg font-semibold tracking-tight text-slate-800">{t.challenger.observationTitle}</h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600">{t.challenger.observationBody}</p>
          <div className="mt-5 flex flex-wrap gap-2">
            {t.challenger.detail.pipelineSteps.map((step, i) => (
              <div key={step} className="flex items-center gap-2.5 rounded-xl border bg-white px-4 py-3" style={{ borderColor: SAGE.BORDER }}>
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-xs font-bold" style={{ background: "#e2f1ea", color: SAGE.ACCENT }}>{i + 1}</span>
                <span className="text-sm font-medium text-slate-800">{step}</span>
              </div>
            ))}
          </div>
        </div>
        {currentChampion && <ChampionBanner champion={currentChampion} />}
        {history.length > 0 && <ChampionHistoryTable history={history} />}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Header row */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="eyebrow">{t.challenger.eyebrow}</p>
          <h2 className="mt-0.5 text-lg font-semibold tracking-tight text-slate-800">{t.challenger.title}</h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {currentChampion && (
            <div className="flex items-center gap-2 rounded-xl border px-3 py-2" style={{ background: "#e4f0ea", borderColor: "#cfe4d9" }}>
              <span className="h-1.5 w-1.5 rounded-full" style={{ background: SAGE.POS }} />
              <span className="text-xs font-semibold" style={{ color: SAGE.POS }}>{currentChampion.strategy_version}</span>
              <span className="text-xs text-slate-600">{currentChampion.lineage}</span>
            </div>
          )}
          <div className="rounded-xl border px-3 py-2 text-xs" style={{ background: "#f7f0df", borderColor: "#ece0c0", color: SAGE.AMBER }}>
            {t.challenger.executionDisabled}
          </div>
        </div>
      </div>

      {/* Main layout: left list + right detail */}
      <div className="flex gap-4 min-h-0">
        {/* Left: Challenger list */}
        <aside className="w-56 shrink-0 self-start rounded-2xl border p-2" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
          <p className="px-2 pb-2 pt-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
            {t.challenger.detail.challengers} ({challengers.length})
          </p>
          <div className="space-y-0.5">
            {challengers.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setSelectedId(item.id);
                  loadDetail(item.id).catch((reason) => {
                    setDetailLoading(false);
                    setError(reason instanceof Error ? reason.message : "Challenger detail unavailable");
                  });
                }}
                className={
                  "flex w-full items-center gap-2.5 rounded-xl border px-2.5 py-2.5 text-left transition-all " +
                  (selectedId === item.id
                    ? "border-emerald-200 bg-emerald-50"
                    : "border-transparent hover:bg-slate-50")
                }
              >
                <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: statusDotColor(item.current_status) }} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-medium text-slate-800">{item.strategy_version}</p>
                  <p className="truncate text-xs text-slate-500">{item.lineage}</p>
                </div>
              </button>
            ))}
          </div>
        </aside>

        {/* Right: Detail panel */}
        <div className="min-w-0 flex-1">
          {detailLoading || !detail ? (
            <div className="rounded-2xl border p-6 text-sm text-slate-600" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
              {t.challenger.detail.loadingProvenance}
            </div>
          ) : (
            <div className="space-y-4">
              {/* Detail header */}
              <div className="rounded-2xl border p-4" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Chip tone={statusTone(detail.current_status)}>
                        {detail.current_status.replaceAll("_", " ")}
                      </Chip>
                      <span className="text-xs text-slate-500">{detail.source_kind.replaceAll("_", " ")}</span>
                    </div>
                    <h3 className="mt-2 text-base font-semibold text-slate-800">{detail.strategy_version}</h3>
                    <p className="text-sm text-slate-600">{detail.lineage} · {detail.strategy_type}</p>
                  </div>
                  <div className="shrink-0 text-right text-xs text-slate-500">
                    <p>#{shortId(detail.id)}</p>
                    <p className="mt-0.5">{dateTime(detail.created_at)}</p>
                  </div>
                </div>
                <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <Metric label={t.challenger.detail.parentChampion} value={detail.parent_champion_version ?? "none"} />
                  <Metric label={t.challenger.detail.experiments} value={detail.linked_experiment_count} />
                  <Metric label={t.challenger.detail.shadowRuns} value={detail.shadow_run_count} />
                  <Metric label={t.challenger.detail.latestEvent} value={dateTime(detail.latest_event_at)} />
                </div>
              </div>

              {/* Two-column: timeline + right panel */}
              <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
                {/* Timeline + experiments */}
                <div className="overflow-hidden rounded-2xl border" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
                  <SectionHeader eyebrow={t.challenger.detail.lifecycleEyebrow} title={t.challenger.detail.lifecycleTitle} />
                  <LifecycleTimeline events={detail.events} />
                  {detail.research_experiments.length > 0 && (
                    <>
                      <div className="border-t" style={{ borderColor: SAGE.BORDER }} />
                      <SectionHeader eyebrow={t.challenger.detail.provenanceEyebrow} title={t.challenger.detail.provenanceTitle} />
                      <ExperimentsTable experiments={detail.research_experiments} />
                    </>
                  )}
                </div>

                {/* Shadow runs + Promotion gate */}
                <div className="space-y-4">
                  <div className="overflow-hidden rounded-2xl border" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
                    <SectionHeader eyebrow={t.challenger.detail.shadowEyebrow} title={t.challenger.detail.shadowTitle} />
                    {detail.paper_shadow_runs.length === 0 ? (
                      <EmptyText text={t.challenger.detail.noShadowRuns} />
                    ) : (
                      <div className="divide-y divide-slate-200">
                        {detail.paper_shadow_runs.map((run) => (
                          <ShadowRunCard key={run.id} run={run} />
                        ))}
                      </div>
                    )}
                  </div>

                  <PromotionGatePanel decisions={detail.promotion_gate_decisions} />
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Champion history */}
      <ChampionHistoryTable history={history} />
    </div>
  );
}

function ChampionBanner({ champion }: { champion: ChampionHistory }) {
  const t = useT();
  return (
    <div className="flex items-center justify-between gap-4 rounded-2xl border px-5 py-4" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
      <div className="flex items-center gap-3">
        <span className="h-2 w-2 rounded-full" style={{ background: SAGE.POS }} />
        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">{t.challenger.detail.currentChampionEyebrow}</p>
          <p className="mt-0.5 text-sm font-semibold text-slate-800">{champion.strategy_version}</p>
          <p className="text-xs text-slate-600">{champion.lineage}</p>
        </div>
      </div>
      <div className="text-right text-xs text-slate-500">
        <p>{t.challenger.detail.currentChampionAction} {champion.action}</p>
        <p className="mt-0.5">{dateTime(champion.created_at)}</p>
      </div>
    </div>
  );
}

function LifecycleTimeline({ events }: { events: ChallengerEvent[] }) {
  if (events.length === 0) return <EmptyText text="No lifecycle events" />;
  return (
    <div className="relative px-5 py-4">
      <div className="absolute left-[28px] top-6 bottom-6 w-px" style={{ background: SAGE.BORDER }} />
      <div className="space-y-1">
        {events.map((event) => (
          <div key={event.id} className="flex gap-4">
            <div className="relative z-10 mt-1.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full" style={{ background: SAGE.SURFACE }}>
              <div className="h-2 w-2 rounded-full" style={{ background: eventDotColor(event.event_type) }} />
            </div>
            <div className="min-w-0 flex-1 pb-4 last:pb-0">
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm font-medium text-slate-800">{event.event_type.replaceAll("_", " ")}</p>
                <span className="shrink-0 text-xs text-slate-500 whitespace-nowrap">{dateTime(event.created_at)}</span>
              </div>
              <p className="mt-0.5 text-xs text-slate-600">
                {event.source}
                {event.reason_code ? ` · ${event.reason_code.replaceAll("_", " ")}` : ""}
              </p>
              {Object.keys(event.reason_details ?? {}).length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {Object.entries(event.reason_details).slice(0, 5).map(([k, v]) => (
                    <span key={k} className="rounded-lg border px-2 py-0.5 text-xs text-slate-600" style={{ background: "#ffffff", borderColor: SAGE.BORDER }}>
                      <span className="text-slate-500">{k.replaceAll("_", " ")}:</span> {String(v)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ExperimentsTable({ experiments }: { experiments: ResearchExperiment[] }) {
  return (
    <div className="divide-y divide-slate-200 px-1 py-2">
      {experiments.map((exp) => (
        <div key={exp.research_experiment_id} className="flex items-center justify-between gap-3 px-4 py-2.5">
          <div className="min-w-0">
            <p className="truncate text-xs font-medium text-slate-800">{exp.name}</p>
            <p className="text-xs text-slate-500">{exp.purpose.replaceAll("_", " ")} · {exp.symbol}</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <span className="text-xs text-slate-500">{exp.strategy_version ?? "—"}</span>
            <Chip tone="neutral">{exp.status}</Chip>
          </div>
        </div>
      ))}
    </div>
  );
}

function ShadowRunCard({ run }: { run: ShadowRun }) {
  const t = useT();
  const targetRaw = run.config_snapshot?.min_observations;
  const target = typeof targetRaw === "number" ? targetRaw : Number(targetRaw ?? 192) || 192;
  const observations = run.observation_count ?? 0;
  const progress = Math.min(100, Math.max(0, (observations / Math.max(1, target)) * 100));
  const result = run.latest_result;

  return (
    <div className="p-4">
      <div className="mb-3 flex items-center justify-between gap-2">
        <Chip tone="neutral">{run.current_status}</Chip>
        <span className="text-xs text-slate-500">{dateTime(run.created_at)}</span>
      </div>

      <div className="mb-3">
        <div className="mb-1 flex items-center justify-between text-xs">
          <span className="text-slate-600">{t.challenger.detail.shadowProgress}</span>
          <span className="font-semibold tabular-nums text-slate-800">{observations} / {target}</span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full" style={{ background: SAGE.SURFACE_ALT }}>
          <div className="h-full rounded-full transition-[width]" style={{ width: `${progress}%`, background: SAGE.ACCENT }} />
        </div>
      </div>

      {result && (
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-xl border bg-white p-2.5" style={{ borderColor: SAGE.BORDER }}>
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Champion</p>
            <p className="mb-2 truncate text-xs text-slate-600">{run.champion_strategy_version}</p>
            <div className="space-y-1">
              <div className="flex justify-between text-xs">
                <span className="text-slate-500">Quality</span>
                <span className="font-medium tabular-nums text-slate-800">{metric(result.champion_metrics, "mean_action_quality_pct")}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-slate-500">Positive</span>
                <span className="font-medium tabular-nums text-slate-800">{metric(result.champion_metrics, "positive_action_rate_pct")}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-slate-500">Signals</span>
                <span className="font-medium tabular-nums text-slate-800">{metric(result.champion_metrics, "actionable_signals")}</span>
              </div>
            </div>
          </div>
          <div className="rounded-xl border p-2.5" style={{ background: "#e2f1ea", borderColor: "#cfe4d9" }}>
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide" style={{ color: SAGE.ACCENT }}>Challenger</p>
            <p className="mb-2 truncate text-xs text-slate-600">{run.challenger_strategy_version}</p>
            <div className="space-y-1">
              <div className="flex justify-between text-xs">
                <span className="text-slate-500">Quality</span>
                <span className="font-medium tabular-nums text-slate-800">{metric(result.challenger_metrics, "mean_action_quality_pct")}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-slate-500">Positive</span>
                <span className="font-medium tabular-nums text-slate-800">{metric(result.challenger_metrics, "positive_action_rate_pct")}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-slate-500">Signals</span>
                <span className="font-medium tabular-nums text-slate-800">{metric(result.challenger_metrics, "actionable_signals")}</span>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function PromotionGatePanel({ decisions }: { decisions: PromotionGateDecision[] }) {
  const t = useT();
  return (
    <div className="overflow-hidden rounded-2xl border" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
      <SectionHeader eyebrow={t.challenger.detail.promotionEyebrow} title={t.challenger.detail.promotionTitle} />
      {decisions.length === 0 ? (
        <EmptyText text={t.challenger.detail.noPromotionDecision} />
      ) : (
        <div className="divide-y divide-slate-200">
          {decisions.map((decision) => {
            const checks =
              (decision.provenance?.policy_result as { checks?: Record<string, unknown> } | undefined)?.checks ?? {};
            return (
              <div key={decision.id} className="p-4">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <Chip tone={
                      decision.decision === "PROMOTED"
                        ? "pos"
                        : decision.decision === "REJECTED"
                          ? "neg"
                          : "warn"
                    }>
                      {decision.decision}
                    </Chip>
                    <p className="mt-2 text-xs font-medium text-slate-800">
                      {(decision.primary_reason_code ?? decision.reason_code).replaceAll("_", " ")}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {decision.evaluation_sequence_number ? `#${decision.evaluation_sequence_number} · ` : ""}
                      {decision.policy_version}
                    </p>
                  </div>
                  <span className="shrink-0 text-xs text-slate-500 whitespace-nowrap">{dateTime(decision.created_at)}</span>
                </div>

                {Object.keys(checks).length > 0 && (
                  <div className="mt-3 grid grid-cols-2 gap-1.5">
                    {Object.entries(checks).slice(0, 6).map(([k, v]) => (
                      <div key={k} className="rounded-lg border bg-white px-2.5 py-2" style={{ borderColor: SAGE.BORDER }}>
                        <p className="text-xs uppercase tracking-wide text-slate-500">{k.replaceAll("_", " ")}</p>
                        <p className="mt-0.5 text-xs font-medium text-slate-700">
                          {typeof v === "object" ? JSON.stringify(v) : String(v)}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function ChampionHistoryTable({ history }: { history: ChampionHistory[] }) {
  const t = useT();
  return (
    <div className="overflow-hidden rounded-2xl border" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
      <SectionHeader eyebrow={t.challenger.detail.rollbackEyebrow} title={t.challenger.detail.rollbackTitle} />
      {history.length === 0 ? (
        <EmptyText text={t.challenger.detail.noChampionHistory} />
      ) : (
        <>
          <div className="hidden overflow-x-auto sm:block">
            <table className="w-full text-left text-xs">
              <thead className="bg-white">
                <tr>
                  {[
                    t.challenger.detail.championHistoryCols.action,
                    t.challenger.detail.championHistoryCols.champion,
                    t.challenger.detail.championHistoryCols.previous,
                    t.challenger.detail.championHistoryCols.lineage,
                    t.challenger.detail.championHistoryCols.reason,
                    t.challenger.detail.championHistoryCols.time,
                  ].map((h) => (
                    <th key={h} className="px-4 py-3 text-xs font-semibold uppercase tracking-wide text-slate-500">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {history.map((row) => (
                  <tr key={row.id} className="transition-colors hover:bg-slate-50">
                    <td className="px-4 py-3 text-slate-600">{row.action}</td>
                    <td className="px-4 py-3 font-medium text-slate-800">{row.strategy_version}</td>
                    <td className="px-4 py-3 text-slate-600">{row.previous_champion_version ?? "—"}</td>
                    <td className="px-4 py-3 text-slate-600">{row.lineage}</td>
                    <td className="px-4 py-3 text-slate-600">{row.reason_code?.replaceAll("_", " ") ?? "—"}</td>
                    <td className="px-4 py-3 text-slate-500">{dateTime(row.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="divide-y divide-slate-200 sm:hidden">
            {history.map((row) => (
              <div key={row.id} className="px-4 py-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-semibold text-slate-800">{row.strategy_version}</span>
                  <span suppressHydrationWarning className="shrink-0 text-xs text-slate-500">{dateTime(row.created_at)}</span>
                </div>
                <p className="mt-0.5 text-xs text-slate-600">
                  {row.action} · {row.lineage} · {row.reason_code?.replaceAll("_", " ") ?? "—"}
                </p>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-xl border bg-white p-3" style={{ borderColor: SAGE.BORDER }}>
      <p className="text-xs uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1 break-words text-xs font-semibold text-slate-800">{value}</p>
    </div>
  );
}

function SectionHeader({ eyebrow, title }: { eyebrow: string; title: string }) {
  return (
    <div className="border-b px-4 py-3" style={{ borderColor: SAGE.BORDER }}>
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">{eyebrow}</p>
      <p className="mt-0.5 text-sm font-semibold text-slate-800">{title}</p>
    </div>
  );
}

function EmptyText({ text }: { text: string }) {
  return <div className="px-4 py-5 text-xs text-slate-600">{text}</div>;
}
