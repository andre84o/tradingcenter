"use client";

import type { ReactNode } from "react";


type SlideOverPanelSize = "wide" | "compact";

type Props = {
  isOpen: boolean;
  onClose: () => void;
  size?: SlideOverPanelSize;
  children: ReactNode;
};

const widthClass: Record<SlideOverPanelSize, string> = {
  wide: "sm:w-[700px] sm:max-w-[90vw] 2xl:w-[840px] 3xl:w-[980px]",
  compact: "sm:w-[600px] sm:max-w-[90vw] 2xl:w-[740px] 3xl:w-[880px]",
};

export function SlideOverPanel({
  isOpen,
  onClose,
  size = "wide",
  children,
}: Props) {
  return (
    <>
      {isOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[2px]"
          onClick={onClose}
        />
      )}

      <div
        className={`fixed inset-y-0 right-0 z-50 flex w-full ${widthClass[size]} flex-col border-l border-[rgba(186,230,253,0.18)] shadow-2xl transition-transform duration-300 backdrop-blur-[34px] [background:linear-gradient(135deg,rgba(255,255,255,0.06)_0%,rgba(255,255,255,0.02)_16%,rgba(255,255,255,0.008)_34%,rgba(14,35,74,0.08)_65%,rgba(91,33,182,0.04)_100%),rgba(4,6,12,0.97)] ${
          isOpen ? "translate-x-0" : "translate-x-full"
        }`}
      >
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/50 to-violet-400/30" />
        {children}
      </div>
    </>
  );
}
