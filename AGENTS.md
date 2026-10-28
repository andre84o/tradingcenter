# AGENTS.md

## Read this first

**Important: read `docs/multi-venue-masterplan.md` in full before you start coding or changing anything.** It is the governing plan, adopted by the owner, for Kraken + OKX, Spot, Futures and LONG/SHORT: venue integrity (a Kraken price never prices an OKX order), capital and Risk Guard rules, agent ownership, merge and VPS rules, and what must not be done. Its commits and statuses are snapshots; verify them against `main` and the VPS.

Document hierarchy (one plan, no competing instructions):

1. `AGENTS.md` (this file): mandatory working and safety rules.
2. `docs/multi-venue-masterplan.md`: the governing development plan.
3. `docs/multi-venue-inventory.md`: verified inventory, the actual PR order (P0–P11) and status per PR, migration and service.
4. `docs/architecture.md`: system architecture.
5. The area documents in `docs/` (table below): technical contracts and operating procedures.
6. `README.md`: overview and entry point to the right document.

When documents disagree on a fact, current verified code on `main` and verified operations win, and the stale document is corrected in the same change. An owner's decision recorded in these documents is never changed without the owner's explicit approval.

Before changing TradingCenter, read `README.md` and `docs/architecture.md` and inspect the current implementation on `main`. Do not create duplicate systems for behavior that already exists.

## Owner's standing decision 2026-10-27: merge and deploy your own PRs

The owner decided on 2026-10-27, in chat with a code agent, that this is the
default for every code agent from now on, without being reminded:

1. **A PR you open, you merge** once its required checks are green (the
   `pytest` shards, the Claude Approvals check where it runs) and you have
   re-read the diff. This is the owner's approval of the merge in the sense
   of the masterplan's section 12 ("Före merge", point 9). Never merge a red
   or conflicted PR, and never someone else's PR.
2. **If the merged change needs the VPS, you make it happen** in the same
   task, through the documented procedures only (`docs/staged-backend-release.md`,
   `docs/api-release-operations.md`, `docs/worker-release-operations.md`,
   the setup scripts, and `--apply-explicit … --acknowledge-legacy-ledger`
   for a migration the PR adds): stage and lock the release, switch the
   services that run changed code, install what the PR adds, and verify.
   Use the "Deploy VPS" workflow or ask the VPS session (brave-phoenix,
   Remote Control on the VPS) to run the steps; read its result before you
   report.
3. **Document it**: the release, switches, migrations and verification go
   into `docs/multi-venue-inventory.md` (and the area document) in a
   follow-up docs PR, which you also merge.

What this standing decision does **not** cover, and still needs the owner's
explicit decision each time: enabling LIVE; turning on a flag that changes
PAPER trading behavior or starts a dormant worker (for example
`PAPER_CHAMPION_EXECUTION_ENABLED`, the futures worker or execution flags);
a futures or SHORT permission; raising a risk limit or the leverage ceiling;
a `.env` change; an OKX import or validation that needs
`--long-range-approved`; and the owner-only steps that the area documents
reserve for the owner (for example reinstalling the root-owned deploy
entrypoint, `docs/manual-vps-deploy.md`). Everything else in this file still
applies.

## Owner's decision 2026-10-27: the strategy chain is self-running

The owner decided on 2026-10-27 ("vi har sagt att hela systemet ska vara
självgående, så systemet ska skapa nya strategier, validera och förbereda
för att ersätta"; "ja, bygg kedjan helt självgående") that the chain from
discovery to a validated, Challenger-ready strategy runs without a person,
through the **existing** gates only. Concretely (`docs/architecture.md`,
"The chain without clicks"; `docs/strategy-lab-ai-discovery.md`,
"Autonomous research"): the research-only autopilot queues the full
validation a strategy earned on both standard symbols, the paper-shadow
worker promotes a `validated` candidate to Challenger with a
`system_decision` (`AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED`), PAPER Shadow
and the Promotion Gate judge it unchanged, and a strategy that failed in
PAPER (risk classes v2, `strategy_paper_verdicts`) is never promoted or
assigned again, and the colony gives an agent the risk classes paused the
next validated strategy itself (`PAPER_AUTONOMOUS_REPLACEMENT_ENABLED`,
migration 119, `docs/architecture.md`, "Autonomous replacement").

The decision changes who clicks, never what is checked. Build the chain
only out of the existing components (`manual_promotion_refusals`,
`full_validation_refusals`, PAPER Shadow, Promotion Gate, Risk Guard, the
risk classes), never a shortcut past one of them; do not lower a gate,
shorten a Shadow, or add a path that puts an unvalidated or failed strategy
into PAPER. What stays a person's: PENDING → ACTIVE activation of a
Champion, `PAPER_CHAMPION_EXECUTION_ENABLED`, every `.env` change and LIVE.

## Research Learning isolation mode

TradingCenter supports isolated heavy Research Learning validation.

When:

```text
RESEARCH_ISOLATED_RUNNER_ENABLED=true
```

service ownership is split deliberately:

- `tradingcenter-research.service` owns the normal Research Learning pipeline: ingestion, transcription, media/vision analysis, rule extraction, Feature Builder/re-extraction work, orchestration and other non-isolated research stages.
- `tradingcenter-research-review.service` owns the separate `research_rules_critic` review of extracted rules.
- `tradingcenter-research-runner.service` owns heavy candidate validation through the `candidate-validation` task. When that queue is idle, the same isolated runner may claim one persisted `closed_learning_evolution_runs` job: the bounded D4 → E1–E4 research-only rule chain, and with `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED=true` also `parameter_genome` runs; with `RESEARCH_AUTO_CHALLENGER_ENABLED=true` it bridges fully gated SUCCESS into the Challenger Registry when idle. Candidate validation always has priority.

When isolation is enabled, the normal research worker MUST NOT claim candidate-validation jobs or heavy closed-learning evolution jobs. Do not move validation/evolution back into the normal research worker and do not start a second manual process for the same job.

## Runtime PAPER learning ownership

`tradingcenter-learning.service` owns runtime PAPER outcome production and
every automatic learning track, each behind its own default-off flag:
descriptive PAPER Learning Analysis (`LEARNING_AUTO_PAPER_ANALYSIS_ENABLED`),
its hand-off to Autonomous Strategy Evolution
(`LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED`), loss-only research
(`LEARNING_AUTO_LOSS_RESEARCH_ENABLED`), historical hypothesis discovery
(`LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED`), Strategy Advisor autonomy
(`ADVISOR_AUTO_HYPOTHESIS_ENABLED`, `ADVISOR_FOLLOWUP_ENABLED`) and the daily
AI explanation of the advisor report (`ADVISOR_AI_AUTO_SYNTHESIS_ENABLED`,
at most one `advisor`-role call per interval, only on a changed diagnosis). Do not move
any of them into `tradingcenter-research.service` or
`tradingcenter-research-runner.service`.

With the analysis flag alone, automatic PAPER analysis only persists Learning
Analyzer runs/findings when the dataset fingerprint changes. With the
evolution flag it may create at most one `post_trade` candidate per analysis
run and queue one `parameter_genome` run for the isolated runner; the other
tracks queue research under persisted 24-hour admission budgets. None of
them executes a backtest in the learning worker, mutates Risk Guard/PAPER
behavior, promotes a Champion or grants LIVE authority. Do not relax the
admission budgets or evidence floors to make a track produce output.

## Agent #1 autonomous trader ownership

The Agent #1 Autonomous Trader v1 (`docs/agent1-autonomous-trader.md`,
default off) is split the same way: the colony owns her decisions and the
G0 bootstrap, `tradingcenter-learning.service` owns her learning step
(`AGENT1_AUTONOMOUS_LEARNING_ENABLED`), `tradingcenter-research-runner.service`
owns validation of her children (`AGENT1_AUTONOMOUS_VALIDATION_ENABLED`,
after candidate validation and closed-learning evolution). She is identified
by `agents.id` and `agent_number`, never by lineage. Do not grant her
rights to other agents, do not move her capital limits into her genome or
relax `autonomous_trader_risk_policy.py`, and do not add automatic
generation activation without a per-agent PAPER Shadow and rollback.

## Walk-forward execution

- `RESEARCH_WALK_FORWARD_WORKERS` is hard-capped at 3.
- Native and approved synthesized-timeframe walk-forward windows may run in parallel through the shared process-pool runner.
- The cap is global for one candidate validation because symbols are processed sequentially.
- Research timeframe synthesis is explicit and allow-listed in `app.services.research_timeframe_synthesis`; v1 supports 30m-from-15m and 180m-from-60m using complete UTC-aligned closed-candle buckets only.
- Normal candidate validation and the shared process-pool runner MUST use the same synthesis loader/aggregation semantics. Do not reintroduce a separate synthetic-candle implementation.
- Synthetic research candles are in-memory only and do not grant or imply PAPER/LIVE runtime support. The one measured exception is the Strategy Lab label for 30m (owner decision 2026-10-25): PAPER trades on Kraken's native 30m candle, which was shown identical to the 15m→30m synthesis (`docs/strategy-lab-ai-discovery.md`, "PAPER capabilities and tempo"); 3h stays unsupported because the feed has no 3h interval.
- BTC/USD and ETH/USD validation is sequential at the symbol level. Do not assume 3 workers per symbol simultaneously.

## Checkpoints and resume

Completed validation work is persisted in PostgreSQL in `research_validation_checkpoints`.

- Completed preflight and completed walk-forward windows must be reused after interruption.
- Newly completed windows are checkpointed before validation continues.
- A VPS/service restart may rerun only the in-progress, not-yet-checkpointed unit.
- Checkpoint identity is based on execution semantics.
- Pure Feature Builder/registry metadata version bumps must not invalidate checkpoints.
- Real changes to entry/exit rules, feature adapters, history specs, Feature Engine version, market inputs, or validation/execution settings must invalidate incompatible checkpoints.

Do not delete or reset checkpoints merely to make a job run again unless the incompatibility has been verified.

The prepared quant cache (`backend/app/services/backtest_cache.py`) is keyed by the candles, the settings and the snapshot's key set (`quant_snapshot_schema`, derived from the code). A new Quant or price-action feature therefore never reuses an old cache file; when a genome can read the new feature, add it to `LATE_QUANT_FEATURES` in `research_validation_checkpoint.py` (or bump `QUANT_FEATURE_SET_VERSION`) so its stale checkpoints are recomputed (`docs/architecture.md`, "Prepared quant cache and the snapshot schema").

## Restart and lease recovery

The isolated runner uses a stable host worker id such as:

```text
<brave-phoenix>-research-runner
```

On runner startup it releases orphaned leases owned by that runner before claiming new validation work.

Do not manually reset an active validation job. First verify that no runner process owns it and that the job is actually orphaned.

## Execution authority

The isolated research runner has zero PAPER/LIVE execution authority.

Research-runner changes must not:

- activate Champions;
- bypass Activation Authority Gate or Risk Guard;
- mutate PAPER execution behavior;
- enable LIVE;
- change trading/risk thresholds as a side effect.

Any PAPER/LIVE/Risk Guard behavior change requires a separate explicit decision.

## Operational rules

- Backend/data/research first; UI later unless the task is explicitly UI work.
- Avoid unnecessary long walk-forward/backtest runs.
- Keep AI/API cost down.
- Verify current `main` before editing because this repository changes frequently.
- Prefer the existing shared validation, feature-history, checkpoint, and walk-forward infrastructure over parallel implementations.
- Preserve fail-closed behavior when required evidence, history, provenance, or execution context is missing.
- The research gate thresholds are code floors (`EVIDENCE_MINIMUMS`/`EVIDENCE_MAXIMUMS` in `backend/app/config.py`, `evidence-floors-v1`; `docs/architecture.md`, "Evidensgolv i kod"): a setting may only tighten them and a looser value refuses to load. Never lower a floor to make a strategy pass, and never use `model_copy` past the validator outside tests.
- `/opt/tradingcenter/app` on the VPS is the deploy checkout and must stay on `main` with a clean tree. Do not check out a feature branch there; the deploy entrypoint and the GitHub "Deploy VPS" workflow refuse to run otherwise, and it has already broken two deploys (2026-10-20). Work on branches in a separate clone or locally.
- Production runs `DATABASE_BACKEND=postgres`. A repository method added to the Supabase repository class alone will 500 in production; add it to the Postgres class too (`backend/app/services/postgres_repositories.py`).

## Documentation is part of the change

Update the documentation in the same commit as the change. Do not leave it
for a later pass and do not wait to be asked. A change is not done until the
documents that describe the affected area say what is now true. Concretely:

- A new or changed flag, service, endpoint, table, script or operator
  procedure updates the matching document in `docs/` and the relevant README
  section in the same commit.
- A status line in a document (`Status:`, "not implemented", "not activated",
  "today all services …") is a claim. When the claim stops being true, change
  it in the commit that makes it untrue.
- Document a change where its area is described, not only in `README.md`.
  The README is an overview; the detailed contract lives in `docs/`
  (`docs/architecture.md` and the area documents in the table below).
  Before finishing, search `docs/` for the flag, table, service, script or
  behaviour you changed (`grep -rn "<name>" docs/`) and update every document
  that describes it. A README-only update is incomplete when a `docs/` file
  covers the same area.
- When a new area appears, add a row to the table below so the next agent
  finds the document.

## Where to look before touching these areas

| Area | Read first |
| --- | --- |
| Any deploy or restart on the VPS | `docs/staged-backend-release.md`, then `docs/api-release-operations.md` (API) or `docs/worker-release-operations.md` (workers, `deploy/worker_release_switch.py`). Every service runs from a pinned release directory; `git pull` + `systemctl restart` deploys nothing. Services may intentionally run different releases (e.g. workers on one commit, API and Test-Robot on another): check each unit's drop-in and never assume one release for all. The current releases are in `docs/multi-venue-inventory.md`. |
| Database migrations | `docs/migration-ledger-legacy.md` and `docs/migration-evidence-audit.md`. Only `--apply-explicit … --acknowledge-legacy-ledger` on the VPS, never `--apply`. The ledger is never filled by inference. The GitHub "Deploy VPS" workflow's `migrate` mode runs exactly that for one named file (`docs/manual-vps-deploy.md`). |
| Pausing PAPER entries | `docs/paper-entry-pause.md`. Database-level, operator only, never automated. |
| Agent lifecycle, PROBATION, RETIRED | `docs/agent-lifecycle-policy-v1.md`. v1 is live for selected agents; RETIRED is terminal, sets `status = 'paused'`, and a retired seed lineage is not reseeded. `LIFECYCLE_GATED_REPRODUCTION_ENABLED` (S2, default off; `docs/architecture.md`, "Gated reproduction") stops both lifecycle paths from cloning an unvalidated, risk-mutated trading child; never add another path that puts a mutated genome into PAPER without the validated Challenger path. |
| Strategy Advisor and autonomous learning flags | `docs/advisor-autonomous-activation.md`. |
| Strategy Advisor issues (issue ledger, "Analyze with AI", "Generate Prompt", "Approve Fix", verified resolution) | `docs/architecture.md`, "Strategy Advisor issue lifecycle" (migration 101). An issue is `RESOLVED_VERIFIED` only from a per-problem probe's positive observations, never because a finding left a window, a source is down, an AI said so or a PR merged; do not loosen `probe` or the clean-observation rule. Approvals are backend-authorized (`ADVISOR_ISSUE_APPROVER_EMAILS`, empty = nobody) and bound to the action and evidence fingerprints. Routes reuse existing components (advisor queue → Research Runner, Learning Analyzer, Inactivity Learning, prompt + reviewed PR); never add an advisor path that edits PAPER/LIVE, Risk Guard, genomes or Champions, dispatches the capability repair workflow or widens its policy. |
| Multi-venue work (Kraken + OKX, Spot, Futures, LONG/SHORT, coordinated code agents) | `docs/multi-venue-masterplan.md` first, in full, then `docs/multi-venue-inventory.md` (verified state, the owner's decisions of 2026-10-22, file ownership per agent and the integration order P1–P11; one PR at a time, each approved before the next). The P1–P11 numbers and their meaning are the inventory's (the actual PR order); the masterplan's section 23 follows them, and work items from the complemented masterplan without a number stay unnumbered until the owner decides. No implementation before inventory and an approved plan; a Kraken price never prices an OKX order and spot never prices futures (fail closed, no cross-venue fallback); no LIVE, no futures or SHORT permission, no raised risk limits, no merge without the owner's approval (given standing for your own green PRs on 2026-10-27, see "Owner's standing decision 2026-10-27" above); one owner per shared capital/risk function. |
| OKX market data, AI cost separation | `docs/okx-cutover-and-ai-trading-pnl.md`. `MARKET_DATA_PROVIDER=okx` fails closed in the current USD PAPER ledger by design. That is the old global OKX cutover (`OKX_PAPER_CUTOVER_ENABLED`): it switches the whole colony's price feed to OKX and folds Kraken's USDC/USD rate into the order price. It is implemented, not active, and must not be activated: it conflicts with the multi-venue rules (masterplan sections 2, 17 and 18), where each decision carries its own venue, a Kraken price never prices an OKX order, FX is used only for aggregation, and OKX Spot PAPER is a separate per-agent chain still to be built. |
| Feature history for stateful Champions | `docs/paper-feature-history-runtime-contract-v1.md`. |
| AI roles and models | `backend/app/ai/catalog.py`. Macro runs on DeepSeek Flash with thinking disabled; Critic and Advisor on Anthropic; the advisor's per-issue analysis (`advisor_issue`) on DeepSeek Flash. Changing a role's provider is a cost and behavior decision, compare with `backend/scripts/compare_macro_models.py` first. The Strategy Lab AI panel (owner's decision 2026-10-28, `STRATEGY_LAB_PANEL_ENABLED`, `docs/strategy-lab-ai-discovery.md` "AI panel") uses Claude Opus as lead and DeepSeek and Kimi as reviewers; only the lead's final answer becomes proposals, through the unchanged checks. |
| Agent names (first/last/full_name) | `docs/architecture.md`, "Human agent names". Presentation only; `lineage` stays the technical identity. Names are drawn in `backend/app/services/agent_names.py`; existing agents via `backend/scripts/backfill_agent_names.py`. |
| Strategy names in Strategy Lab (first/last/full_name) | `docs/architecture.md`, "Human strategy names". Same lists and reuse gap as the agents, family = `lineage`; drawn in `backend/app/services/strategy_names.py` at every `strategy_candidates` insert; existing strategies via `backend/scripts/backfill_strategy_names.py`. Run numbers (`strategy_number`, `experiment_number`, migration 091) are trigger-assigned like `agent_number`. |
| Dashboard texts and languages | `docs/dashboard-i18n.md`. Every visible UI text goes through `app/i18n` (Swedish and English, same keys); trading terms stay English in both. |
| Fixed multi-factor research profiles | `docs/multi-factor-trend-research.md`: 1h A/B/C, the 4h A and its isolated follow-ups, and frozen `multi_factor_trend_v1.1_4h` (v4) / `multi_factor_trend_v1.2_4h` (v5) Research Hub profiles. Manual validation only. |
| Research Test-Robot (queued research strategy runs, proposed verdicts, AI proposals) | `docs/architecture.md`, "Research orchestrator" and "Nightly run, AI proposals and approved reruns". Queue in `/var/lib/tradingcenter/research-orchestrator/`, never in the checkout. The robot only tests and proposes; a Knowledge Bank verdict needs `apply_research_verdict.py --apply` by the operator, and a rerun with a changed parameter needs the operator's approval of an allow-listed AI proposal in the Research Hub (it then runs as a derived candidate; never edit a frozen spec). Research Validation v2 (`docs/architecture.md`, "Research Validation v2: validation batches and generations", migration 103): a test is a batch of blocks run in order with one frozen version; the verdict is the unchanged challenger gate over all development blocks' windows; the AI analyses a batch only after it finished and never sees the holdout block; generation 1+ runs the development blocks only; an approved variant can be repeated on the other standard symbol only through `add_variant_symbol_test` ("Testa på <symbol>", same frozen version and generation, child of that symbol's original test, development blocks only). Do not lower the gate for a block, feed the holdout to any AI, learning or comparison, or let a later generation run the holdout. Nightly via `tradingcenter-research-orchestrator.timer`, at once via "Kör nu" (`tradingcenter-research-orchestrator-now.path`). Research test profiles (`backend/app/services/research_test_profiles.py`, "Research test profiles and the semi-automatic test loop") own timeframe, cadence and the fixed test steps; do not let the UI or API choose a period or timeframe, and keep an approved change on the next unused step. |
| Research risk analysis (CVaR / Expected Shortfall, liquidity stress, regime performance; Research Hub, Strategy Lab and Strategy Advisor panels) | `docs/architecture.md`, "Research risk analysis: CVaR, liquidity stress and regime performance". `backend/app/services/research_risk_analysis.py`, computed in the robot's `diagnose` from checkpointed windows (never a new backtest), combined over development blocks only (`combine_blocks` refuses the holdout). Insufficient evidence shows no figure and never becomes a positive regime; a favourable CVaR is never a safety rating; regimes come only from the decision-time `point_in_time_only` label; stress is a simulation that never changes a strategy. Do not loosen the evidence floors, feed the holdout in, or let it touch PAPER/Risk Guard/LIVE. Older blocks are backfilled only with `backend/scripts/backfill_research_risk_analysis.py` (dry-run first; `--apply` holds the run lock, backs up the queue and writes nothing but `result.research_analysis`); never fill a candle gap or borrow another candle's volume. |
| Research Hub (dashboard: Test-Robot queue jobs) | `docs/architecture.md`, "Research Hub (dashboard)" and "Research test profiles and the semi-automatic test loop". The form picks only a research profile; BTC/USD and ETH/USD are tested together, there is no symbol choice (`POST /v1/research/queue` appends one validation batch per symbol, `add_profile_tests`; batch cards come from `batches` in `GET /v1/research/queue`, `research-hub-batch.tsx`); legacy cards are test chains of queue jobs (`GET /v1/research/queue`; an approved rerun joins its parent's card, one popup tab per step); "Godkänn förslag och kör igen" queues the approved change on the next test step; "Kör igen" and "Ta bort" work only on failed, skipped (and, for removal, pending) jobs; "Kör nu" on a pending card (`POST /v1/research/queue/{id}/run-now`) only marks the job and writes `run-now.request`, and `tradingcenter-research-orchestrator-now.path` starts the robot (`run --requested`, same run lock). The API never runs a test itself; the nightly robot or the run-now service does. Cards whose strategy is `validated` or a Challenger (`strategy_status` per job and batch) move to **Visa validerade** and offer no "Kör full validering". The older hand-picked cards (`research_hub_cards`, migration 092) and `POST /v1/research/explain` stay in the API but the dashboard no longer uses them. Frontend logic tests: `npm test`. |
| Strategy Lab (origin, test history, reusability, Research Hub links) | `docs/architecture.md`, "Strategy Lab: origin, test history and reusability". `GET /v1/research/strategies` groups `research_experiments` per candidate; origin, status and Hub links are derived in `backend/app/services/strategy_lab.py` from stored provenance and the existing Challenger/Promotion Gate gates. Never classify an origin without stored evidence (`origin_type = 'manual'` is not "a person") and never derive PAPER eligibility from returns. Strategy Lab only links to the Research Hub; tests and Research Hub proposal approvals stay there (Strategy Lab's own AI proposal decisions: next row). |
| Strategy Lab knowledge-driven research chain (research-source and Knowledge Bank retrieval, trading thesis, test learnings, research-only autopilot) | `docs/strategy-lab-ai-discovery.md`, "Knowledge retrieval", "Trading thesis", "Test learning" and "Autonomous research" (migration 100). Research sources reach discovery only for the owners in `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS`; every proposal needs a thesis whose references resolve to retrieved items; test learnings are deterministic, append-only and never from the holdout; the autopilot (`STRATEGY_LAB_AUTOPILOT_ENABLED`, off by default) only approves thesis-bearing proposals (and rejects thesis-less ones after 7 days), queues bounded Test-Robot entries, continues promising steps (holdout once per idea), retries a failed test at most `STRATEGY_LAB_AUTOPILOT_MAX_RETRIES` times and, since the owner's decision 2026-10-27 (self-running chain), queues the full validation of a strategy that passed on both standard symbols with the unchanged `full_validation_refusals`. It never writes code, approves code work, changes a frozen spec, promotes a Challenger itself or touches PAPER/Risk Guard/LIVE; do not widen it, and do not add new Knowledge Bank item types for the learnings (the Knowledge Bank maintenance normalizes every item). |
| Research Hub → full validation → Challenger (Strategy Lab "Vägen till Challenger") | `docs/architecture.md`, "Research Hub to Challenger". Offered only when the newest generation passed on BTC/USD **and** ETH/USD and PAPER can run the strategy; the API only queues a `candidate_validation` entry (the Test-Robot runs it, the one robot run that writes the candidate row; the research-only autopilot queues the same entry by itself) and promotion is the operator path: a person from `CHALLENGER_APPROVER_EMAILS` (empty = nobody) with the preview's evidence fingerprint, or, owner decision 2026-10-27 ("The chain without clicks"), the paper-shadow worker's `system_decision` behind `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` (`promote_autonomously`: the same `manual_promotion_refusals`, rows and Promotion Gate substitute, never `promotion_evidence_override`, never a candidate with a `failed_in_paper` verdict). The validation period includes the already-seen holdout years and is labelled so; never treat it as independent evidence, never lower the gate or offer it on one symbol, and never add a promotion path that skips PAPER Shadow or the Promotion Gate. |
| Strategy Lab AI discovery (DeepSeek proposals, approval, automatic build, Strategy Lab profiles in the Research Hub) | `docs/strategy-lab-ai-discovery.md`. Discovery runs in the Test-Robot (`strategy_lab_discovery.py`, off by default, budget-capped, holdout excluded from its evidence); proposals are validated by `strategy_lab_spec.py` (catalog, long-only, cited evidence, no invented figures; the Smart Money Concepts features of the owner's decision 2026-10-27, `docs/architecture.md` "Smart Money Concepts features", are catalog entries like any other and never a replacement of the validated strategies, and since the owner's decision 2026-10-28 only a filter or confirmation on the ordinary indicators, never the engine: `smc_filter_violation` refuses a proposal whose entry has no non-SMC condition, more SMC than non-SMC conditions, or SMC-only exits; never loosen it); what PAPER runs comes only from PAPER's own activation check (`strategy_lab_paper_capabilities.py`, "PAPER capabilities and tempo"), never a hand-written list, and is a label and priority nudge, never a refusal; they are built only after the operator's approval (`STRATEGY_LAB_APPROVER_EMAILS`, empty = nobody) into frozen `research_rule_spec_v1` candidates. Never let it start a test, write or deploy code, or touch PAPER/LIVE; a missing capability goes to the Capability Center with a copyable prompt, and "code work approved" only records the decision. Results are compared only under identical conditions (`strategy_comparison.py`, never queues a test), a holdout result is never "independent" (`research_evidence_status.py`), 1m runs only on the bounded 1m profile (`TEST_STEPS_1M`), and each DeepSeek call reserves its maximum cost first (migration 097); do not loosen any of these. |
| Capability Center (Kapabilitetscenter: gap diagnosis, statuses, AI analysis, AI code repair, prompt generator) | `docs/capability-center.md`. Statuses must be proven by stored jobs or observations ("Pågår" only with a queued or leased job, "Löst" only after a resolved re-observation); a missing concept is never a code defect. The AI repair runs only after "Godkänn AI-fix" of one exact plan, in GitHub Actions with file tools only, and ends in a draft PR; never merge, deploy or widen the repair scope. The rules and the independent check live in `backend/app/services/capability_repair_policy.py` and are themselves outside the agent's scope; strategy-specific changes go through the strategy's own spec or genome, never the code agent. A valid manifest signature never starts a run by itself: the API binds exactly one workflow run per dispatch through the run's GitHub OIDC token (`decide_run_authorization`, migration 096), and the workflow's tests job is red unless the trusted verdict is `passed`; do not weaken either, and keep shared strategy-evaluation code in `SHARED_TRADING_PATHS`. B1/B2/B3 stay unchanged and manual. |
| Research documents (whole PDF/EPUB books: section extraction, citations, cost caps) | `docs/research-document-books.md` (contract), then `docs/architecture.md`, "Document rule extraction". Sections are checkpointed in `research_document_section_analyses`; every call reserves its maximum cost first; document hypotheses and rules with missing parameters never reach candidate validation. |
| Volatility Intelligence and Monte Carlo stress reports (research robustness) | `docs/research-robustness.md` (migration 104). Reports of **stored** experiments only, computed offline by the Test-Robot (`RESEARCH_ROBUSTNESS_REPORTS_ENABLED`, off by default) or `backend/scripts/run_research_robustness.py`, never in an API request; the API endpoint is read-only. Volatility values come from Quant's indicator code (`quant_volatility_series`) on closed candles, percentiles from earlier candles only; the states are labels, not strategy features. A Monte Carlo path is never a trade, evidence, an OOS window, a learning verdict or a promotion input; insufficient or unreconciled samples give `INSUFFICIENT_DATA`. Keep each walk-forward window's capital and period, and keep the fixed seed and resource limits. Discovery reads a profile only as `derived_analysis` attached to its experiment's existing evidence item (`attach_volatility_profiles`), never as a separate proof, never from the holdout or with unverified provenance, and never a Monte Carlo report. |
| Deleting items from the dashboard | `docs/deletion.md` (also "Archiving Strategy Lab strategies": reversible, never for a Challenger or a strategy with a running test; prefer it over deleting a tested strategy). One `deletion` field per list item, `POST …/delete` endpoints that re-check in the deleting transaction (409 with a reason code) and one `operator_deletions` row per deletion (migration 102); `backend/app/services/operator_deletion.py`. Research sources, Research Hub tests and Strategy Lab library strategies only; AI proposals are not deletable yet. Never anything protected or on the PAPER/LIVE side. |
| Agent #1 Autonomous Trader (own strategy, fixed risk policy, memory, generations) | `docs/agent1-autonomous-trader.md` (migration 105). One agent by id + `agent_number`; no News/Macro/Chief/Critic dependency for her only; the fixed policy in `autonomous_trader_risk_policy.py` is outside her genome and applies also in replay; activation/rollback only via `backend/scripts/autonomous_trader_generation.py --operator-approved`; the global Champion upgrade refuses her as target. |
| OKX X-Perps FUTURES LONG/SHORT (market type, position side, agent trading permissions, OKX futures adapter, futures PAPER engine, margin/funding/liquidation, futures Risk Guard) | `docs/okx-futures-long-short.md` (migrations 107, 108 and 110; phase C: "Futures PAPER execution (phase C)"; P5 stop-loss/take-profit: "Stop-loss and take-profit (P5)"). Phased B→E; each phase is its own reviewed PR. Futures symbols (`BTC/USD:XPERP`) never share rows, prices or PnL with spot symbols. The order side is always derived from (position side, effect); never reverse a position implicitly. Permissions live in `agent_trading_permissions`, outside the genome, written only by `backend/scripts/agent_trading_permissions.py --operator-approved`; never let an agent, evolution, advisor or AI write them, and never raise the leverage ceiling (3) without a new migration and an explicit decision. Unknown funding or contract terms block futures PAPER execution; `no_rate_published` is not "no funding". Futures margin is reserved from the same PAPER cash (`reserved_margin_usd`); SPOT uses free cash, and other positions' margin is never consumed by a loss (insolvency deficit instead). `PAPER_FUTURES_EXECUTION_ENABLED` gates adds only; reduces, closes, funding and liquidation must never depend on it or on a permission. No automatic activation: the colony does not produce futures orders and no agent gets a permission by default. The futures worker (`tradingcenter-futures-paper.service`, P10, "Worker service (P10)") runs only with `PAPER_FUTURES_WORKER_ENABLED`, which `PAPER_FUTURES_EXECUTION_ENABLED` requires; no deploy or setup step may enable or start its unit, and the watchdog watches it only while that flag is set. Never relax the caps (notional not margin, combined exposure, leverage `min(3, permission, instrument, tier)`) or invent a price, fee, funding rate or FX (USD is not USDC). No order endpoint, no LIVE venue. |
| OKX research history (OKX spot/futures candles, mark/index candles, funding history) | `docs/multi-venue-inventory.md`, "OKX-historik (P7)" (migration 111). Own tables `venue_historical_candles` and `venue_funding_history`, filled only by `backend/scripts/import_okx_history.py` (dry-run by default; more than 31 days only with `--long-range-approved`, the owner's decision per run); closed candles only, nothing filled or converted. Its `--archive` mode (S0b, `backend/app/services/okx_candle_archive.py`, "Löpande OKX-candlearkiv") is the continuous archive started by `tradingcenter-okx-candle-archive.timer` every 15 minutes: it resumes after the newest stored row, never fills a gap, refuses a catch-up over 31 days without that decision, and is installed only by `deploy/setup-okx-candle-archive.sh`; do not add a second writer or let it touch anything but the P7 tables. Never write OKX rows into `historical_candles`, and never change a Kraken research checkpoint: a non-Kraken history goes through the conditional `history_source` key of `validation_checkpoint_fingerprint`. Research evidence only, never an order price. |
| Equity snapshots (S1 measurement: hourly, append-only, hash-chained record of every agent and benchmark price) | `docs/multi-venue-inventory.md`, "Equity-snapshots med hash-kedja (S1-lite, migration 116)", and `docs/self-improving-system-plan.md`, S1. Written only by `backend/scripts/snapshot_equity.py --apply` (`tradingcenter-equity-snapshot.timer`, installed by `deploy/setup-equity-snapshot.sh`); the database trigger computes the hash and refuses UPDATE, DELETE and TRUNCATE. Every agent of every status is recorded (never filter to survivors); rows copy what the system stored and never re-price; a missing or stale benchmark price is refused, never guessed. Never disable the triggers, write a hash from code, or let a measurement feed back into PAPER, Risk Guard or a genome. |
| Futures and SHORT backtests (backtest fee per venue, futures LONG/SHORT engine) | `docs/multi-venue-inventory.md`, "Avgifter per börs i backtest (P8b)", "Futures- och SHORT-backtest (P8c1)" and "Futures-validering (P8c2)" (`backend/scripts/validate_futures_candidate.py`, dry-run by default, more than 90 days only with the owner's `--long-range-approved`; it never writes a candidate, Challenger or Champion). The fee comes only from `backend/app/services/backtest_fees.py` (Kraken SPOT history charges `PAPER_FEE_BPS`, or with `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES`, the owner's decision of 2026-10-25, the OKX FUTURES taker fee for LONG and SHORT, while Kraken PAPER keeps `PAPER_FEE_BPS`; an unset OKX rate refuses, never a fallback; owner decision 2026-10-27: OKX fees only in the whole system, Kraken is a candle source only, implemented behind `FEE_MODEL=okx-fees-v1` (default `legacy`): SPOT on any history costs the OKX SPOT taker of the verified spot profile `OKX_SHADOW_TAKER_FEE_BPS`, FUTURES the OKX futures taker, Kraken SPOT PAPER charges the same SPOT fee through `paper_spot_fee` and records `fee_source` per fill; never read `PAPER_FEE_BPS` in a fee path under that model, see `docs/multi-venue-inventory.md` P8b and `docs/self-improving-system-plan.md`). `backend/app/services/futures_backtest.py` is pure (no database, PAPER, Risk Guard, permission or LIVE authority) and reuses the futures PAPER contract math; SHORT only for an explicit `direction = short` strategy (never a mirrored LONG), leverage at most 3, a missing mark candle or published funding rate refuses (the one labelled exception is the Research Hub's SHORT simulation on Kraken prices, `funding_model = not_modelled` with `history_gaps = carry`, "SHORT i Research Hub på Kraken-historik"; it is never OKX futures evidence, never stored in `research_experiments` or `futures_research_validations`, and never used on OKX history; the one exception on OKX history is the owner's decision of 2026-10-28, `validate_futures_candidate.py --funding-gaps not-modelled`, "Futures-validering (P8c2)": a window that starts before the first stored funding rate runs unfunded and labelled, the run is never checkpointed or stored and never OKX futures evidence), and its amounts are in the price currency without settlement FX. Do not add a second futures PnL/margin/liquidation implementation. A two-sided strategy (`direction = both` with `two_sided`, "Strategier med LONG och SHORT (alternativ 2)") closes the held side on the other side's open signal and opens the new side on a later candle only; never let it reverse a position on one candle, and never drop its per-side check (every side net positive). A stored futures result lives only in `futures_research_validations` (migration 113, "Futures-valideringsresultat"), written only by that script and read only by Strategy Lab; never write it into `research_experiments` or let a Kraken SPOT reader see it. A SHORT candidate derived from a parked research idea (B1, `backend/scripts/derive_futures_short_candidates.py`, "SHORT-kandidater ur parkerade idéer (B1)") gets only an ATR stop-loss and is stored only with `--operator-approved`; never derive from a `both` or unspecified idea, never change the parked idea, and never validate it without the owner's decision. The owner's hand-written SHORT strategies (B2, `backend/app/services/futures_short_strategies.py`) are frozen as `v1-approx` with every approximation listed; never present a `v1-approx` result as a test of the full specification. Exit management and risk sizing for futures backtests live only in `futures_backtest.py` (v2) driven by the genome's `futures_risk` (`futures-risk-v1`, "Futures-motorn v2"); do not add a second implementation, and keep a signal without the v2 fields behaving exactly as v1. |
| PAPER Shadow ledger (S4 step A: a virtual paper account per Shadow side) | `docs/architecture.md`, "PAPER Shadow ledger" (migration 120). `backend/app/services/paper_shadow_ledger.py` is pure and reuses PAPER's parts (Risk Guard, risk classes, ATR plan and trail, `execute_paper_order`, `paper_spot_fee`, slippage); the paper-shadow worker steps each side once per Intelligence run behind `PAPER_SHADOW_LEDGER_ENABLED`. Steps and events are append-only and have no execution authority; never write an agent table from it or add a second fill or sizing implementation. The gate reads it only behind `PAPER_SHADOW_LEDGER_GATE_ENABLED` (step B, owner decision 2026-10-28: 90 days, at least 70 % of the strategy contract's trades and never fewer than 10, positive net, 95 % daily block bootstrap above buy-and-hold and a validated Champion; "Strategy contract and the Shadow ledger gate", migration 121). Never shorten the 90 days, lower the trade share, confidence or bootstrap, restart a run's ledger to dodge a verdict, or change a frozen `strategy_contracts` row. |
| PAPER probation against the strategy contract (S4 step C) | `docs/architecture.md`, "PAPER probation against the strategy contract". `backend/app/services/strategy_probation.py` is pure; the colony runs it behind `PAPER_STRATEGY_PROBATION_ENABLED` right after the risk classes. After 90 days on a version, a trailing 90-day loss deeper than the contract's worst window (never above 0) or under 70 % of its trades (when it expects at least 5) is a `failed_in_paper` verdict (`strategy-probation-v1`) and a pause that the autonomous replacement handles. No verdict without a contract, a start or an equity snapshot 90 days back; never judge the Champion or Agent #1 here, shorten the 90 days, tighten it into a churn of validated strategies or loosen the thresholds without the owner. |
| Operator strategy assignment (give a PAPER agent a validated research strategy without the Champion path) | `docs/architecture.md`, "Operator strategy assignment" (migration 114). Owner decision 2026-10-25. Only `backend/scripts/assign_agent_strategy.py --operator-approved` assigns or reverts, plus the one system writer of the owner's decision 2026-10-27: the colony's autonomous replacement (`docs/architecture.md`, "Autonomous replacement", migration 119, `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED`) gives an agent the risk classes paused the next validated strategy through the same path and refusals (`operator = system:autonomous-chain`, the failed assignment `replaced`, resume in LOW; no strategy = a `waiting` row, never a lowered bar); never let an agent, evolution, the advisor or an AI write `operator_strategy_assignments` otherwise, and never let the replacement resume a RETIRED or operator-paused agent. PAPER runs an `operator` agent's research genome only behind `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED` and a matching active assignment (fail closed). The Champion, open positions, unvalidated strategies, anything PAPER cannot run as validated, futures and SHORT are refused; Agent #1 only with `--include-agent1` while the autonomous trader is off (revert before enabling it); Risk Guard is unchanged. Do not widen it to LIVE or futures without a separate reviewed step. |
| Strategy version binding (a trading agent's genome must equal its strategy version) | `docs/architecture.md`, "Strategy version binding". `PAPER_STRATEGY_VERSION_REQUIRED` (S2, default off) holds a BUY whose agent has no `strategy_version_id` or whose genome differs from `strategy_versions.config_snapshot`; exits are never held and every BUY records `strategy_version_binding`. Give an agent a version only through the Champion activation or `assign_agent_strategy.py`; never edit `agents.genome` of a versioned agent in place or exempt another agent than Agent #1. |
| First Champion and the incumbent seed (Promotion Gate baseline) | `docs/architecture.md`, "Första Champion utan validerad baslinje". Owner decision 2026-10-27 (option A): the Shadow incumbent seed (`action = seeded`, `reason_code = paper_incumbent_seed`) is only Shadow's reference strategy, never a baseline; against it the gate applies only its absolute checks, and the first Champion has `previous_champion_version_id = NULL` so no rollback returns to the seed. Never let a Challenger beat an unvalidated seed as evidence, and never write a seed as a rollback target. |
| Risk classes (system-chosen LOW/NORMAL/HIGH risk, strategy failure at the class drawdown, derived colony caps) | `docs/architecture.md`, "Risk classes" (migrations 117 and 118, owner decision 2026-10-27). `backend/app/services/risk_classes.py` is the only owner of the class rules; behind `PAPER_RISK_CLASSES_ENABLED` (on in production) the class replaces the genome's risk per trade and largest position, a class drawdown breach pauses the agent and writes its strategy version an append-only `failed_in_paper` verdict (`strategy_paper_verdicts`) that every assignment refuses afterwards, and the colony caps are derived from the classes (settings may only tighten). `agent_risk_class_events` is append-only and the peak may only rise; never let an agent, evolution, advisor or AI write a class or a verdict, never loosen a class limit or the caps' ceilings, never delete or bypass a verdict, and never size an exit by a class. |
| PAPER partial exit (scale-out of a research genome next to its ATR trail) | `docs/architecture.md`, "PAPER partial exit" (migration 115). Owner decision 2026-10-26, behind `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` (off = refused as before; apply 115 before enabling). The trigger is fixed at the BUY from the initial R and taken at most once per position (`apply_fill` refuses a second); the fraction is sold through Risk Guard (`forced_exit_fraction`). Only beside the ATR trail; never widen it to breakeven or other mechanisms without a new decision. |
| Running backend tests (parallel run, CI shards, heavy replay tests) | `docs/backend-tests.md`. From `backend/`: `pytest -q`, or as CI `pytest -q -n auto --dist loadgroup`; CI runs 4 shards (`PYTEST_SHARD=<i>/4`) and the `pytest` check is green only when all passed. `tests/conftest.py` clones the migrated `TEST_DATABASE_URL` per xdist worker (CREATEDB rights) and splits the shards. Integration tests need `TEST_DATABASE_URL`; CI applies all migrations to a fresh PostgreSQL first. Tests must not depend on other modules' database state; modules sharing a session cache share one `xdist_group`; repeated replays of one synthetic series use `prepared_series` from `backend/tests/prepared_backtests.py` (never across differing candles, e.g. look-ahead tests); refusal-only tests use a short series; a new heavy module gets a weight in `_SHARD_UNIT_SECONDS`. Never skip, quarantine or weaken a test to make CI faster. |

<!-- BEGIN:nextjs-agent-rules -->

# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
