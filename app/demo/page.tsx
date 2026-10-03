"use client";

import { useState } from "react";

const indicators = [
  { key: "risk",        label: "Risk guard",     detail: "Active — daily loss limit enforced",     color: "green" },
  { key: "intelligence",label: "Intelligence",   detail: "Syncing — last cycle 4m ago",            color: "amber" },
  { key: "backtest",    label: "Backtest",        detail: "Ready — engine idle",                    color: "green" },
  { key: "paper",       label: "Paper trading",  detail: "Active — simulated capital running",     color: "amber" },
  { key: "live",        label: "Live trading",   detail: "Locked — not authorized",                color: "red"   },
  { key: "colony",      label: "Paper colony",   detail: "1 generation — 3 active agents",         color: "cyan"  },
];

const freshness = [
  { key: "quant",      label: "DeepSeek Quant",    status: "healthy", age: "2m ago"  },
  { key: "macro",      label: "Macro Agent",        status: "delayed", age: "18m ago" },
  { key: "critic",     label: "Critic Agent",       status: "healthy", age: "4m ago"  },
  { key: "synthesis",  label: "OpenAI Synthesis",   status: "stale",   age: "2h ago"  },
];

const providers = [
  { key: "deepseek_quant",    label: "DeepSeek Quant",   enabled: true  },
  { key: "claude_macro",      label: "Claude Macro",     enabled: true  },
  { key: "claude_critic",     label: "Critic Agent",     enabled: false },
  { key: "openai_synthesis",  label: "OpenAI Synthesis", enabled: true  },
];

const colorDot: Record<string, string> = {
  green: "bg-emerald-400 shadow-[0_0_6px_2px_rgba(52,211,153,0.5)]",
  amber: "bg-amber-400 shadow-[0_0_6px_2px_rgba(251,191,36,0.4)]",
  red:   "bg-rose-500 shadow-[0_0_6px_2px_rgba(244,63,94,0.4)]",
  cyan:  "bg-cyan-400 shadow-[0_0_6px_2px_rgba(34,211,238,0.4)]",
};

const freshnessColor: Record<string, string> = {
  healthy: "bg-emerald-400 shadow-[0_0_6px_2px_rgba(52,211,153,0.5)]",
  delayed: "bg-amber-400 shadow-[0_0_6px_2px_rgba(251,191,36,0.4)]",
  stale:   "bg-rose-500 shadow-[0_0_6px_2px_rgba(244,63,94,0.4)]",
};

function Tip({ text, children }: { text: string; children: React.ReactNode }) {
  const [show, setShow] = useState(false);
  return (
    <div
      className="relative flex items-center"
      onMouseEnter={() => setShow(true)}
      onMouseLeave={() => setShow(false)}
    >
      {children}
      {show && (
        <div className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 -translate-x-1/2 whitespace-nowrap rounded-lg border border-white/10 bg-[#0f1117] px-2.5 py-1.5 text-[11px] text-slate-200 shadow-xl">
          {text}
          <div className="absolute left-1/2 top-full -translate-x-1/2 border-4 border-transparent border-t-[#0f1117]" />
        </div>
      )}
    </div>
  );
}

/* ── Option 1 ─────────────────────────────────────────────────── */
function Option1() {
  const [popover, setPopover] = useState(false);
  const [providerState, setProviderState] = useState(
    Object.fromEntries(providers.map((p) => [p.key, p.enabled]))
  );

  return (
    <div className="overflow-hidden rounded-2xl border border-white/[0.08] bg-black/40">
      {/* header */}
      <div className="flex items-center gap-3 px-4 py-3">
        <div className="flex items-center gap-2">
          <div className="h-5 w-5 rounded-md bg-cyan-500/20 flex items-center justify-center">
            <svg viewBox="0 0 24 24" className="h-3 w-3 text-cyan-300" fill="none">
              <path d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <span className="text-sm font-semibold text-white">TradingCenter</span>
        </div>
        <nav className="flex items-center gap-1 rounded-xl border border-white/[0.08] bg-black/25 p-1 ml-1">
          {["Overview","Research","Agents"].map((v) => (
            <button key={v} className={`rounded-lg px-3 py-1 text-xs font-medium ${v === "Overview" ? "bg-white/10 text-white" : "text-slate-400"}`}>{v}</button>
          ))}
        </nav>
      </div>

      {/* status bar */}
      <div className="flex w-full items-center gap-3 border-t border-white/[0.06] px-4 py-2">
        {indicators.map((ind) => (
          <Tip key={ind.key} text={ind.detail}>
            <div className="flex items-center gap-1.5 cursor-default">
              <span className={`inline-block h-2 w-2 rounded-full ${colorDot[ind.color]}`} />
              <span className="text-[11px] text-slate-400">{ind.label}</span>
            </div>
          </Tip>
        ))}

        <div className="ml-auto relative">
          <Tip text="Pipeline freshness & provider controls">
            <button
              onClick={() => setPopover((v) => !v)}
              className={`flex h-6 w-6 items-center justify-center rounded-lg border transition-colors ${popover ? "border-white/20 bg-white/10 text-white" : "border-white/[0.08] bg-white/[0.03] text-slate-400 hover:bg-white/[0.07] hover:text-slate-200"}`}
            >
              <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                <circle cx="8" cy="8" r="2" stroke="currentColor" strokeWidth="1.3" />
                <path d="M8 1v2M8 13v2M1 8h2M13 8h2M3.05 3.05l1.41 1.41M11.54 11.54l1.41 1.41M3.05 12.95l1.41-1.41M11.54 4.46l1.41-1.41" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
              </svg>
            </button>
          </Tip>

          {popover && (
            <div className="absolute right-0 top-full z-50 mt-2 w-72 rounded-2xl border border-white/10 bg-[#0d1017] p-4 shadow-2xl">
              <p className="mb-3 text-[10px] font-semibold uppercase tracking-widest text-slate-500">Pipeline freshness</p>
              <div className="space-y-2 mb-4">
                {freshness.map((f) => (
                  <div key={f.key} className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className={`h-2 w-2 rounded-full ${freshnessColor[f.status]}`} />
                      <span className="text-xs text-slate-300">{f.label}</span>
                    </div>
                    <span className="text-[11px] text-slate-500">{f.age}</span>
                  </div>
                ))}
              </div>
              <p className="mb-3 text-[10px] font-semibold uppercase tracking-widest text-slate-500">Provider controls</p>
              <div className="space-y-2">
                {providers.map((p) => (
                  <div key={p.key} className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className={`h-2 w-2 rounded-full ${providerState[p.key] ? "bg-emerald-400" : "bg-slate-600"}`} />
                      <span className="text-xs text-slate-300">{p.label}</span>
                    </div>
                    <button
                      onClick={() => setProviderState((s) => ({ ...s, [p.key]: !s[p.key] }))}
                      className={`relative h-4 w-7 rounded-full transition-colors ${providerState[p.key] ? "bg-emerald-500/40" : "bg-white/10"}`}
                    >
                      <span className={`absolute top-0.5 h-3 w-3 rounded-full transition-all ${providerState[p.key] ? "left-3.5 bg-emerald-300" : "left-0.5 bg-slate-500"}`} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* mock content */}
      <div className="px-4 py-4">
        <div className="h-24 rounded-xl border border-white/[0.06] bg-white/[0.02] flex items-center justify-center">
          <span className="text-xs text-slate-600">Dashboard content</span>
        </div>
      </div>
    </div>
  );
}

/* ── Option 2 ─────────────────────────────────────────────────── */
function Option2() {
  const [expanded, setExpanded] = useState(false);
  const [providerState, setProviderState] = useState(
    Object.fromEntries(providers.map((p) => [p.key, p.enabled]))
  );

  return (
    <div className="overflow-hidden rounded-2xl border border-white/[0.08] bg-black/40 flex flex-col">
      {/* header */}
      <div className="flex items-center gap-3 px-4 py-3 border-b border-white/[0.06]">
        <div className="flex items-center gap-2">
          <div className="h-5 w-5 rounded-md bg-cyan-500/20 flex items-center justify-center">
            <svg viewBox="0 0 24 24" className="h-3 w-3 text-cyan-300" fill="none">
              <path d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <span className="text-sm font-semibold text-white">TradingCenter</span>
        </div>
        <nav className="flex items-center gap-1 rounded-xl border border-white/[0.08] bg-black/25 p-1 ml-1">
          {["Overview","Research","Agents"].map((v) => (
            <button key={v} className={`rounded-lg px-3 py-1 text-xs font-medium ${v === "Overview" ? "bg-white/10 text-white" : "text-slate-400"}`}>{v}</button>
          ))}
        </nav>
      </div>

      {/* mock content */}
      <div className="flex-1 px-4 py-4">
        <div className="h-24 rounded-xl border border-white/[0.06] bg-white/[0.02] flex items-center justify-center">
          <span className="text-xs text-slate-600">Dashboard content</span>
        </div>
      </div>

      {/* expandable panel */}
      {expanded && (
        <div className="border-t border-white/[0.06] px-4 py-3 grid grid-cols-2 gap-4">
          <div>
            <p className="mb-2 text-[10px] font-semibold uppercase tracking-widest text-slate-500">Pipeline freshness</p>
            <div className="space-y-1.5">
              {freshness.map((f) => (
                <div key={f.key} className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className={`h-1.5 w-1.5 rounded-full ${freshnessColor[f.status]}`} />
                    <span className="text-xs text-slate-300">{f.label}</span>
                  </div>
                  <span className="text-[11px] text-slate-500">{f.age}</span>
                </div>
              ))}
            </div>
          </div>
          <div>
            <p className="mb-2 text-[10px] font-semibold uppercase tracking-widest text-slate-500">Provider controls</p>
            <div className="space-y-1.5">
              {providers.map((p) => (
                <div key={p.key} className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className={`h-1.5 w-1.5 rounded-full ${providerState[p.key] ? "bg-emerald-400" : "bg-slate-600"}`} />
                    <span className="text-xs text-slate-300">{p.label}</span>
                  </div>
                  <button
                    onClick={() => setProviderState((s) => ({ ...s, [p.key]: !s[p.key] }))}
                    className={`relative h-4 w-7 rounded-full transition-colors ${providerState[p.key] ? "bg-emerald-500/40" : "bg-white/10"}`}
                  >
                    <span className={`absolute top-0.5 h-3 w-3 rounded-full transition-all ${providerState[p.key] ? "left-3.5 bg-emerald-300" : "left-0.5 bg-slate-500"}`} />
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* bottom status bar */}
      <div
        className="flex w-full cursor-pointer items-center gap-4 border-t border-white/[0.06] bg-black/30 px-4 py-1.5 hover:bg-white/[0.02] transition-colors"
        onClick={() => setExpanded((v) => !v)}
      >
        {indicators.map((ind) => (
          <Tip key={ind.key} text={ind.detail}>
            <div className="flex items-center gap-1.5">
              <span className={`inline-block h-1.5 w-1.5 rounded-full ${colorDot[ind.color]}`} />
              <span className="text-[10px] text-slate-500">{ind.label}</span>
            </div>
          </Tip>
        ))}
        <div className="ml-auto">
          <svg viewBox="0 0 16 16" className={`h-3 w-3 text-slate-600 transition-transform ${expanded ? "rotate-180" : ""}`} fill="none">
            <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </div>
      </div>
    </div>
  );
}

/* ── Option 3 ─────────────────────────────────────────────────── */
function Option3() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [providerState, setProviderState] = useState(
    Object.fromEntries(providers.map((p) => [p.key, p.enabled]))
  );

  return (
    <div className="overflow-hidden rounded-2xl border border-white/[0.08] bg-black/40 flex">
      {/* main */}
      <div className="flex-1 flex flex-col">
        <div className="flex items-center gap-3 px-4 py-3 border-b border-white/[0.06]">
          <div className="flex items-center gap-2">
            <div className="h-5 w-5 rounded-md bg-cyan-500/20 flex items-center justify-center">
              <svg viewBox="0 0 24 24" className="h-3 w-3 text-cyan-300" fill="none">
                <path d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </div>
            <span className="text-sm font-semibold text-white">TradingCenter</span>
          </div>
          <nav className="flex items-center gap-1 rounded-xl border border-white/[0.08] bg-black/25 p-1 ml-1">
            {["Overview","Research","Agents"].map((v) => (
              <button key={v} className={`rounded-lg px-3 py-1 text-xs font-medium ${v === "Overview" ? "bg-white/10 text-white" : "text-slate-400"}`}>{v}</button>
            ))}
          </nav>
        </div>
        <div className="flex-1 px-4 py-4">
          <div className="h-36 rounded-xl border border-white/[0.06] bg-white/[0.02] flex items-center justify-center">
            <span className="text-xs text-slate-600">Dashboard content</span>
          </div>
        </div>
      </div>

      {/* right sidebar */}
      <div className={`flex border-l border-white/[0.06] transition-all duration-200 ${sidebarOpen ? "w-64" : "w-10"}`}>
        {/* icon strip */}
        <div className="flex w-10 shrink-0 flex-col items-center gap-3 py-4">
          {indicators.map((ind) => (
            <Tip key={ind.key} text={`${ind.label} — ${ind.detail}`}>
              <button
                onClick={() => setSidebarOpen(true)}
                className="flex h-6 w-6 items-center justify-center rounded-lg hover:bg-white/[0.06] transition-colors"
              >
                <span className={`h-2 w-2 rounded-full ${colorDot[ind.color]}`} />
              </button>
            </Tip>
          ))}
          <div className="mt-auto">
            <Tip text={sidebarOpen ? "Close panel" : "Open system panel"}>
              <button
                onClick={() => setSidebarOpen((v) => !v)}
                className="flex h-6 w-6 items-center justify-center rounded-lg border border-white/[0.08] hover:bg-white/[0.06] transition-colors text-slate-500"
              >
                <svg viewBox="0 0 16 16" className={`h-3 w-3 transition-transform ${sidebarOpen ? "rotate-180" : ""}`} fill="none">
                  <path d="M6 4l4 4-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            </Tip>
          </div>
        </div>

        {/* expanded panel */}
        {sidebarOpen && (
          <div className="flex-1 overflow-y-auto px-3 py-4 border-l border-white/[0.04]">
            <p className="mb-3 text-[10px] font-semibold uppercase tracking-widest text-slate-500">System status</p>
            <div className="space-y-2 mb-5">
              {indicators.map((ind) => (
                <div key={ind.key} className="flex items-center gap-2">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${colorDot[ind.color]}`} />
                  <div className="min-w-0">
                    <p className="text-xs text-slate-300 truncate">{ind.label}</p>
                    <p className="text-[10px] text-slate-500 truncate">{ind.detail}</p>
                  </div>
                </div>
              ))}
            </div>

            <p className="mb-3 text-[10px] font-semibold uppercase tracking-widest text-slate-500">Pipeline</p>
            <div className="space-y-2 mb-5">
              {freshness.map((f) => (
                <div key={f.key} className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className={`h-2 w-2 shrink-0 rounded-full ${freshnessColor[f.status]}`} />
                    <span className="text-xs text-slate-300 truncate">{f.label}</span>
                  </div>
                  <span className="text-[10px] shrink-0 text-slate-500">{f.age}</span>
                </div>
              ))}
            </div>

            <p className="mb-3 text-[10px] font-semibold uppercase tracking-widest text-slate-500">Providers</p>
            <div className="space-y-2">
              {providers.map((p) => (
                <div key={p.key} className="flex items-center justify-between gap-2">
                  <span className="text-xs text-slate-300 truncate">{p.label}</span>
                  <button
                    onClick={() => setProviderState((s) => ({ ...s, [p.key]: !s[p.key] }))}
                    className={`relative h-4 w-7 shrink-0 rounded-full transition-colors ${providerState[p.key] ? "bg-emerald-500/40" : "bg-white/10"}`}
                  >
                    <span className={`absolute top-0.5 h-3 w-3 rounded-full transition-all ${providerState[p.key] ? "left-3.5 bg-emerald-300" : "left-0.5 bg-slate-500"}`} />
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/* ── Page ─────────────────────────────────────────────────────── */
export default function DemoPage() {
  return (
    <main className="min-h-screen bg-[#080b11] px-6 py-10">
      <div className="mx-auto max-w-3xl space-y-12">
        <div>
          <p className="text-xs font-semibold uppercase tracking-widest text-slate-500 mb-1">Design demo</p>
          <h1 className="text-2xl font-semibold text-white">System status panel — 3 alternativ</h1>
          <p className="mt-2 text-sm text-slate-400">Hover över lamporna för tooltip. Klicka för att interagera.</p>
        </div>

        <section>
          <div className="mb-3">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 1</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">Lampor i statusbaren + popover</h2>
            <p className="text-xs text-slate-500 mt-0.5">Allt i headern. Kugghjulet öppnar freshness & provider controls.</p>
          </div>
          <Option1 />
        </section>

        <section>
          <div className="mb-3">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 2</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">VSCode-stil — statusbar längst ned</h2>
            <p className="text-xs text-slate-500 mt-0.5">Klicka på statusbaren för att expandera en panel uppåt.</p>
          </div>
          <Option2 />
        </section>

        <section>
          <div className="mb-3">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 3</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">Kollapsibel höger-sidebar</h2>
            <p className="text-xs text-slate-500 mt-0.5">Lampor i en smal strip. Klicka på pilen för att expandera till full panel.</p>
          </div>
          <Option3 />
        </section>
      </div>
    </main>
  );
}
