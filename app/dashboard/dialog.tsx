"use client";

// Centered confirm/input dialog for the dashboard, replacing the browser's
// window.confirm/window.prompt (docs/dashboard-i18n.md, "Dialogs"). Small
// type only: the message in text-sm, the field and buttons in text-xs.
//
//   const [dialog, ask] = useDialog();
//   const reason = await ask({ message, input: true }); // null = cancelled
//   ...
//   return <>{dialog}...</>;
//
// ask() resolves with the typed text ("" for a plain confirm) or null when
// the operator cancels (Avbryt, Escape or a click outside).

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useT } from "@/app/i18n/useT";
import { SAGE } from "./sage-ui";

export type DialogRequest = {
  message: string;
  /** Show a one-line text field; ask() then resolves with its value. */
  input?: boolean;
  /** Label of the confirm button (default "OK"). */
  confirmLabel?: string;
};

type Pending = DialogRequest & { resolve: (value: string | null) => void };

export function useDialog(): [ReactNode, (request: DialogRequest) => Promise<string | null>] {
  const [pending, setPending] = useState<Pending | null>(null);
  const ask = useCallback(
    (request: DialogRequest) =>
      new Promise<string | null>((resolve) => {
        setPending({ ...request, resolve });
      }),
    [],
  );
  const finish = useCallback(
    (value: string | null) => {
      pending?.resolve(value);
      setPending(null);
    },
    [pending],
  );
  const dialog = pending ? <Dialog key={pending.message} request={pending} onFinish={finish} /> : null;
  return [dialog, ask];
}

function Dialog({ request, onFinish }: { request: DialogRequest; onFinish: (value: string | null) => void }) {
  const t = useT().common.dialog;
  const [value, setValue] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);
  const okRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    (request.input ? inputRef.current : okRef.current)?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onFinish(null);
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [request.input, onFinish]);

  if (typeof document === "undefined") return null;
  return createPortal(
    <div
      className="fixed inset-0 z-[1000] flex items-center justify-center bg-black/30 px-4"
      onPointerDown={(e) => {
        if (e.target === e.currentTarget) onFinish(null);
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={request.message}
        data-testid="dashboard-dialog"
        className="w-full max-w-md rounded-xl border bg-white p-4 shadow-lg"
        style={{ borderColor: SAGE.BORDER }}
      >
        <p className="whitespace-pre-line text-sm text-slate-700">{request.message}</p>
        {request.input && (
          <input
            ref={inputRef}
            type="text"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") onFinish(value);
            }}
            className="mt-3 w-full rounded-md border px-2.5 py-1.5 text-xs text-slate-800 outline-none focus:border-[#059669]"
            style={{ borderColor: SAGE.BORDER }}
          />
        )}
        <div className="mt-4 flex justify-end gap-2">
          <button
            type="button"
            onClick={() => onFinish(null)}
            className="cursor-pointer rounded-md border px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50"
            style={{ borderColor: SAGE.BORDER }}
          >
            {t.cancel}
          </button>
          <button
            ref={okRef}
            type="button"
            onClick={() => onFinish(request.input ? value : "")}
            className="cursor-pointer rounded-md px-3 py-1.5 text-xs font-medium text-white transition-colors hover:opacity-90"
            style={{ background: SAGE.ACCENT }}
          >
            {request.confirmLabel ?? t.ok}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
