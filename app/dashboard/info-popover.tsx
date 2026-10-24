"use client";

// Click a figure to open its explanation (2026-10-25). A span (or div)
// trigger, so it also works inside a card header that is itself clickable;
// clicks on the trigger and in the portalled popup (which bubbles through
// React) are stopped so the card does not open.

import type { CSSProperties, ReactNode } from "react";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { SAGE } from "./sage-ui";

export function InfoPopover({
  title,
  text,
  as = "span",
  className = "",
  style,
  children,
}: {
  /** Popup heading, e.g. "DSR · 0.59". */
  title: string;
  /** The explanation. */
  text: string;
  as?: "span" | "div";
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
}) {
  return (
    <Popover>
      <PopoverTrigger
        nativeButton={false}
        render={as === "div" ? <div /> : <span />}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.stopPropagation()}
        className={`cursor-help ${className}`}
        style={style}
      >
        {children}
      </PopoverTrigger>
      <PopoverContent
        side="top"
        // Above the dashboard popups (z-[1000]) it may open inside.
        // (! because the positioner's own z-50 is not merged away).
        positionerClassName="z-[1100]!"
        onClick={(e) => e.stopPropagation()}
        className="w-64 rounded-lg border bg-white p-2.5 text-xs leading-relaxed text-slate-700 shadow-lg ring-0"
        style={{ borderColor: SAGE.BORDER }}
      >
        <span className="block font-semibold text-slate-800">{title}</span>
        <span className="block">{text}</span>
      </PopoverContent>
    </Popover>
  );
}
