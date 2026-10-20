"use client";

// Minimal light wrapper around the Sage bento dashboard. Provides the i18n and
// panels contexts the embedded components expect, a Suspense boundary (several
// embedded sections read the URL via useSearchParams) and Tauri body-class
// detection. The system panel renders the same collapsible right aside on the
// web and in the desktop app; the mobile hamburger trigger is portaled into
// the dashboard header. Replaces the old dashboard-view-shell for the main content.

import { type ReactNode, Suspense, useEffect } from "react";

import { LanguageProvider } from "@/app/i18n/context";
import { PanelsProvider } from "./panels-context";

function TauriBodyClass() {
  useEffect(() => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      document.body.classList.add("tauri-desktop");
    }
  }, []);
  return null;
}

export function SageDashboardShell({ children }: { children: ReactNode }) {
  return (
    <LanguageProvider>
      <PanelsProvider>
        <TauriBodyClass />
        <Suspense fallback={null}>{children}</Suspense>
      </PanelsProvider>
    </LanguageProvider>
  );
}
