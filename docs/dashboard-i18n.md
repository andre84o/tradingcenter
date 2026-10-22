# Dashboard languages (Swedish / English)

Status (2026-10-20): the live dashboard, the system panel, the Strategy
Advisor and the sign-in page are translated into Swedish (default) and
English. The language switch in the header changes every visible UI text
on the dashboard; the choice is stored per browser in `localStorage`
(`lang`). `<html lang>` follows the chosen language.

## Where the texts live

- `app/i18n/translations.ts` — the `sv` and `en` objects. Older sections
  (`sidebar`, `advisor`, `overview`) sit directly in this file.
- `app/i18n/dashboard/<area>.ts` — one file per dashboard area, each
  exporting `{ sv: {...}, en: {...} } as const` and wired into
  `translations.ts`:

  | Key | File | Covers |
  | --- | --- | --- |
  | `t.common` | `common.ts` | loading/unavailable states, `ago`, shared enum maps (agent lifecycle, trade side, decision action, exit reasons, direction, freshness), the shared delete button and confirm popover (`t.common.delete`: question, Avbryt/Ta bort, nouns per item and the deletion reason codes, see `docs/deletion.md`) |
  | `t.lab` | `lab.ts` | trade blotter, Strategy Lab (AI proposal workflow, discovery state and test results in `t.lab.workflow`; strategies with origin, test history, reusability status and Research Hub links in `t.lab.strategy`; A/B experiments, indicator stability), Champion & shadows, Challengers |
  | `t.learning` | `learning.ts` | Research ingestion, add source, Capability center, cost-drag/return attribution, confidence calibration (the Learning findings tile was removed; findings stay in the API) |
  | `t.colony` | `colony.ts` | Champion health, correlated exposure, decision detail, Agent colony, agent popup and trade history |
  | `t.dashboard` | `dashboard.ts` | section nav, Portfolio header, Open positions, Market intelligence, Edge & calibration, Utilization and roster, AI agents (a line in the Portfolio tile; data freshness is shown only in the system panel), Strategy Advisor leftovers |
  | `t.researchHub` | `research.ts` | Research Hub: start form (disabled), add-card list, research test cards, detail popup, stored AI explanation, Test-Robot AI proposal and its approval, the "Volatility & stress" robustness section (`t.researchHub.robustness`, English in both languages) |
  | `t.researchAnalysis` | `research-analysis.ts` | Validation analysis panels (Risk Analysis / CVaR, Liquidity Stress Testing, Regime Performance, original-vs-improved comparison, risks the AI identified and what its proposals rest on) in the Research Hub, Strategy Lab and the Strategy Advisor. **English in both languages** by the operator's request of 2026-10-22: `sv` and `en` are the same object; translate the `sv` copy there if Swedish is wanted |
  | `t.portfolio` | `portfolio.ts` | period pills and calendar, P&L stat and period boxes, AI budgets (the AI box in Portfolio opens them in a popup), Market & executed trades chart |
  | `t.advisorIssues` | `advisor-issues.ts` | Strategy Advisor issue cards ("Ärenden"): statuses, evidence labels, routes, what an approval does and its steps (rendered per route here, not from the backend's English summary), "Analysera med AI", "Generera prompt", "Kopiera prompt", "Godkänn åtgärd", history, earlier AI explanation. Swedish and English since 2026-10-22 (English-only for a few hours before) |
  | `t.system` | `system.ts` | system panel indicators, module names, language switch label, sign-in page (`t.system.login`) |

- `app/i18n/labels.ts` — helpers:
  - `fill(template, { n })` fills `{n}` placeholders; use it for sentences
    with values instead of concatenating fragments.
  - `labelFor(map, value)` translates a backend enum value through a map
    and falls back to the value with `_` replaced by spaces.
  - `useDateLocale()` returns `sv-SE` or `en-GB` for dates and times.
    Number and currency formatting stays `en-US` in both languages.

## Rules

- `sv` and `en` must have exactly the same keys and nesting (the
  `translations[lang]` union only exposes keys present in both).
- Trading and technical terms stay English in both languages: Sharpe,
  Drawdown, Expectancy, Champion, Challenger, PAPER, PAPER Shadow, Promotion
  Gate, Strategy Lab, Risk Guard, MFE/MAE, PnL/P&L, R, Quant, Macro, Critic,
  symbols and lineage names. Ordinary UI text gets real Swedish.
- Agent names (`full_name`) are data, not UI text: they are shown as stored
  in both languages and never go through `app/i18n`.
- A label that is also a logic key keeps a stable key in code; only the
  displayed label is translated (examples: Agent colony filters, research
  source types, return-attribution rows, A/B experiment rows).
- Backend free text (rationales, API error details, the stored Capability
  Center AI analysis) is shown as received. Some backend texts exist only
  in Swedish (`feature_name_sv`, `explanation_sv`); translating them needs
  an English field from the backend. The Capability Center renders its
  report from backend codes (class, cause, status, owner, waiting-on,
  action) through `t.learning.capability`, so it is fully bilingual; the
  former `message_sv`/`message_en` fields were removed (2026-10-21).
- New UI text goes into the matching area file, not hardcoded in a
  component.

## Not translated

- The Research Hub "Volatility & stress (research only)" section
  (`t.researchHub.robustness`, `docs/research-robustness.md`) and the two
  Strategy Lab learning lines "Volatility: worked in" / "Volatility: failed
  in" (`t.lab.workflow.research.volatilityWorked`, `volatilityFailed`) and
  the volatility line of a cited reference (`t.lab.workflow.research.volatilityRef`) are
  English in both languages by the operator's decision (2026-10-22). They
  still go through `app/i18n` with the same keys in `sv` and `en`, so a
  Swedish text can replace them later without touching a component.

- On the Strategy Advisor issue cards, `status_reason` and verification
  basis codes are shown readable but in English, and the generated Claude
  Code prompt is English by design (it is input for a code agent).

- Dead code: `OverviewContent` in `app/dashboard/overview-content.tsx`,
  `PaperMonitoringSection` and `MarketIntelligenceCard` are not rendered and
  still contain hardcoded English.
- About 420 keys in older `translations.ts` sections (`quant`, `decisions`,
  `tradingChart`, `research`, `challenger`, `learningAnalysis`, …) are no
  longer used by any rendered component.
- The trading chart axis uses the chart library's default date formatting.
- Open-ended backend codes without a fixed list (promotion-gate reason
  codes and check names, lifecycle reason codes, setup rejection codes) are
  shown readable but in English.

## Dialogs

Confirmations and short text input use the centered dialog in
`app/dashboard/dialog.tsx` (`useDialog()`), never `window.confirm` or
`window.prompt`: the browser's box cannot be translated or styled. The
message is `text-sm`, the field and the buttons `text-xs`; the buttons are
`common.dialog.cancel` and either `common.dialog.ok` or the action's own
label. Deletions use `DeleteControl` instead (`docs/deletion.md`).
