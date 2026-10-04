"use client";

import { type ReactNode, useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { PanelsProvider } from "./panels-context";
import { LanguageProvider, useLang } from "@/app/i18n/context";
import { useT } from "@/app/i18n/useT";
import { logout } from "@/app/actions";

type DashboardView = "overview" | "research" | "agents" | "chart";

type DashboardViewShellProps = {
  children: ReactNode;
  research: ReactNode;
  agents: ReactNode;
  chart: ReactNode;
  sidebar?: ReactNode;
  panels?: ReactNode;
  headerLeft: ReactNode;
  headerRight: ReactNode;
  statusBar?: ReactNode;
  initialView?: DashboardView;
};

function ShellInner({
  children,
  research,
  agents,
  chart,
  sidebar,
  panels,
  headerLeft,
  headerRight,
  statusBar,
  initialView = "overview",
}: DashboardViewShellProps) {
  const router = useRouter();
  const [activeView, setActiveView] = useState<DashboardView>(initialView);
  const t = useT();
  const { lang, setLang } = useLang();

  // Tauri desktop detection: flush header + listen for logout
  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    document.body.classList.add("tauri-desktop");
    let unlisten: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen("menu-logout", () => { logout(); })
        .then((fn) => { unlisten = fn; })
        .catch((e) => { console.warn("Tauri event listen:", e); });
    });
    return () => { unlisten?.(); };
  }, []);

  function navigate(view: DashboardView) {
    setActiveView(view);
    const url = view === "overview" ? "/dashboard" : `/dashboard?view=${view}`;
    router.replace(url, { scroll: false });
  }

  return (
    <>
      <header className="tauri-header glass-panel mb-6 overflow-hidden">
        {/* Top row: brand + nav + right */}
        <div className="flex items-center gap-3 px-4 py-3 sm:px-5">
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            {headerLeft}
          </div>

          <nav
            className="flex items-center gap-1 rounded-2xl border border-white/[0.08] bg-black/25 p-1"
            aria-label="Dashboard sections"
          >
            <button
              type="button"
              onClick={() => navigate("overview")}
              aria-pressed={activeView === "overview"}
              className={
                "flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-medium transition-all " +
                (activeView === "overview"
                  ? "bg-white/[0.10] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.10)]"
                  : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-200")
              }
            >
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none" aria-hidden="true">
                <rect x="1" y="1" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
                <rect x="7.5" y="1" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
                <rect x="1" y="7.5" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
                <rect x="7.5" y="7.5" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
              </svg>
              {t.nav.overview}
            </button>

            <button
              type="button"
              onClick={() => navigate("research")}
              aria-pressed={activeView === "research"}
              className={
                "flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-medium transition-all " +
                (activeView === "research"
                  ? "bg-cyan-400/[0.12] text-cyan-100 shadow-[inset_0_1px_0_rgba(103,232,249,0.10)]"
                  : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-200")
              }
            >
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none" aria-hidden="true">
                <path d="M5 1.5h3M6.5 1.5v2M4 3.5c-1.5 1-2.5 3-1.5 5S5 11 6.5 11s3.5-1 4-2.5S9.5 4.5 8 3.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
                <path d="M4.5 8.5h4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
              </svg>
              {t.nav.research}
            </button>

            <button
              type="button"
              onClick={() => navigate("agents")}
              aria-pressed={activeView === "agents"}
              className={
                "flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-medium transition-all " +
                (activeView === "agents"
                  ? "bg-violet-400/[0.12] text-violet-100 shadow-[inset_0_1px_0_rgba(167,139,250,0.10)]"
                  : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-200")
              }
            >
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none" aria-hidden="true">
                <rect x="4" y="3" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
                <path d="M6.5 1v2M6.5 10v2M1 6.5h2M10 6.5h2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
                <circle cx="6.5" cy="6.5" r="1" fill="currentColor" />
              </svg>
              {t.nav.agents}
            </button>

            <button
              type="button"
              onClick={() => navigate("chart")}
              aria-pressed={activeView === "chart"}
              className={
                "flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-medium transition-all " +
                (activeView === "chart"
                  ? "bg-emerald-400/[0.12] text-emerald-100 shadow-[inset_0_1px_0_rgba(52,211,153,0.10)]"
                  : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-200")
              }
            >
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none" aria-hidden="true">
                <path d="M1 9.5l2.3-2.2 2 1.2 2.2-4 1.8 1.2L12 2.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                <path d="M1 11.5h11" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" opacity=".55" />
              </svg>
              {t.nav.chart}
            </button>
          </nav>

          <div className="tauri-header-right flex flex-1 justify-end items-center gap-2">
            <div className="status-pill">
              <button
                onClick={() => setLang("sv")}
                title="Svenska"
                className={"transition-colors " + (lang === "sv" ? "text-white" : "text-slate-500 hover:text-slate-300")}
              >
                SV
              </button>
              <span className="h-3 w-px bg-white/[0.15]" />
              <button
                onClick={() => setLang("en")}
                title="English"
                className={"transition-colors " + (lang === "en" ? "text-white" : "text-slate-500 hover:text-slate-300")}
              >
                EN
              </button>
            </div>
            {headerRight}
          </div>
        </div>

        {/* Inset groove divider — 3D instrument-panel effect */}
        {statusBar && (
          <>
            <div className="h-px bg-black/40 shadow-[0_1px_0_rgba(255,255,255,0.06)]" />
            <div className="flex w-full items-center gap-2 px-4 py-2.5">
              {statusBar}
            </div>
          </>
        )}
      </header>

      <div className="tauri-content-row flex min-h-0 flex-1 gap-0">
        <div className="flex-1 min-w-0 pr-4">
          {activeView === "overview" && (
            <div data-dashboard-view="overview">{children}</div>
          )}
          {activeView === "research" && (
            <div data-dashboard-view="research">{research}</div>
          )}
          {activeView === "agents" && (
            <div data-dashboard-view="agents">{agents}</div>
          )}
          {activeView === "chart" && (
            <div data-dashboard-view="chart">{chart}</div>
          )}
        </div>
        {sidebar}
      </div>
      {panels}
    </>
  );
}

export function DashboardViewShell(props: DashboardViewShellProps) {
  return (
    <LanguageProvider>
      <PanelsProvider>
        <ShellInner {...props} />
      </PanelsProvider>
    </LanguageProvider>
  );
}
