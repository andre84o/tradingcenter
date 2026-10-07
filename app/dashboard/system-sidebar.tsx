"use client";

import { useRef, useState, useEffect } from "react";
import { createPortal } from "react-dom";
import type { PaperMonitoring } from "./paper-monitoring-section";
import type { RuntimeStatus } from "./runtime-status";
import { useDashboardNav } from "./dashboard-view-shell";
import { useT } from "@/app/i18n/useT";

type Module = {
  name: string;
  description: string;
  status: string;
  code: string;
};

type RunningResearchExperiment = {
  id: string;
  experiment_type: "walk_forward" | "historical_backtest" | "strategy_experiment";
  status: "running" | "completed" | "failed" | "interrupted";
  symbol: string;
  lineage: string;
};

type ResearchStatus = {
  available: boolean;
  experiment: RunningResearchExperiment | null;
};

type Props = {
  monitoring: PaperMonitoring | null | undefined;
  runtime: RuntimeStatus | null;
  researchStatus: ResearchStatus;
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
  orange: "bg-orange-400 shadow-[0_0_5px_2px_rgba(251,146,60,0.4)]",
  yellow: "bg-[#FFE46B] shadow-[0_0_5px_2px_rgba(255,228,107,0.4)]",
  red:    "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]",
  rose:   "bg-rose-400/70 shadow-[0_0_5px_2px_rgba(251,113,133,0.3)]",
  cyan:   "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.4)]",
  violet: "bg-violet-400 shadow-[0_0_5px_2px_rgba(167,139,250,0.4)]",
  slate:  "bg-slate-500",
};

const freshnessColor: Record<string, string> = {
  healthy:  dotColor.green,
  observed: "bg-[#EFA8B8] shadow-[0_0_5px_2px_rgba(239,168,184,0.4)]",
  delayed:  dotColor.amber,
  stale:    dotColor.red,
};

function workerDot(status: string) {
  if (status === "running" || status === "active") return dotColor.green;
  if (status === "dead" || status === "failed") return dotColor.red;
  return dotColor.yellow;
}

function freshnessAge(ageSeconds: number | null, noActivityLabel: string) {
  if (ageSeconds === null) return noActivityLabel;
  if (ageSeconds < 60) return `${ageSeconds}s`;
  if (ageSeconds < 3600) return `${Math.floor(ageSeconds / 60)}m`;
  return `${Math.floor(ageSeconds / 3600)}h`;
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
  if (status === "running") return "cyan";
  if (status === "failed") return "red";
  return "slate";
}

function indicatorWorkerDot(status: string | undefined) {
  if (status === "healthy") return "green";
  if (status === "recovering" || status === "degraded") return "yellow";
  if (status === "failed" || status === "unavailable") return "red";
  return "slate";
}

function workerDetail(status: string | undefined) {
  if (status === "healthy") return "worker healthy";
  if (status === "recovering") return "worker recovering";
  if (status === "degraded") return "worker degraded";
  if (status === "failed") return "worker failed";
  if (status === "unavailable") return "worker unavailable";
  return "worker status unknown";
}

function compactPct(value: string | number | null | undefined) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return "—";
  return `${Number.isInteger(parsed) ? parsed.toFixed(0) : parsed.toFixed(1)}%`;
}

function experimentLabel(type: RunningResearchExperiment["experiment_type"]) {
  if (type === "walk_forward") return "walk-forward";
  if (type === "historical_backtest") return "historical backtest";
  return "strategy experiment";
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

const dotColorFixed: Record<string, string> = {
  green:  "bg-emerald-400",
  amber:  "bg-amber-400",
  orange: "bg-orange-400",
  red:    "bg-rose-500",
  rose:   "bg-rose-400/70 shadow-[0_0_5px_2px_rgba(251,113,133,0.3)]",
  cyan:   "bg-cyan-400",
  violet: "bg-violet-400",
  slate:  "bg-slate-500",
};

function SectionLegendTip({ legend }: { legend: readonly (readonly [string, string])[] }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  return (
    <>
      <svg
        ref={ref}
        viewBox="0 0 12 12"
        className="h-2.5 w-2.5 shrink-0 cursor-default text-slate-600 hover:text-slate-400 transition-colors"
        fill="none"
        onMouseEnter={() => {
          if (!ref.current) return;
          const r = ref.current.getBoundingClientRect();
          setPos({ x: r.left, y: r.top + r.height / 2 });
        }}
        onMouseLeave={() => setPos(null)}
      >
        <circle cx="6" cy="6" r="5" stroke="currentColor" strokeWidth="1.2" />
        <path d="M6 5.5v3M6 4h.01" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
      </svg>
      {pos && (
        <div
          className="pointer-events-none fixed z-[9999] space-y-1.5 rounded-xl border border-white/[0.1] bg-[#0f1117] px-3 py-2.5 shadow-xl"
          style={{ left: pos.x - 8, top: pos.y, transform: "translate(-100%, -50%)" }}
        >
          {legend.map(([color, label], i) => (
            <div key={i} className="flex items-center gap-2">
              {color.startsWith("#")
                ? <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
                : <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotColorFixed[color]}`} />
              }
              <span className="text-[10px] text-slate-300 whitespace-nowrap">{label}</span>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

function Section({ title, children, legend }: { title: string; children: React.ReactNode; legend?: readonly (readonly [string, string])[] }) {
  return (
    <div>
      <div className="mb-1.5 flex items-center gap-1.5 px-2">
        <p className="text-[8px] font-semibold uppercase tracking-[0.16em] text-slate-600">{title}</p>
        {legend && <SectionLegendTip legend={legend} />}
      </div>
      <div className="space-y-0.5">{children}</div>
    </div>
  );
}

function SidebarRow({ dot, label, right, detail }: { dot: string; label: string; right?: string; detail?: string }) {
  return (
    <div className="group flex items-center gap-2 rounded-lg px-2 py-1 transition-colors hover:bg-white/[0.04]">
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-[10px] text-slate-300 group-hover:text-white transition-colors">{label}</p>
        {detail && <p className="truncate text-[9px] text-slate-600">{detail}</p>}
      </div>
      {right && <span className="shrink-0 text-[9px] tabular-nums text-slate-600">{right}</span>}
    </div>
  );
}

function moduleDot(status: string) {
  if (status === "Ready")    return "green";
  if (status === "Building") return "orange";
  return "red";
}

export function SystemSidebar({
  monitoring,
  runtime,
  researchStatus,
  intelligenceStatus,
  generations,
  modules,
}: Props) {
  const [open, setOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [portalTarget, setPortalTarget] = useState<Element | null>(null);
  const [tauriHeaderTarget, setTauriHeaderTarget] = useState<Element | null>(null);
  const [isTauri, setIsTauri] = useState(false);
  const { navigate, activeView } = useDashboardNav();
  const t = useT();

  useEffect(() => {
    setPortalTarget(document.getElementById("mobile-system-bar"));
    setTauriHeaderTarget(document.getElementById("tauri-header-indicators"));
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      setIsTauri(true);
    }
  }, []);

  const freshness = Object.entries(monitoring?.freshness ?? {});
  const workers = monitoring?.worker_health ?? [];
  const switches = Object.entries(monitoring?.ai_kill_switches ?? {});
  const colonyWorker = workers.find(
    (worker) => worker.unit === "tradingcenter-colony.service",
  );

  const riskIndicator: Indicator = (() => {
    const risk = monitoring?.risk;
    if (!risk) {
      return { key: "risk", label: "Risk guard", detail: "Unknown — backend status unavailable", dot: "slate" };
    }
    if (!risk.available) {
      return { key: "risk", label: "Risk guard", detail: "Unavailable — risk data error", dot: "red" };
    }

    const dailyLimit = Number(risk.daily_loss_limit_pct ?? 0);
    const exposureLimit = Number(risk.exposure_limit_pct ?? 0);
    const dailyUse = Number(risk.daily_loss_utilization_pct ?? 0);
    const exposureUse = Number(risk.exposure_utilization_pct ?? 0);
    const limits = [
      dailyLimit > 0 ? `daily loss ${compactPct(dailyLimit)}` : null,
      exposureLimit > 0 ? `exposure ${compactPct(exposureLimit)}` : null,
    ].filter(Boolean);
    const detail = limits.length > 0 ? `Active — ${limits.join(" · ")}` : "Disabled — no risk limits configured";
    const maxUse = Math.max(
      Number.isFinite(dailyUse) ? dailyUse : 0,
      Number.isFinite(exposureUse) ? exposureUse : 0,
    );
    return {
      key: "risk", label: "Risk guard", detail,
      dot: limits.length === 0 ? "violet" : maxUse >= 100 ? "red" : maxUse >= 80 ? "yellow" : "green",
    };
  })();

  const backtestIndicator: Indicator = (() => {
    if (!researchStatus.available) {
      return { key: "backtest", label: "Backtest", detail: "Unknown — research status unavailable", dot: "slate" };
    }
    if (researchStatus.experiment) {
      const experiment = researchStatus.experiment;
      return { key: "backtest", label: "Backtest", detail: `Running — ${experiment.symbol} ${experimentLabel(experiment.experiment_type)}`, dot: "yellow" };
    }
    return { key: "backtest", label: "Backtest", detail: "Ready — engine idle", dot: "green" };
  })();

  const paperIndicator: Indicator = (() => {
    if (!runtime) {
      return { key: "paper", label: "Paper trading", detail: "Unknown — runtime status unavailable", dot: "slate" };
    }
    if (runtime.execution_mode !== "paper") {
      return { key: "paper", label: "Paper trading", detail: `Inactive — ${runtime.execution_mode.toUpperCase()} mode selected`, dot: "rose" };
    }
    const status = colonyWorker?.status;
    if (status === "healthy") {
      return { key: "paper", label: "Paper trading", detail: "Active — simulated capital · worker healthy", dot: "green" };
    }
    if (status === "recovering" || status === "degraded") {
      return { key: "paper", label: "Paper trading", detail: `Degraded — ${workerDetail(status)}`, dot: "yellow" };
    }
    return { key: "paper", label: "Paper trading", detail: `Unavailable — ${workerDetail(status)}`, dot: status === "failed" || status === "unavailable" ? "red" : "slate" };
  })();

  const liveIndicator: Indicator = (() => {
    if (!runtime) {
      return { key: "live", label: "Live trading", detail: "Unknown — runtime status unavailable", dot: "slate" };
    }
    if (!runtime.live_execution_implemented) {
      return { key: "live", label: "Live trading", detail: "Locked — LIVE execution not implemented", dot: "rose" };
    }
    if (!runtime.live_trading_enabled) {
      return { key: "live", label: "Live trading", detail: "Locked — backend authorization disabled", dot: "rose" };
    }
    if (runtime.execution_mode === "live") {
      return { key: "live", label: "Live trading", detail: "Active — LIVE execution authorized", dot: "green" };
    }
    return { key: "live", label: "Live trading", detail: `Ready — ${runtime.execution_mode.toUpperCase()} mode currently selected`, dot: "cyan" };
  })();

  const colonyIndicator: Indicator = {
    key: "colony",
    label: "Paper colony",
    detail: `${generations} generation${generations !== 1 ? "s" : ""} — ${workerDetail(colonyWorker?.status)}`,
    dot: indicatorWorkerDot(colonyWorker?.status),
  };

  const indicators: Indicator[] = [
    riskIndicator,
    { key: "intelligence", label: "Intelligence", detail: `${intelligenceStatus ?? "Unknown"} — last cycle`, dot: intelligenceDot(intelligenceStatus) },
    backtestIndicator,
    paperIndicator,
    liveIndicator,
    colonyIndicator,
  ];

  const primaryIndicator = indicators.find((i) => i.dot !== "slate") ?? indicators[0];

  const expandedContent = (
    <div className="flex flex-col gap-4 py-3">
      <Section title={t.sidebar.system} legend={t.sidebar.legends.system}>
        {indicators.map((ind) => (
          <SidebarRow key={ind.key} dot={dotColor[ind.dot]} label={ind.label} detail={ind.detail} />
        ))}
      </Section>

      {freshness.length > 0 && (
        <Section title={t.sidebar.pipeline} legend={t.sidebar.legends.pipeline}>
          {freshness.map(([name, item]) => (
            <SidebarRow
              key={name}
              dot={freshnessColor[item.status] ?? dotColor.slate}
              label={name.replaceAll("_", " ")}
              right={freshnessAge(item.age_seconds, t.sidebar.noActivity)}
            />
          ))}
        </Section>
      )}

      {workers.length > 0 && (
        <Section title={t.sidebar.workers} legend={t.sidebar.legends.workers}>
          {workers.map((w) => (
            <SidebarRow
              key={w.unit}
              dot={workerDot(w.status)}
              label={workerName(w.unit)}
              right={`${w.restart_count ?? 0}r`}
            />
          ))}
        </Section>
      )}

      {switches.length > 0 && (
        <Section title={t.sidebar.providers} legend={t.sidebar.legends.providers}>
          {switches.map(([name, enabled]) => (
            <SidebarRow key={name} dot={enabled ? dotColor.green : dotColor.red} label={switchLabel(name)} />
          ))}
        </Section>
      )}

      {modules.length > 0 && (
        <Section title={t.sidebar.modules} legend={t.sidebar.legends.modules}>
          {modules.map((m) => (
            <SidebarRow key={m.code} dot={dotColor[moduleDot(m.status)]} label={m.name} right={m.code} />
          ))}
        </Section>
      )}
    </div>
  );

  const mobileStrip = (
    <div className="flex items-center justify-center gap-2 px-4 py-1.5">
      <button
        onClick={() => setMobileOpen(true)}
        title={`${primaryIndicator.label} — ${primaryIndicator.detail}`}
        className="flex h-7 w-7 items-center justify-center rounded-lg hover:bg-white/[0.05] transition-colors"
      >
        <span className={`h-2 w-2 rounded-full ${dotColor[primaryIndicator.dot]}`} />
      </button>

      {!isTauri && (
        <>
          <div className="h-4 w-px bg-white/[0.07]" />

          <button
            onClick={() => navigate("accuracy")}
            title={t.sidebar.tipAccuracy}
            className={`flex h-7 w-7 items-center justify-center rounded-lg border transition-all duration-150 ${
              activeView === "accuracy"
                ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-200 shadow-[0_0_8px_rgba(6,182,212,0.3)]"
                : "border-cyan-400/30 bg-cyan-500/10 text-cyan-400"
            }`}
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M2 12l3.5-4 2.5 2.5 3-4.5L14 4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>

          <button
            onClick={() => navigate("quant")}
            title={t.sidebar.tipQuant}
            className={`flex h-7 w-7 items-center justify-center rounded-lg border transition-all duration-150 ${
              activeView === "quant"
                ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200 shadow-[0_0_8px_rgba(16,185,129,0.3)]"
                : "border-emerald-400/30 bg-emerald-500/10 text-emerald-400"
            }`}
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <rect x="2" y="8" width="2.5" height="5" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
              <rect x="6.75" y="5" width="2.5" height="8" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
              <rect x="11.5" y="3" width="2.5" height="10" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
            </svg>
          </button>

          <button
            onClick={() => navigate("decisions")}
            title={t.sidebar.tipDecisions}
            className={`flex h-7 w-7 items-center justify-center rounded-lg border transition-all duration-150 ${
              activeView === "decisions"
                ? "border-violet-400/60 bg-violet-500/20 text-violet-200 shadow-[0_0_8px_rgba(139,92,246,0.3)]"
                : "border-violet-400/30 bg-violet-500/10 text-violet-400"
            }`}
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M3 4h10M3 8h7M3 12h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              <path d="M12 10l2 2-2 2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </>
      )}
    </div>
  );

  const tauriHeaderStrip = (
    <button
      onClick={() => setMobileOpen((v) => !v)}
      title={t.sidebar.systemPanel}
      className="pointer-events-auto flex items-center gap-10 rounded-xl border border-white/[0.07] bg-black/20 px-16 py-3.5 transition-all hover:bg-black/30 hover:border-white/[0.12]"
    >
      {indicators.filter((ind) => ind.dot !== "slate").map((ind) => (
        <span
          key={ind.key}
          title={`${ind.label} — ${ind.detail}`}
          className={`h-2 w-2 shrink-0 rounded-full ${ind.dot === "rose" ? "bg-rose-400 shadow-[0_0_6px_2px_rgba(251,113,133,0.45)]" : dotColor[ind.dot]}`}
        />
      ))}
    </button>
  );

  return (
    <>
      {portalTarget && createPortal(mobileStrip, portalTarget)}
      {isTauri && tauriHeaderTarget && createPortal(tauriHeaderStrip, tauriHeaderTarget)}

      {/* MOBILE + Tauri drawer */}
      <div
        className={`fixed inset-0 z-50 transition-all duration-300 ${mobileOpen ? "pointer-events-auto" : "pointer-events-none"} ${isTauri ? "" : "sm:hidden"}`}
        onClick={() => setMobileOpen(false)}
      >
        <div className={`absolute inset-0 bg-black/50 backdrop-blur-sm transition-opacity duration-300 ${mobileOpen ? "opacity-100" : "opacity-0"}`} />
        <div
          className={`absolute right-0 top-0 h-full border-l border-white/[0.08] bg-[rgba(4,12,28,0.97)] backdrop-blur-xl transition-transform duration-300 ease-out overflow-y-auto ${isTauri ? "w-72" : "w-full"} ${mobileOpen ? "translate-x-0" : "translate-x-full"}`}
          onClick={(e) => e.stopPropagation()}
        >
          <div className="flex items-center justify-between border-b border-white/[0.07] px-5 py-4">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">{t.sidebar.systemPanel}</span>
            <button
              onClick={() => setMobileOpen(false)}
              className="flex h-7 w-7 items-center justify-center rounded-lg border border-white/[0.08] text-slate-400 hover:text-white transition shadow-[0_0_8px_rgba(255,255,255,0.12)] hover:shadow-[0_0_14px_rgba(255,255,255,0.25)]"
            >
              <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none">
                <path d="M10 4l-4 4 4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
          <div className="px-3 py-3">{expandedContent}</div>
        </div>
      </div>

      {/* DESKTOP aside — hidden in Tauri (indicator pill in header takes over) */}
      <aside
        className={`shrink-0 border-l border-white/[0.06] transition-all duration-200 ${isTauri ? "hidden" : `hidden sm:sticky sm:top-0 sm:flex ${open ? "w-52 2xl:w-60" : "w-10"}`}`}
        style={{ background: "linear-gradient(180deg, rgba(255,255,255,0.03) 0%, rgba(255,255,255,0.01) 100%)" }}
      >
        {/* icon strip */}
        <div className="flex w-10 shrink-0 flex-col items-center gap-2.5 py-4">
          <Tip text={open ? t.sidebar.closePanel : t.sidebar.systemPanel}>
            <button
              onClick={() => setOpen((v) => !v)}
              className="flex h-6 w-6 items-center justify-center text-white/60 drop-shadow-[0_0_8px_rgba(255,255,255,0.9)] hover:text-white hover:drop-shadow-[0_0_14px_rgba(255,255,255,1)] transition-all"
            >
              <svg viewBox="0 0 16 16" className={`h-3.5 w-3.5 transition-transform duration-200 ${open ? "" : "rotate-180"}`} fill="none">
                <path d="M6 4l4 4-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </Tip>

          {!open && indicators.map((ind) => (
            <Tip key={ind.key} text={`${ind.label} — ${ind.detail}`}>
              <button
                onClick={() => setOpen(true)}
                className="flex h-6 w-6 items-center justify-center rounded-md hover:bg-white/[0.06] transition-colors"
              >
                <span className={`h-1.5 w-1.5 rounded-full ${dotColor[ind.dot]}`} />
              </button>
            </Tip>
          ))}

          {!isTauri && <div className="mx-2 my-0.5 border-t border-white/[0.05]" />}

          {!isTauri && (
            <>
              <Tip text={t.sidebar.tipAccuracy}>
                <button
                  onClick={() => navigate("accuracy")}
                  className={`flex h-6 w-6 items-center justify-center rounded-lg border transition-all duration-150 ${
                    activeView === "accuracy"
                      ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-200 shadow-[inset_0_1px_0_rgba(103,232,249,0.3),0_0_10px_rgba(6,182,212,0.3)]"
                      : "border-cyan-400/20 bg-cyan-500/[0.08] text-cyan-500 hover:border-cyan-400/40 hover:bg-cyan-500/15 hover:text-cyan-300"
                  }`}
                >
                  <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none">
                    <path d="M2 12l3.5-4 2.5 2.5 3-4.5L14 4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
              </Tip>

              <Tip text={t.sidebar.tipQuant}>
                <button
                  onClick={() => navigate("quant")}
                  className={`flex h-6 w-6 items-center justify-center rounded-lg border transition-all duration-150 ${
                    activeView === "quant"
                      ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200 shadow-[inset_0_1px_0_rgba(52,211,153,0.3),0_0_10px_rgba(16,185,129,0.3)]"
                      : "border-emerald-400/20 bg-emerald-500/[0.08] text-emerald-500 hover:border-emerald-400/40 hover:bg-emerald-500/15 hover:text-emerald-300"
                  }`}
                >
                  <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none">
                    <rect x="2" y="8" width="2.5" height="5" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
                    <rect x="6.75" y="5" width="2.5" height="8" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
                    <rect x="11.5" y="3" width="2.5" height="10" rx="0.6" stroke="currentColor" strokeWidth="1.3" />
                  </svg>
                </button>
              </Tip>

              <Tip text={t.sidebar.tipDecisions}>
                <button
                  onClick={() => navigate("decisions")}
                  className={`flex h-6 w-6 items-center justify-center rounded-lg border transition-all duration-150 ${
                    activeView === "decisions"
                      ? "border-violet-400/60 bg-violet-500/20 text-violet-200 shadow-[inset_0_1px_0_rgba(167,139,250,0.3),0_0_10px_rgba(139,92,246,0.3)]"
                      : "border-violet-400/20 bg-violet-500/[0.08] text-violet-500 hover:border-violet-400/40 hover:bg-violet-500/15 hover:text-violet-300"
                  }`}
                >
                  <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none">
                    <path d="M3 4h10M3 8h7M3 12h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                    <path d="M12 10l2 2-2 2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
              </Tip>
            </>
          )}

        </div>

        {/* expanded panel */}
        {open && (
          <div className="min-w-0 flex-1 overflow-y-auto border-l border-white/[0.04] pr-1">
            {expandedContent}
          </div>
        )}
      </aside>
    </>
  );
}
