"use client";

import { createElement, useEffect, useState } from "react";

/**
 * Open/closed tile state, remembered per browser in localStorage under
 * ``storageKey``. Closed tiles show only their header. Open by default.
 */
export function usePersistentOpen(storageKey: string) {
  const [open, setOpen] = useState(true);
  useEffect(() => {
    try {
      if (localStorage.getItem(storageKey) === "0") setOpen(false);
    } catch {
      /* storage unavailable: stay open */
    }
  }, [storageKey]);
  const toggle = () =>
    setOpen((value) => {
      const next = !value;
      try {
        localStorage.setItem(storageKey, next ? "1" : "0");
      } catch {
        /* storage unavailable: the toggle still works for this visit */
      }
      return next;
    });
  return [open, toggle] as const;
}

/** Chevron next to a collapsible tile title: up when open, down when closed. */
export function CollapseChevron({ open }: { open: boolean }) {
  return createElement(
    "svg",
    {
      viewBox: "0 0 16 16",
      className: `h-4 w-4 text-slate-500 transition-transform ${open ? "rotate-180" : ""}`,
      fill: "none",
      "aria-hidden": true,
    },
    createElement("path", {
      d: "M4 6l4 4 4-4",
      stroke: "currentColor",
      strokeWidth: "1.6",
      strokeLinecap: "round",
      strokeLinejoin: "round",
    }),
  );
}
