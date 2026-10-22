"use client";

// Shared delete button with a small confirm popover (docs/deletion.md).
// The backend decides whether an item may be deleted (`deletion` on each
// list item); the button only shows that decision and asks before calling
// `onDelete`. `deletion` undefined (an older API payload) renders nothing.
//
// The popover is portalled to <body> with position: fixed, so a tile that
// scrolls (overflow) or a card with overflow-hidden never clips it, and it is
// kept inside the viewport on a phone (popoverPosition). React events still
// bubble through a portal to the React parents, so every pointer, click and
// key event is stopped here: a surrounding card, Expandable or button never
// toggles.

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type SyntheticEvent } from "react";
import { createPortal } from "react-dom";

import { useT } from "@/app/i18n/useT";
import { fill } from "@/app/i18n/labels";
import { SAGE } from "./sage-ui";
import { deletionReasonText, popoverPosition, type Deletion } from "./delete-model";

const POPOVER_WIDTH = 240;
const stop = (e: SyntheticEvent) => e.stopPropagation();

function TrashIcon() {
  return (
    <svg
      viewBox="0 0 16 16"
      className="h-4 w-4"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      <path d="M2.5 4h11" />
      <path d="M6 4V2.75h4V4" />
      <path d="M3.75 4l.7 9.25h7.1l.7-9.25" />
      <path d="M6.6 6.75v4M9.4 6.75v4" />
    </svg>
  );
}

export function DeleteControl({
  deletion,
  what,
  onDelete,
  className = "",
  nested = false,
  label: textLabel,
}: {
  deletion: Deletion | undefined;
  /** Short noun for the question, e.g. t.common.delete.what.source. */
  what: string;
  /** Performs the POST and reloads the list; a thrown Error is shown in the popover. */
  onDelete: () => Promise<void>;
  className?: string;
  /** Render the trigger as a span role="button": use inside another <button>. */
  nested?: boolean;
  /** Render a text button with this label instead of the trash icon;
   * `className` then gives the button its full look. */
  label?: string;
}) {
  const td = useT().common.delete;
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  const cancelRef = useRef<HTMLButtonElement | null>(null);
  const busyRef = useRef(false);
  busyRef.current = busy;
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const close = useCallback((refocus: boolean) => {
    if (busyRef.current) return;
    setOpen(false);
    setError(null);
    if (refocus) triggerRef.current?.focus();
  }, []);

  const place = useCallback(() => {
    const anchor = triggerRef.current?.getBoundingClientRect();
    if (!anchor) return;
    const vw = window.innerWidth;
    const width = Math.min(POPOVER_WIDTH, vw - 16);
    const height = popRef.current?.offsetHeight ?? 0;
    setPos(popoverPosition(anchor, { width, height }, { width: vw, height: window.innerHeight }));
  }, []);

  // Position before paint, again once the popover has its height (an error
  // line can make it taller), and on scroll/resize.
  useLayoutEffect(() => {
    if (!open) return;
    place();
  }, [open, error, place]);

  useEffect(() => {
    if (!open) return;
    cancelRef.current?.focus();
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (target && (popRef.current?.contains(target) || triggerRef.current?.contains(target))) return;
      close(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        close(true);
      }
    };
    // Capture phase: runs even when another component stops propagation.
    document.addEventListener("pointerdown", onPointer, true);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      document.removeEventListener("pointerdown", onPointer, true);
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, close, place]);

  if (!deletion) return null;
  const allowed = deletion.allowed;
  const reason = allowed ? null : (deletionReasonText(deletion.reason, td.reasons) ?? td.notAllowed);
  const label = fill(td.label, { what });

  const toggle = (e: SyntheticEvent) => {
    e.stopPropagation();
    e.preventDefault();
    if (!allowed) return;
    if (open) close(false);
    else {
      setError(null);
      setOpen(true);
    }
  };

  const confirm = async (e: SyntheticEvent) => {
    e.stopPropagation();
    setBusy(true);
    busyRef.current = true;
    setError(null);
    try {
      await onDelete();
      if (mountedRef.current) setOpen(false);
    } catch (err) {
      if (mountedRef.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(false);
    }
  };

  const triggerClass = textLabel
    ? `${allowed ? "cursor-pointer" : "cursor-not-allowed opacity-40"} ${className}`
    : `inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-slate-600 transition-colors ${
        allowed ? "cursor-pointer hover:bg-[#f6e8e8] hover:text-[#a8474a]" : "cursor-not-allowed opacity-40"
      } ${className}`;
  const triggerContent = textLabel ?? <TrashIcon />;
  const triggerProps = {
    "aria-label": label,
    "aria-disabled": !allowed || undefined,
    "aria-haspopup": "dialog" as const,
    "aria-expanded": open,
    title: reason ?? label,
    className: triggerClass,
    onClick: toggle,
    onPointerDown: stop,
    onMouseDown: stop,
  };

  const popover =
    open && typeof document !== "undefined"
      ? createPortal(
          <div
            ref={popRef}
            role="dialog"
            aria-label={fill(td.question, { what })}
            data-testid="delete-popover"
            className="fixed z-[1000] rounded-xl border bg-white p-3 shadow-lg"
            style={{
              borderColor: SAGE.BORDER,
              width: `min(${POPOVER_WIDTH}px, calc(100vw - 16px))`,
              top: pos?.top ?? -9999,
              left: pos?.left ?? -9999,
            }}
            onClick={stop}
            onPointerDown={stop}
            onMouseDown={stop}
            onKeyDown={stop}
          >
            <p className="text-xs text-slate-700">{fill(td.question, { what })}</p>
            {error && (
              <p role="alert" className="mt-2 break-words text-xs" style={{ color: SAGE.NEG }}>
                {error}
              </p>
            )}
            <div className="mt-2.5 flex justify-end gap-2">
              <button
                ref={cancelRef}
                type="button"
                disabled={busy}
                onClick={(e) => {
                  e.stopPropagation();
                  close(true);
                }}
                className="cursor-pointer rounded-md bg-[#059669] px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-[#047857] disabled:cursor-not-allowed disabled:opacity-60"
              >
                {td.cancel}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={(e) => void confirm(e)}
                className="cursor-pointer rounded-md bg-[#c2585a] px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-[#a8474a] disabled:cursor-not-allowed disabled:opacity-60"
              >
                {busy ? td.deleting : td.confirm}
              </button>
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <>
      {nested ? (
        <span
          {...triggerProps}
          ref={(el) => {
            triggerRef.current = el;
          }}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") toggle(e);
            else e.stopPropagation();
          }}
        >
          {triggerContent}
        </span>
      ) : (
        <button
          {...triggerProps}
          ref={(el) => {
            triggerRef.current = el;
          }}
          type="button"
        >
          {triggerContent}
        </button>
      )}
      {popover}
    </>
  );
}
