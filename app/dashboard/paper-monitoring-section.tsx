"use client";

import { useRef, useState } from "react";
import { providerDotClass } from "./provider-colors";
import { useT } from "@/app/i18n/useT";
import { SAGE } from "./sage-ui";

function LabelTip({ label, tip }: { label: string; tip: string }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const ref = useRef<HTMLSpanElement>(null);

  function handleEnter() {
    if (!ref.current) return;
    const r = ref.current.getBoundingClientRect();
    setPos({ x: r.left, y: r.top });
  }

  return (
    <span
      ref={ref}
      className="inline-flex cursor-default items-center gap-1"
      onMouseEnter={handleEnter}
      onMouseLeave={() => setPos(null)}
    >
      {label}
      <svg viewBox="0 0 12 12" className="h-3 w-3 shrink-0 text-slate-500" fill="none" aria-hidden="true">
        <circle cx="6" cy="6" r="5" stroke="currentColor" strokeWidth="1.2" />
        <path d="M6 5.5v3M6 4h.01" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
      </svg>
      {pos && (
        <span
          className="pointer-events-none fixed z-[9999] w-64 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-normal leading-relaxed text-slate-800 shadow-xl"
          style={{ left: pos.x, top: pos.y - 8, transform: "translateY(-100%)" }}
        >
          {tip}
        </span>
      )}
    </span>
  );
}

export type GenomeCapabilityStatus = {
  lineage: string;
  status:
    | "READY"
    | "CURRENTLY_UNREACHABLE"
    | "INCOMPATIBLE_WITH_RUNTIME";
  reason_code: string;
  reason: string;
  contract_version: string;
  required_components: string[];
  optional_components: string[];
  missing_required_components: string[];
  blocking_components: string[];
  entry_threshold: number | null;
  max_reachable_buy_score: number | null;
  current_state_max_score: number | null;
  required_quant_score: number | null;
  required_macro_state: string | null;
};

export type PaperMonitoring = {
  generated_at: string;
  risk: {
    available: boolean;
    starting_net_equity_usd?: string;
    current_net_equity_usd?: string;
    daily_pnl_usd?: string;
    daily_loss_usd?: string;
    daily_loss_pct?: string;
    daily_loss_limit_pct?: string;
    daily_loss_limit_usd?: string;
    daily_loss_utilization_pct?: string;
    total_exposure_usd?: string;
    portfolio_heat_status?: string;
    stop_risk_usd?: string;
    portfolio_heat_pct?: string;
    portfolio_heat?: {
      version?: string;
      status?: string;
      stop_risk_usd?: string;
      portfolio_heat_pct?: string;
      position_count?: number;
      positions_with_stop?: number;
      missing_stop_count?: number;
      missing_price_count?: number;
      authority?: {
        observational_only?: boolean;
        risk_guard_effect?: boolean;
      };
    };
    exposure_pct?: string;
    exposure_limit_pct?: string;
    exposure_limit_usd?: string;
    exposure_utilization_pct?: string;
    error?: string;
  };
  ai_budget: {
    available: boolean;
    enabled: boolean;
    hourly_spend_usd?: string;
    daily_spend_usd?: string;
    hourly_limit_usd?: string;
    daily_limit_usd?: string;
    blocked_reason?: string | null;
    quant_reliability?: {
      available: boolean;
      period?: "utc_day";
      first_calls?: number;
      retry_calls?: number;
      saved_provider_outputs?: number;
      invalid_output_fallbacks?: number;
      estimated_cost_usd?: string;
      billing_reconciled?: boolean;
      error?: string;
    };
    providers?: Array<{
      provider: string;
      enabled: boolean;
      status: "disabled" | "ok" | "soft_limit" | "hard_limit";
      hourly_spend_usd: string;
      daily_spend_usd: string;
      hourly_soft_limit_usd: string;
      hourly_hard_limit_usd: string;
      daily_soft_limit_usd: string;
      daily_hard_limit_usd: string;
      soft_warning_reason?: string | null;
      hard_block_reason?: string | null;
    }>;
    error?: string;
  };
  ai_kill_switches?: {
    deepseek_quant_enabled: boolean;
    claude_macro_enabled: boolean;
    claude_critic_enabled: boolean;
    openai_synthesis_enabled: boolean;
  };
  genome_capability_statuses?: GenomeCapabilityStatus[];
  ai_agents: Array<{
    role: string;
    provider: string;
    model: string;
    reused_cache: boolean;
    estimated_cost_usd: string;
    created_at: string;
  }>;
  shadow_summary: Array<{
    role: string;
    provider: string;
    model: string;
    horizon_minutes: number;
    samples: number;
    scored_samples: number;
    accuracy: string | null;
    scoring_coverage: string | null;
    best_naive_strategy: string | null;
    best_naive_accuracy: string | null;
    edge_vs_best_naive_pp: string | null;
    latest_labeled_at: string | null;
    fresh_samples: number;
    reused_samples: number;
  }>;
  freshness: Record<
    string,
    {
      status: string;
      last_at: string | null;
      age_seconds: number | null;
    }
  >;
  worker_health?: Array<{
    unit: string;
    status: string;
    active_state?: string;
    sub_state?: string;
    main_pid?: number;
    restart_count?: number;
    started_at?: string | null;
    result?: string | null;
    exit_status?: number;
    error?: string;
  }>;
  freshness_semantics: string;
};

function money(value: string | number | null | undefined) {
  const parsed = Number(value ?? 0);
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number.isFinite(parsed) ? parsed : 0);
}

function pct(value: string | number | null | undefined, digits = 1) {
  const parsed = Number(value ?? 0);
  return `${Number.isFinite(parsed) ? parsed.toFixed(digits) : "0.0"}%`;
}

function ratioPct(
  value: string | number | null | undefined,
  digits = 1,
) {
  if (value === null || value === undefined) return "—";
  return pct(Number(value) * 100, digits);
}

function horizonLabel(minutes: number) {
  if (minutes === 1440) return "24h";
  if (minutes === 240) return "4h";
  if (minutes === 60) return "1h";
  return `${minutes}m`;
}

function roleLabel(role: string) {
  if (role === "quant") return "DeepSeek Quant";
  if (role === "macro") return "Macro Agent";
  if (role === "critic") return "Critic Agent";
  if (role === "synthesis") return "OpenAI Synthesis";
  if (role === "chief_trader") return "OpenAI Chief (legacy)";
  return role;
}

function providerLabel(provider: string) {
  if (provider === "anthropic") return "Claude";
  if (provider === "deepseek") return "DeepSeek";
  if (provider === "openai") return "OpenAI";
  if (provider === "gemini") return "Gemini";
  return provider;
}

function providerStatusClass(status: string) {
  if (status === "hard_limit") return "text-rose-600";
  if (status === "soft_limit") return "text-amber-600";
  if (status === "ok") return "text-emerald-600";
  return "text-slate-500";
}

function providerStatusLabel(status: string) {
  if (status === "hard_limit") return "HARD LIMIT";
  if (status === "soft_limit") return "SOFT LIMIT";
  if (status === "ok") return "OK";
  return "DISABLED";
}

function utilizationWidth(value: string | undefined) {
  const parsed = Number(value ?? 0);
  if (!Number.isFinite(parsed)) return "0%";
  return `${Math.max(0, Math.min(100, parsed))}%`;
}

function utilizationFillClass(value: string | undefined) {
  const parsed = Number(value ?? 0);
  if (!Number.isFinite(parsed)) return "bg-emerald-500";
  if (parsed >= 90) return "bg-rose-500";
  if (parsed >= 70) return "bg-amber-500";
  return "bg-emerald-500";
}

export function PaperMonitoringSection({
  monitoring,
}: {
  monitoring: PaperMonitoring | null | undefined;
}) {
  const t = useT();

  if (!monitoring) {
    return (
      <section
        className="mt-6 rounded-2xl border p-6"
        style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}
      >
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{t.paperMonitoring.eyebrow}</p>
        <h2 className="mt-1 text-lg font-semibold text-slate-800">
          {t.paperMonitoring.unavailableTitle}
        </h2>
        <p className="mt-3 text-sm text-slate-600">
          {t.paperMonitoring.unavailableBody}
        </p>
      </section>
    );
  }

  const risk = monitoring.risk;
  const budget = monitoring.ai_budget;

  return (
    <section className="mt-4 space-y-4">

      <article
        className="rounded-2xl border p-4 space-y-4"
        style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}
      >
        <div className="flex items-center justify-between gap-4">
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{t.paperMonitoring.riskEyebrow}</p>
            <h3 className="mt-0.5 text-base font-semibold text-slate-800">{t.paperMonitoring.riskTitle}</h3>
          </div>
          <span className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-600">
            {t.paperMonitoring.enforced}
          </span>
        </div>

        {risk.available ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <span className="text-slate-600">{t.paperMonitoring.dailyLoss}</span>
                <span className="font-medium text-slate-800 tabular-nums">{money(risk.daily_loss_usd)} / {money(risk.daily_loss_limit_usd)}</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-slate-200">
                <div className={`h-full rounded-full ${utilizationFillClass(risk.daily_loss_utilization_pct)}`} style={{ width: utilizationWidth(risk.daily_loss_utilization_pct) }} />
              </div>
              <div className="mt-1 flex justify-between text-xs text-slate-600 tabular-nums">
                <span>{pct(risk.daily_loss_pct)} {t.paperMonitoring.currentLoss}</span>
                <span>{pct(risk.daily_loss_utilization_pct)} {t.paperMonitoring.used}</span>
              </div>
            </div>
            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <LabelTip label={t.paperMonitoring.totalExposure} tip={t.paperMonitoring.totalExposureTip} />
                <span className="font-medium text-slate-800 tabular-nums">{money(risk.total_exposure_usd)} / {money(risk.exposure_limit_usd)}</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-slate-200">
                <div className={`h-full rounded-full ${utilizationFillClass(risk.exposure_utilization_pct)}`} style={{ width: utilizationWidth(risk.exposure_utilization_pct) }} />
              </div>
              <div className="mt-1 flex justify-between text-xs text-slate-600 tabular-nums">
                <span>{pct(risk.exposure_pct)} {t.paperMonitoring.ofNetEquity}</span>
                <span>{pct(risk.exposure_utilization_pct)} {t.paperMonitoring.used}</span>
              </div>
            </div>
          </div>
        ) : (
          <p className="text-sm text-rose-600">
            {t.paperMonitoring.riskUnavailable} {risk.error ?? "unknown error"}
          </p>
        )}

        <div className="border-t border-slate-200 pt-3 space-y-1">
          <div className="mb-3 flex items-center justify-between gap-3">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">{t.paperMonitoring.agentsLabel}</p>
            <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1.5">
              <span className="flex items-center gap-1.5 text-xs text-slate-600">
                <span className="h-1.5 w-1.5 rounded-full bg-cyan-500" />
                DeepSeek
              </span>
              <span className="flex items-center gap-1.5 text-xs text-slate-600">
                <span className="h-1.5 w-1.5 rounded-full bg-orange-500" />
                Claude
              </span>
              <span className="flex items-center gap-1.5 text-xs text-slate-600">
                <span className="h-1.5 w-1.5 rounded-full [background:conic-gradient(from_0deg,#000000,#ffffff,#000000)]" />
                OpenAI
              </span>
              <span className="flex items-center gap-1.5 text-xs text-slate-600">
                <span className="h-1.5 w-1.5 rounded-full [background:conic-gradient(from_0deg,#000000,#3b82f6,#ffffff,#3b82f6,#000000)]" />
                Kimi
              </span>
              <span className="flex items-center gap-1.5 text-xs text-slate-600">
                <span className="h-1.5 w-1.5 rounded-full [background:conic-gradient(from_0deg,#4285F4,#EA4335,#FBBC05,#34A853,#4285F4)]" />
                Gemini
              </span>
              <span className="flex items-center gap-1.5 text-xs text-slate-600">
                <span className="h-1.5 w-1.5 rounded-full bg-fuchsia-500" />
                Python
              </span>
            </div>
          </div>
          {monitoring.ai_agents.map((agent) => {
            const dotCls = agent.model === "kill-switch-v1"
              ? "bg-rose-500"
              : agent.model === "budget-guard-v1"
                ? "bg-amber-500"
                : providerDotClass(agent.provider);
            const statusCls = agent.model === "kill-switch-v1" ? "text-rose-600" : agent.model === "budget-guard-v1" ? "text-amber-600" : agent.reused_cache ? "text-amber-600" : "text-emerald-600";
            const statusLabel = agent.model === "kill-switch-v1" ? t.paperMonitoring.disabled : agent.model === "budget-guard-v1" ? t.paperMonitoring.budgetBlocked : agent.reused_cache ? t.paperMonitoring.cached : t.paperMonitoring.fresh;
            return (
              <div key={agent.role} className="rounded-xl px-3 py-2 hover:bg-slate-50 transition-colors">
                {/* Desktop: single line */}
                <div className="hidden sm:flex items-center gap-3">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${dotCls}`} />
                  <span className="w-36 shrink-0 text-xs font-medium text-slate-800">{roleLabel(agent.role)}</span>
                  <span className="flex-1 text-xs text-slate-600 truncate">{agent.provider} · {agent.model}</span>
                  <span className={`text-xs font-medium ${statusCls}`}>{statusLabel}</span>
                  <span className="w-16 text-right text-xs font-mono tabular-nums text-slate-600">{money(agent.estimated_cost_usd)}</span>
                </div>
                {/* Mobile: 2-line */}
                <div className="sm:hidden flex items-start gap-2">
                  <span className={`mt-[3px] h-1.5 w-1.5 shrink-0 rounded-full ${dotCls}`} />
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-slate-800 truncate">{roleLabel(agent.role)}</span>
                      <span className={`text-xs font-medium shrink-0 ${statusCls}`}>{statusLabel}</span>
                    </div>
                    <div className="flex items-center justify-between gap-2 mt-0.5">
                      <span className="text-xs text-slate-500 truncate">{agent.provider} · {agent.model}</span>
                      <span className="text-xs font-mono tabular-nums text-slate-600 shrink-0">{money(agent.estimated_cost_usd)}</span>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        <div className="border-t border-slate-200 pt-3">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
            <span>{t.paperMonitoring.globalHour} <strong className="text-slate-700 tabular-nums">{money(budget.hourly_spend_usd)}</strong> / {money(budget.hourly_limit_usd)}</span>
            <span>{t.paperMonitoring.globalDay} <strong className="text-slate-700 tabular-nums">{money(budget.daily_spend_usd)}</strong> / {money(budget.daily_limit_usd)}</span>
            {budget.blocked_reason && (
              <span className="text-rose-600">{budget.blocked_reason}</span>
            )}
          </div>

          {(budget.providers ?? []).some((item) => item.enabled) ? (
            <div className="mt-3 space-y-1">
              <p className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">
                {t.paperMonitoring.providerBudgets}
              </p>
              {(budget.providers ?? [])
                .filter((item) => item.enabled)
                .map((item) => (
                  <div key={item.provider} className="rounded-xl px-3 py-2 hover:bg-slate-50">
                    {/* Desktop */}
                    <div className="hidden sm:grid gap-1 text-xs sm:grid-cols-[90px_1fr_1fr_90px]">
                      <span className="font-medium text-slate-800">{providerLabel(item.provider)}</span>
                      <span className="text-slate-600 tabular-nums">Hour {money(item.hourly_spend_usd)} · warn {money(item.hourly_soft_limit_usd)} · stop {money(item.hourly_hard_limit_usd)}</span>
                      <span className="text-slate-600 tabular-nums">Day {money(item.daily_spend_usd)} · warn {money(item.daily_soft_limit_usd)} · stop {money(item.daily_hard_limit_usd)}</span>
                      <span className={"text-right font-semibold " + providerStatusClass(item.status)}>{providerStatusLabel(item.status)}</span>
                    </div>
                    {/* Mobile */}
                    <div className="sm:hidden">
                      <div className="flex items-center justify-between mb-1">
                        <span className="text-xs font-medium text-slate-800">{providerLabel(item.provider)}</span>
                        <span className={"text-xs font-semibold " + providerStatusClass(item.status)}>{providerStatusLabel(item.status)}</span>
                      </div>
                      <div className="grid grid-cols-2 gap-x-3 text-xs text-slate-500">
                        <span>H: <span className="text-slate-700 tabular-nums">{money(item.hourly_spend_usd)}</span> / {money(item.hourly_hard_limit_usd)}</span>
                        <span>D: <span className="text-slate-700 tabular-nums">{money(item.daily_spend_usd)}</span> / {money(item.daily_hard_limit_usd)}</span>
                      </div>
                    </div>
                  </div>
                ))}
            </div>
          ) : null}
        </div>
      </article>

    </section>
  );
}
