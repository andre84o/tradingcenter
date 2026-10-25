"use client";

// Research Hub, Research Validation v2: one card per original strategy and
// symbol (a lineage of validation batches). The card shows the latest
// generation's block progress; the popup shows every block, the blocks
// together, generation 0's locked holdout, the comparison with the parent
// generation, the generation history and, only after the run finished, the
// AI analysis with its proposals, and the validation analysis (CVaR,
// liquidity stress, regime performance). Every figure comes from the backend
// (GET /v1/research/queue "batches"); buttons only append to or change the
// queue, the Test-Robot runs the tests.

import { useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";
import { fill, useDateLocale } from "@/app/i18n/labels";
import { SAGE, pct, usd } from "./sage-ui";
import { AgentModal, Chip, Label } from "./sage-live-tiles";
import { DeleteControl } from "./delete-control";
import { CopyName } from "./copy-name";
import { RunNowControl } from "./research-hub-run-now";
import { deleteRequest, queueDeletePath } from "./delete-model";
import {
  AiAnalysisBasisView,
  AnalysisComparisonView,
  AnalysisWaiting,
  ProposalBasisLine,
  ResearchAnalysisPanel,
} from "./research-analysis";
import { analysisState } from "./research-analysis-model";
import { challengerReasonText, fullValidationPath, paperOnlyBlockers } from "./strategy-lab-model";
import {
  approvePath,
  approveRequest,
  batchTone,
  blockFigures,
  blockTone,
  canRemoveBatch,
  changesText,
  classificationTone,
  declinePath,
  declineRequest,
  fullValidationOffer,
  fullValidationRequest,
  VALIDATED_STRATEGY_STATUSES,
  jobRunNow,
  hubCopyText,
  archiveLineagePath,
  archiveLineageRequest,
  unarchiveLineagePath,
  variantSymbolPath,
  variantSymbolRequest,
  resetPath,
  resetRequest,
  runNowPath,
  runNowRequest,
  runnableEntry,
  isShortBatch,
  isTwoSidedBatch,
  resettableBlocks,
  sideRows,
  type BatchBlockMetrics,
  type HubBatch,
  type SideCheck,
  type HubJob,
  type JobTone,
  type LineageCard,
  type RunNowView,
} from "./research-hub-model";

const DOT: Record<JobTone, string> = { warn: SAGE.AMBER, pos: SAGE.POS, neg: SAGE.NEG, neutral: "#94a3b8" };

/** A refusal list from the backend (409 {detail: {refusals}}), kept as codes. */
class Refused extends Error {
  constructor(readonly refusals: string[]) {
    super(refusals.join(", "));
  }
}

async function send(url: string, init: RequestInit): Promise<unknown> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    const detail = body?.detail;
    if (detail && typeof detail === "object" && Array.isArray(detail.refusals)) {
      throw new Refused(detail.refusals.map(String));
    }
    throw new Error(detail ? String(detail) : `HTTP ${res.status}`);
  }
  return res.json();
}

const signColor = (v: number | null) => (v === null ? undefined : v >= 0 ? SAGE.POS : SAGE.NEG);

function batchName(batch: HubBatch): string {
  return batch.strategy_full_name?.trim() || batch.profile_label || batch.profile;
}

/** The card of one lineage: the latest generation's progress. */
export function BatchCard({
  card,
  onOpen,
  onRunNow,
  runningNow,
  runNow,
  deletion,
  onDelete,
}: {
  card: LineageCard;
  onOpen: (batchId: string) => void;
  onRunNow: (entryId: string) => void;
  runningNow: string | null;
  /** What the "Kör nu" area shows (batchRunNow). */
  runNow: RunNowView;
  /** The operator deletion of the latest batch (its first block's job). */
  deletion?: { allowed: boolean; reason: string | null };
  onDelete?: () => Promise<void>;
}) {
  const t = useT();
  const tr = t.researchHub;
  const b = card.latest;
  const tone = batchTone(b.state);
  const dev = blockFigures(b.development.aggregate);
  const proposals = b.proposals.filter((p) => p.can_approve).length;
  const cardStatus =
    card.batches.map((x) => x.strategy_status ?? "").find((v) => v !== "validated" && VALIDATED_STRATEGY_STATUSES.includes(v)) ??
    (card.batches.some((x) => x.strategy_status === "validated") ? "validated" : null);
  return (
    <div
      data-testid="research-hub-batch-card"
      className="relative flex min-w-0 flex-col overflow-hidden rounded-xl border"
      style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}
    >
      {deletion && onDelete && (
        <span className="absolute right-2 top-2 z-10">
          <DeleteControl deletion={deletion} what={t.common.delete.what.test} onDelete={onDelete} />
        </span>
      )}
      <button
        type="button"
        onClick={() => onOpen(b.batch_id)}
        aria-label={fill(tr.card.open, { name: batchName(b) })}
        className="flex min-w-0 flex-1 flex-col gap-1.5 p-3 text-left transition-colors hover:bg-black/[0.03]"
      >
        <span className={`flex items-center gap-2${deletion ? " pr-7" : ""}`}>
          <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: DOT[tone] }} aria-hidden />
          <CopyName
            text={hubCopyText(batchName(b), b.strategy_number, b.profile)}
            hint={tr.form.copyName}
            copiedLabel={tr.form.copied}
            className="text-sm font-semibold text-slate-800"
          >
            {batchName(b)}
            {b.strategy_number ? <span className="ml-1.5 font-normal text-slate-400">#{b.strategy_number}</span> : null}
          </CopyName>
          {(isShortBatch(b) || isTwoSidedBatch(b)) && (
            <span
              data-testid="research-hub-short-badge"
              className="rounded px-1.5 py-0.5 text-[10px] font-semibold"
              style={{ color: SAGE.AMBER, border: `1px solid ${SAGE.AMBER}` }}
            >
              {isTwoSidedBatch(b) ? tr.batch.twoSidedBadge : tr.batch.shortBadge}
            </span>
          )}
        </span>
        <span className="truncate text-xs text-slate-500">
          {b.profile_label ?? b.profile} · {b.symbol} ·{" "}
          {b.generation === 0 ? tr.batch.original : fill(tr.batch.generation, { n: b.generation })}
        </span>
        {/* The profile key, as the Strategi picker shows and searches it. */}
        <code className="truncate font-mono text-[11px] text-slate-500" title={b.profile}>
          {b.profile}
        </code>
        {/* One segment per block: progress and status at a glance. */}
        <span className="flex gap-1" aria-label={fill(tr.batch.progress, b.progress)}>
          {b.blocks.map((block) => (
            <span
              key={block.block}
              title={`${fill(tr.batch.block, { n: block.block })} · ${tr.batch.kinds[block.kind]} · ${
                (tr.batch.blockStatus as Record<string, string>)[block.status] ?? block.status
              }`}
              className="h-1.5 flex-1 rounded-full"
              style={{
                background: DOT[blockTone(block.status)],
                opacity: block.status === "pending" ? 0.35 : 1,
                outline: block.holdout ? `1px dashed ${SAGE.AMBER}` : undefined,
                outlineOffset: 1,
              }}
            />
          ))}
        </span>
        <span className="flex flex-wrap items-center gap-2 text-xs tabular-nums text-slate-500">
          <Chip tone={tone}>{(tr.batch.state as Record<string, string>)[b.state] ?? b.state}</Chip>
          <span>{fill(tr.batch.progress, b.progress)}</span>
          {dev.trades !== null && b.development.aggregate.blocks_finished ? (
            <span>{fill(tr.card.trades, { n: dev.trades })}</span>
          ) : null}
          {dev.netPnlUsd !== null && b.development.aggregate.blocks_finished ? (
            <span style={{ color: signColor(dev.netPnlUsd) }}>{usd(dev.netPnlUsd, 2)}</span>
          ) : null}
          {proposals > 0 && <Chip tone="accent">{fill(tr.batch.proposalsTitle, { n: proposals })}</Chip>}
          {card.batches.length > 1 && <Chip tone="neutral">{fill(tr.batch.generation, { n: b.generation })}</Chip>}
          {/* The strategy passed full validation or became a Challenger
              (any generation of this card): it lives under "Visa validerade". */}
          {cardStatus && (
            <Chip tone="pos">
              {cardStatus === "validated" ? tr.validatedView.validated : tr.validatedView.challenger}
            </Chip>
          )}
        </span>
      </button>
      <RunNowControl
        view={runNow}
        sending={runNow.entryId !== null && runningNow === runNow.entryId}
        disabled={runningNow !== null}
        onRunNow={() => runNow.entryId && onRunNow(runNow.entryId)}
      />
    </div>
  );
}

function Figures({ m }: { m: BatchBlockMetrics | null }) {
  const t = useT();
  const tr = t.researchHub;
  const f = blockFigures(m);
  if (!m) return <span className="text-slate-400">—</span>;
  return (
    <span className="flex flex-wrap gap-x-3 gap-y-0.5 tabular-nums">
      <span>{f.trades !== null ? fill(tr.card.trades, { n: f.trades }) : tr.card.noTrades}</span>
      {f.netPnlUsd !== null && <span style={{ color: signColor(f.netPnlUsd) }}>{usd(f.netPnlUsd, 2)}</span>}
      {f.returnPct !== null && <span style={{ color: signColor(f.returnPct) }}>{pct(f.returnPct, 2)}</span>}
      {f.maxDrawdownPct !== null && <span>DD {f.maxDrawdownPct.toFixed(2)}%</span>}
      {f.feesUsd !== null && <span>{tr.modal.fees}: {usd(f.feesUsd, 2)}</span>}
      {f.sharpe !== null && <span>{tr.batch.sharpe} {f.sharpe.toFixed(2)}</span>}
      {f.windows !== null && <span>{fill(tr.batch.windows, { n: f.windows })}</span>}
      {f.testedShare !== null && <span>{fill(tr.batch.tested, { share: `${Math.round(f.testedShare * 100)}%` })}</span>}
    </span>
  );
}

/** A two-sided strategy's result per side: trades, win rate, net, and
 *  which side lost money (every side must be net positive). */
function SideTable({ check, compact = false }: { check: SideCheck | null | undefined; compact?: boolean }) {
  const t = useT();
  const tr = t.researchHub.batch;
  const rows = sideRows(check);
  if (rows.length === 0) return null;
  return (
    <div data-testid="research-hub-sides" className={compact ? "mt-1" : "mt-2"}>
      {!compact && <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{tr.sidesTitle}</p>}
      <table className="mt-0.5 w-full text-xs tabular-nums text-slate-600">
        {!compact && (
          <thead>
            <tr className="text-left text-slate-500">
              <th className="py-0.5 pr-2 font-medium" />
              <th className="py-0.5 pr-2 font-medium">{tr.sideTrades}</th>
              <th className="py-0.5 pr-2 font-medium">{tr.sideWinRate}</th>
              <th className="py-0.5 pr-2 font-medium">{tr.sideNet}</th>
              <th className="py-0.5" />
            </tr>
          </thead>
        )}
        <tbody>
          {rows.map((r) => (
            <tr key={r.side}>
              <td className="py-0.5 pr-2 font-semibold text-slate-800">{r.side}</td>
              <td className="py-0.5 pr-2">{compact ? fill(t.researchHub.card.trades, { n: r.trades }) : r.trades}</td>
              <td className="py-0.5 pr-2">{r.winRatePct !== null ? `${Math.round(r.winRatePct)} %` : "—"}</td>
              <td className="py-0.5 pr-2" style={{ color: signColor(r.netUsd) }}>{usd(r.netUsd, 2)}</td>
              <td className="py-0.5 text-right" style={{ color: r.positive ? SAGE.POS : SAGE.NEG }} aria-hidden>
                {r.trades > 0 ? (r.positive ? "✓" : "✗") : ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!compact && check && check.failing_sides.length > 0 && (
        <p className="mt-1 text-xs font-medium" style={{ color: SAGE.NEG }}>
          {fill(tr.sideFailing, { sides: check.failing_sides.join(", ") })}
        </p>
      )}
    </div>
  );
}

/** CVaR, liquidity stress and regime performance of a batch's development
 *  blocks (computed by the backend), or why they are not shown yet. */
function ValidationAnalysis({ batch }: { batch: HubBatch }) {
  const ta = useT().researchAnalysis;
  const view = analysisState({
    analysis_ready: batch.analysis_ready,
    progress: batch.progress,
    analysis: batch.development.analysis,
  });
  return (
    <div data-testid="research-hub-risk-analysis" className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
      <Label>{ta.title}</Label>
      <div className="mt-1">
        {view.state === "waiting" ? (
          <AnalysisWaiting done={view.done} total={view.total} />
        ) : view.state === "unavailable" ? (
          <p className="text-xs text-slate-500">{ta.unavailable}</p>
        ) : (
          <ResearchAnalysisPanel analysis={batch.development.analysis!} />
        )}
      </div>
    </div>
  );
}

/** The popup of one lineage: generation tabs and the selected batch. */
export function BatchDetail({
  apiUrl,
  card,
  initialBatchId,
  onChanged,
  onClose,
  allBatches = [],
  jobs = [],
}: {
  apiUrl: string;
  card: LineageCard;
  initialBatchId: string | null;
  onChanged: (message: string) => void;
  onClose: () => void;
  /** Every batch of the queue: the other symbol's test lives on another card. */
  allBatches?: HubBatch[];
  jobs?: HubJob[];
}) {
  const t = useT();
  const tr = t.researchHub;
  const cp = t.lab.strategy.challengerPath;
  const outcome = t.lab.strategy.hubOutcome.short as Record<string, string>;
  const locale = useDateLocale();
  const supabase = useMemo(() => createClient(), []);
  const [batchId, setBatchId] = useState<string | null>(initialBatchId);
  const b = card.batches.find((x) => x.batch_id === batchId) ?? card.latest;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The API's refusal of "Kör full validering", shown in the box itself:
  // the queue cannot tell that PAPER will refuse the strategy, and the
  // general error line at the bottom of the popup is off screen on a phone.
  const [fvRefusals, setFvRefusals] = useState<string[] | null>(null);
  // "Kör nu" for a queued full validation, in its own box (its error too).
  const [fvRunSending, setFvRunSending] = useState(false);
  const [fvRunError, setFvRunError] = useState<string | null>(null);
  // "Testa på <symbol>" (an approved variant on another standard symbol):
  // its own error line in its box, visible on a phone.
  const [vsBusy, setVsBusy] = useState<string | null>(null);
  const [vsError, setVsError] = useState<string | null>(null);
  const vs = tr.batch.variantSymbol;
  const vsReason = (code: string) => (vs.refusals as Record<string, string>)[code] ?? code.replace(/_/g, " ");
  const testOnSymbol = async (symbol: string) => {
    setVsBusy(symbol);
    setVsError(null);
    try {
      const res = (await send(
        `${apiUrl}${variantSymbolPath(b.batch_id)}`,
        variantSymbolRequest(symbol, await requireAccessToken(supabase)),
      )) as { entry: { id: string } };
      onChanged(fill(vs.queued, { symbol, entry: res.entry.id }));
    } catch (err) {
      setVsError(fill(vs.refused, { symbol, reason: err instanceof Error ? err.message : String(err) }));
      setVsBusy(null);
    }
  };
  const date = (v: string) => new Date(v).toLocaleDateString(locale);
  const parent = card.batches.find((x) => x.batch_id === b.parent_batch_id) ?? null;

  const act = async (url: string, init: (token: string) => RequestInit, message: (res: unknown) => string) => {
    setBusy(true);
    setError(null);
    try {
      const res = await send(`${apiUrl}${url}`, init(await requireAccessToken(supabase)));
      onChanged(message(res));
    } catch (err) {
      setError(
        err instanceof Refused
          ? err.refusals.map((code) => challengerReasonText(code, cp.reasons as Record<string, string>, outcome)).join(" · ")
          : err instanceof Error
            ? err.message
            : String(err),
      );
      setBusy(false);
    }
  };
  // "Kör full validering" from the Research Hub (same API and rules as
  // Strategy Lab's "Vägen till Challenger"); only on the newest generation.
  const isNewest = b.batch_id === card.latest.batch_id;
  const offer = isNewest ? fullValidationOffer(allBatches, jobs, b.candidate_id, b.strategy_status) : { state: "none" as const };

  const dev = b.development;
  const devBlocks = dev.blocks.join("–");
  const analysisStatus = b.analysis?.status ?? null;

  return (
    <AgentModal onClose={onClose}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex min-w-0 text-lg font-semibold text-slate-800">
            <CopyName
              text={hubCopyText(batchName(b), b.strategy_number, b.profile)}
              hint={tr.form.copyName}
              copiedLabel={tr.form.copied}
            >
              {batchName(b)}
            </CopyName>
          </h3>
          <p className="text-xs text-slate-500">
            {b.profile_label ?? b.profile} · {b.symbol} ·{" "}
            {b.generation === 0 ? tr.batch.original : fill(tr.batch.generation, { n: b.generation })}
          </p>
          <code className="block break-all font-mono text-[11px] text-slate-500">{b.profile}</code>
          {(isShortBatch(b) || isTwoSidedBatch(b)) && (
            <p data-testid="research-hub-short-note" className="mt-1 text-xs" style={{ color: SAGE.AMBER }}>
              {isTwoSidedBatch(b) ? tr.batch.twoSidedNote : tr.batch.shortNote}
            </p>
          )}
        </div>
        <span className="flex items-center gap-2">
          {/* Arkivera / Återställ the whole card (every generation). */}
          {(card.latest.archived || (b.state !== "pending" && b.state !== "running" && b.state !== "in_progress")) && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void act(
                  (card.latest.archived ? unarchiveLineagePath : archiveLineagePath)(card.root),
                  archiveLineageRequest,
                  () => (card.latest.archived ? tr.archive.restoredToast : tr.archive.archivedToast),
                )
              }
              className="rounded-md border px-2 py-1 text-xs font-medium text-slate-600 hover:bg-black/[0.03] disabled:opacity-60"
              style={{ borderColor: SAGE.BORDER }}
            >
              {card.latest.archived ? tr.archive.restore : tr.archive.archive}
            </button>
          )}
          <Chip tone={batchTone(b.state)}>{(tr.batch.state as Record<string, string>)[b.state] ?? b.state}</Chip>
          <button type="button" onClick={onClose} className="rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-black/[0.05]">
            {tr.modal.close}
          </button>
        </span>
      </div>

      {card.batches.length > 1 && (
        <div role="tablist" className="mt-3 flex flex-wrap gap-1.5">
          {card.batches.map((x) => {
            const selected = x.batch_id === b.batch_id;
            return (
              <button
                key={x.batch_id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setBatchId(x.batch_id)}
                className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium"
                style={{
                  borderColor: selected ? SAGE.ACCENT : SAGE.BORDER,
                  background: selected ? "#e9f1ea" : SAGE.SURFACE,
                  color: selected ? "#1f2937" : "#64748b",
                }}
              >
                <span className="inline-block h-2 w-2 rounded-full" style={{ background: DOT[batchTone(x.state)] }} aria-hidden />
                {fill(tr.batch.generation, { n: x.generation })}
              </button>
            );
          })}
        </div>
      )}

      <div className="sage-scroll mt-4 min-h-0 flex-1 space-y-4 overflow-y-auto">
        {/* Vägen till Challenger: the next step once BTC and ETH both passed. */}
        {offer.state !== "none" && (
          <div
            data-testid="research-hub-full-validation"
            className="rounded-xl border p-3 text-sm"
            style={{ borderColor: SAGE.BORDER, background: "#f2f7f3" }}
          >
            <Label>{cp.title}</Label>
            {offer.state === "offered" && fvRefusals === null && (
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  setError(null);
                  try {
                    const res = (await send(
                      `${apiUrl}${fullValidationPath(offer.candidateId)}`,
                      fullValidationRequest(await requireAccessToken(supabase)),
                    )) as { entry: { id: string } };
                    onChanged(fill(cp.queuedNow, { entry: res.entry.id }));
                  } catch (err) {
                    if (err instanceof Refused) setFvRefusals(err.refusals);
                    else setError(err instanceof Error ? err.message : String(err));
                    setBusy(false);
                  }
                }}
                className="mt-1 rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {busy ? cp.running : cp.runFull}
              </button>
            )}
            {offer.state === "offered" && fvRefusals !== null && paperOnlyBlockers(fvRefusals) !== null && (
              // Only PAPER stops it (as in Strategy Lab); what it lacks is
              // written out too, since a phone has no tooltip.
              <div className="mt-1">
                <span
                  className="inline-block rounded-lg px-3 py-1.5 text-sm font-medium"
                  style={{ background: "#f7f0df", color: SAGE.AMBER }}
                >
                  {cp.paperBlocked}
                </span>
                {paperOnlyBlockers(fvRefusals)!.length > 0 && (
                  <p className="mt-1 break-words text-xs text-slate-600">
                    {fill(cp.paperMissing, { v: paperOnlyBlockers(fvRefusals)!.join(", ") })}
                  </p>
                )}
              </div>
            )}
            {offer.state === "offered" && fvRefusals !== null && paperOnlyBlockers(fvRefusals) === null && (
              <div className="mt-1 text-xs text-slate-600">
                <p>{cp.notOffered}</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-5">
                  {fvRefusals.map((code) => (
                    <li key={code} title={code}>
                      {challengerReasonText(code, cp.reasons as Record<string, string>, outcome)}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {offer.state === "validated" && (
              <p data-testid="research-hub-full-validation-done" className="mt-1 text-slate-700">
                {offer.status === "validated" ? cp.fullDone : cp.isChallenger}
              </p>
            )}
            {offer.state === "failed" && <p className="mt-1 text-xs text-slate-600">{cp.fullFailed}</p>}
            {offer.state === "queued" && (
              <p className="mt-1 text-slate-700">
                {fill(offer.entry.status === "running" ? cp.validating : cp.queued, { entry: offer.entry.id })}
              </p>
            )}
            {offer.state === "queued" && (() => {
              const job = jobs.find((j) => j.id === offer.entry.id);
              if (!job) return null;
              return (
                <div className="-mx-3 mt-2 -mb-3">
                  <RunNowControl
                    view={jobRunNow(job)}
                    sending={fvRunSending}
                    disabled={busy}
                    onRunNow={async () => {
                      setFvRunSending(true);
                      setFvRunError(null);
                      try {
                        await send(`${apiUrl}${runNowPath(job.id)}`, runNowRequest(await requireAccessToken(supabase)));
                        onChanged(fill(tr.card.runNowToast, { entry: job.id }));
                      } catch (err) {
                        setFvRunError(fill(tr.card.runNowError, { error: err instanceof Error ? err.message : String(err) }));
                        setFvRunSending(false);
                      }
                    }}
                  />
                  {fvRunError && (
                    <p className="px-3 pb-3 text-xs" style={{ color: SAGE.NEG }}>
                      {fvRunError}
                    </p>
                  )}
                </div>
              );
            })()}
            {offer.state === "not_passed" && (
              <p className="mt-1 text-xs text-slate-600">
                {cp.notOffered}{" "}
                {offer.results
                  .map((r) =>
                    challengerReasonText(
                      `${r.symbol.replace("/", "_").toLowerCase()}_${
                        r.state === "missing" ? "not_tested" : r.state !== "completed" ? "test_not_finished" : (r.classification ?? "incomplete")
                      }`,
                      cp.reasons as Record<string, string>,
                      outcome,
                    ),
                  )
                  .join(" · ")}
              </p>
            )}
          </div>
        )}
        {/* "Testa på <symbol>": this approved variant on the other standard
            symbols (the backend re-checks; codes come translated). */}
        {(b.variant_symbols?.length ?? 0) > 0 && (
          <div
            data-testid="research-hub-variant-symbol"
            className="rounded-xl border p-3 text-sm"
            style={{ borderColor: SAGE.BORDER, background: "#f2f7f3" }}
          >
            <Label>{vs.title}</Label>
            <p className="mb-2 text-xs text-slate-600">{vs.intro}</p>
            <div className="flex flex-wrap items-center gap-2">
              {b.variant_symbols!.map((x) =>
                x.refusal === null ? (
                  <button
                    key={x.symbol}
                    type="button"
                    disabled={vsBusy !== null}
                    onClick={() => void testOnSymbol(x.symbol)}
                    className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                    style={{ background: SAGE.ACCENT }}
                  >
                    {vsBusy === x.symbol ? vs.running : fill(vs.run, { symbol: x.symbol })}
                  </button>
                ) : (
                  <p key={x.symbol} className="w-full text-xs text-slate-600">
                    {fill(vs.refused, { symbol: x.symbol, reason: vsReason(x.refusal) })}
                  </p>
                ),
              )}
            </div>
            {vsError && (
              <p className="mt-2 break-words text-xs" style={{ color: SAGE.NEG }}>
                {vsError}
              </p>
            )}
          </div>
        )}
        {b.variant_of_batch_id && (
          <p className="text-xs text-slate-600">{fill(vs.repeats, { batch: b.variant_of_batch_id })}</p>
        )}
        <p className="text-xs text-slate-500">{fill(tr.batch.intro, { n: b.blocks.length })}</p>
        <p className="text-xs text-slate-600">
          {tr.batch.testVersion}: {changesText(b.parameter_overrides) || tr.batch.unchanged}
        </p>

        {/* Every block: period, progress, result. */}
        <div data-testid="research-hub-blocks">
          <Label>{tr.batch.blocksTitle}</Label>
          <ul className="mt-1 space-y-1.5">
            {b.blocks.map((block) => (
              <li
                key={block.block}
                className="rounded-lg p-2 text-xs text-slate-600"
                style={{
                  background: SAGE.SURFACE_ALT,
                  boxShadow: block.holdout ? `inset 0 0 0 1px ${SAGE.AMBER}` : undefined,
                }}
              >
                <span className="flex flex-wrap items-center gap-2">
                  <span className="inline-block h-2 w-2 rounded-full" style={{ background: DOT[blockTone(block.status)] }} aria-hidden />
                  <span className="font-medium text-slate-800">{fill(tr.batch.block, { n: block.block })}</span>
                  <span>{tr.batch.kinds[block.kind]}</span>
                  <span>
                    {date(block.period.start)}–{date(block.period.end)}
                  </span>
                  <Chip tone={blockTone(block.status)}>
                    {(tr.batch.blockStatus as Record<string, string>)[block.status] ?? block.status}
                    {block.status === "running" && block.current_step ? ` · ${block.current_step}` : ""}
                  </Chip>
                </span>
                <span className="mt-1 block">
                  <Figures m={block.metrics} />
                </span>
                <SideTable check={block.metrics?.sides} compact />
              </li>
            ))}
          </ul>
        </div>

        {/* Blocks 1-4 together: the verdict with the unchanged gate. */}
        <div data-testid="research-hub-development" className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
          <Label>{fill(tr.batch.developmentTitle, { blocks: devBlocks })}</Label>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-sm">
            <span className="text-slate-500">{tr.batch.verdict}:</span>
            <Chip tone={classificationTone(dev.evidence.classification)}>
              {(tr.batch.classification as Record<string, string>)[dev.evidence.classification] ?? dev.evidence.classification}
            </Chip>
          </p>
          <p className="mt-1 text-xs text-slate-600">
            <Figures m={dev.aggregate} />
          </p>
          <SideTable check={dev.gate?.side_check ?? dev.sides} />
          {dev.gate?.available && (
            <p className="mt-1 text-xs text-slate-500">{fill(tr.batch.gateNote, { n: dev.gate.window_count ?? 0 })}</p>
          )}
          <p className="mt-1 text-xs text-slate-500">{fill(tr.batch.variants, { n: b.lineage.variants_tested })}</p>
        </div>

        {/* CVaR, liquidity stress and regime performance of the
            development blocks: only once the whole planned run finished. */}
        <ValidationAnalysis batch={b} />

        {/* Generation 0's holdout: shown, never used. */}
        {b.generation === 0 && (b.holdout || b.holdout_skipped) && (
          <div data-testid="research-hub-holdout" className="rounded-xl border p-3" style={{ borderColor: SAGE.AMBER }}>
            <Label>{fill(tr.batch.holdoutTitle, { n: b.blocks.length + (b.holdout_skipped ? 1 : 0) })}</Label>
            {b.holdout ? (
              <>
                <p className="mt-1 text-xs text-slate-600">
                  <Figures m={b.holdout.metrics} />
                </p>
                <SideTable check={b.holdout.metrics?.sides} compact />
                <p className="mt-1 text-xs" style={{ color: SAGE.AMBER }}>{tr.batch.holdoutNote}</p>
              </>
            ) : (
              <p className="mt-1 text-xs" style={{ color: SAGE.AMBER }}>{tr.batch.holdoutSkipped}</p>
            )}
            <p className="mt-1 text-xs text-slate-500">{fill(tr.batch.holdoutRuns, { n: b.lineage.holdout.holdout_runs })}</p>
          </div>
        )}

        {/* The child against its parent on the same blocks. */}
        {b.parent_comparison && parent && (
          <div data-testid="research-hub-parent" className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
            <Label>{fill(tr.batch.parentTitle, { n: parent.generation })}</Label>
            <p className="mt-1">
              <Chip
                tone={
                  b.parent_comparison.verdict === "improved"
                    ? "pos"
                    : b.parent_comparison.verdict === "worse"
                      ? "neg"
                      : "neutral"
                }
              >
                {(tr.batch.comparison as Record<string, string>)[b.parent_comparison.verdict] ?? b.parent_comparison.verdict}
              </Chip>
            </p>
            {b.parent_comparison.valid ? (
              <ul className="mt-1 text-xs tabular-nums text-slate-600">
                {(["net_pnl_usd", "return_pct", "max_drawdown_pct", "window_sharpe", "trade_count"] as const).map((key) => {
                  const row = b.parent_comparison?.development[key];
                  if (!row) return null;
                  return (
                    <li key={key}>
                      {fill(tr.batch.delta, {
                        metric: tr.batch.metric[key],
                        child: String(row.child ?? "—"),
                        parent: String(row.parent ?? "—"),
                      })}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="mt-1 text-xs text-slate-600">
                {fill(tr.batch.notComparable, { reasons: b.parent_comparison.blockers.join(", ") })}
              </p>
            )}
            <p className="mt-1 text-xs text-slate-500">{tr.batch.comparisonNote}</p>
            {b.parent_comparison.analyses && (
              <div className="mt-2">
                <AnalysisComparisonView comparison={b.parent_comparison.analyses} />
              </div>
            )}
          </div>
        )}

        {/* AI analysis and proposals: only once the whole run is done. */}
        <div data-testid="research-hub-analysis" className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
          <Label>{tr.batch.analysisTitle}</Label>
          {!b.analysis_ready ? (
            <p className="mt-1 text-xs text-slate-500">{tr.batch.analysisWaiting}</p>
          ) : analysisStatus === "completed" ? (
            <>
              {b.analysis?.explanation && (
                <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">{b.analysis.explanation}</p>
              )}
              <AiAnalysisBasisView basis={b.analysis?.analysis_basis} risks={b.analysis?.risks} />
              <p className="mt-2 text-xs font-medium text-slate-600">{fill(tr.batch.proposalsTitle, { n: b.proposals.length })}</p>
              {b.proposals.length === 0 && <p className="mt-1 text-xs text-slate-500">{tr.batch.noProposals}</p>}
              <ul className="mt-1 space-y-2">
                {b.proposals.map((p) => (
                  <li key={p.id} className="rounded-lg p-2 text-xs text-slate-600" style={{ background: SAGE.SURFACE_ALT }}>
                    <span className="flex flex-wrap items-center gap-2">
                      {p.parameter && p.proposed_value !== null && (
                        <span className="font-medium text-slate-800">
                          {fill(tr.batch.proposal, { parameter: p.parameter, from: p.current_value ?? "—", to: p.proposed_value })}
                        </span>
                      )}
                      <Chip tone={p.status === "proposed" ? "accent" : p.status === "invalid" ? "warn" : "neutral"}>
                        {(tr.batch.proposalStatus as Record<string, string>)[p.status] ?? p.status}
                      </Chip>
                    </span>
                    {p.explanation && <p className="mt-1 whitespace-pre-wrap">{p.explanation}</p>}
                    <ProposalBasisLine index={p.index} stored={b.analysis} />
                    {p.status === "invalid" && p.invalid_reason && (
                      <p className="mt-1" style={{ color: SAGE.AMBER }}>{fill(tr.batch.invalid, { reason: p.invalid_reason })}</p>
                    )}
                    {p.blocked_reason && <p className="mt-1 text-slate-500">{fill(tr.batch.blocked, { reason: p.blocked_reason })}</p>}
                    {(p.can_approve || p.can_decline) && (
                      <span className="mt-2 flex flex-wrap gap-2">
                        {p.can_approve && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              act(approvePath(p.id), approveRequest, (res) =>
                                fill(tr.batch.approvedToast, {
                                  entry: String((res as { rerun_entry_id?: string | null })?.rerun_entry_id ?? "—"),
                                }),
                              )
                            }
                            className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                            style={{ background: SAGE.ACCENT }}
                          >
                            {tr.batch.approve}
                          </button>
                        )}
                        {p.can_decline && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => act(declinePath(p.id), declineRequest, () => tr.batch.declinedToast)}
                            className="rounded-lg border px-3 py-1.5 text-sm font-medium disabled:opacity-60"
                            style={{ borderColor: SAGE.BORDER, color: "#475569", background: SAGE.SURFACE }}
                          >
                            {tr.batch.decline}
                          </button>
                        )}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-slate-500">{tr.batch.notImprovement}</p>
            </>
          ) : (
            <p className="mt-1 text-xs text-slate-500">
              {analysisStatus
                ? (tr.batch.analysisStatus as Record<string, string>)[analysisStatus] ?? analysisStatus
                : tr.batch.analysisPending}
            </p>
          )}
        </div>

        {/* The lineage's generations and their changes. */}
        {b.lineage.generations.length > 1 && (
          <div data-testid="research-hub-generations">
            <Label>{tr.batch.historyTitle}</Label>
            <ul className="mt-1 space-y-1 text-xs text-slate-600">
              {b.lineage.generations.map((g) => (
                <li key={g.batch_id} className="flex flex-wrap items-center gap-2">
                  <span className="inline-block h-2 w-2 rounded-full" style={{ background: DOT[batchTone(g.state)] }} aria-hidden />
                  <span className="font-medium text-slate-800">{fill(tr.batch.generation, { n: g.generation })}</span>
                  <span>
                    {Object.keys(g.change).length
                      ? Object.entries(g.change)
                          .map(([k, v]) => `${k}: ${v.from ?? "—"} → ${v.to}`)
                          .join(", ")
                      : tr.batch.historyNone}
                  </span>
                  <Chip tone={classificationTone(g.classification)}>
                    {(tr.batch.classification as Record<string, string>)[g.classification] ?? g.classification}
                  </Chip>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Queue actions on the batch. */}
        <div className="flex flex-wrap items-center gap-2">
          {resettableBlocks(b).map((block) => (
            <button
              key={block.block}
              type="button"
              disabled={busy}
              onClick={() =>
                act(resetPath(block.entry_id as string), resetRequest, () =>
                  fill(tr.modal.resetToast, { entry: block.entry_id as string }),
                )
              }
              className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
              style={{ background: SAGE.ACCENT }}
            >
              {fill(tr.batch.resetBlock, { n: block.block })}
            </button>
          ))}
          {runnableEntry(b) && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                act(runNowPath(runnableEntry(b) as string), runNowRequest, () =>
                  fill(tr.card.runNowToast, { entry: b.batch_id }),
                )
              }
              className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
              style={{ background: SAGE.ACCENT }}
            >
              {tr.card.runNow}
            </button>
          )}
          {canRemoveBatch(b) && b.blocks[0]?.entry_id && (
            // The delete popover and the audited POST …/delete, which removes
            // the batch as a whole (docs/deletion.md); DELETE is not allowed
            // by the API's CORS.
            <DeleteControl
              deletion={{ allowed: !busy, reason: null }}
              what={t.common.delete.what.test}
              label={tr.batch.removeBatch}
              className="rounded-lg border border-[#c2585a] bg-white px-3 py-1.5 text-sm font-medium text-[#c2585a]"
              onDelete={async () => {
                await deleteRequest(
                  `${apiUrl}${queueDeletePath(b.blocks[0].entry_id as string)}`,
                  await requireAccessToken(supabase),
                  t.common.delete,
                );
                onChanged(fill(tr.modal.removedToast, { entry: b.batch_id }));
              }}
            />
          )}
          {error && (
            <p className="w-full text-xs" style={{ color: SAGE.NEG }}>
              {fill(tr.modal.changeError, { error })}
            </p>
          )}
        </div>
      </div>
    </AgentModal>
  );
}
