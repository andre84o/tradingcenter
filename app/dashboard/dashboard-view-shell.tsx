"use client";

import { type ReactNode, useState } from "react";
import { useRouter } from "next/navigation";

type DashboardView = "overview" | "research" | "agents";

export function DashboardViewShell({
  children,
  research,
  agents,
  headerLeft,
  headerRight,
  initialView = "overview",
}: {
  children: ReactNode;
  research: ReactNode;
  agents: ReactNode;
  headerLeft: ReactNode;
  headerRight: ReactNode;
  initialView?: DashboardView;
}) {
  const router = useRouter();
  const [activeView, setActiveView] = useState<DashboardView>(initialView);

  function navigate(view: DashboardView) {
    setActiveView(view);
    const url = view === "overview" ? "/dashboard" : `/dashboard?view=${view}`;
    router.replace(url, { scroll: false });
  }

  return (
    <>
      <header className="glass-panel mb-6 flex items-center gap-3 px-3 py-2 sm:px-4">
        <div className="flex min-w-0 flex-1 items-center gap-2.5">
          {headerLeft}
        </div>

        <nav
          className="flex items-center gap-0.5 rounded-xl border border-white/[0.07] bg-black/20 p-0.5"
          aria-label="Dashboard sections"
        >
          <button
            type="button"
            onClick={() => navigate("overview")}
            aria-pressed={activeView === "overview"}
            className={
              "rounded-lg px-3.5 py-1.5 text-xs font-medium transition " +
              (activeView === "overview"
                ? "bg-white/[0.09] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                : "text-slate-200 hover:bg-white/[0.05] hover:text-white")
            }
          >
            Overview
          </button>

          <button
            type="button"
            onClick={() => navigate("research")}
            aria-pressed={activeView === "research"}
            className={
              "rounded-lg px-3.5 py-1.5 text-xs font-medium transition " +
              (activeView === "research"
                ? "bg-cyan-300/[0.10] text-cyan-100 shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                : "text-slate-200 hover:bg-white/[0.05] hover:text-white")
            }
          >
            Research Learning
          </button>

          <button
            type="button"
            onClick={() => navigate("agents")}
            aria-pressed={activeView === "agents"}
            className={
              "rounded-lg px-3.5 py-1.5 text-xs font-medium transition " +
              (activeView === "agents"
                ? "bg-violet-300/[0.10] text-violet-100 shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                : "text-slate-200 hover:bg-white/[0.05] hover:text-white")
            }
          >
            Agents
          </button>
        </nav>

        <div className="flex flex-1 justify-end items-center gap-2">
          {headerRight}
        </div>
      </header>

      {activeView === "overview" && (
        <div data-dashboard-view="overview">{children}</div>
      )}
      {activeView === "research" && (
        <div data-dashboard-view="research">{research}</div>
      )}
      {activeView === "agents" && (
        <div data-dashboard-view="agents">{agents}</div>
      )}
    </>
  );
}
