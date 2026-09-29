"use client";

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
        feeds: ["Quant Engine", "News Intel"],
      },
      {
        code: "ME",
        name: "Market Events",
        role: "Macro feeds",
        description: "Scheduled event feeds from Federal Reserve, SEC, BLS, Alpha Vantage and GDELT.",
        sources: ["Federal Reserve", "SEC", "Alpha Vantage", "GDELT"],
        color: "emerald",
        feeds: ["News Intel"],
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
        code: "NI",
        name: "News Intelligence",
        role: "Multi-AI synthesis",
        description: "Four-layer AI pipeline — Gemini news, Kimi macro context, Claude critic and GPT chief decision.",
        sources: ["Gemini 3.8-flash", "Kimi K3", "Claude Sonnet", "GPT 5.6-terra"],
        color: "violet",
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
        feeds: [],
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
    weights: { quant: 1.5, news: 0.6, macro: 0.4, chief: 0.8 },
    timeframes: "1m · 5m",
    color: "emerald",
  },
  {
    id: "balanced-day",
    name: "Balanced Day",
    style: "Day",
    description: "Balanced signal mix across 1–60m. Equal news and macro sensitivity.",
    weights: { quant: 1.0, news: 0.9, macro: 0.7, chief: 0.9 },
    timeframes: "1m · 60m",
    color: "sky",
  },
  {
    id: "news-reactive",
    name: "News Reactive",
    style: "Day",
    description: "News-driven intraday. Reacts fast to sentiment shifts on short timeframes.",
    weights: { quant: 0.7, news: 1.6, macro: 0.5, chief: 0.8 },
    timeframes: "1m · 15m",
    color: "cyan",
  },
  {
    id: "conservative-day",
    name: "Conservative Day",
    style: "Day",
    description: "Cautious execution with high chief-trader confirmation and longer signal lookback.",
    weights: { quant: 0.9, news: 0.7, macro: 0.6, chief: 1.4 },
    timeframes: "15m · 60m",
    color: "amber",
  },
  {
    id: "macro-swing",
    name: "Macro Swing",
    style: "Swing",
    description: "Multi-day macro-driven swings. Filters noise and trades structural market moves.",
    weights: { quant: 0.5, news: 0.6, macro: 1.7, chief: 1.0 },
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

function AgentCard({ node }: { node: SystemAgent }) {
  const c = colorMap[node.color];
  return (
    <article className="no-lift flex h-[290px] w-56 shrink-0 flex-col gap-3 rounded-[1.35rem] border border-white/[0.14] bg-[rgba(8,20,52,0.72)] p-4 shadow-[0_2px_6px_rgba(0,0,0,0.5),0_12px_32px_rgba(0,0,0,0.36),inset_1px_1px_0_rgba(255,255,255,0.08)]">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className={`module-code ${c.text}`}>{node.code}</span>
          <div>
            <p className="text-sm font-semibold leading-tight text-white">{node.name}</p>
            <p className="text-xs text-slate-200">{node.role}</p>
          </div>
        </div>
      </div>

      <p className="flex-1 text-xs leading-relaxed text-white/90">{node.description}</p>

      <div className="flex flex-wrap gap-1.5">
        {node.sources.map((s) => (
          <span key={s} className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${c.source}`}>
            {s}
          </span>
        ))}
      </div>

      {node.feeds.length > 0 && (
        <div className="flex items-center gap-1.5 border-t border-white/[0.08] pt-2.5">
          <span className="text-[11px] uppercase tracking-[0.1em] text-slate-300">Feeds</span>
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

function ArchetypeCard({ a }: { a: Archetype }) {
  const c = colorMap[a.color];
  return (
    <article className="glass-card flex flex-col gap-4 p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-semibold text-white">{a.name}</p>
        <div className="flex shrink-0 gap-1.5">
          <span className={`status-pill ${c.badge}`}>{a.style}</span>
          <span className="status-pill border-white/10 bg-white/[0.04] text-slate-200">
            {a.timeframes}
          </span>
        </div>
      </div>

      <p className="text-xs leading-relaxed text-white/90">{a.description}</p>

      <div className="space-y-2 border-t border-white/[0.06] pt-3">
        <WeightBar label="Quant" value={a.weights.quant} color={a.color} />
        <WeightBar label="News" value={a.weights.news} color={a.color} />
        <WeightBar label="Macro" value={a.weights.macro} color={a.color} />
        <WeightBar label="Chief" value={a.weights.chief} color={a.color} />
      </div>
    </article>
  );
}

export function AgentsSection() {
  return (
    <div>
      {/* System pipeline */}
      <section className="pt-4">
        <div className="mb-8 px-1">
          <p className="eyebrow">Data flow</p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">System Agents</h2>
          <p className="mt-1.5 text-sm text-slate-300">
            Seven workers forming a continuous loop from raw market data to learned outcomes.
          </p>
        </div>

        <div className="flex min-w-0 gap-2 overflow-x-auto pb-2">
          {PIPELINE.map((stage, i) => (
            <div key={stage.stage} className="flex shrink-0 gap-3">
              {/* Stage column */}
              <div className="w-56 space-y-4">
                <p className="px-0.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-300">
                  {stage.stage}
                </p>
                {stage.nodes.map((node) => (
                  <AgentCard key={node.code} node={node} />
                ))}
              </div>

              {/* Arrow divider */}
              {i < PIPELINE.length - 1 && (
                <div className="flex shrink-0 flex-col items-center justify-center gap-1 pt-6">
                  <svg width="20" height="16" viewBox="0 0 20 16" fill="none" aria-hidden="true" className="text-slate-600">
                    <path d="M1 8h16M12 2l6 6-6 6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </div>
              )}
            </div>
          ))}
        </div>
      </section>

      {/* Trading archetypes */}
      <section className="mt-24 pt-8">
        <div className="mb-5 px-1">
          <p className="eyebrow">Colony genomes</p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">Trading Archetypes</h2>
          <p className="mt-1.5 text-sm text-slate-400">
            Five seed genomes. Each defines signal weights, timeframe focus and trading style. Agents mutate from these.
          </p>
        </div>

        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          {ARCHETYPES.map((a) => (
            <ArchetypeCard key={a.id} a={a} />
          ))}
        </div>
      </section>
    </div>
  );
}
