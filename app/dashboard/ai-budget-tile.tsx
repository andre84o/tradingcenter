"use client";

import type { ReactNode } from "react";
import { SAGE, num, usd } from "./sage-ui";
import { Chip, Empty, Label, Tile, TileTitle, type ChipTone } from "./sage-live-tiles";
import type { PaperMonitoring } from "./paper-monitoring-section";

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
  const guarded = stop > 0;
  const util = guarded ? Math.min(100, (spend / stop) * 100) : 0;
  const warnPct = guarded && warn > 0 ? Math.min(100, (warn / stop) * 100) : null;
  const overWarn = warn > 0 && spend >= warn;
  const overStop = guarded && spend >= stop;
  const fill = blocked || overStop ? SAGE.NEG : overWarn || util > 80 ? SAGE.AMBER : SAGE.ACCENT;
  const valueColor = blocked || overStop ? SAGE.NEG : overWarn ? SAGE.AMBER : "#1f2937";

  return (
    <div title={guarded ? `${label}: warn at ${usd(warn, 2)}, stop at ${usd(stop, 2)}` : `${label}: no limit`}>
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

function statusChip(p: Provider): { tone: ChipTone; label: string } {
  switch (p.status) {
    case "ok":
      return { tone: "pos", label: "ok" };
    case "soft_limit":
      return { tone: "warn", label: "near limit" };
    case "hard_limit":
      return { tone: "neg", label: "blocked" };
    default:
      return { tone: "neutral", label: "guard off" };
  }
}

export function AiBudgetTile({ budget, maxH }: { budget: AiBudget | undefined; maxH?: number }) {
  const available = Boolean(budget?.available);
  const daySpend = num(budget?.daily_spend_usd) ?? 0;
  const dayLimit = num(budget?.daily_limit_usd) ?? 0;
  const hourSpend = num(budget?.hourly_spend_usd) ?? 0;
  const hourLimit = num(budget?.hourly_limit_usd) ?? 0;
  const guarded = dayLimit > 0 || hourLimit > 0;
  const blocked = Boolean(budget?.blocked_reason);
  const globalChip: { tone: ChipTone; label: string } = blocked
    ? { tone: "neg", label: "blocked" }
    : guarded
    ? { tone: "pos", label: "ok" }
    : { tone: "neutral", label: "guard off" };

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
    <Tile id="sg-ai-ops" className="md:col-span-3 xl:col-span-4 min-[1920px]:col-span-2" maxH={maxH}>
      <div className="flex items-center justify-between gap-2">
        <TileTitle>AI budgets</TileTitle>
        {available && <Chip tone={globalChip.tone}>{globalChip.label}</Chip>}
      </div>

      {!available ? (
        <div className="mt-3">
          <Empty>Global budget unavailable.</Empty>
        </div>
      ) : (
        <div className="mt-3 space-y-3">
          {/* ---- headline: today's spend ---- */}
          <Card>
            <div className="flex items-end justify-between gap-2">
              <div>
                <Label>Spent today</Label>
                <p className="text-lg font-semibold tabular-nums leading-tight" style={{ color: blocked ? SAGE.NEG : "#1f2937" }}>
                  {usd(daySpend, 2)}
                </p>
              </div>
              <p className="text-right text-xs tabular-nums text-slate-500">
                {dayLimit > 0 ? `${Math.min(999, (daySpend / dayLimit) * 100).toFixed(0)}% of ${usd(dayLimit, 2)}` : "no daily cap"}
              </p>
            </div>
            <Meter label="Day" spend={daySpend} warn={0} stop={dayLimit} blocked={blocked} />
            <Meter label="Hour" spend={hourSpend} warn={0} stop={hourLimit} blocked={blocked} />
            {budget?.blocked_reason && (
              <p className="rounded-lg px-2 py-1 text-xs font-medium" style={{ background: "#f6e8e8", color: SAGE.NEG }}>
                {budget.blocked_reason}
              </p>
            )}
          </Card>

          {/* ---- providers ---- */}
          <div>
            <Label>Providers</Label>
            {providers.length === 0 ? (
              <div className="mt-1">
                <Empty>No provider budget data.</Empty>
              </div>
            ) : (
              <div className="mt-1.5 space-y-2">
                {active.map((p) => {
                  const chip = statusChip(p);
                  return (
                    <Card key={p.provider}>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-slate-800">{providerLabel(p.provider)}</span>
                        <Chip tone={chip.tone}>{chip.label}</Chip>
                      </div>
                      <Meter
                        label="Day"
                        spend={num(p.daily_spend_usd) ?? 0}
                        warn={num(p.daily_soft_limit_usd) ?? 0}
                        stop={num(p.daily_hard_limit_usd) ?? 0}
                        blocked={p.status === "hard_limit"}
                      />
                      <Meter
                        label="Hour"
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
                    Guard off, no spend today: {idle.map((p) => providerLabel(p.provider)).join(", ")}
                  </p>
                )}
              </div>
            )}
          </div>

          {/* ---- DeepSeek reliability, one line ---- */}
          {q?.available && (
            <div
              className="flex items-center justify-between gap-2 px-1 text-xs text-slate-500"
              title="UTC day. Cost is estimated from tokens, not reconciled with provider billing."
            >
              <span className="tabular-nums">
                DeepSeek quant: {qFirst} calls · {qRetries} retries ({qRetryPct.toFixed(0)}%)
              </span>
              <Chip tone={qFallbacks > 0 ? "warn" : "neutral"}>
                {qFallbacks > 0 ? `${qFallbacks} fallback${qFallbacks === 1 ? "" : "s"}` : "no fallbacks"}
              </Chip>
            </div>
          )}
        </div>
      )}
    </Tile>
  );
}
