"use client";

// Strategy Lab: the AI strategy research workflow (GET /v1/strategy-lab/proposals).
// DeepSeek proposes hypotheses, each resting on a trading thesis and on the
// knowledge it cited (books, earlier tests, Research Learning); the operator
// approves or rejects them, or, with autonomous research on, the backend's
// research-only autopilot builds them and queues the historical tests. The
// card stays short (problem, hypothesis, status); the research basis and
// the technical references sit in the expanded detail view. Every button calls
// a real backend operation and is only shown when the backend allows it
// (can_approve, can_reject, ...); the backend checks the operator again.
// Results are shown as tested, never as proof: a proposal is a hypothesis,
// and a result is compared only on the same data.

import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { DeleteControl } from "./delete-control";
import { useDialog } from "./dialog";
import { deleteRequest, proposalDeletePath } from "./delete-model";
import { useT } from "@/app/i18n/useT";
import { fill, labelFor, useDateLocale } from "@/app/i18n/labels";
import { SAGE, pct, usd } from "./sage-ui";
import { Chip, CollapsibleHeader, Expandable, Label, Sparkline, Status, Tile, apiGet, useLoad, type ChipTone } from "./sage-live-tiles";
import { usePersistentOpen } from "./use-persistent-open";
import { hubHash, jobState, jobTone, notifyStrategyLabBuilt, openInResearchHub } from "./research-hub-model";
import { StrategyComparison } from "./strategy-comparison";
import {
  AiAnalysisBasisView,
  AnalysisComparisonView,
  AnalysisWaiting,
  ResearchAnalysisPanel,
} from "./research-analysis";
import { analysisState, fmtPct } from "./research-analysis-model";
import {
  STRATEGY_LAB_PROPOSALS_PATH,
  WORKFLOW_TABS,
  actionPath,
  startableSymbols,
  step0Blocker,
  actionRequest,
  budgetNotice,
  evidenceTone,
  falsificationValues,
  groupProposals,
  knowledgeGroups,
  volatilityFacts,
  learningTone,
  latestRun,
  multipleTestingWarning,
  newProposalCount,
  newlyReadyIds,
  paperMissingText,
  proposalHeadline,
  proposalNeedsDecision,
  riskFacts,
  ruleText,
  statusTone,
  tabLabel,
  testFigures,
  type KnowledgeRef,
  type LabProposal,
  type LabValidationAnalysis,
  type TestLearning,
  validationAnalyses,
  type ProposalAction,
  type ProposalsResponse,
  type WorkflowSection,
} from "./strategy-lab-proposals-model";

const SECTIONS: WorkflowSection[] = ["proposals", "inProgress", "ready", "results", "closed"];

async function send(url: string, init: RequestInit): Promise<unknown> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail ? String(body.detail) : `HTTP ${res.status}`);
  }
  return res.json();
}

type WorkflowView = WorkflowSection | "all";

/** Shared state of the workflow: the proposals and the chosen filter tab.
 *  The tabs (StrategyLabWorkflowTabs) sit at the top of the Strategy Lab
 *  tile, the proposal list (StrategyLabWorkflow) below the library. */
type WorkflowState = {
  data: ReturnType<typeof useLoad<ProposalsResponse>>;
  grouped: ReturnType<typeof groupProposals>;
  /** New proposals waiting for a decision: the only notification count. */
  newCount: number;
  section: WorkflowView;
  setSection: (view: WorkflowView) => void;
  allProposals: LabProposal[];
};

const WorkflowContext = createContext<WorkflowState | null>(null);

function useWorkflow(): WorkflowState {
  const state = useContext(WorkflowContext);
  if (!state) throw new Error("Strategy Lab workflow parts need StrategyLabWorkflowProvider");
  return state;
}

export function StrategyLabWorkflowProvider({ apiUrl, children }: { apiUrl: string; children: ReactNode }) {
  const [chosen, setSection] = useState<WorkflowView>("all");
  const data = useLoad(
    [apiUrl],
    async (getToken, force) => apiGet<ProposalsResponse>(apiUrl, STRATEGY_LAB_PROPOSALS_PATH, await getToken(), force),
    60_000,
  );
  const grouped = useMemo(() => groupProposals(data.data?.proposals ?? []), [data.data]);
  // Every tab stays visible; a chosen tab stays chosen when it empties and
  // shows its empty message.
  const section: WorkflowView = chosen;
  const allProposals = SECTIONS.flatMap((key) => grouped[key]);
  const newCount = newProposalCount(data.data?.proposals ?? []);
  // A strategy that became ready for test since the last load (manual build
  // or autopilot): tell the Research Hub to re-read its strategy list.
  const readyRef = useRef<Set<string> | null>(null);
  useEffect(() => {
    const list = data.data?.proposals;
    if (!list) return;
    if (newlyReadyIds(readyRef.current, list).length > 0) notifyStrategyLabBuilt();
    readyRef.current = new Set(list.filter((p) => p.status === "ready_for_test").map((p) => p.id));
  }, [data.data]);
  return (
    <WorkflowContext.Provider value={{ data, grouped, newCount, section, setSection, allProposals }}>
      {children}
    </WorkflowContext.Provider>
  );
}

/** Filter tabs for the top of the tile: always every tab, also when empty.
 *  Only "Nya förslag" carries a count (new proposals waiting for a
 *  decision), and only above zero. A chosen step's proposals are listed
 *  right under the tabs; "Alla" leaves the library directly below. */
export function StrategyLabWorkflowTabs({ apiUrl }: { apiUrl: string }) {
  const w = useT().lab.workflow;
  const { newCount, section, setSection } = useWorkflow();
  return (
    <div className="space-y-3">
    <div role="tablist" className="flex flex-wrap gap-1.5">
      {WORKFLOW_TABS.map((key) => {
        const selected = key === section;
        return (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={selected}
            onClick={() => setSection(key)}
            className="rounded-full border px-2.5 py-1 text-xs font-medium"
            style={{
              borderColor: selected ? SAGE.ACCENT : SAGE.BORDER,
              background: selected ? "#e9f1ea" : SAGE.SURFACE,
              color: selected ? "#1f2937" : "#64748b",
            }}
          >
            <span className="tabular-nums">{tabLabel(key, w.tabs[key], newCount)}</span>
          </button>
        );
      })}
    </div>
    {section !== "all" && <ProposalList apiUrl={apiUrl} />}
    </div>
  );
}

/**
 * AI-strategiforskning as its own tile (2026-10-24): the AI proposal
 * workflow (filter tabs, discovery state, proposals, lessons) apart from the
 * Strategy Lab library, so the library no longer has to be scrolled past.
 * Needs StrategyLabWorkflowProvider around it.
 */
export function StrategyResearchTile({
  apiUrl,
  maxH,
  className = "md:col-span-6 xl:col-span-12",
}: {
  apiUrl: string;
  maxH?: number;
  className?: string;
}) {
  const w = useT().lab.workflow;
  const [open, toggle] = usePersistentOpen("ai-research-open");
  return (
    <Tile id="sg-ai-research" className={`${className}${open ? "" : " self-start"}`} maxH={open ? maxH : undefined}>
      <div className={open ? "mb-3" : ""}>
        <CollapsibleHeader open={open} onToggle={toggle} title={w.title} />
        {open && <p className="mt-0.5 text-xs text-slate-500">{w.subtitle}</p>}
      </div>
      {open && (
        <>
          <div className="mb-3">
            <StrategyLabWorkflowTabs apiUrl={apiUrl} />
          </div>
          <StrategyLabWorkflow apiUrl={apiUrl} heading={false} />
        </>
      )}
    </Tile>
  );
}

export function StrategyLabWorkflow({ apiUrl, heading = true }: { apiUrl: string; heading?: boolean }) {
  const t = useT();
  const w = t.lab.workflow;
  const locale = useDateLocale();
  const { data, section } = useWorkflow();
  const discovery = data.data?.discovery ?? null;
  const run = discovery ? latestRun(discovery.runs) : null;
  const when = (v: string | null) => (v ? new Date(v).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" }) : "—");

  return (
    <div data-testid="strategy-lab-workflow" className="mb-5 space-y-3">
      {heading && (
        <div>
          <Label>{w.title}</Label>
          <p className="mt-0.5 text-xs text-slate-500">{w.subtitle}</p>
        </div>
      )}

      {discovery && (
        <div className="space-y-0.5 rounded-xl p-3 text-xs text-slate-600" style={{ background: SAGE.SURFACE_ALT }}>
          <p>
            {discovery.enabled
              ? fill(w.discovery.on, { h: discovery.interval_hours, n: discovery.max_proposals_per_run })
              : w.discovery.off}
          </p>
          <p>
            {run
              ? fill(w.discovery.lastRun, {
                  when: when(run.finished_at ?? run.started_at),
                  status:
                    run.status === "completed"
                      ? `${w.discovery.runStatus.completed}, ${fill(w.discovery.created, { n: run.proposals_created ?? 0 })}`
                      : run.status === "skipped"
                        ? fill(w.discovery.skippedBecause, { reason: run.skip_reason ?? "—" })
                        : run.status === "failed"
                          ? fill(w.discovery.failedBecause, { reason: run.error ?? "—" })
                          : w.discovery.runStatus.running,
                })
              : w.discovery.never}
          </p>
          <p className="tabular-nums">
            {fill(w.discovery.cost, { cost: discovery.cost_today_usd, limit: discovery.daily_cost_limit_usd })}
          </p>
          {discovery.budget_used_today_usd && discovery.budget_used_today_usd !== discovery.cost_today_usd && (
            <p className="tabular-nums">{fill(w.discovery.budgetUsed, { used: discovery.budget_used_today_usd })}</p>
          )}
          {budgetNotice(discovery, run) === "stopped" && (
            <p data-testid="strategy-lab-budget-stopped" style={{ color: SAGE.AMBER }}>{w.discovery.budgetStopped}</p>
          )}
          {data.data?.autopilot && (
            <p data-testid="strategy-lab-autopilot">
              {data.data.autopilot.enabled
                ? fill(w.research.autopilotOn, {
                    builds: data.data.autopilot.max_builds_per_run,
                    pending: data.data.autopilot.max_pending_tests,
                  })
                : w.research.autopilotOff}
            </p>
          )}
          {discovery.knowledge_sources_allowed === false && <p>{w.research.sourcesOff}</p>}
          {run?.status === "completed" && run.abstain_reason && (
            <p>{fill(w.research.abstained, { reason: run.abstain_reason })}</p>
          )}
          {budgetNotice(discovery, run) === "near" && (
            <p style={{ color: SAGE.AMBER }}>
              {fill(w.discovery.budgetNear, {
                used: discovery.budget_used_today_usd ?? discovery.cost_today_usd,
                limit: discovery.daily_cost_limit_usd,
              })}
            </p>
          )}
        </div>
      )}

      {data.data && !data.data.approvers_configured && (
        <p className="text-xs" style={{ color: SAGE.AMBER }}>{w.noApprovers}</p>
      )}
      {data.data && data.data.approvers_configured && !data.data.can_decide && (
        <p className="text-xs text-slate-500">{w.notApprover}</p>
      )}


      {/* With "Alla" every proposal is listed here; a chosen step is listed
          right under the tabs at the top instead (StrategyLabWorkflowTabs). */}
      {section === "all" && <ProposalList apiUrl={apiUrl} />}
    </div>
  );
}

/** The proposals of the chosen view, with the results disclaimer and the
 *  AI's lessons on the results step. */
function ProposalList({ apiUrl }: { apiUrl: string }) {
  const w = useT().lab.workflow;
  const { data, grouped, section, allProposals } = useWorkflow();
  const discovery = data.data?.discovery ?? null;
  const list = section === "all" ? allProposals : grouped[section];
  return (
    <div className="space-y-3">
      <div className="space-y-2">
        {list.length === 0 ? (
          <Status s={data} empty={w.empty[section]} />
        ) : (
          list.map((p) => (
            <ProposalCard
              key={p.id}
              apiUrl={apiUrl}
              p={p}
              autopilot={Boolean(data.data?.autopilot?.enabled)}
              onChanged={data.reload}
            />
          ))
        )}
      </div>

      {section === "results" && list.length > 0 && <p className="text-xs text-slate-400">{w.results.disclaimer}</p>}

      {section === "results" && (discovery?.lessons.length ?? 0) > 0 && (
        <div className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
          <Label>{w.lessons.title}</Label>
          <ul className="mt-1 space-y-2">
            {discovery!.lessons.map((l) => (
              <li key={l.ref} className="text-xs text-slate-600">
                <span className="font-medium text-slate-700">{String(l.item?.strategy ?? l.ref)}</span>
                {l.worked && <p>{w.lessons.worked}: {l.worked}</p>}
                {l.failed && <p>{w.lessons.failed}: {l.failed}</p>}
                {l.next && <p>{w.lessons.next}: {l.next}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function ProposalCard({
  apiUrl,
  p,
  autopilot,
  onChanged,
}: {
  apiUrl: string;
  p: LabProposal;
  autopilot: boolean;
  onChanged: () => void;
}) {
  const t = useT();
  const w = t.lab.workflow;
  const locale = useDateLocale();
  const supabase = useMemo(() => createClient(), []);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<ProposalAction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [dialog, ask] = useDialog();
  const date = (v: string | null) => (v ? new Date(v).toLocaleDateString(locale) : "—");

  const act = async (action: ProposalAction) => {
    let reason: string | null = null;
    if (action === "reject") {
      const answer = await ask({ message: w.actions.rejectPrompt, input: true, confirmLabel: w.actions.reject });
      if (answer === null) return;
      reason = answer;
    }
    setBusy(action);
    setError(null);
    try {
      await send(`${apiUrl}${actionPath(p.id, action)}`, actionRequest(action, await requireAccessToken(supabase), reason));
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const copyPrompt = async () => {
    const prompt = p.capability_analysis?.prompt;
    if (!prompt) return;
    try {
      await navigator.clipboard.writeText(prompt);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  const words = w.rule;
  const risk = riskFacts(p.spec?.risk);
  const tone = statusTone(p.status) as ChipTone;
  const tests = p.tests?.tests ?? [];
  const headline = proposalHeadline(tests);
  const latest = headline.latest;
  const tfLabelOf = (minutes: number) => p.timeframe_labels[p.timeframes.indexOf(minutes)] ?? `${minutes}m`;
  const meta = [
    p.symbols.join(", "),
    p.timeframe_labels.join(", "),
    (p.tempos ?? []).map((tempo) => w.tempo[tempo]).join(", ") || null,
    p.approval_mode === "autopilot" ? w.research.autopilotBadge : null,
    p.created_at ? date(p.created_at) : null,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <>
      {dialog}
      <Expandable
        card
        surface={SAGE.SURFACE_ALT}
        defaultOpen={proposalNeedsDecision(p)}
        accent={latest?.returnPct == null || latest.trades === 0 ? SAGE.BORDER : latest.returnPct >= 0 ? SAGE.POS : SAGE.NEG}
        title={
          // The same three-row header as a Strategy Lab library card: name and
          // status, one truncated meta line, then the test outcomes and the
          // newest finished test's figures. Everything else opens on click.
          <span className="flex w-full min-w-0 flex-col gap-1.5">
            <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1.5">
              <span className="flex min-w-[12rem] flex-1 items-center gap-2">
                {/* The newest finished test's walk-forward curve, flat until one has windows. */}
                <Sparkline points={headline.curve ?? [100, 100]} up={(latest?.returnPct ?? 0) >= 0} />
                <span className="min-w-0 break-words text-sm font-semibold text-slate-800">{p.name}</span>
              </span>
              <span className="ml-auto flex shrink-0 flex-wrap items-center gap-1.5">
                {p.paper_readiness && (
                  <span title={p.paper_readiness.paper_ready ? w.paper.readyTip : undefined}>
                    <Chip tone={p.paper_readiness.paper_ready ? "pos" : "warn"}>
                      {p.paper_readiness.paper_ready ? w.paper.ready : w.paper.needs}
                    </Chip>
                  </span>
                )}
                {p.status !== "ready_for_test" && <Chip tone="warn">{w.hypothesis}</Chip>}
                <Chip tone={tone}>{w.status[p.status]}</Chip>
                {/* Inside the Expandable's clickable header: a span trigger, clicks stopped. */}
                <DeleteControl
                  nested
                  deletion={p.deletion}
                  what={t.common.delete.what.proposal}
                  onDelete={async () => {
                    await deleteRequest(
                      `${apiUrl}${proposalDeletePath(p.id)}`,
                      await requireAccessToken(supabase),
                      t.common.delete,
                    );
                    onChanged();
                  }}
                />
              </span>
            </span>
            <span className="block truncate text-xs text-slate-500" title={meta}>
              {meta}
            </span>
            {headline.outcomes.length > 0 && (
              <span className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                <span>{fill(w.results.summary, { finished: p.tests!.finished, positive: p.tests!.positive })}</span>
                {headline.outcomes.map((o) => (
                  <Chip
                    key={o.key}
                    tone={(o.verdict ? learningTone(o.verdict) : evidenceTone(o.evidence)) as ChipTone}
                  >
                    {`${o.symbol} ${tfLabelOf(o.timeframe)}: ${
                      o.verdict
                        ? (w.research.learning[o.verdict] ?? o.verdict)
                        : o.evidence
                          ? (w.results.evidence[o.evidence as keyof typeof w.results.evidence] ?? o.evidence)
                          : "—"
                    }`}
                  </Chip>
                ))}
              </span>
            )}
            {latest && (
              <span className="block text-xs tabular-nums text-slate-600">
                {latest.trades !== null ? fill(w.results.trades, { n: latest.trades }) : "—"}
                {latest.returnPct !== null && (
                  <span style={{ color: latest.returnPct >= 0 ? SAGE.POS : SAGE.NEG }}> · {pct(latest.returnPct, 2)}</span>
                )}
                {latest.maxDrawdownPct !== null && <span> · DD {latest.maxDrawdownPct.toFixed(2)}%</span>}
              </span>
            )}
          </span>
        }
      >
        {p.paper_readiness && !p.paper_readiness.paper_ready && p.paper_readiness.missing.length > 0 && (
          <p className="text-xs" style={{ color: SAGE.AMBER }}>
            {fill(w.paper.needsLine, { v: paperMissingText(p.paper_readiness.missing, w.paper.element).join(", ") })}
          </p>
        )}

        <div className="mt-2 flex flex-wrap gap-1">
          {p.indicators.map((name) => (
            <Chip key={name}>{name}</Chip>
          ))}
        </div>

        <p className="mt-2 text-sm leading-relaxed text-slate-700">{p.summary}</p>
        {p.thesis ? (
          <>
            <p className="mt-1 text-xs leading-relaxed text-slate-600">
              <span className="font-medium">{w.research.problem}: </span>
              {p.thesis.market_problem}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-slate-600">
              <span className="font-medium">{w.research.hypothesis}: </span>
              {p.thesis.edge_hypothesis}
            </p>
          </>
        ) : (
          <p className="mt-1 text-xs leading-relaxed text-slate-600">
            <span className="font-medium">{w.fields.why}: </span>
            {p.why}
          </p>
        )}
        {(p.market_conditions.risky ?? []).length > 0 && (
          <p className="mt-1 text-xs text-slate-600">
            <span className="font-medium">{w.fields.risky}: </span>
            {(p.market_conditions.risky ?? []).join(" · ")}
          </p>
        )}
        {p.contradicting_evidence.length > 0 && (
          <p className="mt-1 text-xs text-slate-600">
            <span className="font-medium">{w.fields.contradicting}: </span>
            {p.contradicting_evidence.map((e) => e.note || e.ref).join(" · ")}
          </p>
        )}
        {p.revisit?.what_changed && (
          <p className="mt-1 text-xs text-slate-600">{fill(w.fields.revisit, { what: p.revisit.what_changed })}</p>
        )}
        {p.status === "duplicate" && <p className="mt-1 text-xs text-slate-500">{w.closed.duplicateOf}</p>}
        {p.decision_reason && <p className="mt-1 text-xs text-slate-500">{fill(w.closed.reason, { reason: p.decision_reason })}</p>}

        <InProgress p={p} copied={copied} onCopy={copyPrompt} />

        {p.status === "ready_for_test" && p.build && (
          <div className="mt-2 space-y-1.5">
            {p.build.candidates.map((b) => (
              <div key={b.profile_key} className="rounded-lg p-2 text-xs" style={{ background: SAGE.SURFACE_ALT }}>
                <p className="font-medium text-slate-700">
                  {b.strategy_full_name ? `${b.strategy_full_name} · ` : ""}
                  {b.timeframe} · {fill(w.ready.version, { v: p.build!.version })}
                  {b.strategy_number ? <span className="ml-1 text-slate-400">#{b.strategy_number}</span> : null}
                </p>
                <p className="text-slate-500">{fill(w.ready.testable, { symbols: b.testable_symbols.join(", ") || "—" })}</p>
                {b.missing_data.length > 0 && (
                  <p className="text-slate-500">{fill(w.ready.noData, { rows: b.missing_data.join(", ") })}</p>
                )}
                {b.missing_data
                  .filter((row) => b.missing_data_reasons?.[row])
                  .map((row) => (
                    <p key={row} className="text-slate-500">
                      {fill(w.ready.noDataReason, { row, reason: b.missing_data_reasons![row]! })}
                    </p>
                  ))}
                {b.timeframe_minutes === 1 && <p className="text-slate-500">{w.ready.oneMinute}</p>}
                {b.testable_symbols.length > 0 &&
                  startableSymbols(tests, b.profile_key, b.testable_symbols).length === 0 && (
                    <p className="text-slate-500">
                      {fill(w.ready.alreadyTested, {
                        symbols: b.testable_symbols.join(", "),
                        status: b.testable_symbols
                          .map((symbol) => step0Blocker(tests, b.profile_key, symbol)?.status)
                          .filter(Boolean)
                          // The Research Hub shows a rejected test as failed ("Misslyckad").
                          .map((status) => labelFor(t.researchHub.status, status === "rejected" ? "failed" : (status as string)))
                          .join(", "),
                      })}
                    </p>
                  )}
                {/* With the autopilot on, a thesis-bearing strategy is queued in
                    the Research Hub by itself: no button, a note instead. The
                    button stays where nothing would queue it. */}
                {startableSymbols(tests, b.profile_key, b.testable_symbols).length > 0 && autopilot && p.thesis && (
                  <p className="text-slate-500">{w.research.autoNote}</p>
                )}
                {startableSymbols(tests, b.profile_key, b.testable_symbols).length > 0 && !(autopilot && p.thesis) && (
                  <a
                    href={hubHash({ profile: b.profile_key })}
                    onClick={(event) => {
                      // Re-fires when the same link is already in the address bar.
                      event.preventDefault();
                      // Make sure the Research Hub has the newest strategy list
                      // before it preselects this one.
                      notifyStrategyLabBuilt();
                      openInResearchHub({ profile: b.profile_key });
                    }}
                    className="mt-1 inline-block rounded-lg px-3 py-1 text-xs font-medium text-white transition-opacity hover:opacity-90"
                    style={{ background: SAGE.ACCENT }}
                  >
                    {w.ready.runTest}
                  </a>
                )}
              </div>
            ))}
            {tests.length === 0 && (
              <p className="text-xs text-slate-400">{autopilot && p.thesis ? w.research.autoNote : w.ready.note}</p>
            )}
          </div>
        )}

        {tests.length > 0 && (
          <div className="mt-2 space-y-1">
            <p className="text-xs text-slate-500">
              {fill(w.results.summary, { finished: p.tests!.finished, positive: p.tests!.positive })}
            </p>
            {tests.map((test) => {
              const f = testFigures(test);
              const many = multipleTestingWarning(test);
              const tfLabel = p.timeframe_labels[p.timeframes.indexOf(test.timeframe)] ?? `${test.timeframe}m`;
              return (
                <div key={test.job_id} className="rounded-lg p-2 text-xs" style={{ background: SAGE.SURFACE_ALT }}>
                  <p className="flex flex-wrap items-center gap-1.5 text-slate-700">
                    <span className="font-medium">
                      {test.symbols.join(", ")} · {tfLabel}
                      {test.step !== null ? ` · ${fill(w.results.step, { n: test.step })}` : ""}
                    </span>
                    {test.evidence_status ? (
                      <Chip tone={evidenceTone(test.evidence_status.status) as ChipTone}>
                        {w.results.evidence[test.evidence_status.status] ?? test.evidence_status.status}
                      </Chip>
                    ) : (
                      test.holdout && <Chip tone="warn">{w.results.holdout}</Chip>
                    )}
                    <Chip tone={jobTone(jobState(test)) as ChipTone}>{t.researchHub.status[jobState(test)]}</Chip>
                    {test.learning && (
                      <Chip tone={learningTone(test.learning.verdict) as ChipTone}>
                        {w.research.learning[test.learning.verdict] ?? test.learning.verdict}
                      </Chip>
                    )}
                    {test.test_period && (
                      <span className="text-slate-400">
                        {test.test_period.start} – {test.test_period.end}
                      </span>
                    )}
                  </p>
                  {f.finished && (
                    <p className="mt-0.5 tabular-nums text-slate-600">
                      {f.trades !== null ? fill(w.results.trades, { n: f.trades }) : "—"}
                      {f.netPnlUsd !== null && (
                        <span style={{ color: f.netPnlUsd >= 0 ? SAGE.POS : SAGE.NEG }}> · {usd(f.netPnlUsd, 2)}</span>
                      )}
                      {f.returnPct !== null && (
                        <span style={{ color: f.returnPct >= 0 ? SAGE.POS : SAGE.NEG }}> · {pct(f.returnPct, 2)}</span>
                      )}
                      {f.maxDrawdownPct !== null && <span> · DD {f.maxDrawdownPct.toFixed(2)}%</span>}
                      {f.evidenceLevel && <span> · {f.evidenceLevel}</span>}
                    </p>
                  )}
                  {f.rejectionReason && <p className="text-slate-500">{f.rejectionReason}</p>}
                  {many && (
                    <p style={{ color: SAGE.AMBER }}>{fill(w.results.many, { n: test.tested_on_same_data ?? 0 })}</p>
                  )}
                  {f.finished && !test.comparable && <p className="text-slate-400">{w.results.notComparable}</p>}
                  {test.evidence_status && test.evidence_status.status.startsWith("HOLDOUT") &&
                    test.evidence_status.reasons.map((r) => (
                      <p key={r} className="text-slate-500">
                        {(w.results.evidenceReason as Record<string, string>)[r] ?? r}
                      </p>
                    ))}
                  {f.finished && <StrategyComparison block={test.comparison} />}
                  {test.can_run_next_step && <p className="text-slate-500">{w.results.nextStep}</p>}
                  <a href={hubHash({ job: test.job_id })} className="mt-0.5 inline-block font-medium" style={{ color: SAGE.ACCENT }}>
                    {w.results.open}
                  </a>
                </div>
              );
            })}
          </div>
        )}

        <LabValidationAnalyses p={p} />

        <button
          type="button"
          onClick={() => setOpen(!open)}
          className="mt-2 text-xs font-medium"
          style={{ color: SAGE.ACCENT }}
          aria-expanded={open}
        >
          {open ? (p.thesis ? w.research.hide : w.actions.hide) : p.thesis ? w.research.details : w.actions.details}
        </button>
        {open && (
          <div className="mt-2 space-y-2 text-xs text-slate-600">
            {p.thesis && <ResearchBasis p={p} />}
            {p.spec && (
              <>
                <div>
                  <Label>{w.fields.entry}</Label>
                  <ul className="mt-0.5 list-disc pl-4">
                    {p.spec.entry_rules.map((r, i) => (
                      <li key={i}>{ruleText(r, words)}</li>
                    ))}
                  </ul>
                </div>
                {p.spec.exit_rules.length > 0 && (
                  <div>
                    <Label>{w.fields.exit}</Label>
                    <ul className="mt-0.5 list-disc pl-4">
                      {p.spec.exit_rules.map((r, i) => (
                        <li key={i}>{ruleText(r, words)}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            )}
            {risk.length > 0 && (
              <div>
                <Label>{w.fields.risk}</Label>
                <p className="mt-0.5">
                  {risk.map((f) => `${w.risk[f.key as keyof typeof w.risk]}: ${f.value}`).join(" · ")}
                </p>
                {p.risk_management && <p className="mt-0.5">{p.risk_management}</p>}
              </div>
            )}
            {(p.market_conditions.intended ?? []).length > 0 && (
              <p>
                <span className="font-medium">{w.fields.intended}: </span>
                {(p.market_conditions.intended ?? []).join(" · ")}
              </p>
            )}
            {p.supporting_evidence.length > 0 && (
              <div>
                <Label>{w.fields.evidence}</Label>
                <ul className="mt-0.5 list-disc pl-4">
                  {p.supporting_evidence.map((e) => (
                    <li key={e.ref}>
                      <span className="font-medium">{String(e.item?.strategy ?? e.item?.subject ?? e.item?.symbol ?? e.ref)}</span>
                      {e.note ? `: ${e.note}` : ""}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {p.similar_to.length > 0 && (
              <p>
                <span className="font-medium">{w.fields.similar}: </span>
                {p.similar_to.map((s) => `${s.name ?? s.id} (${Math.round(s.similarity * 100)} %)`).join(" · ")}
              </p>
            )}
            <p className="text-slate-400">
              {fill(w.fields.model, { model: p.model ?? "—", when: date(p.created_at) })}
              {p.complexity ? ` · ${fill(w.fields.complexity, { c: p.complexity })}` : ""}
              {p.decided_by_email ? ` · ${fill(w.fields.decided, { who: p.decided_by_email, when: date(p.decided_at) })}` : ""}
            </p>
          </div>
        )}

        {(p.can_approve || p.can_reject || p.can_retry_build || p.can_approve_code_work) && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {p.can_approve && (
              <button
                type="button"
                data-testid="strategy-lab-approve"
                disabled={busy !== null}
                onClick={() => void act("approve")}
                className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {busy === "approve" ? w.actions.approving : w.actions.approve}
              </button>
            )}
            {p.can_approve_code_work && (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void act("approve-code-work")}
                className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {w.actions.approveCode}
              </button>
            )}
            {p.can_retry_build && (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void act("retry-build")}
                className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {busy === "retry-build" ? w.actions.approving : w.actions.retry}
              </button>
            )}
            {p.can_reject && (
              <button
                type="button"
                data-testid="strategy-lab-reject"
                disabled={busy !== null}
                onClick={() => void act("reject")}
                className="rounded-lg border px-3 py-1.5 text-sm font-medium disabled:opacity-60"
                style={{ borderColor: SAGE.NEG, color: SAGE.NEG, background: SAGE.SURFACE }}
              >
                {w.actions.reject}
              </button>
            )}
          </div>
        )}
        {error && (
          <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
            {fill(w.actions.error, { error })}
          </p>
        )}
      </Expandable>
    </>
  );
}

// The combined validation analysis of each tested version (CVaR, liquidity
// stress, regime performance), shown only once every planned test window of
// that version finished; an improved version is compared with its original.
function LabValidationAnalyses({ p }: { p: LabProposal }) {
  const t = useT();
  const ta = t.researchAnalysis;
  const items = validationAnalyses(p);
  if (items.length === 0) return null;
  return (
    <details data-testid="strategy-lab-validation-analyses" className="mt-2 text-xs text-slate-600">
      <summary className="cursor-pointer font-medium" style={{ color: SAGE.ACCENT }}>
        {ta.title} ({items.length})
      </summary>
      <div className="mt-1 space-y-2">
        {items.map((item) => (
          <LabValidationAnalysisItem key={item.batch_id} item={item} />
        ))}
      </div>
    </details>
  );
}

function LabValidationAnalysisItem({ item }: { item: LabValidationAnalysis }) {
  const t = useT();
  const ta = t.researchAnalysis;
  const tr = t.researchHub;
  const view = analysisState(item);
  return (
    <div className="rounded-lg border p-2" style={{ borderColor: SAGE.BORDER }}>
      <p className="flex flex-wrap items-center gap-1.5 text-slate-700">
        <span className="font-medium">
          {item.symbol} · {item.generation === 0 ? tr.batch.original : fill(tr.batch.generation, { n: item.generation })}
        </span>
        <Chip tone={view.state === "ready" ? "accent" : "neutral"}>
          {(tr.batch.state as Record<string, string>)[item.state] ?? item.state}
        </Chip>
        <span className="text-slate-400">{fill(tr.batch.progress, item.progress)}</span>
      </p>
      <div className="mt-1">
        {view.state === "waiting" ? (
          <AnalysisWaiting done={view.done} total={view.total} />
        ) : view.state === "unavailable" ? (
          <p className="text-slate-500">{ta.unavailable}</p>
        ) : (
          <>
            <ResearchAnalysisPanel analysis={item.analysis!} />
            {item.generation > 0 && item.parent_comparison && (
              <div className="mt-2">
                <AnalysisComparisonView comparison={item.parent_comparison} />
              </div>
            )}
            {item.ai && <AiAnalysisBasisView basis={item.ai.analysis_basis} risks={item.ai.risks} />}
          </>
        )}
      </div>
    </div>
  );
}

function InProgress({ p, copied, onCopy }: { p: LabProposal; copied: boolean; onCopy: () => void }) {
  const t = useT();
  const w = t.lab.workflow;
  const capability = p.capability_analysis;
  if (p.status === "approved" || p.status === "building") {
    return <p className="mt-2 text-xs text-slate-500">{w.build.building}</p>;
  }
  if (p.status === "build_failed") {
    return (
      <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
        {fill(w.build.error, { error: p.build_error ?? "—" })} · {fill(w.build.attempts, { n: p.build_attempts })}
      </p>
    );
  }
  if (p.status === "needs_capability") {
    return <p className="mt-2 text-xs" style={{ color: SAGE.AMBER }}>{w.build.needsCapability}</p>;
  }
  if ((p.status === "awaiting_code_approval" || p.status === "code_work_approved") && capability) {
    return (
      <div className="mt-2 space-y-1 rounded-lg p-2 text-xs text-slate-600" style={{ background: SAGE.SURFACE_ALT }}>
        <p>{fill(w.build.missing, { names: (capability.missing ?? []).join(", ") })}</p>
        {(capability.analysis ?? []).map((a) => (
          <p key={a.feature} className="text-slate-500">
            {a.feature}: {a.gap_code ?? "—"}
          </p>
        ))}
        {p.estimated_code_cost_usd && <p>{fill(w.build.cost, { cost: p.estimated_code_cost_usd })}</p>}
        <p className="text-slate-500">{p.status === "code_work_approved" ? w.build.codeApproved : w.build.codeNote}</p>
        {capability.prompt && (
          <>
            <pre className="sage-scroll max-h-40 overflow-auto whitespace-pre-wrap rounded-md bg-white p-2 text-[11px] text-slate-700">
              {capability.prompt}
            </pre>
            <button type="button" onClick={onCopy} className="font-medium" style={{ color: SAGE.ACCENT }}>
              {copied ? w.actions.copied : w.actions.copyPrompt}
            </button>
          </>
        )}
      </div>
    );
  }
  return null;
}

function RefLine({ r }: { r: KnowledgeRef }) {
  const w = useT().lab.workflow.research;
  const label = (map: Record<string, string>, key: string | null | undefined) => (key ? (map[key] ?? key) : null);
  const facts = [
    r.source_type,
    label(w.verification, r.verification),
    r.verdict ? label(w.learning as Record<string, string>, r.verdict) : null,
    r.regime,
    r.period && r.period[0] ? `${r.period[0]} – ${r.period[1] ?? ""}` : null,
    r.trades !== null && r.trades !== undefined ? `${r.trades} trades` : null,
    r.return_pct !== null && r.return_pct !== undefined ? `${r.return_pct} %` : null,
  ].filter(Boolean);
  return (
    <li>
      <span className="font-medium">{r.title ?? r.ref}</span>
      {facts.length > 0 && <span className="text-slate-500"> · {facts.join(" · ")}</span>}
      {r.claim && <p className="text-slate-500">{r.claim}</p>}
      {r.volatility && (
        <p data-testid="strategy-lab-ref-volatility" className="text-slate-500">
          <span className="font-medium">{w.volatilityRef.label}</span>
          {": "}
          {volatilityFacts(r.volatility, w.volatilityRef, r.quality).join(" · ")}
        </p>
      )}
      {r.citations.map((c, i) => (
        <p key={i} className="text-slate-500">
          {c.where}: <q>{c.quote}</q> ({label(w.evidenceSource, c.evidence_type)})
        </p>
      ))}
    </li>
  );
}

function RefGroup({ title, refs }: { title: string; refs: KnowledgeRef[] }) {
  if (refs.length === 0) return null;
  return (
    <div>
      <Label>{title}</Label>
      <ul className="mt-0.5 list-disc space-y-1 pl-4">
        {refs.map((r) => (
          <RefLine key={`${r.role}-${r.ref}`} r={r} />
        ))}
      </ul>
    </div>
  );
}

// What Research Learning recorded from the validation analysis.
function LearningAnalysisLine({ a }: { a: TestLearning["research_analyses"] }) {
  const ta = useT().researchAnalysis;
  if (!a) return null;
  const names = (list: string[] | undefined) =>
    list && list.length ? list.map((n) => ta.regime.names[n] ?? n).join(", ") : ta.regime.none;
  const risk = a.risk;
  const stress = a.liquidity_stress;
  return (
    <p data-testid="strategy-lab-learning-analysis">
      {ta.regime.best}: {names(a.regimes?.positive)} · {ta.regime.worst}: {names(a.regimes?.negative)} · {ta.risk.cvar}:{" "}
      {risk?.status === "ok" ? fmtPct(risk.cvar_95_pct) : ta.insufficientEvidence} · {ta.stress.title}:{" "}
      {stress?.status !== "ok"
        ? ta.insufficientEvidence
        : stress.edge_survives_all === null
          ? ta.stress.noEdge
          : stress.edge_survives_all
            ? ta.stress.survives
            : ta.stress.breaks}
    </p>
  );
}

// The research basis of one proposal: why it was created, what it used,
// what speaks against it and what it must show to count as promising.
function ResearchBasis({ p }: { p: LabProposal }) {
  const w = useT().lab.workflow.research;
  const thesis = p.thesis!;
  const groups = knowledgeGroups(p.knowledge_refs);
  const f = falsificationValues(thesis);
  const learned = (p.tests?.tests ?? []).filter((t) => t.learning);
  return (
    <div data-testid="strategy-lab-research-basis" className="space-y-2">
      <p>
        <span className="font-medium">{w.basis[thesis.edge_basis] ?? thesis.edge_basis}</span>
        {" · "}
        {w.causality[thesis.causality] ?? thesis.causality}. {thesis.causality_note}
      </p>
      <RefGroup title={w.sources} refs={groups.sources} />
      <RefGroup title={w.tests} refs={groups.tests} />
      <RefGroup title={w.learnings} refs={groups.learnings} />
      <RefGroup title={w.against} refs={groups.against} />
      <p>
        <span className="font-medium">{w.missing}: </span>
        {thesis.prior_research.missing}
      </p>
      <p>
        <span className="font-medium">{w.rules}: </span>
        {thesis.rule_rationale}
      </p>
      <p>
        <span className="font-medium">{w.notWhen}: </span>
        {thesis.do_not_use_when.join(" · ")}
      </p>
      {f && (
        <p>
          <span className="font-medium">{w.promisingWhen}: </span>
          {fill(w.falsification, { trades: f.trades, ret: f.ret, dd: f.dd, share: f.share })}
          {f.buyHold ? w.beatsBuyHold : ""}.
        </p>
      )}
      {learned.map((t) => (
        <div key={t.job_id} className="rounded-lg p-2" style={{ background: SAGE.SURFACE_ALT }}>
          <Label>{w.learningTitle}</Label>
          <p className="mt-0.5">
            {t.symbols.join(", ")} · {t.test_period ? `${t.test_period.start} – ${t.test_period.end}` : ""} ·{" "}
            {w.learning[t.learning!.verdict] ?? t.learning!.verdict}
          </p>
          {t.learning!.reasons.length > 0 && <p className="text-slate-500">{t.learning!.reasons.join(" · ")}</p>}
          {t.learning!.problems.length > 0 && (
            <p>
              {w.problems}: {t.learning!.problems.join(" · ")}
            </p>
          )}
          {t.learning!.regimes_worked.length > 0 && (
            <p>
              {w.regimesWorked}: {t.learning!.regimes_worked.join(", ")}
            </p>
          )}
          {t.learning!.regimes_failed.length > 0 && (
            <p>
              {w.regimesFailed}: {t.learning!.regimes_failed.join(", ")}
            </p>
          )}
          {t.learning!.research_analyses && t.learning!.research_analyses.status !== "unavailable" && (
            <LearningAnalysisLine a={t.learning!.research_analyses} />
          )}
          {(t.learning!.volatility_states_worked ?? []).length > 0 && (
            <p>
              {w.volatilityWorked}: {(t.learning!.volatility_states_worked ?? []).join(", ")}
            </p>
          )}
          {(t.learning!.volatility_states_failed ?? []).length > 0 && (
            <p>
              {w.volatilityFailed}: {(t.learning!.volatility_states_failed ?? []).join(", ")}
            </p>
          )}
          {t.learning!.overfitting.length > 0 && (
            <p style={{ color: SAGE.AMBER }}>
              {w.overfitting}: {t.learning!.overfitting.join(" · ")}
            </p>
          )}
        </div>
      ))}
      {(p.knowledge_refs ?? []).length > 0 && (
        <details>
          <summary className="cursor-pointer text-slate-400">{w.technical}</summary>
          <ul className="mt-1 space-y-0.5 text-[11px] text-slate-400">
            {(p.knowledge_refs ?? []).map((r) => (
              <li key={`${r.role}-${r.ref}`}>
                {r.ref} ({r.role}, {r.kind}
                {r.evidence_source ? `, ${r.evidence_source}` : ""}):{" "}
                {Object.entries(r.provenance)
                  .filter(([, v]) => v !== null && v !== undefined && v !== "")
                  .map(([k, v]) => `${k}=${String(v)}`)
                  .join(" ")}
              </li>
            ))}
            {p.focus && (
              <li>
                focus {p.focus.id}: {p.focus.family} {p.focus.symbol} {p.focus.timeframe_minutes}m
              </li>
            )}
          </ul>
        </details>
      )}
    </div>
  );
}
