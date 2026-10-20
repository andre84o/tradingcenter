"use client";

import { useCallback, useRef, useState, useEffect } from "react";
import { createPortal } from "react-dom";
import type { PaperMonitoring } from "./paper-monitoring-section";
import type { RuntimeStatus } from "./runtime-status";

import { logout } from "@/app/actions";
import { useT } from "@/app/i18n/useT";
import { MobileDrawer, MobileMenuButton } from "./mobile-drawer";
import { LangSwitch } from "./overview-content";
import { SAGE } from "./sage-ui";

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
  green:  "bg-emerald-500",
  amber:  "bg-amber-500",
  orange: "bg-amber-500",
  yellow: "bg-amber-500",
  red:    "bg-[#c2585a]",
  rose:   "bg-[#c2585a]",
  cyan:   "bg-emerald-500",
  violet: "bg-slate-400",
  slate:  "bg-slate-400",
};

const freshnessColor: Record<string, string> = {
  healthy:  dotColor.green,
  observed: "bg-[#EFA8B8]",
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
    claude_macro_enabled:     "Macro (DeepSeek)",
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
        <div className="pointer-events-none absolute right-full top-1/2 z-50 mr-2.5 -translate-y-1/2 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 shadow-lg">
          {text}
          <div className="absolute left-full top-1/2 -translate-y-1/2 border-4 border-transparent border-l-white" />
        </div>
      )}
    </div>
  );
}

const dotColorFixed: Record<string, string> = {
  green:  "bg-emerald-500",
  amber:  "bg-amber-500",
  orange: "bg-amber-500",
  red:    "bg-[#c2585a]",
  rose:   "bg-[#c2585a]",
  cyan:   "bg-emerald-500",
  violet: "bg-slate-400",
  slate:  "bg-slate-400",
};

function SectionLegendTip({ legend }: { legend: readonly (readonly [string, string])[] }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  return (
    <>
      <svg
        ref={ref}
        viewBox="0 0 12 12"
        className="h-2.5 w-2.5 shrink-0 cursor-default text-slate-500 hover:text-slate-700 transition-colors"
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
          className="pointer-events-none fixed z-[9999] space-y-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2.5 shadow-lg"
          style={{ left: pos.x - 8, top: pos.y, transform: "translate(-100%, -50%)" }}
        >
          {legend.map(([color, label], i) => (
            <div key={i} className="flex items-center gap-2">
              {color.startsWith("#")
                ? <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
                : <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotColorFixed[color]}`} />
              }
              <span className="text-xs text-slate-600 whitespace-nowrap">{label}</span>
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
        <p className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500">{title}</p>
        {legend && <SectionLegendTip legend={legend} />}
      </div>
      <div className="space-y-0.5">{children}</div>
    </div>
  );
}

function SidebarRow({ dot, label, right, detail }: { dot: string; label: string; right?: string; detail?: string }) {
  return (
    <div className="group flex items-center gap-2 rounded-lg px-2 py-1 transition-colors hover:bg-slate-50">
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-xs text-slate-600 group-hover:text-slate-800 transition-colors">{label}</p>
        {detail && <p className="truncate text-xs text-slate-500">{detail}</p>}
      </div>
      {right && <span className="shrink-0 text-xs tabular-nums text-slate-500">{right}</span>}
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
  const t = useT();
  const closeMobile = useCallback(() => setMobileOpen(false), []);

  useEffect(() => {
    setPortalTarget(document.getElementById("mobile-menu-trigger"));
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

  const mobileTrigger = (
    <MobileMenuButton
      icon="hamburger"
      open={mobileOpen}
      onClick={() => setMobileOpen((v) => !v)}
      label={mobileOpen ? t.sidebar.closeMenu : t.sidebar.openMenu}
      badge={dotColor[primaryIndicator.dot]}
    />
  );

  const tauriHeaderStrip = (
    <button
      onClick={() => setMobileOpen((v) => !v)}
      title={t.sidebar.systemPanel}
      className="pointer-events-auto flex items-center gap-10 rounded-xl border border-slate-200 bg-slate-50 px-16 py-3.5 transition-all hover:bg-slate-100 hover:border-slate-300"
    >
      {indicators.filter((ind) => ind.dot !== "slate").map((ind) => (
        <span
          key={ind.key}
          title={`${ind.label} — ${ind.detail}`}
          className={`h-2 w-2 shrink-0 rounded-full ${dotColor[ind.dot]}`}
        />
      ))}
    </button>
  );

  return (
    <>
      {portalTarget && !isTauri && createPortal(mobileTrigger, portalTarget)}
      {isTauri && tauriHeaderTarget && createPortal(tauriHeaderStrip, tauriHeaderTarget)}

      {/* MOBILE main menu + Tauri drawer */}
      <MobileDrawer
        open={mobileOpen}
        onClose={closeMobile}
        side="right"
        title={isTauri ? t.sidebar.systemPanel : t.sidebar.menu}
        className={isTauri ? "" : "md:hidden"}
        footer={
          isTauri ? undefined : (
            <div className="space-y-2">
              <div className="flex justify-center">
                <LangSwitch />
              </div>
              <form action={logout}>
                <button
                  type="submit"
                  className="flex w-full items-center justify-center gap-2 rounded-xl border px-4 py-3 text-sm font-medium text-slate-600 transition hover:border-rose-300 hover:bg-rose-50 hover:text-rose-600 active:scale-[0.98]"
                  style={{ borderColor: SAGE.BORDER }}
                >
                  <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none" aria-hidden>
                    <path d="M6 2.5H4A1.5 1.5 0 0 0 2.5 4v8A1.5 1.5 0 0 0 4 13.5h2M10.5 11 13.5 8l-3-3M13.5 8H6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  {t.overview.signOut}
                </button>
              </form>
            </div>
          )
        }
      >
        {!isTauri && (
          <div className="mx-2 mt-1 flex items-center justify-between gap-3 rounded-2xl border px-4 py-3" style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}>
            <span className="text-sm font-medium text-slate-700">TradingCenter</span>
            <span className="status-pill !border-emerald-200 !bg-emerald-50 !text-emerald-700">
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
              {t.overview.paperMode}
            </span>
          </div>
        )}
        {expandedContent}
      </MobileDrawer>

      {/* DESKTOP aside — hidden in Tauri (indicator pill in header takes over) */}
      <aside
        className={`shrink-0 border-l border-slate-200 transition-all duration-200 ${isTauri ? "hidden" : `hidden md:sticky md:top-0 md:flex ${open ? "w-52 2xl:w-60" : "w-10"}`}`}
        style={{ background: SAGE.SURFACE }}
      >
        {/* icon strip */}
        <div className="flex w-10 shrink-0 flex-col items-center gap-2.5 py-4">
          <Tip text={open ? t.sidebar.closePanel : t.sidebar.systemPanel}>
            <button
              onClick={() => setOpen((v) => !v)}
              className="flex h-6 w-6 items-center justify-center text-slate-500 hover:text-slate-800 transition-all"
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
                className="flex h-6 w-6 items-center justify-center rounded-md hover:bg-slate-100 transition-colors"
              >
                <span className={`h-1.5 w-1.5 rounded-full ${dotColor[ind.dot]}`} />
              </button>
            </Tip>
          ))}


        </div>

        {/* expanded panel */}
        {open && (
          <div className="min-w-0 flex-1 overflow-y-auto border-l border-slate-200 pr-1">
            {expandedContent}
          </div>
        )}
      </aside>
    </>
  );
}
