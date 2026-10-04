"use client";

import { useState } from "react";
import type { PaperMonitoring } from "./paper-monitoring-section";
import { usePanels } from "./panels-context";
import { useT } from "@/app/i18n/useT";

type Module = {
  name: string;
  description: string;
  status: string;
  code: string;
};

type Props = {
  monitoring: PaperMonitoring | null | undefined;
  intelligenceStatus: string | null | undefined;
  generations: number;
  modules: readonly Module[];
};

type Indicator = {
  key: string;
  label: string;
  detail: string;
  dot: string;
};

const dotColor: Record<string, string> = {
  green:  "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]",
  amber:  "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.35)]",
  red:    "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]",
  cyan:   "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.4)]",
  violet: "bg-violet-400 shadow-[0_0_5px_2px_rgba(167,139,250,0.4)]",
  slate:  "bg-slate-500",
};

const freshnessColor: Record<string, string> = {
  healthy: dotColor.green,
  delayed: dotColor.amber,
  stale:   dotColor.red,
};

function workerDot(status: string) {
  if (status === "running" || status === "active") return dotColor.green;
  if (status === "dead" || status === "failed") return dotColor.red;
  return dotColor.amber;
}

function freshnessAge(ageSeconds: number | null, noActivityLabel: string) {
  if (ageSeconds === null) return noActivityLabel;
  if (ageSeconds < 60) return `${ageSeconds}s ago`;
  if (ageSeconds < 3600) return `${Math.floor(ageSeconds / 60)}m ago`;
  return `${Math.floor(ageSeconds / 3600)}h ago`;
}

function workerName(unit: string) {
  return unit.replace("tradingcenter-", "").replace(/-/g, " ");
}

function switchLabel(name: string) {
  const labels: Record<string, string> = {
    deepseek_quant_enabled:   "DeepSeek Quant",
    claude_macro_enabled:     "Claude Macro",
    claude_critic_enabled:    "Claude Critic",
    openai_synthesis_enabled: "OpenAI Synthesis",
  };
  return labels[name] ?? name;
}

function intelligenceDot(status: string | null | undefined) {
  if (!status) return "slate";
  if (status === "completed") return "green";
  if (status === "running") return "amber";
  return "slate";
}

function Tip({ text, children }: { text: string; children: React.ReactNode }) {
  const [show, setShow] = useState(false);
  return (
    <div
      className="relative flex items-center justify-center"
      onMouseEnter={() => setShow(true)}
      onMouseLeave={() => setShow(false)}
    >
      {children}
      {show && (
        <div className="pointer-events-none absolute right-full top-1/2 z-50 mr-2.5 -translate-y-1/2 whitespace-nowrap rounded-lg border border-white/10 bg-[#0f1117] px-2.5 py-1.5 text-[11px] text-slate-200 shadow-xl">
          {text}
          <div className="absolute left-full top-1/2 -translate-y-1/2 border-4 border-transparent border-l-[#0f1117]" />
        </div>
      )}
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="mb-2 text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-600">{title}</p>
      <div className="space-y-2">{children}</div>
    </div>
  );
}

function moduleDot(status: string) {
  if (status === "Ready")    return "green";
  if (status === "Building") return "cyan";
  return "violet";
}

export function SystemSidebar({ monitoring, intelligenceStatus, generations, modules }: Props) {
  const [open, setOpen] = useState(false);
  const { open: openPanel, active: activePanel } = usePanels();
  const t = useT();

  const indicators: Indicator[] = [
    { key: "risk",        label: "Risk guard",    detail: "Active — daily loss limit enforced",  dot: "green"  },
    { key: "intelligence",label: "Intelligence",  detail: `${intelligenceStatus ?? "Unknown"} — last cycle`,    dot: intelligenceDot(intelligenceStatus) },
    { key: "backtest",    label: "Backtest",       detail: "Ready — engine idle",                 dot: "green"  },
    { key: "paper",       label: "Paper trading",  detail: "Active — simulated capital running",  dot: "amber"  },
    { key: "live",        label: "Live trading",   detail: "Locked — not authorized",             dot: "violet" },
    { key: "colony",      label: "Paper colony",   detail: `${generations} generation${generations !== 1 ? "s" : ""}`, dot: "cyan" },
  ];

  const freshness = Object.entries(monitoring?.freshness ?? {});
  const workers   = monitoring?.worker_health ?? [];
  const switches  = Object.entries(monitoring?.ai_kill_switches ?? {});

  return (
    <aside className={`sticky top-0 flex shrink-0 border-l border-white/[0.06] transition-all duration-200 ${open ? "w-56 2xl:w-64" : "w-10"}`}>
      {/* icon strip */}
      <div className="flex w-10 shrink-0 flex-col items-center gap-3 py-4">
        {!open && indicators.map((ind) => (
          <Tip key={ind.key} text={`${ind.label} — ${ind.detail}`}>
            <button
              onClick={() => setOpen(true)}
              className="flex h-7 w-7 items-center justify-center rounded-lg hover:bg-white/[0.05] transition-colors"
            >
              <span className={`h-2 w-2 rounded-full ${dotColor[ind.dot]}`} />
            </button>
          </Tip>
        ))}

        <div className="mt-2">
          <Tip text={open ? t.sidebar.closePanel : t.sidebar.systemPanel}>
            <button
              onClick={() => setOpen((v) => !v)}
              className="flex h-7 w-7 items-center justify-center rounded-lg border border-white/[0.07] text-slate-500 hover:bg-white/[0.05] hover:text-slate-300 transition-colors"
            >
              <svg viewBox="0 0 16 16" className={`h-3 w-3 transition-transform duration-200 ${open ? "" : "rotate-180"}`} fill="none">
                <path d="M6 4l4 4-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </Tip>
        </div>

        <div className="mx-2 my-1 border-t border-white/[0.06]" />

        <Tip text={t.sidebar.tipAccuracy}>
          <button
            onClick={() => openPanel("accuracy")}
            className={`flex h-7 w-7 items-center justify-center rounded-xl border transition-all duration-150 ${
              activePanel === "accuracy"
                ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-200 shadow-[inset_0_1px_0_rgba(103,232,249,0.35),0_0_14px_rgba(6,182,212,0.35)]"
                : "border-cyan-400/30 bg-cyan-500/10 text-cyan-400 shadow-[inset_0_1px_0_rgba(103,232,249,0.18),0_2px_6px_rgba(6,182,212,0.14)] hover:border-cyan-400/50 hover:bg-cyan-500/20 hover:text-cyan-300"
            }`}
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M2 12l3.5-4 2.5 2.5 3-4.5L14 4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </Tip>

        <Tip text={t.sidebar.tipQuant}>
          <button
            onClick={() => openPanel("quant")}
            className={`flex h-7 w-7 items-center justify-center rounded-xl border transition-all duration-150 ${
              activePanel === "quant"
                ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200 shadow-[inset_0_1px_0_rgba(52,211,153,0.35),0_0_14px_rgba(16,185,129,0.35)]"
                : "border-emerald-400/30 bg-emerald-500/10 text-emerald-400 shadow-[inset_0_1px_0_rgba(52,211,153,0.18),0_2px_6px_rgba(16,185,129,0.14)] hover:border-emerald-400/50 hover:bg-emerald-500/20 hover:text-emerald-300"
            }`}
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <rect x="2" y="8" width="2.5" height="5" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
              <rect x="6.75" y="5" width="2.5" height="8" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
              <rect x="11.5" y="3" width="2.5" height="10" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
            </svg>
          </button>
        </Tip>

        <Tip text={t.sidebar.tipDecisions}>
          <button
            onClick={() => openPanel("decisions")}
            className={`flex h-7 w-7 items-center justify-center rounded-xl border transition-all duration-150 ${
              activePanel === "decisions"
                ? "border-violet-400/60 bg-violet-500/20 text-violet-200 shadow-[inset_0_1px_0_rgba(167,139,250,0.35),0_0_14px_rgba(139,92,246,0.35)]"
                : "border-violet-400/30 bg-violet-500/10 text-violet-400 shadow-[inset_0_1px_0_rgba(167,139,250,0.18),0_2px_6px_rgba(139,92,246,0.14)] hover:border-violet-400/50 hover:bg-violet-500/20 hover:text-violet-300"
            }`}
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M3 4h10M3 8h7M3 12h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              <path d="M12 10l2 2-2 2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </Tip>
      </div>

      {/* expanded panel */}
      {open && (
        <div className="border-l border-white/[0.04] px-3 py-4 space-y-5">
          <Section title={t.sidebar.system}>
            {indicators.map((ind) => (
              <div key={ind.key} className="flex items-center gap-2">
                <span className={`h-2 w-2 shrink-0 rounded-full ${dotColor[ind.dot]}`} />
                <div className="min-w-0">
                  <p className="text-xs text-slate-300 truncate">{ind.label}</p>
                  <p className="text-[10px] text-slate-500 truncate">{ind.detail}</p>
                </div>
              </div>
            ))}
          </Section>

          {freshness.length > 0 && (
            <Section title={t.sidebar.pipeline}>
              {freshness.map(([name, item]) => (
                <div key={name} className="flex items-center gap-2">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${freshnessColor[item.status] ?? dotColor.slate}`} />
                  <div className="min-w-0 flex-1">
                    <p className="text-xs text-slate-300 truncate capitalize">{name.replaceAll("_", " ")}</p>
                  </div>
                  <span className="text-[10px] shrink-0 text-slate-500">{freshnessAge(item.age_seconds, t.sidebar.noActivity)}</span>
                </div>
              ))}
              {workers.map((w) => (
                <div key={w.unit} className="flex items-center gap-2">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${workerDot(w.status)}`} />
                  <div className="min-w-0 flex-1">
                    <p className="text-xs text-slate-300 truncate capitalize">{workerName(w.unit)}</p>
                  </div>
                  <span className="text-[10px] shrink-0 text-slate-500">{w.restart_count ?? 0} {t.sidebar.restarts}</span>
                </div>
              ))}
            </Section>
          )}

          {switches.length > 0 && (
            <Section title={t.sidebar.providers}>
              {switches.map(([name, enabled]) => (
                <div key={name} className="flex items-center gap-2">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${enabled ? dotColor.green : dotColor.red}`} />
                  <p className="text-xs text-slate-300 truncate">{switchLabel(name)}</p>
                </div>
              ))}
            </Section>
          )}

          {modules.length > 0 && (
            <Section title={t.sidebar.modules}>
              {modules.map((m) => (
                <div key={m.code} className="flex items-center gap-2">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${dotColor[moduleDot(m.status)]}`} />
                  <div className="min-w-0 flex-1">
                    <p className="text-xs text-slate-300 truncate">{m.name}</p>
                  </div>
                  <span className="text-[9px] shrink-0 font-mono text-slate-600">{m.code}</span>
                </div>
              ))}
            </Section>
          )}
        </div>
      )}
    </aside>
  );
}
