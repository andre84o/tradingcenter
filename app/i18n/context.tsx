"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

export type Lang = "sv" | "en";

type LangContextType = { lang: Lang; setLang: (l: Lang) => void };

const LangContext = createContext<LangContextType>({ lang: "sv", setLang: () => {} });

export function LanguageProvider({ children }: { children: ReactNode }) {
  const [lang, setLang] = useState<Lang>("sv");

  useEffect(() => {
    try {
      const saved = localStorage.getItem("lang");
      if (saved === "sv" || saved === "en") setLang(saved);
    } catch {
      /* storage unavailable (private mode, blocked) — keep default */
    }
  }, []);

  // Tauri desktop: the native "Language" menu emits menu-language with "sv"|"en".
  // The listener used to live in the removed legacy dashboard shell.
  useEffect(() => {
    if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
    let unlisten: (() => void) | null = null;
    let cancelled = false;
    import("@tauri-apps/api/event")
      .then(({ listen }) =>
        listen<string>("menu-language", (e) => {
          if (e.payload === "sv" || e.payload === "en") handleSetLang(e.payload);
        }),
      )
      .then((fn) => {
        if (cancelled) fn();
        else unlisten = fn;
      })
      .catch((e) => console.warn("Tauri menu-language:", e));
    return () => {
      cancelled = true;
      if (unlisten) unlisten();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function handleSetLang(l: Lang) {
    setLang(l);
    try {
      localStorage.setItem("lang", l);
    } catch {
      /* storage unavailable — language still switches for this session */
    }
  }

  return (
    <LangContext.Provider value={{ lang, setLang: handleSetLang }}>
      {children}
    </LangContext.Provider>
  );
}

export function useLang() {
  return useContext(LangContext);
}
