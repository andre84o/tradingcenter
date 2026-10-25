"use client";

// Research Hub: one card per test chain of Test-Robot queue jobs
// (GET /v1/research/queue): a test and the approved reruns on the next test
// steps share one card, and the popup switches between the steps. "Kör nu"
// on a waiting card only asks for an immediate run (POST .../run-now); the
// API writes a request file and systemd starts the Test-Robot.
// The backend owns the test rules (research profiles: strategy, timeframe,
// cadence and the fixed test steps), so the form only picks a profile and a
// symbol. "Starta test" and "Godkänn förslag och kör igen" only append to
// the queue; the Test-Robot runs the tests at 03, 09, 15 and 21.

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CheckIcon, ChevronDownIcon, SearchIcon, XIcon } from "lucide-react";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { useT } from "@/app/i18n/useT";
import { fill, useDateLocale } from "@/app/i18n/labels";
import { SAGE, pct, usd } from "./sage-ui";
import { AgentModal, Chip, CollapsibleHeader, Label, Status, Tile, apiGet, useLoad, type ChipTone } from "./sage-live-tiles";
import { evidenceTone } from "./strategy-lab-proposals-model";
import { usePersistentOpen } from "./use-persistent-open";
import { ResearchRobustness } from "./research-robustness";
import { DeleteControl } from "./delete-control";
import { CopyName } from "./copy-name";
import { useDialog } from "./dialog";
import { RunNowControl } from "./research-hub-run-now";
import { deleteRequest, queueDeletePath } from "./delete-model";
import { BatchCard, BatchDetail } from "./research-hub-batch";
import {
  HUB_PROFILES_PATH,
  STRATEGY_LAB_BUILT_EVENT,
  HUB_QUEUE_PATH,
  approvePath,
  approveRequest,
  canApprove,
  jobChains,
  legacyJobs,
  lineageCards,
  jobMetrics,
  symbolRows,
  jobName,
  jobState,
  newLabStrategies,
  jobTone,
  nextStepPath,
  nextStepRequest,
  profileOptionLabel,
  profileStrategyNames,
  profileTests,
  bothTested,
  testTone,
  startStatus,
  type SymbolTest,
  resetPath,
  resetRequest,
  runNowPath,
  runNowRequest,
  batchRunNow,
  jobRunNow,
  requestedRunNowIds,
  HUB_POLL_ACTIVE_MS,
  HUB_POLL_MS,
  selectedProfile,
  testSymbols,
  hubCopyText,
  activeJobIds,
  someJobFinished,
  notifyTestFinished,
  archiveLineagePath,
  archiveLineageRequest,
  archiveChainPath,
  unarchiveChainPath,
  failedChain,
  failedCard,
  visibleCards,
  validatedCard,
  validatedChain,
  type HubView,
  startRequest,
  HUB_TILE_ID,
  parseHubHash,
  type HubBatch,
  type HubChain,
  type HubJob,
  type HubProfile,
  type PickerDirection,
  type PickerStatus,
  filterPickerOptions,
  pickerChoices,
  type JobTone,
} from "./research-hub-model";

const DOT: Record<JobTone, string> = { warn: SAGE.AMBER, pos: SAGE.POS, neg: SAGE.NEG, neutral: "#94a3b8" };

async function send(url: string, init: RequestInit): Promise<unknown> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail ? String(body.detail) : `HTTP ${res.status}`);
  }
  return res.json();
}

type StrategyOption = {
  value: string;
  label: string;
  /** "lab": built from a Strategy Lab proposal; "profile": a fixed research profile. */
  group: "profile" | "lab";
  /** Secondary line, e.g. "1h · BTC/USD, ETH/USD". */
  meta: string;
  /** When it was built, or added to the code for a fixed profile (ISO). */
  createdAt?: string | null;
  /** Human strategy names from the queue (e.g. "Lisa Jönsson"), shown and searched. */
  names?: string[];
  /** The original BTC/USD and ETH/USD tests (profileTests), shown as chips. */
  tests?: SymbolTest[];
  /** "long" (default), "short" or "both", for the direction filter. */
  direction?: string;
  timeframeMinutes?: number;
  /** The timeframe's label, e.g. "4h", for the timeframe filter. */
  timeframe?: string;
};

function FilterChips<V extends string | number>({
  label,
  allLabel,
  value,
  choices,
  onChange,
}: {
  label: string;
  allLabel: string;
  value: V | null;
  choices: { value: V; label: string }[];
  onChange: (v: V | null) => void;
}) {
  const chip = (active: boolean) =>
    `rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors ${
      active ? "text-white" : "bg-white text-slate-700 hover:bg-[#f2f7f3]"
    }`;
  const style = (active: boolean) => ({
    borderColor: active ? SAGE.ACCENT : SAGE.BORDER,
    background: active ? SAGE.ACCENT : undefined,
  });
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={label}>
      <span className="w-16 shrink-0 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{label}</span>
      <button type="button" aria-pressed={value === null} onClick={() => onChange(null)} className={chip(value === null)} style={style(value === null)}>
        {allLabel}
      </button>
      {choices.map((c) => (
        <button
          key={String(c.value)}
          type="button"
          aria-pressed={value === c.value}
          onClick={() => onChange(value === c.value ? null : c.value)}
          className={chip(value === c.value)}
          style={style(value === c.value)}
        >
          {c.label}
        </button>
      ))}
    </div>
  );
}

function StrategyPicker({
  label,
  value,
  onChange,
  options,
  className = "",
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: StrategyOption[];
  className?: string;
}) {
  // The strategy list is long and its names are long, so it opens as a
  // popup in the middle of the page (with a search field) instead of a
  // dropdown under the trigger. Fixed profiles and Strategy Lab strategies
  // are listed in their own groups.
  const t = useT();
  const tr = t.researchHub.form;
  const short = t.lab.strategy.hubOutcome.short as Record<string, string>;
  const locale = useDateLocale();
  const created = (iso: string) => {
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
      ? null
      : fill(tr.createdAt, { date: d.toLocaleString(locale, { dateStyle: "short", timeStyle: "short" }) });
  };
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  // The filters stay while the page is open; finished strategies (tested on
  // both symbols, not passed on both) are hidden until asked for.
  const [direction, setDirection] = useState<PickerDirection | null>(null);
  const [timeframe, setTimeframe] = useState<number | null>(null);
  const [status, setStatus] = useState<PickerStatus | null>(null);
  const [showFinished, setShowFinished] = useState(false);
  const current = options.find((o) => o.value === value);
  // The key, the label and the human names all identify a strategy somewhere
  // in the UI, so the search matches each of them.
  const { shown, hiddenFinished } = filterPickerOptions(
    options,
    { query, direction, timeframeMinutes: timeframe, status, showFinished },
    value,
  );
  const choices = pickerChoices(options);
  const filtered = query.trim() !== "" || direction !== null || timeframe !== null || status !== null;
  const groups = (
    [
      { key: "profile", title: tr.groupProfiles },
      { key: "lab", title: tr.groupLab },
    ] as const
  )
    .map((g) => ({ ...g, items: shown.filter((o) => o.group === g.key) }))
    .filter((g) => g.items.length > 0);
  const close = () => {
    setOpen(false);
    setQuery("");
  };
  const pick = (v: string) => {
    onChange(v);
    close();
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [open]);

  return (
    <div className={`flex min-w-0 flex-col gap-1 text-xs text-slate-500 ${className}`}>
      <span>{label}</span>
      <button
        type="button"
        aria-label={label}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
        className="flex h-9 w-full min-w-0 items-center justify-between gap-2 rounded-lg border bg-white px-2.5 text-left text-sm text-slate-800 transition-colors hover:bg-[#f7faf7]"
        style={{ borderColor: SAGE.BORDER }}
      >
        <span className="truncate">{current?.label ?? tr.pickStrategy}</span>
        <ChevronDownIcon className="size-4 shrink-0 text-slate-500" />
      </button>
      {open &&
        createPortal(
          <div
            className="fixed inset-0 z-[1000] flex items-center justify-center p-4"
            style={{ background: "rgba(15, 23, 42, 0.4)", backdropFilter: "blur(2px)" }}
            onClick={close}
            role="dialog"
            aria-modal="true"
            aria-label={tr.pickStrategy}
          >
            {/* Portaled to <body>: repeat .sage-dashboard so the list's
                .sage-scroll gets the tiles' thin, thumb-only scrollbar. */}
            <div
              className="sage-dashboard flex max-h-[min(80vh,640px)] w-full max-w-xl flex-col overflow-hidden rounded-2xl border bg-white shadow-2xl"
              style={{ borderColor: SAGE.BORDER, color: "#1f2937" }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="border-b px-5 pb-4 pt-5" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h3 className="text-base font-semibold text-slate-900">{tr.pickStrategy}</h3>
                    <p className="mt-0.5 text-xs text-slate-500">{fill(tr.strategyCount, { n: options.length })}</p>
                  </div>
                  <button
                    type="button"
                    onClick={close}
                    aria-label={tr.closePicker}
                    className="-mr-1 -mt-1 rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-black/[0.06] hover:text-slate-800"
                  >
                    <XIcon className="size-4" />
                  </button>
                </div>
                <div className="relative mt-3">
                  <SearchIcon className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" />
                  <input
                    autoFocus
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && shown.length > 0) {
                        e.preventDefault();
                        pick(shown[0].value);
                      }
                    }}
                    placeholder={tr.searchStrategy}
                    aria-label={tr.searchStrategy}
                    className="h-10 w-full rounded-xl border bg-white pl-9 pr-3 text-sm text-slate-800 outline-none transition-shadow placeholder:text-slate-400 focus:shadow-[0_0_0_3px_rgba(5,150,105,0.15)]"
                    style={{ borderColor: SAGE.BORDER }}
                  />
                </div>
                <div className="mt-3 flex flex-col gap-1.5">
                  {choices.directions.length > 1 && (
                    <FilterChips
                      label={tr.filterDirection}
                      allLabel={tr.filterAll}
                      value={direction}
                      onChange={setDirection}
                      choices={choices.directions.map((d) => ({
                        value: d,
                        label: d === "both" ? tr.directionBoth : d.toUpperCase(),
                      }))}
                    />
                  )}
                  {choices.timeframes.length > 1 && (
                    <FilterChips
                      label={tr.filterTimeframe}
                      allLabel={tr.filterAll}
                      value={timeframe}
                      onChange={setTimeframe}
                      choices={choices.timeframes.map((m) => ({
                        value: m,
                        label: options.find((o) => o.timeframeMinutes === m)?.timeframe || `${m}m`,
                      }))}
                    />
                  )}
                  <FilterChips
                    label={tr.filterStatus}
                    allLabel={tr.filterAll}
                    value={status}
                    onChange={setStatus}
                    choices={[
                      { value: "todo" as const, label: tr.statusTodo },
                      { value: "running" as const, label: tr.statusRunning },
                      { value: "done" as const, label: tr.statusDone },
                    ]}
                  />
                </div>
              </div>
              <div className="sage-scroll min-h-0 flex-1 overflow-y-auto px-3 py-3">
                {groups.map((g) => (
                  <section key={g.key} className="mb-3 last:mb-0">
                    <h4 className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                      {g.title} <span className="font-normal tabular-nums">· {g.items.length}</span>
                    </h4>
                    <ul className="flex flex-col gap-1">
                      {g.items.map((o) => {
                        const selected = o.value === value;
                        return (
                          <li key={o.value}>
                            <button
                              type="button"
                              onClick={() => pick(o.value)}
                              aria-pressed={selected}
                              className="flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors hover:bg-[#f2f7f3]"
                              style={{
                                borderColor: selected ? SAGE.ACCENT : "transparent",
                                background: selected ? "#e2f1ea" : undefined,
                              }}
                            >
                              <span className="min-w-0 flex-1">
                                <span
                                  className={`block text-sm break-words ${selected ? "font-semibold text-slate-900" : "font-medium text-slate-800"}`}
                                >
                                  {o.label}
                                </span>
                                {(o.meta || o.createdAt) && (
                                  <span className="mt-0.5 block text-xs text-slate-500">
                                    {[o.meta, o.createdAt ? created(o.createdAt) : null].filter(Boolean).join(" · ")}
                                  </span>
                                )}
                                <span className="mt-0.5 block text-[11px] break-all text-slate-500">
                                  <code className="font-mono">{o.value}</code>
                                  {o.names?.length ? ` · ${o.names.join(", ")}` : null}
                                </span>
                                {/* Tested on BTC/USD and ETH/USD? No need to look it up elsewhere. */}
                                {o.tests && o.tests.length > 0 && (
                                  <span className="mt-1 flex flex-wrap items-center gap-1">
                                    {bothTested(o.tests) && (
                                      <span
                                        className="rounded-full px-1.5 py-0.5 text-[10px] font-semibold text-white"
                                        style={{ background: SAGE.ACCENT }}
                                      >
                                        ✓ {tr.testedBoth}
                                      </span>
                                    )}
                                    {o.tests.map((test) => (
                                      <Chip key={test.symbol} tone={testTone(test)}>
                                        {test.symbol.replace("/USD", "")}:{" "}
                                        {test.state === "completed"
                                          ? (short[test.classification ?? ""] ?? test.classification ?? "—")
                                          : test.state === "failed"
                                            ? tr.testFailed
                                            : test.state === "pending"
                                              ? tr.testQueued
                                              : tr.testRunning}
                                      </Chip>
                                    ))}
                                  </span>
                                )}
                              </span>
                              {selected && <CheckIcon className="size-4 shrink-0" style={{ color: SAGE.ACCENT }} />}
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                ))}
                {groups.length === 0 && (
                  <p className="px-2 py-6 text-center text-sm text-slate-500">
                    {filtered ? tr.noFilterMatch : tr.noStrategyMatch}
                  </p>
                )}
                {(hiddenFinished > 0 || showFinished) && (
                  <button
                    type="button"
                    onClick={() => setShowFinished((v) => !v)}
                    className="mt-2 w-full rounded-xl border border-dashed px-3 py-2 text-xs font-medium text-slate-600 transition-colors hover:bg-[#f2f7f3]"
                    style={{ borderColor: SAGE.BORDER }}
                  >
                    {showFinished ? tr.hideFinished : fill(tr.showFinished, { n: hiddenFinished })}
                  </button>
                )}
              </div>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}

const HUB_START_FORM_ID = "research-hub-start-form";

export function ResearchHub({
  apiUrl,
  maxH,
  className = "md:col-span-6 xl:col-span-12",
}: {
  apiUrl: string;
  /** Fixed tile height (scrolls inside), e.g. to match Strategy Lab beside it. */
  maxH?: number;
  className?: string;
}) {
  const t = useT();
  const tr = t.researchHub;
  const supabase = useMemo(() => createClient(), []);
  const [hubOpen, toggleHub] = usePersistentOpen("research-hub-open");
  // Read by the hash listener (registered once), so it sees the current values.
  const hubOpenRef = useRef(hubOpen);
  hubOpenRef.current = hubOpen;
  const toggleHubRef = useRef(toggleHub);
  toggleHubRef.current = toggleHub;
  // Brief highlight of the start form after a Strategy Lab "run test" link.
  const [formFlash, setFormFlash] = useState(false);
  // The profile a Strategy Lab link asked for; checked against the loaded
  // profiles so the operator always sees whether it was preselected.
  const [linkedProfile, setLinkedProfile] = useState<{ key: string; at: number } | null>(null);
  const [linkError, setLinkError] = useState<string | null>(null);
  const [profileKey, setProfileKey] = useState("");
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [runningNow, setRunningNow] = useState<string | null>(null);
  // Ids this page asked to run: the card shows "requested" at once, before
  // the queue read confirms it.
  const [askedRunNow, setAskedRunNow] = useState<ReadonlySet<string>>(new Set());
  const [pollMs, setPollMs] = useState(HUB_POLL_MS);

  // Strategy Lab links here with "#research-hub/job/<id>" or
  // "#research-hub/profile/<key>": open that job's detail or preselect the
  // profile. Nothing is queued until the operator presses a button.
  useEffect(() => {
    const follow = () => {
      const target = parseHubHash(window.location.hash);
      if (!target) return;
      // A link must show something: open the tile if it is collapsed.
      if (!hubOpenRef.current) toggleHubRef.current();
      if ("job" in target) {
        setOpenId(target.job);
        document.getElementById(HUB_TILE_ID)?.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      setProfileKey(target.profile);
      setLinkedProfile({ key: target.profile, at: Date.now() });
      // A strategy built a moment ago may not be in the loaded list yet.
      reloadProfilesRef.current();
      setFormFlash(true);
      window.setTimeout(() => setFormFlash(false), 1800);
      // After the tile has rendered open: bring the preselected form into view.
      window.setTimeout(() => {
        (document.getElementById(HUB_START_FORM_ID) ?? document.getElementById(HUB_TILE_ID))?.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }, 60);
    };
    follow();
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  // Closing the detail drops a Strategy Lab link from the URL, so a reload
  // does not open it again and the same link works the next time.
  const closeDetail = () => {
    setOpenId(null);
    setOpenBatch(null);
    if (parseHubHash(window.location.hash)) {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
  };

  // When the strategy list was last fetched: a Strategy Lab link is only
  // reported as missing against a list fetched after the link.
  const profilesFetchedAtRef = useRef(0);
  const profiles = useLoad([apiUrl], async (getToken, force) => {
    const res = await apiGet<{ profiles: HubProfile[] }>(apiUrl, HUB_PROFILES_PATH, await getToken(), force);
    profilesFetchedAtRef.current = Date.now();
    return res.profiles ?? [];
  });
  const reloadProfilesRef = useRef(profiles.reload);
  reloadProfilesRef.current = profiles.reload;
  // Strategy Lab built a strategy (manual "Approve & Build" or autopilot):
  // re-read the list so it is in the dropdown without a page reload.
  useEffect(() => {
    const reload = () => reloadProfilesRef.current();
    window.addEventListener(STRATEGY_LAB_BUILT_EVENT, reload);
    return () => window.removeEventListener(STRATEGY_LAB_BUILT_EVENT, reload);
  }, []);
  const queue = useLoad(
    [apiUrl],
    async (getToken, force) => {
      const res = await apiGet<{ jobs: HubJob[]; batches?: HubBatch[] }>(
        apiUrl,
        HUB_QUEUE_PATH,
        await getToken(),
        force,
      );
      return { jobs: res.jobs ?? [], batches: res.batches ?? [] };
    },
    pollMs,
  );
  // Tell Strategy Lab when a test finished, so it re-reads its library then
  // (it does not poll). No change to the hub itself.
  const activeBefore = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (!queue.data) return;
    const now = activeJobIds(queue.data.jobs);
    if (activeBefore.current && someJobFinished(activeBefore.current, now)) notifyTestFinished();
    activeBefore.current = now;
  }, [queue.data]);
  const requestedIds = useMemo(() => {
    const ids = requestedRunNowIds(queue.data?.jobs ?? []);
    askedRunNow.forEach((id) => ids.add(id));
    return ids;
  }, [queue.data, askedRunNow]);
  // Faster reads while a test waits for the robot or runs, so the card
  // follows it; back to the normal interval when nothing is active.
  useEffect(() => {
    const active =
      requestedIds.size > 0 || (queue.data?.jobs ?? []).some((j) => (j.status || "").toLowerCase() === "running");
    setPollMs(active ? HUB_POLL_ACTIVE_MS : HUB_POLL_MS);
  }, [requestedIds, queue.data]);
  // Research Validation v2 batches get one card per lineage; legacy step
  // jobs keep their chain cards.
  const jobs = { ...queue, data: queue.data?.jobs };
  const allBatchCards = useMemo(() => lineageCards(queue.data?.batches ?? []), [queue.data]);
  // Older cards (chains of step jobs) follow the same archive filter.
  const allChains = useMemo(() => jobChains(legacyJobs(queue.data?.jobs ?? [])), [queue.data]);
  // Archived cards only with "Visa arkiverade"; "Arkivera alla underkända"
  // archives every failed card after a confirmation (nothing is deleted).
  // Active tests by default; archived cards and cards whose strategy passed
  // full validation (or became a Challenger) each have their own view.
  const [view, setView] = useState<HubView>("active");
  const batchCards = useMemo(() => visibleCards(allBatchCards, view), [allBatchCards, view]);
  const archivedCount =
    allBatchCards.filter((c) => c.latest.archived).length + allChains.filter((c) => c.latest.archived).length;
  const validatedCount = allBatchCards.filter(validatedCard).length + allChains.filter(validatedChain).length;
  const failedCards = allBatchCards.filter(failedCard);
  const failedChains = allChains.filter(failedChain);
  const failedTotal = failedCards.length + failedChains.length;
  const [archiveDialog, askArchive] = useDialog();
  const archiveFailed = async () => {
    const answer = await askArchive({
      message: fill(tr.archive.confirmAll, { n: failedTotal }),
      confirmLabel: tr.archive.archive,
    });
    if (answer === null) return;
    const token = await requireAccessToken(supabase);
    let done = 0;
    const urls = [
      ...failedCards.map((card) => archiveLineagePath(card.root)),
      ...failedChains.map((chain) => archiveChainPath(chain.latest.id)),
    ];
    for (const url of urls) {
      try {
        await send(`${apiUrl}${url}`, archiveLineageRequest(token));
        done += 1;
      } catch {
        // Refused (a block or step started meanwhile): the card stays.
      }
    }
    setToast(fill(tr.archive.done, { n: done }));
    jobs.reload();
  };
  const [openBatch, setOpenBatch] = useState<string | null>(null);
  const profile = selectedProfile(profiles.data ?? [], profileKey);
  const strategyNames = useMemo(
    () => profileStrategyNames(queue.data?.jobs ?? [], queue.data?.batches ?? []),
    [queue.data],
  );

  // Feedback for a Strategy Lab "run test" link once the profiles are loaded:
  // either the strategy is preselected, or it is not a Research Hub profile
  // (selectedProfile would otherwise silently fall back to the first one).
  useEffect(() => {
    if (!linkedProfile || !profiles.data) return;
    const found = profiles.data.find((p) => p.key === linkedProfile.key);
    if (found) {
      setLinkError(null);
      setToast(fill(tr.link.selected, { name: found.label }));
    } else {
      // Not in a list fetched before the link: wait for the reload it started.
      if (profilesFetchedAtRef.current < linkedProfile.at) return;
      setToast(null);
      setLinkError(fill(tr.link.missing, { key: linkedProfile.key }));
    }
    setLinkedProfile(null);
  }, [linkedProfile, profiles.data, tr.link.selected, tr.link.missing]);
  const symbols = testSymbols(profile);
  // Already started (or partly): no second "Starta test" by mistake.
  const startCheck = startStatus(profile ? profileTests(queue.data?.batches ?? [], profile.key) : [], symbols);
  // Header notification: built Strategy Lab strategies with no started test.
  const newToTest = useMemo(
    () => newLabStrategies(profiles.data ?? [], jobs.data ?? []),
    [profiles.data, jobs.data],
  );
  const selectFirstNew = () => {
    if (!hubOpen) toggleHub();
    setProfileKey(newToTest[0]);
    setFormFlash(true);
    window.setTimeout(() => setFormFlash(false), 1800);
  };
  const blocks = profile?.blocks ?? [];
  const firstStep = blocks[0] ?? profile?.steps[0] ?? null;
  const lastStep = blocks[blocks.length - 1] ?? firstStep;
  const chains = useMemo(
    () =>
      allChains.filter((c) =>
        view === "archived" ? Boolean(c.latest.archived) : view === "validated" ? validatedChain(c) : !c.latest.archived && !validatedChain(c),
      ),
    [allChains, view],
  );
  // A link to a block job opens its batch.
  const linkedBatch = (queue.data?.jobs ?? []).find((j) => j.id === openId && j.batch_id)?.batch_id ?? null;
  const batchId = openBatch ?? linkedBatch;
  const openCard = batchCards.find((c) => c.batches.some((b) => b.batch_id === batchId)) ?? null;
  // openId is a job: a card opens its latest step, a Strategy Lab link the
  // linked job; either way the popup shows that job's chain.
  const open = chains.find((c) => c.jobs.some((j) => j.id === openId)) ?? null;

  const start = async () => {
    if (!profile || symbols.length === 0) return;
    setStarting(true);
    setStartError(null);
    try {
      const res = (await send(
        `${apiUrl}${HUB_QUEUE_PATH}`,
        startRequest(profile.key, await requireAccessToken(supabase)),
      )) as {
        entries?: { symbols: string[] }[];
        skipped?: { symbol: string }[];
        missing_symbols?: string[];
      };
      const queued = (res.entries ?? []).flatMap((e) => e.symbols);
      const skipped = (res.skipped ?? []).map((s) => s.symbol);
      setToast(
        [
          fill(tr.form.queuedSymbols, { symbols: queued.join(", ") }),
          skipped.length ? fill(tr.form.skippedSymbols, { symbols: skipped.join(", ") }) : null,
          res.missing_symbols?.length ? fill(tr.form.missingSymbols, { symbols: res.missing_symbols.join(", ") }) : null,
        ]
          .filter(Boolean)
          .join(" "),
      );
      jobs.reload();
    } catch (err) {
      setStartError(err instanceof Error ? err.message : String(err));
    } finally {
      setStarting(false);
    }
  };

  // "Kör nu": marks the job; systemd starts the robot for it.
  const runNow = async (entryId: string) => {
    setRunningNow(entryId);
    try {
      await send(`${apiUrl}${runNowPath(entryId)}`, runNowRequest(await requireAccessToken(supabase)));
      setAskedRunNow((ids) => new Set(ids).add(entryId));
      setToast(fill(tr.card.runNowToast, { entry: entryId }));
      jobs.reload();
    } catch (err) {
      setToast(fill(tr.card.runNowError, { error: err instanceof Error ? err.message : String(err) }));
    } finally {
      setRunningNow(null);
    }
  };

  return (
    <Tile
      id="sg-research-hub"
      className={`@container ${className}${hubOpen ? "" : " self-start"}`}
      maxH={hubOpen ? maxH : undefined}
    >
      <div className={hubOpen ? "mb-3" : ""}>
        <CollapsibleHeader
          open={hubOpen}
          onToggle={toggleHub}
          title={tr.title}
          titleExtra={
            newToTest.length > 0 ? (
              <button
                type="button"
                onClick={selectFirstNew}
                title={fill(tr.newToTestHint, {
                  names: newToTest
                    .map((key) => profileOptionLabel((profiles.data ?? []).find((p) => p.key === key) ?? { label: key }, tr.form.labPrefix))
                    .join(", "),
                })}
                className="rounded-full px-2 py-0.5 text-xs font-medium tabular-nums text-white"
                style={{ background: SAGE.ACCENT }}
              >
                {fill(tr.newToTest, { n: newToTest.length })}
              </button>
            ) : undefined
          }
        />
        {hubOpen && <p className="mt-0.5 text-xs text-slate-500">{tr.subtitle}</p>}
      </div>
      {hubOpen && (
      <>

      {/* Start form: profile and symbol only. Timeframe, period and cadence
          come from the backend profile and are shown, not chosen. */}
      <form
        id={HUB_START_FORM_ID}
        className="grid grid-cols-2 items-end gap-3 rounded-xl p-3 transition-shadow duration-500 @2xl:grid-cols-4"
        style={{
          background: SAGE.SURFACE_ALT,
          boxShadow: formFlash ? `inset 0 0 0 2px ${SAGE.ACCENT}` : "inset 0 0 0 2px transparent",
        }}
        onSubmit={(e) => {
          e.preventDefault();
          void start();
        }}
      >
        <StrategyPicker
          className="col-span-2 @2xl:col-span-1"
          label={tr.form.strategy}
          value={profile?.key ?? ""}
          onChange={setProfileKey}
          options={(profiles.data ?? []).map((p) => ({
            value: p.key,
            label: p.label,
            group: p.source === "strategy_lab" ? "lab" : "profile",
            meta: [p.timeframe, p.symbols.join(", ")].filter(Boolean).join(" · "),
            createdAt: p.built_at,
            // A lab label already ends with its strategy name.
            names: (strategyNames.get(p.key) ?? []).filter((n) => !p.label.includes(n)),
            tests: profileTests(queue.data?.batches ?? [], p.key),
            direction: p.direction ?? "long",
            timeframeMinutes: p.timeframe_minutes,
            timeframe: p.timeframe,
          }))}
        />
        {/* No symbol choice: BTC/USD and ETH/USD are tested together. */}
        <div className="flex min-w-0 flex-col gap-1 text-xs text-slate-500">
          <span>{tr.form.symbols}</span>
          <span
            data-testid="research-hub-symbols"
            className="flex h-9 items-center rounded-lg border bg-white/60 px-2.5 text-sm text-slate-700"
            style={{ borderColor: SAGE.BORDER }}
          >
            {symbols.join(", ") || "—"}
          </span>
        </div>
        <button
          type="submit"
          disabled={!profile || symbols.length === 0 || starting || startCheck.state === "started"}
          className="col-span-2 rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60 @2xl:col-span-1"
          style={{ background: SAGE.ACCENT }}
        >
          {starting ? tr.form.starting : startCheck.state === "started" ? tr.form.alreadyStarted : tr.form.start}
        </button>
        {startCheck.state !== "ready" && (
          <p data-testid="research-hub-started" className="col-span-2 text-xs font-medium @2xl:col-span-4" style={{ color: SAGE.AMBER }}>
            {startCheck.state === "started"
              ? fill(tr.form.alreadyStartedHint, { symbols: startCheck.started.join(", ") })
              : fill(tr.form.partialHint, { started: startCheck.started.join(", "), remaining: startCheck.remaining.join(", ") })}
          </p>
        )}
        <p data-testid="research-hub-rules" className="col-span-2 text-xs text-slate-500 @2xl:col-span-4">
          {profile && firstStep
            ? fill(profile.source === "strategy_lab" ? tr.form.labRules : tr.form.rules, {
                timeframe: profile.timeframe,
                start: firstStep.start,
                end: lastStep?.end ?? firstStep.end,
                n: blocks.length || 1,
              })
            : tr.form.noProfiles}
        </p>
      </form>

      {startError && (
        <p className="mt-2 text-xs" style={{ color: SAGE.NEG }}>
          {fill(tr.form.startError, { error: startError })}
        </p>
      )}
      {linkError && (
        <p role="alert" className="mt-2 rounded-lg px-3 py-2 text-sm" style={{ background: "#f6e8e8", color: SAGE.NEG }}>
          {linkError}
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

      {archiveDialog}
      <div className="mt-4 flex flex-wrap items-center gap-2 text-xs">
        {view === "active" && failedTotal > 0 && (
          <button
            type="button"
            onClick={() => void archiveFailed()}
            className="rounded-lg border px-2.5 py-1 font-medium hover:bg-black/[0.03]"
            style={{ borderColor: SAGE.BORDER, color: SAGE.NEG }}
          >
            {fill(tr.archive.all, { n: failedTotal })}
          </button>
        )}
        {view !== "active" && (
          <button
            type="button"
            onClick={() => setView("active")}
            className="rounded-lg border px-2.5 py-1 font-medium text-slate-600 hover:bg-black/[0.03]"
            style={{ borderColor: SAGE.BORDER }}
          >
            {tr.archive.hide}
          </button>
        )}
        {view !== "validated" && validatedCount > 0 && (
          <button
            type="button"
            data-testid="research-hub-show-validated"
            onClick={() => setView("validated")}
            className="rounded-lg border px-2.5 py-1 font-medium hover:bg-black/[0.03]"
            style={{ borderColor: SAGE.BORDER, color: SAGE.POS }}
          >
            {fill(tr.validatedView.show, { n: validatedCount })}
          </button>
        )}
        {view !== "archived" && archivedCount > 0 && (
          <button
            type="button"
            onClick={() => setView("archived")}
            className="rounded-lg border px-2.5 py-1 font-medium text-slate-600 hover:bg-black/[0.03]"
            style={{ borderColor: SAGE.BORDER }}
          >
            {fill(tr.archive.show, { n: archivedCount })}
          </button>
        )}
      </div>
      {view !== "active" && batchCards.length === 0 && chains.length === 0 && (
        <p className="mt-2 text-xs text-slate-500">{view === "archived" ? tr.archive.empty : tr.validatedView.empty}</p>
      )}
      <div className="mt-3 grid grid-cols-1 gap-3 @md:grid-cols-2 @5xl:grid-cols-4">
        {batchCards.map((card) => {
          const firstBlock = card.latest.blocks[0]?.entry_id ?? null;
          const blockJob = (queue.data?.jobs ?? []).find((j) => j.id === firstBlock);
          return (
            <BatchCard
              key={card.root}
              card={card}
              onOpen={setOpenBatch}
              onRunNow={(entryId) => void runNow(entryId)}
              runningNow={runningNow}
              runNow={batchRunNow(card.latest, requestedIds)}
              deletion={blockJob?.deletion}
              onDelete={async () => {
                if (!firstBlock) return;
                await deleteRequest(
                  `${apiUrl}${queueDeletePath(firstBlock)}`,
                  await requireAccessToken(supabase),
                  t.common.delete,
                );
                if (card.batches.some((b) => b.batch_id === batchId)) closeDetail();
                jobs.reload();
              }}
            />
          );
        })}
        {chains.length === 0 && batchCards.length === 0 ? (
          <div className="col-span-full">
            <Status s={jobs} empty={tr.empty} />
          </div>
        ) : (
          chains.map((chain) => {
            // The card shows the chain's latest step under the first test's name.
            const job = chain.latest;
            const first = chain.jobs[0];
            const state = jobState(job);
            const tone = jobTone(state);
            const m = jobMetrics(job);
            const name = jobName(first);
            const now = jobRunNow(job, requestedIds);
            return (
              <div
                key={chain.id}
                className="relative flex min-w-0 flex-col overflow-hidden rounded-xl border"
                style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}
              >
                {/* Beside the card button (not inside it). Deletes the chain's
                    latest step; earlier steps answer has_dependent_tests. */}
                {job.deletion && (
                  <span className="absolute right-2 top-2 z-10">
                    <DeleteControl
                      deletion={job.deletion}
                      what={t.common.delete.what.test}
                      onDelete={async () => {
                        await deleteRequest(
                          `${apiUrl}${queueDeletePath(job.id)}`,
                          await requireAccessToken(supabase),
                          t.common.delete,
                        );
                        if (chain.jobs.some((j) => j.id === openId)) closeDetail();
                        jobs.reload();
                      }}
                    />
                  </span>
                )}
                <button
                  type="button"
                  data-testid="research-hub-card"
                  onClick={() => setOpenId(chain.latest.id)}
                  aria-label={fill(tr.card.open, { name })}
                  className="flex min-w-0 flex-1 flex-col gap-1.5 p-3 text-left transition-colors hover:bg-black/[0.03]"
                >
                  <span className={`flex items-center gap-2${job.deletion ? " pr-7" : ""}`}>
                    <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: DOT[tone] }} aria-hidden />
                    <CopyName
                      text={hubCopyText(name, first.strategy_number, first.profile ?? first.strategy_family)}
                      hint={tr.form.copyName}
                      copiedLabel={tr.form.copied}
                      className="text-sm font-semibold text-slate-800"
                    >
                      {name}
                      {first.strategy_number ? <span className="ml-1.5 font-normal text-slate-400">#{first.strategy_number}</span> : null}
                    </CopyName>
                  </span>
                  <span className="truncate text-xs text-slate-500">
                    {job.profile_label} · {job.symbols.join(", ")}
                    {job.step !== null ? ` · ${fill(tr.card.step, { n: job.step })}` : ""}
                    {chain.jobs.length > 1 ? ` · ${fill(tr.card.history, { n: chain.jobs.length - 1 })}` : ""}
                  </span>
                  <span className="flex flex-wrap items-center gap-2 text-xs tabular-nums text-slate-500">
                    <Chip tone={tone}>{tr.status[state]}</Chip>
                    <span>{m.trades !== null ? fill(tr.card.trades, { n: m.trades }) : tr.card.noTrades}</span>
                    {m.returnPct !== null && (
                      <span style={{ color: m.returnPct >= 0 ? SAGE.POS : SAGE.NEG }}>{pct(m.returnPct, 2)}</span>
                    )}
                    {job.ai_proposal && canApprove(job.ai_proposal) && <Chip tone="accent">{tr.card.proposal}</Chip>}
                    {job.source === "strategy_lab" && <Chip tone="neutral">{tr.card.lab}</Chip>}
                    {/* The holdout evidence status is shown in the popup only. */}
                    {(job.holdout || job.evidence_status?.status.startsWith("HOLDOUT")) && (
                      <Chip tone="warn">{tr.card.holdout}</Chip>
                    )}
                  </span>
                </button>
                <RunNowControl
                  view={now}
                  sending={runningNow === job.id}
                  disabled={runningNow !== null}
                  onRunNow={() => void runNow(job.id)}
                />
              </div>
            );
          })
        )}
      </div>
      </>
      )}

      {openCard && (
        <BatchDetail
          key={batchId ?? openCard.root}
          apiUrl={apiUrl}
          card={openCard}
          initialBatchId={batchId}
          onChanged={(message) => {
            closeDetail();
            setToast(message);
            jobs.reload();
          }}
          onClose={closeDetail}
          allBatches={queue.data?.batches ?? []}
          jobs={queue.data?.jobs ?? []}
        />
      )}
      {open && !openCard && (
        <ResearchHubDetail
          key={openId}
          apiUrl={apiUrl}
          chain={open}
          initialStepId={openId}
          onApproved={(entry) => {
            closeDetail();
            setToast(entry ? fill(tr.modal.queuedToast, { entry }) : tr.modal.approvedToast);
            jobs.reload();
          }}
          onChanged={(message) => {
            closeDetail();
            setToast(message);
            jobs.reload();
          }}
          onClose={closeDetail}
        />
      )}
    </Tile>
  );
}

function ResearchHubDetail({
  apiUrl,
  chain,
  initialStepId,
  onApproved,
  onChanged,
  onClose,
}: {
  apiUrl: string;
  chain: HubChain;
  initialStepId: string | null;
  onApproved: (rerunEntryId: string | null) => void;
  onChanged: (message: string) => void;
  onClose: () => void;
}) {
  const t = useT();
  const tr = t.researchHub;
  const ev = t.lab.workflow.results.evidence;
  const evReason = t.lab.workflow.results.evidenceReason;
  const locale = useDateLocale();
  const supabase = useMemo(() => createClient(), []);
  const [approving, setApproving] = useState(false);
  const [approveError, setApproveError] = useState<string | null>(null);
  // Opens on the job that was clicked or linked; the step tabs switch.
  const [stepId, setStepId] = useState<string | null>(initialStepId);
  const job: HubJob = chain.jobs.find((j) => j.id === stepId) ?? chain.latest;
  const proposal = job.ai_proposal ?? null;
  const state = jobState(job);
  const m = jobMetrics(job);
  const date = (v: string) => new Date(v).toLocaleDateString(locale);

  // Appends the rerun on the next test step to the queue; nothing runs now.
  const approve = async () => {
    if (!proposal?.id) return;
    setApproving(true);
    setApproveError(null);
    try {
      const res = (await send(
        `${apiUrl}${approvePath(proposal.id)}`,
        approveRequest(await requireAccessToken(supabase)),
      )) as { rerun_entry_id?: string | null };
      onApproved(res.rerun_entry_id ?? null);
    } catch (err) {
      setApproveError(err instanceof Error ? err.message : String(err));
      setApproving(false);
    }
  };

  // "Kör igen" / "Ta bort" only change the queue; the nightly robot runs.
  const [changing, setChanging] = useState(false);
  const [changeError, setChangeError] = useState<string | null>(null);
  const change = async (url: string, init: (token: string) => RequestInit, message: string) => {
    setChanging(true);
    setChangeError(null);
    try {
      await send(`${apiUrl}${url}`, init(await requireAccessToken(supabase)));
      onChanged(message);
    } catch (err) {
      setChangeError(err instanceof Error ? err.message : String(err));
      setChanging(false);
    }
  };

  const tone = (v: number | null) => (v === null ? undefined : v >= 0 ? SAGE.POS : SAGE.NEG);
  const capital = m.windowCapitalUsd !== null ? usd(m.windowCapitalUsd, 0) : null;
  const rows: { k: string; label: string; value: string; color?: string }[] = [
    { k: "trades", label: tr.modal.trades, value: m.trades !== null ? String(m.trades) : "—" },
    {
      k: "pnl",
      label: tr.modal.pnl,
      value: m.netPnlUsd !== null ? usd(m.netPnlUsd, 2) : "—",
      color: tone(m.netPnlUsd),
    },
    ...(m.returnPct !== null
      ? [{ k: "return", label: tr.modal.returnPct, value: pct(m.returnPct, 2), color: tone(m.returnPct) }]
      : []),
    ...(capital && m.trades !== null
      ? [
          {
            k: "capital",
            label: tr.modal.capital,
            value:
              m.windows !== null
                ? fill(tr.modal.capitalWindows, { usd: capital, n: m.windows })
                : fill(tr.modal.capitalPerWindow, { usd: capital }),
          },
        ]
      : []),
    ...(m.winRatePct !== null ? [{ k: "win", label: tr.modal.winRate, value: `${m.winRatePct.toFixed(1)}%` }] : []),
    ...(m.maxDrawdownPct !== null
      ? [{ k: "dd", label: tr.modal.maxDrawdown, value: `${m.maxDrawdownPct.toFixed(2)}%`, color: SAGE.NEG }]
      : []),
    ...(m.feesUsd !== null ? [{ k: "fees", label: tr.modal.fees, value: usd(m.feesUsd, 2) }] : []),
    { k: "evidence", label: tr.modal.evidence, value: m.evidenceLevel ?? "—" },
  ];
  const perSymbol = symbolRows(job);

  return (
    <AgentModal onClose={onClose}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-lg font-semibold text-slate-800" title={job.id}>
            {jobName(job)}
          </h3>
          <p className="text-xs text-slate-500">
            {job.profile_label} · {job.symbols.join(", ")}
            {job.step !== null && job.step_kind
              ? ` · ${fill(tr.card.step, { n: job.step })} (${tr.steps[job.step_kind]})`
              : ""}
            {" · "}
            {tr.modal.period} {date(job.test_period.start)}–{date(job.test_period.end)}
          </p>
        </div>
        <span className="flex items-center gap-2">
          {/* Arkivera / Återställ the whole older card (every step). */}
          {(chain.latest.archived || (chain.latest.status !== "pending" && chain.latest.status !== "running")) && (
            <button
              type="button"
              disabled={changing}
              onClick={() =>
                void change(
                  (chain.latest.archived ? unarchiveChainPath : archiveChainPath)(chain.latest.id),
                  archiveLineageRequest,
                  chain.latest.archived ? tr.archive.restoredToast : tr.archive.archivedToast,
                )
              }
              className="rounded-md border px-2 py-1 text-xs font-medium text-slate-600 hover:bg-black/[0.03] disabled:opacity-60"
              style={{ borderColor: SAGE.BORDER }}
            >
              {chain.latest.archived ? tr.archive.restore : tr.archive.archive}
            </button>
          )}
          <Chip tone={jobTone(state)}>{tr.status[state]}</Chip>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-black/[0.05]"
          >
            {tr.modal.close}
          </button>
        </span>
      </div>

      {chain.jobs.length > 1 && (
        <div data-testid="research-hub-steps" role="tablist" className="mt-3 flex flex-wrap gap-1.5">
          {chain.jobs.map((j) => {
            const selected = j.id === job.id;
            return (
              <button
                key={j.id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setStepId(j.id)}
                className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium"
                style={{
                  borderColor: selected ? SAGE.ACCENT : SAGE.BORDER,
                  background: selected ? "#e9f1ea" : SAGE.SURFACE,
                  color: selected ? "#1f2937" : "#64748b",
                }}
              >
                <span className="inline-block h-2 w-2 rounded-full" style={{ background: DOT[jobTone(jobState(j))] }} aria-hidden />
                {j.step !== null ? fill(tr.card.step, { n: j.step }) : j.id}
              </button>
            );
          })}
        </div>
      )}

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

        {capital && m.trades !== null && (
          <p data-testid="research-hub-money-note" className="text-xs text-slate-500">
            {m.windowDays !== null
              ? fill(tr.modal.explainDays, { days: m.windowDays, usd: capital })
              : fill(tr.modal.explain, { usd: capital })}
          </p>
        )}
        {perSymbol.length > 0 && (
          <table className="w-full text-xs tabular-nums">
            <thead>
              <tr className="text-slate-500">
                <th className="pb-1 text-left font-medium">{tr.modal.symbol}</th>
                <th className="pb-1 text-right font-medium">{tr.modal.trades}</th>
                <th className="pb-1 text-right font-medium">{tr.modal.pnl}</th>
                <th className="pb-1 text-right font-medium">{tr.modal.returnPct}</th>
              </tr>
            </thead>
            <tbody>
              {perSymbol.map((r) => (
                <tr key={r.symbol}>
                  <td className="py-0.5 text-slate-700">{r.symbol}</td>
                  <td className="py-0.5 text-right text-slate-600">{r.trades ?? "—"}</td>
                  <td className="py-0.5 text-right" style={{ color: tone(r.netPnlUsd) }}>
                    {r.netPnlUsd !== null ? usd(r.netPnlUsd, 2) : "—"}
                  </td>
                  <td className="py-0.5 text-right" style={{ color: tone(r.returnPct) }}>
                    {r.returnPct !== null ? pct(r.returnPct, 2) : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {state === "missing_data" && (
          <div data-testid="research-hub-missing-data" className="rounded-lg p-2 text-xs text-slate-600" style={{ background: SAGE.SURFACE_ALT }}>
            <Label>{tr.modal.missingData}</Label>
            <ul className="mt-1 list-disc pl-4">
              {(job.missing_data ?? []).map((row) => (
                <li key={row}>{row}</li>
              ))}
            </ul>
          </div>
        )}
        {state === "failed" && (job.error || m.rejectionReason) && (
          <p className="text-xs text-slate-600">
            {job.error
              ? fill(tr.modal.error, { step: job.error.step ?? "—", reason: job.error.reason ?? String(job.error.returncode ?? "—") })
              : fill(tr.modal.rejected, { reason: m.rejectionReason ?? "—" })}
          </p>
        )}
        {job.holdout && (
          <p data-testid="research-hub-holdout" className="text-xs" style={{ color: SAGE.AMBER }}>
            {tr.modal.holdoutNote}
          </p>
        )}
        {job.evidence_status?.status.startsWith("HOLDOUT") && (
          <div data-testid="research-hub-evidence-status" className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
            <Chip tone={evidenceTone(job.evidence_status.status) as ChipTone}>
              {(ev as Record<string, string>)[job.evidence_status.status] ?? job.evidence_status.status}
            </Chip>
            <span>{job.evidence_status.reasons.map((r) => (evReason as Record<string, string>)[r] ?? r).join(" ")}</span>
          </div>
        )}
        {(job.status === "completed" || job.status === "rejected") && (
          <ResearchRobustness
            apiUrl={apiUrl}
            experimentIds={(job.result?.experiment_ids ?? []).filter((id): id is string => Boolean(id))}
          />
        )}
        {job.parameter_overrides && (
          <p className="text-xs text-slate-600">
            {fill(tr.modal.overrides, {
              changes: Object.entries(job.parameter_overrides).map(([k, v]) => `${k} = ${v}`).join(", "),
            })}
          </p>
        )}

        {proposal && (
          <div data-testid="research-hub-proposal" className="rounded-xl border p-3" style={{ borderColor: SAGE.BORDER }}>
            <Label>{tr.modal.proposalTitle}</Label>
            {proposal.explanation && (
              <p data-testid="research-hub-explanation" className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
                {proposal.explanation}
              </p>
            )}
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
            {proposal.status === "unavailable" && (
              <p className="mt-1 text-xs" style={{ color: SAGE.AMBER }}>{tr.modal.proposalUnavailable}</p>
            )}
            {proposal.status === "proposed" && !proposal.has_next_step && (
              <p className="mt-1 text-xs text-slate-500">{tr.modal.proposalLastStep}</p>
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

        {(job.can_reset || job.can_remove || job.can_run_next_step) && (
          <div data-testid="research-hub-job-actions" className="flex flex-wrap items-center gap-2">
            {job.can_run_next_step && (
              <button
                type="button"
                data-testid="research-hub-next-step"
                disabled={changing}
                onClick={() => change(nextStepPath(job.id), nextStepRequest, fill(tr.modal.nextStepToast, { entry: job.id }))}
                className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {tr.modal.nextStep}
              </button>
            )}
            {job.can_reset && (
              <button
                type="button"
                disabled={changing}
                onClick={() => change(resetPath(job.id), resetRequest, fill(tr.modal.resetToast, { entry: job.id }))}
                className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60"
                style={{ background: SAGE.ACCENT }}
              >
                {tr.modal.reset}
              </button>
            )}
            {job.can_remove && (
              // Same popover and audited POST …/delete as the card's trash
              // icon (docs/deletion.md); a refusal shows in the popover.
              <DeleteControl
                deletion={{ allowed: !changing, reason: null }}
                what={t.common.delete.what.test}
                label={tr.modal.remove}
                className="rounded-lg border border-[#c2585a] bg-white px-3 py-1.5 text-sm font-medium text-[#c2585a]"
                onDelete={async () => {
                  await deleteRequest(
                    `${apiUrl}${queueDeletePath(job.id)}`,
                    await requireAccessToken(supabase),
                    t.common.delete,
                  );
                  onChanged(fill(tr.modal.removedToast, { entry: job.id }));
                }}
              />
            )}
            {changeError && (
              <p className="w-full text-xs" style={{ color: SAGE.NEG }}>
                {fill(tr.modal.changeError, { error: changeError })}
              </p>
            )}
          </div>
        )}
      </div>
    </AgentModal>
  );
}
