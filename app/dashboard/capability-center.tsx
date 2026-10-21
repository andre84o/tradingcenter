"use client";

// Capability Center: one card per issue (a feature and its diagnosed cause)
// with every affected strategy kept as its own case. The status shown is the
// one the backend proves from stored jobs and observations
// (backend/app/services/capability_diagnosis.py); "Pågår" needs a queued or
// leased job. The popup answers the ten report questions in plain language,
// shows the technical evidence, the stored AI analysis, "Godkänn AI-fix"
// (one bound repair job, never a merge or deployment) and the copyable
// prompt for ChatGPT or Claude Code. Texts: t.learning.capability.

import { useMemo, useState, type CSSProperties, type ReactNode } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";
import { fill, labelFor, useDateLocale } from "@/app/i18n/labels";
import { useLang } from "@/app/i18n/context";
import { SAGE } from "./sage-ui";
import {
  AgentModal,
  Chip,
  CollapsibleHeader,
  Empty,
  Expandable,
  Label,
  Status,
  Tile,
  apiGet,
  stickyHeader,
  useCapabilities,
  useLoad,
} from "./sage-live-tiles";
import { usePersistentOpen } from "./use-persistent-open";
import {
  BUCKETS,
  analyzePath,
  approvalBody,
  bucketTone,
  canAnalyze,
  canApproveRepair,
  caseStatusList,
  factText,
  filterIssues,
  issuePath,
  postRequest,
  promptPath,
  rejectPlanPath,
  repairPath,
  spentUsd,
  type Bucket,
  type CapabilityIssue,
  type IssueDetail,
  type RepairSettings,
  type Tone,
} from "./capability-center-model";

const TONE: Record<Tone, { bg: string; fg: string; text: string }> = {
  neg: { bg: "#f6e8e8", fg: SAGE.NEG, text: "#8e3b3d" },
  warn: { bg: "#f7f0df", fg: SAGE.AMBER, text: "#7a5b12" },
  info: { bg: "#e6eef6", fg: "#3f6f99", text: "#365e82" },
  pos: { bg: "#e4f0ea", fg: SAGE.POS, text: "#2f6b55" },
  neutral: { bg: SAGE.SURFACE_ALT, fg: "#475569", text: "#475569" },
};

const usd4 = (n: number) => `$${n.toFixed(n < 0.01 ? 4 : 2)}`;

async function send(url: string, init: RequestInit): Promise<unknown> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail ? String(body.detail) : `HTTP ${res.status}`);
  }
  return res.json();
}

function dateTime(iso: string | null | undefined, locale: string) {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }).format(d);
}

function useTexts() {
  const t = useT();
  const { lang } = useLang();
  const c = t.learning.capability;
  const name = (i: { feature_name: string; feature_name_sv?: string }) =>
    lang === "sv" ? i.feature_name_sv || i.feature_name : i.feature_name;
  return {
    c,
    name,
    status: (s: string) => labelFor(c.statuses, s),
    cls: (s: string) => labelFor(c.classes, s),
    owner: (s: string) => labelFor(c.owners, s),
    waiting: (w: { waiting_on: string; reason?: string | null }) =>
      fill(labelFor(c.waiting, w.waiting_on), {
        reason: labelFor(c.remediationReasons, w.reason ?? "unknown"),
      }),
    action: (s: string) => labelFor(c.actions, s),
    cause: (s: string) => labelFor(c.causes, s),
    problem: (i: CapabilityIssue) =>
      fill(labelFor(c.problems, i.problem.class, c.problems.unknown), { feature: name(i) }),
    impact: (i: CapabilityIssue) => fill(labelFor(c.impact, i.problem.impact_code), { n: i.case_count }),
  };
}

function costText(issue: CapabilityIssue, repair: RepairSettings | undefined, c: ReturnType<typeof useTexts>["c"]) {
  const spent = spentUsd(issue);
  const parts = [spent === null ? c.card.costNone : fill(c.card.costSpent, { usd: usd4(spent) })];
  if (issue.assessment?.auto_repair_eligible && repair) parts.push(fill(c.card.costCap, { usd: usd4(repair.budget_usd) }));
  return parts.join(" · ");
}

function Row({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[6.5rem_1fr] gap-2 text-xs">
      <span className="text-slate-500">{k}</span>
      <span className="min-w-0 break-words text-slate-700">{children}</span>
    </div>
  );
}

function IssueCard({ issue, repair, onOpen }: { issue: CapabilityIssue; repair?: RepairSettings; onOpen: () => void }) {
  const tx = useTexts();
  const { c } = tx;
  const st = TONE[bucketTone(issue.workflow.bucket)];
  return (
    <button
      type="button"
      onClick={onOpen}
      className="block w-full min-w-0 overflow-hidden rounded-lg border-l-4 p-2.5 text-left shadow-sm transition-[transform,box-shadow] duration-150 hover:-translate-y-px hover:shadow-md active:translate-y-0 active:shadow-none focus-visible:outline-2 focus-visible:outline-offset-2"
      style={{ background: SAGE.SURFACE, borderLeftColor: st.fg }}
      title={c.card.open}
    >
      <div className="flex min-w-0 items-start justify-between gap-2">
        <span className="min-w-0 break-words text-sm font-medium text-slate-800">{tx.name(issue)}</span>
        <span className="shrink-0 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium" style={{ background: st.bg, color: st.fg }}>
          {tx.status(issue.workflow.status)}
        </span>
      </div>
      <div className="mt-1 flex flex-wrap gap-1.5 text-xs">
        <span className="rounded px-1.5 py-0.5" style={{ background: SAGE.SURFACE_ALT, color: "#475569" }}>{tx.cls(issue.problem.class)}</span>
        <span className="rounded px-1.5 py-0.5" style={{ background: SAGE.SURFACE_ALT, color: "#475569" }}>{labelFor(c.certainty, issue.problem.certainty)}</span>
        {issue.case_count > 1 && <span className="text-slate-500">{fill(c.card.cases, { n: issue.case_count })}</span>}
        {issue.stale && (
          <span className="rounded px-1.5 py-0.5" style={{ background: TONE.warn.bg, color: TONE.warn.fg }} title={c.card.staleTitle}>
            {c.card.stale}
          </span>
        )}
      </div>
      <div className="mt-2 space-y-1">
        <Row k={c.card.problem}>{tx.problem(issue)}</Row>
        <Row k={c.card.consequence}>{tx.impact(issue)}</Row>
        <Row k={c.card.recommendation}>{tx.action(issue.action.code)}</Row>
        <Row k={c.card.owner}>{tx.owner(issue.workflow.owner)}</Row>
        <Row k={c.card.cost}>{costText(issue, repair, c)}</Row>
        <Row k={c.card.next}>{tx.waiting(issue.workflow)}</Row>
      </div>
    </button>
  );
}

export function CapabilityCenterTile({ apiUrl, maxH }: { apiUrl: string; maxH?: number }) {
  const tx = useTexts();
  const { c } = tx;
  const caps = useCapabilities(apiUrl);
  const sum = caps.data?.summary;
  const issues = caps.data?.notices ?? [];
  const repair = caps.data?.repair;
  const [filter, setFilter] = useState<Bucket | null>(null);
  const [tileOpen, toggleTile] = usePersistentOpen("capability-open");
  const [selected, setSelected] = useState<string | null>(null);
  const shown = filterIssues(issues, filter);
  const toggle = (b: Bucket) => setFilter(filter === b ? null : b);
  const current = issues.find((i) => i.id === selected) ?? null;

  return (
    <Tile
      id="sg-capability"
      className={`md:col-span-6 xl:col-span-4${tileOpen ? "" : " self-start"}`}
      maxH={tileOpen ? maxH : undefined}
    >
      <div className={stickyHeader(tileOpen, "mb-3 pb-3")} style={{ background: SAGE.SURFACE }}>
        <CollapsibleHeader
          open={tileOpen}
          onToggle={toggleTile}
          title={c.title}
          className={tileOpen ? "mb-3" : ""}
          right={
            sum && <Chip tone={sum.overview.blocked > 0 ? "neg" : "neutral"}>{fill(c.subtitle, { issues: sum.total, cases: sum.case_total })}</Chip>
          }
        />
        {!tileOpen ? null : !sum ? (
          <Status s={caps} />
        ) : (
          // Container query: the tile is narrow on wide screens, so the seven
          // buckets wrap by tile width, not by viewport width.
          <div className="@container">
          <div className="grid grid-cols-4 gap-1.5 @xl:grid-cols-7">
            {BUCKETS.map((b) => {
              const st = TONE[bucketTone(b)];
              const v = sum.overview[b] ?? 0;
              const active = filter === b;
              return (
                <button
                  key={b}
                  type="button"
                  onClick={() => toggle(b)}
                  aria-pressed={active}
                  title={active ? fill(c.filterOn, { state: c.bucketsLong[b] }) : fill(c.filterOff, { state: c.bucketsLong[b], n: v })}
                  className="flex min-w-0 flex-col items-center justify-center rounded-lg px-1 py-2 text-center transition-opacity"
                  style={{
                    background: v > 0 || active ? st.bg : SAGE.SURFACE_ALT,
                    boxShadow: active ? `inset 0 0 0 2px ${st.fg}` : undefined,
                    opacity: filter !== null && !active ? 0.45 : 1,
                  }}
                >
                  <span className="text-lg font-semibold leading-none tabular-nums" style={{ color: v > 0 || active ? st.fg : "#94a3b8" }}>
                    {v}
                  </span>
                  <span className="mt-1 w-full truncate text-xs text-slate-600">{c.buckets[b]}</span>
                </button>
              );
            })}
          </div>
          </div>
        )}
      </div>
      {tileOpen && sum && (
        <div className="mt-3">
          {/* Issues are always listed while the tile is open; the bucket filters narrow them. */}
          <Label>
            {filter ? fill(c.noticesFiltered, { shown: shown.length, total: issues.length }) : fill(c.notices, { n: issues.length })}
          </Label>
          <div className="mt-2 space-y-2">
            {shown.length === 0 && <Empty>{c.noNotices}</Empty>}
            {shown.map((i) => (
              <IssueCard key={i.id} issue={i} repair={repair} onOpen={() => setSelected(i.id)} />
            ))}
          </div>
        </div>
      )}
      {current && (
        <CapabilityIssueDetail
          apiUrl={apiUrl}
          initial={current}
          repair={repair}
          onClose={() => setSelected(null)}
          onChanged={() => caps.reload()}
        />
      )}
    </Tile>
  );
}

function Section({ q, children }: { q: string; children: ReactNode }) {
  return (
    <div className="space-y-0.5">
      <p className="text-xs font-semibold text-slate-600">{q}</p>
      <div className="text-sm text-slate-800">{children}</div>
    </div>
  );
}

function ActionButton({ onClick, disabled, children, tone = "info" }: { onClick: () => void; disabled?: boolean; children: ReactNode; tone?: Tone }) {
  const st = TONE[tone];
  // Soft gradient + border + shadow so the button reads as pressable; it lifts
  // on hover and sinks (inset shadow) while pressed. Disabled stays flat.
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className="cap-action rounded-lg border px-3 py-1.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
      style={
        {
          "--cap-fg": st.fg,
          background: `linear-gradient(180deg, #ffffff 0%, ${st.bg} 100%)`,
          borderColor: `${st.fg}40`,
          color: st.text,
          outlineColor: st.fg,
        } as CSSProperties
      }
    >
      {children}
    </button>
  );
}

function CapabilityIssueDetail({
  apiUrl,
  initial,
  repair,
  onClose,
  onChanged,
}: {
  apiUrl: string;
  initial: CapabilityIssue;
  repair?: RepairSettings;
  onClose: () => void;
  onChanged: () => void;
}) {
  const tx = useTexts();
  const { c } = tx;
  const locale = useDateLocale();
  const supabase = useMemo(() => createClient(), []);
  const detail = useLoad([apiUrl, initial.id], async (getToken, force) =>
    apiGet<IssueDetail>(apiUrl, issuePath(initial.id), await getToken(), force),
  );
  const issue = detail.data?.issue ?? initial;
  const settings = detail.data?.repair ?? repair;
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [prompt, setPrompt] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [showContext, setShowContext] = useState(false);

  const run = async (key: string, fn: (token: string) => Promise<unknown>) => {
    setBusy(key);
    setError(null);
    try {
      await fn(await requireAccessToken(supabase));
      detail.reload();
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };
  const analyze = () => run("analyze", (token) => send(`${apiUrl}${analyzePath(issue.id)}`, postRequest(token)));
  const approve = () => {
    const body = approvalBody(issue);
    if (!body) return;
    void run("approve", (token) => send(`${apiUrl}${repairPath(issue.id)}`, postRequest(token, body)));
  };
  const reject = () => {
    if (!issue.analysis) return;
    void run("reject", (token) =>
      send(`${apiUrl}${rejectPlanPath(issue.id)}`, postRequest(token, { analysis_id: issue.analysis!.id, reason: "operator_rejected" })),
    );
  };
  const generate = async () => {
    setBusy("prompt");
    setError(null);
    try {
      const res = await apiGet<{ prompt: string }>(apiUrl, promptPath(issue.id), await requireAccessToken(supabase), true);
      setPrompt(res.prompt);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };
  const copy = async () => {
    if (!prompt) return;
    try {
      await navigator.clipboard.writeText(prompt);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const st = TONE[bucketTone(issue.workflow.bucket)];
  const a = issue.analysis ?? null;
  const asm = issue.assessment ?? null;
  const job = issue.workflow.active_job ?? null;
  const ref = (issue.cases[0]?.technical?.classifier_ref ?? null) as { path?: string; function?: string } | null;
  const autoText = asm?.auto_repair_eligible
    ? asm.agent_configured
      ? c.repair.yes
      : c.repair.notConfigured
    : c.repair.no;

  return (
    <AgentModal onClose={onClose}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="break-words text-base font-semibold text-slate-800">{tx.name(issue)}</p>
          <p className="mt-0.5 font-mono text-xs text-slate-500">{issue.feature_key}</p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="shrink-0 rounded-lg px-2 py-1 text-sm text-slate-600 transition-colors hover:bg-black/[0.05] hover:text-slate-800 active:bg-black/[0.09]"
          aria-label={c.detail.close}
        >
          ✕
        </button>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        <span className="rounded-full px-2 py-0.5 text-xs font-medium" style={{ background: st.bg, color: st.fg }}>{tx.status(issue.workflow.status)}</span>
        <span className="rounded-full px-2 py-0.5 text-xs" style={{ background: SAGE.SURFACE_ALT }}>{tx.cls(issue.problem.class)}</span>
        <span className="rounded-full px-2 py-0.5 text-xs" style={{ background: SAGE.SURFACE_ALT }}>{labelFor(c.certainty, issue.problem.certainty)}</span>
      </div>

      <div className="sage-scroll mt-3 min-h-0 flex-1 space-y-3 overflow-y-auto pr-1">
        <Section q={c.detail.q1}>{tx.problem(issue)}</Section>
        <Section q={c.detail.q2}>
          <p>
            <span className="font-medium">{labelFor(c.certainty, issue.problem.certainty)}: </span>
            {tx.cause(issue.problem.cause_code)}
          </p>
          {issue.problem.hypotheses.length > 0 && (
            <div className="mt-1">
              <p className="text-xs text-slate-500">{c.detail.hypotheses}</p>
              <ul className="list-disc pl-5 text-sm">
                {issue.problem.hypotheses.map((h) => (
                  <li key={h.code}>{labelFor(c.hypotheses, h.code)}</li>
                ))}
              </ul>
            </div>
          )}
        </Section>
        <Section q={c.detail.q3}>{tx.impact(issue)}</Section>
        <Section q={c.detail.q4}>{labelFor(c.severity, issue.problem.severity)}</Section>
        <Section q={c.detail.q5}>{tx.action(issue.action.code)}</Section>
        <Section q={c.detail.q6}>
          <p>{autoText}</p>
          {asm && !asm.auto_repair_eligible && asm.reasons.length > 0 && (
            <ul className="list-disc pl-5 text-xs text-slate-600">
              {asm.reasons.map((r) => (
                <li key={r}>{labelFor(c.reasons, r)}</li>
              ))}
            </ul>
          )}
        </Section>
        <Section q={c.detail.q7}>{tx.owner(issue.workflow.owner)}</Section>
        <Section q={c.detail.q8}>
          <p>{costText(issue, settings, c)}</p>
          {asm?.auto_repair_eligible && settings && <p className="text-xs text-slate-600">{fill(c.repair.estimate, { usd: usd4(settings.budget_usd) })}</p>}
        </Section>
        <Section q={c.detail.q9}>
          <p>{tx.waiting(issue.workflow)}</p>
          <p className="text-xs text-slate-600">
            {job ? `${c.detail.activeJob}: ${job.kind} ${job.id ?? ""} (${job.status}${job.leased ? ", leased" : ""})` : c.detail.noActiveJob}
            {" · "}
            {c.detail.retries}: {issue.workflow.retries_enabled ? c.detail.retriesOn : c.detail.retriesOff}
            {issue.workflow.attempts != null && issue.workflow.max_attempts != null && (
              <> · {fill(c.detail.attempts, { n: issue.workflow.attempts, max: issue.workflow.max_attempts })}</>
            )}
          </p>
          {issue.workflow.script && <p className="font-mono text-xs text-slate-500">{fill(c.detail.script, { script: issue.workflow.script })}</p>}
          {issue.workflow.approval_current === false && <p className="text-xs" style={{ color: TONE.warn.fg }}>{c.detail.approvalStale}</p>}
        </Section>
        <Section q={c.detail.q10}>{labelFor(c.verify, issue.verification_code)}</Section>

        {/* AI analysis */}
        <Expandable card title={<Label>{c.ai.title}</Label>} defaultOpen={!!a}>
          {!a ? (
            <div className="space-y-2">
              <Empty>{c.ai.none}</Empty>
              {canAnalyze(issue, settings) ? (
                <ActionButton onClick={analyze} disabled={busy !== null}>
                  {busy === "analyze" ? c.ai.analyzing : c.ai.analyze}
                </ActionButton>
              ) : (
                issue.problem.class !== "resolved" && <p className="text-xs text-slate-500">{c.ai.disabled}</p>
              )}
            </div>
          ) : (
            <div className="space-y-2 text-sm">
              <p className="text-xs text-slate-500">
                {fill(c.ai.meta, { model: `${a.provider}/${a.model}`, at: dateTime(a.created_at, locale) ?? "—", usd: usd4(Number(a.estimated_cost_usd)) })}
              </p>
              <p>{a.summary}</p>
              {a.root_cause && (
                <p>
                  <span className="font-medium">{fill(c.ai.rootCause, { certainty: labelFor(c.certainty, a.root_cause_certainty) })}: </span>
                  {a.root_cause}
                </p>
              )}
              {(a.plan.steps?.length ?? 0) > 0 && (
                <div>
                  <p className="text-xs font-semibold text-slate-600">{c.ai.plan}</p>
                  <ol className="list-decimal pl-5">{a.plan.steps!.map((s, k) => <li key={k}>{s}</li>)}</ol>
                </div>
              )}
              {(a.plan.files?.length ?? 0) > 0 && <p className="text-xs"><span className="font-semibold">{c.ai.files}: </span><span className="font-mono">{a.plan.files!.join(", ")}</span></p>}
              {(a.plan.tests?.length ?? 0) > 0 && <p className="text-xs"><span className="font-semibold">{c.ai.tests}: </span>{a.plan.tests!.join("; ")}</p>}
              {a.side_effects.length > 0 && <p className="text-xs"><span className="font-semibold">{c.ai.sideEffects}: </span>{a.side_effects.join("; ")}</p>}
              {a.missing_info.length > 0 && <p className="text-xs"><span className="font-semibold">{c.ai.missingInfo}: </span>{a.missing_info.join("; ")}</p>}
              <p className="text-xs text-slate-600">{fill(c.ai.risk, { risk: a.risk ?? "—", scope: a.scope ?? "—" })}</p>
              {((a.validation.dropped_facts?.length ?? 0) + (a.validation.dropped_files?.length ?? 0)) > 0 && (
                <p className="text-xs" style={{ color: TONE.warn.fg }}>
                  {fill(c.ai.dropped, { n: (a.validation.dropped_facts?.length ?? 0) + (a.validation.dropped_files?.length ?? 0) })}
                </p>
              )}
              {a.validation.certainty_capped && <p className="text-xs" style={{ color: TONE.warn.fg }}>{c.ai.capped}</p>}
            </div>
          )}
        </Expandable>

        {/* AI code repair */}
        <Expandable card title={<Label>{c.repair.title}</Label>} defaultOpen={canApproveRepair(issue) || !!issue.repair}>
          <div className="space-y-2 text-sm">
            <p>{autoText}</p>
            {canApproveRepair(issue) && asm && (
              <div className="space-y-1 rounded-lg p-2" style={{ background: SAGE.SURFACE_ALT }}>
                <p className="text-xs">{fill(c.repair.approveNote, { usd: usd4(asm.budget_usd) })}</p>
                <p className="break-words font-mono text-[11px] text-slate-600">{fill(c.repair.allowed, { paths: (a?.plan.files ?? []).join(", ") })}</p>
                <p className="break-words font-mono text-[11px] text-slate-600">{fill(c.repair.forbidden, { paths: asm.forbidden_paths.join(", ") })}</p>
                <p className="font-mono text-[11px] text-slate-600">{fill(c.repair.tools, { tools: asm.allowed_tools.join(", ") })}</p>
                <div className="flex flex-wrap gap-2 pt-1">
                  <ActionButton onClick={approve} disabled={busy !== null} tone="pos">
                    {busy === "approve" ? c.repair.approving : c.repair.approve}
                  </ActionButton>
                  <ActionButton onClick={reject} disabled={busy !== null} tone="neg">
                    {c.repair.reject}
                  </ActionButton>
                </div>
              </div>
            )}
            {a?.plan_decision === "rejected" && <p className="text-xs text-slate-500">{c.repair.rejected}</p>}
            {(detail.data?.repair_jobs ?? (issue.repair ? [issue.repair] : [])).map((r) => (
              <div key={r.id} className="space-y-0.5 rounded-lg p-2 text-xs" style={{ background: SAGE.SURFACE_ALT }}>
                <p className="font-medium">{fill(c.repair.job, { id: r.id.slice(0, 8), status: tx.status(r.workflow_status ?? r.status) })}</p>
                <p className="text-slate-600">{r.agent}{r.status_reason ? ` · ${r.status_reason}` : ""}</p>
                {r.pr_url && <a className="underline" href={r.pr_url} target="_blank" rel="noreferrer">{fill(c.repair.pr, { n: r.pr_number ?? "" })}</a>}
                {r.workflow_run_url && <> · <a className="underline" href={r.workflow_run_url} target="_blank" rel="noreferrer">{c.repair.run}</a></>}
                {r.changed_files.length > 0 && <p className="font-mono">{c.repair.changed}: {r.changed_files.join(", ")}</p>}
                {r.tests.summary !== undefined && (
                  <p style={{ color: r.tests.passed ? TONE.pos.fg : TONE.neg.fg }}>
                    {r.tests.passed ? c.repair.testsPassed : c.repair.testsFailed}: {r.tests.summary}
                  </p>
                )}
                {r.agent_cost_usd && <p>{fill(c.repair.agentCost, { usd: usd4(Number(r.agent_cost_usd)) })}</p>}
                {r.error && <p style={{ color: TONE.neg.fg }}>{r.error}</p>}
              </div>
            ))}
          </div>
        </Expandable>

        {/* Prompt generator */}
        <Expandable card title={<Label>{c.prompt.title}</Label>} defaultOpen={!asm?.auto_repair_eligible}>
          <div className="space-y-2">
            <p className="text-xs text-slate-600">{c.prompt.note}</p>
            <div className="flex flex-wrap gap-2">
              <ActionButton onClick={generate} disabled={busy !== null}>{busy === "prompt" ? c.prompt.generating : c.prompt.generate}</ActionButton>
              {prompt && <ActionButton onClick={copy}>{copied ? c.prompt.copied : c.prompt.copy}</ActionButton>}
              <ActionButton onClick={() => setShowContext((v) => !v)} tone="neutral">{showContext ? c.prompt.hideContext : c.prompt.context}</ActionButton>
            </div>
            {prompt && (
              <textarea
                readOnly
                value={prompt}
                className="sage-scroll h-48 w-full rounded-lg border p-2 font-mono text-[11px]"
                style={{ borderColor: SAGE.BORDER, background: "#fff" }}
              />
            )}
          </div>
        </Expandable>

        {/* Technical details */}
        <Expandable card title={<Label>{c.detail.technical}</Label>} open={showContext} onOpenChange={setShowContext}>
          <div className="space-y-2 text-xs">
            <p className="font-semibold text-slate-600">{c.detail.facts}</p>
            <div className="space-y-0.5">
              {issue.facts.map((f) => (
                <Row key={f.code} k={labelFor(c.facts, f.code)}>
                  <span className="font-mono">{factText(f.value)}</span>
                </Row>
              ))}
            </div>
            {ref?.path && <p className="text-slate-500">{fill(c.detail.classifier, { path: ref.path, fn: ref.function ?? "" })}</p>}
            <p className="font-mono text-[11px] text-slate-500">issue {issue.id} · evidence {issue.evidence_fingerprint.slice(0, 16)}</p>
            <p className="pt-1 font-semibold text-slate-600">{fill(c.detail.cases, { n: issue.case_count })}</p>
            <p className="text-slate-500">{caseStatusList(issue).map((s) => `${tx.status(s.status)} ${s.n}`).join(" · ")}</p>
            {issue.cases.map((k) => (
              <details key={k.id} className="rounded-lg p-2" style={{ background: SAGE.SURFACE_ALT }}>
                <summary className="cursor-pointer rounded transition-colors hover:text-slate-900">
                  {k.candidate_title || k.candidate_id} · {tx.status(k.workflow.status)}
                  {k.stale ? ` · ${c.card.stale}` : ""}
                </summary>
                <div className="mt-1 space-y-0.5">
                  <Row k={c.detail.candidate}><span className="font-mono">{k.candidate_id}</span> ({k.candidate_status ?? "—"})</Row>
                  <Row k={c.detail.source}>
                    {k.source_url ? <a className="underline" href={k.source_url} target="_blank" rel="noreferrer">{k.source_label ?? k.source_id}</a> : k.source_label ?? "—"}
                    <span className="font-mono"> {k.source_id}</span>
                  </Row>
                  <Row k={c.detail.lastSeen}>{dateTime(k.last_seen_at, locale) ?? "—"}</Row>
                  <pre className="sage-scroll max-h-48 overflow-auto whitespace-pre-wrap break-all rounded bg-white p-1.5 font-mono text-[10px]">
                    {JSON.stringify(k.technical, null, 2)}
                  </pre>
                </div>
              </details>
            ))}
            <p className="pt-1 font-semibold text-slate-600">{c.detail.history}</p>
            {(detail.data?.events ?? []).length === 0 ? (
              <p className="text-slate-500">{c.detail.noHistory}</p>
            ) : (
              <ul className="space-y-0.5">
                {detail.data!.events.map((e) => (
                  <li key={e.id} className="font-mono text-[11px]">
                    {dateTime(e.created_at, locale)} · {e.event_type} · {e.actor}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Expandable>
        {error && <p className="text-sm" style={{ color: SAGE.NEG }}>{error}</p>}
      </div>
    </AgentModal>
  );
}
