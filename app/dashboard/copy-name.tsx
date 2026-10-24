"use client";

// Click a strategy's name to copy it (2026-10-24): "Name #number · key".
// A span role="button", so it also works inside a card that is itself a
// <button>; the click is stopped so the card does not open. Only the name
// copies, the space beside it still opens the card.

import { useState, type ReactNode } from "react";

import { SAGE } from "./sage-ui";

export function CopyName({
  text,
  hint,
  copiedLabel,
  className = "",
  wrap = false,
  children,
}: {
  /** What is copied. */
  text: string;
  /** Tooltip prefix, e.g. "Klicka för att kopiera". */
  hint: string;
  copiedLabel: string;
  className?: string;
  /** Break a long name over lines instead of cutting it with "…" (narrow
   *  screens, where the name shares its row with chips and buttons). */
  wrap?: boolean;
  children: ReactNode;
}) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard blocked (e.g. no HTTPS): nothing to do.
    }
  };
  return (
    <span
      role="button"
      tabIndex={0}
      onClick={(e) => {
        e.stopPropagation();
        e.preventDefault();
        void copy();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.stopPropagation();
          e.preventDefault();
          void copy();
        }
      }}
      title={`${hint}: ${text}`}
      className={`min-w-0 cursor-copy hover:underline ${wrap ? "break-words" : "truncate"} ${className}`}
    >
      {children}
      {copied && (
        <span className="ml-2 text-xs font-normal" style={{ color: SAGE.ACCENT }}>
          {copiedLabel}
        </span>
      )}
    </span>
  );
}
