"use client";

import {
  type ReactNode,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  forwardRef,
} from "react";

import { useT } from "@/app/i18n/useT";
import { useLang } from "@/app/i18n/context";

export type SectionId =
  | "overview"
  | "market"
  | "signals"
  | "chart"
  | "research"
  | "system";

export type ConsolidatedHandle = {
  /** Scroll to a section and mark it active (used by header nav + deep-link). */
  goToSection: (id: SectionId) => void;
};

type SectionNodes = {
  overview: ReactNode;
  market: ReactNode;
  signals: ReactNode;
  chart: ReactNode;
  research: ReactNode;
  system: ReactNode;
};

type ConsolidatedDashboardProps = {
  sections: SectionNodes;
  /** Section to scroll to on first mount (from the ?view= deep-link). */
  initialSection?: SectionId;
};

/** Heavy sections are only mounted once scrolled into view or activated. */
const LAZY_SECTIONS: ReadonlySet<SectionId> = new Set<SectionId>(["chart", "research"]);

function ConsolidatedDashboardInner(
  { sections, initialSection = "overview" }: ConsolidatedDashboardProps,
  ref: React.Ref<ConsolidatedHandle>,
) {
  const t = useT();
  const { lang } = useLang();

  const sectionDefs = useMemo(
    () =>
      [
        { id: "overview" as const, label: t.nav.overview },
        { id: "market" as const, label: lang === "sv" ? "Marknad" : "Market" },
        { id: "signals" as const, label: lang === "sv" ? "Signaler" : "Signals" },
        { id: "chart" as const, label: t.nav.chart },
        { id: "research" as const, label: t.nav.research },
        { id: "system" as const, label: t.sidebar.system },
      ],
    [t, lang],
  );

  const [active, setActive] = useState<SectionId>(initialSection);
  // Sections that have been mounted (lazy ones start unmounted unless they are the initial section).
  const [mounted, setMounted] = useState<Set<SectionId>>(() => {
    const init = new Set<SectionId>();
    for (const def of ["overview", "market", "signals", "chart", "research", "system"] as SectionId[]) {
      if (!LAZY_SECTIONS.has(def)) init.add(def);
    }
    init.add(initialSection);
    return init;
  });

  const ensureMounted = useCallback((id: SectionId) => {
    setMounted((prev) => {
      if (prev.has(id)) return prev;
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  }, []);

  const scrollLockRef = useRef(false);

  const goToSection = useCallback(
    (id: SectionId) => {
      ensureMounted(id);
      setActive(id);
      // Lock scroll-spy briefly so the smooth scroll doesn't fight the observer.
      scrollLockRef.current = true;
      window.setTimeout(() => {
        scrollLockRef.current = false;
      }, 700);
      // Defer so a freshly-mounted lazy section exists in the DOM before scrolling.
      requestAnimationFrame(() => {
        const el = document.getElementById(`section-${id}`);
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    },
    [ensureMounted],
  );

  useImperativeHandle(ref, () => ({ goToSection }), [goToSection]);

  // Scroll on first mount if a non-default initial section was requested (deep-link).
  const didInitialScroll = useRef(false);
  useEffect(() => {
    if (didInitialScroll.current) return;
    didInitialScroll.current = true;
    if (initialSection !== "overview") {
      goToSection(initialSection);
    }
  }, [initialSection, goToSection]);

  // IntersectionObserver: lazy-mount sections as they approach the viewport
  // and drive the active-highlight (scroll-spy).
  const observerRootRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const root = observerRootRef.current;
    if (!root) return;

    // Pre-mount observer: mount a lazy section a bit before it enters view.
    const preMountObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const id = entry.target.getAttribute("data-section-id") as SectionId | null;
            if (id) ensureMounted(id);
          }
        }
      },
      { root: null, rootMargin: "400px 0px", threshold: 0 },
    );

    // Active-highlight observer: section whose top is nearest the top wins.
    const spyObserver = new IntersectionObserver(
      (entries) => {
        if (scrollLockRef.current) return;
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
        if (visible.length > 0) {
          const id = visible[0].target.getAttribute("data-section-id") as SectionId | null;
          if (id) setActive(id);
        }
      },
      { root: null, rootMargin: "-20% 0px -70% 0px", threshold: [0, 0.1, 0.5] },
    );

    const anchors = root.querySelectorAll<HTMLElement>("[data-section-id]");
    anchors.forEach((a) => {
      preMountObserver.observe(a);
      spyObserver.observe(a);
    });

    return () => {
      preMountObserver.disconnect();
      spyObserver.disconnect();
    };
  }, [ensureMounted]);

  return (
    <div className="flex gap-6">
      {/* ---------- LEFT SECTION NAV (sticky, in-page anchors) ---------- */}
      <nav className="hidden w-48 shrink-0 lg:block" aria-label="Dashboard sections">
        <div className="sticky top-4">
          <p className="px-3 text-xs font-medium uppercase tracking-wide text-slate-500">
            {lang === "sv" ? "Sektioner" : "Sections"}
          </p>
          <ol className="mt-3 space-y-1">
            {sectionDefs.map((s, i) => {
              const on = active === s.id;
              return (
                <li key={s.id}>
                  <button
                    type="button"
                    onClick={() => goToSection(s.id)}
                    aria-current={on ? "true" : undefined}
                    className={
                      "flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm transition-colors " +
                      (on
                        ? "bg-emerald-50 font-semibold text-emerald-700"
                        : "font-normal text-slate-600 hover:bg-slate-50 hover:text-slate-900")
                    }
                  >
                    <span
                      className={
                        "inline-flex h-5 w-5 items-center justify-center rounded-md text-xs tabular-nums " +
                        (on ? "bg-emerald-600 text-white" : "bg-slate-100 text-slate-400")
                      }
                    >
                      {i + 1}
                    </span>
                    {s.label}
                  </button>
                </li>
              );
            })}
          </ol>
        </div>
      </nav>

      {/* ---------- STACKED CONTENT SECTIONS ---------- */}
      <div ref={observerRootRef} className="min-w-0 flex-1 space-y-10">
        {sectionDefs.map((s) => (
          <section
            key={s.id}
            id={`section-${s.id}`}
            data-section-id={s.id}
            data-dashboard-view={s.id}
            className="scroll-mt-4"
          >
            <h2 className="mb-4 text-lg font-semibold tracking-tight text-slate-800">
              {s.label}
            </h2>
            {mounted.has(s.id) ? (
              <div>{sections[s.id]}</div>
            ) : (
              <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-400">
                {lang === "sv" ? "Laddar…" : "Loading…"}
              </div>
            )}
          </section>
        ))}
      </div>
    </div>
  );
}

export const ConsolidatedDashboard = forwardRef<ConsolidatedHandle, ConsolidatedDashboardProps>(
  ConsolidatedDashboardInner,
);
ConsolidatedDashboard.displayName = "ConsolidatedDashboard";
