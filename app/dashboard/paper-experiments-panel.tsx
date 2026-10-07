"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";

type VariantMetric = {
  variant_key: string;
  assignments: number;
  exposures: number;
  outcomes: number;
  wins: number;
  losses: number;
  win_rate_pct: number | string | null;
  mean_net_return_pct: number | string | null;
  net_trade_pnl_usd: number | string | null;
  economic_pnl_after_entry_ai_cost_usd: number | string | null;
  mean_mfe_pct: number | string | null;
  mean_mae_pct: number | string | null;
  exchange_fee_usd: number | string | null;
  slippage_cost_usd: number | string | null;
  entry_ai_cost_usd: number | string | null;
};

type PaperExperiment = {
  id: string;
  experiment_key: string;
  name: string;
  hypothesis: string;
  status: string;
  definition_fingerprint: string;
  created_at: string;
  variants: Array<{
    key: string;
    weight: number | string;
    parameters?: Record<string, unknown>;
  }>;
  variant_metrics: VariantMetric[];
};

function numeric(value: number | string | null | undefined) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function pct(value: number | string | null | undefined) {
  const parsed = numeric(value);
  return parsed === null ? "—" : `${parsed.toFixed(2)}%`;
}

function money(value: number | string | null | undefined) {
  const parsed = numeric(value);
  return parsed === null
    ? "—"
    : new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: "USD",
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(parsed);
}

function parameterSummary(
  parameters: Record<string, unknown> | undefined,
) {
  if (!parameters || Object.keys(parameters).length === 0) {
    return "No frozen runtime parameters";
  }
  return Object.entries(parameters)
    .map(([key, value]) => {
      const rendered =
        typeof value === "string" || typeof value === "number"
          ? String(value)
          : JSON.stringify(value);
      return `${key}=${rendered}`;
    })
    .join(" · ");
}

function statusClass(status: string) {
  const value = status.toUpperCase();
  if (value === "RUNNING") {
    return "border-emerald-300/25 bg-emerald-400/10 text-emerald-200";
  }
  if (value === "COMPLETED") {
    return "border-sky-300/25 bg-sky-400/10 text-sky-200";
  }
  if (value === "FAILED" || value === "STOPPED") {
    return "border-rose-300/25 bg-rose-400/10 text-rose-200";
  }
  return "border-white/[0.08] bg-white/[0.04] text-slate-300";
}

export function PaperExperimentsPanel({
  apiUrl,
}: {
  apiUrl: string;
}) {
  const supabase = useMemo(() => createClient(), []);
  const [experiments, setExperiments] = useState<PaperExperiment[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (!apiUrl) {
        setLoading(false);
        return;
      }
      try {
        const token = await requireAccessToken(supabase);
        const response = await fetch(
          `${apiUrl}/v1/research/paper-experiments?limit=50`,
          {
            headers: { Authorization: `Bearer ${token}` },
            cache: "no-store",
          },
        );
        if (!response.ok) {
          if (response.status === 404) {
            if (!cancelled) setExperiments([]);
            return;
          }
          throw new Error("Could not load PAPER experiments");
        }
        const payload = (await response.json()) as {
          experiments?: PaperExperiment[];
        };
        if (!cancelled) {
          setExperiments(payload.experiments ?? []);
        }
      } catch (e) {
        if (!cancelled) {
          setError(
            e instanceof Error
              ? e.message
              : "PAPER experiments unavailable",
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [apiUrl, supabase]);

  return (
    <div className="glass-panel p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="eyebrow">PAPER experiments</p>
          <h3 className="mt-0.5 text-base font-semibold text-white">
            Control vs Treatment
          </h3>
          <p className="mt-1 max-w-3xl text-[11px] leading-relaxed text-slate-400">
            Stable agent assignment and observed PAPER outcomes. This layer has
            no execution, Risk Guard, promotion or LIVE authority.
          </p>
        </div>
        <span className="rounded-full border border-violet-300/20 bg-violet-400/[0.08] px-2.5 py-1 text-[9px] font-semibold uppercase tracking-[0.12em] text-violet-200">
          Observation only
        </span>
      </div>

      {loading ? (
        <p className="mt-4 text-xs text-slate-400">
          Loading PAPER experiments…
        </p>
      ) : error ? (
        <p className="mt-4 text-xs text-rose-300">{error}</p>
      ) : experiments.length === 0 ? (
        <p className="mt-4 text-xs text-slate-500">
          No PAPER experiment has been defined yet.
        </p>
      ) : (
        <div className="mt-4 space-y-3">
          {experiments.map((experiment) => (
            <div
              key={experiment.id}
              className="rounded-2xl border border-white/[0.07] bg-white/[0.025] p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="truncate text-sm font-semibold text-white">
                      {experiment.name}
                    </p>
                    <span
                      className={
                        "rounded-full border px-2 py-0.5 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                        statusClass(experiment.status)
                      }
                    >
                      {experiment.status}
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">
                    {experiment.hypothesis}
                  </p>
                </div>
                <p className="font-mono text-[9px] text-slate-600">
                  {experiment.definition_fingerprint.slice(0, 10)}
                </p>
              </div>

              <div className="mt-3 grid gap-2 md:grid-cols-2">
                {experiment.variant_metrics.map((variant) => {
                  const pnl = numeric(
                    variant.economic_pnl_after_entry_ai_cost_usd,
                  );
                  const definition = experiment.variants?.find(
                    (item) => item.key === variant.variant_key,
                  );
                  return (
                    <div
                      key={variant.variant_key}
                      className="rounded-xl border border-white/[0.06] bg-black/10 p-3"
                    >
                      <div className="flex items-center justify-between gap-3">
                        <p className="text-xs font-semibold uppercase tracking-[0.12em] text-slate-200">
                          {variant.variant_key}
                        </p>
                        <span className="text-[10px] tabular-nums text-slate-500">
                          {variant.assignments} agents · {variant.exposures} exposures
                        </span>
                      </div>
                      <p className="mt-2 break-words font-mono text-[9px] text-slate-500">
                        {parameterSummary(definition?.parameters)}
                      </p>
                      <div className="mt-3 grid grid-cols-3 gap-3">
                        <div>
                          <p className="text-[9px] uppercase tracking-[0.1em] text-slate-600">
                            Outcomes
                          </p>
                          <p className="mt-1 text-sm font-semibold tabular-nums text-white">
                            {variant.outcomes}
                          </p>
                        </div>
                        <div>
                          <p className="text-[9px] uppercase tracking-[0.1em] text-slate-600">
                            Win rate
                          </p>
                          <p className="mt-1 text-sm font-semibold tabular-nums text-white">
                            {pct(variant.win_rate_pct)}
                          </p>
                        </div>
                        <div>
                          <p className="text-[9px] uppercase tracking-[0.1em] text-slate-600">
                            Economic PnL
                          </p>
                          <p
                            className={
                              "mt-1 text-sm font-semibold tabular-nums " +
                              (pnl === null
                                ? "text-slate-400"
                                : pnl >= 0
                                  ? "text-emerald-300"
                                  : "text-rose-300")
                            }
                          >
                            {money(
                              variant.economic_pnl_after_entry_ai_cost_usd,
                            )}
                          </p>
                        </div>
                      </div>
                      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-slate-500">
                        <span>
                          Mean return {pct(variant.mean_net_return_pct)}
                        </span>
                        <span>MFE {pct(variant.mean_mfe_pct)}</span>
                        <span>MAE {pct(variant.mean_mae_pct)}</span>
                        <span>
                          Fees {money(variant.exchange_fee_usd)}
                        </span>
                        <span>
                          Slippage {money(variant.slippage_cost_usd)}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
