"use client";

import { login } from "@/app/actions";
import { LanguageProvider } from "@/app/i18n/context";
import { useT } from "@/app/i18n/useT";

// Server-side error texts from app/actions.ts (passed via ?error=) mapped to
// translation keys. Unknown texts are shown as-is.
const ERROR_KEYS = {
  "Email or username and password are required": "required",
  "Invalid email, username or password": "invalid",
  "Username login is temporarily unavailable": "usernameUnavailable",
} as const;

function LoginContent({ error }: { error?: string }) {
  const t = useT().system.login;
  const errorKey = error ? ERROR_KEYS[error as keyof typeof ERROR_KEYS] : undefined;
  const errorText = errorKey ? t.errors[errorKey] : error;

  return (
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
          {t.title}
        </h1>
        <p className="mt-2 max-w-xs text-sm leading-6 text-slate-300">
          {t.subtitle}
        </p>
      </div>

      <form action={login} className="glass-panel glass-panel-strong relative space-y-5 p-6 sm:p-7">
        <div className="glass-highlight" />

        <div>
          <label
            htmlFor="identifier"
            className="mb-2 block text-xs font-semibold uppercase tracking-[0.16em] text-slate-300"
          >
            {t.identifier}
          </label>
          <input
            id="identifier"
            name="identifier"
            type="text"
            autoComplete="username"
            required
            className="glass-input"
            placeholder={t.identifierPlaceholder}
          />
        </div>

        <div>
          <label
            htmlFor="password"
            className="mb-2 block text-xs font-semibold uppercase tracking-[0.16em] text-slate-300"
          >
            {t.password}
          </label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
            className="glass-input"
            placeholder={t.passwordPlaceholder}
          />
        </div>

        {errorText ? (
          <p className="rounded-xl border border-rose-400/20 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-200">
            {errorText}
          </p>
        ) : null}

        <button type="submit" className="primary-button w-full">
          <span>{t.submit}</span>
        </button>

        <div className="flex items-center justify-center gap-2 pt-1 text-[11px] text-slate-300">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 shadow-[0_0_12px_rgba(52,211,153,0.8)]" />
          {t.authorizedOnly}
        </div>
      </form>
    </section>
  );
}

export function LoginForm({ error }: { error?: string }) {
  return (
    <LanguageProvider>
      <LoginContent error={error} />
    </LanguageProvider>
  );
}
