const modules = [
  ["Market Data", "Pending"],
  ["News Intelligence", "Pending"],
  ["Quant Engine", "Foundation"],
  ["AI Council", "Pending"],
  ["Risk Guard", "Foundation"],
  ["Exchange Execution", "Disabled"],
] as const;

export default function Home() {
  return (
    <main className="mx-auto min-h-screen max-w-6xl px-6 py-10">
      <header className="mb-10 flex flex-col gap-3">
        <p className="text-sm font-medium uppercase tracking-[0.22em] text-zinc-500">
          TradingCenter
        </p>
        <h1 className="text-4xl font-semibold tracking-tight">
          Autonomous Trading Colony
        </h1>
        <p className="max-w-2xl text-zinc-400">
          Control plane for agent performance, net equity, AI cost accounting,
          genealogy and risk state.
        </p>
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
        <h2 className="text-xl font-semibold">Lifecycle policy</h2>
        <div className="mt-5 grid gap-4 sm:grid-cols-3">
          <div>
            <p className="text-sm text-zinc-500">Death threshold</p>
            <p className="mt-1 text-2xl font-semibold">50%</p>
          </div>
          <div>
            <p className="text-sm text-zinc-500">Clone threshold</p>
            <p className="mt-1 text-2xl font-semibold">300%</p>
          </div>
          <div>
            <p className="text-sm text-zinc-500">Accounting basis</p>
            <p className="mt-1 text-2xl font-semibold">Net equity</p>
          </div>
        </div>
      </section>

      <p className="mt-8 text-sm text-zinc-500">
        Live exchange execution is disabled in the foundation phase.
      </p>
    </main>
  );
}
