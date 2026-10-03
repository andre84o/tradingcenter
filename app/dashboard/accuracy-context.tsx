"use client";

import { createContext, useContext, useState, type ReactNode } from "react";

type AccuracyContextType = { open: boolean; setOpen: (v: boolean) => void };

const AccuracyContext = createContext<AccuracyContextType>({ open: false, setOpen: () => {} });

export function AccuracyProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <AccuracyContext.Provider value={{ open, setOpen }}>{children}</AccuracyContext.Provider>;
}

export function useAccuracy() {
  return useContext(AccuracyContext);
}
