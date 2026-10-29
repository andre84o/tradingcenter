# Strategy Lab: AI strategy discovery, approval and automatic build

**Status:** implemented 2026-10-21 (#382, migration 095). **Deployed on the VPS on 2026-10-21:** migration 095 through Deploy VPS `migrate` (`MIGRATE_OK 3aa99ab…`), API on `ae79b4f` through `deploy-api` (`DEPLOY_API_OK ae79b4f…`, rollback `9cf6998`), Test-Robot and "Kör nu" pinned to the `ae79b4f` release with `setup-research-orchestrator.sh`; `STRATEGY_LAB_APPROVER_EMAILS` and `STRATEGY_LAB_DISCOVERY_ENABLED=true` set. **Verified on `ae79b4f`:** the first discovery run completed (1 DeepSeek call, 0.0032 USD) and both proposals were refused as `invalid_timeframe` because the AI wrote the strategy's own timeframe as a number; since the follow-up fix such a rule means `signal`. Approval, build and a Strategy Lab test are not yet verified in production.

**Follow-up (four gaps, #388, migration 097). Deployed on the VPS on 2026-10-21:** migration 097 through Deploy VPS `migrate` (`MIGRATE_OK 569e7a7…`), API on `569e7a7` through `deploy-api` (`DEPLOY_API_OK 569e7a7…`, rollback `f2cabc7`), Test-Robot and "Kör nu" pinned to the `569e7a7` release with `setup-research-orchestrator.sh` (both `WorkingDirectory` verified); `STRATEGY_LAB_TIMEFRAMES` is not set in `/etc/tradingcenter/.env`, so the default with 1m applies. The VPS has no verified 1m history yet, so 1m shows as not testable until 1m candles exist. bounded 1m research profile, automatic fair Strategy Comparison, holdout evidence statuses (`HOLDOUT_INDEPENDENCE_UNVERIFIED` and friends, never "independent"), and an atomic per-call AI cost reservation. A discovery run, a 1m test and a comparison on the new code are not yet verified in production; see the sections "1m research profile", "Strategy Comparison", "Holdout evidence status" and "AI cost cap".

**Knowledge-driven research chain (migration 100), implemented 2026-10-21 on branch `claude/elegant-noether-qwzo13`.** Historical: not merged, not deployed at that time. Current (verified 2026-10-27, inventory #115): merged, migration 100 applied (ledger all applied), and `STRATEGY_LAB_DISCOVERY_ENABLED` and `STRATEGY_LAB_AUTOPILOT_ENABLED` are `true` on the VPS (the autopilot queued Test-Robot runs on 2026-10-26). Discovery now reads the rules and hypotheses Research Learning extracted from books, videos, images and text (S items, only for the owners in `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS`), the Knowledge Bank historical-validation and regime results (B) and a deterministic Research Learning record of every finished Strategy Lab test (T); it ranks them for a research focus, requires a trading thesis (steps A–F) per proposal, rejects invented references, quotes and hidden contradictions, and may abstain. A research-only autopilot (`STRATEGY_LAB_AUTOPILOT_ENABLED`, off by default) builds validated proposals and queues bounded historical tests without clicks. See "Knowledge retrieval", "Trading thesis", "Test learning" and "Autonomous research". Verified with unit tests and a full-chain test against PostgreSQL with a mocked DeepSeek; no real DeepSeek call, real backtest or VPS run has been made with this code.

The flow uses existing parts of TradingCenter and adds no parallel system:

```text
New research source (book, video, image, text) or a finished test
  -> Research Learning extracts and validates rules (unchanged) / Test learning (deterministic)
  -> Strategy Lab discovery (Test-Robot, nightly, budget-capped) retrieves the relevant
     knowledge for a research focus (S, B, T plus R K H P M L); unchanged knowledge = no AI call
  -> DeepSeek writes a trading thesis per proposal, or abstains with a reason
  -> strict validation: thesis, real references and quotes, contradictions named,
     no invented figures; duplicate check (Python)
  -> proposal in Strategy Lab ("Nya förslag")
  -> operator: Approve & Build / Reject      (backend-checked operator allow-list)
     or, with STRATEGY_LAB_AUTOPILOT_ENABLED, the research-only autopilot approves it
  -> automatic build: frozen research_rule_spec_v1 candidates (existing rule engine)
     or Capability Center + copyable Claude Code prompt when a capability is missing
     (code work always waits for the operator)
  -> Research Hub profile per timeframe; "Starta test" by the operator, or the
     autopilot queues step 0 itself
  -> Test-Robot runs the step 5b chain (walk-forward, checkpoints, persist)
  -> research_experiments + Knowledge Bank projection + queue result
  -> Test learning (strategy_lab_test_learnings): promising / falsified / insufficient
  -> autopilot queues the next period only for a promising step (holdout once per idea)
  -> back into the next discovery's evidence pack and into Strategy Lab "Testresultat"
```

Research only. No step grants PAPER, Risk Guard, Champion, promotion or
LIVE authority. An operator approval never starts a test, a deploy, a merge
or a code change; the autopilot only queues research tests in the existing
Test-Robot queue. A built strategy is a research candidate
(`research_only: true`; PAPER activation refuses research genomes).

## What is reused

| Need | Existing component | How |
| --- | --- | --- |
| Executable strategies without generated code | `research_rule_spec_v1` (`strategy_registry._research_rule_spec_signal`) | Entry rules ALL and exit rules ANY over Quant snapshot features on closed candles. Comparisons between two indicators become verified `derived_expression` feature adapters (`research_feature_builder`), an allow-listed expression tree that runs no code. |
| Stops, targets, trailing | `research_entry_risk` (`atr-entry-risk-v1`), `research_exit_policy` (`research-exit-policy-v2`), `research_max_hold_minutes` | Compiled from the spec's risk block. |
| Testing | Research Test-Robot (`run_research_orchestrator.py`) and the step 5b chain (`run_breakout_trend_candidates.py`: create, validate with PostgreSQL checkpoints, report, diagnose, persist) | The new `run_strategy_lab_candidates.py` loads the built candidate from the database and reuses every step 5b command unchanged. |
| Test periods and holdout | `research_test_profiles.VALIDATION_BLOCKS` (1m: `VALIDATION_BLOCKS_1M`); legacy entries `TEST_STEPS` | Research Validation v2 (docs/architecture.md): a test is a batch of blocks run in order — blocks 1–2 development 2020-01-01 – 2022-06-30, blocks 3–4 validation 2022-07-01 – 2024-12-31, block 5 holdout 2025-01-01 – 2026-06-30. 1m: 2023-09-01 – 2023-10-31, 2023-11-01 – 2023-12-31, holdout 2024-01-01 – 2024-02-29. Legacy step entries keep step 0 2020–2021, step 1 2022–2023, step 2 2024-01-01 – 2026-06-30. |
| Data quality | `research_data_check` (`data-check-v1`) | Decides which symbol and timeframe combinations are testable, before discovery and at build time. |
| AI and cost | `AIProviderClient`, `AIBudgetGuard`, `ai_usage` | New role `strategy_discovery`: DeepSeek Flash, JSON mode, low reasoning effort. Cost is recorded as `strategy_lab:discovery`. |
| Missing indicators | Capability Center: `build_candidate_feature_resolution`, `research_feature_gaps`, the gap classifier and `research_capability_gap_events` | The existing capability scripts pick up the gap (decisions, approval requests, operator review). |
| Knowledge | Knowledge Bank (`historical-validation` projection in `persist`, `STRATEGY_FAMILY_VERDICT`), `historical_research_hypotheses` | These feed results into discovery. No parallel memory. |
| Research sources | Research Learning's extracted rules on `strategy_candidates` (`origin_type = 'research_source'`) with the document citations, critic review and concepts (`docs/research-document-books.md`) | Read as S items; nothing is re-read from the book, re-extracted or re-paid. |
| Retrieval and ranking | `knowledge_retrieval` (new `rank_for_research_focus` next to the anchor retrieval; same state and quality tie-breakers) | No vector store, no new AI memory. |
| Queue, run lock, next step | `research_hub_queue.add_profile_test` / `add_next_step`, the Test-Robot run lock | The autopilot appends entries exactly like the Research Hub buttons. |
| AI parameter follow-up | `research_ai_proposals`, `research_parameter_overrides` | Works on Strategy Lab strategies: an approved change runs as a derived candidate on the next step. |
| Names and numbers | `strategy_names`, migration 091 triggers | Every built candidate gets a human name and a `strategy_number`. |

## Data model (migrations 095 and 097)

- `strategy_lab_discovery_runs` has one row per discovery attempt, including skipped ones. It stores status, the skip reason, the evidence fingerprint and summary, the testable universe, AI calls, tokens and cost, the number of proposals created, duplicates and invalid answers with their reasons, and the AI's lessons.
- `strategy_lab_proposals` has one row per validated proposal.
  - Unique `spec_fingerprint`, plus `logic_fingerprint`.
  - The normalized `spec`, name, summary, reason, symbols, timeframes, indicators, market conditions, supporting and contradicting evidence, similar strategies, revisit, duplicate_of, complexity and required capabilities.
  - Provider and model.
  - The decision: when, by whom (user id and email) and why.
  - The build: attempts, error, and a `build` JSON with one candidate per timeframe, its profile key, testable symbols and missing data.
  - The Capability Center analysis and the estimated code cost.
  - Status checks in the database, for example `ready_for_test` needs a build and `build_failed` needs an error.
- `strategy_lab_proposal_events` is the append-only audit of every transition. A trigger refuses UPDATE and DELETE.
- Migration 097 adds `reserved_cost_usd` and `unsettled_cost_usd` to `strategy_lab_discovery_runs` (the AI cost reservation, "AI cost cap").
- Migration 100 (`100_strategy_lab_research_chain.sql`, backward compatible, nothing rewritten):
  - `strategy_lab_proposals.thesis` (the validated trading thesis), `knowledge_refs` (every cited item resolved against what discovery retrieved, with provenance and evidence type), `focus`, `autopilot_eligible` and `approval_mode` (`operator` or `autopilot`). A check refuses `autopilot_eligible` or `approval_mode = 'autopilot'` without a thesis. Older rows keep `thesis` null and `approval_mode = 'operator'`.
  - `strategy_lab_discovery_runs.abstain_reason`: why a run created no strategy.
  - `strategy_lab_test_learnings`: one append-only Research Learning record per queue entry, result fingerprint and learning version (a trigger refuses UPDATE and DELETE).

Statuses: `proposed`, `approved`, `building`, `ready_for_test`, `rejected`,
`duplicate`, `build_failed`, `needs_capability`, `awaiting_code_approval`,
`code_work_approved`.

## Discovery (`backend/app/services/strategy_lab_discovery.py`)

**Schedule.** Discovery runs at the start of the nightly Test-Robot run
(`run`, not `run --requested` and not `--entry`), and by hand with
`scripts/run_research_orchestrator.py discover [--force]`. Both first record
the missing test learnings and, after discovery, run the autopilot when it
is enabled. It never blocks the tests: failures are recorded in the run row
and logged. There is no new timer: new sources and finished tests change
the knowledge fingerprint, and the next nightly run picks them up.

**Gates.** These run first and cost no AI:

1. `STRATEGY_LAB_DISCOVERY_ENABLED`, which is also the `strategy_discovery` role's kill switch.
2. Interval since the last completed run (`STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS`, default 24).
3. One run at a time, using an advisory lock and the running row. A running row older than 2 h is failed as interrupted.
4. Proposals still waiting for the operator, at most `STRATEGY_LAB_MAX_OPEN_PROPOSALS` (default 6).
5. Strategy Lab AI spend since UTC midnight below `STRATEGY_LAB_DAILY_COST_LIMIT_USD` (default 0.50; production 1.50, the owner's setting, confirmed 2026-10-25), counting booked cost, open reservations and unsettled calls ("AI cost cap" below). The global `AI_*` budget guard also applies to every call.

**Universe.** The candidate symbols are `MARKET_DATA_SYMBOLS`, the research
profile symbols and `STRATEGY_LAB_EXTRA_SYMBOLS`. The candidate timeframes
are `STRATEGY_LAB_TIMEFRAMES` (default `1,5,15,30,60,180,240,1440`; 30m and
180m are synthesized from 15m and 60m). A combination is testable when
`historical_candles` passes `data-check-v1` for both step 0 and step 1 of
that timeframe's own steps (1m: the short 1m steps). Holdout coverage is
recorded separately. A combination without coverage is listed in
`not_testable` with a reason per row (`not_testable_reasons`, for example
`step 0 2023-09-01..2023-10-31: no_candles (0/87840 candles)`), which the
build stores as `missing_data_reasons` and the dashboard shows. Nothing
assumes BTC, ETH or 5m.

**Evidence pack.** It is deterministic and every item has an id the AI must
cite (S, B and T: see "Knowledge retrieval"):

- R: completed research experiments with their rules and metrics.
- K: Knowledge Bank `STRATEGY_FAMILY_VERDICT` items.
- H: historical regime hypotheses.
- P: PAPER learning findings.
- M: per-symbol market regimes per year: return, days above EMA200, volatility and drawdown.
- L: Strategy Lab test results from the queue.
- S: research sources (book, video, image and text rules and hypotheses).
- B: Knowledge Bank historical-validation and per-regime results, and failure diagnoses.
- T: Strategy Lab test learnings.

It also lists earlier proposals. If the fingerprint of the knowledge (every
candidate item before ranking), the universe and the earlier proposals
(without their status, which the autopilot changes) equals that of the last
completed run, the run is skipped, so the same analysis is never paid for
twice. A run without any research item (only market statistics) is skipped
before the AI call with `abstain_reason = insufficient_research_evidence`.

**Holdout.** Discovery only sees data up to the end of validation block 4
(Research Validation v2):

- research results with `evaluation_end` on or before 2024-12-31;
- regime statistics up to that day;
- Strategy Lab results of legacy steps 0 and 1 and of development and
  validation blocks, never a holdout look of the result's own timeframe
  (`entry_is_holdout`: block 5, the legacy step 2, the 1m holdout);
- PAPER findings only when they start after the holdout (2026-06-30).

Since holdout filter v2 (`holdout-filter-v2`; v3 since Validation v2 moved
the holdout to block 5, and a v2 run, which stopped at 2023-12-31, stays
verified; recorded in the run's
`evidence_summary.holdout_filter_version`) a Strategy Lab result whose
period touches the holdout, an unknown period, and a Knowledge Bank verdict
without `evidence_period_end` are also left out. The last test step is
therefore a period the proposing discovery was not allowed to read. Whether
a result on it is also unseen by the whole strategy chain is the evidence
status ("Holdout evidence status").

**AI call.**

- Role `strategy_discovery`, DeepSeek Flash, `max_output_tokens` 8000.
- At most `STRATEGY_LAB_MAX_AI_CALLS_PER_RUN` (default 2): one retry, and only for an unreadable or truncated answer.
- Provider retries for 429/5xx and the timeouts come from `AIProviderClient`.
- Before each call the run reserves the call's maximum cost ("AI cost cap"); a call that does not fit is not made.
- A budget block is recorded as a skip (`skip_reason` starting with `strategy_lab_budget`, shown as a budget stop); a provider error is recorded as a failure.
- The prompt names the catalog, the universe, the evidence, the earlier ideas and a JSON schema. It asks for at most `STRATEGY_LAB_MAX_PROPOSALS_PER_RUN` (default 2) proposals and for lessons on the tested Strategy Lab strategies.
- Since prompt v5 (2026-10-25) it also names what PAPER runs (`[PAPER]`) and the tempo spread to cover (`[TEMPO]`); v6 adds the least-tried PAPER-ready timeframes (`[TEMPO].prova_tidsramar`); see "PAPER capabilities and tempo".

**Validation** (`backend/app/services/strategy_lab_spec.py`,
`strategy-lab-spec-v1`). Anything outside the following is refused; nothing
is repaired:

- The indicator catalog: numeric features with bounds, sign-only MACD, booleans, enums, and price levels that may only be compared with each other.
- Operators `gt gte lt lte between eq`.
- Timeframes and symbols only from the testable universe. A rule's timeframe is `signal` (the strategy's own timeframe; a number equal to a one-timeframe strategy's timeframe means the same) or a confirmation timeframe above every strategy timeframe.
- Long-only spot: any `direction` other than long, or a `short`, `leverage`, `margin`, `code`, `python` or `script` field, makes the proposal invalid.
- Bounded risk.
- At least one supporting evidence id that exists in the pack. Unknown ids are dropped for proposals without a thesis; with the thesis (every discovery since migration 100) one unknown id or a quote that is not in the cited item's stored citation rejects the proposal (`unknown_evidence_ref`, `fabricated_quote`).
- The trading thesis ("Trading thesis").
- Every percent figure in the prose must exist in the evidence, so an invented return makes the proposal invalid.
- A new capability must be declared, named and used.

**Duplicates.**

- Exact `spec_fingerprint` (rules, risk, symbols, timeframes; the name plays no part): not stored.
- Same entry and exit rules as an existing `research_rule_spec_v1` candidate of any origin: not stored.
- Same `logic_fingerprint` as a stored proposal, meaning the same idea on other symbols or timeframes: stored as `duplicate`, unless the earlier one was rejected or failed and the AI gives `revisit.what_changed` (new evidence).
- Feature/operator overlap of at least 0.6 with a proposal or candidate: stored in `similar_to`, shown to the operator.

## AI panel (`backend/app/services/strategy_lab_panel.py`, migration 122)

Owner's decision 2026-10-28: a strategy is designed by three models in turn,
not by one. Behind `STRATEGY_LAB_PANEL_ENABLED` (default off) a discovery run
replaces its single `strategy_discovery` call with five steps, in this order:

| Step | Role | Model | Task |
| --- | --- | --- | --- |
| `lead_draft` | `strategy_panel_lead` | Claude Opus 5.5 (adaptive thinking, effort medium) | Answers the same prompt, evidence pack and schema as the single call |
| `deepseek_review` | `strategy_panel_deepseek` | DeepSeek Flash (thinking, low, 16 000 output tokens) | Reviews the draft against the same evidence; may suggest improved proposals |
| `lead_revision` | `strategy_panel_lead` | Claude Opus 5.5 | Weighs the review against the evidence and answers again |
| `kimi_review` | `strategy_panel_kimi` | Kimi `kimi-k3.1-pro` (Moonshot, JSON mode, 16 000 output tokens) | Reviews the revision |
| `lead_final` | `strategy_panel_lead` | Claude Opus 5.5 | Weighs that review; its answer is the run's answer |

- Only the final answer becomes proposals, through the unchanged
  `normalize_proposal`, thesis, reference and duplicate checks. A reviewer's
  suggestion is never stored by itself, and an invented figure or uncited
  claim in the final answer is refused as in a single answer. The stored
  proposal's `provider`/`model` is the lead's.
- Every reviewer gets the lead's whole prompt, so the holdout stays out of
  all three models.
- Each call reserves its own conservative maximum cost first ("AI cost
  cap"), retries at most `STRATEGY_LAB_MAX_AI_CALLS_PER_RUN` times per step,
  and is booked in `ai_usage` as `strategy_lab:panel:<step>`. With a full
  evidence pack the worst-case reservations are about 0.53 USD (draft),
  0.04 (DeepSeek), 0.62 (each revision), 0.31 (Kimi): about 2.12 USD per run
  in the worst case. The real cost is lower (thinking and answers rarely use
  the whole output budget).
- **The whole panel must fit before the first call**
  (`worst_case_calls`, 2026-10-29). Before the draft, the run sums the five
  steps' maximum costs at their largest (every draft and review at
  `MAX_DRAFT_CHARS` two-byte characters) and skips with
  `strategy_lab_budget: the panel may cost up to … USD, … USD left of … USD
  today` when today's recorded spend and open reservations plus that sum
  exceed `STRATEGY_LAB_DAILY_COST_LIMIT_USD`. With the production prompt
  (about 41 000 bytes) the sum is about 2.51 USD, so a limit of 3.00 starts
  at most one panel run per UTC day. Before this check, three runs on
  2026-10-29 (08:00, 11:00, 14:00Z) were paid for up to the step where the
  cap stopped them and gave nothing.
- A step without a readable answer fails the run with `panel step <step>
  gave no readable answer` (reason `unreadable_ai_answer`); a step that the
  daily budget stopped before its first call (another spender used the room
  after the check) fails with `panel step <step> stopped by the daily
  budget: …` (reason `ai_budget`). Nothing is stored in either case.
- `strategy_lab_discovery_runs.panel` (migration 122) keeps the transcript of
  the steps that ran: step, role, provider, model, calls, cost and answer,
  and for every unreadable attempt its `finish_reason`, output tokens, length
  and first 200 characters (`unreadable_attempts`), never the whole answer.
- **In production since 2026-10-28** (`8b654929`, migration 122 21:49:22Z,
  `STRATEGY_LAB_DAILY_COST_LIMIT_USD=3.00` and `STRATEGY_LAB_PANEL_ENABLED=true`
  21:52:42–44Z, the owner's yes). The first run (21:53–21:56Z, 0.198 USD)
  failed at `deepseek_review`: Claude's draft was read, but none of DeepSeek's
  three answers was (the reviewers then had 8 000 output tokens, which their
  thinking and the long review prompt used up). The reviewers now have
  16 000, review answers are asked to stay short with at most one improved
  proposal, and unreadable attempts are recorded. **First complete run**
  (`ddd21393`, run `138f2f8c`, 2026-10-28 22:11–22:18Z): all five steps in one
  call each, 0.706 USD; DeepSeek found the draft too complex for a first test
  (six entry and two exit conditions) and Claude simplified it; Kimi found an
  RSI filter not supported by the cited source and Claude removed it. The
  final proposal (XRP/USD 1h above VWAP in a closed 4h uptrend over EMA200,
  2.5 ATR stop, 3 ATR trail from 1R, at most 120 h) passed every check and is
  `autopilot_eligible`.
- Kimi is a new provider (`AIProviderClient._call_kimi`): the
  OpenAI-compatible `POST {KIMI_API_BASE_URL}/chat/completions` with
  `response_format = json_object`, key `KIMI_API_KEY`, priced from
  `KIMI_MODEL_RATES` in `app/ai/catalog.py` (2.00/10.00 USD per million input/
  output tokens, 0.20 cached, from public listings 2026-10; a model without a
  row refuses to be costed). Verify the model id and prices against
  Moonshot's own API (`GET /v1/models`) before enabling.
- The panel's roles follow `STRATEGY_LAB_DISCOVERY_ENABLED` and
  `STRATEGY_LAB_PANEL_ENABLED` together (`Settings.ai_role_enabled`).
  Enabling it is the owner's `.env` change: `KIMI_API_KEY`,
  `STRATEGY_LAB_PANEL_ENABLED=true` and a daily cost limit that fits.

## Research brief (`backend/app/services/strategy_lab_brief.py`)

Owner's decision 2026-10-28 ("Ja, bygg punkt 1"): discovery follows a written
research direction instead of searching freely. `STRATEGY_LAB_RESEARCH_BRIEF`
names it (default `slow-trend-v3`; empty = none; an unknown name skips the
run). The brief:

- goes into the prompt as `[INRIKTNING]`, binding for the proposer ("a
  proposal that does not follow it is a wrong answer; abstain instead"),
  and the AI panel's reviewers are told to check every proposal against it;
- narrows the signal timeframes in code: discovery asks the universe loader
  only for the brief's timeframes and narrows the loaded universe again, so
  a proposal on another timeframe is refused by `normalize_proposal`'s
  universe check (rules may still read higher timeframes, e.g. a 1d regime
  on a 4h strategy);
- is part of the evidence fingerprint (`research_brief`), so a new brief is
  a new analysis, and is recorded per run (`evidence_summary.research_brief`).

`slow-trend-v1`, written from the 2026-10-28 results (frequent trading lost
to fees and false signals; the slow 4h/1d trend strategies made money with
low drawdown but lagged buy-and-hold in strong bull markets): slow trend
following with a 4h or 1d signal, nothing on 1h or shorter, about 20 trades
per test period at most, in the market while the trend is up and out on a
clear trend break, aiming to capture most of the rises and avoid the large
falls so it can beat buy-and-hold over a whole cycle with lower drawdown.
The brief only narrows what is proposed; it never changes a gate, a test,
the autopilot or PAPER. A new brief is a new entry in `BRIEFS`, never an
edit of an old one.

`slow-trend-v2` (the default since 2026-10-28) is v1 with the trade floors
stated: aim for 15–25 trades per test period, because the challenger gate
needs at least 10 trades and the full validation at least 50 per symbol, and
`thesis.falsification.min_trades` must be at least 10. v1's "at most about
20 trades" made the first brief run (`e5b2a853`, 0.926 USD) set `min_trades`
to 8 and 6, and both proposals (BTC/USD 4h and DOGE/USD 1d trend holding)
were refused as `out_of_range`.

`slow-trend-v3` (the default since 2026-10-29, the owner's "Kör") keeps v2's
floors and asks the strategy to stay in strong rises: exit only on a daily
trend break (for example a daily close under the 1d EMA200), not on a 4h
pullback, a wide trailing stop (at least 5 × ATR) or none, no fixed target,
and 4h re-entries inside a running daily trend so the trade count still
reaches the floors. The v2 round (`2726f86a`, 0.857 USD) gave a BTC 4h trend
strategy (sell 3 % under the 4h EMA50) that made +20.5 % on BTC and +31.4 % on
ETH over the four development blocks with 8–26 trades and 3–7 % drawdown, but
far below buy-and-hold in the bull blocks, and a DOGE 1d strategy with 0–7
trades per block.

## PAPER capabilities and tempo (`backend/app/services/strategy_lab_paper_capabilities.py`, prompt v5)

Operator decision 2026-10-25: discovery knows which rules PAPER runs today,
prefers strategies PAPER can run, and stays free to propose others (PAPER
learns a rule only when a strategy that passed BTC/USD and ETH/USD needs
it). It also spreads its proposals over three tempos.

**What PAPER runs is computed, never written by hand.**
`paper_capabilities()` compiles one small probe spec per Strategy Lab
element (`stop_atr`, `stop_percent`, `no_take_profit`, `max_hold`,
`exit_rule`, `comparison_rule`, `confirmation_timeframe`, `trailing_stop`,
`trailing_stop_activation_r`, `breakeven`, `partial_exit`, `new_capability`)
and one per timeframe with `strategy_lab_spec.compile_genome`, and asks
PAPER's activation check (`paper_activation.paper_runtime_compatibility`)
whether it would run it. When PAPER learns a rule, that check changes, and
with it the list, its `fingerprint`, the prompt and every proposal's label,
with no further step. On 2026-10-25 PAPER runs everything except
`breakeven`, `partial_exit` and a new capability, on 15m, 30m, 1h, 4h and 1d.
Since 2026-10-26 PAPER also runs `partial_exit` next to an ATR trail while
`PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` is on (`docs/architecture.md`, "PAPER
partial exit"); with the flag off it stays listed as missing.

Two checks the activation check does not make are added here, and are
removed here once PAPER supports them and its check says so:

- `research_evaluation_interval_not_paper_supported`: a 1m or 5m genome is validated deciding on every closed signal candle (`research_evaluation_interval_minutes`), while PAPER decides on its runtime poll (`strategy_registry.research_evaluation_interval_for_genome`). Champion activation does not refuse such a genome today; that gap is PAPER's, outside this change.
- `synthetic_research_timeframe_not_paper_supported:<tf>`: a synthesized research timeframe (`research_timeframe_synthesis.SYNTHETIC_TIMEFRAME_SOURCES`) that the market-data feed cannot fetch natively (`config.MARKET_DATA_CANDLE_INTERVALS`). Today that is 3h: there is no Kraken 3h interval, so PAPER has no 3h candles.

**30m is PAPER-ready (owner decision 2026-10-25).** Research builds 30m
from two 15m candles; PAPER fetches Kraken's native 30m candle
(`research_history_runtime`). Before the change this was measured on the
VPS, read-only, with PAPER's own Kraken client and the research synthesis:
359 of 359 closed 30m candles per symbol (BTC/USD and ETH/USD,
2026-10-18 05:00Z – 2026-10-25 16:00Z, the 720-row limit of Kraken's
public OHLC) were identical in open, high, low, close and volume (0 bps),
UTC-aligned; as a long-range baseline of how Kraken's intervals agree,
1h equalled four 15m candles exactly on all 52 508 (BTC/USD) and 52 477
(ETH/USD) stored hours 2019–2024. The synthetic candles themselves still
grant nothing: PAPER trades on the native candle that the measurement
showed to be the same.

**Prompt.** `[PAPER]` lists `kan_kora`, `kan_inte_kora` and the timeframes
on each side. `[TEMPO]` describes the tempos (fast 1m–15m, medium 30m–4h,
slow 1d), counts the earlier proposals per tempo and lists the testable
tempos with the fewest first (`prioritera`). Since prompt v6 it also lists
`prova_tidsramar`: the testable timeframes PAPER can run, least used by
earlier proposals first (on 2026-10-25 no proposal had used 15m, 30m or
1d, so they come before 1h and 4h). Rules 10 and 11 of the system prompt
ask for PAPER-runnable strategies where the evidence allows, for proposals
spread over `prioritera` and for a timeframe early in `prova_tidsramar`,
never inventing support for a tempo or a timeframe.
Since prompt v8 (owner 2026-10-26) the fast tempo (15m and shorter,
`UNPRIORITISED_TEMPOS`) is never in `prioritera` or `prova_tidsramar`, and a
tie in `prova_tidsramar` puts the longer timeframe first: v7 sorted the
shorter first, so the exploration focus landed on 15m, the timeframe that
pays the round-trip cost most often. Rule 11 says fast tempo is not
prioritised and is proposed only when the evidence for that timeframe is
strong; the AI may still propose it (nothing in the validation changed).
`FOCUS_POLICY_VERSION` is `strategy-lab-focus-exploration-v2`.
Nothing in the schema or the validation changed: a proposal PAPER cannot
run is still valid.

**Fingerprint.** The capabilities' fingerprint joins the evidence
fingerprint, so a rule PAPER learns makes the next run a new analysis (one
AI call), while unchanged knowledge and an unchanged PAPER still cost
nothing. The first run after deploying v5 is a new analysis for the same
reason. The run's `evidence_summary` records `paper_capabilities` (version,
fingerprint and the lists shown) and `tempo`.

**Priority and label.** A proposal PAPER cannot run gets 5 priority points
less (not added on top of the new-capability penalty); it is never refused,
and the autopilot is unchanged. `GET /v1/strategy-lab/proposals` returns per
proposal `paper_readiness` (`paper_ready`, `ready_timeframes`, `missing`:
the elements and `timeframe:<label>` PAPER lacks, `blockers`: PAPER's raw
codes) and `tempos`, computed on every read from the proposal's own
compiled genomes, so a proposal is relabelled as soon as PAPER changes;
nothing is stored and no migration is needed. The label never grants or
refuses PAPER: Champion activation keeps its own unchanged check.

## 1m research profile

1m strategies are allowed (`LAB_TIMEFRAMES` and the `STRATEGY_LAB_TIMEFRAMES`
default include 1), but only on a bounded profile
(`research_test_profiles.TEST_STEPS_1M`, `ONE_MINUTE_WALK_FORWARD`):

- Three short, separate periods inside the same development, validation and holdout boundaries: 2023-09-01 – 2023-10-31 (step 0), 2023-11-01 – 2023-12-31 (step 1, ends on the discovery cut-off), 2024-01-01 – 2024-02-29 (step 2, inside the holdout). Each step is at most `MAX_ONE_MINUTE_STEP_DAYS` (62) days, about 89k candles per symbol, instead of about a million for a two-year step. There is no 2019–2026 1m series.
- Short walk-forward windows: train 7 days, test 2 days, purge 240 minutes (the 240-candle feature history), embargo 0. That gives about 27 windows per step, above `RESEARCH_CHALLENGER_SYMBOL_MIN_WINDOWS` (20). The queue entry carries them as `walk_forward`; `validate_profile_entry` refuses a 1m entry without them, with other windows, or with another period, and a non-1m entry that carries them. The Test-Robot passes them to the runner as `RESEARCH_WALK_FORWARD_TRAIN_DAYS/TEST_DAYS/PURGE_MINUTES/EMBARGO_DAYS` (recorded in the run environment), so the checkpoint identity, which includes the window settings, keeps 1m checkpoints separate. Every other entry keeps the runtime settings.
- Cadence: the genome sets `research_evaluation_interval_minutes = 1` (decide on every closed 1m candle); the replay poll stays 900 s. Features read closed candles only, and EMA200 rules get the `ema_200_warmup_complete` rule (200 closed candles) as on every timeframe.
- Data: the 1m candles must already be in `historical_candles` for both 1m development steps (`data-check-v1`). Nothing imports or invents 1m candles. When they are missing, discovery leaves 1m out of the universe, the builder lists the symbol as not testable with the reason, and Strategy Lab and the Research Hub show it. `import_kraken_full_history.py` can import 1m, but it is not in its default intervals and a 1m import needs a separate operator approval.
- Resources: the existing limits apply unchanged (`RESEARCH_WALK_FORWARD_WORKERS` ≤ 3, one symbol per entry, checkpoints, the Test-Robot run lock, the queue order).

## Strategy Comparison

`backend/app/services/strategy_comparison.py` (`strategy-comparison-v1`)
compares a finished Research Hub result with every earlier finished result
of another strategy, read-only, and attaches it to each Strategy Lab test as
`comparison`:

- **Comparable only under identical conditions:** symbol, timeframe, test period, fee and slippage bps per side, window capital, walk-forward test-window length, data exchange, data-check version and position model (Strategy Lab research sizing, or the fixed profile's own sizing). Anything missing or different is a blocker (`missing_*`, `different_*`, `not_finished`, `same_strategy`) and is shown as the reason the pair is not comparable.
- **Deltas:** return (compound), net P&L, win rate, max drawdown, trades, average R, window Sharpe, positive windows, fees and slippage, plus the buy-and-hold benchmark on the same data. The Test-Robot now also stores `window_sharpe_annualized`, `mean_return_pct` and `buy_hold_mean_return_pct` per symbol, and the job's data check (`exchange`, `version`).
- **Evidence grade** by trade count with the validation's floors: below `RESEARCH_CHALLENGER_MIN_TRADES` "insufficient", below `RESEARCH_CHALLENGER_SYMBOL_MIN_TRADES` "limited", otherwise "adequate".
- **Verdict:** `insufficient_evidence`, `new_higher_return_not_higher_risk`, `new_higher_return_higher_risk`, `new_lower_return_lower_risk`, `new_lower_return`, `no_clear_difference`. A higher return is never called better on its own, and `needs_verification` stays true unless the new result is a chain-unseen holdout.
- **Suggestions:** when another strategy ran on the same symbol and timeframe but a different period, the comparison suggests running it on this period and links to its Research Hub profile. It never queues or starts a test.
- **Discovery:** the L items carry a compact form (verdict, return and drawdown deltas, trades, grades, `needs_verification`) of the comparisons on non-holdout periods only, and the prompt still forbids invented figures.

## Holdout evidence status

`backend/app/services/research_evidence_status.py` (`evidence-status-v1`)
labels every Research Hub job (`evidence_status` in `/v1/research/queue`
and in the Strategy Lab tests):

- `DEVELOPMENT` (step 0) and `VALIDATION` (step 1): data discovery may learn from.
- `HOLDOUT_CHAIN_UNSEEN`: a holdout result whose proposal's discovery run recorded holdout filter v2 with `data_until` before the holdout, and whose strategy chain had no earlier result on the holdout. It is the strongest historical label and is still not called independent; prospective validation on future data is the stronger check (`historical_independent_validation`).
- `HOLDOUT_EXPOSED`: the chain already had a holdout result (`chain_already_tested_on_holdout`), or the proposal was created after one (`proposed_after_chain_holdout_result`). A chain is one idea across proposals: the same `logic_fingerprint`, `duplicate_of`, or a cited Strategy Lab result (L item) of another proposal. An approved rerun shares its parent's family and chain. So when DeepSeek improves a strategy after seeing a holdout result, the improved strategy's holdout result is exposed, never independent again.
- `HOLDOUT_INDEPENDENCE_UNVERIFIED`: the proof is missing: fixed profiles (`no_development_provenance`), a discovery run before filter v2, a missing run or an unknown test time.

Historical results keep their numbers; only the label changes. The
dashboard shows the label and its reasons in Strategy Lab and the Research
Hub.

## AI cost cap

Each `strategy_discovery` call reserves its conservative maximum cost before
it is made (`app.ai.catalog.max_cost_usd`): every input byte counted as a
token, the role's full `max_output_tokens`, and for DeepSeek the higher of
the peak and off-peak list prices. `PostgresStrategyLabRepository.reserve_ai_budget`
does this in one transaction under an advisory lock: Strategy Lab
`ai_usage` cost today plus the open `reserved_cost_usd` and
`unsettled_cost_usd` of today's runs (migration 097) plus the new
reservation must fit `STRATEGY_LAB_DAILY_COST_LIMIT_USD`, or the call is
not made and the run is skipped as a budget stop (a later retry in the same
run simply stops). Concurrent reservations cannot oversubscribe.

- After a completed call the real cost is booked in `ai_usage` (the existing `AIBudgetGuard`/`AIProviderClient` path) and the reservation is released.
- A call blocked by the global `AI_*` guard releases its reservation (nothing was spent).
- A timeout, provider error or crash after the request may have reached the provider moves the reservation to `unsettled_cost_usd`, which keeps counting for that UTC day. A run interrupted by a restart (running row older than 2 h) and every finished run move leftover reservations the same way. Nothing is counted twice: a reservation is either released after booking or moved, never both.
- The dashboard shows booked cost, the budget used including reservations (`budget_used_today_usd`) and a budget-stop notice (`budget_stopped`).
- **Not an absolute economic cap.** DeepSeek does not guarantee a strict upper bound per request (list prices can change, and the provider bills what it reports). The reservation is a conservative estimate from the catalog prices and the output limit, not a provider-enforced cap.

## Knowledge retrieval (`backend/app/services/strategy_lab_knowledge.py`)

Discovery builds one row per candidate item of every kind (R K H P L from
before, plus S, B and T), each with scope metadata: symbols, timeframes
(minutes), strategy families, indicators, outcome (`supported`,
`not_supported`, `falsified`, `insufficient`, `untested`), evidence state
and quality, and the evidence source (`tested`, `book_quote`,
`figure_analysis`, `user_note`, `ai_interpretation`, `market`).

- **Strategy families** come from the indicator catalog (`FAMILY_FEATURES`: breakout, trend, mean_reversion, momentum, volatility, price_action) and from words in titles and lineages. Deterministic, never AI.
- **S items** (`PostgresStrategyLabKnowledgeReader.research_source_knowledge`): `strategy_candidates` with `origin_type = 'research_source'` joined with `research_sources`, only when `research_sources.owner_user_id` is in `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS` (empty: no query at all; research results and Knowledge Bank items of another owner's source are excluded too). Short and two-sided candidates (parked by `research_direction`, migration 099) are left out: Strategy Lab is long-only and must not read a short rule as long knowledge. Each item carries the source title, type and author, the rule text, up to three verified citations with section/page locator and quote (`book_quote`, `figure_analysis`, `user_note`, `ai_interpretation`), missing parameters, concepts, the critic's verdict and overclaim risks, and a `verification` label: `untested_source_claim` (a book recommending a method is a hypothesis), `unsourced_hypothesis` (no verified book or figure citation), `tested_supported`, `tested_not_supported` or `tested_inconclusive` from `research_experiments` of that candidate that end on or before the discovery cut-off. A video rule is an `ai_extracted_rule` (the AI's reading of a transcript). The key includes the candidate's `updated_at`, so a re-extracted source is new knowledge; an unchanged book is never read or paid for again.
- **B items** (`knowledge_bank_results`): `STRATEGY_HISTORICAL_VALIDATION`, `STRATEGY_REGIME_HISTORICAL_VALIDATION` and `CANDIDATE_FAILURE_DIAGNOSIS`, not superseded, dated and ending on or before the cut-off. A regime item names the trend/volatility regime and its result.
- **T items** (`test_learnings`): the latest learning per test entry, never from the holdout (the query and a Python filter).
- **Volatility profiles** (`volatility_profiles`, `select_volatility_profiles`, `attach_volatility_profiles`; merged in #410; on the VPS on `e89d018` since 2026-10-22 (API, Test-Robot and discovery)): the stored Volatility Intelligence profile (`research_robustness_reports`, `report_kind = volatility_profile`, current `report_version`) of every completed experiment that ends on or before the cut-off and is not of another owner's research source: ordinary Research Hub tests (for example `breakout-trend-v2`) and Strategy Lab tests alike, also when the report was computed after the test. Monte Carlo reports are never read.
  - **Derived analysis, not new evidence.** A profile analyses the experiment's own trades, so it never becomes an independent item. It is attached as an `item.volatility` field (`evidence_role: derived_analysis`, `same_trades_as_test`, `interpretation: hypothesis_only`) to the one item that already stands for the experiment, matched by `provenance.research_experiment_id`: the Knowledge Bank `historical_test` (B), else the research result (R). Only when neither is a candidate does it become its own `V` reference (`source: derived_analysis`). The carrier keeps its outcome and evidence quality (`weak` stays `weak`); its `provenance.volatility_profile` records the report id, kind, version, input fingerprint, status, experiment, queue entry, symbol, timeframe and period. A learning (T) that cites the same report keeps only `volatility_report_ids`, so the same trades are presented once.
  - **What the AI sees:** per state (`compressed`, `normal`, `expanded`, `unknown`) the real trades, and only for a state with enough trades (the profile's own floor) net PnL after fees and slippage, win rate, profit factor and positive walk-forward windows; thin states are listed in `insufficient_states` with their trade count only. `worked` and `failed` come from the report and are empty unless the whole report is `READY`; an `INSUFFICIENT_DATA` report shows its reasons and no state results. A state-specific result adds the `volatility` family to the carrier's ranking metadata (so a volatility focus can be chosen); nothing else in its outcome changes.
  - **Holdout and provenance, fail closed** (`volatility_exclusion`, reasons counted in `evidence_summary.volatility_profiles.excluded`): the report's `evidence_partition.holdout` must be `false` and present, the experiment's period (stored exclusive end read as the previous day) must not touch the holdout of the report's timeframe (`touches_holdout`, so the 1m holdout too), the partition's period end must equal the experiment's, and the experiment id, `experiment_ids`, symbol, timeframe and input fingerprint must agree between the row, the report and the experiment. Anything missing or contradicting is excluded, never repaired. Per experiment the newest valid report is used.
  - **Fingerprint.** The carrier's key gains the report's input fingerprint (`B:<id>|V:<16 hex>`), so a new or changed report is new knowledge (`[NYTT]`) and changes the evidence fingerprint; a report row read again (same input, only a later registration) changes nothing and causes no new AI call. An unreadable report table (migration 104 missing) leaves the profiles out and records the error.
- **Research focus.** Up to `STRATEGY_LAB_FOCUS_COUNT` (default 2) combinations of family × symbol × timeframe from the testable universe, scored by the family-tagged knowledge that applies (book knowledge and knowledge that is new since the last completed run weigh more, a scoped match more than an unscoped one), one per family. Example: a breakout book rule and earlier breakout tests on BTC/USD 15m make "breakout on BTC/USD 15m" a focus; the retrieval then finds those tests, their failures, the regime results and the book rule for it.
- **Exploration focus** (`strategy_lab_knowledge.exploration_focus`, prompt v7, owner request 2026-10-25). The knowledge focuses go where most is known, which is where the tested strategies failed, so the AI kept abstaining ("F1/F2 only falsified evidence"). Every run therefore adds one more focus, marked `exploration`: the first of `[TEMPO].prova_tidsramar` (PAPER-ready timeframes, least used by earlier proposals first) on which the family with the most knowledge overall, else the next family, has no failed item scoped to that family, symbol and timeframe. Its support comes from the same family on other timeframes; rule 12 of the system prompt asks the thesis to say the support is transferred and the timeframe untested, and to prefer an exploration focus over abstaining. All other checks (thesis, real references, no invented figures, focus match) apply unchanged. `FOCUS_POLICY_VERSION` joins the evidence fingerprint, so the first run after the change is a new analysis.
- **Ranking** (`knowledge_retrieval.rank_for_research_focus`, `knowledge-focus-retrieval-v1`): family match 40, symbol 15 (unscoped 5), timeframe 10 (unscoped 3), new since the last run 10, contradicting a matched family 5; ties by evidence state, quality and source. At least two relevant items per kind are kept, so a book rule is never crowded out by many test results; at most a third of the items per kind; at most `STRATEGY_LAB_KNOWLEDGE_MAX_ITEMS` (default 30) in total, plus the market statistics. References are numbered per kind in rank order (S1 is the most relevant source).
- **Contradictions.** Per focus, every kept item with outcome `not_supported` or `falsified` of that family on that symbol and timeframe is listed (`[MOTSTRID]`). A proposal for the focus must name at least one of them.
- **New knowledge.** Every run stores the keys of all candidate items (`evidence_summary.item_keys`); the next run marks the new ones (`[NYTT]`, `evidence_summary.new_since_last_run`).
- The prompt gets `[FOKUS]`, `[MOTSTRID]`, `[NYTT]` and the evidence; the internal rows, provenance and keys are never sent.

## Trading thesis (`backend/app/services/strategy_lab_thesis.py`, prompt v4)

Prompt v4 (2026-10-22) only adds how to read volatility analysis: a
`volatility` field or `V` reference is derived analysis of the same trades,
never its own proof; an insufficient state says nothing; a link to a
volatility state is a hypothesis to test, not a verified edge.

Every proposal must first state a testable thesis (`thesis` in the schema):

| Step | Field | Check |
| --- | --- | --- |
| A | `market_problem` | text, at least 15 characters |
| B | `edge_hypothesis`, `edge_basis` (`documented_source_claim`, `observed_test_result`, `market_statistic`, `mechanism_hypothesis`), `causality` (`observed_correlation` or `plausible_mechanism`; there is no "proven"), `causality_note` | the basis must match what is cited: a documented source claim needs a cited S item that is a sourced book or figure rule; an observed test result a cited test whose outcome supported the idea; a market statistic an M item |
| C | `prior_research.supports`, `.contradicts`, `.missing` | every id must exist; at least one supporting item must be research (not only M: `insufficient_research_basis`) |
| D | `rule_rationale` | text; position sizing is fixed for research (`RESEARCH_SIZING`) |
| E | `do_not_use_when` | at least one condition |
| F | `falsification`: `min_trades` (10–5000), `min_net_return_pct` after fees and slippage (0–500), `max_drawdown_pct` (1–60), `min_positive_window_share` (0.3–1), `must_beat_buy_and_hold`, `notes` | bounded numbers |

Also refused: a claim of guaranteed, risk-free or proven profit
(`profit_claim`), any percent figure in the thesis prose that is not in the
evidence, a missing or wrong `focus` (`focus_missing`, `focus_mismatch`:
the proposal's symbols, timeframes and rule families must contain the
focus), and a focus with contradicting evidence the proposal does not name
(`hidden_contradicting_evidence`). The AI may answer with `abstain` and no
proposals; the run then records `abstain_reason` (`ai_abstained: …`,
`no_valid_proposal: <codes>` or `only_duplicates`). A proposal that passes
is stored with `thesis`, `focus`, `knowledge_refs` and
`autopilot_eligible = true`. New capabilities may still be proposed through
`new_capabilities`; they go to the Capability Center as before.

## Test learning (`backend/app/services/strategy_lab_learning.py`)

After every finished Strategy Lab test (queue entry `completed` or
`rejected`) the Test-Robot stores one Research Learning record, without an
AI call:

- **Metrics after fees and slippage:** trades, net return, win rate, max drawdown, average R, share of positive walk-forward windows, mean window return against buy and hold on the same windows, gross result and costs, exit mix (stop, trailing, target, time, rule) and an evidence grade from the validation's trade floors.
- **Problems:** entry rules that rarely all pass, stops or time exits dominating, negative average R, costs at or above the gross result, drawdown above the thesis limit, below buy and hold.
- **Regimes** where it worked and failed: the report's per-regime window returns (now also kept in the queue result, `per_symbol.regimes`), else the Knowledge Bank `STRATEGY_REGIME_HISTORICAL_VALIDATION` items of the test's experiments.
- **Volatility states** (2026-10-22, not deployed; only with `RESEARCH_ROBUSTNESS_REPORTS_ENABLED`): the point-in-time realized-volatility states (`compressed`, `normal`, `expanded`) where the real trades worked and failed, from the Volatility Intelligence profiles stored for the test's experiments before the learning, of the same evidence partition, with a reference to each report (`volatility_states_worked`, `volatility_states_failed`, `volatility_profiles`). The discovery T item carries the states. Monte Carlo figures never enter a learning. See `docs/research-robustness.md`.
- **Comparisons** with other strategies on identical conditions (Strategy Comparison).
- **Overfitting signals:** a positive earlier step that turned non-positive on the next period (`degraded_on_next_period`), several Strategy Lab strategies on the same data (`multiple_testing:<n>`), a large return on a thin sample, the evidence status and `independent: false`.
- **Verdict** against criterion F (`evaluate_falsification`): `insufficient_evidence` when there are fewer trades than the thesis's `min_trades` or the system floor (`RESEARCH_CHALLENGER_MIN_TRADES`) – never "falsified" for that alone; `falsified` when a criterion fails on enough trades or the validation rejected it with evidence level `REJECTED`; `promising` when every criterion holds (still a historical result); `no_thesis` for proposals stored before the thesis.

The record is keyed by queue entry, result fingerprint (result, status,
period, falsification criterion) and learning version: an unchanged result
is never analysed again, a changed one is a new record. It is written after
each lab test in the run and as a catch-up at the start of every nightly
run. The Knowledge Bank keeps receiving the existing `historical-validation`
projection from `persist`; the learning is not a new Knowledge Bank item
type because the Knowledge Bank maintenance normalizes every item and would
fail on an unknown type.

Since 2026-10-22 a batch learning also records the research risk analysis of
its development blocks (`analysis.research_analyses`: CVaR 95 % status and
figure, worst liquidity stress scenario and whether the edge survived, and
the regimes with positive, negative or insufficient decision-time evidence)
and the problems `edge_disappears_under_liquidity_stress` and
`loses_in_regime:<regime>`. Discovery's T items carry
`regimes_positive_evidence`, `regimes_negative_evidence`, `cvar_95_pct` (only
with sufficient evidence) and `edge_survives_liquidity_stress`. Strategy Lab
shows each tested version's combined analysis ("Validation analysis") only
once all its planned test windows finished. See `docs/architecture.md`,
"Research risk analysis: CVaR, liquidity stress and regime performance".

## Autonomous research (`backend/app/services/strategy_lab_autopilot.py`)

With `STRATEGY_LAB_AUTOPILOT_ENABLED=true` the nightly Test-Robot run
(`strategy_lab_maintenance`, after discovery) does the ordinary research
steps without clicks (`strategy-lab-autopilot-v2` since the owner's decision
of 2026-10-27 that the whole chain is self-running). Setting it back to false
pauses all of them at once; everything else keeps working manually.

0. **Free the slots.** A `proposed` proposal without a trading thesis can never be auto-approved and would hold one of discovery's `STRATEGY_LAB_MAX_OPEN_PROPOSALS` slots for ever. After `STALE_PROPOSAL_DAYS` (7) days without a decision the autopilot rejects it (`rejected` event, actor `strategy-lab-autopilot`, `approval_mode = 'autopilot'`, reason `no_thesis_after_7_days`). A proposal the operator decided meanwhile is left alone (`already_decided`).
1. **Approve and build** up to `STRATEGY_LAB_AUTOPILOT_MAX_BUILDS_PER_RUN` (default 2) `proposed` proposals with `autopilot_eligible` and a thesis: transition `proposed -> approved` with `approval_mode = 'autopilot'` and event `auto_approved` (actor `strategy-lab-autopilot`), then the unchanged `build_proposal`. A missing capability ends in `awaiting_code_approval` as before; code work stays the operator's decision and nothing writes code. A proposal the operator already decided is skipped.
2. **Queue a validation batch** (Research Validation v2: every block in order, the holdout last, or no holdout when the idea's chain already has a holdout look; the holdout is decided once for all symbols of the first test, as "Starta test" does, so this profile's own still-pending first test does not count as a look) for every built timeframe and testable symbol of a thesis-bearing `ready_for_test` proposal (`add_profile_test`, `added_by = strategy-lab-autopilot`), at most `STRATEGY_LAB_AUTOPILOT_MAX_PENDING_TESTS` (default 4) autopilot tests (a batch counts as one) waiting or running. The queue lock refuses duplicates; an `auto_test_queued` event per profile and symbol means a test the operator removed ("Ta bort") is not queued again.
3. **Next period** (legacy step entries only; a batch runs all its blocks by itself) only after a `promising` learning (`add_next_step`, `added_by = strategy-lab-autopilot-next-step`). Falsified or thin results stop. The holdout step is queued only when no test of the same idea (`research_evidence_status.lab_chains`) has touched the holdout, so it runs at most once per idea.
4. **Recovery:** an autopilot test that `failed` (an interrupted run, a crashed step) goes back to pending at most `STRATEGY_LAB_AUTOPILOT_MAX_RETRIES` times (default 1); then it stays failed. Rejected and data-skipped tests are never retried.
5. **Full validation** (`queue_full_validations`): for every built strategy of a thesis-bearing `ready_for_test` proposal whose newest Research Hub generation passed on BTC/USD and ETH/USD, the autopilot queues the same `candidate_validation` entry that "Kör full validering" queues (`docs/architecture.md`, "Research Hub to Challenger"): the same `full_validation_refusals` (a symbol untested or failed, PAPER cannot run it, already validated, already queued, or `full_validation_already_ran`: the same tested batches already got a verdict, completed or rejected; a later generation may run again and a technical failure does not count, fixed 2026-10-29 after a rejected DOGE 1d validation was re-queued every few hours), the same period and the unchanged challenger gate; `requested_by = strategy-lab-autopilot`, an `auto_full_validation_queued` event on the proposal, counted against `STRATEGY_LAB_AUTOPILOT_MAX_PENDING_TESTS` (`deferred` with `pending_test_cap` otherwise). A refused candidate is simply tried again the next night. The Test-Robot runs the entry as before; it is still the one run that writes the candidate row.

After every Strategy Lab test in a run the robot records the learning and
runs steps 2–5 (never 0 or 1), so a promising strategy continues the same
night within the caps. Every step is wrapped: a problem with one proposal or
entry is recorded and the rest goes on; a failed step makes the outcome
`partial` or `failed`, never `completed`. The autopilot never changes a
frozen spec or a parameter, never writes, merges or deploys code, and never
touches PAPER, Risk Guard, Champion, agent genomes or LIVE. Promotion to
Challenger is not the autopilot's either: a `validated` candidate is
promoted by the paper-shadow worker's system decision
(`AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED`, `docs/architecture.md`,
"The chain without clicks"), and PAPER Shadow and the Promotion Gate judge it
exactly as an operator-promoted Challenger.

Buttons no longer needed for research when the autopilot is on:
"Godkänn och bygg" for thesis-bearing proposals, "Kör test i Research Hub" /
"Starta test", "Testa nästa period" after a promising step, "Kör igen"
for an interrupted autopilot test (once), "Kör full validering" once both
standard symbols passed, and (with the promotion flag) "Befordra till
Challenger". Still needed: "Godkänn kodarbete"
(and merging/deploying the code), the Knowledge Bank verdict
(`apply_research_verdict.py --apply`), approving a Research Hub AI
parameter proposal, the PENDING → ACTIVE Champion activation and every
`.env`/LIVE decision.

## Approval and build (`backend/app/services/strategy_lab_proposals.py`)

- **Operator check.** The backend checks the operator before every write. `STRATEGY_LAB_APPROVER_EMAILS` (comma-separated Supabase login emails) is compared with the authenticated user's email. An empty list allows nobody (403). The dashboard only shows a button the API marks usable (`can_approve`, `can_reject`, ...).
- **Idempotent.** Every transition is one conditional `UPDATE … WHERE status = ANY(...)` and an event in the same transaction.
  - A repeated click returns the proposal unchanged.
  - Concurrent approvals build once; this is tested against PostgreSQL with three parallel calls.
  - A build that is `building` is only taken over when it is older than 15 minutes, meaning an API or robot process stopped. The nightly robot resumes such builds and approved-but-unbuilt proposals.
  - Candidate ids are deterministic (uuid5 of the frozen spec), and `create_manual_research_candidate` returns an existing row.
- **Build.** For each timeframe, the proposal is compiled to a frozen `research_rule_spec_v1` candidate (`strategy_lab_spec.compile_candidates`):
  - Lineage `strategy-lab-<12 hex>`; design version `strategy-lab-candidates-v<n>-<tf>`; `evidence.origin = strategy_lab_ai` with provenance pointing to the proposal, the discovery run and the AI model.
  - `research_history_candles` 240, and an EMA200 or SMA200 warm-up rule wherever either is read (SMA200 is in the catalog since 2026-10-27: `sma_200`, `sma_200_distance_pct`, `sma_200_warmup_complete`).
  - Smart Money Concepts are in the catalog since 2026-10-27 (owner decision: add, never switch): `break_of_structure` and `change_of_character` (enums), the fair value gap and order block zones (levels, compared only with other levels), `price_in_*` / `in_discount` / `in_premium` (booleans) and the age / `dealing_range_position_pct` numerics, next to the older `fair_value_gap`, `liquidity_sweep_*`, `equal_highs` / `equal_lows` and `market_structure_shift_*`. `docs/architecture.md`, "Smart Money Concepts features". An SMC proposal needs a thesis and passes the same tests as any other. Owner decision 2026-10-28: SMC is only a filter or a confirmation, never the engine: at least one non-SMC entry condition, never more SMC entry conditions than non-SMC ones and never exits of SMC alone (`smc_not_a_filter`; the catalog's `smc_features.role = filter_only` and prompt rule 13; `docs/architecture.md`, "SMC only as a filter").
  - On a 5m strategy the research cadence equals the timeframe.
  - Fixed research sizing (`RESEARCH_SIZING`), so strategies are compared on the same position model.
  - `check_genome` runs the hard blockers candidate validation would hit (contradictions, unverified adapters, entry risk, exit policy, history, max hold, timeframes). A blocker makes the build `build_failed`: a strategy the engine cannot express is never marked built.
  - The data check records the testable symbols per timeframe.
- **Missing capability.** A rule on a declared new capability goes through the Capability Center:
  - The feature builder's resolution may map it to an existing or derived feature. The strategy is then built without code.
  - Otherwise a `needs_feature` candidate gets the gap rows (`research_feature_gaps`) and the classifier events (`research_capability_gap_events`), which the existing capability scripts process.
  - The proposal becomes `awaiting_code_approval`. It carries the gap analysis, a complexity, an estimated Claude Code cost (tokens per gap code at the `advisor` role's Anthropic rates, a rough estimate) and a complete copyable prompt for Claude Code or ChatGPT.
  - "Godkänn kodarbete" records `code_work_approved` and nothing else: no code is written, merged or deployed. After the change ships, "Bygg igen".
  - Without a database for the analysis, the status is `needs_capability`.

## Research Hub and Test-Robot

- **Profiles.** Every built timeframe is a Research Hub profile with key `strategy-lab-<12 hex>-v<n>-<tf>`. `GET /v1/research/profiles` lists them after the fixed profiles (`source: strategy_lab`). The key encodes family, spec and timeframe, and the cadence follows from the timeframe: every closed candle up to 1h, at most hourly above, never below the 900 s runtime poll. So `research_queue.validate_entry` checks a lab entry without a database. The API checks the symbols against the stored build; the robot checks the proposal is still `ready_for_test` and the symbol belongs to it or is BTC/USD or ETH/USD (`check_lab_symbols`). A profile's symbols are the proposal's testable symbols plus BTC/USD and ETH/USD (`lab_profile`, operator decision 2026-10-25), so a strategy proposed for one of them is tested on both with the same frozen rules and can reach the BTC+ETH path to Challenger; a standard symbol the build's data check found without data for that timeframe stays out (the builder checks the standard symbols too), and on an older build that never checked it the robot's data check skips the test with its reason. No profile is written by hand per strategy.
- **Run Test.** In Strategy Lab, "Kör test i Research Hub" opens the Research Hub with the strategy preselected (`#research-hub/profile/<key>`). The operator picks a symbol and clicks "Starta test" (`POST /v1/research/queue`), which appends step 0. The nightly robot or "Kör nu" runs it. An operator approval and build never start a test; with the autopilot on, the robot queues step 0 itself ("Autonomous research"). The link is shown only while at least one testable symbol has no step 0 that is pending, running, completed or rejected (the same rule as `add_profile_test` in the queue, mirrored by `startableSymbols()`); otherwise the card says step 0 is already tested. The Research Hub opens if collapsed, highlights the start form and confirms the preselection, or says the strategy is not a Research Hub profile.
- **Runner.** `backend/scripts/run_strategy_lab_candidates.py --family … --spec v1-5m` loads the one built candidate from `strategy_candidates`. It fails closed for another origin, zero rows or several rows, and runs the step 5b commands unchanged. The orchestrator resolves it for `strategy-lab-*` families (`_resolve_lab_runner`).
- **Next period.** "Testa nästa period (oförändrad strategi)", `POST /v1/research/queue/{id}/next-step`, appends the unchanged frozen spec on the next step once the current step is completed or rejected. It works once per entry and only for legacy Strategy Lab step entries (a validation batch runs every block itself; 409 for a block entry); the fixed profiles still move on through an approved AI proposal. Step 2 is the holdout.

## Overfitting and misleading results

- **Same data for comparison.** Each queue result now stores its cost assumptions (`costs`: fee and slippage bps per side). Strategy Lab results are only marked comparable within the same symbol, timeframe, period and costs (`comparison_key`). A result without costs is shown as not comparable. The full comparison is "Strategy Comparison".
- **Walk-forward.** Every test is the existing purged walk-forward with checkpoints. The steps are sequential, non-overlapping periods.
- **Holdout.** The holdout (block 5; legacy step 2) is never in the discovery evidence. A generation-0 batch runs it once and only when its chain has no holdout look yet; later generations never run it. Its result is labelled by the evidence status and is never called independent.
- **Multiple testing.** `tested_on_same_data` counts the Strategy Lab strategies with a result on the same data. With more than one, the card warns that a good result may be chance. The validation's existing selection-bias evidence (PSR, deflated-Sharpe trial proxy), minimum trades, drawdown limit, benchmarks (buy and hold, SMA trend) and regime labels apply unchanged.
- **No invented numbers.** AI prose with a percentage that is not in the evidence is refused. Every card says "Hypotes – ej testad" until it is built and tested, and results are shown positive and negative alike.
- **Look-ahead.** Features come from closed candles only, and adapters are verified expression trees. A test shows that adding later candles does not change earlier trades. The known simplification is unchanged: fills are at the decision candle's close plus slippage.

## Feedback into AI and Knowledge Bank

- `persist` writes `research_experiments` and the existing `historical-validation` Knowledge Bank projection.
- A rejection gets the existing proposed `TESTED_NOT_SUPPORTED` verdict, which becomes Knowledge Bank state through `apply_research_verdict.py --apply`.
- After a rejected or no-trade test, the Test-Robot's `research_proposal` AI explains it and may propose one allow-listed change.
- The next discovery reads all of these as evidence: R, K and L items, with per-symbol metrics, exit reasons, rule pass counts and rejection reasons, plus the Knowledge Bank regime results (B) and the test learnings (T). It writes lessons per tested Strategy Lab strategy: what worked, what failed and the next step. Strategy Lab shows the latest lessons under "Testresultat".

## API

All endpoints are behind Supabase auth. Writes also need a configured
approver.

- `GET /v1/strategy-lab/proposals`: every proposal with its view flags, `thesis`, `focus`, `knowledge_refs` (resolved, with provenance), `approval_mode` and its Research Hub tests (`tests`, each with its latest `learning`), plus the discovery state (flag, interval, limits, cost today, last runs with `abstain_reason`, lessons, `knowledge_sources_allowed`), the `autopilot` state (flag and caps), `can_decide` and `approvers_configured`.
- `GET /v1/strategy-lab/proposals/{id}`: one proposal with its audit events.
- `POST /v1/strategy-lab/proposals/{id}/approve`: "Approve & Build". 403 without approver rights, 409 when the proposal is no longer `proposed`, 503 when the database is down.
- `POST /v1/strategy-lab/proposals/{id}/reject` `{"reason"}`.
- `POST /v1/strategy-lab/proposals/{id}/retry-build`: from `build_failed`, `needs_capability` or `code_work_approved`.
- `POST /v1/strategy-lab/proposals/{id}/approve-code-work`: records the decision only.
- `POST /v1/research/queue/{id}/next-step`: see "Next period".

## Dashboard

The Strategy Lab tile (`app/dashboard/strategy-lab-workflow.tsx`, pure
mapping in `strategy-lab-proposals-model.ts`, texts in
`t.lab.workflow`) shows:

- The discovery line: on or off, latest run, cost today out of the cap, the budget used including reservations, and a budget-stop notice.
- Per test: the evidence status with its reasons, and the Strategy Comparison (deltas, benchmark, evidence grades, verdict, reasons a pair is not comparable, and a link to the Research Hub for a matching test).
- Per built timeframe: why a symbol is not testable, and the 1m profile note.
- Tabs **Alla** (default), **Nya förslag**, **Under arbete**, **Redo för test**, **Testresultat** and **Avslagna och dubbletter** (`WORKFLOW_TABS`). Every tab is always shown and clickable, also when empty; an empty tab shows its own message ("Inga nya strategiförslag." …) and a chosen tab stays chosen when it empties. Only **Nya förslag** carries a count: the proposals with status `proposed` that wait for a decision (`newProposalCount`), shown as "Nya förslag (3)" and as "Nya förslag" without "(0)" when there are none. A proposal leaves the count as soon as it is approved, by the operator or the autopilot (`approved`/`building`, then `ready_for_test`); rejected, duplicate, failed builds (shown under **Under arbete**), built and tested strategies are never counted. Before 2026-10-22 every tab, including **Alla**, showed its total, empty tabs were hidden and the tab row disappeared without proposals.
- When a proposal becomes `ready_for_test` between two loads of the proposals (a manual "Godkänn & Bygg" reloads at once; an autopilot build is seen by the 60-second poll), Strategy Lab fires the window event `strategy-lab:built` (`notifyStrategyLabBuilt` in `research-hub-model.ts`); the Research Hub then re-reads `GET /v1/research/profiles`, so the new strategy is in its dropdown without a page reload. "Kör test" fires the same event before it opens the Research Hub, and the Hub reports a linked strategy as missing only against a strategy list fetched after the link. The Research Hub header then shows "{n} nya att testa" until a test of the new strategy has started (`docs/architecture.md`, "Research Hub (dashboard)").
- Since 2026-10-24 the AI research has its own tile, **AI-strategiforskning** (`StrategyResearchTile`, nav id `sg-ai-research`, collapsible, below Strategy Lab and the Research Hub): the filter tabs (`StrategyLabWorkflowTabs`) at the top, a chosen step's proposals right under them, and with **Alla** every proposal in the workflow body (`StrategyLabWorkflow`). Both share one state through `StrategyLabWorkflowProvider`. The Strategy Lab tile holds only the strategy library (**Testade strategier** and **Idéer från forskning**), so it is no longer scrolled past the proposals. A built strategy shows "Kör test i Research Hub" only where nothing would queue it: with the autopilot on, a thesis-bearing strategy is queued by the Test-Robot by itself, so it shows "Testerna köas automatiskt …" instead of the button (2026-10-24).

Since 2026-10-25 a proposal card is built like a Strategy Lab library card
(`Expandable`, owner request): a compact three-row header (the newest
finished test's walk-forward curve as a sparkline, `testCurve` over the
`result.windows` a Research Validation v2 block stores, flat for an older
test without windows; the name with
"PAPER-klar"/"Behöver i PAPER", the hypothesis badge, the status and the
delete control; one truncated line with cryptocurrencies, timeframes, tempo,
"Autonom forskning" and the date; per symbol and timeframe the newest
finished test's Research Learning verdict or evidence status, and the
newest finished test's trades, return and drawdown, `proposalHeadline`),
a left edge coloured by that return, and everything below on click. A card
opens by itself while it waits for the operator (approve, code work or a
build retry, `proposalNeedsDecision`).

Opened, each card shows:

- indicators;
- the line naming what PAPER lacks ("PAPER kan inte köra den än: flytt till breakeven, tidsramen 5m …"), from `paper_readiness` (`paperMissingText`);
- a plain explanation, the market problem and the hypothesis (for proposals with a thesis; older ones show why it is proposed), risks and contradicting evidence;
- per test the Research Learning verdict ("Lovande – testas vidare", "Motbevisad av testet", "För lite underlag");
- under "Visa forskningsunderlag": the evidence basis and causality, the research sources with section, quote, evidence type and verification label, the earlier tests and Research Learning results used, the evidence against, what is missing, why these rules, when not to use it, what counts as promising, what each test taught (problems, regimes, overfitting) and, collapsed, the technical references (ids and provenance);
- rules, risk, evidence and similar strategies on demand;
- only the buttons the backend allows.

The Research Hub marks Strategy Lab profiles ("Strategy Lab · …") and
the evidence status of holdout steps, and offers "Testa nästa period".

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `STRATEGY_LAB_DISCOVERY_ENABLED` | `false` | Discovery on or off (kill switch of the `strategy_discovery` role); approval and tests work either way |
| `STRATEGY_LAB_RESEARCH_BRIEF` | `slow-trend-v3` | The owner's research brief ("Research brief"); empty = none |
| `STRATEGY_LAB_PANEL_ENABLED` | `false` | Discovery as the AI panel (Claude Opus → DeepSeek → Claude → Kimi → Claude, "AI panel"); off = the single `strategy_discovery` call |
| `KIMI_API_KEY` | empty | Moonshot Kimi key for the panel's `kimi_review` step |
| `KIMI_API_BASE_URL` | `https://api.moonshot.ai/v1` | Kimi's OpenAI-compatible API base |
| `STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS` | 24 | Minimum time between completed runs (1 to 720) |
| `STRATEGY_LAB_MAX_PROPOSALS_PER_RUN` | 2 | Proposals considered per run (1 to 5) |
| `STRATEGY_LAB_MAX_AI_CALLS_PER_RUN` | 2 | Calls per run, including the one retry (1 to 3) |
| `STRATEGY_LAB_DAILY_COST_LIMIT_USD` | 0.50 | Strategy Lab AI spend per UTC day; production `/etc/tradingcenter/.env` sets 1.50 (owner, confirmed 2026-10-25) |
| `STRATEGY_LAB_MAX_OPEN_PROPOSALS` | 6 | No discovery while this many wait for a decision |
| `STRATEGY_LAB_TIMEFRAMES` | `1,5,15,30,60,180,240,1440` | Candidate timeframes (minutes); 1m only on the bounded 1m profile and only where 1m candles exist |
| `STRATEGY_LAB_EXTRA_SYMBOLS` | empty | Symbols beyond `MARKET_DATA_SYMBOLS` and the profile symbols |
| `STRATEGY_LAB_APPROVER_EMAILS` | empty | Who may decide; empty means nobody |
| `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS` | empty | Supabase user ids (UUIDs) whose research sources discovery may read; empty means none |
| `STRATEGY_LAB_KNOWLEDGE_MAX_ITEMS` | 30 | Research items in the evidence pack (5 to 80; market statistics come on top) |
| `STRATEGY_LAB_FOCUS_COUNT` | 2 | Research focuses per run (1 to 4) |
| `STRATEGY_LAB_AUTOPILOT_ENABLED` | `false` | Research-only autopilot on or off (the pause switch) |
| `STRATEGY_LAB_AUTOPILOT_MAX_BUILDS_PER_RUN` | 2 | Proposals the autopilot approves and builds per run (1 to 10) |
| `STRATEGY_LAB_AUTOPILOT_MAX_PENDING_TESTS` | 4 | Autopilot tests waiting or running at once (1 to 20) |
| `STRATEGY_LAB_AUTOPILOT_MAX_RETRIES` | 1 | Automatic retries of a failed autopilot test (0 to 3) |
| `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` | `false` | The paper-shadow worker promotes validated candidates to Challenger with a system decision (not a Strategy Lab setting; owner decision 2026-10-27) |
| `AUTONOMOUS_CHALLENGER_MAX_PER_CYCLE` | 1 | Candidates promoted per paper-shadow cycle |

## Operator procedure for the knowledge-driven chain (done on the VPS; autopilot flag verified `true` 2026-10-27)

1. Migration 100 through the "Deploy VPS" `migrate` mode with `100_strategy_lab_research_chain.sql` (or `--apply-explicit 100_strategy_lab_research_chain.sql --acknowledge-legacy-ledger`). The API and the Test-Robot read and write the new columns and table, so apply it before moving either.
2. API release (`deploy-api`) and the Test-Robot with `deploy/setup-research-orchestrator.sh <sha>`.
3. `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS=<operator's Supabase user id>` in `/etc/tradingcenter/.env`, so the operator's uploaded books and videos reach discovery.
4. Optionally `STRATEGY_LAB_AUTOPILOT_ENABLED=true` (and the caps). Without it, everything stays manual as before.
5. Watch the first nights: discovery runs with `abstain_reason`, `auto_approved` events, autopilot entries in the queue (`added_by = strategy-lab-autopilot`) and `strategy_lab_test_learnings` rows.

## Operator procedure for the four-gap follow-up (done on the VPS on 2026-10-21, steps 1–3)

1. Migration 097 through the "Deploy VPS" `migrate` mode with `097_strategy_lab_ai_reservations.sql` (or `--apply-explicit 097_strategy_lab_ai_reservations.sql --acknowledge-legacy-ledger`). The API and Test-Robot need it before they reserve AI cost.
2. API release (`deploy-api`) and the Test-Robot with `deploy/setup-research-orchestrator.sh <sha>`.
3. `STRATEGY_LAB_TIMEFRAMES` in `/etc/tradingcenter/.env`, if set, overrides the new default; add `1` there to allow 1m.
4. 1m tests need 1m candles for 2023-09-01 – 2024-02-29 in `historical_candles`. Importing them is a separate decision; without them 1m is shown as not testable.

## Operator procedure (not yet done on the VPS)

1. Apply migration 095: `--apply-explicit 095_strategy_lab_proposals.sql --acknowledge-legacy-ledger` (`docs/migration-ledger-legacy.md`), or the "Deploy VPS" `migrate` mode with that file.
2. Set `STRATEGY_LAB_APPROVER_EMAILS` (and, when wanted, `STRATEGY_LAB_DISCOVERY_ENABLED=true`) in `/etc/tradingcenter/.env`.
3. Move the API to the release (`docs/api-release-operations.md`) and the Test-Robot timer with `deploy/setup-research-orchestrator.sh <sha>` (`docs/worker-release-operations.md`).
4. Optional first run without waiting for the discovery timer (00, 06, 12, 18; `tradingcenter-strategy-lab-discovery.timer`, installed by `deploy/setup-research-orchestrator.sh`): `PYTHONPATH=$PWD .venv/bin/python scripts/run_research_orchestrator.py discover` from the release's `backend/`. Set the environment as for every research script.

## Not implemented

- **No automatic code agent.** Code work for a missing capability is only a recorded decision plus a copyable prompt. There is no flow that writes code, opens a PR or deploys on its own; the autopilot stops at `awaiting_code_approval`.
- **No semantic text search.** Knowledge is found by catalog-based families, scope and ranking, not by embeddings; a book idea whose rules use none of the catalog features or family words gets no family and only competes on scope.
- **Regimes in the learning** are the trend/volatility labels the validation already computes; there is no new regime model.
- **One Strategy Lab test is one symbol and one timeframe.** A proposal for several symbols and timeframes is several tests, so a result on BTC/USD 5m is never taken for ETH/USD.
- **Short, leverage and margin** strategies are refused, because the research engine is long-only spot.
- **CPCV and PBO** stay deferred, as in "Selection Bias Evidence v1".

## Tests

- `backend/tests/test_strategy_lab_spec.py`: validation, fingerprints, compilation, executability in the research backtest, no look-ahead, no PAPER authority.
- `test_strategy_lab_discovery.py`: mocked DeepSeek answers, gates, budget reservation and release, retries, duplicates, holdout filter v2 (holdout periods and undated verdicts excluded), universe.
- `test_strategy_lab_paper_capabilities.py`: the capability list comes from PAPER's own check (a rule PAPER learns changes the list, the fingerprint and an existing proposal's label), readiness per compiled timeframe, fast and synthetic timeframes (30m ready only while the feed has a native 30m interval, 3h never), tempos, the `prioritera` order and `prova_tidsramar`, `[PAPER]`/`[TEMPO]` in the prompt and the run summary, a new PAPER rule makes the next run a new analysis, packs without capabilities unchanged, the dashboard view.
- `test_strategy_lab_one_minute.py`: 1m steps and windows, build and cadence, EMA200 warm-up, queue validation, robot environment, missing 1m data.
- `test_strategy_comparison.py`: identical-condition rule, blockers, deltas, grades, verdicts, suggestions without queuing.
- `test_research_evidence_status.py`: development/validation, chain-unseen, exposed and unverified holdouts, chains across proposals and cited results.
- `test_strategy_lab_proposals.py`: approval, rejection, idempotency, concurrency, build failure and retry, Capability Center, code approval.
- `test_strategy_lab_research_hub.py`: profiles, queue validation, next step, lab runner, robot resolution, API with permission checks.
- `test_strategy_lab_knowledge.py`: book, figure, video and hypothesis items with their evidence types and verification labels, families, focus selection (breakout on BTC/USD 15m finds earlier breakout tests, failures and the book rule), ranking, cap and per-kind reserve, new-knowledge marking, fingerprint stability, owner isolation, no holdout in the queries, cited book rules resolved to their section.
- `test_strategy_lab_thesis.py`: thesis required (steps A–F), bounded criteria, invented ids and quotes refused, market statistics alone refused, edge basis vs citations, hidden contradictions, focus, no profit claims or invented figures, old proposals unchanged, falsification verdicts.
- `test_strategy_lab_autopilot.py`: build and queue without clicks, disabled = nothing, only thesis proposals, caps, Capability Center stop, one bad proposal does not block, concurrent queueing creates each test once, a removed test is not re-queued, learnings and their verdicts, promising steps continue and falsified ones stop, the holdout once per idea, bounded retries, one strategy does not touch another, no PAPER/Risk Guard/LIVE code paths, missing or broken database reported as unavailable/failed.
- `test_strategy_lab_research_chain_postgres.py`: the whole chain against PostgreSQL with a synthetic book and a mocked DeepSeek (book → discovery → thesis proposal with provenance → autopilot build and queue → robot outcome → learning once → next step → the next discovery reads T and B → unchanged knowledge costs nothing → a provider error is a failure), another user's book never in the prompt, PAPER/Risk Guard/execution tables unchanged; append-only learnings; the thesis check in the database. Needs `TEST_DATABASE_URL`.
- `test_strategy_lab_postgres.py`: real repository, concurrent approvals, append-only audit, stale builds, single-flight discovery runs, cost per day, concurrent AI reservations, settlement and interrupted runs, Capability Center rows. Needs `TEST_DATABASE_URL`.
- Frontend: `app/dashboard/strategy-lab-proposals-model.test.ts` and `research-hub-model.test.ts` (`npm test`).
