import { redirect } from "next/navigation";

import { logout } from "@/app/actions";
import { createClient } from "@/lib/supabase/server";

const modules = [
  ["Market Data", "Pending"],
  ["News Intelligence", "Pending"],
  ["Quant Engine", "Foundation"],
  ["Paper Trading", "Ready"],
  ["Risk Guard", "Foundation"],
  ["Live Execution", "Locked"],
] as const;

export default async function DashboardPage() {
  const supabase = await createClient();
  const {
    data: { claims },
  } = await supabase.auth.getClaims();

  if (!claims?.sub) {
    redirect("/");
  }

  return (
    <main className="mx-auto min-h-screen max-w-6xl px-6 py-10">
      <header className="mb-10 flex flex-col gap-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm font-medium uppercase tracking-[0.22em] text-zinc-500">
              TradingCenter
            </p>
            <span className="rounded-full border border-amber-800 bg-amber-950 px-3 py-1 text-xs font-semibold text-amber-300">
              PAPER MODE
            </span>
          </div>

          <form action={logout}>
            <button
              type="submit"
              className="rounded-xl border border-zinc-800 px-3 py-2 text-xs font-medium text-zinc-300 transition hover:border-zinc-600 hover:text-white"
            >
              Sign out
            </button>
          </form>
        </div>

        <div>
          <h1 className="text-4xl font-semibold tracking-tight">
            Autonomous Trading Colony
          </h1>
          <p className="mt-3 max-w-2xl text-zinc-400">
            Real market intelligence, simulated capital and cost-aware agent
            lifecycle accounting before live trading is allowed.
          </p>
        </div>
      </header>

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {modules.map(([name, status]) => (
          <article
            key={name}
            className="rounded-2xl border border-zinc-800 bg-zinc-950 p-5"
          >
            <p className="text-sm text-zinc-500">{name}</p>
            <p className="mt-3 text-lg font-medium">{status}</p>
          </article>
        ))}
      </section>

      <section className="mt-8 rounded-2xl border border-zinc-800 bg-zinc-950 p-6">
        <h2 className="text-xl font-semibold">Trading policy</h2>
        <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <p className="text-sm text-zinc-500">Death threshold</p>
            <p className="mt-1 text-2xl font-semibold">50%</p>
          </div>
          <div>
            <p className="text-sm text-zinc-500">Clone threshold</p>
            <p className="mt-1 text-2xl font-semibold">300%</p>
          </div>
          <div>
            <p className="text-sm text-zinc-500">Day max hold</p>
            <p className="mt-1 text-2xl font-semibold">18h</p>
          </div>
          <div>
            <p className="text-sm text-zinc-500">Swing max hold</p>
            <p className="mt-1 text-2xl font-semibold">72h</p>
          </div>
        </div>
      </section>

      <section className="mt-8 grid gap-4 md:grid-cols-3">
        <article className="rounded-2xl border border-zinc-800 p-5">
          <p className="text-sm text-zinc-500">Backtest</p>
          <p className="mt-2 font-medium">Historical simulation</p>
        </article>
        <article className="rounded-2xl border border-amber-800 bg-amber-950/20 p-5">
          <p className="text-sm text-amber-400">Paper</p>
          <p className="mt-2 font-medium">Live signals, simulated money</p>
        </article>
        <article className="rounded-2xl border border-zinc-800 p-5">
          <p className="text-sm text-zinc-500">Live</p>
          <p className="mt-2 font-medium">Backend locked</p>
        </article>
      </section>
    </main>
  );
}
