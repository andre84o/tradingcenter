"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { useT } from "@/app/i18n/useT";

type PreflightStatus = "NOT_READY" | "READY_WITH_WARNINGS" | "READY";
type Severity = "blocking" | "warning" | "info";

type PreflightIssue = {
  code: string;
  severity: Severity;
  message: string;
  affects: string;
};

type Coverage = {
  name: string;
  available: number;
  missing: number;
  total: number;
  coverage_pct?: number | null;
  severity: Severity;
  affects: string;
};

type Preflight = {
  preflight_version: string;
  status: PreflightStatus;
  can_run: boolean;
  research_experiment_status: string;
  existing_run_id?: string | null;
  analyzer_version: string;
  analysis_policy_version: string;
  feature_registry_version: string;
  metrics: {
    windows_read: number;
    trade_records_seen: number;
    trade_records_normalized: number;
    trade_records_skipped: number;
    winner_count: number;
    loser_count: number;
    flat_count: number;
  };
  issues: PreflightIssue[];
  feature_coverage: Coverage[];
};

function badgeClass(status: PreflightStatus) {
  if (status === "READY") {
    return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  }
  if (status === "READY_WITH_WARNINGS") {
    return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
  }
  return "border-rose-300/20 bg-rose-300/[0.08] text-rose-100";
}

export function AdapterPreflightCard({
  apiUrl,
  experimentId,
}: {
  apiUrl: string;
  experimentId: string;
}) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);
  const [preflight, setPreflight] = useState<Preflight | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;

    async function load() {
      const {
        data: { session },
      } = await supabase.auth.getSession();
      if (!session?.access_token || !apiUrl) {
        return;
      }

      const response = await fetch(
        apiUrl + "/v1/learning/preflight/" + experimentId,
        {
          headers: {
            Authorization: "Bearer " + session.access_token,
          },
          cache: "no-store",
        },
      );
      if (!response.ok) {
        throw new Error("Could not load adapter preflight");
      }
      const payload = (await response.json()) as Preflight;
      if (!cancelled) {
        setPreflight(payload);
        setError("");
      }
    }

    setPreflight(null);
    load().catch((reason) => {
      if (!cancelled) {
        setError(
          reason instanceof Error
            ? reason.message
            : "Adapter preflight unavailable",
        );
      }
    });

    return () => {
      cancelled = true;
    };
  }, [apiUrl, experimentId, supabase]);

  if (error) {
    return (
      <div className="rounded-2xl border border-rose-300/15 bg-rose-300/[0.04] p-4 text-xs text-rose-100">
        Adapter Preflight: {error}
      </div>
    );
  }

  if (!preflight) {
    return (
      <div className="rounded-2xl border border-white/[0.08] bg-white/[0.025] p-4 text-xs text-slate-300">
        Checking Historical Validation readiness…
      </div>
    );
  }

  const blockers = preflight.issues.filter(
    (issue) => issue.severity === "blocking",
  );
  const warnings = preflight.issues.filter(
    (issue) => issue.severity === "warning",
  );
  const incompleteCoverage = preflight.feature_coverage.filter(
    (row) => row.missing > 0,
  );

  return (
    <div className="glass-panel p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="eyebrow">{t.preflight.eyebrow}</p>
          <h3 className="mt-1 text-lg font-semibold text-white">
            {t.preflight.title}
          </h3>
          <p className="mt-1 max-w-2xl text-xs leading-5 text-slate-300">
            {t.preflight.description}
          </p>
        </div>
        <span
          className={
            "rounded-full border px-2.5 py-1 text-[10px] font-semibold tracking-[0.1em] " +
            badgeClass(preflight.status)
          }
        >
          {preflight.status.replaceAll("_", " ")}
        </span>
      </div>

      <div className="mt-4 grid gap-2 sm:grid-cols-3 xl:grid-cols-6">
        {[
          [t.preflight.metrics.windows, preflight.metrics.windows_read],
          [t.preflight.metrics.tradeAudit, preflight.metrics.trade_records_seen],
          [t.preflight.metrics.mapped, preflight.metrics.trade_records_normalized],
          [t.preflight.metrics.skipped, preflight.metrics.trade_records_skipped],
          [t.preflight.metrics.wins, preflight.metrics.winner_count],
          [t.preflight.metrics.losses, preflight.metrics.loser_count],
        ].map(([label, value]) => (
          <div
            key={String(label)}
            className="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3"
          >
            <p className="text-[10px] uppercase tracking-[0.12em] text-slate-400">
              {label}
            </p>
            <p className="mt-1 text-sm font-semibold text-white">{value}</p>
          </div>
        ))}
      </div>

      {blockers.length > 0 ? (
        <div className="mt-4 rounded-2xl border border-rose-300/15 bg-rose-300/[0.04] p-4">
          <p className="text-xs font-semibold text-rose-100">{t.preflight.blocking}</p>
          <div className="mt-2 space-y-1 text-xs text-slate-300">
            {blockers.map((issue) => (
              <p key={issue.code}>• {issue.message}</p>
            ))}
          </div>
        </div>
      ) : null}

      {warnings.length > 0 ? (
        <div className="mt-4 rounded-2xl border border-amber-300/15 bg-amber-300/[0.04] p-4">
          <p className="text-xs font-semibold text-amber-100">
            {t.preflight.warnings}
          </p>
          <div className="mt-2 space-y-1 text-xs text-slate-300">
            {warnings.slice(0, 8).map((issue) => (
              <p key={issue.code}>• {issue.message}</p>
            ))}
            {warnings.length > 8 ? (
              <p>• {warnings.length - 8}{t.preflight.additionalWarnings}</p>
            ) : null}
          </div>
        </div>
      ) : null}

      {incompleteCoverage.length > 0 ? (
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-[640px] w-full text-left text-xs">
            <thead className="text-slate-400">
              <tr>
                <th className="pb-2 pr-4 font-medium">Field</th>
                <th className="pb-2 pr-4 font-medium">Coverage</th>
                <th className="pb-2 pr-4 font-medium">Missing</th>
                <th className="pb-2 font-medium">Affects</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06] text-slate-200">
              {incompleteCoverage.map((row) => (
                <tr key={row.name}>
                  <td className="py-2 pr-4 font-medium text-white">{row.name}</td>
                  <td className="py-2 pr-4">
                    {row.available}/{row.total} ({row.coverage_pct ?? 0}%)
                  </td>
                  <td className="py-2 pr-4">{row.missing}</td>
                  <td className="py-2">{row.affects.replaceAll("_", " ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <p className="mt-4 text-[11px] text-slate-400">
        {preflight.preflight_version} · {preflight.analyzer_version} ·{" "}
        {preflight.analysis_policy_version} · {preflight.feature_registry_version}
      </p>
    </div>
  );
}
