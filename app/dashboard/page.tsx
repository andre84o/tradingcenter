import { redirect } from "next/navigation";

import { logout } from "@/app/actions";
import { createClient } from "@/lib/supabase/server";

const modules = [
  {
    name: "Market Data",
    description: "Price feeds and normalized market inputs",
    status: "Pending",
    code: "MD",
  },
  {
    name: "News Intelligence",
    description: "Event context and market-moving signals",
    status: "Pending",
    code: "NI",
  },
  {
    name: "Quant Engine",
    description: "Deterministic indicators, risk and PnL math",
    status: "Foundation",
    code: "QE",
  },
  {
    name: "Paper Trading",
    description: "Live signals with simulated capital",
    status: "Ready",
    code: "PT",
  },
  {
    name: "Risk Guard",
    description: "Limits, lifecycle rules and capital protection",
    status: "Foundation",
    code: "RG",
  },
  {
    name: "Live Execution",
    description: "Real-capital order execution",
    status: "Locked",
    code: "LE",
  },
] as const;

type ModuleStatus = (typeof modules)[number]["status"];

const statusStyles: Record<ModuleStatus, string> = {
  Ready: "border-emerald-300/20 bg-emerald-400/10 text-emerald-200",
  Foundation: "border-cyan-300/20 bg-cyan-400/10 text-cyan-200",
  Pending: "border-slate-300/10 bg-white/[0.04] text-slate-300",
  Locked: "border-violet-300/20 bg-violet-400/10 text-violet-200",
};

export default async function DashboardPage() {
  const supabase = await createClient();
  const { data } = await supabase.auth.getClaims();

  if (!data?.claims?.sub) {
    redirect("/");
  }

  return (
    <main className="relative min-h-screen overflow-hidden">
      <div className="market-backdrop" aria-hidden="true" />
      <div className="ambient-orb ambient-orb-cyan ambient-orb-dashboard-cyan" />
      <div className="ambient-orb ambient-orb-violet ambient-orb-dashboard-violet" />

      <div className="relative z-10 mx-auto max-w-7xl px-5 py-6 sm:px-8 sm:py-8">
        <header className="glass-panel mb-6 flex items-center justify-between gap-4 px-4 py-3.5 sm:px-5">
          <div className="flex min-w-0 items-center gap-3">
            <div className="brand-mark brand-mark-small shrink-0" aria-hidden="true">
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none">
                <path
                  d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <path
                  d="M18 6h3v3"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </div>

            <div className="min-w-0">
              <p className="truncate text-sm font-semibold tracking-tight text-white">
                TradingCenter
              </p>
              <p className="hidden text-[11px] text-slate-300 sm:block">
                Autonomous Trading Colony
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 sm:gap-3">
            <span className="status-pill status-pill-paper">
              <span className="status-dot status-dot-amber" />
              Paper mode
            </span>

            <form action={logout}>
              <button type="submit" className="secondary-button">
                Sign out
              </button>
            </form>
          </div>
        </header>

        <section className="glass-panel glass-panel-strong hero-glass relative overflow-hidden p-6 sm:p-8 lg:p-10">
          <div className="glass-highlight" />
          <div className="hero-market-glow" aria-hidden="true" />
          <div className="hero-light-streak" aria-hidden="true" />
          <div className="grid items-end gap-8 lg:grid-cols-[1fr_340px]">
            <div>
              <div className="mb-5 flex flex-wrap items-center gap-2">
                <span className="status-pill border-cyan-300/20 bg-cyan-400/10 text-cyan-100">
                  AI trading infrastructure
                </span>
                <span className="status-pill border-white/10 bg-white/[0.04] text-slate-300">
                  Simulation first
                </span>
              </div>

              <h1 className="max-w-3xl text-4xl font-semibold tracking-[-0.035em] text-white sm:text-5xl lg:text-6xl">
                Command the colony.
                <span className="block bg-gradient-to-r from-cyan-200 via-sky-300 to-violet-300 bg-clip-text text-transparent">
                  Protect the capital.
                </span>
              </h1>

              <p className="mt-5 max-w-2xl text-sm leading-7 text-slate-300 sm:text-base">
                Real market intelligence, simulated capital and cost-aware agent lifecycle
                accounting before live execution is unlocked.
              </p>
            </div>

            <div className="glass-card safety-glass p-5">
              <div className="mini-glass-glow" aria-hidden="true" />
              <div className="mb-5 flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-[0.18em] text-violet-300">
                  Safety layer
                </p>
                <span className="flex h-8 w-8 items-center justify-center rounded-xl border border-violet-300/15 bg-violet-400/10 text-violet-200">
                  <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" aria-hidden="true">
                    <path
                      d="M12 3 5 6v5c0 4.8 2.8 8.1 7 10 4.2-1.9 7-5.2 7-10V6l-7-3Z"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      strokeLinejoin="round"
                    />
                    <path
                      d="m9.5 12 1.6 1.6 3.7-4"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </span>
              </div>

              <div className="space-y-3">
                <div className="detail-row">
                  <span>Capital exposure</span>
                  <strong>Simulated</strong>
                </div>
                <div className="detail-row">
                  <span>Risk guard</span>
                  <strong>Foundation</strong>
                </div>
                <div className="detail-row">
                  <span>Live execution</span>
                  <strong className="text-violet-200">Locked</strong>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="mt-6">
          <div className="mb-4 flex items-end justify-between gap-4 px-1">
            <div>
              <p className="eyebrow">System architecture</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Core modules
              </h2>
            </div>
            <p className="hidden text-xs text-slate-300 sm:block">6 modules</p>
          </div>

          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {modules.map((module, index) => (
              <article key={module.name} className="glass-card group p-5">
                <div className="mb-8 flex items-start justify-between gap-4">
                  <span className="module-code">{module.code}</span>
                  <span className={"status-pill " + statusStyles[module.status]}>
                    {module.status}
                  </span>
                </div>

                <p className="text-lg font-semibold tracking-tight text-white">
                  {module.name}
                </p>
                <p className="mt-2 min-h-10 text-sm leading-5 text-slate-300">
                  {module.description}
                </p>

                <div className="mt-5 h-px bg-gradient-to-r from-white/10 via-white/[0.04] to-transparent" />
                <div className="mt-4 flex items-center justify-between text-[11px] uppercase tracking-[0.14em] text-slate-600">
                  <span>Module 0{index + 1}</span>
                  <span className="transition group-hover:text-cyan-300">System</span>
                </div>
              </article>
            ))}
          </div>
        </section>

        <section className="mt-6 grid gap-6 lg:grid-cols-[1.2fr_0.8fr]">
          <div className="glass-panel p-6">
            <div className="mb-6">
              <p className="eyebrow">Lifecycle controls</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Trading policy
              </h2>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="metric-card">
                <p className="metric-label">Death threshold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">50%</p>
                  <span className="metric-tag">Net equity</span>
                </div>
              </div>
              <div className="metric-card">
                <p className="metric-label">Clone threshold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">300%</p>
                  <span className="metric-tag">Net equity</span>
                </div>
              </div>
              <div className="metric-card">
                <p className="metric-label">Day max hold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">18h</p>
                  <span className="metric-tag">Position</span>
                </div>
              </div>
              <div className="metric-card">
                <p className="metric-label">Swing max hold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">72h</p>
                  <span className="metric-tag">Position</span>
                </div>
              </div>
            </div>
          </div>

          <div className="glass-panel p-6">
            <div className="mb-6">
              <p className="eyebrow">Execution gates</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Environments
              </h2>
            </div>

            <div className="space-y-3">
              <article className="environment-row">
                <span className="environment-icon border-white/10 bg-white/[0.04] text-slate-300">
                  B
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">Backtest</p>
                  <p className="mt-0.5 text-xs text-slate-300">Historical simulation</p>
                </div>
                <span className="text-[11px] font-medium text-slate-300">Available</span>
              </article>

              <article className="environment-row border-amber-300/15 bg-amber-300/[0.05]">
                <span className="environment-icon border-amber-300/20 bg-amber-300/10 text-amber-200">
                  P
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">Paper</p>
                  <p className="mt-0.5 text-xs text-slate-300">Live signals, simulated money</p>
                </div>
                <span className="flex items-center gap-1.5 text-[11px] font-medium text-amber-200">
                  <span className="status-dot status-dot-amber" />
                  Active
                </span>
              </article>

              <article className="environment-row border-violet-300/10 bg-violet-300/[0.04]">
                <span className="environment-icon border-violet-300/15 bg-violet-300/10 text-violet-200">
                  L
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">Live</p>
                  <p className="mt-0.5 text-xs text-slate-300">Real-capital execution</p>
                </div>
                <span className="text-[11px] font-medium text-violet-300">Locked</span>
              </article>
            </div>
          </div>
        </section>
      </div>
    </main>
  );
}
