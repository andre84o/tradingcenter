# Strategy Lab: AI strategy discovery, approval and automatic build

**Status:** implemented 2026-10-21 (#382, migration 095). **Deployed on the VPS on 2026-10-21:** migration 095 through Deploy VPS `migrate` (`MIGRATE_OK 3aa99ab…`), API on `ae79b4f` through `deploy-api` (`DEPLOY_API_OK ae79b4f…`, rollback `9cf6998`), Test-Robot and "Kör nu" pinned to the `ae79b4f` release with `setup-research-orchestrator.sh`; `STRATEGY_LAB_APPROVER_EMAILS` and `STRATEGY_LAB_DISCOVERY_ENABLED=true` set. **Verified on `ae79b4f`:** the first discovery run completed (1 DeepSeek call, 0.0032 USD) and both proposals were refused as `invalid_timeframe` because the AI wrote the strategy's own timeframe as a number; since the follow-up fix such a rule means `signal`. Approval, build and a Strategy Lab test are not yet verified in production.

The flow uses existing parts of TradingCenter and adds no parallel system:

```text
DeepSeek discovers (Test-Robot, nightly, budget-capped)
  -> strict validation and duplicate check (Python)
  -> proposal in Strategy Lab ("AI-förslag")
  -> operator: Approve & Build / Reject      (backend-checked operator allow-list)
  -> automatic build: frozen research_rule_spec_v1 candidates (existing rule engine)
     or Capability Center + copyable Claude Code prompt when a capability is missing
  -> Research Hub profile per timeframe, "Starta test" by the operator
  -> Test-Robot runs the step 5b chain (walk-forward, checkpoints, persist)
  -> research_experiments + Knowledge Bank projection + queue result
  -> back into the next discovery's evidence pack and into Strategy Lab "Testresultat"
```

Research only. No step grants PAPER, Risk Guard, Champion, promotion or
LIVE authority. Approval never starts a test, a deploy, a merge or a code
change. A built strategy is a research candidate (`research_only: true`;
PAPER activation refuses research genomes).

## What is reused

| Need | Existing component | How |
| --- | --- | --- |
| Executable strategies without generated code | `research_rule_spec_v1` (`strategy_registry._research_rule_spec_signal`) | Entry rules ALL and exit rules ANY over Quant snapshot features on closed candles. Comparisons between two indicators become verified `derived_expression` feature adapters (`research_feature_builder`), an allow-listed expression tree that runs no code. |
| Stops, targets, trailing | `research_entry_risk` (`atr-entry-risk-v1`), `research_exit_policy` (`research-exit-policy-v2`), `research_max_hold_minutes` | Compiled from the spec's risk block. |
| Testing | Research Test-Robot (`run_research_orchestrator.py`) and the step 5b chain (`run_breakout_trend_candidates.py`: create, validate with PostgreSQL checkpoints, report, diagnose, persist) | The new `run_strategy_lab_candidates.py` loads the built candidate from the database and reuses every step 5b command unchanged. |
| Test periods and holdout | `research_test_profiles.TEST_STEPS` | Step 0 in-sample 2020–2021, step 1 out-of-sample 2022–2023, step 2 2024-01-01 – 2026-06-30 = holdout for Strategy Lab. |
| Data quality | `research_data_check` (`data-check-v1`) | Decides which symbol and timeframe combinations are testable, before discovery and at build time. |
| AI and cost | `AIProviderClient`, `AIBudgetGuard`, `ai_usage` | New role `strategy_discovery`: DeepSeek Flash, JSON mode, low reasoning effort. Cost is recorded as `strategy_lab:discovery`. |
| Missing indicators | Capability Center: `build_candidate_feature_resolution`, `research_feature_gaps`, the gap classifier and `research_capability_gap_events` | The existing capability scripts pick up the gap (decisions, approval requests, operator review). |
| Knowledge | Knowledge Bank (`historical-validation` projection in `persist`, `STRATEGY_FAMILY_VERDICT`), `historical_research_hypotheses` | These feed results into discovery. No parallel memory. |
| AI parameter follow-up | `research_ai_proposals`, `research_parameter_overrides` | Works on Strategy Lab strategies: an approved change runs as a derived candidate on the next step. |
| Names and numbers | `strategy_names`, migration 091 triggers | Every built candidate gets a human name and a `strategy_number`. |

## Data model (migration 095)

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

Statuses: `proposed`, `approved`, `building`, `ready_for_test`, `rejected`,
`duplicate`, `build_failed`, `needs_capability`, `awaiting_code_approval`,
`code_work_approved`.

## Discovery (`backend/app/services/strategy_lab_discovery.py`)

**Schedule.** Discovery runs at the start of the nightly Test-Robot run
(`run`, not `run --requested` and not `--entry`), and by hand with
`scripts/run_research_orchestrator.py discover [--force]`. It never blocks
the tests: failures are recorded in the run row and logged.

**Gates.** These run first and cost no AI:

1. `STRATEGY_LAB_DISCOVERY_ENABLED`, which is also the `strategy_discovery` role's kill switch.
2. Interval since the last completed run (`STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS`, default 24).
3. One run at a time, using an advisory lock and the running row. A running row older than 2 h is failed as interrupted.
4. Proposals still waiting for the operator, at most `STRATEGY_LAB_MAX_OPEN_PROPOSALS` (default 6).
5. Strategy Lab AI spend since UTC midnight below `STRATEGY_LAB_DAILY_COST_LIMIT_USD` (default 0.50). The global `AI_*` budget guard also applies to every call.

**Universe.** The candidate symbols are `MARKET_DATA_SYMBOLS`, the research
profile symbols and `STRATEGY_LAB_EXTRA_SYMBOLS`. The candidate timeframes
are `STRATEGY_LAB_TIMEFRAMES` (default `5,15,30,60,180,240,1440`; 30m and
180m are synthesized from 15m and 60m). A combination is testable when
`historical_candles` passes `data-check-v1` for both step 0 and step 1.
Holdout coverage is recorded separately. 1m is excluded on purpose: a
two-year 1m walk-forward is far heavier, and the 1m history is not imported
for those periods. Nothing assumes BTC, ETH or 5m.

**Evidence pack.** It is deterministic and every item has an id the AI must
cite:

- R: completed research experiments with their rules and metrics.
- K: Knowledge Bank `STRATEGY_FAMILY_VERDICT` items.
- H: historical regime hypotheses.
- P: PAPER learning findings.
- M: per-symbol market regimes per year: return, days above EMA200, volatility and drawdown.
- L: Strategy Lab test results from the queue.

It also lists earlier proposals. If the fingerprint of the pack, the
universe and the earlier proposals equals that of the last completed run,
the run is skipped, so the same analysis is never paid for twice.

**Holdout.** Discovery only sees data up to the end of step 1:

- research results with `evaluation_end` on or before 2023-12-31;
- regime statistics up to that day;
- Strategy Lab results of steps 0 and 1;
- PAPER findings only when they start after the holdout (2026-06-30).

The last test step therefore stays data the proposing AI never saw. The
Research Hub marks that step "holdout".

**AI call.**

- Role `strategy_discovery`, DeepSeek Flash, `max_output_tokens` 8000.
- At most `STRATEGY_LAB_MAX_AI_CALLS_PER_RUN` (default 2): one retry, and only for an unreadable or truncated answer.
- Provider retries for 429/5xx and the timeouts come from `AIProviderClient`.
- A budget block is recorded as a skip; a provider error is recorded as a failure.
- The prompt names the catalog, the universe, the evidence, the earlier ideas and a JSON schema. It asks for at most `STRATEGY_LAB_MAX_PROPOSALS_PER_RUN` (default 2) proposals and for lessons on the tested Strategy Lab strategies.

**Validation** (`backend/app/services/strategy_lab_spec.py`,
`strategy-lab-spec-v1`). Anything outside the following is refused; nothing
is repaired:

- The indicator catalog: numeric features with bounds, sign-only MACD, booleans, enums, and price levels that may only be compared with each other.
- Operators `gt gte lt lte between eq`.
- Timeframes and symbols only from the testable universe. A rule's timeframe is `signal` (the strategy's own timeframe; a number equal to a one-timeframe strategy's timeframe means the same) or a confirmation timeframe above every strategy timeframe.
- Long-only spot: any `direction` other than long, or a `short`, `leverage`, `margin`, `code`, `python` or `script` field, makes the proposal invalid.
- Bounded risk.
- At least one supporting evidence id that exists in the pack. Unknown ids are dropped.
- Every percent figure in the prose must exist in the evidence, so an invented return makes the proposal invalid.
- A new capability must be declared, named and used.

**Duplicates.**

- Exact `spec_fingerprint` (rules, risk, symbols, timeframes; the name plays no part): not stored.
- Same entry and exit rules as an existing `research_rule_spec_v1` candidate of any origin: not stored.
- Same `logic_fingerprint` as a stored proposal, meaning the same idea on other symbols or timeframes: stored as `duplicate`, unless the earlier one was rejected or failed and the AI gives `revisit.what_changed` (new evidence).
- Feature/operator overlap of at least 0.6 with a proposal or candidate: stored in `similar_to`, shown to the operator.

## Approval and build (`backend/app/services/strategy_lab_proposals.py`)

- **Operator check.** The backend checks the operator before every write. `STRATEGY_LAB_APPROVER_EMAILS` (comma-separated Supabase login emails) is compared with the authenticated user's email. An empty list allows nobody (403). The dashboard only shows a button the API marks usable (`can_approve`, `can_reject`, ...).
- **Idempotent.** Every transition is one conditional `UPDATE … WHERE status = ANY(...)` and an event in the same transaction.
  - A repeated click returns the proposal unchanged.
  - Concurrent approvals build once; this is tested against PostgreSQL with three parallel calls.
  - A build that is `building` is only taken over when it is older than 15 minutes, meaning an API or robot process stopped. The nightly robot resumes such builds and approved-but-unbuilt proposals.
  - Candidate ids are deterministic (uuid5 of the frozen spec), and `create_manual_research_candidate` returns an existing row.
- **Build.** For each timeframe, the proposal is compiled to a frozen `research_rule_spec_v1` candidate (`strategy_lab_spec.compile_candidates`):
  - Lineage `strategy-lab-<12 hex>`; design version `strategy-lab-candidates-v<n>-<tf>`; `evidence.origin = strategy_lab_ai` with provenance pointing to the proposal, the discovery run and the AI model.
  - `research_history_candles` 240, and an EMA200 warm-up rule wherever EMA200 is read.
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

- **Profiles.** Every built timeframe is a Research Hub profile with key `strategy-lab-<12 hex>-v<n>-<tf>`. `GET /v1/research/profiles` lists them after the fixed profiles (`source: strategy_lab`). The key encodes family, spec and timeframe, and the cadence follows from the timeframe: every closed candle up to 1h, at most hourly above, never below the 900 s runtime poll. So `research_queue.validate_entry` checks a lab entry without a database. The API checks the symbols against the stored build; the robot checks the proposal is still `ready_for_test` and the symbol belongs to it. No profile is written by hand per strategy.
- **Run Test.** In Strategy Lab, "Kör test i Research Hub" opens the Research Hub with the strategy preselected (`#research-hub/profile/<key>`). The operator picks a symbol and clicks "Starta test" (`POST /v1/research/queue`), which appends step 0. The nightly robot or "Kör nu" runs it. Approval and build never start a test.
- **Runner.** `backend/scripts/run_strategy_lab_candidates.py --family … --spec v1-5m` loads the one built candidate from `strategy_candidates`. It fails closed for another origin, zero rows or several rows, and runs the step 5b commands unchanged. The orchestrator resolves it for `strategy-lab-*` families (`_resolve_lab_runner`).
- **Next period.** "Testa nästa period (oförändrad strategi)", `POST /v1/research/queue/{id}/next-step`, appends the unchanged frozen spec on the next step once the current step is completed or rejected. It works once per entry and only for Strategy Lab tests; the fixed profiles still move on through an approved AI proposal. Step 2 is the holdout.

## Overfitting and misleading results

- **Same data for comparison.** Each queue result now stores its cost assumptions (`costs`: fee and slippage bps per side). Strategy Lab results are only marked comparable within the same symbol, timeframe, period and costs (`comparison_key`). A result without costs is shown as not comparable.
- **Walk-forward.** Every test is the existing purged walk-forward with checkpoints. The steps are sequential, non-overlapping periods.
- **Holdout.** Step 2 is never in the discovery evidence. The operator decides whether a holdout run is worth it, and it can run only once per entry.
- **Multiple testing.** `tested_on_same_data` counts the Strategy Lab strategies with a result on the same data. With more than one, the card warns that a good result may be chance. The validation's existing selection-bias evidence (PSR, deflated-Sharpe trial proxy), minimum trades, drawdown limit, benchmarks (buy and hold, SMA trend) and regime labels apply unchanged.
- **No invented numbers.** AI prose with a percentage that is not in the evidence is refused. Every card says "Hypotes – ej testad" until it is built and tested, and results are shown positive and negative alike.
- **Look-ahead.** Features come from closed candles only, and adapters are verified expression trees. A test shows that adding later candles does not change earlier trades. The known simplification is unchanged: fills are at the decision candle's close plus slippage.

## Feedback into AI and Knowledge Bank

- `persist` writes `research_experiments` and the existing `historical-validation` Knowledge Bank projection.
- A rejection gets the existing proposed `TESTED_NOT_SUPPORTED` verdict, which becomes Knowledge Bank state through `apply_research_verdict.py --apply`.
- After a rejected or no-trade test, the Test-Robot's `research_proposal` AI explains it and may propose one allow-listed change.
- The next discovery reads all of these as evidence: R, K and L items, with per-symbol metrics, exit reasons, rule pass counts and rejection reasons. It writes lessons per tested Strategy Lab strategy: what worked, what failed and the next step. Strategy Lab shows the latest lessons under "Testresultat".

## API

All endpoints are behind Supabase auth. Writes also need a configured
approver.

- `GET /v1/strategy-lab/proposals`: every proposal with its view flags and its Research Hub tests (`tests`), plus the discovery state (flag, interval, limits, cost today, last runs, lessons), `can_decide` and `approvers_configured`.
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

- The discovery line: on or off, latest run, cost today out of the cap.
- Tabs **AI-förslag**, **Pågår**, **Redo för test**, **Testresultat** and **Avslagna och dubbletter**.
- Above the existing list, which is now titled **Strategibibliotek**.

Each card shows:

- name, cryptocurrencies, timeframes, indicators;
- a plain explanation, why it is proposed, risks and contradicting evidence;
- the status and the hypothesis badge;
- rules, risk, evidence and similar strategies on demand;
- only the buttons the backend allows.

The Research Hub marks Strategy Lab profiles ("Strategy Lab · …") and
holdout steps, and offers "Testa nästa period".

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `STRATEGY_LAB_DISCOVERY_ENABLED` | `false` | Discovery on or off (kill switch of the `strategy_discovery` role); approval and tests work either way |
| `STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS` | 24 | Minimum time between completed runs (1 to 720) |
| `STRATEGY_LAB_MAX_PROPOSALS_PER_RUN` | 2 | Proposals considered per run (1 to 5) |
| `STRATEGY_LAB_MAX_AI_CALLS_PER_RUN` | 2 | Calls per run, including the one retry (1 to 3) |
| `STRATEGY_LAB_DAILY_COST_LIMIT_USD` | 0.50 | Strategy Lab AI spend per UTC day |
| `STRATEGY_LAB_MAX_OPEN_PROPOSALS` | 6 | No discovery while this many wait for a decision |
| `STRATEGY_LAB_TIMEFRAMES` | `5,15,30,60,180,240,1440` | Candidate timeframes (minutes) |
| `STRATEGY_LAB_EXTRA_SYMBOLS` | empty | Symbols beyond `MARKET_DATA_SYMBOLS` and the profile symbols |
| `STRATEGY_LAB_APPROVER_EMAILS` | empty | Who may decide; empty means nobody |

## Operator procedure (not yet done on the VPS)

1. Apply migration 095: `--apply-explicit 095_strategy_lab_proposals.sql --acknowledge-legacy-ledger` (`docs/migration-ledger-legacy.md`), or the "Deploy VPS" `migrate` mode with that file.
2. Set `STRATEGY_LAB_APPROVER_EMAILS` (and, when wanted, `STRATEGY_LAB_DISCOVERY_ENABLED=true`) in `/etc/tradingcenter/.env`.
3. Move the API to the release (`docs/api-release-operations.md`) and the Test-Robot timer with `deploy/setup-research-orchestrator.sh <sha>` (`docs/worker-release-operations.md`).
4. Optional first run without waiting for 02:00: `PYTHONPATH=$PWD .venv/bin/python scripts/run_research_orchestrator.py discover` from the release's `backend/`. Set the environment as for every research script.

## Not implemented

- **No automatic code agent.** Code work for a missing capability is only a recorded decision plus a copyable prompt. There is no flow that writes code, opens a PR or deploys on its own.
- **One Strategy Lab test is one symbol and one timeframe.** A proposal for several symbols and timeframes is several tests, so a result on BTC/USD 5m is never taken for ETH/USD.
- **Short, leverage and margin** strategies are refused, because the research engine is long-only spot.
- **CPCV and PBO** stay deferred, as in "Selection Bias Evidence v1".

## Tests

- `backend/tests/test_strategy_lab_spec.py`: validation, fingerprints, compilation, executability in the research backtest, no look-ahead, no PAPER authority.
- `test_strategy_lab_discovery.py`: mocked DeepSeek answers, gates, budget, retries, duplicates, holdout filter, universe.
- `test_strategy_lab_proposals.py`: approval, rejection, idempotency, concurrency, build failure and retry, Capability Center, code approval.
- `test_strategy_lab_research_hub.py`: profiles, queue validation, next step, lab runner, robot resolution, API with permission checks.
- `test_strategy_lab_postgres.py`: real repository, concurrent approvals, append-only audit, stale builds, single-flight discovery runs, cost per day, Capability Center rows. Needs `TEST_DATABASE_URL`.
- Frontend: `app/dashboard/strategy-lab-proposals-model.test.ts` and `research-hub-model.test.ts` (`npm test`).
