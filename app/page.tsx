import { redirect } from "next/navigation";

import { login } from "@/app/actions";
import { createClient } from "@/lib/supabase/server";

type LoginPageProps = {
  searchParams: Promise<{
    error?: string;
  }>;
};

export default async function LoginPage({ searchParams }: LoginPageProps) {
  const supabase = await createClient();
  const { data } = await supabase.auth.getClaims();

  if (data?.claims?.sub) {
    redirect("/dashboard");
  }

  const { error } = await searchParams;

  return (
    <main className="relative flex min-h-screen items-center justify-center overflow-hidden px-6 py-12">
      <div className="ambient-orb ambient-orb-cyan" />
      <div className="ambient-orb ambient-orb-violet" />

      <section className="relative z-10 w-full max-w-md">
        <div className="mb-8 flex flex-col items-center text-center">
          <div className="brand-mark mb-5" aria-hidden="true">
            <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none">
              <path
                d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <path
                d="M18 6h3v3"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </div>
          <p className="text-xs font-semibold uppercase tracking-[0.32em] text-cyan-200/70">
            TradingCenter
          </p>
          <h1 className="mt-3 text-3xl font-semibold tracking-tight text-white">
            Control center access
          </h1>
          <p className="mt-2 max-w-xs text-sm leading-6 text-slate-400">
            Secure access to the autonomous trading colony.
          </p>
        </div>

        <form action={login} className="glass-panel glass-panel-strong relative space-y-5 p-6 sm:p-7">
          <div className="glass-highlight" />

          <div>
            <label
              htmlFor="identifier"
              className="mb-2 block text-xs font-semibold uppercase tracking-[0.16em] text-slate-400"
            >
              Email or username
            </label>
            <input
              id="identifier"
              name="identifier"
              type="text"
              autoComplete="username"
              required
              className="glass-input"
              placeholder="Enter your identifier"
            />
          </div>

          <div>
            <label
              htmlFor="password"
              className="mb-2 block text-xs font-semibold uppercase tracking-[0.16em] text-slate-400"
            >
              Password
            </label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              className="glass-input"
              placeholder="Enter your password"
            />
          </div>

          {error ? (
            <p className="rounded-xl border border-rose-400/20 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-200">
              {error}
            </p>
          ) : null}

          <button type="submit" className="primary-button w-full">
            <span>Sign in</span>
            <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" aria-hidden="true">
              <path
                d="M4 10h12m-4-4 4 4-4 4"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>

          <div className="flex items-center justify-center gap-2 pt-1 text-[11px] text-slate-500">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 shadow-[0_0_12px_rgba(52,211,153,0.8)]" />
            Authorized access only
          </div>
        </form>
      </section>
    </main>
  );
}
