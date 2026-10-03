"use client";

const mockAgents = [
  { role: "quant",     provider: "deepseek",  model: "deepseek-r1",       reused_cache: false, estimated_cost_usd: "0.0032" },
  { role: "macro",     provider: "anthropic", model: "claude-sonnet-4-6", reused_cache: true,  estimated_cost_usd: "0.0128" },
  { role: "critic",    provider: "openai",    model: "gpt-4o",            reused_cache: false, estimated_cost_usd: "0.0091" },
  { role: "synthesis", provider: "openai",    model: "gpt-4o-mini",       reused_cache: true,  estimated_cost_usd: "0.0011" },
];

const mockBudget = { hourly_spend_usd: "0.0264", daily_spend_usd: "0.3120", hourly_limit_usd: "1.00", daily_limit_usd: "10.00" };

const mockRisk = {
  daily_loss_usd: "-42.50",
  daily_loss_limit_usd: "-500.00",
  daily_loss_pct: "0.4",
  daily_loss_limit_pct: "5.0",
  daily_loss_utilization_pct: "8.5",
  total_exposure_usd: "1240.00",
  exposure_limit_usd: "5000.00",
  exposure_pct: "12.4",
  exposure_limit_pct: "50.0",
  exposure_utilization_pct: "24.8",
};

function roleLabel(role: string) {
  if (role === "quant")     return "DeepSeek Quant";
  if (role === "macro")     return "Macro Agent";
  if (role === "critic")    return "Critic Agent";
  if (role === "synthesis") return "Synthesis";
  return role;
}

function moneyFull(v: string) {
  const n = Number(v);
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
}

function money(v: string) { return `$${Number(v).toFixed(4)}`; }
function pct(v: string)   { return `${Number(v).toFixed(1)}%`; }

function agentDot(reused: boolean) {
  if (reused) return "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.35)]";
  return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
}

function utilizationWidth(v: string) {
  const n = Number(v);
  return `${Math.max(0, Math.min(100, n))}%`;
}

/* ── Shared: risk bars ───────────────────────────────────────── */
function RiskBars() {
  return (
    <div className="grid grid-cols-2 gap-4">
      <div>
        <div className="mb-1.5 flex items-center justify-between text-xs">
          <span className="text-slate-400">Daily loss</span>
          <span className="font-medium text-white">{moneyFull(mockRisk.daily_loss_usd)} / {moneyFull(mockRisk.daily_loss_limit_usd)}</span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
          <div className="h-full rounded-full bg-amber-300/70" style={{ width: utilizationWidth(mockRisk.daily_loss_utilization_pct) }} />
        </div>
        <div className="mt-1 flex justify-between text-[10px] text-slate-500">
          <span>{pct(mockRisk.daily_loss_pct)} loss</span>
          <span>{pct(mockRisk.daily_loss_utilization_pct)} used</span>
        </div>
      </div>
      <div>
        <div className="mb-1.5 flex items-center justify-between text-xs">
          <span className="text-slate-400">Total exposure</span>
          <span className="font-medium text-white">{moneyFull(mockRisk.total_exposure_usd)} / {moneyFull(mockRisk.exposure_limit_usd)}</span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
          <div className="h-full rounded-full bg-cyan-300/70" style={{ width: utilizationWidth(mockRisk.exposure_utilization_pct) }} />
        </div>
        <div className="mt-1 flex justify-between text-[10px] text-slate-500">
          <span>{pct(mockRisk.exposure_pct)} of equity</span>
          <span>{pct(mockRisk.exposure_utilization_pct)} used</span>
        </div>
      </div>
    </div>
  );
}

/* ── Shared: budget footer ───────────────────────────────────── */
function BudgetRow() {
  return (
    <div className="flex items-center gap-4 text-[11px] text-slate-500">
      <span>Hourly <strong className="text-slate-300">{money(mockBudget.hourly_spend_usd)}</strong> / {money(mockBudget.hourly_limit_usd)}</span>
      <span>Daily <strong className="text-slate-300">{money(mockBudget.daily_spend_usd)}</strong> / {money(mockBudget.daily_limit_usd)}</span>
    </div>
  );
}

/* ── Alt 1: Kompakta rader ───────────────────────────────────── */
function Alt1() {
  return (
    <article className="glass-panel p-4 space-y-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className="eyebrow">Risk guard · AI runtime</p>
          <h3 className="mt-0.5 text-base font-semibold text-white">Colony limits & agent outputs</h3>
        </div>
        <span className="status-pill border-emerald-300/20 bg-emerald-400/10 text-emerald-200">Enforced</span>
      </div>

      <RiskBars />

      <div className="border-t border-white/[0.05] pt-3 space-y-1">
        <p className="mb-2 text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-600">Agents</p>
        {mockAgents.map((a) => (
          <div key={a.role} className="flex items-center gap-3 rounded-xl px-3 py-1.5 hover:bg-white/[0.03] transition-colors">
            <span className={`h-2 w-2 shrink-0 rounded-full ${agentDot(a.reused_cache)}`} />
            <span className="w-36 shrink-0 text-xs font-medium text-white">{roleLabel(a.role)}</span>
            <span className="flex-1 text-[10px] text-slate-500 truncate">{a.provider} · {a.model}</span>
            <span className={`text-[10px] font-medium ${a.reused_cache ? "text-amber-300" : "text-emerald-300"}`}>
              {a.reused_cache ? "Cached" : "Fresh"}
            </span>
            <span className="w-16 text-right text-[11px] font-mono text-slate-300">{money(a.estimated_cost_usd)}</span>
          </div>
        ))}
      </div>

      <div className="border-t border-white/[0.05] pt-3">
        <BudgetRow />
      </div>
    </article>
  );
}

/* ── Alt 2: Slim pills ───────────────────────────────────────── */
function Alt2() {
  return (
    <article className="glass-panel p-4 space-y-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className="eyebrow">Risk guard · AI runtime</p>
          <h3 className="mt-0.5 text-base font-semibold text-white">Colony limits & agent outputs</h3>
        </div>
        <span className="status-pill border-emerald-300/20 bg-emerald-400/10 text-emerald-200">Enforced</span>
      </div>

      <RiskBars />

      <div className="border-t border-white/[0.05] pt-3">
        <p className="mb-2 text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-600">Agents</p>
        <div className="flex flex-wrap gap-2">
          {mockAgents.map((a) => (
            <div key={a.role} className="flex items-center gap-2 rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-1.5">
              <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${agentDot(a.reused_cache)}`} />
              <span className="text-xs font-medium text-white">{roleLabel(a.role)}</span>
              <span className="text-[10px] text-slate-500">{a.provider}</span>
              <span className={`rounded-md px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide ${
                a.reused_cache ? "bg-amber-400/10 text-amber-300" : "bg-emerald-400/10 text-emerald-300"
              }`}>
                {a.reused_cache ? "Cached" : "Fresh"}
              </span>
              <span className="text-[11px] font-mono text-slate-400">{money(a.estimated_cost_usd)}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="border-t border-white/[0.05] pt-3">
        <BudgetRow />
      </div>
    </article>
  );
}

/* ── Alt 3: Komprimerat grid ─────────────────────────────────── */
function Alt3() {
  return (
    <article className="glass-panel p-4 space-y-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className="eyebrow">Risk guard · AI runtime</p>
          <h3 className="mt-0.5 text-base font-semibold text-white">Colony limits & agent outputs</h3>
        </div>
        <span className="status-pill border-emerald-300/20 bg-emerald-400/10 text-emerald-200">Enforced</span>
      </div>

      <RiskBars />

      <div className="border-t border-white/[0.05] pt-3">
        <p className="mb-2 text-[9px] font-semibold uppercase tracking-[0.14em] text-slate-600">Agents</p>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          {mockAgents.map((a) => (
            <div key={a.role} className="rounded-[1.1rem] border border-white/[0.08] bg-white/[0.04] p-3">
              <div className="flex items-start justify-between gap-2 mb-2">
                <span className={`mt-0.5 h-1.5 w-1.5 shrink-0 rounded-full ${agentDot(a.reused_cache)}`} />
                <span className={`rounded-md px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide ${
                  a.reused_cache ? "bg-amber-400/10 text-amber-300" : "bg-emerald-400/10 text-emerald-300"
                }`}>
                  {a.reused_cache ? "Cached" : "Fresh"}
                </span>
              </div>
              <p className="text-xs font-semibold text-white leading-tight">{roleLabel(a.role)}</p>
              <p className="mt-0.5 text-[10px] text-slate-500 truncate">{a.provider} · {a.model}</p>
              <p className="mt-2 text-xs font-mono text-slate-300">{money(a.estimated_cost_usd)}</p>
            </div>
          ))}
        </div>
      </div>

      <div className="border-t border-white/[0.05] pt-3">
        <BudgetRow />
      </div>
    </article>
  );
}

/* ── Page ───────────────────────────────────────────────────── */
export default function DemoPage() {
  return (
    <main className="min-h-screen bg-[#080b11] px-8 py-10">
      <div className="mx-auto max-w-3xl space-y-12">
        <div>
          <p className="text-xs font-semibold uppercase tracking-widest text-slate-500 mb-1">Design demo</p>
          <h1 className="text-2xl font-semibold text-white">Risk guard + AI runtime — kombinerad panel</h1>
        </div>

        <section className="space-y-3">
          <div>
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 1</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">Kompakta rader</h2>
            <p className="text-xs text-slate-500 mt-0.5">En rad per agent med lampa-dot, rollnamn, provider och kostnad.</p>
          </div>
          <Alt1 />
        </section>

        <section className="space-y-3">
          <div>
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 2</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">Slim pills</h2>
            <p className="text-xs text-slate-500 mt-0.5">En pill per agent, flödar horisontellt.</p>
          </div>
          <Alt2 />
        </section>

        <section className="space-y-3">
          <div>
            <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Alternativ 3</span>
            <h2 className="text-sm font-semibold text-white mt-0.5">Komprimerat grid</h2>
            <p className="text-xs text-slate-500 mt-0.5">Kompaktare kort utan glaseffekt.</p>
          </div>
          <Alt3 />
        </section>
      </div>
    </main>
  );
}
