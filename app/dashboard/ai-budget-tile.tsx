"use client";

import type { ReactNode } from "react";
import { SAGE, num, usd } from "./sage-ui";
import { Chip, Empty, Label, type ChipTone } from "./sage-live-tiles";
import type { PaperMonitoring } from "./paper-monitoring-section";
import { fill as fillText } from "@/app/i18n/labels";
import { useT } from "@/app/i18n/useT";

type AiBudget = PaperMonitoring["ai_budget"];
type Provider = NonNullable<AiBudget["providers"]>[number];

const PROVIDER_LABEL: Record<string, string> = {
  deepseek: "DeepSeek",
  anthropic: "Claude",
  openai: "OpenAI",
  gemini: "Gemini",
  google: "Gemini",
};

const providerLabel = (p: string) => PROVIDER_LABEL[p.toLowerCase()] ?? p;

/* ----------------------------------------------------------------------------
 * Meter: one line "label   spend / stop" and a slim track. The soft limit is
 * drawn as a tick on the track instead of being spelled out, which is what
 * made the old layout wrap in the narrow column.
 * ------------------------------------------------------------------------- */
function Meter({
  label,
  spend,
  warn,
  stop,
  blocked = false,
}: {
  label: string;
  spend: number;
  warn: number;
  stop: number;
  blocked?: boolean;
}) {
  const t = useT().portfolio.ai;
  const guarded = stop > 0;
  const util = guarded ? Math.min(100, (spend / stop) * 100) : 0;
  const warnPct = guarded && warn > 0 ? Math.min(100, (warn / stop) * 100) : null;
  const overWarn = warn > 0 && spend >= warn;
  const overStop = guarded && spend >= stop;
  const fill = blocked || overStop ? SAGE.NEG : overWarn || util > 80 ? SAGE.AMBER : SAGE.ACCENT;
  const valueColor = blocked || overStop ? SAGE.NEG : overWarn ? SAGE.AMBER : "#1f2937";

  return (
    <div title={guarded ? fillText(t.meterLimits, { label, warn: usd(warn, 2), stop: usd(stop, 2) }) : fillText(t.meterNoLimit, { label })}>
      <div className="flex items-baseline justify-between text-xs">
        <span className="text-slate-500">{label}</span>
        <span className="tabular-nums font-medium" style={{ color: valueColor }}>
          {usd(spend, 2)}
          <span className="font-normal text-slate-400"> / {guarded ? usd(stop, 2) : "∞"}</span>
        </span>
      </div>
      <div className="relative mt-1 h-1.5 w-full overflow-hidden rounded-full" style={{ background: "#d9e5db" }}>
        {guarded && <div className="h-full rounded-full" style={{ width: `${util}%`, background: fill }} />}
        {warnPct !== null && (
          <div
            className="absolute top-0 h-full w-px"
            style={{ left: `${warnPct}%`, background: overWarn ? SAGE.NEG : "#64748b", opacity: 0.8 }}
            aria-hidden
          />
        )}
      </div>
    </div>
  );
}

function Card({ children }: { children: ReactNode }) {
  return (
    <div className="space-y-2 rounded-xl p-3" style={{ background: SAGE.SURFACE_ALT }}>
      {children}
    </div>
  );
}

type ChipLabels = { ok: string; nearLimit: string; blocked: string; guardOff: string };

function statusChip(p: Provider, labels: ChipLabels): { tone: ChipTone; label: string } {
  switch (p.status) {
    case "ok":
      return { tone: "pos", label: labels.ok };
    case "soft_limit":
      return { tone: "warn", label: labels.nearLimit };
    case "hard_limit":
      return { tone: "neg", label: labels.blocked };
    default:
      return { tone: "neutral", label: labels.guardOff };
  }
}

/** Global guard state for the AI budget: blocked, guarded (ok) or no cap. */
export function aiBudgetChip(
  budget: AiBudget | undefined,
  labels: { ok: string; blocked: string; guardOff: string },
): { tone: ChipTone; label: string } {
  const guarded = (num(budget?.daily_limit_usd) ?? 0) > 0 || (num(budget?.hourly_limit_usd) ?? 0) > 0;
  if (budget?.blocked_reason) return { tone: "neg", label: labels.blocked };
  return guarded ? { tone: "pos", label: labels.ok } : { tone: "neutral", label: labels.guardOff };
}

/** Full AI budget (global meters, providers, quant reliability) for the popup
 *  opened from the AI box in the Portfolio tile. */
export function AiBudgetDetails({ budget, onClose }: { budget: AiBudget | undefined; onClose: () => void }) {
  const tr = useT();
  const t = tr.portfolio.ai;
  const available = Boolean(budget?.available);
  const daySpend = num(budget?.daily_spend_usd) ?? 0;
  const dayLimit = num(budget?.daily_limit_usd) ?? 0;
  const hourSpend = num(budget?.hourly_spend_usd) ?? 0;
  const hourLimit = num(budget?.hourly_limit_usd) ?? 0;
  const blocked = Boolean(budget?.blocked_reason);
  const globalChip = aiBudgetChip(budget, t.chip);

  const providers = [...(budget?.providers ?? [])].sort(
    (a, b) => (num(b.daily_spend_usd) ?? 0) - (num(a.daily_spend_usd) ?? 0),
  );
  const active = providers.filter((p) => p.status !== "disabled" || (num(p.daily_spend_usd) ?? 0) > 0);
  const idle = providers.filter((p) => !active.includes(p));

  const q = budget?.quant_reliability;
  const qFirst = q?.first_calls ?? 0;
  const qRetries = q?.retry_calls ?? 0;
  const qFallbacks = q?.invalid_output_fallbacks ?? 0;
  const qRetryPct = qFirst > 0 ? (100 * qRetries) / qFirst : 0;

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div className="flex shrink-0 items-center justify-between gap-2">
        <span className="flex items-center gap-2">
          <span className="text-lg font-semibold text-slate-900">{t.title}</span>
          {available && <Chip tone={globalChip.tone}>{globalChip.label}</Chip>}
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label={tr.common.close}
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-slate-500 hover:bg-black/[0.05]"
        >
          ✕
        </button>
      </div>

      {!available ? (
        <Empty>{t.globalUnavailable}</Empty>
      ) : (
        <div className="sage-scroll min-h-0 flex-1 space-y-3 overflow-y-auto">
          {/* ---- headline: today's spend ---- */}
          <Card>
            <div className="flex items-end justify-between gap-2">
              <div>
                <Label>{t.spentToday}</Label>
                <p className="text-lg font-semibold tabular-nums leading-tight" style={{ color: blocked ? SAGE.NEG : "#1f2937" }}>
                  {usd(daySpend, 2)}
                </p>
              </div>
              <p className="text-right text-xs tabular-nums text-slate-500">
                {dayLimit > 0 ? fillText(t.pctOf, { pct: Math.min(999, (daySpend / dayLimit) * 100).toFixed(0), limit: usd(dayLimit, 2) }) : t.noDailyCap}
              </p>
            </div>
            <Meter label={t.day} spend={daySpend} warn={0} stop={dayLimit} blocked={blocked} />
            <Meter label={t.hour} spend={hourSpend} warn={0} stop={hourLimit} blocked={blocked} />
            {budget?.blocked_reason && (
              <p className="rounded-lg px-2 py-1 text-xs font-medium" style={{ background: "#f6e8e8", color: SAGE.NEG }}>
                {budget.blocked_reason}
              </p>
            )}
          </Card>

          {/* ---- providers ---- */}
          <div>
            <Label>{t.providers}</Label>
            {providers.length === 0 ? (
              <div className="mt-1">
                <Empty>{t.noProviderData}</Empty>
              </div>
            ) : (
              <div className="mt-1.5 space-y-2">
                {active.map((p) => {
                  const chip = statusChip(p, t.chip);
                  return (
                    <Card key={p.provider}>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-slate-800">{providerLabel(p.provider)}</span>
                        <Chip tone={chip.tone}>{chip.label}</Chip>
                      </div>
                      <Meter
                        label={t.day}
                        spend={num(p.daily_spend_usd) ?? 0}
                        warn={num(p.daily_soft_limit_usd) ?? 0}
                        stop={num(p.daily_hard_limit_usd) ?? 0}
                        blocked={p.status === "hard_limit"}
                      />
                      <Meter
                        label={t.hour}
                        spend={num(p.hourly_spend_usd) ?? 0}
                        warn={num(p.hourly_soft_limit_usd) ?? 0}
                        stop={num(p.hourly_hard_limit_usd) ?? 0}
                        blocked={p.status === "hard_limit"}
                      />
                      {(p.hard_block_reason || p.soft_warning_reason) && (
                        <p className="text-xs" style={{ color: p.hard_block_reason ? SAGE.NEG : SAGE.AMBER }}>
                          {p.hard_block_reason ?? p.soft_warning_reason}
                        </p>
                      )}
                    </Card>
                  );
                })}
                {idle.length > 0 && (
                  <p className="px-1 text-xs text-slate-500">
                    {fillText(t.idle, { list: idle.map((p) => providerLabel(p.provider)).join(", ") })}
                  </p>
                )}
              </div>
            )}
          </div>

          {/* ---- DeepSeek reliability, one line ---- */}
          {q?.available && (
            <div
              className="flex items-center justify-between gap-2 px-1 text-xs text-slate-500"
              title={t.reliabilityHelp}
            >
              <span className="tabular-nums">
                {fillText(t.quantLine, { calls: qFirst, retries: qRetries, pct: qRetryPct.toFixed(0) })}
              </span>
              <Chip tone={qFallbacks > 0 ? "warn" : "neutral"}>
                {qFallbacks > 0 ? fillText(qFallbacks === 1 ? t.fallbackOne : t.fallbackMany, { n: qFallbacks }) : t.noFallbacks}
              </Chip>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
