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

  // Keep <html lang> in step with the UI language (the layout renders "en").
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);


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
