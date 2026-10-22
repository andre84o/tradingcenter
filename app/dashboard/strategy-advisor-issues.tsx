"use client";

// Strategy Advisor issues: one card per persistent issue (backend issue
// ledger, migration 101) with its evidence, status, history, AI analysis,
// prompt and the approval of exactly one action. The backend decides which
// buttons exist (`issue.buttons`) and authorizes every decision; this view
// only renders codes through app/i18n and calls the endpoints.

import { useMemo, useState, type ReactNode } from "react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "../i18n/useT";
import { fill } from "../i18n/labels";
import { Chip, Empty, Expandable, Label, apiGet, useLoad } from "./sage-live-tiles";
import { useDialog } from "./dialog";
import { SAGE } from "./sage-ui";
import {
  ISSUES_PATH,
  ISSUE_FILTERS,
  LABEL_TONE,
  STATUS_TONE,
  decisionBody,
  droppedClaims,
  filterCounts,
  filterIssues,
  issuePath,
  issueScopeLabel,
  localizedExecutes,
  localizedSteps,
  parsePullRequestNumber,
  type AdvisorIssue,
  type IssueAnalysis,
  type IssueEvent,
  type IssueFilter,
  type IssuesResponse,
} from "./advisor-issues-model";

type Lang = "sv" | "en";

const humanize = (value: string | null | undefined) => (value ? value.replace(/_/g, " ") : "—");
const label = (map: unknown, key: string | null | undefined) =>
  key ? ((map as Record<string, string>)[key] ?? humanize(key)) : "—";
const SEVERITY_TONE = { critical: "neg", warning: "warn", info: "neutral" } as const;
const ACCENT: Record<string, string> = { critical: SAGE.NEG, warning: "#d59f00", info: "#b6c6b9" };

async function postJson<T>(apiUrl: string, path: string, token: string, body?: string): Promise<T> {
  const res = await fetch(`${apiUrl}${path}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: body ?? "{}",
    cache: "no-store",
  });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof payload?.detail === "string" ? payload.detail : `HTTP ${res.status}`);
  return payload as T;
}

type Api = {
  get: <T>(path: string) => Promise<T>;
  post: <T>(path: string, body?: string) => Promise<T>;
};

function when(iso: string | null | undefined, lang: Lang) {
  return iso ? new Date(iso).toLocaleString(lang === "sv" ? "sv-SE" : "en-GB") : "—";
}

function Box({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="rounded-lg border px-3 py-2 text-xs" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
      <Label>{title}</Label>
      <div className="mt-1 space-y-1 text-slate-700">{children}</div>
    </div>
  );
}

function AnalysisBlock({ analysis, title, lang }: { analysis: IssueAnalysis; title: string; lang: Lang }) {
  const t = useT().advisorIssues;
  const body = analysis.analysis ?? {};
  const dropped = droppedClaims(analysis);
  const list = (name: string, items?: string[]) =>
    items && items.length > 0 ? (
      <div>
        <span className="font-medium">{name}:</span>
        <ul className="list-disc pl-4">
          {items.map((item, index) => <li key={index}>{item}</li>)}
        </ul>
      </div>
    ) : null;
  return (
    <Box title={title}>
      <p className="text-slate-400">
        {analysis.model ?? "—"} · {when(analysis.created_at, lang)}
        {analysis.estimated_cost_usd !== null ? ` · ${t.ai.cost} $${Number(analysis.estimated_cost_usd).toFixed(3)}` : ""}
      </p>
      {body.summary && <p className="text-sm text-slate-800">{body.summary}</p>}
      {body.cause && (
        <p>
          <span className="font-medium">{t.fields.cause}</span> ({label(t.ai.certainty, body.cause.certainty)}):{" "}
          {body.cause.statement ?? "—"}
          {body.cause.facts.length > 0 ? ` [${body.cause.facts.join(", ")}]` : ""}
        </p>
      )}
      {body.already_handled && (
        <p>
          {body.already_handled.handled
            ? `${t.ai.handled}: ${body.already_handled.references.join(", ")}`
            : t.ai.notHandled}
          {body.already_handled.explanation ? ` — ${body.already_handled.explanation}` : ""}
        </p>
      )}
      {list(t.fields.steps, body.proposal?.steps)}
      {list(t.ai.risks, body.risks)}
      {list(t.ai.uncertainties, body.uncertainties)}
      {list(t.ai.tests, body.tests)}
      {list(t.ai.acceptance, body.acceptance_criteria)}
      {dropped > 0 && <p style={{ color: SAGE.AMBER }}>{fill(t.ai.dropped, { n: dropped })}</p>}
      {analysis.validation?.unsupported_certainty_wording && <p style={{ color: SAGE.AMBER }}>{t.ai.unsupportedWording}</p>}
      {analysis.validation?.handled_claim_without_reference && <p style={{ color: SAGE.AMBER }}>{t.ai.handledWithoutReference}</p>}
    </Box>
  );
}

function IssueCard({ issue, lang, api, onChanged }: { issue: AdvisorIssue; lang: Lang; api: Api; onChanged: () => void }) {
  const t = useT().advisorIssues;
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [prompt, setPrompt] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [history, setHistory] = useState<IssueEvent[] | null>(null);
  const [dialog, ask] = useDialog();
  const action = issue.proposed_action;
  const open = issue.open_action;
  const findingAction = issue.finding.action?.[lang] || issue.finding.action?.en || "";
  const executes = localizedExecutes(issue, t.executes as Record<string, string>);
  const steps = localizedSteps(issue, t.steps as Record<string, readonly string[]>, findingAction);

  const run = async (name: string, work: () => Promise<unknown>, refresh = true) => {
    setBusy(name);
    setError(null);
    try {
      await work();
      if (refresh) onChanged();
    } catch (err: unknown) {
      setError(fill(t.failed, { error: err instanceof Error ? err.message : "?" }));
    } finally {
      setBusy(null);
    }
  };

  const generatePrompt = () =>
    run("prompt", async () => {
      const result = await api.get<{ prompt: string }>(issuePath(issue.id, "prompt"));
      setPrompt(result.prompt);
      setCopied(false);
    }, false);
  const copyPrompt = async () => {
    if (!prompt) return;
    try {
      await navigator.clipboard.writeText(prompt);
      setCopied(true);
    } catch {
      setError(fill(t.failed, { error: "clipboard" }));
    }
  };
  const effect = label(t.approval.effects, action.approval_effect ?? "nothing_to_approve");
  const approve = async () => {
    const ok = await ask({
      message: fill(t.approval.confirm, { effect, executes: executes ?? "" }),
      confirmLabel: t.buttons.approve,
    });
    if (ok === null) return;
    void run("approve", () => api.post(issuePath(issue.id, "approve"), decisionBody(issue)));
  };
  const reject = async () => {
    const reason = await ask({ message: t.approval.rejectReason, input: true, confirmLabel: t.buttons.reject });
    if (reason === null) return;
    void run("reject", () => api.post(issuePath(issue.id, "reject"), decisionBody(issue, reason)));
  };
  const linkPr = async () => {
    const input = await ask({ message: t.approval.prompt, input: true, confirmLabel: t.buttons.linkPr });
    if (input === null) return;
    const number = parsePullRequestNumber(input);
    if (number === null) {
      setError(t.approval.prInvalid);
      return;
    }
    void run("link", () => api.post(issuePath(issue.id, "link-pr"), JSON.stringify({ pr_number: number })));
  };
  const reopen = async () => {
    const reason = await ask({ message: t.approval.reopenReason, input: true, confirmLabel: t.buttons.reopen });
    if (reason === null) return;
    void run("reopen", () => api.post(issuePath(issue.id, "reopen"), JSON.stringify({ reason })));
  };
  const toggleHistory = () => {
    if (history) {
      setHistory(null);
      return;
    }
    void run("history", async () => {
      const result = await api.get<{ events: IssueEvent[] }>(issuePath(issue.id));
      setHistory(result.events);
    }, false);
  };

  const button = (name: string, text: string, busyText: string | null, onClick: () => unknown, primary = false) => (
    <button
      type="button"
      onClick={onClick}
      disabled={busy !== null}
      className={`rounded-lg border px-2.5 py-1 text-xs font-medium disabled:opacity-50 ${primary ? "text-white" : "text-slate-700 hover:bg-slate-50"}`}
      style={{ borderColor: primary ? SAGE.ACCENT : SAGE.BORDER, background: primary ? SAGE.ACCENT : undefined }}
    >
      {busy === name && busyText ? busyText : text}
    </button>
  );

  const verification = issue.verification ?? {};
  const rec = issue.linked?.recommendation;
  return (
    <Expandable
      card
      accent={ACCENT[issue.severity] ?? ACCENT.info}
      defaultOpen={issue.status === "AWAITING_APPROVAL" || issue.status === "REOPENED"}
      title={
        <>
          <Chip tone={SEVERITY_TONE[issue.severity] ?? "neutral"}>{label(t.severities, issue.severity)}</Chip>
          <Chip tone={STATUS_TONE[issue.status] ?? "neutral"}>{label(t.statuses, issue.status)}</Chip>
          <Chip tone={LABEL_TONE[issue.evidence_label] ?? "neutral"}>{label(t.labels, issue.evidence_label)}</Chip>
          <span className="text-sm font-medium text-slate-700">{issue.title[lang] || issue.title.en}</span>
        </>
      }
      right={<span className="text-xs text-slate-500">{issueScopeLabel(issue)}</span>}
    >
      <div className="space-y-2 text-sm">
        {dialog}
        <p className="text-slate-600">{issue.finding.detail?.[lang] || issue.finding.detail?.en}</p>
        <div className="flex flex-wrap gap-1.5 text-xs">
          <Chip>{t.fields.kind}: {label(t.kinds, issue.problem_kind)}</Chip>
          <Chip>{t.fields.route}: {label(t.routes, issue.route)}</Chip>
          <Chip tone={issue.data_completeness.level === "complete" ? "pos" : "warn"}>{label(t.completeness, issue.data_completeness.level)}</Chip>
          <Chip>{label(t.presence, issue.presence)}</Chip>
          {issue.reopen_count > 0 && <Chip tone="neg">{t.fields.reopened}: {issue.reopen_count}</Chip>}
        </div>
        <p className="text-xs text-slate-500">
          {t.fields.firstSeen} {when(issue.first_observed_at, lang)} · {t.fields.lastSeen} {when(issue.last_observed_at, lang)} ·{" "}
          {t.fields.observations} {issue.observation_count}
          {issue.status_reason ? ` · ${humanize(issue.status_reason)}` : ""}
        </p>
        {(issue.data_completeness.missing_sections.length > 0 || issue.data_completeness.notes.length > 0) && (
          <p className="text-xs text-slate-500">
            {issue.data_completeness.missing_sections.length > 0 &&
              `${t.fields.missingSources}: ${issue.data_completeness.missing_sections.join(", ")}. `}
            {issue.data_completeness.notes.length > 0 && `${t.fields.notes}: ${issue.data_completeness.notes.map(humanize).join(", ")}`}
          </p>
        )}

        <Box title={t.fields.recommendation}>
          <p>{issue.finding.action?.[lang] || issue.finding.action?.en}</p>
          {executes && (
            <p>
              <span className="font-medium">{action.requires_approval ? t.fields.willDo : t.fields.route}:</span> {executes}
            </p>
          )}
          {steps.length > 0 && (
            <ol className="list-decimal pl-4">
              {steps.map((step) => <li key={step}>{step}</li>)}
            </ol>
          )}
          {action.blockers.length > 0 && <p style={{ color: SAGE.NEG }}>{t.fields.blockers}: {action.blockers.map(humanize).join("; ")}</p>}
          {action.requires_approval && action.approval_effect && (
            <p data-testid="advisor-approval-effect">
              <span className="font-medium">{t.approval.effectTitle}:</span> {effect}
            </p>
          )}
          {action.code_repair && !action.code_repair.auto_repair_allowed && (
            <p className="text-slate-500">{fill(t.approval.autoRepairNo, { reason: humanize(action.code_repair.reason) })}</p>
          )}
          {action.rejected_by_operator && <p style={{ color: SAGE.AMBER }}>{t.approval.rejected}</p>}
          <p className="text-slate-400">{t.fields.classifiedIn}: {action.classified_in}</p>
        </Box>

        {(rec || issue.linked?.inactivity_hand_off || issue.duplicate_of_key) && (
          <Box title={t.fields.linked}>
            {rec && (
              <p>
                {t.fields.research}: {humanize(rec.validation_status)}
                {rec.evolution_run_id ? ` · ${rec.evolution_run_id.slice(0, 8)}` : ""}
              </p>
            )}
            {issue.linked?.inactivity_hand_off?.status && (
              <p>
                {label(t.routes, "inactivity_learning")}: {humanize(issue.linked.inactivity_hand_off.status)}
                {issue.linked.inactivity_hand_off.reason ? ` (${humanize(issue.linked.inactivity_hand_off.reason)})` : ""}
              </p>
            )}
            {issue.duplicate_of_key && <p>{t.fields.duplicateOf}: {issue.duplicate_of_key.slice(0, 26)}</p>}
          </Box>
        )}

        {open && (
          <Box title={t.fields.openAction}>
            <p>
              {label(t.routes, open.route)} · {humanize(open.status)}
              {open.status_reason ? ` · ${humanize(open.status_reason)}` : ""}
            </p>
            {open.decided_by_email && <p className="text-slate-500">{t.fields.approvedBy}: {open.decided_by_email} · {when(open.decided_at, lang)}</p>}
            {open.evolution_run_id && <p>{t.fields.research}: {open.evolution_run_id.slice(0, 8)}</p>}
            {open.pr_number && (
              <p>
                {t.fields.pullRequest}:{" "}
                {open.pr_url ? (
                  <a href={open.pr_url} target="_blank" rel="noreferrer" className="underline">#{open.pr_number}</a>
                ) : (
                  `#${open.pr_number}`
                )}{" "}
                · {open.deployed_release_sha
                  ? fill(t.verification.deployed, { sha: open.deployed_release_sha.slice(0, 7) })
                  : open.pr_merged_at
                    ? t.verification.merged
                    : open.pr_state === "unverified"
                      ? t.verification.unverified
                      : t.verification.open}
              </p>
            )}
          </Box>
        )}

        {(verification.clean_observations !== undefined || issue.resolved_at) && (
          <Box title={t.fields.verification}>
            {verification.clean_observations !== undefined && (
              <p>
                {fill(t.verification.progress, {
                  n: verification.clean_observations ?? 0,
                  required: verification.required_clean_observations ?? 2,
                })}
                {verification.basis ? ` · ${t.verification.basis}: ${humanize(verification.basis)}` : ""}
              </p>
            )}
            {issue.resolved_at && <p>{t.verification.verifiedAt}: {when(issue.resolved_at, lang)}</p>}
          </Box>
        )}

        {issue.analysis.current ? (
          <AnalysisBlock analysis={issue.analysis.current} title={t.ai.currentTitle} lang={lang} />
        ) : (
          <p className="text-xs text-slate-500">{t.ai.none}</p>
        )}
        {issue.analysis.previous && (
          <details className="text-xs">
            <summary className="cursor-pointer text-slate-500">{t.ai.previousTitle}</summary>
            <div className="mt-1 opacity-75">
              <AnalysisBlock analysis={issue.analysis.previous} title={t.ai.previousTitle} lang={lang} />
            </div>
          </details>
        )}

        <div className="flex flex-wrap items-center gap-2">
          {issue.buttons.analyze &&
            button("analyze", t.buttons.analyze, t.buttons.analyzing, () => void run("analyze", () => api.post(issuePath(issue.id, "analyze"))))}
          {issue.buttons.generate_prompt && button("prompt", t.buttons.prompt, t.buttons.generating, () => void generatePrompt())}
          {prompt && button("copy", copied ? t.buttons.copied : t.buttons.copy, null, () => void copyPrompt())}
          {issue.buttons.approve && button("approve", t.buttons.approve, t.buttons.approving, approve, true)}
          {issue.buttons.reject && button("reject", t.buttons.reject, null, reject)}
          {issue.buttons.link_pull_request && button("link", t.buttons.linkPr, null, linkPr)}
          {issue.buttons.reopen && button("reopen", t.buttons.reopen, null, reopen)}
          {button("history", history ? t.buttons.hideHistory : t.buttons.showHistory, null, toggleHistory)}
        </div>
        {error && <p className="text-xs" style={{ color: SAGE.NEG }}>{error}</p>}
        {prompt && (
          <textarea
            readOnly
            value={prompt}
            className="sage-scroll h-48 w-full rounded-lg border p-2 font-mono text-xs text-slate-700"
            style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}
          />
        )}
        {history && (
          <Box title={t.fields.history}>
            <ol className="space-y-0.5">
              {history.map((event) => (
                <li key={event.id}>
                  <span className="tabular-nums text-slate-400">{when(event.created_at, lang)}</span> · {humanize(event.event_type)}
                  {event.to_status ? ` → ${label(t.statuses, event.to_status)}` : ""} · <span className="text-slate-500">{event.actor}</span>
                </li>
              ))}
            </ol>
          </Box>
        )}
      </div>
    </Expandable>
  );
}

export function AdvisorIssuesSection({
  apiUrl,
  lang,
  reloadKey,
  fallback,
}: {
  apiUrl: string;
  lang: Lang;
  /** Changes when the advisor report is rebuilt, so the ledger is re-read. */
  reloadKey: string | null;
  /** Shown when the ledger is unavailable (e.g. migration 101 not applied). */
  fallback: ReactNode;
}) {
  const t = useT().advisorIssues;
  const supabase = useMemo(() => createClient(), []);
  const [filter, setFilter] = useState<IssueFilter>("active");
  const s = useLoad(
    [apiUrl, reloadKey],
    async (getToken, force) => apiGet<IssuesResponse>(apiUrl, ISSUES_PATH, await getToken(), force),
    120_000,
  );
  const api: Api = {
    get: async (path) => apiGet(apiUrl, path, await requireAccessToken(supabase), true),
    post: async (path, body) => postJson(apiUrl, path, await requireAccessToken(supabase), body),
  };
  const data = s.data;
  if (!data) return s.loading ? <Empty>{t.loading}</Empty> : <>{fallback}</>;
  if (!data.available) {
    return (
      <>
        <p className="mt-2 text-xs" style={{ color: SAGE.AMBER }}>{t.unavailable}</p>
        {fallback}
      </>
    );
  }
  const counts = filterCounts(data.issues);
  const visible = filterIssues(data.issues, filter);
  return (
    <div>
      <p className="mt-2 text-xs text-slate-500">{t.subtitle}</p>
      {data.permissions && !data.permissions.approvers_configured && (
        <p className="mt-1 text-xs" style={{ color: SAGE.AMBER }}>{t.approval.noApprover}</p>
      )}
      {data.permissions && data.permissions.approvers_configured && !data.permissions.can_decide && (
        <p className="mt-1 text-xs text-slate-500">{t.approval.notAllowed}</p>
      )}
      <div className="mt-3 flex flex-wrap gap-1.5" role="tablist">
        {ISSUE_FILTERS.map((key) => {
          const on = filter === key;
          return (
            <button
              key={key}
              role="tab"
              aria-selected={on}
              onClick={() => setFilter(key)}
              className="rounded-full px-3 py-1 text-xs font-medium transition-colors"
              style={{ background: on ? SAGE.ACCENT : SAGE.SURFACE_ALT, color: on ? "#fff" : "#475569" }}
            >
              {t.filters[key]} · {counts[key]}
            </button>
          );
        })}
      </div>
      <div className="mt-3 space-y-3">
        {visible.length === 0 ? (
          <Empty>{t.empty}</Empty>
        ) : (
          visible.map((issue) => <IssueCard key={issue.id} issue={issue} lang={lang} api={api} onChanged={s.reload} />)
        )}
      </div>
    </div>
  );
}
