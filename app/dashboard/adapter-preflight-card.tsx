"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { useT } from "@/app/i18n/useT";
import { SAGE, Chip, type Tone } from "@/app/dashboard/sage-ui";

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

function badgeTone(status: PreflightStatus): Tone {
  if (status === "READY") return "pos";
  if (status === "READY_WITH_WARNINGS") return "warn";
  return "neg";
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
      <div className="rounded-2xl border p-4 text-xs" style={{ background: "#f6e8e8", borderColor: "#e9cccc", color: SAGE.NEG }}>
        Adapter Preflight: {error}
      </div>
    );
  }

  if (!preflight) {
    return (
      <div className="rounded-2xl border bg-white p-4 text-xs text-slate-600" style={{ borderColor: SAGE.BORDER }}>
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
    <div className="space-y-4">
    <div className="rounded-2xl border p-5" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="eyebrow">{t.preflight.eyebrow}</p>
          <h3 className="mt-1 text-lg font-semibold tracking-tight text-slate-800">
            {t.preflight.title}
          </h3>
          <p className="mt-1 max-w-2xl text-xs leading-5 text-slate-600">
            {t.preflight.description}
          </p>
        </div>
        <Chip tone={badgeTone(preflight.status)}>
          {preflight.status.replaceAll("_", " ")}
        </Chip>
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
            className="rounded-xl border bg-white p-3"
            style={{ borderColor: SAGE.BORDER }}
          >
            <p className="text-xs uppercase tracking-wide text-slate-500">
              {label}
            </p>
            <p className="mt-1 text-sm font-semibold tabular-nums text-slate-800">{value}</p>
          </div>
        ))}
      </div>

      {blockers.length > 0 ? (
        <div className="mt-4 rounded-2xl border p-4" style={{ background: "#f6e8e8", borderColor: "#e9cccc" }}>
          <p className="text-xs font-semibold" style={{ color: SAGE.NEG }}>{t.preflight.blocking}</p>
          <div className="mt-2 space-y-1 text-xs text-slate-600">
            {blockers.map((issue) => (
              <p key={issue.code}>• {issue.message}</p>
            ))}
          </div>
        </div>
      ) : null}

      {warnings.length > 0 ? (
        <div className="mt-4 rounded-2xl border p-4" style={{ background: "#f7f0df", borderColor: "#ece0c0" }}>
          <p className="text-xs font-semibold" style={{ color: SAGE.AMBER }}>
            {t.preflight.warnings}
          </p>
          <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-slate-600 sm:grid-cols-3 xl:grid-cols-5">
            {warnings.slice(0, 10).map((issue) => (
              <p key={issue.code} className="truncate">• {issue.message}</p>
            ))}
            {warnings.length > 10 ? (
              <p className="truncate">• {warnings.length - 10}{t.preflight.additionalWarnings}</p>
            ) : null}
          </div>
        </div>
      ) : null}

      <p className="mt-4 text-xs text-slate-500">
        {preflight.preflight_version} · {preflight.analyzer_version} ·{" "}
        {preflight.analysis_policy_version} · {preflight.feature_registry_version}
      </p>
    </div>

    {incompleteCoverage.length > 0 ? (
      <div className="overflow-hidden rounded-2xl border" style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}>
        <div className="border-b px-5 py-3" style={{ borderColor: SAGE.BORDER }}>
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Feature Coverage</p>
        </div>
        {/* ── Desktop ── */}
        <div className="hidden max-h-[272px] overflow-auto sm:block [scrollbar-width:thin]">
          <table className="w-full text-left text-xs">
            <thead className="text-slate-500">
              <tr>
                <th className="px-5 py-2.5 font-medium">Field</th>
                <th className="px-5 py-2.5 font-medium">Coverage</th>
                <th className="px-5 py-2.5 font-medium">Missing</th>
                <th className="px-5 py-2.5 font-medium">Affects</th>
              </tr>
            </thead>
            <tbody>
              {incompleteCoverage.map((row) => (
                <tr key={row.name} className="hover:bg-slate-50" style={{ borderTop: `1px solid ${SAGE.BORDER}` }}>
                  <td className="px-5 py-2.5 font-medium text-slate-800">{row.name}</td>
                  <td className="px-5 py-2.5 tabular-nums text-slate-600">{row.available}/{row.total} ({row.coverage_pct ?? 0}%)</td>
                  <td className="px-5 py-2.5 tabular-nums text-slate-600">{row.missing}</td>
                  <td className="px-5 py-2.5 text-slate-600">{row.affects.replaceAll("_", " ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {/* ── Mobile ── */}
        <div className="max-h-[320px] overflow-y-auto sm:hidden [scrollbar-width:none]">
          <div className="grid grid-cols-[1fr_auto] gap-x-2 border-b bg-white px-4 py-2 text-xs font-semibold uppercase tracking-wide text-slate-500" style={{ borderColor: SAGE.BORDER }}>
            <span>Field</span>
            <span className="text-right">Missing</span>
          </div>
          {incompleteCoverage.map((row) => (
            <div key={row.name} className="border-b px-4 py-3 last:border-0" style={{ borderColor: SAGE.BORDER }}>
              <div className="flex items-center justify-between gap-2 mb-1">
                <span className="text-xs font-semibold text-slate-800 truncate">{row.name}</span>
                <span className="shrink-0 text-xs font-semibold" style={{ color: SAGE.NEG }}>{row.missing} saknas</span>
              </div>
              <div className="text-xs text-slate-500 tabular-nums">{row.available}/{row.total} ({row.coverage_pct ?? 0}%) · {row.affects.replaceAll("_", " ")}</div>
            </div>
          ))}
        </div>
      </div>
    ) : null}
    </div>
  );
}
