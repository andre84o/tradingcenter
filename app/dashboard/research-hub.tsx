"use client";

// Research Hub: the research tests the operator added as cards (stored in
// research_hub_cards, migration 092), a detail popup and an AI explanation
// (POST /v1/research/explain, DeepSeek) that is stored and shown again.
// A rejected or no-trade test shows the Test-Robot's AI proposal; "Godkänn
// förslag och kör igen" approves it and the nightly robot run queues it.
// The start form stays disabled until the Test-Robot queue has an API
// (today it runs from scripts on the VPS).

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
  HUB_CARDS_PATH,
  HUB_EXPERIMENTS_PATH,
  HUB_EXPLAIN_PATH,
  HUB_PERIODS,
  HUB_STRATEGIES,
  HUB_SYMBOLS,
  HUB_TIMEFRAMES,
  addCardRequest,
  approvePath,
  approveRequest,
  canApprove,
  cardState,
  cardTone,
  detailMetrics,
  exitReasons,
  explainRequest,
  pickableExperiments,
  removeCardPath,
  removeCardRequest,
  tradeCount,
  windowSharpe,
  type CardTone,
  type HubCard,
  type HubExperiment,
  type HubWindow,
  type StoredExplanation,
} from "./research-hub-model";

type ListedExperiment = HubExperiment & { evaluation_start: string; evaluation_end: string };

const DOT: Record<CardTone, string> = { warn: SAGE.AMBER, pos: SAGE.POS, neg: SAGE.NEG };

async function send(url: string, init: RequestInit): Promise<unknown> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail ? String(body.detail) : `HTTP ${res.status}`);
  }
  return res.json();
}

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

/** Same dropdown with several choices; the trigger lists the chosen ones. */
function MultiSelect({
  label,
  values,
  onChange,
  options,
  placeholder,
}: {
  label: string;
  values: string[];
  onChange: (v: string[]) => void;
  options: { value: string; label: string }[];
  placeholder: string;
}) {
  const labelOf = (v: string) => options.find((o) => o.value === v)?.label ?? v;
  return (
    <div className="flex min-w-0 flex-col gap-1 text-xs text-slate-500">
      <span>{label}</span>
      <SelectRoot
        multiple
        items={options}
        value={values}
        onValueChange={(next) => {
          if (Array.isArray(next)) {
            // Keep the option order (1h, 4h, 1d) whatever the click order.
            onChange(options.map((o) => o.value).filter((v) => next.includes(v)));
          }
        }}
      >
        <SelectTrigger
          aria-label={label}
          className="h-9 w-full rounded-lg bg-white px-2.5 text-sm text-slate-800"
          style={{ borderColor: SAGE.BORDER }}
        >
          <SelectValue>
            {(chosen: string[]) =>
              chosen.length === 0 ? (
                <span className="text-slate-400">{placeholder}</span>
              ) : (
                chosen.map(labelOf).join(", ")
              )
            }
          </SelectValue>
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
  const supabase = useMemo(() => createClient(), []);
  const [strategy, setStrategy] = useState("");
  const [timeframes, setTimeframes] = useState<string[]>([HUB_TIMEFRAMES[0]]);
  const [period, setPeriod] = useState<string>(HUB_PERIODS[0]);
  const [symbol, setSymbol] = useState("");
  const [picking, setPicking] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  // Only the cards the operator added; empty until something is added.
  const cards = useLoad(
    [apiUrl],
    async (getToken, force) => {
      const res = await apiGet<{ cards: HubCard[] }>(apiUrl, HUB_CARDS_PATH, await getToken(), force);
      return res.cards ?? [];
    },
    30_000,
  );
  const rows = cards.data ?? [];
  const open = rows.find((c) => c.id === openId) ?? null;
  const all = { value: "", label: tr.form.all };

  const remove = async (id: string) => {
    setRemoveError(null);
    try {
      await send(`${apiUrl}${removeCardPath(id)}`, removeCardRequest(await requireAccessToken(supabase)));
      if (openId === id) setOpenId(null);
      cards.reload();
    } catch (err) {
      setRemoveError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Tile id="sg-research-hub" className="md:col-span-6 xl:col-span-12">
      <div className="mb-3">
        <TileTitle>{tr.title}</TileTitle>
        <p className="mt-0.5 text-xs text-slate-500">{tr.subtitle}</p>
      </div>

      {/* Start form. The queue has no API yet, so "Starta test" stays
          disabled; strategy and symbol filter the "Lägg till kort" list. */}
      <form
        className="grid grid-cols-2 items-end gap-3 rounded-xl p-3 sm:grid-cols-6"
        style={{ background: SAGE.SURFACE_ALT }}
        onSubmit={(e) => e.preventDefault()}
      >
        <Select
          label={tr.form.strategy}
          value={strategy}
          onChange={setStrategy}
          options={[all, ...HUB_STRATEGIES.map((s) => ({ value: s, label: s }))]}
        />
        <MultiSelect
          label={tr.form.timeframe}
          values={timeframes}
          onChange={setTimeframes}
          options={HUB_TIMEFRAMES.map((v) => ({ value: v, label: v }))}
          placeholder={tr.form.timeframeNone}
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
        <button
          type="button"
          onClick={() => setPicking(true)}
          className="rounded-lg border px-3 py-1.5 text-sm font-medium"
          style={{ borderColor: SAGE.ACCENT, color: SAGE.ACCENT, background: SAGE.SURFACE }}
        >
          {tr.form.add}
        </button>
        {/* A disabled button gets no pointer events, so the tooltip sits on a wrapper. */}
        <span title={tr.form.startDisabled}>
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
        <p id="research-hub-start-hint" className="col-span-2 text-xs text-slate-500 sm:col-span-6">
          {tr.form.startDisabled} {tr.form.filterHint}
        </p>
      </form>

      {removeError && (
        <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
          {fill(tr.picker.removeError, { error: removeError })}
        </p>
      )}
      {toast && (
        <p
          role="status"
          data-testid="research-hub-toast"
          className="mt-2 rounded-lg px-3 py-2 text-sm"
          style={{ background: "#e4f0ea", color: SAGE.POS }}
        >
          {toast}
        </p>
      )}

      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {rows.length === 0 ? (
          <div className="col-span-full">
            <Status s={cards} empty={tr.empty} />
          </div>
        ) : (
          rows.map((e) => {
            const state = cardState(e);
            const tone = cardTone(state);
            const trades = tradeCount(e);
            const name = strategyDisplayName(e);
            return (
              <div
                key={e.id}
                className="relative min-w-0 rounded-xl border transition-colors hover:bg-black/[0.03]"
                style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}
              >
                <button
                  type="button"
                  data-testid="research-hub-card"
                  onClick={() => setOpenId(e.id)}
                  aria-label={fill(tr.card.open, { name })}
                  className="flex w-full flex-col gap-1.5 p-3 pr-8 text-left"
                >
                  <span className="flex items-center gap-2">
                    <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: DOT[tone] }} aria-hidden />
                    <span className="truncate text-sm font-semibold text-slate-800" title={e.name}>
                      {name}
                    </span>
                  </span>
                  <span className="truncate text-xs text-slate-500">{strategyLineageLabel(e)}</span>
                  <span className="flex flex-wrap items-center gap-2 text-xs tabular-nums text-slate-500">
                    <Chip tone={tone}>{tr.status[state]}</Chip>
                    <span>{e.symbol}</span>
                    <span>{trades !== null ? fill(tr.card.trades, { n: trades }) : tr.card.noTrades}</span>
                  </span>
                </button>
                <button
                  type="button"
                  data-testid="research-hub-card-remove"
                  onClick={() => remove(e.id)}
                  aria-label={fill(tr.card.remove, { name })}
                  title={fill(tr.card.remove, { name })}
                  className="absolute right-1.5 top-1.5 inline-flex h-6 w-6 items-center justify-center rounded-md text-slate-400 hover:bg-black/[0.05] hover:text-slate-600"
                >
                  ×
                </button>
              </div>
            );
          })
        )}
      </div>

      {picking && (
        <ResearchHubPicker
          apiUrl={apiUrl}
          strategy={strategy}
          symbol={symbol}
          cardIds={rows.map((c) => c.id)}
          onAdded={cards.reload}
          onClose={() => setPicking(false)}
        />
      )}
      {open && (
        <ResearchHubDetail
          apiUrl={apiUrl}
          experiment={open}
          onExplained={cards.reload}
          onApproved={() => {
            setOpenId(null);
            setToast(tr.modal.queuedToast);
            cards.reload();
          }}
          onClose={() => setOpenId(null)}
        />
      )}
    </Tile>
  );
}

function ResearchHubPicker({
  apiUrl,
  strategy,
  symbol,
  cardIds,
  onAdded,
  onClose,
}: {
  apiUrl: string;
  strategy: string;
  symbol: string;
  cardIds: string[];
  onAdded: () => void;
  onClose: () => void;
}) {
  const t = useT();
  const tr = t.researchHub;
  const locale = useDateLocale();
  const supabase = useMemo(() => createClient(), []);
  const [adding, setAdding] = useState<string | null>(null);
  const [added, setAdded] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  const experiments = useLoad([apiUrl], async (getToken, force) => {
    const res = await apiGet<{ experiments: ListedExperiment[] }>(apiUrl, HUB_EXPERIMENTS_PATH, await getToken(), force);
    return res.experiments ?? [];
  });
  const rows = pickableExperiments(experiments.data ?? [], strategy, symbol, [...cardIds, ...added]);
  const date = (v: string) => new Date(v).toLocaleDateString(locale);

  const add = async (id: string) => {
    setAdding(id);
    setError(null);
    try {
      await send(`${apiUrl}${HUB_CARDS_PATH}`, addCardRequest(id, await requireAccessToken(supabase)));
      setAdded((prev) => [...prev, id]);
      onAdded();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setAdding(null);
    }
  };

  return (
    <AgentModal onClose={onClose}>
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-lg font-semibold text-slate-800">{tr.picker.title}</h3>
          <p className="text-xs text-slate-500">{tr.picker.hint}</p>
        </div>
        <button type="button" onClick={onClose} className="rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-black/[0.05]">
          {tr.modal.close}
        </button>
      </div>
      {error && (
        <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
          {fill(tr.picker.error, { error })}
        </p>
      )}
      <div className="sage-scroll mt-3 min-h-0 flex-1 space-y-2 overflow-y-auto">
        {rows.length === 0 ? (
          <Status s={experiments} empty={tr.picker.empty} />
        ) : (
          rows.map((e) => {
            const state = cardState(e);
            const trades = tradeCount(e);
            return (
              <div
                key={e.id}
                data-testid="research-hub-pick"
                className="flex items-center justify-between gap-3 rounded-lg p-2.5"
                style={{ background: SAGE.SURFACE_ALT }}
              >
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium text-slate-800" title={e.name}>
                    {strategyDisplayName(e)}
                  </span>
                  <span className="block truncate text-xs text-slate-500">
                    {e.lineage} · {e.symbol} · {date(e.evaluation_start)}–{date(e.evaluation_end)} ·{" "}
                    {trades !== null ? fill(tr.card.trades, { n: trades }) : tr.card.noTrades} · {tr.status[state]}
                  </span>
                </span>
                <button
                  type="button"
                  onClick={() => add(e.id)}
                  disabled={adding !== null}
                  className="shrink-0 rounded-lg px-3 py-1 text-sm font-medium text-white disabled:opacity-60"
                  style={{ background: SAGE.ACCENT }}
                >
                  {adding === e.id ? tr.picker.adding : tr.picker.add}
                </button>
              </div>
            );
          })
        )}
      </div>
    </AgentModal>
  );
}

function ResearchHubDetail({
  apiUrl,
  experiment: e,
  onExplained,
  onApproved,
  onClose,
}: {
  apiUrl: string;
  experiment: HubCard;
  onExplained: () => void;
  onApproved: () => void;
  onClose: () => void;
}) {
  const t = useT();
  const tr = t.researchHub;
  const locale = useDateLocale();
  const supabase = useMemo(() => createClient(), []);
  const [explaining, setExplaining] = useState(false);
  // A new answer from this session; otherwise the stored one on the card.
  const [fresh, setFresh] = useState<StoredExplanation | null>(null);
  const [explainError, setExplainError] = useState<string | null>(null);
  const [approving, setApproving] = useState(false);
  const [approveError, setApproveError] = useState<string | null>(null);
  const proposal = e.ai_proposal ?? null;
  const shown = fresh ?? e.explanation;
  const outdated = fresh === null && e.explanation !== null && e.explanation.current === false;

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
      const answer = (await send(
        `${apiUrl}${HUB_EXPLAIN_PATH}`,
        explainRequest(e.id, await requireAccessToken(supabase)),
      )) as StoredExplanation;
      setFresh(answer);
      onExplained();
    } catch (err) {
      setExplainError(err instanceof Error ? err.message : String(err));
    } finally {
      setExplaining(false);
    }
  };

  // Marks the proposal approved; the nightly robot run queues the rerun.
  const approve = async () => {
    if (!proposal) return;
    setApproving(true);
    setApproveError(null);
    try {
      await send(`${apiUrl}${approvePath(proposal.id)}`, approveRequest(await requireAccessToken(supabase)));
      onApproved();
    } catch (err) {
      setApproveError(err instanceof Error ? err.message : String(err));
      setApproving(false);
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

        {proposal && (
          <div data-testid="research-hub-proposal" className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
            <Label>{tr.modal.proposalTitle}</Label>
            <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">{proposal.explanation}</p>
            {proposal.parameter && proposal.proposed_value !== null && (
              <p className="mt-1 text-sm font-medium text-slate-800">
                {fill(tr.modal.proposalChange, {
                  parameter: proposal.parameter,
                  from: proposal.current_value ?? "—",
                  to: proposal.proposed_value,
                })}
              </p>
            )}
            {proposal.status === "invalid" && (
              <p className="mt-1 text-xs" style={{ color: SAGE.AMBER }}>{tr.modal.proposalInvalid}</p>
            )}
            {proposal.status === "approved" && (
              <p className="mt-1 text-xs text-slate-500">{tr.modal.proposalApproved}</p>
            )}
            {proposal.status === "queued" && proposal.rerun_entry_id && (
              <p className="mt-1 text-xs text-slate-500">{fill(tr.modal.proposalQueued, { entry: proposal.rerun_entry_id })}</p>
            )}
            {canApprove(proposal) && (
              <button
                type="button"
                onClick={approve}
                disabled={approving}
                className="mt-2 rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {approving ? tr.modal.approving : tr.modal.approve}
              </button>
            )}
            {approveError && (
              <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
                {fill(tr.modal.approveError, { error: approveError })}
              </p>
            )}
          </div>
        )}

        <div className="rounded-xl p-3" style={{ background: SAGE.SURFACE_ALT }}>
          <div className="flex items-center justify-between gap-2">
            <Label>{tr.modal.aiTitle}</Label>
            {/* A current stored answer needs no new call; an outdated one can be redone. */}
            {(!shown || outdated) && (
              <button
                type="button"
                onClick={explain}
                disabled={explaining}
                className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {explaining ? tr.modal.explaining : shown ? tr.modal.explainAgain : tr.modal.explain}
              </button>
            )}
          </div>
          {explainError && (
            <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
              {fill(tr.modal.aiError, { error: explainError })}
            </p>
          )}
          {shown && (
            <div className="mt-2">
              {outdated && (
                <p className="mb-1 text-xs" style={{ color: SAGE.AMBER }}>
                  {tr.modal.aiOutdated}
                </p>
              )}
              <p data-testid="research-hub-explanation" className="whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
                {shown.explanation}
              </p>
              <p className="mt-1 text-xs text-slate-400">
                {fill(tr.modal.aiSaved, { date: new Date(shown.created_at).toLocaleString(locale) })}
                {" · "}
                {fill(tr.modal.aiCost, {
                  provider: shown.provider,
                  model: shown.model,
                  cost: (num(shown.estimated_cost_usd) ?? 0).toFixed(4),
                })}
              </p>
            </div>
          )}
        </div>
      </div>
    </AgentModal>
  );
}
