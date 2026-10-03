"use client";

import { useState } from "react";

const mockAgents = [
  { id: "1", lineage: "Alpha-1",   generation: 1, trading_style: "day",   status: "active",  net_equity_usd: "10432.50", birth_capital_usd: "10000", cumulative_ai_cost_usd: "1.24", reproduction_count: 2 },
  { id: "2", lineage: "Alpha-1-A", generation: 2, trading_style: "swing", status: "active",  net_equity_usd: "9812.10",  birth_capital_usd: "10000", cumulative_ai_cost_usd: "0.88", reproduction_count: 0 },
  { id: "3", lineage: "Alpha-1-B", generation: 2, trading_style: "day",   status: "active",  net_equity_usd: "11205.80", birth_capital_usd: "10000", cumulative_ai_cost_usd: "1.05", reproduction_count: 1 },
  { id: "4", lineage: "Beta-1",    generation: 1, trading_style: "day",   status: "dead",    net_equity_usd: "4820.00",  birth_capital_usd: "10000", cumulative_ai_cost_usd: "2.10", reproduction_count: 0 },
  { id: "5", lineage: "Beta-1-A",  generation: 2, trading_style: "swing", status: "active",  net_equity_usd: "12340.00", birth_capital_usd: "10000", cumulative_ai_cost_usd: "0.67", reproduction_count: 3 },
  { id: "6", lineage: "Gamma-1",   generation: 1, trading_style: "day",   status: "cooling", net_equity_usd: "9100.00",  birth_capital_usd: "10000", cumulative_ai_cost_usd: "1.55", reproduction_count: 0 },
  { id: "7", lineage: "Gamma-1-A", generation: 2, trading_style: "day",   status: "active",  net_equity_usd: "10900.00", birth_capital_usd: "10000", cumulative_ai_cost_usd: "0.91", reproduction_count: 1 },
  { id: "8", lineage: "Delta-1",   generation: 1, trading_style: "swing", status: "active",  net_equity_usd: "13200.00", birth_capital_usd: "10000", cumulative_ai_cost_usd: "1.80", reproduction_count: 4 },
];

function money(v: string) {
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 0, maximumFractionDigits: 0 }).format(Number(v));
}
function pct(v: number) { return `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`; }
function returnPct(a: typeof mockAgents[0]) {
  return ((Number(a.net_equity_usd) / Number(a.birth_capital_usd)) - 1) * 100;
}

const statusDot: Record<string, string> = {
  active:  "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.5)]",
  dead:    "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]",
  cooling: "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]",
};

function Tip({ text, children }: { text: string; children: React.ReactNode }) {
  const [show, setShow] = useState(false);
  return (
    <div className="relative inline-flex" onMouseEnter={() => setShow(true)} onMouseLeave={() => setShow(false)}>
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

/* ── Alternativ 1: Kompakt tabell ──────────────────────────────── */
function TableVersion() {
  const [expanded, setExpanded] = useState<string | null>(null);

  return (
    <div className="glass-panel overflow-hidden">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-white/[0.06] text-[10px] uppercase tracking-widest text-slate-500">
          <tr>
            <th className="px-4 py-2.5 font-medium">Agent</th>
            <th className="px-4 py-2.5 font-medium">Gen</th>
            <th className="px-4 py-2.5 font-medium">Style</th>
            <th className="px-4 py-2.5 font-medium">Equity</th>
            <th className="px-4 py-2.5 font-medium">Return</th>
            <th className="px-4 py-2.5 font-medium">AI cost</th>
            <th className="px-4 py-2.5 font-medium">Children</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/[0.04]">
          {mockAgents.map((a) => {
            const ret = returnPct(a);
            const isOpen = expanded === a.id;
            return (
              <>
                <tr
                  key={a.id}
                  onClick={() => setExpanded(isOpen ? null : a.id)}
                  className="cursor-pointer transition-colors hover:bg-white/[0.03]"
                >
                  <td className="px-4 py-2.5">
                    <div className="flex items-center gap-2">
                      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${statusDot[a.status] ?? "bg-slate-500"}`} />
                      <span className="font-medium text-white">{a.lineage}</span>
                    </div>
                  </td>
                  <td className="px-4 py-2.5 text-slate-400">{a.generation}</td>
                  <td className="px-4 py-2.5 text-slate-400 capitalize">{a.trading_style}</td>
                  <td className="px-4 py-2.5 text-white">{money(a.net_equity_usd)}</td>
                  <td className={`px-4 py-2.5 font-medium ${ret >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(ret)}</td>
                  <td className="px-4 py-2.5 text-slate-400">${Number(a.cumulative_ai_cost_usd).toFixed(2)}</td>
                  <td className="px-4 py-2.5 text-slate-400">{a.reproduction_count}</td>
                </tr>
                {isOpen && (
                  <tr key={`${a.id}-detail`} className="bg-white/[0.02]">
                    <td colSpan={7} className="px-4 py-3">
                      <div className="flex gap-6 text-xs text-slate-400">
                        <span>Birth capital: <strong className="text-white">{money(a.birth_capital_usd)}</strong></span>
                        <span>Status: <strong className="text-white capitalize">{a.status}</strong></span>
                        <span>Lineage: <strong className="text-white">{a.lineage}</strong></span>
                      </div>
                    </td>
                  </tr>
                )}
              </>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/* ── Alternativ 2: Chips ───────────────────────────────────────── */
function ChipsVersion() {
  const [selected, setSelected] = useState<string | null>(null);
  const agent = mockAgents.find((a) => a.id === selected);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {mockAgents.map((a) => {
          const ret = returnPct(a);
          const isSelected = selected === a.id;
          return (
            <Tip
              key={a.id}
              text={`Gen ${a.generation} · ${a.trading_style} · ${money(a.net_equity_usd)} · AI $${Number(a.cumulative_ai_cost_usd).toFixed(2)}`}
            >
              <button
                onClick={() => setSelected(isSelected ? null : a.id)}
                className={`flex items-center gap-2 rounded-xl border px-3 py-1.5 text-xs font-medium transition-all ${
                  isSelected
                    ? "border-cyan-300/30 bg-cyan-400/10 text-cyan-100"
                    : "border-white/[0.08] bg-white/[0.03] text-slate-300 hover:border-white/[0.14] hover:bg-white/[0.06]"
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${statusDot[a.status] ?? "bg-slate-500"}`} />
                {a.lineage}
                <span className={ret >= 0 ? "text-emerald-400" : "text-rose-400"}>{pct(ret)}</span>
              </button>
            </Tip>
          );
        })}
      </div>

      {agent && (
        <div className="glass-panel p-4">
          <div className="flex items-center justify-between gap-4 mb-3">
            <div>
              <p className="eyebrow">Agent detail</p>
              <h3 className="mt-0.5 text-base font-semibold text-white">{agent.lineage}</h3>
            </div>
            <button onClick={() => setSelected(null)} className="text-slate-500 hover:text-slate-300 text-xs">✕ close</button>
          </div>
          <div className="grid grid-cols-4 gap-3">
            {[
              { label: "Equity",       value: money(agent.net_equity_usd) },
              { label: "Return",       value: pct(returnPct(agent)) },
              { label: "AI cost",      value: `$${Number(agent.cumulative_ai_cost_usd).toFixed(2)}` },
              { label: "Children",     value: String(agent.reproduction_count) },
              { label: "Generation",   value: String(agent.generation) },
              { label: "Style",        value: agent.trading_style },
              { label: "Status",       value: agent.status },
              { label: "Birth capital",value: money(agent.birth_capital_usd) },
            ].map((item) => (
              <div key={item.label}>
                <p className="text-[11px] text-slate-400">{item.label}</p>
                <p className="mt-0.5 text-sm font-medium text-white capitalize">{item.value}</p>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ── Page ──────────────────────────────────────────────────────── */
export default function DemoPage() {
  return (
    <main className="min-h-screen bg-[#080b11] px-8 py-10">
      <div className="mx-auto max-w-4xl space-y-14">
        <div>
          <p className="text-xs font-semibold uppercase tracking-widest text-slate-500 mb-1">Design demo</p>
          <h1 className="text-2xl font-semibold text-white">Colony state — Agents</h1>
          <p className="mt-2 text-sm text-slate-400">Hover för tooltip. Klicka för att expandera detaljer.</p>
        </div>

        <section>
          <div className="mb-3">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 1</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">Kompakt tabell</h2>
            <p className="text-xs text-slate-500 mt-0.5">En rad per agent. Klick expanderar detaljer inline.</p>
          </div>
          <TableVersion />
        </section>

        <section>
          <div className="mb-3">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 2</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">Agent chips</h2>
            <p className="text-xs text-slate-500 mt-0.5">Kompakta pills med hover-tooltip. Klick visar detaljpanel under.</p>
          </div>
          <ChipsVersion />
        </section>
      </div>
    </main>
  );
}
