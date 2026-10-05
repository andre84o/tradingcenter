"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { useT } from "@/app/i18n/useT";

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

function statusClass(status: string) {
  if (status === "promoted" || status === "eligible") {
    return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  }
  if (status === "rejected" || status === "archived") {
    return "border-rose-300/20 bg-rose-300/[0.08] text-rose-100";
  }
  if (
    status.includes("shadow") ||
    status === "validating" ||
    status === "deferred" ||
    status === "invalidated"
  ) {
    return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
  }
  return "border-cyan-300/20 bg-cyan-300/[0.08] text-cyan-100";
}

function metric(
  source: Record<string, unknown> | undefined,
  key: string,
) {
  const value = source?.[key];
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  return String(value);
}

// Module-level cache — persists across navigations
let challengerCache: {
  challengers: ChallengerSummary[];
  history: ChampionHistory[];
} | null = null;

export function ChallengerHistorySection({
  apiUrl,
}: {
  apiUrl: string;
}) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);
  const [challengers, setChallengers] = useState<ChallengerSummary[]>(challengerCache?.challengers ?? []);
  const [history, setHistory] = useState<ChampionHistory[]>(challengerCache?.history ?? []);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ChallengerDetail | null>(null);
  const [loading, setLoading] = useState(!challengerCache);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");

  async function accessToken() {
    const {
      data: { session },
    } = await supabase.auth.getSession();
    if (!session?.access_token) {
      throw new Error("Authentication session unavailable");
    }
    return session.access_token;
  }

  async function loadDetail(id: string) {
    setDetailLoading(true);
    const token = await accessToken();
    const response = await fetch(
      apiUrl + "/v1/research/challengers/" + id,
      {
        headers: { Authorization: "Bearer " + token },
        cache: "no-store",
      },
    );
    if (!response.ok) {
      throw new Error("Could not load challenger detail");
    }
    setDetail((await response.json()) as ChallengerDetail);
    setDetailLoading(false);
  }

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (!apiUrl) {
        throw new Error("Trading API URL is not configured");
      }
      const silent = !!challengerCache;
      if (!silent) setLoading(true);
      const token = await accessToken();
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
      if (!challengersResponse.ok || !historyResponse.ok) {
        throw new Error("Could not load challenger registry");
      }
      const challengersPayload = (await challengersResponse.json()) as {
        challengers: ChallengerSummary[];
      };
      const historyPayload = (await historyResponse.json()) as {
        history: ChampionHistory[];
      };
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
        setError(
          reason instanceof Error
            ? reason.message
            : "Challenger registry unavailable",
        );
      }
    });

    return () => {
      cancelled = true;
    };
  }, [apiUrl, supabase]);

  if (loading) {
    return (
      <div className="glass-panel p-6 text-xs text-slate-300 sm:text-sm">
        {t.challenger.status.loading}
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-xs text-rose-100 sm:text-sm">
        {error}
      </div>
    );
  }

  if (challengers.length === 0) {
    return (
      <div className="space-y-4">
        <div className="glass-panel p-6">
          <p className="eyebrow">{t.challenger.observationOnly}</p>
          <h2 className="mt-1 text-base font-semibold text-white sm:text-xl">
            {t.challenger.observationTitle}
          </h2>
          <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-300 sm:text-sm sm:leading-6">
            {t.challenger.observationBody}
          </p>
          <div className="mt-5 grid gap-2 sm:grid-cols-5">
            {t.challenger.detail.pipelineSteps.map((step, index) => (
              <div
                key={step}
                className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4"
              >
                <p className="text-[10px] font-semibold tracking-[0.14em] text-cyan-200">
                  {String(index + 1).padStart(2, "0")}
                </p>
                <p className="mt-2 text-xs font-medium text-white sm:text-sm">{step}</p>
              </div>
            ))}
          </div>
        </div>

        <CurrentChampionCard history={history} />
        {history.length > 0 ? (
          <ChampionHistoryTable history={history} />
        ) : null}
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="glass-panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="eyebrow">{t.challenger.eyebrow}</p>
            <h2 className="mt-1 text-base font-semibold text-white sm:text-xl">
              {t.challenger.title}
            </h2>
            <p className="mt-1 max-w-3xl text-xs leading-5 text-slate-300 sm:text-sm sm:leading-6">
              {t.challenger.description}
            </p>
          </div>
          <div className="rounded-xl border border-amber-300/15 bg-amber-300/[0.05] px-3 py-2 text-xs text-amber-100">
            {t.challenger.executionDisabled}
          </div>
        </div>
      </div>

      <CurrentChampionCard history={history} />

      <div className="grid gap-5 lg:grid-cols-[330px_minmax(0,1fr)]">
        <aside className="glass-panel h-fit p-3">
          <p className="px-2 pb-3 pt-1 text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
            {t.challenger.detail.challengers}
          </p>
          <div className="space-y-2">
            {challengers.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setSelectedId(item.id);
                  loadDetail(item.id).catch((reason) => {
                    setDetailLoading(false);
                    setError(
                      reason instanceof Error
                        ? reason.message
                        : "Challenger detail unavailable",
                    );
                  });
                }}
                className={
                  "w-full rounded-2xl border p-3 text-left transition " +
                  (selectedId === item.id
                    ? "border-cyan-300/20 bg-cyan-300/[0.07]"
                    : "border-white/[0.07] bg-white/[0.025] hover:bg-white/[0.045]")
                }
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate text-xs font-semibold text-white sm:text-sm">
                      {item.strategy_version}
                    </p>
                    <p className="mt-1 text-xs text-slate-300">
                      {item.lineage}
                    </p>
                  </div>
                  <span
                    className={
                      "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                      statusClass(item.current_status)
                    }
                  >
                    {item.current_status.replaceAll("_", " ")}
                  </span>
                </div>
                <div className="mt-3 flex justify-between text-[11px] text-slate-400">
                  <span>{item.linked_experiment_count} {t.challenger.detail.experimentCount}</span>
                  <span>{item.shadow_run_count} {t.challenger.detail.shadowRunCount}</span>
                </div>
              </button>
            ))}
          </div>
        </aside>

        <div className="min-w-0 space-y-4">
          {detailLoading || !detail ? (
            <div className="glass-panel p-6 text-xs text-slate-300 sm:text-sm">
              {t.challenger.detail.loadingProvenance}
            </div>
          ) : (
            <>
              <div className="glass-panel p-5">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={
                          "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                          statusClass(detail.current_status)
                        }
                      >
                        {detail.current_status.replaceAll("_", " ")}
                      </span>
                      <span className="text-xs text-slate-400">
                        {detail.source_kind.replaceAll("_", " ")}
                      </span>
                    </div>
                    <h3 className="mt-2 text-base font-semibold text-white sm:text-xl">
                      {detail.strategy_version}
                    </h3>
                    <p className="mt-1 text-xs text-slate-300 sm:text-sm">
                      {detail.lineage} · {detail.strategy_type}
                    </p>
                  </div>
                  <div className="text-right text-xs text-slate-400">
                    <p>Challenger {shortId(detail.id)}</p>
                    <p className="mt-1">{dateTime(detail.created_at)}</p>
                  </div>
                </div>

                <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <Metric
                    label={t.challenger.detail.parentChampion}
                    value={detail.parent_champion_version ?? "none"}
                  />
                  <Metric
                    label={t.challenger.detail.experiments}
                    value={detail.linked_experiment_count}
                  />
                  <Metric
                    label={t.challenger.detail.shadowRuns}
                    value={detail.shadow_run_count}
                  />
                  <Metric
                    label={t.challenger.detail.latestEvent}
                    value={dateTime(detail.latest_event_at)}
                  />
                </div>
              </div>

              <div className="glass-panel overflow-hidden">
                <Header
                  eyebrow={t.challenger.detail.lifecycleEyebrow}
                  title={t.challenger.detail.lifecycleTitle}
                  body={t.challenger.detail.lifecycleBody}
                />
                <div className="divide-y divide-white/[0.06]">
                  {detail.events.map((event) => (
                    <div key={event.id} className="px-5 py-4">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <p className="text-xs font-medium text-white sm:text-sm">
                          {event.event_type.replaceAll("_", " ")}
                        </p>
                        <p className="text-xs text-slate-400">
                          {dateTime(event.created_at)}
                        </p>
                      </div>
                      <p className="mt-1 text-xs text-slate-400">
                        {t.challenger.detail.source} {event.source}
                        {event.reason_code
                          ? " · " + t.challenger.detail.reason + " " + event.reason_code.replaceAll("_", " ")
                          : ""}
                      </p>
                      {Object.keys(event.reason_details ?? {}).length > 0 ? (
                        <pre className="mt-3 overflow-x-auto whitespace-pre-wrap break-words rounded-xl border border-white/[0.06] bg-black/20 p-3 text-[11px] leading-5 text-slate-300">
                          {JSON.stringify(event.reason_details, null, 2)}
                        </pre>
                      ) : null}
                    </div>
                  ))}
                </div>
              </div>

              <div className="glass-panel overflow-hidden">
                <Header
                  eyebrow={t.challenger.detail.provenanceEyebrow}
                  title={t.challenger.detail.provenanceTitle}
                  body={t.challenger.detail.provenanceBody}
                />
                {detail.research_experiments.length === 0 ? (
                  <EmptyText text={t.challenger.detail.noExperiments} />
                ) : (
                  <>
                    <div className="hidden overflow-x-auto sm:block">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-white/[0.025] text-slate-300">
                          <tr>
                            {[t.challenger.detail.experimentCols.experiment, t.challenger.detail.experimentCols.purpose, t.challenger.detail.experimentCols.symbol, t.challenger.detail.experimentCols.status, t.challenger.detail.experimentCols.version].map((heading) => (
                              <th key={heading} className="px-4 py-3 font-medium">{heading}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06] text-slate-100">
                          {detail.research_experiments.map((row) => (
                            <tr key={row.research_experiment_id}>
                              <td className="px-4 py-3 font-medium text-white">{row.name}</td>
                              <td className="px-4 py-3">{row.purpose.replaceAll("_", " ")}</td>
                              <td className="px-4 py-3">{row.symbol}</td>
                              <td className="px-4 py-3">{row.status}</td>
                              <td className="px-4 py-3">{row.strategy_version ?? "—"}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="sm:hidden">
                      <div className="grid grid-cols-[1fr_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
                        <span>Experiment</span>
                        <span className="text-right">Status</span>
                      </div>
                      {detail.research_experiments.map((row) => (
                        <div key={row.research_experiment_id} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                          <div className="flex items-center justify-between gap-2 mb-1">
                            <span className="truncate text-[11px] font-semibold text-white">{row.name}</span>
                            <span className="shrink-0 text-[10px] text-slate-400">{row.status}</span>
                          </div>
                          <div className="text-[10px] text-slate-500">{row.purpose.replaceAll("_", " ")} · {row.symbol} · {row.strategy_version ?? "—"}</div>
                        </div>
                      ))}
                    </div>
                  </>
                )}
              </div>

              <div className="glass-panel overflow-hidden">
                <Header
                  eyebrow={t.challenger.detail.shadowEyebrow}
                  title={t.challenger.detail.shadowTitle}
                  body={t.challenger.detail.shadowBody}
                />
                {detail.paper_shadow_runs.length === 0 ? (
                  <EmptyText text={t.challenger.detail.noShadowRuns} />
                ) : (
                  <div className="divide-y divide-white/[0.06]">
                    {detail.paper_shadow_runs.map((run) => (
                      <ShadowRunCard key={run.id} run={run} />
                    ))}
                  </div>
                )}
              </div>

              <PromotionGatePanel
                decisions={detail.promotion_gate_decisions}
              />
            </>
          )}
        </div>
      </div>

      <ChampionHistoryTable history={history} />
    </div>
  );
}

function CurrentChampionCard({
  history,
}: {
  history: ChampionHistory[];
}) {
  const t = useT();
  const current = history[0];

  return (
    <div className="glass-panel p-5">
      <p className="eyebrow">{t.challenger.detail.currentChampionEyebrow}</p>
      {current ? (
        <div className="mt-2 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h3 className="text-base font-semibold text-white sm:text-xl">
              {current.strategy_version}
            </h3>
            <p className="mt-1 text-xs text-slate-300 sm:text-sm">{current.lineage}</p>
          </div>
          <div className="text-right text-xs text-slate-400">
            <p>{t.challenger.detail.currentChampionAction} {current.action}</p>
            <p className="mt-1">{dateTime(current.created_at)}</p>
          </div>
        </div>
      ) : (
        <p className="mt-2 text-xs text-slate-300 sm:text-sm">
          {t.challenger.detail.noCurrentChampion}
        </p>
      )}
    </div>
  );
}

function ShadowRunCard({ run }: { run: ShadowRun }) {
  const t = useT();
  const targetRaw = run.config_snapshot?.min_observations;
  const target =
    typeof targetRaw === "number"
      ? targetRaw
      : Number(targetRaw ?? 192) || 192;
  const observations = run.observation_count ?? 0;
  const progress = Math.min(
    100,
    Math.max(0, (observations / Math.max(1, target)) * 100),
  );
  const result = run.latest_result;

  return (
    <div className="px-5 py-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-xs font-medium text-white sm:text-sm">
            {run.champion_strategy_version} vs {run.challenger_strategy_version}
          </p>
          <p className="mt-1 text-[11px] text-slate-400 sm:text-xs">
            {run.current_status} · {t.challenger.detail.executionAuthority}{" "}
            {String(run.execution_authority)}
          </p>
        </div>
        <p className="text-xs text-slate-400">{dateTime(run.created_at)}</p>
      </div>

      <div className="mt-4">
        <div className="flex items-center justify-between text-xs">
          <span className="text-slate-300">
            {t.challenger.detail.shadowProgress}
          </span>
          <span className="font-semibold tabular-nums text-white">
            {observations} / {target}
          </span>
        </div>
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
          <div
            className="h-full rounded-full bg-cyan-300 transition-[width]"
            style={{ width: progress + "%" }}
          />
        </div>
      </div>

      {result ? (
        <>
          <div className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            <Metric
              label={t.challenger.detail.championActionQuality}
              value={metric(
                result.champion_metrics,
                "mean_action_quality_pct",
              )}
            />
            <Metric
              label={t.challenger.detail.challengerActionQuality}
              value={metric(
                result.challenger_metrics,
                "mean_action_quality_pct",
              )}
            />
            <Metric
              label={t.challenger.detail.actionQualityDelta}
              value={metric(
                result.comparison_metrics,
                "mean_action_quality_delta_pct",
              )}
            />
            <Metric
              label={t.challenger.detail.championPositiveRate}
              value={metric(
                result.champion_metrics,
                "positive_action_rate_pct",
              )}
            />
            <Metric
              label={t.challenger.detail.challengerPositiveRate}
              value={metric(
                result.challenger_metrics,
                "positive_action_rate_pct",
              )}
            />
            <Metric
              label={t.challenger.detail.positiveRateDelta}
              value={metric(
                result.comparison_metrics,
                "positive_action_rate_delta_pct",
              )}
            />
          </div>
          <p className="mt-3 text-xs text-slate-400">
            {t.challenger.detail.actionableSignals}{" "}
            {metric(result.champion_metrics, "actionable_signals")} /{" "}
            {metric(result.challenger_metrics, "actionable_signals")}
          </p>
        </>
      ) : null}
    </div>
  );
}

function PromotionGatePanel({
  decisions,
}: {
  decisions: PromotionGateDecision[];
}) {
  const t = useT();

  return (
    <div className="glass-panel overflow-hidden">
      <Header
        eyebrow={t.challenger.detail.promotionEyebrow}
        title={t.challenger.detail.promotionTitle}
        body={t.challenger.detail.promotionBody}
      />
      {decisions.length === 0 ? (
        <EmptyText text={t.challenger.detail.noPromotionDecision} />
      ) : (
        <div className="divide-y divide-white/[0.06]">
          {decisions.map((decision) => {
            const checks =
              (
                decision.provenance?.policy_result as
                  | { checks?: Record<string, unknown> }
                  | undefined
              )?.checks ?? {};
            return (
              <div key={decision.id} className="px-5 py-4">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <span
                      className={
                        "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                        (decision.decision === "PROMOTED"
                          ? "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200"
                          : decision.decision === "REJECTED"
                            ? "border-rose-300/20 bg-rose-300/[0.08] text-rose-100"
                            : "border-amber-300/20 bg-amber-300/[0.08] text-amber-100")
                      }
                    >
                      {decision.decision}
                    </span>
                    <p className="mt-2 text-xs font-medium text-white sm:text-sm">
                      {(decision.primary_reason_code ?? decision.reason_code).replaceAll("_", " ")}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-400 sm:text-xs">
                      {decision.evaluation_sequence_number
                        ? "#" + decision.evaluation_sequence_number + " · "
                        : ""}
                      {decision.policy_version} ·{" "}
                      {t.challenger.detail.executionAuthority}{" "}
                      {String(decision.execution_authority)}
                    </p>
                  </div>
                  <p className="text-xs text-slate-400">
                    {dateTime(decision.created_at)}
                  </p>
                </div>

                {decision.reason_codes && decision.reason_codes.length > 1 ? (
                  <p className="mt-3 text-xs text-slate-400">
                    {t.challenger.detail.reasons}:{" "}
                    {decision.reason_codes.join(", ").replaceAll("_", " ")}
                  </p>
                ) : null}
                {decision.next_evaluation_condition &&
                Object.keys(decision.next_evaluation_condition).length > 0 ? (
                  <pre className="mt-3 overflow-x-auto whitespace-pre-wrap break-words rounded-xl border border-white/[0.06] bg-black/20 p-3 text-[11px] leading-5 text-slate-300">
                    {JSON.stringify(decision.next_evaluation_condition, null, 2)}
                  </pre>
                ) : null}

                <div className="mt-4 grid gap-3 lg:grid-cols-2">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">
                      {t.challenger.detail.promotionRules}
                    </p>
                    <KeyValueGrid values={decision.policy_snapshot} />
                  </div>
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">
                      {t.challenger.detail.promotionChecks}
                    </p>
                    <KeyValueGrid values={checks} />
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function KeyValueGrid({
  values,
}: {
  values: Record<string, unknown>;
}) {
  return (
    <div className="mt-2 grid gap-2 sm:grid-cols-2">
      {Object.entries(values).map(([key, value]) => (
        <div
          key={key}
          className="rounded-xl border border-white/[0.06] bg-black/15 p-3"
        >
          <p className="break-words text-[10px] uppercase tracking-[0.08em] text-slate-500">
            {key.replaceAll("_", " ")}
          </p>
          <p className="mt-1 break-words text-xs font-medium text-slate-200">
            {typeof value === "object"
              ? JSON.stringify(value)
              : String(value)}
          </p>
        </div>
      ))}
    </div>
  );
}

function Metric({
  label,
  value,
}: {
  label: string;
  value: string | number;
}) {
  return (
    <div className="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3">
      <p className="text-[10px] uppercase tracking-[0.12em] text-slate-400">
        {label}
      </p>
      <p className="mt-1 break-words text-xs font-semibold text-white sm:text-sm">
        {value}
      </p>
    </div>
  );
}

function Header({
  eyebrow,
  title,
  body,
}: {
  eyebrow: string;
  title: string;
  body: string;
}) {
  return (
    <div className="border-b border-white/[0.07] px-5 py-4">
      <p className="eyebrow">{eyebrow}</p>
      <h3 className="mt-1 text-sm font-semibold text-white sm:text-lg">{title}</h3>
      <p className="mt-1 text-[11px] leading-5 text-slate-300 sm:text-xs">{body}</p>
    </div>
  );
}

function EmptyText({ text }: { text: string }) {
  return <div className="px-5 py-6 text-xs text-slate-300 sm:text-sm">{text}</div>;
}

function ChampionHistoryTable({
  history,
}: {
  history: ChampionHistory[];
}) {
  const t = useT();
  return (
    <div className="glass-panel overflow-hidden">
      <Header
        eyebrow={t.challenger.detail.rollbackEyebrow}
        title={t.challenger.detail.rollbackTitle}
        body={t.challenger.detail.rollbackBody}
      />
      {history.length === 0 ? (
        <EmptyText text={t.challenger.detail.noChampionHistory} />
      ) : (
        <>
          <div className="hidden overflow-x-auto sm:block">
            <table className="w-full text-left text-xs">
              <thead className="bg-white/[0.025] text-slate-300">
                <tr>
                  {[t.challenger.detail.championHistoryCols.action, t.challenger.detail.championHistoryCols.champion, t.challenger.detail.championHistoryCols.previous, t.challenger.detail.championHistoryCols.lineage, t.challenger.detail.championHistoryCols.reason, t.challenger.detail.championHistoryCols.time].map((heading) => (
                    <th key={heading} className="px-4 py-3 font-medium">{heading}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06] text-slate-100">
                {history.map((row) => (
                  <tr key={row.id}>
                    <td className="px-4 py-3">{row.action}</td>
                    <td className="px-4 py-3 font-medium text-white">{row.strategy_version}</td>
                    <td className="px-4 py-3">{row.previous_champion_version ?? "—"}</td>
                    <td className="px-4 py-3">{row.lineage}</td>
                    <td className="px-4 py-3">{row.reason_code?.replaceAll("_", " ") ?? "—"}</td>
                    <td className="px-4 py-3">{dateTime(row.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="sm:hidden">
            <div className="grid grid-cols-[1fr_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
              <span>Version · Lineage</span>
              <span className="text-right">Tid</span>
            </div>
            {history.map((row) => (
              <div key={row.id} className="border-b border-white/[0.04] px-4 py-3 last:border-0">
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span className="truncate text-[11px] font-semibold text-white">{row.strategy_version}</span>
                  <span suppressHydrationWarning className="shrink-0 text-[10px] text-slate-500 whitespace-nowrap">{dateTime(row.created_at)}</span>
                </div>
                <div className="text-[10px] text-slate-500">{row.action} · {row.lineage} · {row.reason_code?.replaceAll("_", " ") ?? "—"}</div>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
