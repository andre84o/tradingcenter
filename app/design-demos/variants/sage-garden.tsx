"use client";

import { useState } from "react";
import type { DemoData } from "../sample-data";

/* ----------------------------- palette tokens ----------------------------- */
const ACCENT = "#059669";
const POS = "#047857";
const NEG = "#c2585a";
const SURFACE = "#f2f7f3";
const SURFACE_ALT = "#e9f1ea";
const BORDER = "#dce7dd";

/* --------------------------- left-nav sections ----------------------------- */
const SECTIONS = [
  { id: "sg-portfolio", label: "Portfolio" },
  { id: "sg-positions", label: "Open positions" },
  { id: "sg-blotter", label: "Trade blotter" },
  { id: "sg-market", label: "Market" },
  { id: "sg-intel", label: "Market intelligence" },
  { id: "sg-signals", label: "Signals & accuracy" },
  { id: "sg-actions", label: "Buy / Sell signals" },
  { id: "sg-strategy", label: "Strategy Lab" },
  { id: "sg-challengers", label: "Challengers" },
  { id: "sg-learning", label: "Learning" },
  { id: "sg-ingestion", label: "Research ingestion" },
  { id: "sg-capability", label: "Capability center" },
  { id: "sg-system", label: "System" },
  { id: "sg-ai-ops", label: "AI budget & data" },
] as const;

/* ------------------------------- formatters -------------------------------- */
const usd = (n: number, d = 0) =>
  `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  })}`;
const signUsd = (n: number, d = 0) =>
  `${n >= 0 ? "+" : "-"}$${Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  })}`;
const pct = (n: number, d = 1) => `${n >= 0 ? "+" : ""}${n.toFixed(d)}%`;
const plain = (n: number, d = 0) =>
  n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

const toneColor = (n: number) => (n >= 0 ? POS : NEG);
const AMBER = "#9a6a00";
const signPp = (n: number, d = 1) => `${n >= 0 ? "+" : ""}${n.toFixed(d)}pp`;
const tf = (b: boolean) => (b ? "✓" : "—");
const eventRiskTone = (level: string): "pos" | "neutral" | "neg" =>
  level === "high" ? "neg" : level === "medium" ? "neutral" : "pos";

/* --------------------------------- atoms ----------------------------------- */
function Tile({
  className = "",
  id,
  children,
}: {
  className?: string;
  id?: string;
  children: React.ReactNode;
}) {
  return (
    <section
      id={id}
      className={`scroll-mt-6 rounded-2xl border p-5 ${className}`}
      style={{ background: SURFACE, borderColor: BORDER }}
    >
      {children}
    </section>
  );
}

function TileTitle({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="text-lg font-semibold tracking-tight text-slate-800">{children}</h2>
  );
}

function Label({ children }: { children: React.ReactNode }) {
  return <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{children}</p>;
}

function Chip({
  children,
  tone = "neutral",
}: {
  children: React.ReactNode;
  tone?: "neutral" | "pos" | "neg" | "accent";
}) {
  const styles: Record<string, { bg: string; fg: string }> = {
    neutral: { bg: SURFACE_ALT, fg: "#475569" },
    pos: { bg: "#e4f0ea", fg: POS },
    neg: { bg: "#f6e8e8", fg: NEG },
    accent: { bg: "#e2f1ea", fg: ACCENT },
  };
  const s = styles[tone];
  return (
    <span
      className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium tabular-nums"
      style={{ background: s.bg, color: s.fg }}
    >
      {children}
    </span>
  );
}

/* tiny utilization / progress bar */
function Bar({ value, tone = ACCENT }: { value: number; tone?: string }) {
  const w = Math.max(0, Math.min(100, value));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full" style={{ background: SURFACE_ALT }}>
      <div className="h-full rounded-full" style={{ width: `${w}%`, background: tone }} />
    </div>
  );
}

/* inline sparkline from an equity curve */
function Sparkline({ points, up }: { points: number[]; up: boolean }) {
  const w = 72;
  const h = 22;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const d = points
    .map((p, i) => {
      const x = (i / (points.length - 1)) * w;
      const y = h - ((p - min) / span) * h;
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const stroke = up ? POS : NEG;
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="overflow-visible">
      <path d={d} fill="none" stroke={stroke} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/* tiny reliability diagram: predicted confidence (bars) vs observed rate (dots) */
function Reliability({
  bins,
}: {
  bins: readonly { meanConfidence: number; observedRate: number; sampleSize: number }[];
}) {
  const w = 84;
  const h = 26;
  const n = bins.length || 1;
  const bw = w / n;
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="overflow-visible">
      {bins.map((b, i) => {
        const x = i * bw + bw * 0.2;
        const barW = bw * 0.6;
        const confH = b.meanConfidence * h;
        const obsY = h - b.observedRate * h;
        return (
          <g key={i}>
            <rect
              x={x}
              y={h - confH}
              width={barW}
              height={confH}
              rx={1}
              fill={SURFACE_ALT}
              stroke={BORDER}
              strokeWidth={0.5}
            />
            <circle
              cx={x + barW / 2}
              cy={obsY}
              r={1.8}
              fill={b.observedRate >= b.meanConfidence ? POS : NEG}
            />
          </g>
        );
      })}
    </svg>
  );
}

/* decision provenance — read-only end-to-end integrity trace (expandable) */
function ProvenanceTrace({ provenance }: { provenance: DemoData["decisionProvenance"] }) {
  const [open, setOpen] = useState(false);
  const p = provenance;
  const links: { k: string; v: boolean }[] = [
    { k: "runtime intel", v: p.integrity.runtimeIntelligenceLinked },
    { k: "market snapshot", v: p.integrity.marketSnapshotLinked },
    { k: "risk eval", v: p.integrity.riskEvaluationLinked },
    { k: "exec order", v: p.integrity.executionOrderLinked },
    { k: "exec fill", v: p.integrity.executionFillLinked },
    { k: "trade", v: p.integrity.tradeLinked },
    { k: "outcome", v: p.integrity.outcomeLinked },
  ];
  const allLinked = links.every((l) => l.v);
  return (
    <div className="mt-5 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center justify-between text-left"
      >
        <span className="flex items-center gap-2">
          <Label>Decision trace — {p.decisionId}</Label>
          <Chip tone={allLinked ? "pos" : "neg"}>{links.filter((l) => l.v).length}/{links.length} linked</Chip>
          <Chip tone="neutral">read-only</Chip>
        </span>
        <span className="text-sm text-slate-500">{open ? "–" : "+"}</span>
      </button>

      {open && (
        <div className="mt-3 space-y-3">
          <p className="text-sm text-slate-700">
            {p.agent} · {p.symbol} · <span className="font-semibold">{p.action}</span> · score{" "}
            <span className="tabular-nums" style={{ color: toneColor(p.strategyScore) }}>
              {p.strategyScore >= 0 ? "+" : ""}{p.strategyScore.toFixed(2)}
            </span>{" "}
            · conf <span className="tabular-nums">{Math.round(p.confidence * 100)}%</span>
          </p>
          <p className="text-xs text-slate-500">{p.rationale}</p>

          {/* integrity checklist */}
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
            {links.map((l) => (
              <span key={l.k} className="tabular-nums" style={{ color: l.v ? POS : "#94a3b8" }}>
                {tf(l.v)} {l.k}
              </span>
            ))}
          </div>

          {/* risk requested -> approved */}
          <div className="rounded-lg px-2.5 py-1.5 text-xs tabular-nums" style={{ background: SURFACE }}>
            risk: {p.risk.requestedAction} {usd(p.risk.requestedNotionalUsd)} →{" "}
            <span className="font-semibold text-slate-800">{p.risk.approvedAction} {usd(p.risk.approvedNotionalUsd)}</span>
            <span className="block text-slate-500">{p.risk.reason}</span>
          </div>

          {/* intelligence rows */}
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-slate-500">
                  <th className="pb-1 text-left font-medium">Role</th>
                  <th className="pb-1 text-left font-medium">Model</th>
                  <th className="pb-1 text-right font-medium">Cost</th>
                  <th className="pb-1 text-right font-medium">Cache</th>
                </tr>
              </thead>
              <tbody>
                {p.intelligence.map((r, i) => (
                  <tr key={i}>
                    <td className="py-0.5 font-medium text-slate-700">{r.role}</td>
                    <td className="py-0.5 text-slate-600">{r.provider}/{r.model}</td>
                    <td className="py-0.5 text-right tabular-nums text-slate-500">{usd(r.costUsd, 3)}</td>
                    <td className="py-0.5 text-right">{r.reusedCache ? "reused" : "fresh"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* outcome */}
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums">
            <span style={{ color: toneColor(p.outcome.netReturnPct) }}>net {pct(p.outcome.netReturnPct, 2)}</span>
            <span style={{ color: toneColor(p.outcome.excessReturnPct) }}>excess {pct(p.outcome.excessReturnPct, 2)}</span>
            <span style={{ color: POS }}>mfe {pct(p.outcome.mfePct, 2)}</span>
            <span style={{ color: NEG }}>mae {pct(p.outcome.maePct, 2)}</span>
            <span style={{ color: toneColor(p.outcome.economicPnlUsd) }}>econ {signUsd(p.outcome.economicPnlUsd, 1)}</span>
          </div>

          {/* knowledge provenance + strategy version */}
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="rounded-lg px-2.5 py-1.5 text-xs" style={{ background: SURFACE }}>
              <Label>Knowledge source</Label>
              <p className="mt-0.5 text-slate-700">{p.knowledgeProvenance.sourceTitle}</p>
              <p className="mt-0.5 text-slate-500">
                {p.knowledgeProvenance.sourceKind} ·{" "}
                <span style={{ color: p.knowledgeProvenance.consumptionProven ? POS : AMBER }}>
                  {p.knowledgeProvenance.consumptionProven ? "consumption proven" : "consumption not proven"}
                </span>
              </p>
            </div>
            <div className="rounded-lg px-2.5 py-1.5 text-xs" style={{ background: SURFACE }}>
              <Label>Strategy version</Label>
              <p className="mt-0.5 text-slate-700 tabular-nums">{p.strategyVersion.id}</p>
              <p className="mt-0.5 text-slate-500 tabular-nums">
                lineage {p.strategyVersion.lineage} · promoted {p.strategyVersion.promotedAt.slice(0, 10)}
              </p>
            </div>
          </div>

          {/* 7-step provenance chain */}
          <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
            <Label>Provenance chain</Label>
            <ol className="mt-2 space-y-1">
              {p.chain.map((c, i) => (
                <li key={i} className="flex items-start gap-2 text-xs">
                  <span className="shrink-0" style={{ color: c.proven ? POS : "#94a3b8" }}>
                    {c.proven ? "✓" : "—"}
                  </span>
                  <span className="min-w-0">
                    <span className="font-medium text-slate-700">{c.step}</span>
                    <span className="block text-slate-500">{c.detail}</span>
                  </span>
                </li>
              ))}
            </ol>
          </div>

          <p className="text-xs text-slate-400">Shared provenance, not causal — read-only trace.</p>
        </div>
      )}
    </div>
  );
}

/* small disclosure wrapper — expandable sub-block */
function Expandable({
  title,
  right,
  defaultOpen = false,
  children,
}: {
  title: React.ReactNode;
  right?: React.ReactNode;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center justify-between gap-2 text-left"
      >
        <span className="flex min-w-0 flex-wrap items-center gap-2">{title}</span>
        <span className="flex shrink-0 items-center gap-2">
          {right}
          <span className="text-sm text-slate-500">{open ? "–" : "+"}</span>
        </span>
      </button>
      {open && <div className="mt-3">{children}</div>}
    </div>
  );
}

/* readiness dot — READY green / UNREACHABLE amber / INCOMPATIBLE red */
function ReadinessDot({ readiness }: { readiness: string }) {
  const color =
    readiness === "READY" ? POS : readiness === "INCOMPATIBLE" ? NEG : AMBER;
  return (
    <span className="inline-flex items-center gap-1 text-xs tabular-nums text-slate-600">
      <span
        className="inline-block h-2 w-2 rounded-full"
        style={{ background: color }}
        aria-hidden
      />
      {readiness.toLowerCase()}
    </span>
  );
}

/* from → to + reason + at lifecycle timeline */
function LifecycleTimeline({
  rows,
}: {
  rows: readonly { from?: string | null; to?: string; event?: string; reason: string; at: string }[];
}) {
  return (
    <ol className="space-y-1.5">
      {rows.map((r, i) => (
        <li key={i} className="flex gap-2 text-xs">
          <span
            className="mt-1 inline-block h-1.5 w-1.5 shrink-0 rounded-full"
            style={{ background: ACCENT }}
            aria-hidden
          />
          <span className="min-w-0">
            <span className="font-medium text-slate-700 tabular-nums">
              {r.event
                ? r.event.replace(/_/g, " ")
                : `${r.from ?? "—"} → ${r.to ?? "—"}`}
            </span>
            <span className="text-slate-400"> · {r.at.slice(0, 10)}</span>
            <span className="block text-slate-500">{r.reason}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}

/* dim stat pair */
function Stat({ k, v, tone }: { k: string; v: React.ReactNode; tone?: string }) {
  return (
    <div>
      <p className="text-xs text-slate-500">{k}</p>
      <p className="text-sm font-semibold tabular-nums" style={{ color: tone ?? "#334155" }}>
        {v}
      </p>
    </div>
  );
}

/* one expandable agent row (lifecycle detail) */
function AgentLifecycleRow({ a }: { a: DemoData["system"]["agentsRoster"][number] }) {
  const stateTone =
    a.lifecycleState === "active" ? "pos" : a.lifecycleState === "probation" ? "neg" : "neutral";
  return (
    <Expandable
      title={
        <>
          <span className="text-sm font-medium text-slate-800">{a.agent}</span>
          <Chip tone={stateTone as "pos" | "neg" | "neutral"}>{a.lifecycleState}</Chip>
          <ReadinessDot readiness={a.capabilityReadiness} />
        </>
      }
      right={
        <span className="hidden gap-3 text-xs tabular-nums text-slate-500 sm:flex">
          <span style={{ color: NEG }}>dd {pct(a.drawdownPct, 1)}</span>
          <span>×{a.riskMultiplier.toFixed(2)}</span>
        </span>
      }
    >
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4" style={{ color: "#334155" }}>
          <Stat k="lifecycle policy" v={a.lifecyclePolicyVersion} />
          <Stat k="risk policy" v={a.riskPolicyVersion} />
          <Stat k="episodes" v={`${a.episodes} (${a.reliableEpisodes} rel.)`} />
          <Stat k="peak equity" v={usd(a.peakEquityUsd)} />
          <Stat k="exp R10 / R20 / R40" v={`${a.expectancyR10.toFixed(2)} / ${a.expectancyR20.toFixed(2)} / ${a.expectancyR40.toFixed(2)}`} tone={toneColor(a.expectancyR40)} />
          <Stat k="birth capital" v={usd(a.birthCapitalUsd)} />
          <Stat k="drawdown" v={pct(a.drawdownPct, 1)} tone={NEG} />
          <Stat k="risk ×" v={a.riskMultiplier.toFixed(2)} />
        </div>

        {/* capability reason + conditional lifecycle markers */}
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums text-slate-500">
          {a.capabilityReason && <span style={{ color: AMBER }}>capability: {a.capabilityReason}</span>}
          {a.haltReason && <span style={{ color: NEG }}>halt: {a.haltReason}</span>}
          {a.deathReason && <span style={{ color: NEG }}>death: {a.deathReason}</span>}
          {a.probationStartedAt && <span style={{ color: AMBER }}>probation {a.probationStartedAt.slice(0, 10)}</span>}
          {a.reactivatedAt && <span style={{ color: POS }}>reactivated {a.reactivatedAt.slice(0, 10)}</span>}
          {a.cooldownMin > 0 && <span style={{ color: AMBER }}>cooldown {a.cooldownMin}m</span>}
          {a.reactivationStage && <span>{a.reactivationStage.replace(/_/g, " ")}</span>}
        </div>

        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>Lifecycle history</Label>
          <div className="mt-2">
            <LifecycleTimeline rows={a.lifecycleHistory} />
          </div>
        </div>
      </div>
    </Expandable>
  );
}

/* one expandable challenger (shadow run + promotion gate) */
function ChallengerRow({ c }: { c: DemoData["challengers"][number] }) {
  const sr = c.shadowRun;
  const gate = c.promotionGate;
  const decision: string = gate.decision;
  const gateTone =
    decision === "PROMOTED" ? "pos" : decision === "REJECTED" ? "neg" : "neutral";
  const qDelta = sr.challengerQualityPct - sr.championQualityPct;
  return (
    <Expandable
      title={
        <>
          <span className="text-sm font-medium text-slate-800">{c.name}</span>
          <Chip tone="neutral">{c.lineage}</Chip>
        </>
      }
      right={<Chip tone={gateTone as "pos" | "neg" | "neutral"}>{gate.decision.toLowerCase()}</Chip>}
    >
      <div className="space-y-3">
        <p className="text-xs text-slate-500">{c.sourceKind.replace(/_/g, " ")} · status {c.status}</p>

        {/* shadow run: champion vs challenger */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <div className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs tabular-nums text-slate-600">
            <span>champ {sr.championQualityPct.toFixed(1)}%</span>
            <span style={{ color: toneColor(qDelta) }}>chal {sr.challengerQualityPct.toFixed(1)}% ({signPp(qDelta)})</span>
            <span style={{ color: toneColor(sr.positiveRatePct - 50) }}>positive {sr.positiveRatePct.toFixed(1)}%</span>
            <span>{sr.actionableSignals} signals</span>
          </div>
          <div className="flex items-center gap-2">
            <Bar value={sr.progressPct} tone={sr.progressPct >= 100 ? POS : ACCENT} />
            <span className="w-10 shrink-0 text-right text-xs tabular-nums text-slate-500">{sr.progressPct}%</span>
          </div>
        </div>

        {/* promotion gate checks */}
        <div>
          <div className="mb-1 flex flex-wrap items-center gap-2">
            <Label>Promotion gate</Label>
            {gate.reasonCodes.map((rc) => (
              <Chip key={rc} tone={decision === "PROMOTED" ? "pos" : "neutral"}>
                {rc.replace(/_/g, " ").toLowerCase()}
              </Chip>
            ))}
          </div>
          <div className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
            {gate.checks.map((ck) => (
              <div key={ck.name} className="flex items-center justify-between text-xs">
                <span className="text-slate-600">{ck.name.replace(/_/g, " ")}</span>
                <span style={{ color: ck.pass ? POS : NEG }}>{ck.pass ? "✓" : "✗"}</span>
              </div>
            ))}
          </div>
        </div>

        {/* lifecycle timeline */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>Lifecycle</Label>
          <div className="mt-2">
            <LifecycleTimeline rows={c.lifecycle} />
          </div>
        </div>
      </div>
    </Expandable>
  );
}

/* 3-way benchmark comparison (strategy vs buyHold vs sma) */
function BenchmarkCompare({ b }: { b: NonNullable<DemoData["strategies"][number]["benchmark"]> }) {
  const rows = [
    { k: "Strategy", d: b.strategy, adv: null as number | null },
    { k: "Buy & hold", d: b.buyHold, adv: b.buyHold.advantagePct },
    { k: "SMA", d: b.sma, adv: b.sma.advantagePct },
  ];
  return (
    <table className="w-full text-xs">
      <thead>
        <tr className="text-slate-500">
          <th className="pb-1 text-left font-medium">Model</th>
          <th className="pb-1 text-right font-medium">Return</th>
          <th className="pb-1 text-right font-medium">Win</th>
          <th className="pb-1 text-right font-medium">Max DD</th>
          <th className="pb-1 text-right font-medium">Advantage</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.k}>
            <td className="py-0.5 font-medium text-slate-700">{r.k}</td>
            <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(r.d.compoundReturnPct) }}>{pct(r.d.compoundReturnPct)}</td>
            <td className="py-0.5 text-right tabular-nums text-slate-600">{r.d.winRatePct.toFixed(1)}%</td>
            <td className="py-0.5 text-right tabular-nums" style={{ color: NEG }}>{r.d.maxDrawdownPct.toFixed(1)}%</td>
            <td className="py-0.5 text-right tabular-nums" style={{ color: r.adv == null ? "#94a3b8" : toneColor(r.adv) }}>
              {r.adv == null ? "—" : signPp(r.adv)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* per-strategy expandable detail: walk-forward + benchmark + diagnostics */
function StrategyDetail({ s }: { s: DemoData["strategies"][number] }) {
  const hasWindows = s.walkForwardWindows.length > 0;
  const hasBenchmark = s.benchmark != null;
  const diag = s.diagnostics;
  if (!hasWindows && !hasBenchmark && !diag) {
    return <p className="text-xs text-slate-400">No walk-forward, benchmark or diagnostics detail.</p>;
  }
  return (
    <div className="space-y-3">
      {hasWindows && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>Walk-forward windows</Label>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-slate-500">
                  <th className="pb-1 text-left font-medium">#</th>
                  <th className="pb-1 text-left font-medium">Date range</th>
                  <th className="pb-1 text-right font-medium">Return</th>
                  <th className="pb-1 text-right font-medium">Trades</th>
                  <th className="pb-1 text-right font-medium">W / L</th>
                </tr>
              </thead>
              <tbody>
                {s.walkForwardWindows.map((w) => (
                  <tr key={w.index}>
                    <td className="py-0.5 font-medium text-slate-700 tabular-nums">{w.index}</td>
                    <td className="py-0.5 text-slate-600 tabular-nums">{w.dateRange}</td>
                    <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(w.returnPct) }}>{pct(w.returnPct)}</td>
                    <td className="py-0.5 text-right tabular-nums text-slate-500">{w.trades}</td>
                    <td className="py-0.5 text-right tabular-nums">
                      <span style={{ color: POS }}>{w.wins}</span>
                      <span className="text-slate-400"> / </span>
                      <span style={{ color: NEG }}>{w.losses}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {hasBenchmark && s.benchmark && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>Benchmark comparison</Label>
          <div className="mt-2 overflow-x-auto">
            <BenchmarkCompare b={s.benchmark} />
          </div>
        </div>
      )}

      {diag && (
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <Label>Experiment diagnostics</Label>
          <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <p className="text-xs text-slate-500">Entry directions</p>
              <div className="mt-1 flex gap-3 text-xs tabular-nums">
                <span style={{ color: POS }}>long {diag.entryDirections.long}</span>
                <span style={{ color: NEG }}>short {diag.entryDirections.short}</span>
              </div>
            </div>
            <div>
              <p className="text-xs text-slate-500">Exit reasons</p>
              <div className="mt-1 space-y-0.5">
                {Object.entries(diag.exitReasons).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between text-xs tabular-nums">
                    <span className="text-slate-600">{k.replace(/_/g, " ")}</span>
                    <span className="text-slate-500">{v as number}</span>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <p className="text-xs text-slate-500">Setup rejections</p>
              <div className="mt-1 space-y-0.5">
                {diag.setupRejections.map((r) => (
                  <div key={r.reason} className="flex items-center justify-between text-xs tabular-nums">
                    <span className="text-slate-600">{r.reason}</span>
                    <span style={{ color: NEG }}>{r.count}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/* one ingestion job: pipeline stages + candidate detail */
function IngestionJob({ job }: { job: DemoData["learning"]["ingestion"]["jobs"][number] }) {
  const stageColor = (st: string) => (st === "done" ? POS : st === "active" ? ACCENT : "#cbd5e1");
  const cand = job.candidate;
  const candTone =
    cand.status === "blocked" ? "neg" : cand.status === "pending" ? "neutral" : "pos";
  return (
    <Expandable
      title={
        <>
          <span className="text-sm font-medium text-slate-800">{job.title}</span>
          <Chip tone="neutral">{job.type}</Chip>
        </>
      }
      right={
        <Chip tone={job.status === "queued" ? "neutral" : "accent"}>{job.status}</Chip>
      }
    >
      <div className="space-y-3">
        <div className="flex items-center gap-2">
          <Bar value={job.progressPct} tone={job.progressPct >= 100 ? POS : ACCENT} />
          <span className="w-10 shrink-0 text-right text-xs tabular-nums text-slate-500">{job.progressPct}%</span>
        </div>

        {/* 7-stage pipeline */}
        <div className="flex flex-wrap gap-x-3 gap-y-1">
          {job.stages.map((st) => (
            <span key={st.name} className="inline-flex items-center gap-1 text-xs text-slate-600">
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: stageColor(st.status) }} aria-hidden />
              {st.name.replace(/_/g, " ")}
            </span>
          ))}
        </div>

        {/* candidate detail */}
        <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
          <div className="mb-1 flex flex-wrap items-center gap-2">
            <Label>Candidate</Label>
            <Chip tone={candTone as "pos" | "neg" | "neutral"}>{cand.status}</Chip>
            <Chip tone="neutral">builder {cand.featureBuilderStatus.replace(/_/g, " ")}</Chip>
          </div>
          <p className="text-xs text-slate-600 tabular-nums">
            {cand.strategyType.replace(/_/g, " ")} · {cand.direction}
          </p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {cand.requiredFeatures.map((rf) => {
              const gap = (cand.featureGaps as readonly string[]).includes(rf);
              return (
                <span
                  key={rf}
                  className="inline-flex items-center rounded-full px-2 py-0.5 text-xs"
                  style={{ background: gap ? "#f6e8e8" : SURFACE_ALT, color: gap ? NEG : "#475569" }}
                >
                  {gap ? "✗ " : "✓ "}{rf.replace(/_/g, " ")}
                </span>
              );
            })}
          </div>
          {cand.failedChecks.length > 0 && (
            <p className="mt-2 text-xs" style={{ color: NEG }}>
              failed: {cand.failedChecks.map((f) => f.replace(/_/g, " ")).join(", ")}
            </p>
          )}
        </div>
      </div>
    </Expandable>
  );
}

/* capability notice row */
function CapabilityNotice({ n }: { n: DemoData["capabilityNotices"][number] }) {
  const toneFor: Record<string, "pos" | "neg" | "neutral" | "accent"> = {
    done: "pos",
    working: "accent",
    needs_decision: "neutral",
    needs_definition: "neutral",
    internal_error: "neg",
  };
  return (
    <div className="rounded-lg p-2.5" style={{ background: SURFACE }}>
      <div className="flex items-start justify-between gap-2">
        <span className="text-sm text-slate-700">{n.feature}</span>
        <Chip tone={toneFor[n.state] ?? "neutral"}>{n.state.replace(/_/g, " ")}</Chip>
      </div>
      <p className="mt-1 text-xs text-slate-500">{n.message}</p>
      <p className="mt-1 text-xs text-slate-400 tabular-nums">
        {n.sources.join(", ")} · {n.occurrences}×
      </p>
    </div>
  );
}

/* -------------------- add-source (compact, collapsible) -------------------- */
const SOURCE_TYPES = ["YouTube", "URL", "Fil", "Text"] as const;
type SourceType = (typeof SOURCE_TYPES)[number];

function AddSource() {
  const [open, setOpen] = useState(false);
  const [type, setType] = useState<SourceType>("YouTube");

  const placeholder =
    type === "YouTube"
      ? "Klistra in YouTube-länk…"
      : type === "URL"
        ? "https://…"
        : "Beskriv eller klistra in text…";

  return (
    <div className="mb-3 border-b pb-3" style={{ borderColor: BORDER }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between rounded-md px-1 py-1 text-sm transition-colors hover:bg-black/[0.03]"
        style={{ color: ACCENT }}
        aria-expanded={open}
      >
        <span className="font-medium">+ Lägg till källa</span>
        <span className="text-xs" style={{ color: "#64748b" }}>
          {open ? "▾" : "▸"}
        </span>
      </button>

      {open && (
        <div
          className="mt-2 space-y-2 rounded-lg border p-2.5"
          style={{ background: SURFACE_ALT, borderColor: BORDER }}
        >
          {/* source-type segmented control */}
          <div className="flex items-center gap-1">
            {SOURCE_TYPES.map((t) => {
              const on = t === type;
              return (
                <button
                  key={t}
                  type="button"
                  onClick={() => setType(t)}
                  className="rounded-md px-2 py-1 text-xs font-medium transition-colors"
                  style={{
                    background: on ? ACCENT : SURFACE,
                    color: on ? "#ffffff" : "#64748b",
                    borderColor: BORDER,
                  }}
                >
                  {t}
                </button>
              );
            })}
          </div>

          {/* input row (text input, or file button for "Fil") */}
          {type === "Fil" ? (
            <button
              type="button"
              className="rounded-md border px-2.5 py-1.5 text-sm transition-colors hover:bg-black/[0.03]"
              style={{ background: SURFACE, borderColor: BORDER, color: "#475569" }}
            >
              📎 Välj fil
            </button>
          ) : (
            <input
              type="text"
              placeholder={placeholder}
              className="w-full rounded-md border px-2.5 py-1.5 text-sm outline-none"
              style={{ background: SURFACE, borderColor: BORDER, color: "#334155" }}
            />
          )}

          {/* note + submit row */}
          <div className="flex items-center gap-2">
            <input
              type="text"
              placeholder="✎ Anteckning (valfritt)"
              className="min-w-0 flex-1 rounded-md border px-2.5 py-1.5 text-xs outline-none"
              style={{ background: SURFACE, borderColor: BORDER, color: "#334155" }}
            />
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="rounded-md px-3 py-1.5 text-sm font-medium text-white transition-opacity hover:opacity-90"
              style={{ background: ACCENT }}
            >
              Lägg till
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/* ------------------------------- component --------------------------------- */
export function SageGarden({ data }: { data: DemoData }) {
  const {
    portfolio,
    openPositions,
    trades,
    quant,
    structureLevels,
    regime,
    marketIntel,
    decisions,
    accuracy,
    aiShadow,
    decisionProvenance,
    experiments,
    strategies,
    champions,
    challengers,
    championHistory,
    capabilityNotices,
    learning,
    system,
    chart,
  } = data;

  const symbols = Array.from(new Set(quant.map((q) => q.symbol)));
  const timeframes = ["1m", "5m", "15m", "60m"] as const;

  const cd = learning.costDrag;
  const dragSteps = [
    { k: "Market ref", v: cd.marketReferenceReturnPct },
    { k: "Slippage", v: cd.slippageDragPct },
    { k: "Fees", v: cd.feeDragPct },
    { k: "AI cost", v: cd.aiDragPct },
    { k: "Economic", v: cd.economicReturnPct },
  ];

  const [active, setActive] = useState<string>("sg-portfolio");

  const go = (id: string) => {
    setActive(id);
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div
      className="mx-auto max-w-[1400px] px-4 py-10 xl:max-w-[1680px] xl:px-6 2xl:max-w-[2100px] 2xl:px-8 min-[1920px]:max-w-[2240px] min-[2400px]:max-w-[2480px]"
      style={{ color: "#1f2937", scrollBehavior: "smooth" }}
    >
      {/* header */}
      <header className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-tight text-slate-800">Sage Garden</h1>
          <p className="text-sm text-slate-500">
            A calm, consolidated view across crypto and equities.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Chip tone="accent">regime {regime.primary}</Chip>
          <Chip tone="pos">{regime.directional}</Chip>
          <span className="text-xs text-slate-500 tabular-nums">
            data {system.dataFreshnessSeconds}s fresh
          </span>
        </div>
      </header>

      <div className="flex gap-8">
        {/* ---------- LEFT SECTION NAV ---------- */}
        <nav className="hidden w-52 shrink-0 md:block">
          <div className="sticky top-6">
            <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
              Sections
            </p>
            <ol className="mt-3 space-y-1">
              {SECTIONS.map((s, i) => {
                const on = active === s.id;
                return (
                  <li key={s.id}>
                    <button
                      onClick={() => go(s.id)}
                      className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm transition-colors"
                      style={{
                        background: on ? SURFACE_ALT : "transparent",
                        color: on ? ACCENT : "#64748b",
                        fontWeight: on ? 600 : 400,
                      }}
                    >
                      <span
                        className="inline-flex h-5 w-5 items-center justify-center rounded-md text-xs tabular-nums"
                        style={{
                          background: on ? ACCENT : SURFACE,
                          color: on ? "#fff" : "#94a3b8",
                        }}
                      >
                        {i + 1}
                      </span>
                      {s.label}
                    </button>
                  </li>
                );
              })}
            </ol>
          </div>
        </nav>

        {/* ---------- BENTO MOSAIC ---------- */}
        <div className="min-w-0 flex-1 grid grid-cols-1 gap-4 md:grid-cols-6 xl:grid-cols-12 xl:gap-5">
        {/* 1. PORTFOLIO OVERVIEW — hero tile, wide + tall */}
        <Tile id="sg-portfolio" className="md:col-span-4 md:row-span-2 xl:col-span-6 xl:row-auto">
          <div className="mb-4 flex items-center justify-between">
            <TileTitle>Portfolio</TileTitle>
            <Chip tone="accent">{portfolio.activeAgents} active agents</Chip>
          </div>

          <div className="mb-5 flex flex-wrap items-end gap-6">
            <div>
              <Label>Total equity</Label>
              <p className="text-lg font-semibold tabular-nums text-slate-800">
                {usd(portfolio.totalEquityUsd)}
              </p>
            </div>
            <div>
              <Label>Day P&amp;L</Label>
              <p
                className="text-lg font-semibold tabular-nums"
                style={{ color: toneColor(portfolio.dayPnlUsd) }}
              >
                {signUsd(portfolio.dayPnlUsd)}{" "}
                <span className="text-sm font-medium">({pct(portfolio.dayPnlPct)})</span>
              </p>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
              <Label>Exposure</Label>
              <p className="text-sm font-semibold tabular-nums text-slate-800">
                {usd(portfolio.exposureUsd)}{" "}
                <span className="font-medium text-slate-500">/ {usd(portfolio.exposureLimitUsd)}</span>
              </p>
              <div className="mt-2">
                <Bar value={portfolio.exposurePct} tone={ACCENT} />
              </div>
              <p className="mt-1 text-xs tabular-nums text-slate-500">{portfolio.exposurePct}% of limit</p>
            </div>

            <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
              <Label>Daily loss</Label>
              <p className="text-sm font-semibold tabular-nums" style={{ color: toneColor(portfolio.dailyLossUsd) }}>
                {usd(portfolio.dailyLossUsd)}{" "}
                <span className="font-medium text-slate-500">/ {usd(portfolio.dailyLossLimitUsd)}</span>
              </p>
              <div className="mt-2">
                <Bar
                  value={(Math.abs(portfolio.dailyLossUsd) / Math.abs(portfolio.dailyLossLimitUsd)) * 100}
                  tone={NEG}
                />
              </div>
              <p className="mt-1 text-xs tabular-nums text-slate-500">
                {((Math.abs(portfolio.dailyLossUsd) / Math.abs(portfolio.dailyLossLimitUsd)) * 100).toFixed(1)}% of cap
              </p>
            </div>

            <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
              <Label>AI cost / day</Label>
              <p className="text-sm font-semibold tabular-nums text-slate-800">{usd(portfolio.aiCostDayUsd, 2)}</p>
              <p className="mt-2 text-xs text-slate-500 tabular-nums">
                {portfolio.openPositions} open · {portfolio.deadAgents} retired · gen {portfolio.generations}
              </p>
            </div>
          </div>
        </Tile>

        {/* Market regime quick tile */}
        <Tile className="md:col-span-2 xl:col-span-3">
          <TileTitle>Regime</TileTitle>
          <div className="mt-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-sm text-slate-600">Primary</span>
              <Chip tone="accent">{regime.primary}</Chip>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-sm text-slate-600">Direction</span>
              <Chip tone={regime.directional === "bullish" ? "pos" : "neg"}>{regime.directional}</Chip>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-sm text-slate-600">Volatility</span>
              <Chip>{regime.volatility}</Chip>
            </div>
            <div>
              <div className="mb-1 flex items-center justify-between">
                <span className="text-sm text-slate-600">Trend agreement</span>
                <span className="text-sm font-semibold tabular-nums text-slate-800">
                  {Math.round(regime.trendAgreement * 100)}%
                </span>
              </div>
              <Bar value={regime.trendAgreement * 100} tone={ACCENT} />
            </div>
          </div>
        </Tile>

        {/* AI cost / agents micro tile */}
        <Tile className="md:col-span-2 xl:col-span-3">
          <TileTitle>Fleet</TileTitle>
          <div className="mt-3 grid grid-cols-2 gap-3">
            <div>
              <Label>Active</Label>
              <p className="text-lg font-semibold tabular-nums" style={{ color: ACCENT }}>
                {portfolio.activeAgents}
              </p>
            </div>
            <div>
              <Label>Retired</Label>
              <p className="text-lg font-semibold tabular-nums text-slate-500">{portfolio.deadAgents}</p>
            </div>
            <div>
              <Label>Generations</Label>
              <p className="text-sm font-semibold tabular-nums text-slate-800">{portfolio.generations}</p>
            </div>
            <div>
              <Label>Open risk</Label>
              <p className="text-sm font-semibold tabular-nums text-slate-800">{portfolio.openPositions} pos</p>
            </div>
          </div>
        </Tile>

        {/* 2. OPEN POSITIONS — wide live-risk table */}
        <Tile id="sg-positions" className="md:col-span-6 xl:col-span-12">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Open positions — live risk</TileTitle>
            <Chip tone="neg">unrealized risk on the book</Chip>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 text-left font-medium">Symbol</th>
                  <th className="px-3 py-2 text-left font-medium">Side</th>
                  <th className="px-3 py-2 text-right font-medium">Qty</th>
                  <th className="px-3 py-2 text-right font-medium">Entry</th>
                  <th className="px-3 py-2 text-right font-medium">Mark</th>
                  <th className="px-3 py-2 text-right font-medium">Unreal. P&amp;L</th>
                  <th className="px-3 py-2 text-right font-medium">Notional (req → appr)</th>
                  <th className="px-3 py-2 text-right font-medium">Spread</th>
                  <th className="px-3 py-2 text-right font-medium">Stop</th>
                  <th className="px-3 py-2 text-right font-medium">Target</th>
                  <th className="px-3 py-2 text-right font-medium">R:R</th>
                  <th className="px-3 py-2 text-right font-medium">MFE / MAE</th>
                  <th className="px-3 py-2 text-right font-medium">Hold / left</th>
                  <th className="pl-3 py-2 text-right font-medium">Regime</th>
                </tr>
              </thead>
              <tbody>
                {openPositions.map((p, i) => (
                  <tr key={i} className="border-t" style={{ borderColor: BORDER }}>
                    <td className="py-2.5 pr-3 font-semibold text-slate-800">{p.symbol}</td>
                    <td className="px-3 py-2.5">
                      <Chip tone={p.side === "long" ? "pos" : "neg"}>{p.side}</Chip>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{p.qty}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{plain(p.entryPrice)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-800">{plain(p.markPrice)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: toneColor(p.unrealizedPnlUsd) }}>
                      {signUsd(p.unrealizedPnlUsd)} <span className="font-medium">({pct(p.unrealizedPnlPct, 2)})</span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">
                      {usd(p.requestedNotionalUsd)} → <span className="font-semibold text-slate-800">{usd(p.approvedNotionalUsd)}</span>
                      <span className="block text-xs text-slate-500">
                        {p.bindingCap === "none" ? "no cap" : `cap: ${p.bindingCap}`}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{p.spreadBps.toFixed(1)}bps</td>
                    <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: NEG }}>{plain(p.stopLoss)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: POS }}>{plain(p.takeProfit)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-800">{p.rr.toFixed(1)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-xs">
                      <span style={{ color: POS }}>{pct(p.mfePct, 2)}</span>
                      <span className="text-slate-400"> / </span>
                      <span style={{ color: NEG }}>{pct(p.maePct, 2)}</span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">
                      {p.holdMinutes}m
                      <span className="block text-xs text-slate-400">{p.maxHoldRemainingMin}m left</span>
                    </td>
                    <td className="pl-3 py-2.5 text-right">
                      <Chip>{p.regime}</Chip>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Tile>

        {/* 3. TRADE BLOTTER — wide realized table */}
        <Tile id="sg-blotter" className="md:col-span-6 xl:col-span-12">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Trade blotter — realized</TileTitle>
            <Chip>{trades.length} recent fills</Chip>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 text-left font-medium">Symbol</th>
                  <th className="px-3 py-2 text-left font-medium">Side</th>
                  <th className="px-3 py-2 text-right font-medium">Entry → Exit</th>
                  <th className="px-3 py-2 text-right font-medium">Ref → Fill</th>
                  <th className="px-3 py-2 text-right font-medium">Realized</th>
                  <th className="px-3 py-2 text-right font-medium">R (planned)</th>
                  <th className="px-3 py-2 text-right font-medium">Return</th>
                  <th className="px-3 py-2 text-right font-medium">MFE / MAE</th>
                  <th className="px-3 py-2 text-right font-medium">Fee</th>
                  <th className="px-3 py-2 text-right font-medium">Slip</th>
                  <th className="px-3 py-2 text-right font-medium">Hold</th>
                  <th className="pl-3 py-2 text-right font-medium">Exit</th>
                </tr>
              </thead>
              <tbody>
                {trades.map((t, i) => (
                  <tr key={i} className="border-t" style={{ borderColor: BORDER }}>
                    <td className="py-2.5 pr-3 font-semibold text-slate-800">{t.symbol}</td>
                    <td className="px-3 py-2.5">
                      <Chip tone={t.side === "long" ? "pos" : "neg"}>{t.side}</Chip>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">
                      {plain(t.entryPrice)} → {plain(t.exitPrice)}
                      {t.triggerPrice != null && (
                        <span className="block text-xs text-slate-400">trig {plain(t.triggerPrice)}</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-xs text-slate-500">
                      {plain(t.refPrice)} <span className="text-slate-400">({t.refSide})</span> → {plain(t.exitPrice)}
                      <span className="block" style={{ color: AMBER }}>slip {t.slippageBps.toFixed(1)}bps</span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: toneColor(t.realizedPnlUsd) }}>
                      {signUsd(t.realizedPnlUsd)}
                    </td>
                    <td
                      className="px-3 py-2.5 text-right tabular-nums font-medium"
                      style={{ color: t.rReliable ? toneColor(t.rMultiple) : "#94a3b8" }}
                      title={t.rReliable ? undefined : "R estimate not reliable for this trade"}
                    >
                      {t.rMultiple >= 0 ? "+" : ""}{t.rMultiple.toFixed(1)}R
                      <span className="block text-xs text-slate-400">
                        {t.plannedRiskR.toFixed(1)}R{t.rReliable ? "" : " *"}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: toneColor(t.returnPct) }}>
                      {pct(t.returnPct, 2)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-xs">
                      <span style={{ color: POS }}>{pct(t.mfePct, 2)}</span>
                      <span className="text-slate-400"> / </span>
                      <span style={{ color: NEG }}>{pct(t.maePct, 2)}</span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{usd(t.feeUsd, 1)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{usd(t.slippageUsd, 1)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{t.holdMinutes}m</td>
                    <td className="pl-3 py-2.5 text-right">
                      <Chip>{t.exitReason.replace("_", " ")}</Chip>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Tile>

        {/* 4. MARKET — multi-timeframe per symbol */}
        <Tile id="sg-market" className="md:col-span-6 xl:col-span-12">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Market — timeframe scan</TileTitle>
            <Chip tone="accent">{regime.primary}</Chip>
          </div>

          {/* enriched regime chip row */}
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <Chip tone={regime.directionalState === "bullish" ? "pos" : regime.directionalState === "bearish" ? "neg" : "neutral"}>
              dir {regime.directionalState}
            </Chip>
            <Chip tone={regime.volatilityState === "normal" ? "neutral" : "accent"}>
              vol {regime.volatilityState} {regime.volatilityRatio.toFixed(2)}×
            </Chip>
            <Chip>local {regime.localBias}</Chip>
            <Chip>macro {regime.macroBias}</Chip>
            <Chip tone={regime.trendAgreementBool ? "pos" : "neg"}>
              {regime.trendAgreementBool ? "trend aligned" : "trend split"} · {Math.round(regime.trendAgreement * 100)}%
            </Chip>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            {symbols.map((sym) => {
              const rows = timeframes
                .map((tf) => quant.find((q) => q.symbol === sym && q.timeframe === tf))
                .filter(Boolean) as typeof quant[number][];
              const close = rows[0]?.close ?? 0;
              const lv = structureLevels.find((s) => s.symbol === sym);
              return (
                <div key={sym} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                  <div className="mb-2 flex items-baseline justify-between">
                    <span className="text-sm font-semibold text-slate-800">{sym}</span>
                    <span className="text-sm font-semibold tabular-nums text-slate-800">{plain(close)}</span>
                  </div>

                  {/* nearest support / resistance */}
                  {lv && (
                    <div className="mb-2 flex items-center justify-between rounded-lg px-2 py-1 text-xs tabular-nums" style={{ background: SURFACE }}>
                      <span style={{ color: NEG }}>
                        R {plain(lv.nearestResistance)} <span className="text-slate-400">+{lv.distToResistancePct.toFixed(2)}% · {lv.resistanceStrength}</span>
                      </span>
                      <span style={{ color: POS }}>
                        S {plain(lv.nearestSupport)} <span className="text-slate-400">-{lv.distToSupportPct.toFixed(2)}% · {lv.supportStrength}</span>
                      </span>
                    </div>
                  )}

                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="text-slate-500">
                          <th className="pb-1 text-left font-medium">TF</th>
                          <th className="pb-1 text-right font-medium">RSI</th>
                          <th className="pb-1 text-right font-medium">Score</th>
                          <th className="pb-1 text-right font-medium">MACDh</th>
                          <th className="pb-1 text-right font-medium">E200</th>
                          <th className="pb-1 text-right font-medium">BBw</th>
                          <th className="pb-1 text-right font-medium">VWAP</th>
                          <th className="pb-1 text-right font-medium">Mom</th>
                          <th className="pb-1 text-right font-medium">Vol×</th>
                          <th className="pb-1 text-right font-medium">Struct</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => (
                          <tr key={r.timeframe}>
                            <td className="py-0.5 font-medium text-slate-700">{r.timeframe}</td>
                            <td className="py-0.5 text-right tabular-nums text-slate-600">{r.rsi}</td>
                            <td className="py-0.5 text-right tabular-nums font-medium" style={{ color: toneColor(r.score) }}>
                              {r.score >= 0 ? "+" : ""}{r.score.toFixed(2)}
                            </td>
                            <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(r.macdHist) }}>
                              {r.macdHist >= 0 ? "+" : ""}{r.macdHist.toFixed(1)}
                            </td>
                            <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(r.ema200DistPct) }}>
                              {r.ema200DistPct >= 0 ? "+" : ""}{r.ema200DistPct.toFixed(1)}%
                            </td>
                            <td className="py-0.5 text-right tabular-nums text-slate-600">
                              {r.bbBandwidthPct.toFixed(1)}%
                              {r.bbBreakout === "up" && <span style={{ color: POS }}> ▲</span>}
                              {r.bbBreakout === "down" && <span style={{ color: NEG }}> ▼</span>}
                            </td>
                            <td className="py-0.5 text-right tabular-nums text-slate-500">{plain(r.vwap)}</td>
                            <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(r.momentumPct) }}>
                              {r.momentumPct >= 0 ? "+" : ""}{r.momentumPct.toFixed(2)}
                            </td>
                            <td className="py-0.5 text-right tabular-nums text-slate-600">{r.volumeRatio.toFixed(2)}</td>
                            <td className="py-0.5 text-right">
                              <span style={{ color: r.structureDirection === "uptrend" ? POS : r.structureDirection === "downtrend" ? NEG : "#64748b" }}>
                                {r.structureDirection === "uptrend" ? "▲" : r.structureDirection === "downtrend" ? "▼" : "—"}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              );
            })}
          </div>
        </Tile>

        {/* 4b. MARKET INTELLIGENCE */}
        <Tile id="sg-intel" className="md:col-span-6 xl:col-span-12">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Market intelligence</TileTitle>
            <div className="flex items-center gap-2">
              <Chip tone={marketIntel.newsRegime === "risk_on" ? "pos" : marketIntel.newsRegime === "risk_off" ? "neg" : "neutral"}>
                news {marketIntel.newsRegime.replace("_", " ")}
              </Chip>
              <Chip tone={eventRiskTone(marketIntel.eventRiskLevel)}>
                event risk {marketIntel.eventRiskLevel} · {(marketIntel.eventRisk * 100).toFixed(0)}%
              </Chip>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {/* events */}
            <div className="md:col-span-2 space-y-2">
              {marketIntel.events.slice(0, 3).map((e, i) => (
                <div key={i} className="rounded-xl p-2.5" style={{ background: SURFACE_ALT }}>
                  <div className="flex items-start justify-between gap-2">
                    <span className="text-sm text-slate-700">{e.headline}</span>
                    <Chip tone={e.impact === "bullish" ? "pos" : e.impact === "bearish" ? "neg" : "neutral"}>
                      {e.impact}
                    </Chip>
                  </div>
                  <p className="mt-1 text-xs text-slate-500 tabular-nums">
                    {e.category} · severity {(e.severity * 100).toFixed(0)}% · {e.source}
                  </p>
                </div>
              ))}
            </div>

            {/* macro + freshness */}
            <div className="space-y-3">
              <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                <Label>Macro</Label>
                <p className="text-sm font-semibold tabular-nums text-slate-800">
                  {marketIntel.macro.seriesCount} series
                </p>
                <p className="text-xs text-slate-500 tabular-nums">
                  vintage {marketIntel.macro.vintageDate}
                  {marketIntel.macro.pointInTime ? " · point-in-time" : ""}
                </p>
              </div>
              <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                <div className="flex items-center justify-between">
                  <Label>Freshness</Label>
                  <Chip tone={marketIntel.isFresh ? "pos" : "neg"}>
                    {marketIntel.isFresh ? "fresh" : "stale"} {marketIntel.freshnessSeconds}s
                  </Chip>
                </div>
                <p className="mt-1 text-xs text-slate-500 tabular-nums">fp {marketIntel.fingerprint}</p>
              </div>
            </div>
          </div>
        </Tile>

        {/* 5. SIGNALS & ACCURACY — tall tile */}
        <Tile id="sg-signals" className="md:col-span-2 md:row-span-1 xl:col-span-4">
          <TileTitle>Signals &amp; accuracy</TileTitle>
          <div className="mt-3 space-y-2">
            {decisions.map((d, i) => (
              <div key={i} className="rounded-xl p-2.5" style={{ background: SURFACE_ALT }}>
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-slate-800">{d.agent}</span>
                  <Chip tone={d.action === "buy" ? "pos" : d.action === "sell" ? "neg" : "neutral"}>
                    {d.action}
                  </Chip>
                </div>
                <p className="mt-1 text-xs text-slate-600">{d.rationale}</p>
                <div className="mt-1 flex gap-3 text-xs tabular-nums text-slate-500">
                  <span style={{ color: toneColor(d.score) }}>score {d.score >= 0 ? "+" : ""}{d.score.toFixed(2)}</span>
                  <span>conf {Math.round(d.confidence * 100)}%</span>
                </div>
              </div>
            ))}
          </div>
        </Tile>

        {/* BUY / SELL SIGNALS — scannable trade-action feed */}
        <Tile id="sg-actions" className="md:col-span-4 xl:col-span-8">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Buy / Sell signals</TileTitle>
            <Chip tone="accent">{chart.symbol}</Chip>
          </div>
          <div className="space-y-2">
            {chart.markers.map((m, i) => {
              const cfg =
                m.action === "buy"
                  ? { arrow: "▲", color: POS, bg: "#e4f0ea", chip: "pos" as const }
                  : m.action === "sell"
                  ? { arrow: "▼", color: NEG, bg: "#f6e8e8", chip: "neg" as const }
                  : { arrow: "●", color: "#64748b", bg: SURFACE_ALT, chip: "neutral" as const };

              // Risk Guard outcome — blocked/halted mean the trade did NOT execute.
              const didNotTrade = m.status === "blocked" || m.status === "halted";
              const roundTrip =
                (m.action === "sell" || m.action === "close") && m.entryPrice != null;

              return (
                <div
                  key={i}
                  className="rounded-xl p-3"
                  style={{
                    background: SURFACE_ALT,
                    opacity: didNotTrade ? 0.6 : 1,
                    border: didNotTrade ? `1px dashed ${NEG}` : "1px solid transparent",
                  }}
                >
                  <div className="flex items-center gap-3">
                    {/* strong action indicator */}
                    <span
                      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold"
                      style={{
                        background: didNotTrade ? "#f6e8e8" : cfg.bg,
                        color: didNotTrade ? NEG : cfg.color,
                      }}
                      aria-hidden
                    >
                      {cfg.arrow}
                    </span>

                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Chip tone={cfg.chip}>{m.action}</Chip>
                        <span className="text-sm font-semibold text-slate-800">{chart.symbol}</span>

                        {/* RISK GUARD STATUS */}
                        {m.status === "filled" && (
                          <span
                            className="text-sm font-semibold"
                            style={{ color: POS }}
                            title="Executed cleanly"
                            aria-label="filled"
                          >
                            ✓
                          </span>
                        )}
                        {m.status === "reduced" && (
                          <span
                            className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold tabular-nums"
                            style={{ background: "#fbeccb", color: "#9a6a00" }}
                          >
                            REDUCED
                          </span>
                        )}
                        {m.status === "blocked" && (
                          <span
                            className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-bold uppercase tracking-wide"
                            style={{ background: NEG, color: "#fff" }}
                          >
                            Blocked
                          </span>
                        )}
                        {m.status === "halted" && (
                          <span
                            className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-bold uppercase tracking-wide"
                            style={{ background: NEG, color: "#fff" }}
                          >
                            Halted
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-xs text-slate-500 tabular-nums">
                        {m.t} · {m.agent}
                      </p>
                    </div>

                    {/* big, readable price — struck through when it did not trade */}
                    <span
                      className="shrink-0 text-lg font-semibold tabular-nums"
                      style={{
                        color: didNotTrade ? "#94a3b8" : cfg.color,
                        textDecoration: didNotTrade ? "line-through" : "none",
                      }}
                    >
                      {plain(m.price)}
                    </span>
                  </div>

                  {/* Risk Guard reason for non-clean outcomes */}
                  {m.statusReason && (
                    <p
                      className="mt-2 text-xs"
                      style={{ color: didNotTrade ? NEG : "#9a6a00" }}
                    >
                      {didNotTrade ? "Did not trade — " : ""}
                      {m.statusReason}
                    </p>
                  )}

                  {/* BOUGHT-AT PRICE + REALIZED RESULT for round-trips */}
                  {roundTrip && (
                    <div
                      className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg px-2.5 py-1.5"
                      style={{ background: SURFACE }}
                    >
                      <span className="text-sm tabular-nums text-slate-600">
                        bought{" "}
                        <span className="font-semibold text-slate-800">
                          {plain(m.entryPrice as number)}
                        </span>{" "}
                        → <span className="font-semibold text-slate-800">{plain(m.price)}</span>
                      </span>
                      {m.pnlUsd != null && m.pnlPct != null && (
                        <span
                          className="text-sm font-semibold tabular-nums"
                          style={{ color: toneColor(m.pnlUsd) }}
                        >
                          {signUsd(m.pnlUsd)}{" "}
                          <span className="text-xs font-medium">({pct(m.pnlPct, 2)})</span>
                        </span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </Tile>

        {/* accuracy / calibration table — wide */}
        <Tile className="md:col-span-6 xl:col-span-12">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Edge &amp; calibration</TileTitle>
            <Chip tone="accent">accuracy vs baseline</Chip>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 text-left font-medium">Agent</th>
                  <th className="px-3 py-2 text-left font-medium">Horizon</th>
                  <th className="px-3 py-2 text-right font-medium">Samples</th>
                  <th className="px-3 py-2 text-right font-medium">Accuracy</th>
                  <th className="px-3 py-2 text-right font-medium">Baseline</th>
                  <th className="px-3 py-2 text-right font-medium">Edge</th>
                  <th className="px-3 py-2 text-right font-medium">Conf gap</th>
                  <th className="px-3 py-2 text-right font-medium">Class support</th>
                  <th className="px-3 py-2 text-right font-medium">Brier</th>
                  <th className="px-3 py-2 text-right font-medium">ECE</th>
                  <th className="px-3 py-2 text-center font-medium">Reliability</th>
                  <th className="pl-3 py-2 text-right font-medium">Evidence</th>
                </tr>
              </thead>
              <tbody>
                {accuracy.map((a, i) => (
                  <tr key={i} className="border-t" style={{ borderColor: BORDER }}>
                    <td className="py-2.5 pr-3 font-semibold text-slate-800">{a.agent}</td>
                    <td className="px-3 py-2.5 text-slate-600">{a.horizon}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{a.samples}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-800">{a.accuracyPct.toFixed(1)}%</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{a.baselinePct.toFixed(1)}%</td>
                    <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: toneColor(a.edgePp) }}>
                      +{a.edgePp.toFixed(1)}pp
                    </td>
                    <td
                      className="px-3 py-2.5 text-right tabular-nums"
                      style={{ color: a.confidenceGapPp > 0 ? AMBER : POS }}
                      title={a.confidenceGapPp > 0 ? "over-confident" : "under-confident"}
                    >
                      {signPp(a.confidenceGapPp)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-xs">
                      <span style={{ color: a.classSupportOk ? POS : AMBER }}>{a.classSupportOk ? "ok" : "thin"}</span>
                      <span className="block text-slate-400">
                        <span style={{ color: POS }}>{a.successCount}</span>/<span style={{ color: NEG }}>{a.failureCount}</span>
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{a.brier.toFixed(3)}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{a.ecePct.toFixed(1)}%</td>
                    <td className="px-3 py-2.5 text-center">
                      <div className="inline-flex"><Reliability bins={a.reliabilityBins} /></div>
                    </td>
                    <td className="pl-3 py-2.5 text-right">
                      <Chip tone={a.evidenceStatus === "OBSERVATIONAL" ? "neutral" : "neg"}>
                        {a.evidenceStatus.replace(/_/g, " ").toLowerCase()}
                      </Chip>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-xs text-slate-500">
            Reliability bars show mean predicted confidence; dots show observed rate (green above / red below the line). Observational only.
          </p>

          {/* AI shadow edge sub-table */}
          <div className="mt-5">
            <div className="mb-2 flex items-center justify-between">
              <Label>AI shadow edge — model vs best naive</Label>
              <Chip tone="neutral">observational</Chip>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-sm">
                <thead>
                  <tr className="text-xs uppercase tracking-wide text-slate-500">
                    <th className="py-2 pr-3 text-left font-medium">Role</th>
                    <th className="px-3 py-2 text-left font-medium">Model</th>
                    <th className="px-3 py-2 text-left font-medium">Horizon</th>
                    <th className="px-3 py-2 text-right font-medium">Accuracy</th>
                    <th className="px-3 py-2 text-right font-medium">Best naive</th>
                    <th className="px-3 py-2 text-right font-medium">Edge</th>
                    <th className="px-3 py-2 text-right font-medium">Fresh / reused</th>
                    <th className="pl-3 py-2 text-right font-medium">Eval cost</th>
                  </tr>
                </thead>
                <tbody>
                  {aiShadow.map((s, i) => (
                    <tr key={i} className="border-t" style={{ borderColor: BORDER }}>
                      <td className="py-2.5 pr-3 font-semibold text-slate-800">{s.role}</td>
                      <td className="px-3 py-2.5 text-slate-600">{s.provider}/{s.model}</td>
                      <td className="px-3 py-2.5 text-slate-600">{s.horizon}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-800">{s.accuracyPct.toFixed(1)}%</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">
                        {s.bestNaivePct.toFixed(1)}% <span className="text-xs text-slate-400">{s.bestNaiveStrategy}</span>
                      </td>
                      <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: toneColor(s.edgePp) }}>
                        +{s.edgePp.toFixed(1)}pp
                      </td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-xs text-slate-500">
                        <span style={{ color: POS }}>{s.freshAccuracyPct.toFixed(1)}%</span> / {s.reusedAccuracyPct.toFixed(1)}%
                      </td>
                      <td className="pl-3 py-2.5 text-right tabular-nums text-slate-500">{usd(s.evalCostUsd, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* decision trace / provenance (read-only) */}
          <ProvenanceTrace provenance={decisionProvenance} />
        </Tile>

        {/* 6. STRATEGY LAB — wide, with sparklines */}
        <Tile id="sg-strategy" className="md:col-span-4 xl:col-span-8">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Strategy Lab</TileTitle>
            <Chip tone="accent">
              champion {champions.active.lineage} {champions.active.version}
            </Chip>
          </div>
          <div className="space-y-2">
            {strategies.map((s, i) => {
              const hasDetail =
                s.walkForwardWindows.length > 0 || s.benchmark != null || s.diagnostics != null;
              const header = (
                <>
                  <Sparkline points={s.equityCurve as unknown as number[]} up={s.compoundReturnPct >= 0} />
                  <span className="min-w-0">
                    <span className="text-sm font-semibold text-slate-800">{s.name}</span>
                    <span className="block text-xs text-slate-500">
                      {s.symbol} · {s.kind.replace("_", " ")} · {s.status}
                      {s.challengerStatus ? ` · ${s.challengerStatus}` : ""}
                    </span>
                  </span>
                </>
              );
              const metrics = (
                <span className="hidden flex-wrap gap-x-3 text-xs tabular-nums text-slate-500 sm:flex">
                  <span style={{ color: toneColor(s.compoundReturnPct) }}>{pct(s.compoundReturnPct)}</span>
                  <span>win {s.winRatePct.toFixed(0)}%</span>
                  <span>PF {s.profitFactor.toFixed(2)}</span>
                  <span style={{ color: toneColor(s.expectancyR) }}>{s.expectancyR >= 0 ? "+" : ""}{s.expectancyR.toFixed(2)}R</span>
                  <span style={{ color: NEG }}>{s.maxDrawdownPct.toFixed(1)}%</span>
                  <span>{s.tradeCount}t</span>
                  <span style={{ color: toneColor(s.benchmarkDeltaPct) }}>bmk {pct(s.benchmarkDeltaPct)}</span>
                </span>
              );
              if (!hasDetail) {
                return (
                  <div key={i} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex min-w-0 items-center gap-3">{header}</span>
                      <span className="flex shrink-0 items-center gap-2">{metrics}</span>
                    </div>
                  </div>
                );
              }
              return (
                <Expandable key={i} title={header} right={metrics}>
                  <StrategyDetail s={s} />
                </Expandable>
              );
            })}
          </div>

          {/* A/B experiments */}
          <div className="mt-5">
            <div className="mb-2 flex items-center justify-between">
              <Label>A/B experiments</Label>
              <Chip tone="neutral">observation only</Chip>
            </div>
            <div className="space-y-3">
              {experiments.map((ex, i) => {
                const control = ex.variants.find((v) => v.key === "control") ?? ex.variants[0];
                const treatment = ex.variants.find((v) => v.key === "treatment") ?? ex.variants[1];
                const metricRows: { k: string; c: string; t: string; cv: number; tv: number }[] = [
                  { k: "Economic PnL", c: usd(control.economicPnlUsd, 1), t: usd(treatment.economicPnlUsd, 1), cv: control.economicPnlUsd, tv: treatment.economicPnlUsd },
                  { k: "Win rate", c: `${control.winRatePct.toFixed(1)}%`, t: `${treatment.winRatePct.toFixed(1)}%`, cv: control.winRatePct, tv: treatment.winRatePct },
                  { k: "Mean net", c: pct(control.meanNetReturnPct, 2), t: pct(treatment.meanNetReturnPct, 2), cv: control.meanNetReturnPct, tv: treatment.meanNetReturnPct },
                  { k: "Fees / slip", c: `${usd(control.feeUsd, 1)} / ${usd(control.slippageUsd, 1)}`, t: `${usd(treatment.feeUsd, 1)} / ${usd(treatment.slippageUsd, 1)}`, cv: -(control.feeUsd + control.slippageUsd), tv: -(treatment.feeUsd + treatment.slippageUsd) },
                  { k: "MFE / MAE", c: `${pct(control.mfePct, 2)} / ${pct(control.maePct, 2)}`, t: `${pct(treatment.mfePct, 2)} / ${pct(treatment.maePct, 2)}`, cv: 0, tv: 0 },
                  { k: "Assign / expo / out", c: `${control.assignments}/${control.exposures}/${control.outcomes}`, t: `${treatment.assignments}/${treatment.exposures}/${treatment.outcomes}`, cv: 0, tv: 0 },
                ];
                return (
                  <div key={i} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-800">{ex.name}</span>
                      <div className="flex items-center gap-2">
                        <Chip tone={ex.status === "RUNNING" ? "accent" : "neutral"}>{ex.status.toLowerCase()}</Chip>
                        <Chip tone={ex.readiness === "ready" ? "pos" : "neutral"}>{ex.readiness}</Chip>
                      </div>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">{ex.hypothesis}</p>
                    <p className="mt-0.5 text-xs text-slate-400">observation only · fp {ex.fingerprint}</p>
                    <table className="mt-2 w-full text-xs">
                      <thead>
                        <tr className="text-slate-500">
                          <th className="pb-1 text-left font-medium">Metric</th>
                          <th className="pb-1 text-right font-medium">Control ({control.params})</th>
                          <th className="pb-1 text-right font-medium">Treatment ({treatment.params})</th>
                        </tr>
                      </thead>
                      <tbody>
                        {metricRows.map((m) => {
                          const primary = m.k === "Economic PnL";
                          const winner = m.cv === m.tv ? null : m.tv > m.cv ? "t" : "c";
                          return (
                            <tr key={m.k} className={primary ? "font-semibold" : ""}>
                              <td className="py-0.5 text-slate-700">{m.k}</td>
                              <td className="py-0.5 text-right tabular-nums" style={{ color: primary && winner === "c" ? POS : "#64748b" }}>{m.c}</td>
                              <td className="py-0.5 text-right tabular-nums" style={{ color: primary ? (winner === "t" ? POS : "#64748b") : "#475569" }}>{m.t}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                );
              })}
            </div>
          </div>
        </Tile>

        {/* champion / shadow summary */}
        <Tile className="md:col-span-2 xl:col-span-4">
          <TileTitle>Champion &amp; shadows</TileTitle>
          <div className="mt-3 rounded-xl p-3" style={{ background: SURFACE_ALT }}>
            <Label>Active champion</Label>
            <p className="text-sm font-semibold text-slate-800">
              {champions.active.lineage} {champions.active.version}
            </p>
            <p className="text-xs text-slate-500">
              {champions.active.pendingActivation ? "pending activation" : "activated"} ·{" "}
              {champions.active.activatedAt.slice(0, 10)}
            </p>
          </div>
          <div className="mt-3 space-y-2">
            {champions.shadowRuns.map((r, i) => (
              <div key={i}>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-slate-700">{r.challenger}</span>
                  <Chip tone={r.decision === "rejected" ? "neg" : "neutral"}>{r.decision}</Chip>
                </div>
                <p className="text-xs tabular-nums text-slate-500">
                  champ {r.championQualityPct.toFixed(0)}% · chal{" "}
                  <span style={{ color: toneColor(r.challengerQualityPct - r.championQualityPct) }}>
                    {r.challengerQualityPct.toFixed(0)}%
                  </span>{" "}
                  · {r.actionableSignals} signals
                </p>
              </div>
            ))}
          </div>
        </Tile>

        {/* CHALLENGERS — shadow runs + promotion gates + champion history */}
        <Tile id="sg-challengers" className="md:col-span-6 xl:col-span-12">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Challengers</TileTitle>
            <Chip tone="neutral">observational</Chip>
          </div>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="space-y-2">
              {challengers.map((c, i) => (
                <ChallengerRow key={i} c={c} />
              ))}
            </div>

            {/* champion activation / rollback history */}
            <div className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
              <Label>Champion history</Label>
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-slate-500">
                      <th className="pb-1 text-left font-medium">Version</th>
                      <th className="pb-1 text-left font-medium">Event</th>
                      <th className="pb-1 text-left font-medium">At</th>
                      <th className="pb-1 text-left font-medium">Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {championHistory.map((h, i) => (
                      <tr key={i}>
                        <td className="py-0.5 font-medium text-slate-700 tabular-nums">{h.version}</td>
                        <td className="py-0.5">
                          <span style={{ color: h.event === "rollback" ? NEG : POS }}>{h.event}</span>
                        </td>
                        <td className="py-0.5 text-slate-500 tabular-nums">{h.activatedAt.slice(0, 10)}</td>
                        <td className="py-0.5 text-slate-500">{h.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </Tile>

        {/* 7. LEARNING — features */}
        <Tile id="sg-learning" className="md:col-span-3 xl:col-span-6 2xl:col-span-3">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Learning — feature findings</TileTitle>
            <Chip tone={learning.evidence.status === "EVIDENCE_SUPPORTED" ? "pos" : "neutral"}>
              {learning.evidence.status.replace(/_/g, " ").toLowerCase()}
            </Chip>
          </div>
          <p className="mb-3 text-xs text-slate-500 tabular-nums">
            {learning.evidence.supportedFeatureCount} supported · {learning.evidence.sameSymbolReplications} same-symbol ·{" "}
            {learning.evidence.crossSymbolConfirmations} cross-symbol
          </p>
          <div className="space-y-2">
            {learning.features.map((f, i) => (
              <div key={i} className="rounded-xl p-3" style={{ background: SURFACE_ALT }}>
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium text-slate-800">{f.feature}</span>
                  <Chip tone={f.status === "signal" ? "pos" : "neutral"}>{f.status.replace("_", " ")}</Chip>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums text-slate-500">
                  <span style={{ color: toneColor(f.effectSize) }}>
                    effect {f.effectSize >= 0 ? "+" : ""}{f.effectSize.toFixed(2)}
                  </span>
                  <span>{f.consistencyPct}% consistent</span>
                  <span>coverage {f.coveragePct}%</span>
                  <span>n={f.samples}</span>
                </div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  <Chip tone={f.sameSymbolReplicated ? "pos" : "neutral"}>
                    {tf(f.sameSymbolReplicated)} same-symbol
                  </Chip>
                  <Chip tone={f.crossSymbolConfirmed ? "pos" : "neutral"}>
                    {tf(f.crossSymbolConfirmed)} cross-symbol
                  </Chip>
                </div>
                <div className="mt-1.5">
                  <Bar value={f.consistencyPct} tone={f.status === "signal" ? ACCENT : "#94a3b8"} />
                </div>
              </div>
            ))}
          </div>

          {/* per-regime performance mini-table */}
          <div className="mt-5">
            <Label>Performance by regime</Label>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-slate-500">
                    <th className="pb-1 text-left font-medium">Regime · vol</th>
                    <th className="pb-1 text-right font-medium">Win</th>
                    <th className="pb-1 text-right font-medium">Mean</th>
                    <th className="pb-1 text-right font-medium">MFE / MAE</th>
                    <th className="pb-1 text-right font-medium">n</th>
                  </tr>
                </thead>
                <tbody>
                  {learning.regimePerformance.map((r, i) => (
                    <tr key={i}>
                      <td className="py-0.5 text-slate-700">{r.regime.replace("_", " ")} · {r.volatility}</td>
                      <td className="py-0.5 text-right tabular-nums text-slate-600">{r.winRatePct.toFixed(1)}%</td>
                      <td className="py-0.5 text-right tabular-nums" style={{ color: toneColor(r.meanReturnPct) }}>{pct(r.meanReturnPct, 2)}</td>
                      <td className="py-0.5 text-right tabular-nums">
                        <span style={{ color: POS }}>{pct(r.mfePct, 2)}</span>
                        <span className="text-slate-400"> / </span>
                        <span style={{ color: NEG }}>{pct(r.maePct, 2)}</span>
                      </td>
                      <td className="py-0.5 text-right tabular-nums text-slate-500">{r.samples}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* where it loses — failure modes */}
          <div className="mt-4 rounded-xl p-3" style={{ background: "#f6e8e8" }}>
            <Label>Where it loses</Label>
            <div className="mt-1.5 space-y-1">
              {learning.failureModes.map((fm, i) => (
                <div key={i} className="flex items-center justify-between text-xs tabular-nums">
                  <span className="text-slate-700">{fm.regime.replace("_", " ")} · {fm.volatility}</span>
                  <span style={{ color: NEG }}>
                    {pct(fm.meanReturnPct, 2)} · {fm.wins}W / {fm.losses}L
                  </span>
                </div>
              ))}
            </div>
          </div>
        </Tile>

        {/* cost-drag attribution + sources */}
        <Tile className="md:col-span-3 xl:col-span-6 2xl:col-span-3">
          <TileTitle>Cost-drag attribution</TileTitle>
          <div className="mt-3 flex items-stretch gap-1">
            {dragSteps.map((step, i) => {
              const isAnchor = i === 0 || i === dragSteps.length - 1;
              return (
                <div key={step.k} className="flex flex-1 flex-col items-center">
                  <div
                    className="flex h-16 w-full items-end justify-center rounded-lg p-1"
                    style={{ background: isAnchor ? "#e2f1ea" : SURFACE_ALT }}
                  >
                    <span
                      className="text-sm font-semibold tabular-nums"
                      style={{ color: step.v >= 0 ? (isAnchor ? ACCENT : POS) : NEG }}
                    >
                      {step.v >= 0 ? "+" : ""}{step.v.toFixed(2)}%
                    </span>
                  </div>
                  <span className="mt-1 text-center text-xs text-slate-500">{step.k}</span>
                </div>
              );
            })}
          </div>
          <p className="mt-2 text-xs text-slate-500">
            Market reference {cd.marketReferenceReturnPct.toFixed(2)}% net of slippage, fees and AI cost leaves an
            economic return of{" "}
            <span className="font-semibold" style={{ color: ACCENT }}>
              {cd.economicReturnPct.toFixed(2)}%
            </span>
            .
          </p>

          {/* return attribution: raw vs net vs benchmark vs excess */}
          <div className="mt-4">
            <div className="mb-2 flex items-center justify-between">
              <Label>Return attribution</Label>
              <span className="text-xs tabular-nums text-slate-500">coverage {learning.attribution.coveragePct}%</span>
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                { k: "Raw", v: learning.attribution.rawReturnPct },
                { k: "Net", v: learning.attribution.netReturnPct },
                { k: "Benchmark", v: learning.attribution.benchmarkReturnPct },
                { k: "Excess", v: learning.attribution.excessReturnPct },
              ].map((a) => (
                <div key={a.k} className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                  <Label>{a.k}</Label>
                  <p className="text-sm font-semibold tabular-nums" style={{ color: a.k === "Excess" || a.k === "Net" ? toneColor(a.v) : "#334155" }}>
                    {pct(a.v, 2)}
                  </p>
                </div>
              ))}
            </div>
            <p className="mt-2 text-xs text-slate-500 tabular-nums">
              positive-excess rate{" "}
              <span className="font-semibold" style={{ color: toneColor(learning.attribution.positiveExcessRatePct - 50) }}>
                {learning.attribution.positiveExcessRatePct.toFixed(1)}%
              </span>
            </p>
          </div>

          <div className="mt-4">
            <Label>Research sources</Label>
            <div className="mt-2 space-y-2">
              {learning.sources.map((s, i) => (
                <div key={i}>
                  <div className="flex items-center justify-between">
                    <span className="text-sm text-slate-700">{s.title}</span>
                    <span className="text-xs text-slate-500">{s.type}</span>
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    <Bar value={s.progress} tone={s.status === "completed" ? POS : ACCENT} />
                    <span className="w-10 shrink-0 text-right text-xs tabular-nums text-slate-500">{s.progress}%</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </Tile>

        {/* RESEARCH-LEARNING INGESTION — jobs, pipeline stages, candidates */}
        <Tile id="sg-ingestion" className="md:col-span-3 xl:col-span-6 2xl:col-span-3">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Research ingestion</TileTitle>
            <Chip tone="neutral">{learning.ingestion.jobs.length} jobs</Chip>
          </div>
          <AddSource />
          <div className="space-y-2">
            {learning.ingestion.jobs.map((job, i) => (
              <IngestionJob key={i} job={job} />
            ))}
          </div>
        </Tile>

        {/* CAPABILITY CENTER — counts summary + collapsible notice list */}
        <Tile id="sg-capability" className="md:col-span-3 xl:col-span-6 2xl:col-span-3">
          <div className="mb-3 flex items-center justify-between">
            <TileTitle>Capability center</TileTitle>
            <Chip tone={system.capabilities.internalError > 0 ? "neg" : "pos"}>
              {system.capabilities.done} done
            </Chip>
          </div>
          <div className="grid grid-cols-3 gap-2 sm:grid-cols-5">
            {[
              { k: "Decision", v: system.capabilities.needsDecision, tone: "#334155" },
              { k: "Definition", v: system.capabilities.needsDefinition, tone: "#334155" },
              { k: "Working", v: system.capabilities.working, tone: ACCENT },
              { k: "Error", v: system.capabilities.internalError, tone: NEG },
              { k: "Done", v: system.capabilities.done, tone: POS },
            ].map((c) => (
              <div key={c.k} className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
                <Label>{c.k}</Label>
                <p className="text-sm font-semibold tabular-nums" style={{ color: c.tone }}>{c.v}</p>
              </div>
            ))}
          </div>
          <div className="mt-3">
            <Expandable
              title={<Label>Notices ({capabilityNotices.length})</Label>}
              right={<Chip tone="neutral">collapsed</Chip>}
            >
              <div className="space-y-2">
                {capabilityNotices.map((n, i) => (
                  <CapabilityNotice key={i} n={n} />
                ))}
              </div>
            </Expandable>
          </div>
        </Tile>

        {/* 8. SYSTEM — utilization */}
        <Tile id="sg-system" className="md:col-span-2 xl:col-span-4">
          <TileTitle>Utilization</TileTitle>
          <div className="mt-3 space-y-3">
            {[
              { k: "Risk", v: system.riskUtilPct },
              { k: "Exposure", v: system.exposureUtilPct },
              { k: "Daily loss", v: system.dailyLossUtilPct },
            ].map((u) => (
              <div key={u.k}>
                <div className="mb-1 flex items-center justify-between">
                  <span className="text-sm text-slate-600">{u.k}</span>
                  <span className="text-sm font-semibold tabular-nums text-slate-800">{u.v.toFixed(1)}%</span>
                </div>
                <Bar value={u.v} tone={u.v > 70 ? NEG : u.v > 40 ? "#d59f00" : ACCENT} />
              </div>
            ))}
          </div>
          {/* absolute headroom */}
          <div className="mt-4 grid grid-cols-2 gap-2">
            <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
              <Label>Daily-loss headroom</Label>
              <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>{usd(system.dailyLossHeadroomUsd)}</p>
            </div>
            <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
              <Label>Exposure headroom</Label>
              <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>{usd(system.exposureHeadroomUsd)}</p>
            </div>
          </div>
          <p className="mt-2 text-xs text-slate-500 tabular-nums">
            projected exposure {system.projectedExposurePct.toFixed(1)}% of limit
          </p>

          <div className="mt-4 flex flex-wrap gap-2">
            <Chip tone={system.killSwitches.liveExecution ? "neg" : "pos"}>
              live exec {system.killSwitches.liveExecution ? "on" : "off"}
            </Chip>
            <Chip tone="accent">
              paper champ {system.killSwitches.paperChampionExecution ? "on" : "off"}
            </Chip>
            <Chip tone={system.quotesFresh ? "pos" : "neg"}>
              quotes {system.quotesFresh ? "fresh" : "stale"}
            </Chip>
            <Chip tone="neutral">path {system.executionPath.replace("_", " ")}</Chip>
          </div>

          {/* reject-reason tally */}
          <div className="mt-4">
            <Label>Reject reasons</Label>
            <div className="mt-2 space-y-1">
              {system.rejectReasons.map((r) => (
                <div key={r.code} className="flex items-center justify-between text-xs tabular-nums">
                  <span className="text-slate-600">{r.code.replace(/_/g, " ")}</span>
                  <Chip tone={r.code === "stale_quote" ? "neutral" : "neg"}>{r.count}</Chip>
                </div>
              ))}
            </div>
          </div>

          {/* per-agent lifecycle roster — expandable detail */}
          <div className="mt-4">
            <Label>Agent lifecycle roster</Label>
            <div className="mt-2 space-y-2">
              {system.agentsRoster.map((a) => (
                <AgentLifecycleRow key={a.agent} a={a} />
              ))}
            </div>
          </div>
        </Tile>

        {/* workers */}
        <Tile className="md:col-span-2 xl:col-span-2">
          <TileTitle>Workers</TileTitle>
          <div className="mt-3 space-y-2">
            {system.workers.map((w) => {
              const tone =
                w.status === "ok" ? "pos" : w.status === "disabled" ? "neg" : "neutral";
              return (
                <div key={w.name} className="flex items-center justify-between">
                  <span className="text-sm text-slate-700">{w.name}</span>
                  <Chip tone={tone as "pos" | "neg" | "neutral"}>{w.status}</Chip>
                </div>
              );
            })}
          </div>
          <div className="mt-4 grid grid-cols-2 gap-2">
            <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
              <Label>Needs decision</Label>
              <p className="text-sm font-semibold tabular-nums text-slate-800">{system.capabilities.needsDecision}</p>
            </div>
            <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
              <Label>Needs def.</Label>
              <p className="text-sm font-semibold tabular-nums text-slate-800">{system.capabilities.needsDefinition}</p>
            </div>
            <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
              <Label>Working</Label>
              <p className="text-sm font-semibold tabular-nums text-slate-800">{system.capabilities.working}</p>
            </div>
            <div className="rounded-lg p-2" style={{ background: SURFACE_ALT }}>
              <Label>Done</Label>
              <p className="text-sm font-semibold tabular-nums" style={{ color: POS }}>{system.capabilities.done}</p>
            </div>
          </div>
        </Tile>

        {/* AI BUDGET — day + hourly spend vs warn/stop, soft/hard status */}
        <Tile id="sg-ai-ops" className="md:col-span-2 xl:col-span-2">
          <TileTitle>AI budgets</TileTitle>
          <div className="mt-3 space-y-3">
            {system.budgets.map((b) => {
              const dayUtil = (b.daySpendUsd / b.dayStopUsd) * 100;
              const hourUtil = (b.hourSpendUsd / b.hourStopUsd) * 100;
              const hardHour = b.hourSpendUsd >= b.hourStopUsd;
              const softHour = !hardHour && b.hourSpendUsd >= b.hourWarnUsd;
              const softDay = b.daySpendUsd >= b.dayWarnUsd;
              const statusTone =
                b.status === "ok" ? "pos" : b.status === "soft" ? "neutral" : "neg";
              return (
                <div key={b.provider} className="rounded-lg p-2.5" style={{ background: SURFACE_ALT }}>
                  <div className="mb-1 flex items-center justify-between">
                    <span className="text-sm font-medium text-slate-700">{b.provider}</span>
                    <Chip tone={statusTone as "pos" | "neg" | "neutral"}>{b.status}</Chip>
                  </div>
                  {/* day */}
                  <div className="mb-1 flex items-center justify-between text-xs tabular-nums text-slate-500">
                    <span>day</span>
                    <span style={{ color: softDay ? AMBER : "#64748b" }}>
                      {usd(b.daySpendUsd, 2)} · warn {usd(b.dayWarnUsd, 1)} · stop {usd(b.dayStopUsd, 1)}
                    </span>
                  </div>
                  <Bar value={dayUtil} tone={dayUtil > 80 ? NEG : softDay ? AMBER : ACCENT} />
                  {/* hour */}
                  <div className="mb-1 mt-2 flex items-center justify-between text-xs tabular-nums text-slate-500">
                    <span>hour</span>
                    <span style={{ color: hardHour ? NEG : softHour ? AMBER : "#64748b" }}>
                      {usd(b.hourSpendUsd, 2)} · warn {usd(b.hourWarnUsd, 2)} · stop {usd(b.hourStopUsd, 2)}
                    </span>
                  </div>
                  <Bar value={hourUtil} tone={hardHour ? NEG : softHour ? AMBER : ACCENT} />
                </div>
              );
            })}
          </div>
        </Tile>

        {/* LIVE AI ROSTER — role / provider·model / status / cost */}
        <Tile className="md:col-span-2 xl:col-span-2">
          <TileTitle>AI agents</TileTitle>
          <div className="mt-3 space-y-2">
            {system.aiAgents.map((a, i) => {
              const tone =
                a.status === "fresh" ? "pos" : a.status === "cached" ? "neutral" : "neg";
              return (
                <div key={i} className="flex items-center justify-between gap-2">
                  <span className="min-w-0">
                    <span className="text-sm font-medium text-slate-700">{a.role}</span>
                    <span className="block text-xs text-slate-500">{a.provider}/{a.model}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-2">
                    <span className="text-xs tabular-nums text-slate-500">{usd(a.costUsd, 3)}</span>
                    <Chip tone={tone as "pos" | "neg" | "neutral"}>{a.status}</Chip>
                  </span>
                </div>
              );
            })}
          </div>
        </Tile>

        {/* DATA FRESHNESS — source health + age */}
        <Tile className="md:col-span-2 xl:col-span-2">
          <TileTitle>Data freshness</TileTitle>
          <div className="mt-3 space-y-2">
            {system.dataSources.map((d, i) => {
              const tone =
                d.status === "healthy" ? "pos" : d.status === "stale" ? "neg" : "neutral";
              const age =
                d.ageSeconds >= 3600
                  ? `${(d.ageSeconds / 3600).toFixed(1)}h`
                  : d.ageSeconds >= 60
                  ? `${Math.round(d.ageSeconds / 60)}m`
                  : `${d.ageSeconds}s`;
              return (
                <div key={i} className="flex items-center justify-between gap-2">
                  <span className="text-sm text-slate-700">{d.name.replace(/_/g, " ")}</span>
                  <span className="flex shrink-0 items-center gap-2">
                    <span
                      className="text-xs tabular-nums"
                      style={{ color: d.status === "stale" ? NEG : d.status === "delayed" ? AMBER : "#64748b" }}
                    >
                      {age}
                    </span>
                    <Chip tone={tone as "pos" | "neg" | "neutral"}>{d.status}</Chip>
                  </span>
                </div>
              );
            })}
          </div>
        </Tile>
        </div>
      </div>
    </div>
  );
}
