"use client";

import { type ReactNode, useState, useEffect, useRef, createContext, useContext } from "react";
import { useRouter } from "next/navigation";
import { PanelsProvider, usePanels, type PanelId } from "./panels-context";
import { LanguageProvider, useLang } from "@/app/i18n/context";
import { useT } from "@/app/i18n/useT";
import { logout } from "@/app/actions";
import {
  ConsolidatedDashboard,
  type ConsolidatedHandle,
  type SectionId,
} from "./consolidated-dashboard";

// Legacy deep-link / menu view ids map onto the consolidated section ids.
type DashboardView = "overview" | "research" | "chart" | "accuracy" | "quant" | "decisions";

function viewToSection(view: DashboardView): SectionId {
  switch (view) {
    case "accuracy":
    case "decisions":
      return "signals";
    case "quant":
      return "market";
    case "research":
      return "research";
    case "chart":
      return "chart";
    default:
      return "overview";
  }
}

type DashboardNavContextType = { navigate: (view: DashboardView) => void; activeView: string };
const DashboardNavContext = createContext<DashboardNavContextType>({ navigate: () => {}, activeView: "overview" });
export function useDashboardNav() { return useContext(DashboardNavContext); }

type DashboardViewShellProps = {
  /** Consolidated stacked sections. */
  overview: ReactNode;
  market: ReactNode;
  signals: ReactNode;
  chart: ReactNode;
  research: ReactNode;
  system: ReactNode;
  sidebar?: ReactNode;
  panels?: ReactNode;
  headerLeft: ReactNode;
  headerRight: ReactNode;
  statusBar?: ReactNode;
  initialView?: DashboardView;
};

function ShellInner({
  overview,
  market,
  signals,
  chart,
  research,
  system,
  sidebar,
  panels,
  headerLeft,
  headerRight,
  statusBar,
  initialView = "overview",
}: DashboardViewShellProps) {
  const router = useRouter();
  const consolidatedRef = useRef<ConsolidatedHandle>(null);
  const [activeView, setActiveView] = useState<DashboardView>(initialView);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [researchNavOpen, setResearchNavOpen] = useState(false);
  const [researchTab, setResearchTab] = useState("walk-forward");
  const [isTauri, setIsTauri] = useState(false);
  const t = useT();
  const { lang, setLang } = useLang();
  const { open: openPanel } = usePanels();

  // Tauri desktop detection: flush header + listen for menu events
  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    document.body.classList.add("tauri-desktop");
    setIsTauri(true);
    const unlisteners: (() => void)[] = [];
    import("@tauri-apps/api/event").then(({ listen }) => {
      listen("menu-logout", () => { logout(); })
        .then((fn) => unlisteners.push(fn))
        .catch((e) => console.warn("Tauri menu-logout:", e));

      listen<string>("menu-navigate", (e) => {
        const tab = e.payload.replace("research:", "");
        navigateToResearchTab(tab);
      })
        .then((fn) => unlisteners.push(fn))
        .catch((e) => console.warn("Tauri menu-navigate:", e));

      listen<string>("menu-panel", (e) => {
        openPanel(e.payload as PanelId);
      })
        .then((fn) => unlisteners.push(fn))
        .catch((e) => console.warn("Tauri menu-panel:", e));

      listen<string>("menu-view", (e) => {
        // "agents" view was removed — fall back to overview instead of crashing.
        const target = e.payload === "agents" ? "overview" : (e.payload as DashboardView);
        navigate(target);
      })
        .then((fn) => unlisteners.push(fn))
        .catch((e) => console.warn("Tauri menu-view:", e));

      listen<string>("menu-language", (e) => {
        setLang(e.payload as "sv" | "en");
      })
        .then((fn) => unlisteners.push(fn))
        .catch((e) => console.warn("Tauri menu-language:", e));
    });
    return () => { unlisteners.forEach((fn) => fn()); };
  }, []);

  function navigate(view: DashboardView) {
    setActiveView(view);
    setMobileMenuOpen(false);
    consolidatedRef.current?.goToSection(viewToSection(view));
    const url = view === "overview" ? "/dashboard" : `/dashboard?view=${view}`;
    router.replace(url, { scroll: false });
  }

  function navigateToResearchTab(tab: string) {
    setActiveView("research");
    setResearchTab(tab);
    setMobileMenuOpen(false);
    consolidatedRef.current?.goToSection("research");
    router.replace(`/dashboard?view=research&tab=${tab}`, { scroll: false });
  }

  return (
    <DashboardNavContext.Provider value={{ navigate, activeView }}>
    <div className="flex min-h-screen flex-col">
      <header className={`tauri-header mb-0 overflow-hidden${isTauri ? "" : " border-b border-slate-200 bg-slate-50"}`}>
        {/* Top row: brand + nav + right */}
        <div className="relative flex items-center px-4 py-3 sm:gap-3 sm:px-5">
          {/* Mobile sidebar toggle — left side */}
          <button
            type="button"
            onClick={() => setResearchNavOpen((v) => !v)}
            aria-label={researchNavOpen ? t.sidebar.closePanel : t.nav.research}
            className={`flex sm:hidden items-center justify-center h-9 w-9 shrink-0 rounded-xl border transition-all ${
              researchNavOpen
                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                : "border-slate-200 bg-white text-slate-600 hover:text-slate-900"
            }`}
          >
            <svg viewBox="0 0 16 16" className={`h-3.5 w-3.5 transition-transform duration-200 ${researchNavOpen ? "rotate-180" : ""}`} fill="none">
              <path d="M6 4l4 4-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>

          {/* Mobile: logo absolutely centered */}
          <div className="pointer-events-none absolute inset-x-0 flex justify-center sm:hidden">
            <div className="pointer-events-auto flex items-center gap-2.5">{headerLeft}</div>
          </div>

          {/* Tauri: system panel indicator portal slot — centered between logo and Paper mode */}
          <div id="tauri-header-indicators" className="pointer-events-none absolute inset-0 flex items-center justify-center" />
          {/* Desktop: logo left */}
          <div className="hidden min-w-0 flex-1 items-center gap-2.5 sm:flex">
            {headerLeft}
          </div>

          <nav
            className="hidden sm:flex items-center gap-1 rounded-full border border-slate-200 bg-white p-1"
            aria-label="Dashboard sections"
          >
            {!isTauri && (
              <button
                type="button"
                onClick={() => navigate("overview")}
                aria-pressed={activeView === "overview"}
                className={
                  "flex items-center gap-2 rounded-full px-4 py-2 text-sm font-medium transition-all " +
                  (activeView === "overview"
                    ? "bg-emerald-50 text-emerald-700"
                    : "text-slate-600 hover:bg-slate-50 hover:text-slate-900")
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
            )}

            {!isTauri && (
              <button
                type="button"
                onClick={() => navigate("chart")}
                aria-pressed={activeView === "chart"}
                className={
                  "flex items-center gap-2 rounded-full px-4 py-2 text-sm font-medium transition-all " +
                  (activeView === "chart"
                    ? "bg-emerald-50 text-emerald-700"
                    : "text-slate-600 hover:bg-slate-50 hover:text-slate-900")
                }
              >
                <svg width="13" height="13" viewBox="0 0 13 13" fill="none" aria-hidden="true">
                  <path d="M1 9.5l2.3-2.2 2 1.2 2.2-4 1.8 1.2L12 2.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                  <path d="M1 11.5h11" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" opacity=".55" />
                </svg>
                {t.nav.chart}
              </button>
            )}
          </nav>

          <div className="tauri-header-right ml-auto flex items-center gap-2 sm:ml-0 sm:flex-1 sm:justify-end">
            {/* Hamburger — mobile only */}
            <button
              type="button"
              onClick={() => setMobileMenuOpen((o) => !o)}
              className="flex sm:hidden items-center justify-center h-9 w-9 rounded-xl border border-slate-200 bg-white text-slate-600 transition hover:text-slate-900"
              aria-label="Open menu"
            >
              {mobileMenuOpen ? (
                <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                  <path d="M2 2l10 10M12 2L2 12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                </svg>
              ) : (
                <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                  <path d="M2 4h10M2 7h10M2 10h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                </svg>
              )}
            </button>
            {!isTauri && (
              <div className="hidden sm:block"><div className="status-pill">
                <button
                  onClick={() => setLang("sv")}
                  title="Svenska"
                  className={"transition-colors " + (lang === "sv" ? "text-emerald-700" : "text-slate-500 hover:text-slate-900")}
                >
                  SV
                </button>
                <span className="h-3 w-px bg-slate-200" />
                <button
                  onClick={() => setLang("en")}
                  title="English"
                  className={"transition-colors " + (lang === "en" ? "text-emerald-700" : "text-slate-500 hover:text-slate-900")}
                >
                  EN
                </button>
              </div></div>
            )}
            <div className="hidden sm:block">{headerRight}</div>
          </div>
        </div>

        {/* Inset groove divider — 3D instrument-panel effect */}
        {statusBar && (
          <>
            <div className="h-px bg-slate-200" />
            <div className="flex w-full items-center gap-2 px-4 py-2.5">
              {statusBar}
            </div>
          </>
        )}
      </header>

      {/* Mobile nav drawer — slides in from right */}
      <div
        className={
          "fixed inset-0 z-50 sm:hidden transition-all duration-300 " +
          (mobileMenuOpen ? "pointer-events-auto" : "pointer-events-none")
        }
        onClick={() => setMobileMenuOpen(false)}
      >
          {/* Backdrop */}
          <div className={
            "absolute inset-0 bg-black/50 backdrop-blur-sm transition-opacity duration-300 " +
            (mobileMenuOpen ? "opacity-100" : "opacity-0")
          } />

          {/* Panel */}
          <div
            className={
              "absolute right-0 top-0 h-full w-72 border-l border-slate-200 bg-white backdrop-blur-xl transition-transform duration-300 ease-out " +
              (mobileMenuOpen ? "translate-x-0" : "translate-x-full")
            }
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header row */}
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <span className="text-xs font-semibold uppercase tracking-widest text-slate-500">Navigation</span>
              <button
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                className="flex h-7 w-7 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:text-slate-900 transition"
              >
                <svg width="12" height="12" viewBox="0 0 14 14" fill="none">
                  <path d="M2 2l10 10M12 2L2 12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                </svg>
              </button>
            </div>

            {/* Nav items */}
            <div className="py-2">
              {(
                [
                  { view: "overview" as DashboardView, label: t.nav.overview, activeColor: "bg-emerald-50 text-emerald-700",
                    icon: <svg width="15" height="15" viewBox="0 0 13 13" fill="none"><rect x="1" y="1" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" /><rect x="7.5" y="1" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" /><rect x="1" y="7.5" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" /><rect x="7.5" y="7.5" width="4.5" height="4.5" rx="1.2" stroke="currentColor" strokeWidth="1.3" /></svg> },
                  { view: "chart" as DashboardView, label: t.nav.chart, activeColor: "bg-emerald-50 text-emerald-700",
                    icon: <svg width="15" height="15" viewBox="0 0 13 13" fill="none"><path d="M1 9.5l2.3-2.2 2 1.2 2.2-4 1.8 1.2L12 2.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" /><path d="M1 11.5h11" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" opacity=".55" /></svg> },
                ] as const
              ).map((item) => (
                <button
                  key={item.view}
                  type="button"
                  onClick={() => navigate(item.view)}
                  className={
                    "flex w-full items-center gap-3.5 px-5 py-3 text-sm font-medium transition " +
                    (activeView === item.view ? item.activeColor : "text-slate-600 hover:text-slate-900")
                  }
                >
                  {item.icon}
                  {item.label}
                  {activeView === item.view && (
                    <span className="ml-auto h-1.5 w-1.5 rounded-full bg-current" />
                  )}
                </button>
              ))}

            </div>

            {/* Sign out */}
            <div className="px-3 pt-1 pb-2">
              <form action={logout}>
                <button
                  type="submit"
                  className="flex w-full items-center gap-3.5 rounded-xl px-4 py-3 text-sm font-medium text-slate-600 transition hover:bg-rose-50 hover:text-rose-600"
                >
                  <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
                    <path d="M9 2H3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h6M11 10l3-3-3-3M14 7H6" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  {t.overview.signOut}
                </button>
              </form>
            </div>

            {/* Language */}
            <div className="absolute bottom-0 left-0 right-0 flex items-center gap-3 border-t border-slate-200 px-5 py-4">
              <span className="text-xs uppercase tracking-widest text-slate-500">Lang</span>
              <button onClick={() => setLang("sv")} className={"text-xs font-medium transition " + (lang === "sv" ? "text-emerald-700" : "text-slate-500 hover:text-slate-900")}>SV</button>
              <span className="text-slate-400">·</span>
              <button onClick={() => setLang("en")} className={"text-xs font-medium transition " + (lang === "en" ? "text-emerald-700" : "text-slate-500 hover:text-slate-900")}>EN</button>
            </div>
          </div>
        </div>
      {/* end mobile drawer */}

      {/* Mobile system bar portal target — sits in document flow below header */}
      <div id="mobile-system-bar" className="sm:hidden" />

      <div className="tauri-content-row flex min-h-0 flex-1 gap-0">
        {/* Left Research Sidebar — hidden in Tauri (uses native menu instead) */}
        <aside
          className={`flex shrink-0 flex-col border-r border-slate-200 transition-[width] duration-200 overflow-hidden ${isTauri ? "hidden" : researchNavOpen ? "w-56" : "w-0 sm:w-10"}`}
          style={{ background: "linear-gradient(180deg, #f2f7f3 0%, #ffffff 100%)" }}
        >
          {researchNavOpen ? (
            <div className="flex h-full w-full flex-col py-4">
              <div className="flex items-center justify-between px-4 pb-2">
                <p className="text-xs font-semibold uppercase tracking-[0.15em] text-slate-500">{t.nav.research}</p>
                <button
                  type="button"
                  onClick={() => setResearchNavOpen(false)}
                  title={t.sidebar.closePanel}
                  className="flex h-5 w-5 items-center justify-center text-slate-500 hover:text-slate-900 transition-all"
                >
                  <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none">
                    <path d="M10 4L6 8l4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
              </div>
              <nav className="space-y-0.5 px-2 pt-3">
                {[
                  {
                    id: "walk-forward",
                    label: t.research.tabs.walkForward,
                    icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><path d="M2 13l4-4 3 2.5 4.5-6 2 1.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/><path d="M13.5 5.5l2.5-1v3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/></svg>,
                  },
                  {
                    id: "experiments",
                    label: t.research.tabs.experiments,
                    icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><path d="M7 2v5.5L3.5 14a1 1 0 0 0 .87 1.5h9.26A1 1 0 0 0 14.5 14L11 7.5V2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/><path d="M6.5 2h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/></svg>,
                  },
                  {
                    id: "challengers",
                    label: t.research.tabs.challengers,
                    icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><path d="M9 2l1.5 4.5H15l-3.7 2.7 1.4 4.3L9 11l-3.7 2.5 1.4-4.3L3 6.5h4.5L9 2z" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/></svg>,
                  },
                  {
                    id: "analysis",
                    label: t.research.tabs.analysis,
                    icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><rect x="2" y="10" width="3.5" height="6" rx="1" stroke="currentColor" strokeWidth="1.4"/><rect x="7.25" y="6" width="3.5" height="10" rx="1" stroke="currentColor" strokeWidth="1.4"/><rect x="12.5" y="2" width="3.5" height="14" rx="1" stroke="currentColor" strokeWidth="1.4"/></svg>,
                  },
                  {
                    id: "learning",
                    label: t.research.tabs.learning,
                    icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><path d="M3 13.5V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v9.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/><path d="M3 13.5A1.5 1.5 0 0 0 4.5 15H15" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/><path d="M6.5 7h5M6.5 10h3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/></svg>,
                  },
                  {
                    id: "capabilities",
                    label: t.research.tabs.capabilities,
                    icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><path d="M9 2.5v2M9 13.5v2M2.5 9h2M13.5 9h2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/><circle cx="9" cy="9" r="3.25" stroke="currentColor" strokeWidth="1.4"/><path d="M4.4 4.4l1.4 1.4M12.2 12.2l1.4 1.4M13.6 4.4l-1.4 1.4M5.8 12.2l-1.4 1.4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/></svg>,
                  },
                ].map((item) => {
                  const isActive = activeView === "research" && researchTab === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => navigateToResearchTab(item.id)}
                      className={
                        "flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-medium transition-all " +
                        (isActive
                          ? "bg-emerald-50 text-emerald-700"
                          : "text-slate-600 hover:bg-slate-50 hover:text-slate-900")
                      }
                    >
                      {item.icon}
                      <span>{item.label}</span>
                    </button>
                  );
                })}

                <div className="mx-1 my-2 border-t border-slate-200" />

                {(
                  [
                    {
                      id: "accuracy" as const,
                      label: t.sidebar.tipAccuracy,
                      icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><path d="M2.5 13.5l4-4.5 3 3 4-5.5 2 1.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/></svg>,
                    },
                    {
                      id: "quant" as const,
                      label: t.sidebar.tipQuant,
                      icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><rect x="2" y="10" width="3.5" height="6" rx="1" stroke="currentColor" strokeWidth="1.4"/><rect x="7.25" y="6" width="3.5" height="10" rx="1" stroke="currentColor" strokeWidth="1.4"/><rect x="12.5" y="2" width="3.5" height="14" rx="1" stroke="currentColor" strokeWidth="1.4"/></svg>,
                    },
                    {
                      id: "decisions" as const,
                      label: t.sidebar.tipDecisions,
                      icon: <svg viewBox="0 0 18 18" fill="none" className="h-[17px] w-[17px] shrink-0" aria-hidden="true"><path d="M3 5h12M3 9h8M3 13h6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/><path d="M13.5 11.5l2.5 2.5-2.5 2.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round"/></svg>,
                    },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => navigate(item.id)}
                    className={
                      "flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-medium transition-all " +
                      (activeView === item.id
                        ? "bg-emerald-50 text-emerald-700"
                        : "text-slate-600 hover:bg-slate-50 hover:text-slate-900")
                    }
                  >
                    {item.icon}
                    <span>{item.label}</span>
                  </button>
                ))}
              </nav>
            </div>
          ) : (
            <div className="flex w-full flex-col items-center gap-2.5 pt-4">
              <button
                type="button"
                onClick={() => setResearchNavOpen(true)}
                title={t.nav.research}
                className="flex h-8 w-8 items-center justify-center text-slate-500 hover:text-slate-900 transition-all"
              >
                <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                  <path d="M6 4l4 4-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>

              <div className="mx-2 w-5 border-t border-slate-200" />

              <button
                type="button"
                title={t.sidebar.tipAccuracy}
                onClick={() => navigate("accuracy")}
                className={`flex h-6 w-6 items-center justify-center transition-all ${activeView === "accuracy" ? "text-emerald-700" : "text-slate-500 hover:text-slate-900"}`}
              >
                <svg viewBox="0 0 18 18" fill="none" className="h-3.5 w-3.5" aria-hidden="true">
                  <path d="M2.5 13.5l4-4.5 3 3 4-5.5 2 1.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              </button>

              <button
                type="button"
                title={t.sidebar.tipQuant}
                onClick={() => navigate("quant")}
                className={`flex h-6 w-6 items-center justify-center transition-all ${activeView === "quant" ? "text-emerald-700" : "text-slate-500 hover:text-slate-900"}`}
              >
                <svg viewBox="0 0 18 18" fill="none" className="h-3.5 w-3.5" aria-hidden="true">
                  <rect x="2" y="10" width="3.5" height="6" rx="1" stroke="currentColor" strokeWidth="1.4"/>
                  <rect x="7.25" y="6" width="3.5" height="10" rx="1" stroke="currentColor" strokeWidth="1.4"/>
                  <rect x="12.5" y="2" width="3.5" height="14" rx="1" stroke="currentColor" strokeWidth="1.4"/>
                </svg>
              </button>

              <button
                type="button"
                title={t.sidebar.tipDecisions}
                onClick={() => navigate("decisions")}
                className={`flex h-6 w-6 items-center justify-center transition-all ${activeView === "decisions" ? "text-emerald-700" : "text-slate-500 hover:text-slate-900"}`}
              >
                <svg viewBox="0 0 18 18" fill="none" className="h-3.5 w-3.5" aria-hidden="true">
                  <path d="M3 5h12M3 9h8M3 13h6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
                  <path d="M13.5 11.5l2.5 2.5-2.5 2.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              </button>
            </div>
          )}
        </aside>

        <div className="flex-1 min-w-0 px-4 pt-4 pb-12 sm:pb-6">
          <ConsolidatedDashboard
            ref={consolidatedRef}
            initialSection={viewToSection(initialView)}
            sections={{ overview, market, signals, chart, research, system }}
          />
        </div>
        {sidebar}
      </div>
      {panels}
    </div>
    </DashboardNavContext.Provider>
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
