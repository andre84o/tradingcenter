"use client";

import { useT } from "@/app/i18n/useT";
import type { GenomeCapabilityStatus } from "./paper-monitoring-section";

type AgentColor = "emerald" | "sky" | "cyan" | "amber" | "violet";

type SystemAgent = {
  code: string;
  name: string;
  role: string;
  description: string;
  sources: string[];
  color: AgentColor;
  feeds: string[];
};

type PipelineStage = {
  stage: string;
  nodes: SystemAgent[];
};

type Archetype = {
  id: string;
  name: string;
  style: string;
  description: string;
  weights: { quant: number; news: number; macro: number; chief: number };
  timeframes: string;
  color: AgentColor;
};

const PIPELINE: PipelineStage[] = [
  {
    stage: "Sources",
    nodes: [
      {
        code: "MD",
        name: "Market Data",
        role: "Kraken ingestion",
        description: "Real-time prices, order book depth and multi-timeframe OHLCV candles via Kraken WebSocket.",
        sources: ["Kraken API", "WebSocket", "Python"],
        color: "emerald",
        feeds: ["Quant Engine", "Macro Agent"],
      },
      {
        code: "ME",
        name: "Market Events",
        role: "Macro feeds",
        description: "Scheduled event feeds from Federal Reserve, SEC, BLS, Alpha Vantage and GDELT.",
        sources: ["Federal Reserve", "SEC", "Alpha Vantage", "GDELT"],
        color: "emerald",
        feeds: ["Macro Agent"],
      },
      {
        code: "RS",
        name: "Research",
        role: "Video pipeline",
        description: "Downloads YouTube content, transcribes audio, extracts chart frames and builds validated hypotheses.",
        sources: ["Whisper-1", "FFmpeg", "YouTube"],
        color: "cyan",
        feeds: ["Strategy Registry"],
      },
    ],
  },
  {
    stage: "Intelligence",
    nodes: [
      {
        code: "QE",
        name: "Quant Engine",
        role: "Technical analysis",
        description: "Deterministic RSI, MACD, score and directional bias across 1m, 5m, 15m and 60m timeframes.",
        sources: ["DeepSeek Flash", "Python TA"],
        color: "sky",
        feeds: ["Colony"],
      },
      {
        code: "MA",
        name: "Macro Agent",
        role: "Macro & cross-asset analysis",
        description: "Claude Sonnet 5 macro specialist. Maintains the cached macro regime and cross-asset interpretation as a separate agent role.",
        sources: ["Claude Sonnet 5", "Market Events", "DeepSeek Quant"],
        color: "violet",
        feeds: ["Critic Agent", "Colony"],
      },
      {
        code: "CR",
        name: "Critic Agent",
        role: "Adversarial risk review",
        description: "Separate Claude Sonnet 5 critic. Runs on Quant/Macro disagreement, challenges evidence and may only reduce risk through structured warnings.",
        sources: ["Claude Sonnet 5", "DeepSeek Quant", "Macro Agent"],
        color: "amber",
        feeds: ["Colony"],
      },
      {
        code: "SR",
        name: "Strategy Registry",
        role: "Genome catalog",
        description: "Maps validated research hypotheses to executable trading genomes with walk-forward confirmation.",
        sources: ["Python", "Walk-forward"],
        color: "cyan",
        feeds: ["Colony"],
      },
    ],
  },
  {
    stage: "Execution",
    nodes: [
      {
        code: "CO",
        name: "Colony",
        role: "Autonomous trading",
        description: "Paper trading with risk evaluation, protective exits and SHA256-seeded genome mutation and reproduction.",
        sources: ["Python", "Supabase", "SHA-256"],
        color: "amber",
        feeds: ["Learning Engine"],
      },
    ],
  },
  {
    stage: "Feedback",
    nodes: [
      {
        code: "LE",
        name: "Learning Engine",
        role: "Outcome labeling",
        description: "Reconstructs trade episodes and computes barrier-based forward-outcome labels from 15m to 1440m.",
        sources: ["Python", "Postgres", "Barrier labels"],
        color: "violet",
        feeds: ["Colony"],
      },
    ],
  },
];

const ARCHETYPES: Archetype[] = [
  {
    id: "momentum-day",
    name: "Momentum Day",
    style: "Day",
    description: "Aggressive intraday momentum on 1m signals. High quant weight, fast entries.",
    weights: { quant: 1.5, news: 0.5, macro: 0.3, chief: 0.9 },
    timeframes: "1m · 5m",
    color: "emerald",
  },
  {
    id: "balanced-day",
    name: "Balanced Day",
    style: "Day",
    description: "Balanced signal mix across 1–60m. Equal news and macro sensitivity.",
    weights: { quant: 1.0, news: 0.9, macro: 0.7, chief: 1.1 },
    timeframes: "1m · 60m",
    color: "sky",
  },
  {
    id: "news-reactive-day",
    name: "News Reactive",
    style: "Day",
    description: "News-driven intraday. Reacts fast to sentiment shifts on short timeframes.",
    weights: { quant: 0.7, news: 1.6, macro: 0.6, chief: 0.8 },
    timeframes: "1m · 15m",
    color: "cyan",
  },
  {
    id: "conservative-day",
    name: "Conservative Day",
    style: "Day",
    description: "Cautious execution with high chief-trader confirmation and longer signal lookback.",
    weights: { quant: 1.0, news: 0.5, macro: 0.5, chief: 1.4 },
    timeframes: "15m · 60m",
    color: "amber",
  },
  {
    id: "macro-swing",
    name: "Macro Swing",
    style: "Swing",
    description: "Multi-day macro-driven swings. Filters noise and trades structural market moves.",
    weights: { quant: 0.6, news: 0.8, macro: 1.7, chief: 0.9 },
    timeframes: "60m · 1440m",
    color: "violet",
  },
];

const MAX_WEIGHT = 1.7;

const colorMap: Record<AgentColor, { badge: string; source: string; bar: string; text: string }> = {
  emerald: {
    badge: "border-emerald-300/30 bg-emerald-400/15 text-emerald-100",
    source: "bg-emerald-400/15 text-emerald-100 border border-emerald-300/30",
    bar: "bg-emerald-400",
    text: "text-emerald-200",
  },
  sky: {
    badge: "border-sky-300/30 bg-sky-400/15 text-sky-100",
    source: "bg-sky-400/15 text-sky-100 border border-sky-300/30",
    bar: "bg-sky-400",
    text: "text-sky-200",
  },
  cyan: {
    badge: "border-cyan-300/30 bg-cyan-400/15 text-cyan-100",
    source: "bg-cyan-400/15 text-cyan-100 border border-cyan-300/30",
    bar: "bg-cyan-400",
    text: "text-cyan-200",
  },
  amber: {
    badge: "border-amber-300/30 bg-amber-400/15 text-amber-100",
    source: "bg-amber-400/15 text-amber-100 border border-amber-300/30",
    bar: "bg-amber-400",
    text: "text-amber-200",
  },
  violet: {
    badge: "border-violet-300/30 bg-violet-400/15 text-violet-100",
    source: "bg-violet-400/15 text-violet-100 border border-violet-300/30",
    bar: "bg-violet-400",
    text: "text-violet-200",
  },
};

function AgentCard({ node, index }: { node: SystemAgent; index: number }) {
  const t = useT();
  const c = colorMap[node.color];
  const role = t.agentsSection.nodeRoles[index] ?? node.role;
  const description = t.agentsSection.nodeDescriptions[index] ?? node.description;
  return (
    <article className="glass-card no-lift flex h-[340px] w-56 flex-col gap-3 p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className={`module-code ${c.text}`}>{node.code}</span>
          <div>
            <p className="text-sm font-semibold leading-tight text-white">{node.name}</p>
            <p className="text-xs text-slate-200">{role}</p>
          </div>
        </div>
      </div>

      <p className="flex-1 text-xs leading-relaxed text-white/90">{description}</p>

      <div className="flex flex-wrap gap-1.5">
        {node.sources.map((s) => (
          <span key={s} className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${c.source}`}>
            {s}
          </span>
        ))}
      </div>

      {node.feeds.length > 0 && (
        <div className="flex items-center gap-1.5 border-t border-white/[0.08] pt-2.5">
          <span className="text-[11px] uppercase tracking-[0.1em] text-slate-300">{t.agentsSection.feedsLabel}</span>
          <svg width="10" height="8" viewBox="0 0 10 8" fill="none" className="shrink-0 text-slate-300" aria-hidden="true">
            <path d="M1 4h8M6 1l3 3-3 3" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <div className="flex flex-wrap gap-1">
            {node.feeds.map((f) => (
              <span key={f} className="text-[11px] font-semibold text-white">{f}</span>
            ))}
          </div>
        </div>
      )}
    </article>
  );
}

function WeightBar({ label, value, color }: { label: string; value: number; color: AgentColor }) {
  const pct = Math.round((value / MAX_WEIGHT) * 100);
  const c = colorMap[color];
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <span className="text-[11px] uppercase tracking-[0.1em] text-slate-200">{label}</span>
        <span className="text-[11px] font-semibold text-white">{value.toFixed(1)}×</span>
      </div>
      <div className="h-1 w-full overflow-hidden rounded-full bg-white/[0.08]">
        <div
          className={`h-full rounded-full ${c.bar} opacity-80`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

function capabilityStatusLabel(
  status: GenomeCapabilityStatus["status"],
) {
  if (status === "READY") return "READY";
  if (status === "CURRENTLY_UNREACHABLE") {
    return "CURRENTLY UNREACHABLE";
  }
  return "INCOMPATIBLE WITH RUNTIME";
}

function capabilityDotClass(
  status: GenomeCapabilityStatus["status"],
) {
  if (status === "READY") {
    return "bg-emerald-400 shadow-[0_0_7px_2px_rgba(52,211,153,0.45)]";
  }
  if (status === "CURRENTLY_UNREACHABLE") {
    return "bg-amber-400 shadow-[0_0_7px_2px_rgba(251,191,36,0.4)]";
  }
  return "bg-rose-500 shadow-[0_0_7px_2px_rgba(244,63,94,0.45)]";
}

function scoreText(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(3)
    : "—";
}

function CapabilityStatusLight({
  capability,
}: {
  capability: GenomeCapabilityStatus | undefined;
}) {
  if (!capability) return null;

  const label = capabilityStatusLabel(capability.status);
  const maxScore =
    capability.status === "CURRENTLY_UNREACHABLE"
      ? capability.current_state_max_score
      : capability.max_reachable_buy_score;

  return (
    <span
      className="group relative inline-flex shrink-0 cursor-default items-center"
      tabIndex={0}
      aria-label={label + ". " + capability.reason}
    >
      <span
        className={
          "h-2.5 w-2.5 rounded-full " +
          capabilityDotClass(capability.status)
        }
        aria-hidden="true"
      />
      <span className="pointer-events-none absolute right-0 top-full z-50 mt-2 hidden w-64 rounded-xl border border-white/10 bg-slate-950/95 px-3 py-2.5 text-left shadow-2xl backdrop-blur-xl group-hover:block group-focus:block">
        <span className="block text-[10px] font-semibold uppercase tracking-[0.12em] text-white">
          {label}
        </span>
        <span className="mt-1 block text-[11px] leading-relaxed text-slate-300">
          {capability.reason}
        </span>
        <span className="mt-2 block border-t border-white/[0.08] pt-2 text-[10px] text-slate-400">
          Max BUY {scoreText(maxScore)} · Threshold{" "}
          {scoreText(capability.entry_threshold)}
        </span>
      </span>
    </span>
  );
}

function ArchetypeCard({
  a,
  index,
  capability,
}: {
  a: Archetype;
  index: number;
  capability: GenomeCapabilityStatus | undefined;
}) {
  const t = useT();
  const c = colorMap[a.color];
  const style = t.agentsSection.archetypeStyles[index] ?? a.style;
  const description = t.agentsSection.archetypeDescriptions[index] ?? a.description;
  return (
    <article className="glass-card no-lift flex flex-col gap-4 p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-semibold text-white">{a.name}</p>
        <div className="flex shrink-0 items-center gap-2">
          <CapabilityStatusLight capability={capability} />
          <span className={`status-pill ${c.badge}`}>{style}</span>
          <span className="status-pill border-white/10 bg-white/[0.04] text-slate-200">
            {a.timeframes}
          </span>
        </div>
      </div>

      <p className="text-xs leading-relaxed text-white/90">{description}</p>

      <div className="space-y-2 border-t border-white/[0.06] pt-3">
        <WeightBar label={t.agentsSection.quantLabel} value={a.weights.quant} color={a.color} />
        <WeightBar label={t.agentsSection.newsLabel} value={a.weights.news} color={a.color} />
        <WeightBar label={t.agentsSection.macroLabel} value={a.weights.macro} color={a.color} />
        <WeightBar label={t.agentsSection.chiefLabel} value={a.weights.chief} color={a.color} />
      </div>
    </article>
  );
}

export function AgentsSection({
  capabilityStatuses = [],
}: {
  capabilityStatuses?: GenomeCapabilityStatus[];
}) {
  const t = useT();
  const capabilityByLineage = new Map(
    capabilityStatuses.map((item) => [item.lineage, item]),
  );
  return (
    <div>
      {/* System pipeline */}
      <section className="pt-4">
        <div className="mb-8 px-1">
          <p className="eyebrow">{t.agentsSection.dataFlowEyebrow}</p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">{t.agentsSection.systemAgentsTitle}</h2>
          <p className="mt-1.5 text-sm text-slate-300">
            {t.agentsSection.systemAgentsDescription}
          </p>
        </div>

        <div className="mx-auto flex flex-wrap justify-center gap-4 [max-width:74rem]">
          {PIPELINE.flatMap((stage) => stage.nodes).map((node, idx) => (
            <AgentCard key={node.code} node={node} index={idx} />
          ))}
        </div>
      </section>

      {/* Trading archetypes */}
      <section className="mt-10">
        <div className="mb-5 px-1">
          <p className="eyebrow">{t.agentsSection.genomesEyebrow}</p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">{t.agentsSection.archetypesTitle}</h2>
          <p className="mt-1.5 text-sm text-slate-400">
            {t.agentsSection.archetypesDescription}
          </p>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5 2xl:grid-cols-6 3xl:grid-cols-8">
          {ARCHETYPES.map((a, idx) => (
            <ArchetypeCard
              key={a.id}
              a={a}
              index={idx}
              capability={capabilityByLineage.get(a.id)}
            />
          ))}
        </div>
      </section>
    </div>
  );
}
