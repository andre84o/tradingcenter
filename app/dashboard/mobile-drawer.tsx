"use client";

// Shared slide-in drawer + header trigger for the mobile dashboard menus.
// The section menu slides in from the left (trigger far left in the header),
// the main/system menu from the right (hamburger far right in the header).

import { type ReactNode, useEffect, useRef } from "react";

import { useT } from "@/app/i18n/useT";
import { SAGE } from "./sage-ui";

export function MobileDrawer({
  open,
  onClose,
  side,
  title,
  className = "",
  children,
  footer,
}: {
  open: boolean;
  onClose: () => void;
  side: "left" | "right";
  title: ReactNode;
  /** Visibility / width overrides for the overlay wrapper. */
  className?: string;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const t = useT();
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    document.addEventListener("keydown", onKeyDown);
    panelRef.current?.focus();
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  const left = side === "left";

  return (
    <div
      className={`fixed inset-0 z-50 ${open ? "pointer-events-auto" : "pointer-events-none"} ${className}`}
      aria-hidden={!open}
      inert={!open}
    >
      <div
        className={`absolute inset-0 bg-slate-900/25 backdrop-blur-[2px] transition-opacity duration-300 ${open ? "opacity-100" : "opacity-0"}`}
        onClick={onClose}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        tabIndex={-1}
        className={`absolute top-0 flex h-full w-[86%] max-w-sm flex-col bg-white shadow-2xl outline-none transition-transform duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] ${
          left
            ? `left-0 rounded-r-3xl border-r ${open ? "translate-x-0" : "-translate-x-full"}`
            : `right-0 rounded-l-3xl border-l ${open ? "translate-x-0" : "translate-x-full"}`
        }`}
        style={{ borderColor: SAGE.BORDER }}
      >
        <div
          className="flex items-center justify-between gap-3 border-b px-5 pb-4 pt-[max(1rem,env(safe-area-inset-top))]"
          style={{ borderColor: SAGE.BORDER }}
        >
          <span className="text-xs font-semibold uppercase tracking-widest text-slate-500">{title}</span>
          <button
            type="button"
            onClick={onClose}
            aria-label={t.sidebar.closeMenu}
            className="flex h-9 w-9 items-center justify-center rounded-xl text-slate-500 transition hover:bg-slate-100 hover:text-slate-800 active:scale-95"
          >
            <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>
        <div className="sage-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-3">{children}</div>
        {footer && (
          <div
            className="border-t px-5 pt-4 pb-[max(1rem,env(safe-area-inset-bottom))]"
            style={{ borderColor: SAGE.BORDER }}
          >
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

/** Square header button used for both mobile menu triggers. */
export function MobileMenuButton({
  open,
  onClick,
  label,
  icon,
  badge,
}: {
  open: boolean;
  onClick: () => void;
  label: string;
  icon: "hamburger" | "sections";
  /** Optional status dot class shown in the button's corner. */
  badge?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      aria-expanded={open}
      title={label}
      className="relative flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border transition hover:bg-slate-50 active:scale-95"
      style={{ borderColor: SAGE.BORDER, background: "#fff", color: "#334155" }}
    >
      {icon === "hamburger" ? (
        <span className="relative block h-3.5 w-[18px]" aria-hidden>
          <span
            className={`absolute left-0 block h-[2px] w-full rounded-full bg-current transition-all duration-300 ${open ? "top-1/2 -translate-y-1/2 rotate-45" : "top-0"}`}
          />
          <span
            className={`absolute left-0 top-1/2 block h-[2px] w-full -translate-y-1/2 rounded-full bg-current transition-opacity duration-200 ${open ? "opacity-0" : "opacity-100"}`}
          />
          <span
            className={`absolute left-0 block h-[2px] rounded-full bg-current transition-all duration-300 ${open ? "top-1/2 w-full -translate-y-1/2 -rotate-45" : "bottom-0 w-2/3"}`}
          />
        </span>
      ) : (
        <svg viewBox="0 0 20 20" className="h-[18px] w-[18px]" fill="none" aria-hidden>
          <rect x="2.5" y="3" width="15" height="14" rx="3" stroke="currentColor" strokeWidth="1.6" />
          <path d="M7.5 3v14" stroke="currentColor" strokeWidth="1.6" />
          <path d="M10.5 7.5h4M10.5 10h4M10.5 12.5h2.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      )}
      {badge && (
        <span className={`absolute right-1.5 top-1.5 h-2 w-2 rounded-full ring-2 ring-white ${badge}`} aria-hidden />
      )}
    </button>
  );
}
