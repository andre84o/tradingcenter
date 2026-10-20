"use client";

// Research Hub: one card per persisted walk-forward research test, a detail
// popup and an operator-triggered AI explanation (POST /v1/research/explain,
// DeepSeek). Read only: the start form is shown but disabled until the
// Test-Robot queue has an API (today it runs from scripts on the VPS).

import { useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import {
  Select as SelectRoot,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";
import { fill, labelFor, useDateLocale } from "@/app/i18n/labels";
import { SAGE, num, pct, usd } from "./sage-ui";
import { AgentModal, Chip, Label, Status, Tile, TileTitle, apiGet, useLoad } from "./sage-live-tiles";
import { strategyDisplayName, strategyLineageLabel } from "./strategy-identity";
import {
  HUB_EXPERIMENTS_PATH,
  HUB_EXPLAIN_PATH,
  HUB_PERIODS,
  HUB_STRATEGIES,
  HUB_SYMBOLS,
  HUB_TIMEFRAMES,
  cardState,
  cardTone,
  detailMetrics,
  exitReasons,
  explainRequest,
  filterExperiments,
  tradeCount,
  windowSharpe,
  type CardTone,
  type HubExperiment,
  type HubWindow,
} from "./research-hub-model";

type ListedExperiment = HubExperiment & { evaluation_start: string; evaluation_end: string };

const DOT: Record<CardTone, string> = { warn: SAGE.AMBER, pos: SAGE.POS, neg: SAGE.NEG };

type Explanation = {
  explanation: string;
  provider: string;
  model: string;
  estimated_cost_usd: string;
  cached: boolean;
};

function Select({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[];
}) {
  // Custom dropdown (not a native <select>, whose list the OS draws with
  // square corners): rounded trigger and a rounded, shadowed list.
  return (
    <div className="flex min-w-0 flex-col gap-1 text-xs text-slate-500">
      <span>{label}</span>
      <SelectRoot
        items={options}
        value={value}
        onValueChange={(next) => {
          if (typeof next === "string") onChange(next);
        }}
      >
        <SelectTrigger
          aria-label={label}
          className="h-9 w-full rounded-lg bg-white px-2.5 text-sm text-slate-800"
          style={{ borderColor: SAGE.BORDER }}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectContent
          className="rounded-xl border bg-white p-1 shadow-lg ring-0"
          style={{ borderColor: SAGE.BORDER }}
        >
          {options.map((o) => (
            <SelectItem
              key={o.value}
              value={o.value}
              className="rounded-lg px-2.5 py-1.5 text-sm text-slate-700 focus:bg-[#e9f1ea] focus:text-slate-900"
            >
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </SelectRoot>
    </div>
  );
}

export function ResearchHub({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const tr = t.researchHub;
  const [strategy, setStrategy] = useState("");
  const [timeframe, setTimeframe] = useState<string>(HUB_TIMEFRAMES[0]);
  const [period, setPeriod] = useState<string>(HUB_PERIODS[0]);
  const [symbol, setSymbol] = useState("");
  const [open, setOpen] = useState<ListedExperiment | null>(null);

  const experiments = useLoad(
    [apiUrl],
    async (getToken, force) => {
      const res = await apiGet<{ experiments: ListedExperiment[] }>(apiUrl, HUB_EXPERIMENTS_PATH, await getToken(), force);
      return res.experiments ?? [];
    },
    30_000,
  );
  const rows = filterExperiments(experiments.data ?? [], strategy, symbol);
  const all = { value: "", label: tr.form.all };

  return (
    <Tile id="sg-research-hub" className="md:col-span-6 xl:col-span-12">
      <div className="mb-3">
        <TileTitle>{tr.title}</TileTitle>
        <p className="mt-0.5 text-xs text-slate-500">{tr.subtitle}</p>
      </div>

      {/* Start form. The queue has no API yet, so the button stays disabled;
          strategy and symbol already filter the cards. */}
      <form
        className="grid grid-cols-2 items-end gap-3 rounded-xl p-3 sm:grid-cols-5"
        style={{ background: SAGE.SURFACE_ALT }}
        onSubmit={(e) => e.preventDefault()}
      >
        <Select
          label={tr.form.strategy}
          value={strategy}
          onChange={setStrategy}
          options={[all, ...HUB_STRATEGIES.map((s) => ({ value: s, label: s }))]}
        />
        <Select
          label={tr.form.timeframe}
          value={timeframe}
          onChange={setTimeframe}
          options={HUB_TIMEFRAMES.map((v) => ({ value: v, label: v }))}
        />
        <Select
          label={tr.form.period}
          value={period}
          onChange={setPeriod}
          options={HUB_PERIODS.map((v) => ({ value: v, label: tr.form.periods[v] }))}
        />
        <Select
          label={tr.form.symbol}
          value={symbol}
          onChange={setSymbol}
          options={[all, ...HUB_SYMBOLS.map((s) => ({ value: s, label: s }))]}
        />
        {/* A disabled button gets no pointer events, so the tooltip sits on a wrapper. */}
        <span title={tr.form.startDisabled} className="col-span-2 sm:col-span-1">
          <button
            type="submit"
            disabled
            aria-disabled="true"
            aria-describedby="research-hub-start-hint"
            className="w-full cursor-not-allowed rounded-lg px-3 py-1.5 text-sm font-medium text-white opacity-50"
            style={{ background: SAGE.ACCENT }}
          >
            {tr.form.start}
          </button>
        </span>
        <p id="research-hub-start-hint" className="col-span-2 text-xs text-slate-500 sm:col-span-5">
          {tr.form.startDisabled} {tr.form.filterHint}
        </p>
      </form>

      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {rows.length === 0 ? (
          <div className="col-span-full">
            <Status s={experiments} empty={tr.empty} />
          </div>
        ) : (
          rows.map((e) => {
            const state = cardState(e);
            const tone = cardTone(state);
            const trades = tradeCount(e);
            const name = strategyDisplayName(e);
            return (
              <button
                key={e.id}
                type="button"
                data-testid="research-hub-card"
                onClick={() => setOpen(e)}
                aria-label={fill(tr.card.open, { name })}
                className="flex min-w-0 flex-col gap-1.5 rounded-xl border p-3 text-left transition-colors hover:bg-black/[0.03]"
                style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-semibold text-slate-800" title={e.name}>
                    {name}
                  </span>
                  <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: DOT[tone] }} aria-hidden />
                </span>
                <span className="truncate text-xs text-slate-500">{strategyLineageLabel(e)}</span>
                <span className="flex flex-wrap items-center gap-2 text-xs tabular-nums text-slate-500">
                  <Chip tone={tone}>{tr.status[state]}</Chip>
                  <span>{e.symbol}</span>
                  <span>{trades !== null ? fill(tr.card.trades, { n: trades }) : tr.card.noTrades}</span>
                </span>
              </button>
            );
          })
        )}
      </div>

      {open && <ResearchHubDetail apiUrl={apiUrl} experiment={open} onClose={() => setOpen(null)} />}
    </Tile>
  );
}

function ResearchHubDetail({
  apiUrl,
  experiment: e,
  onClose,
}: {
  apiUrl: string;
  experiment: ListedExperiment;
  onClose: () => void;
}) {
  const t = useT();
  const tr = t.researchHub;
  const locale = useDateLocale();
  const supabase = useMemo(() => createClient(), []);
  const [explaining, setExplaining] = useState(false);
  const [explained, setExplained] = useState<Explanation | null>(null);
  const [explainError, setExplainError] = useState<string | null>(null);

  const windows = useLoad([apiUrl, e.id], async (getToken, force) => {
    const res = await apiGet<{ windows: HubWindow[] }>(
      apiUrl, `/v1/research/experiments/${e.id}/windows`, await getToken(), force,
    );
    return res.windows ?? [];
  });
  const m = detailMetrics(e);
  const sharpe = windowSharpe(windows.data ?? []);
  const exits = Object.entries(exitReasons(e));
  const state = cardState(e);
  const date = (v: string) => new Date(v).toLocaleDateString(locale);

  const explain = async () => {
    setExplaining(true);
    setExplainError(null);
    try {
      const res = await fetch(
        `${apiUrl}${HUB_EXPLAIN_PATH}`,
        explainRequest(e.id, await requireAccessToken(supabase)),
      );
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail ? String(body.detail) : `HTTP ${res.status}`);
      }
      setExplained((await res.json()) as Explanation);
    } catch (err) {
      setExplainError(err instanceof Error ? err.message : String(err));
    } finally {
      setExplaining(false);
    }
  };

  const rows: { k: string; label: string; value: string; color?: string }[] = [
    { k: "trades", label: tr.modal.trades, value: m.trades !== null ? String(m.trades) : "—" },
    {
      k: "pnl",
      label: tr.modal.pnl,
      value: m.netPnlUsd !== null ? usd(m.netPnlUsd, 2) : "—",
      color: m.netPnlUsd !== null ? (m.netPnlUsd >= 0 ? SAGE.POS : SAGE.NEG) : undefined,
    },
    { k: "compound", label: tr.modal.compound, value: m.compoundReturnPct !== null ? pct(m.compoundReturnPct, 2) : "—" },
    { k: "win", label: tr.modal.winRate, value: m.winRatePct !== null ? `${m.winRatePct.toFixed(1)}%` : "—" },
    { k: "sharpe", label: tr.modal.sharpe, value: sharpe !== null ? sharpe.toFixed(2) : "—" },
    {
      k: "dd",
      label: tr.modal.maxDrawdown,
      value: m.maxDrawdownPct !== null ? `${m.maxDrawdownPct.toFixed(2)}%` : "—",
      color: SAGE.NEG,
    },
    { k: "evidence", label: tr.modal.evidence, value: m.evidenceLevel ?? "—" },
  ];

  return (
    <AgentModal onClose={onClose}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-lg font-semibold text-slate-800" title={e.name}>
            {strategyDisplayName(e)}
          </h3>
          <p className="text-xs text-slate-500">
            {e.lineage} · {e.symbol} · {tr.modal.period} {date(e.evaluation_start)}–{date(e.evaluation_end)}
            {windows.data ? ` · ${fill(tr.modal.windows, { n: windows.data.length })}` : ""}
          </p>
        </div>
        <span className="flex items-center gap-2">
          <Chip tone={cardTone(state)}>{tr.status[state]}</Chip>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-black/[0.05]"
          >
            {tr.modal.close}
          </button>
        </span>
      </div>

      <div className="sage-scroll mt-4 min-h-0 flex-1 space-y-4 overflow-y-auto">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {rows.map((r) => (
            <div key={r.k} className="rounded-lg p-2" style={{ background: SAGE.SURFACE_ALT }}>
              <Label>{r.label}</Label>
              <p className="text-sm font-semibold tabular-nums" style={{ color: r.color ?? "#1f2937" }}>
                {r.value}
              </p>
            </div>
          ))}
        </div>

        <div>
          <Label>{tr.modal.exitReasons}</Label>
          {exits.length === 0 ? (
            <p className="mt-1 text-xs text-slate-500">{tr.modal.noExits}</p>
          ) : (
            <div className="mt-1 space-y-0.5">
              {exits.map(([k, v]) => (
                <div key={k} className="flex items-center justify-between text-xs tabular-nums">
                  <span className="text-slate-600">{labelFor(t.common.enums.exitReason, k)}</span>
                  <span className="text-slate-500">{num(v) ?? v}</span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="rounded-xl p-3" style={{ background: SAGE.SURFACE_ALT }}>
          <div className="flex items-center justify-between gap-2">
            <Label>{tr.modal.aiTitle}</Label>
            <button
              type="button"
              onClick={explain}
              disabled={explaining}
              className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
              style={{ background: SAGE.ACCENT }}
            >
              {explaining ? tr.modal.explaining : tr.modal.explain}
            </button>
          </div>
          {explainError && (
            <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
              {fill(tr.modal.aiError, { error: explainError })}
            </p>
          )}
          {explained && (
            <div className="mt-2">
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-slate-700">{explained.explanation}</p>
              <p className="mt-1 text-xs text-slate-400">
                {fill(tr.modal.aiCost, {
                  provider: explained.provider,
                  model: explained.model,
                  cost: (num(explained.estimated_cost_usd) ?? 0).toFixed(4),
                })}
                {explained.cached ? ` · ${tr.modal.aiCached}` : ""}
              </p>
            </div>
          )}
        </div>
      </div>
    </AgentModal>
  );
}
