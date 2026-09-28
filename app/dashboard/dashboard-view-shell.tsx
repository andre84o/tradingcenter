"use client";

import { type ReactNode, useState } from "react";

type DashboardView = "overview" | "research";

export function DashboardViewShell({
  children,
  research,
}: {
  children: ReactNode;
  research: ReactNode;
}) {
  const [activeView, setActiveView] = useState<DashboardView>("overview");

  return (
    <>
      <nav
        className="glass-panel mb-6 flex flex-wrap items-center gap-2 p-2"
        aria-label="Dashboard sections"
      >
        <button
          type="button"
          onClick={() => setActiveView("overview")}
          aria-pressed={activeView === "overview"}
          className={
            "rounded-xl px-4 py-2.5 text-sm font-medium transition " +
            (activeView === "overview"
              ? "bg-white/[0.09] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
              : "text-slate-400 hover:bg-white/[0.035] hover:text-slate-200")
          }
        >
          Overview
        </button>

        <button
          type="button"
          onClick={() => setActiveView("research")}
          aria-pressed={activeView === "research"}
          className={
            "rounded-xl px-4 py-2.5 text-sm font-medium transition " +
            (activeView === "research"
              ? "bg-cyan-300/[0.10] text-cyan-100 shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
              : "text-slate-400 hover:bg-white/[0.035] hover:text-slate-200")
          }
        >
          Research Learning
        </button>

        <div className="ml-auto hidden items-center gap-2 px-2 text-[11px] uppercase tracking-[0.12em] text-slate-500 sm:flex">
          <span className="status-dot bg-cyan-300" />
          Same dashboard session
        </div>
      </nav>

      {activeView === "overview" ? (
        <div data-dashboard-view="overview">{children}</div>
      ) : (
        <div data-dashboard-view="research">{research}</div>
      )}
    </>
  );
}
