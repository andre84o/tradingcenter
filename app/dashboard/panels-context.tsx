"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

export type PanelId = "accuracy" | "quant" | "decisions";

type PanelsContextType = {
  active: PanelId | null;
  open: (id: PanelId) => void;
  close: () => void;
};

const PanelsContext = createContext<PanelsContextType>({ active: null, open: () => {}, close: () => {} });

export function PanelsProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<PanelId | null>(null);

  useEffect(() => {
    document.body.style.overflow = active ? "hidden" : "";
    return () => { document.body.style.overflow = ""; };
  }, [active]);

  useEffect(() => {
    if (!active) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setActive(null);
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [active]);

  return (
    <PanelsContext.Provider value={{ active, open: setActive, close: () => setActive(null) }}>
      {children}
    </PanelsContext.Provider>
  );
}

export function usePanels() {
  return useContext(PanelsContext);
}
