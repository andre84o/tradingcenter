# Capability Center (Kapabilitetscenter)

Status (2026-10-21): merged in PR #379 (main `c6286a5`); repair policy v3
(#387, one authorized run per dispatch, test gate) is deployed: migration
096 applied, API on `569e7a7`, research worker on `b40f3f4`. The AI code
agent is activated by the operator (below); no repair run has been
verified end to end yet.

**Verified on the VPS on 2026-10-21 (repair policy v3):**
- Migration `096_capability_repair_run_binding.sql` applied through the
  "Deploy VPS" `migrate` mode (run 39668541553 on `f2cabc7`: three
  `ALTER TABLE`, `MIGRATE_OK f2cabc7…`, no historical migration re-run).
- The API switched to `f2cabc7` through `deploy-api` (run 39668634466,
  `API_RELEASE_VERIFIED f2cabc7…`, `DEPLOY_API_OK`, rollback `0ffc9e9`),
  then to `569e7a7` with #388 (migration 097 in run 39671708878, API in run
  39672044979).
- `tradingcenter-research.service` moved from `0ffc9e9` to `f2cabc7` with
  the procedure in `docs/worker-release-operations.md`
  (`ActiveState=active`, `NRestarts=0`, `NO_RECENT_ERRORS` after 20
  minutes); it has since moved on to `b40f3f4`.
- After the activation and the restart of API and research worker
  (`NO_RECENT_ERRORS`), `POST /v1/capability-repair/authorize-run` without
  a token answers `401 token_missing` both on `127.0.0.1:8100` and from
  outside through `https://api.tradingcenter.intenzze.com` (the value of
  `CAPABILITY_REPAIR_API_URL`), so the agent is on and GitHub can reach the
  API.

**Update 2026-10-21 (operator):** AI code agent activated. Checked on the
VPS: `CAPABILITY_REPAIR_GITHUB_TOKEN`, `CAPABILITY_REPAIR_SIGNING_KEY` (64
characters) and `CAPABILITY_REPAIR_AGENT_ENABLED=true` in
`/etc/tradingcenter/.env`; the token reads
`capability-repair-agent.yml` (HTTP 200); migration 096 columns
(`dispatch_manifest_sha256`, `workflow_run_id`) exist. Confirmed by the
operator on GitHub: environment `capability-repair` (deployment branch
`main`) with `ANTHROPIC_API_KEY` and `CAPABILITY_REPAIR_SIGNING_KEY`, and
the repository variable `CAPABILITY_REPAIR_API_URL`. Not yet verified: a
controlled repair job (`run_authorized`, `publish_authorized`, the
`capability-repair/tests` status).

Automatic AI analysis is on in the research worker:
`CAPABILITY_AUTO_DIAGNOSIS_ENABLED=true`, `CAPABILITY_AUTO_DIAGNOSIS_OWNER_USER_ID`
set to the owner of the research sources, `CAPABILITY_AUTO_DIAGNOSIS_DAILY_LIMIT=5`;
after the restart `tradingcenter-research.service` is active with
`NRestarts=0` and no `capability_repair_error` in the journal. A first
automatic analysis is not yet observed. An invalid owner id (not a UUID)
logs `capability_repair_error=badly formed hexadecimal UUID string` every
cycle until the value is fixed and the worker restarted.

**Verified on the VPS on 2026-10-21 on `c6286a5`:**
- Migration `094_capability_repair.sql` applied through the "Deploy VPS"
  `migrate` mode (run 39648028668: three tables and five indexes created,
  `MIGRATE_OK c6286a5…`).
- The API switched to release `c6286a5` through `deploy-api` (run
  39648124534: `API_RELEASE_VERIFIED c6286a5…`, `DEPLOY_API_OK`, rollback
  `8ab2951`). From then on the API serves the new diagnosis, statuses,
  prompt generator and "Analysera med AI".
- `tradingcenter-research.service` moved to `c6286a5` by hand with the
  procedure in `docs/worker-release-operations.md` (`ActiveState=active`,
  `NRestarts=0`, `WorkingDirectory` on the new release).

**Verified on the VPS on 2026-10-21 on `afa1720` (PR #381):** the API was
switched with `deploy-api` (run 39652792843, `API_RELEASE_VERIFIED
afa1720…`, rollback `c6286a5`). The dashboard then showed 68 issues /
100 strategies: 58 closed (gaps on rejected candidates), 9 resolved,
1 blocked (`bull_trap_sequence`, remediation blocked), none in progress.
The research worker stays on `c6286a5` (the change is API-only).

A blocked remediation now shows its stored reason
(`research_capability_approval_events.reason`, e.g.
`rejected_candidate_not_remediable`) on the card instead of pointing to the
repair history, which only lists AI repair events.

**Not yet done:**
- The AI code repair was not activated then (flag off, no GitHub token, no
  `capability-repair` environment); it was activated on 2026-10-21 with
  repair policy v3 (see the status at the top).
- The dashboard, the classification of the 2026-10-06 reference rows on
  live data and an AI analysis on the VPS have not been checked yet.

The Capability Center is the dashboard tile `sg-capability` and the
endpoints under `/v1/research/capability-notices`. It turns the capability
gaps that the existing Research pipeline already records into traceable,
plain-language issues, tells the operator what is actually happening, and
offers either an operator-approved, bounded AI code repair or a complete
prompt for ChatGPT / Claude Code.

It is a view and a controlled hand-off on top of existing infrastructure,
not a second pipeline. It never changes a candidate, a strategy, PAPER,
LIVE, Risk Guard, position sizing or trading authority, and it never merges
or deploys.

## Bull-trap history gap decision (2026-10-21)

The operator-supplied 2026-10-06 stored observation for candidate
`c341e049-7217-5e14-9bfb-b4aec4fb03ed` (source
`d5b20ef2-6e28-4583-9b63-1b14227297bb`, `Symmetrical Triangle.jpg`)
reports `feature.bull_trap_sequence` as `CAPABILITY_MISSING`, with a
`proposed` registry entry and Feature Builder
`reextract_required / feature_engine_v2_requires_source_grounded_history_spec`.
These details are a supplied historical snapshot, **not** a fresh VPS
re-observation.

**Decision: do not register, generate or alias this feature as verified.**
Feature Engine v2 already implements bounded `stateful_sequence` with
closed-candle history and capture/condition nodes. The existing
`test_research_feature_engine_v2.py` exercises a constructed symmetric
bull-/bear-trap sequence, but that synthetic example does **not** establish
the source image's breakout reference, failure/reclaim conditions, reversal
confirmation or candle window. Equating `bull_trap_sequence` with
`bull_trap_reversal` would invent semantics. No new primitive has been
justified, and no verified source history spec is available in the supplied
evidence.

For `CAPABILITY_MISSING` observations **specifically** carrying the
Feature Builder's above `reextract_required` reason, Capability Center now
reports `incomplete_research_input / source_parameters_not_grounded`, not
`missing_capability / feature_missing`, while preserving the raw gap code.
This is diagnosis only. Other missing capabilities, primitives and external
data are classified as before. The existing candidate was `rejected`
for `long_only_spot_adapter`; when that is its only hard blocker, migration
`099_research_short_side_parking.sql` (2026-10-22, see "Short-side gap"
below) moves it to the parked state `needs_feature / short_side_execution`,
and this gap is then shown `closed_no_action` / `candidate_parked_short_side`
behind the short-side gap. Its recorded B2.1 remediation remains
`remediation_blocked / rejected_candidate_not_remediable`; nothing reopens
it. The UI must not
claim that re-extraction is queued or that the gap is resolved. A new
source-grounded candidate/spec and a later resolved A3 re-observation would
be required to close the capability gap. No old candidate is reopened,
no registry verification is forged, and PAPER/LIVE/Risk Guard are unchanged.

## What already existed and is reused

| Need | Existing piece (reused) |
| --- | --- |
| Problem detection | A3 Capability Gap Detector (`capability_requirements.py`) writes `research_feature_gaps` + `research_capability_gap_events` from the research worker's Feature Builder pass. No new detector, no log scanning. |
| Registry state | Capability Registry snapshots and `research_feature_registry` (migration 049/036). |
| Policy / approval / build | B1 `capability_operationalization.py`, B2 `capability_approval.py`, B2.1 remediation (`capability_remediation.py`, run by the research worker), B3 `capability_feature_generator.py`. |
| Job evidence | `research_jobs` (leases), `research_source_reextractions` (queued/completed/failed, attempts). |
| AI calls, budget, cost | `AIProviderClient` (kill switch + global and per-provider budget guard), `ai_usage`, `app/ai/catalog.py`, the JSON-mode helpers of `research_explain.py`. |
| Worker/queue/lease | The research worker loop (`tradingcenter-research.service`), `for update skip locked` leasing, startup lease release. |
| Release/deploy facts | The staged release layout (`/opt/tradingcenter/releases/<sha>/backend`, `docs/staged-backend-release.md`); the running SHA is read from the module path. |
| UI | `Tile`, `Expandable`, `AgentModal`, `useLoad`, `apiGet` in `sage-live-tiles.tsx`; texts in `app/i18n/dashboard/learning.ts`. |

What was verified not to exist and had to be added: a per-candidate
diagnosis that separates facts from hypotheses, a status model backed by
job evidence, stored AI root-cause analyses, an approval record bound to a
specific code change, a code agent, GitHub integration from the backend,
and a prompt generator. Avoided duplicates: no new gap detector, no new
approval gate for capability operationalization (B2 is unchanged), no new
AI provider or budget system, no new worker service, no deployment engine
(deployment stays the existing manual operator procedure).

The B2 approval table was not reused for AI repairs on purpose: B2 records
are one per B1 decision and their approval is consumed by the research
worker's remediation (`REVIEW_FEATURE_SPEC` only). An AI code repair is bound
to an AI plan and a commit, not to a B1 decision, and must never be picked
up by remediation.

## Which steps run automatically today

| Step | Runs | Where |
| --- | --- | --- |
| A3 gap observation | automatic | research worker, Feature Builder pass |
| Feature Builder forced re-extraction (bounded by `RESEARCH_MAX_REEXTRACTION_ATTEMPTS`) | automatic | research worker |
| B2.1 remediation of an `OPERATOR_APPROVED` `REVIEW_FEATURE_SPEC` request | automatic | research worker |
| B1 decisions | **manual** | `backend/scripts/generate_capability_operationalization_decisions.py` |
| B2 requests | **manual** | `backend/scripts/generate_capability_approval_requests.py` |
| B2 review (approve/reject) | **manual** | `backend/scripts/review_capability_approval_request.py` |
| B3 generation | **manual** | `backend/scripts/generate_capability_features.py` |
| Historical re-classification | **manual** | `backend/scripts/backfill_capability_gaps.py` |
| Capability Center AI analysis | operator click; optional bounded automatic run (off) | API / research worker |
| AI code repair dispatch and follow-up | after operator approval, flag off by default | research worker → GitHub Actions |

The dashboard says which manual script an issue waits for instead of
claiming the system is working on it.

## Diagnosis (`backend/app/services/capability_diagnosis.py`)

`PostgresResearchRepository.list_capability_dashboard_rows` returns one row
per gap with all evidence in a single query (lateral joins, no N+1): the
latest B1 decision, B2 request and its remediation event, B3 generation, the
candidate's latest re-extraction, the source's research job, the current
`research_feature_registry` entry and the latest registry snapshot
fingerprint.

`diagnose_capability_case` turns a row into a case:

- `problem.class`: `code_defect`, `missing_capability`, `missing_definition`,
  `incomplete_research_input`, `missing_external_data`, `registry_mapping`,
  `stale_metadata`, `insufficient_test_history`, `unknown`, `resolved`.
  Waiting approval and blocked automation are statuses, not classes.
- `problem.cause_code` and `problem.certainty`: `verified` (the evidence
  states it), `probable` (fits, alternatives remain) or `unknown`.
- `problem.hypotheses`: explicitly unverified explanations.
- `facts`: observed values only (gap code, builder status/reason, missing
  requirement keys, registry entry, observed-against-current-registry,
  re-extraction, research-job error, `paper_live_impact: none`).
- `workflow`: status, overview bucket, owner of the next step, what it waits
  for, the manual script if any, the active job (kind, id, leased or not),
  attempts and whether automatic retries apply, and whether a B2 approval
  belongs to the current B1 decision.
- `stale`: not observed for more than 14 days.
- `evidence_fingerprint`: identity of the evidence without case ids, so two
  candidates with the same evidence share one AI analysis, and any change
  in evidence invalidates old analyses and approvals.
- `technical`: every stored id, fingerprint, version and the classifier
  reference (`capability_requirements.py: build_capability_gap_observation`,
  shown as "where it was classified", never as a verified defect line).

A code defect is never inferred from a missing concept. Classification of
the four VPS reference rows (2026-10-06):

| Feature | Stored code / reason | Capability Center class |
| --- | --- | --- |
| `support_target_reached` (2 rows) | `REGISTRY_DISCOVERY_FAILURE` / `deterministic_semantics_not_yet_verified` | `registry_mapping`, probable; hypotheses: Feature Builder re-verifies stricter than the registry, or the resolution predates the registry entry. Becomes `stale_metadata` (verified) when the registry entry is `verified` and newer than the observation. |
| `resistance_target_reached` | same | same rule |
| `triangle_midline` | `RESOLVER_MAPPING_FAILURE` / `feature_support_exists_but_original_rule_definition_was_not_preserved` | `incomplete_research_input`, cause `rule_definition_not_preserved` (verified); hypotheses: extraction dropped the rule, or the source has no executable rule. Never auto-repaired. |

The current VPS state of these rows has not been re-read from this
environment (no database access); the classification above is what the code
produces for the stored values reported on 2026-10-06.

The A3 classifier itself is unchanged: changing `gap_domain` would change
the VPS-verified B1 routing. The Capability Center refines the meaning on
top of it.

### Status model

| Status | Bucket | Proven by |
| --- | --- | --- |
| `new` | new | no B1 decision yet |
| `waiting_manual_step` | new | the next step is a manual script (B1/B2/B3, backfill) |
| `awaiting_automatic_step` | new | an automatic stage (Feature Builder re-extraction) is expected, no job yet |
| `awaiting_approval` | needs_you | B2 `PENDING_OPERATOR_APPROVAL` for the current B1 decision |
| `needs_definition` | needs_you | missing deterministic definition |
| `needs_external_development` | needs_you | registry mapping, unknown cause, new primitive, external data |
| `repair_offered` | needs_you | valid AI analysis, deterministic assessment eligible, agent configured |
| `queued` | working | a queued re-extraction or an unleased active research job |
| `in_progress` | working | a research job with a live lease and worker id |
| `approved_waiting` | working | B2 `OPERATOR_APPROVED` `REVIEW_FEATURE_SPEC`, waiting for remediation pickup |
| `repair_approved`, `repair_running` | working | repair job approved / dispatched / workflow run running |
| `awaiting_merge`, `awaiting_deploy`, `awaiting_verification` | pr | PR open; merged; merge commit contained in the running release |
| `awaiting_verification` | pr | also: B3 generated the feature or remediation finished, no newer observation yet |
| `blocked`, `failed` | blocked | remediation blocked, re-extraction failed or exhausted, approved action without automation, remediation or repair did not resolve |
| `closed_no_action` | closed | operator rejected, or the candidate is rejected/archived/failed (no longer tested; severity none, action `candidate_closed`), or another gap of a candidate parked for short-side execution (waiting on `candidate_parked_short_side`, action `candidate_parked_short_side`) |
| `resolved_verified` | resolved | the latest observation classifies the gap as resolved |

"Pågår" (working) is never shown for `AUTO_BUILDABLE`, an approval, a
re-read request or a recorded need. "Löst" is never shown for an AI answer
or a PR.

### Short-side gap (2026-10-22)

Status: deployed 2026-10-22 on `b0e8308` with migration
`099_research_short_side_parking.sql` (32 candidates parked as
`needs_feature / short_side_execution`). Contract:
`docs/research-document-books.md`, "Direction".

Short and ambiguous research candidates are parked as `needs_feature` with
`validation_summary.feature_gap.feature = 'short_side_execution'` instead of
being rejected for `long_only_spot_adapter`. Each one has a gap row written
by the research repository (not by the Feature Builder or A3):
`normalized_feature_key = 'short_side_execution'`, `status = 'blocked'`,
`gap_domain = 'external_gap'`, `gap_code = 'SHORT_SIDE_EXECUTION_MISSING'`,
`resolver_version = capability_classifier_version = 'short-side-park-v1'`,
`capability_ir.missing_requirements = [execution.short_side (target),
analysis.backtest.short_side_adapter (dependency)]`. The dashboard query
also returns `candidate_parked_feature`.

Diagnosis: class `missing_capability`, cause
`short_side_execution_missing` (verified), status
`needs_external_development`, owner operator, waiting on
`short_side_execution`, no script, action `build_short_side_execution`,
impact `short_side_candidate_parked`, so ten parked short strategies show
one issue "short side execution". It is never auto-repaired:
`auto_repair_allowed_by_class` is false (`NEVER_AUTO_REPAIR_CAUSES`),
`assess_repair` refuses the class, and the automatic AI analysis only takes
`registry_mapping`/`unknown`/`code_defect`/`stale_metadata`. The B1 input
(`list_capability_gap_observation_rows`) and the backfill input skip
resolver `short-side-park-v1`, so no B1/B2/B3 step or re-classification
touches it. The other gaps of a parked candidate are `closed_no_action`
(waiting on `candidate_parked_short_side`). The A3 classifier and B1 policy
are unchanged. Short execution itself needs an explicit operator decision
and a separate change of PAPER/LIVE, Risk Guard and the backtest adapter;
nothing here enables it.

### Grouping

Cases with the same feature **and** the same problem class and cause form
one issue (`issue:<16 hex>` = sha256 of feature|class|cause). Different
causes for the same feature are separate issues. Each issue keeps all its
cases with candidate, source, status and technical evidence; the lead case
is the most actionable one. `status_counts` shows the per-case statuses.

## AI analysis (`capability_analysis.py`)

- Role `capability_diagnosis`: DeepSeek Flash, thinking disabled, 1800
  output tokens (`app/ai/catalog.py`). A separate role so it has its own
  kill switch (`CAPABILITY_DIAGNOSIS_AI_ENABLED`) and its own `ai_usage`
  purpose (`capability:diagnosis`). It goes through `AIProviderClient`, so
  the global and per-provider budgets apply.
- Input: the deterministic diagnosis only (redacted), plus the allow-listed
  files of the area and the repair scope. Source texts and logs are marked
  as data.
- Output is validated: cited facts must be supplied fact codes, files must
  be supplied files, certainty is capped at the deterministic certainty and
  becomes `unknown` without supporting facts. Dropped claims are recorded.
  Unusable answers are stored as `invalid` and never offered.
- Reuse: the latest valid analysis for the same `evidence_fingerprint` and
  prompt version is served instead of a new call.
- Limits: `CAPABILITY_DIAGNOSIS_MAX_CALLS_PER_ISSUE_PER_DAY` (default 3,
  invalid answers count). Automatic analysis
  (`CAPABILITY_AUTO_DIAGNOSIS_ENABLED`, default **false**) runs in the
  research worker only when the cycle is idle, one issue per cycle, at most
  `CAPABILITY_AUTO_DIAGNOSIS_DAILY_LIMIT` (default 5) per 24 h, only for
  non-stale open issues of classes where code may be the fix, and needs
  `CAPABILITY_AUTO_DIAGNOSIS_OWNER_USER_ID`.

`assess_repair` decides deterministically between AI repair and prompt. An
AI repair is offered only when the class allows code to be the fix
(`registry_mapping`, `stale_metadata`, `code_defect`, `unknown`), the AI
says it is suitable, risk is low, scope is small, no more information is
needed, the root cause is not unknown, at least one code file is named, at
most 6 files, every code file is inside the repair scope, the plan is not
rejected, the issue is open and not stale. Missing definitions, external
data and research input always get the prompt. The cost of an agent run
cannot be estimated reliably; the UI says so and shows the budget cap.

## Prompt generator (`capability_prompt.py`)

`GET /v1/research/capability-notices/{issue_id}/prompt` builds a Swedish
task prompt deterministically (no AI call): problem, verified facts,
hypotheses, stored AI analysis quoted as data, affected candidates and
sources, technical details, previous attempts (remediation, re-extraction,
generation, repair jobs), a recommendation per action code, the files to
read first, the repository rules (map the architecture first, no duplicate
systems, no guessed trading rules, no PAPER/LIVE/Risk Guard changes, no
secrets, fail closed, tests, docs in the same commit) and the expected
result (PR without merge or deploy). Only allow-listed fields are used;
free text is redacted (API keys, GitHub tokens, JWTs, bearer tokens,
database URLs, `key=value` secrets) and capped. No setting or environment
value is read.

## AI code repair (`capability_repair*.py`, migrations 094 and 096)

Tables:

- `research_capability_analyses`: stored analyses (valid/invalid), plan,
  plan fingerprint, validation, cost, trigger, and the operator's plan
  rejection.
- `research_capability_repair_jobs`: one row per approval;
  `approval_fingerprint` unique; partial unique index on `issue_id` for the
  open statuses (one open repair per issue, so a double click or a parallel
  approval returns the existing job).
- `research_capability_repair_events`: append-only (`approved`,
  `plan_rejected`, `dispatched`, `dispatch_blocked`, `run_started`,
  `run_failed`, `pr_created`, `merged`, `pr_closed`, `deployed`, `verified`,
  `verification_failed`, `cancelled`; since migration 096 also
  `run_authorized`, `run_refused`, `publish_authorized`, `restart_allowed`,
  `revoked`).
- Migration 096 (`096_capability_repair_run_binding.sql`) adds to the jobs
  table `dispatch_manifest_sha256`, `dispatched_at`, `authorized_run_attempt`,
  `restart_allowed` and `restart_allowed_at` (see "One run per dispatch").

"Godkänn AI-fix" (`POST .../{issue_id}/repair` with `analysis_id`,
`plan_fingerprint`, `evidence_fingerprint`) is refused unless the evidence,
the analysis and the plan are the current ones, the plan is not rejected,
the assessment is eligible, the agent is configured (flag, GitHub token
and signing key) and the API knows its release SHA. The job binds the issue,
evidence, analysis, plan, **base commit** (the API's running release SHA;
`base_commit_unknown` refuses the approval when it cannot be read), scope
(`policy_version`, the **exact approved files** from the plan, the affected
strategy candidates, tools, file limit, budget, timeout,
`merge_allowed=false`, `deploy_allowed=false`, `production_secrets=false`)
and operator into `approval_fingerprint`, so an approval can never be reused
for another commit, file set or policy. "Avslå plan" records the
rejection; the issue falls back to the prompt.

The research worker (`capability_repair_worker.py`, when
`CAPABILITY_REPAIR_AGENT_ENABLED=true` and a token is set) leases one due job
per idle cycle (`for update skip locked`, per-job poll interval
`CAPABILITY_REPAIR_POLL_SECONDS`, default 300):

1. `approved`: rebuild the issue; cancel when the evidence changed
   (`stale_evidence_before_dispatch`), the policy version changed
   (`policy_changed_reapproval_required`), the base commit is not on main
   (`base_commit_unverifiable`) or main changed an approved file since the
   approval (`stale_base_commit`). Otherwise build the manifest (job id,
   approval and plan fingerprints, base commit, approved files, affected
   candidates, budget, SHA-256 of the brief, a fresh `dispatch_nonce` and
   `issued_at`), sign it with HMAC-SHA256
   (`CAPABILITY_REPAIR_SIGNING_KEY`), store its SHA-256 on the job
   (`record_dispatch`, only while the worker still holds the lease and the
   job is still `approved`; a revocation in between stops the dispatch) and
   dispatch `.github/workflows/capability-repair-agent.yml` with job id,
   manifest, signature and brief. A failed dispatch is not retried past
   `max_attempts` (1).
2. `dispatched`/`running`: follow only the workflow run the API bound to
   the job (`workflow_run_id`, read by id) and the PR for branch
   `capability-repair/<job id>`. No other run is ever adopted, also not one
   with the job id in its name. A dispatch that no run claimed within the
   authorization window (30 minutes, plus 10 minutes grace) is `failed`
   (`run_never_authorized`). A finished run without a PR is `failed` (no
   automatic retry), unless the operator granted a restart (below).
3. `pr_created`: wait for merge (`merged`) or close (`cancelled`). The PR's
   result marker supplies changed files, test result and agent cost.
4. `merged`: `deployed` once the merge commit is contained in the release
   the research worker runs (GitHub compare API).
5. `deployed`: `verified` only when every case of the issue was observed
   again after the deploy and is resolved; if re-observed and not resolved,
   `failed` (`problem_persists_after_deploy`).

### Trusted check and workflow (repair policy v3, 2026-10-21)

The rules live in one standard-library-only module,
`backend/app/services/capability_repair_policy.py` (`POLICY_VERSION =
capability-repair-policy-v3`; v3 added the dispatch nonce, the issue time
and the API's run authorization, so jobs approved under v2 are cancelled
with `policy_changed_reapproval_required` and need a new approval); `capability_analysis.py` and
`capability_repair.py` import them. `backend/scripts/check_capability_repair_scope.py`
loads that module **by file path** and is run with `python -I` (no
`PYTHONPATH`, no user site, no `app` package import), so neither an
editable install nor a file written by the agent can replace it.

Two layers:

- **Hard policy** (never part of a plan). Allowed at most: the capability
  registry/requirements/operationalization/feature-generator modules,
  `research_feature_builder.py`, `research_schema_reextraction.py`, their
  tests and `docs/*.md`. Forbidden, deny wins: the repair machinery and its
  rules, check, tests and doc (`capability_repair*`, `capability_analysis.py`,
  `capability_diagnosis.py`, `capability_dashboard.py`, `capability_prompt.py`,
  the check script, `test_capability_repair*`, `test_capability_analysis.py`,
  `test_capability_center*`, `conftest.py`, `docs/capability-center.md`,
  `AGENTS.md`), `.github/`, `deploy/`, `backend/postgres/`, `pyproject.toml`,
  `config.py`, `app/ai/`, `main.py`, `app/dependencies/`, `app/workers/`,
  the authorize script (`backend/scripts/capability_repair_*`), every shared
  trading and strategy-evaluation module (`SHARED_TRADING_PATHS`: `*risk*`,
  `*paper*`, `*live*`, `*execution*`, `*champion*`, `*challenger*`,
  `*promotion*`, `*activation*`, `*colony*`, `*genome*`, `*lifecycle*`,
  `*venue*`, `*order*`, `okx*`, `strategy_registry.py`,
  `agent_strategy.py`, `*backtest*`, `walk_forward*`,
  `research_validation*`, `research_timeframe_synthesis.py`,
  `app/domain/`) and secrets. Paths are normalized safely (the old
  `lstrip("./")` turned `.github/…` into `github/…`; `..`, absolute paths
  and symlinks are refused).
- **Per-job grant**: the plan's exact files, checked against the hard
  policy at approval, at dispatch and again in every workflow job.

The workflow has four jobs, each on its own runner:

1. `authorize` (only on `main`): reads the base commit from the manifest,
   checks it out (trusted), verifies the HMAC signature, policy version,
   job id, brief hash and file grant with the trusted script, that the
   commit is an ancestor of `origin/main` and that no approved file changed
   on main since. A manual dispatch without a valid signature stops here.
   Then it asks the API to authorize the run (`start`, see "One run per
   dispatch"); a valid signature alone is not enough.
2. `agent`: copies the base commit without `.git`, runs Claude Code
   (`@anthropic-ai/claude-code@2.1.280`) with Read/Grep/Glob/Edit/Write only
   and `--max-budget-usd` from the signed manifest, then exports every
   difference as data (`bundle`). Nothing on this runner is trusted later.
3. `tests` (PostgreSQL 17 service as in `backend-tests.yml`): fresh
   checkouts of the base commit; the trusted `check` refuses any change
   outside the grant or the hard policy (nothing is applied then), applies
   the rest, installs the backend, applies all migrations with
   `deploy/apply-postgres-migrations.sh --apply` to the throwaway database
   and runs `pytest -q -rs` with only `TEST_DATABASE_URL` in the
   environment. The trusted `test-result` verdict is `passed` only for exit
   code 0 **and** no "TEST_DATABASE_URL is not configured" skip; otherwise
   `failed` or `not_run`. The signing key is only in the check step. The
   verdict and the full `pytest.txt` are uploaded as the `repair-tests`
   artifact (`if: always()`, kept 7 days). The last step, `test-gate`,
   runs `if: always()` after a passed scope check and makes the job red
   unless the trusted verdict is `passed`: failed tests, a failed install,
   a missing PostgreSQL or a failed migration (no verdict file =
   `not_run`) are all red. No step in the job uses `|| true` or
   `continue-on-error`.
4. `pr` (also after red tests, never after a refused scope check or a
   refused authorization): fresh checkouts, re-verifies signature and
   changes, asks the API again whether the approval is still active for
   this run (`publish`), commits with `core.hooksPath=/dev/null`, pushes
   `capability-repair/<job id>` and opens a **draft** PR against main
   titled `[tests failed]` / `[tests not run]` unless the verdict passed;
   such a PR body says "Not verified … Do not merge". The job then sets the
   commit status `capability-repair/tests` on the PR head: `success` only
   for a passed verdict, otherwise `failure`. A draft PR with failed tests
   therefore never shows as verified or merge-ready. The backend reads the
   verdict through `normalize_reported_tests`, which never reports passed
   without exit code 0 and database tests.

Secrets in the `capability-repair` environment: `ANTHROPIC_API_KEY` (agent
step only) and `CAPABILITY_REPAIR_SIGNING_KEY` (verify/check steps only).
Repository variables (not secrets): `CAPABILITY_REPAIR_API_URL`, the
public https origin of the API (for example `https://api.example.com`,
without a path), and optionally `CAPABILITY_REPAIR_OIDC_AUDIENCE` (default
`tradingcenter-capability-repair`, must equal the API's setting). Only the
`authorize` and `pr` jobs have `id-token: write`; the agent and the job that
runs the agent's code cannot mint an OIDC token.
Restrict the environment to the `main` branch. The workflow never merges,
deploys or reaches the VPS. PRs opened with the workflow token do not
trigger other workflows (GitHub rule).

**Not verified on GitHub yet:** the workflow has not run in GitHub Actions,
and the OIDC exchange with the API has not run against GitHub's real
tokens. The policy, the check script and `test-gate` (run as real
`python -I` processes), the authorize script's fail-closed input checks
and the workflow structure are covered by
`backend/tests/test_capability_repair_policy.py`; the run binding, the
OIDC verification (locally minted RS256 tokens) and the endpoint by
`test_capability_repair_run_binding.py`.

### One run per dispatch (repair policy v3, migration 096)

The HMAC signature proves what the operator approved, not that the approval
is still active: the manifest is a plain workflow input, so anyone who can
dispatch the workflow could replay an old one. Therefore no run acts on a
signature alone:

- Every dispatch signs a fresh `dispatch_nonce` and `issued_at` (manifests
  older than 4 hours or more than 5 minutes in the future are refused by
  the trusted check). The worker stores the manifest's SHA-256 on the job
  before it dispatches; a new dispatch replaces it, so an earlier or copied
  manifest has another hash.
- The `authorize` job calls `POST /v1/capability-repair/authorize-run`
  (`backend/scripts/capability_repair_authorize_run.sh start`) with the
  run's **GitHub OIDC token** and the manifest hash. The API
  (`capability_repair_oidc.py`) verifies the token with GitHub's JWKS
  (RS256 only, issuer `https://token.actions.githubusercontent.com`, the
  configured audience, expiry) and requires `repository`, `ref` =
  `refs/heads/main`, `event_name` = `workflow_dispatch`, `environment` =
  `capability-repair` and `workflow_ref` = this workflow on main. The run
  id and attempt come from the verified token, never from the request.
- `decide_run_authorization` (`capability_repair.py`), applied by
  `authorize_run` under `SELECT … FOR UPDATE`, binds the first run that
  presents the current manifest of a dispatched job within 30 minutes
  (`workflow_run_id`, `authorized_run_attempt`, status `running`) and
  refuses everything else: another or a concurrent run
  (`job_bound_to_another_run`), an earlier manifest
  (`manifest_not_current_dispatch`), a revoked, failed, finished or
  cancelled job (`job_<status>`), a stale dispatch (`dispatch_expired`), an
  older attempt (`run_attempt_superseded`) and a re-run without the
  operator's grant (`restart_not_allowed`, `restart_grant_expired`,
  `attempts_exhausted`). The bound attempt asking again is allowed
  (idempotent).
- The `pr` job asks again (`publish`) before it pushes: only the bound run
  and attempt of a job that is still `running` may open the pull request,
  so a revocation while the agent works stops the PR.
- Every decision is an event (`run_authorized`, `publish_authorized`,
  `run_refused` with phase, reason, run id and attempt; actor
  `github-run:<id>/<attempt>`).
- **Revoke** ("Återkalla godkännandet",
  `POST …/{issue_id}/repair/revoke`): an `approved`, `dispatched` or
  `running` job becomes `cancelled` (`revoked_by_operator`), its lease and
  restart grant are dropped, and from then on every `start` and `publish`
  for it is refused (event `revoked`).
- **Restart** (`POST …/{issue_id}/repair/allow-restart`): the only way to
  re-run. For the issue's latest job with a bound run and no pull request,
  `running` or failed with `workflow_*_without_pr` (reopened as `running`
  when no other repair of the issue is open). It sets `restart_allowed`
  for 30 minutes and raises `max_attempts` by one (at most 3 attempts in
  all). Re-run **all jobs** of the bound run in GitHub; the new attempt is
  authorized once and the grant is used up. "Re-run failed jobs" skips
  `authorize` and is refused at `publish`. While a grant is valid the
  worker waits for the re-run instead of failing the job (event
  `restart_allowed`).

The endpoint is public (GitHub calls it) but answers 403
`repair_agent_disabled` unless the agent is enabled on PostgreSQL, 401 for
any token that is not this workflow's, and it never returns job data,
database credentials or keys. Nothing in the workflow holds a database
credential or an API key for TradingCenter.

### Strategy-scoped changes

Per-strategy behaviour already lives in per-strategy data: a candidate's
`research_rule_spec_v1` and feature specs, the agent genome (own cash,
`max_position_pct`, `risk_per_trade_pct`, exit policy, see
`docs/architecture.md` "Per-agent risk") and strategy versions, changed
through Research → Challenger → Promotion Gate. The code agent never edits
shared trading, risk, PAPER or LIVE modules; a plan that needs one gets
`requires_strategy_scoped_decision` and the prompt instead, and the prompt
tells the developer to bind the change to the strategy id/version, keep
shared code backward compatible with tests for the other strategies, and
never weaken global guards (LIVE lock, `paper_entry_pause`, Risk Guard's
global limits). The approved job records the affected candidates; they are
data only and never grant a file.

`backend/tests/test_strategy_scoped_isolation.py` pins this: changing
strategy A's rule spec or timeframe does not change strategy B's signal,
genome or required timeframes; evaluation never mutates a genome; the
shared evaluator keeps plain genomes working when another strategy uses a
new optional field; a genome cannot relax the colony daily-loss guard, the
colony exposure cap or the execution halt (those come from `RiskContext`,
not the genome); LIVE stays locked without both `LIVE_TRADING_ENABLED` and
`LIVE_TRADING_CONFIRMATION`; a candidate id cannot grant files; global
settings, workers, migrations and AI roles are never repairable; and a plan
that touches shared trading code is never auto-repaired. The full backend
suite runs in the workflow's `tests` job, so a shared-code change that
breaks another strategy's tests is red.

Not built (future work, needs its own decision): per-strategy code modules
or plug-ins with their own repair scope, per-strategy Risk Guard
exceptions, a rule that the agent may only add to existing test files
(today an allowed test file may be edited; the draft PR's human review is
the control), and repair of shared research code behind a per-strategy
feature flag.

### Reuse by the Strategy Advisor (2026-10-22)

The Strategy Advisor issue ledger (`docs/architecture.md`, "Strategy Advisor
issue lifecycle") reuses, unchanged, `redact` from `capability_prompt.py`,
`approved_files_for_plan` from `capability_repair_policy.py` (to tell the
operator that an advisor code defect is outside the AI repair scope; the
scope is not widened), `running_release_sha` and the GitHub client. The
client got one read-only method, `get_pull(number)`, which the learning
worker uses to follow a pull request the operator linked to an approved
advisor code action. No advisor issue is dispatched to the repair workflow:
every advisor code plan names files outside `REPAIR_ALLOWED_PATHS`
(`agent_advisor.py`, migrations, shared gate code), and the advisor card
states that "Approve Fix" records a manual code fix and starts no AI repair
(`approval_effect`, 2026-10-22). Widening the policy for advisor files would
be a separate decision.

## Endpoints

| Method | Path | Effect |
| --- | --- | --- |
| GET | `/v1/research/capability-notices?limit=` | issues, summary (`overview`, `case_overview`, legacy keys), repair settings; read-only, no AI |
| GET | `/v1/research/capability-notices/{issue_id}` | issue, repair jobs, repair events |
| GET | `/v1/research/capability-notices/{issue_id}/prompt` | deterministic prompt |
| POST | `/v1/research/capability-notices/{issue_id}/analyze` | one AI analysis or the stored one |
| POST | `/v1/research/capability-notices/{issue_id}/repair` | approve one plan (idempotent) |
| POST | `/v1/research/capability-notices/{issue_id}/reject-plan` | reject the plan |
| POST | `/v1/research/capability-notices/{issue_id}/repair/revoke` | revoke the open approval (`reason` optional); 409 when nothing is open |
| POST | `/v1/research/capability-notices/{issue_id}/repair/allow-restart` | single-use, 30-minute grant for one re-run of the bound run; 409 otherwise |
| POST | `/v1/capability-repair/authorize-run` | public, GitHub OIDC bearer token only: `start`/`publish` authorization of one workflow run |

The legacy notice fields `state` and the summary keys `needs_decision`,
`needs_definition`, `system_working`, `internal_error`, `done` remain for
compatibility, now derived from the evidence-backed status. `message_sv` and
`message_en` were removed; the dashboard renders texts from the codes.

## Flags and secrets

| Setting | Default | Meaning |
| --- | --- | --- |
| `CAPABILITY_DIAGNOSIS_AI_ENABLED` | true | "Analysera med AI" button (operator click only) |
| `CAPABILITY_DIAGNOSIS_MAX_CALLS_PER_ISSUE_PER_DAY` | 3 | per-issue cap |
| `CAPABILITY_AUTO_DIAGNOSIS_ENABLED` | false | bounded automatic analysis in the research worker |
| `CAPABILITY_AUTO_DIAGNOSIS_DAILY_LIMIT` | 5 | automatic analyses per 24 h |
| `CAPABILITY_AUTO_DIAGNOSIS_OWNER_USER_ID` | empty | operator whose sources are analysed |
| `CAPABILITY_REPAIR_AGENT_ENABLED` | false | dispatch and follow-up of approved repairs |
| `CAPABILITY_REPAIR_GITHUB_TOKEN` | empty | fine-grained token, this repository only: Actions read/write, Pull requests read, Contents read |
| `CAPABILITY_REPAIR_SIGNING_KEY` | empty | HMAC key for the approval manifest; same value as the GitHub secret. Empty keeps the agent off |
| `CAPABILITY_REPAIR_GITHUB_REPO` | `andre84o/tradingcenter` | |
| `CAPABILITY_REPAIR_WORKFLOW` | `capability-repair-agent.yml` | |
| `CAPABILITY_REPAIR_BUDGET_USD` | 5.0 | Claude Code budget cap per job |
| `CAPABILITY_REPAIR_POLL_SECONDS` | 300 | GitHub poll interval per job |
| `CAPABILITY_REPAIR_OIDC_AUDIENCE` | `tradingcenter-capability-repair` | audience the API requires in the workflow's OIDC token |
| GitHub variable `CAPABILITY_REPAIR_API_URL` | — | https origin of the API the workflow asks for authorization; unset = every run stops in `authorize` |
| GitHub variable `CAPABILITY_REPAIR_OIDC_AUDIENCE` | — | optional; same value as the API setting |
| GitHub secret `ANTHROPIC_API_KEY` | — | in the GitHub environment `capability-repair` only |

## Activation (operator; done on the VPS and GitHub on 2026-10-21, controlled test job pending)

1. Deploy the release (`docs/staged-backend-release.md`).
2. Apply `094_capability_repair.sql` with the "Deploy VPS" workflow's
   `migrate` mode (`docs/manual-vps-deploy.md`); without it the diagnosis,
   statuses and prompt work and the AI parts report `available: false`.
3. Optional AI repair: create the GitHub environment `capability-repair`
   (deployment branch `main` only) with the secrets `ANTHROPIC_API_KEY` and
   `CAPABILITY_REPAIR_SIGNING_KEY` (a long random value); create the
   fine-grained token; set `CAPABILITY_REPAIR_GITHUB_TOKEN`,
   `CAPABILITY_REPAIR_SIGNING_KEY` (same value) and
   `CAPABILITY_REPAIR_AGENT_ENABLED=true` in `/etc/tradingcenter/.env`;
   apply `096_capability_repair_run_binding.sql` the same way as 094; set
   the repository variable `CAPABILITY_REPAIR_API_URL`; move the research
   worker and the API to a release that contains repair policy v3 (the API
   needs `PyJWT[crypto]`, installed with the backend). Before the first
   real job, run one controlled test and check the `run_authorized`,
   `publish_authorized` and the `capability-repair/tests` status.

## Tests

`backend/tests/test_capability_dashboard.py` (classification, statuses,
reference cases, grouping), `test_capability_dashboard_repository.py` (the
query against PostgreSQL), `test_capability_prompt.py`,
`test_capability_analysis.py`, `test_capability_repair.py` (binding, stale
approvals, lifecycle), `test_capability_repair_repository.py` (idempotence,
concurrent approvals, leases against PostgreSQL),
`test_capability_center_api.py` (endpoints, revoke/restart and worker steps
with fakes), `test_capability_repair_run_binding.py` (one run per dispatch,
OIDC, the authorize endpoint, concurrency and audit against PostgreSQL),
`test_capability_repair_policy.py` (policy, check script, `test-gate`,
workflow structure), `test_strategy_scoped_isolation.py`,
`test_capability_center_dashboard_contract.py`,
`test_research_direction_parking.py` (short-side gap diagnosis, no auto
repair, parked candidates' other gaps closed), and
`app/dashboard/capability-center-model.test.ts` (`npm test`).
