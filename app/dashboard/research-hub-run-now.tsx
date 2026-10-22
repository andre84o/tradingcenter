"use client";

// The "Kör nu" area of a Research Hub card (docs/architecture.md, "Research
// Hub (dashboard)"). One look per phase so the operator always sees whether
// the test is waiting, has been asked to start or is running:
//   available → green "Kör nu" button ("Startar…" while the request is sent)
//   requested → amber status bar, no button: the robot starts it shortly
//   running   → green status bar with the current block and step
// The phase comes from the queue (runNowPhase/batchRunNow in
// research-hub-model.ts); the button only sends the request.

import { useT } from "@/app/i18n/useT";
import { fill } from "@/app/i18n/labels";
import { SAGE } from "./sage-ui";
import type { RunNowView } from "./research-hub-model";

function Spinner({ color }: { color: string }) {
  return (
    <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 animate-spin" fill="none" aria-hidden>
      <circle cx="8" cy="8" r="6" stroke={color} strokeOpacity={0.25} strokeWidth={2} />
      <path d="M14 8a6 6 0 0 0-6-6" stroke={color} strokeWidth={2} strokeLinecap="round" />
    </svg>
  );
}

export function RunNowControl({
  view,
  sending,
  disabled,
  onRunNow,
}: {
  view: RunNowView;
  /** This card's request is on its way to the API. */
  sending: boolean;
  /** Another card's request is on its way. */
  disabled: boolean;
  onRunNow: () => void;
}) {
  const tr = useT().researchHub.card;
  if (view.phase === null) return null;

  if (view.phase === "available") {
    return (
      <div className="px-3 pb-3">
        <button
          type="button"
          data-testid="research-hub-run-now"
          disabled={disabled || sending}
          aria-busy={sending || undefined}
          onClick={onRunNow}
          className="flex w-full cursor-pointer items-center justify-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          style={{ background: SAGE.ACCENT }}
        >
          {sending && <Spinner color="#ffffff" />}
          {sending ? tr.runNowStarting : tr.runNow}
        </button>
      </div>
    );
  }

  const running = view.phase === "running";
  const color = running ? SAGE.POS : SAGE.AMBER;
  const title = running
    ? view.block !== null
      ? fill(tr.runningBlock, { n: view.block, total: view.total ?? view.block })
      : tr.runningNow
    : tr.runNowWaiting;
  const hint = running ? view.step : tr.runNowWaitingHint;
  return (
    <div className="px-3 pb-3">
      <div
        role="status"
        data-testid="research-hub-run-status"
        data-phase={view.phase}
        className="flex items-start gap-2 rounded-lg border px-3 py-1.5"
        style={{ borderColor: color, background: running ? "#e4f0ea" : "#fbf3e2" }}
      >
        <span className="mt-0.5">
          <Spinner color={color} />
        </span>
        <span className="min-w-0">
          <span className="block text-sm font-medium" style={{ color }}>
            {title}
          </span>
          {hint && <span className="block truncate text-xs text-slate-600">{hint}</span>}
        </span>
      </div>
    </div>
  );
}
