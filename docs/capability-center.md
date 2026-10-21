# Capability Center (Kapabilitetscenter)

Status (2026-10-21): merged in PR #379 (main `c6286a5`).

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
- The AI code repair is not activated (flag off, no GitHub token, no
  `capability-repair` environment).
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
data are classified as before. The existing candidate remains `rejected`
for `long_only_spot_adapter`; its recorded B2.1 remediation remains
`remediation_blocked / rejected_candidate_not_remediable`. The UI must not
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
| `closed_no_action` | closed | operator rejected, or the candidate is rejected/archived/failed (no longer tested; severity none, action `candidate_closed`) |
| `resolved_verified` | resolved | the latest observation classifies the gap as resolved |

"Pågår" (working) is never shown for `AUTO_BUILDABLE`, an approval, a
re-read request or a recorded need. "Löst" is never shown for an AI answer
or a PR.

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

## AI code repair (`capability_repair*.py`, migration 094)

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
  `verification_failed`, `cancelled`).

"Godkänn AI-fix" (`POST .../{issue_id}/repair` with `analysis_id`,
`plan_fingerprint`, `evidence_fingerprint`) is refused unless the evidence,
the analysis and the plan are the current ones, the plan is not rejected,
the assessment is eligible and the agent is configured. The job binds the
issue, evidence, analysis, plan, base commit (the API's running release
SHA), scope (allowed and forbidden paths, tools, file limit, budget,
timeout, `merge_allowed=false`, `deploy_allowed=false`,
`production_secrets=false`), budget and operator. "Avslå plan" records the
rejection; the issue falls back to the prompt.

The research worker (`capability_repair_worker.py`, when
`CAPABILITY_REPAIR_AGENT_ENABLED=true` and a token is set) leases one due job
per idle cycle (`for update skip locked`, per-job poll interval
`CAPABILITY_REPAIR_POLL_SECONDS`, default 300):

1. `approved`: rebuild the issue; if the evidence changed, cancel. Otherwise
   dispatch `.github/workflows/capability-repair-agent.yml` with the job id,
   plan fingerprint, budget and the bounded brief (`repair_brief`). A failed
   dispatch is not retried past `max_attempts` (1).
2. `dispatched`/`running`: find the workflow run (run-name carries the job
   id) and the PR for branch `capability-repair/<job id>`. A finished run
   without a PR is `failed` (no automatic retry).
3. `pr_created`: wait for merge (`merged`) or close (`cancelled`). The PR's
   result marker supplies changed files, test result and agent cost.
4. `merged`: `deployed` once the merge commit is contained in the release
   the research worker runs (GitHub compare API).
5. `deployed`: `verified` only when every case of the issue was observed
   again after the deploy and is resolved; if re-observed and not resolved,
   `failed` (`problem_persists_after_deploy`).

The workflow (GitHub Actions, environment `capability-repair`, 30 min
timeout) validates its inputs, checks out `main` without persisted
credentials, creates the branch, runs Claude Code
(`@anthropic-ai/claude-code@2.1.280`, pinned) in print mode with **file
tools only** (Read, Grep, Glob, Edit, Write; Bash, web and task tools
disallowed) and `--max-budget-usd`, checks the diff with
`backend/scripts/check_capability_repair_scope.py` (same rules as the
backend; empty diff or violation means no PR), runs `pytest -q` in a step
without any secret, then commits and opens a **draft** PR with a
machine-readable result marker. `ANTHROPIC_API_KEY` is present only in the
agent step; the agent cannot run shell commands, so it cannot run code with
that key. The workflow never merges, deploys or reaches the VPS. PRs opened
with the workflow token do not trigger other workflows (GitHub rule), so the
backend test workflow runs when the operator pushes to the branch or
re-runs it; the repair workflow already ran the full backend suite.

Repair scope (`capability_analysis.py`): allowed
`backend/app/services/capability_*.py`, `research_feature_builder.py`,
`research_schema_reextraction.py`, `backend/scripts/*capability*.py`,
capability and feature-builder tests, `docs/*.md`, `README.md`; forbidden
(wins) `.github/`, `deploy/`, `backend/postgres/`, `config.py`, `app/ai/`,
`main.py`, `app/workers/`, any service matching risk, paper, execution,
champion, promotion, colony, okx, the repair modules themselves, `*.env`,
`*secret*`.

## Endpoints

| Method | Path | Effect |
| --- | --- | --- |
| GET | `/v1/research/capability-notices?limit=` | issues, summary (`overview`, `case_overview`, legacy keys), repair settings; read-only, no AI |
| GET | `/v1/research/capability-notices/{issue_id}` | issue, repair jobs, repair events |
| GET | `/v1/research/capability-notices/{issue_id}/prompt` | deterministic prompt |
| POST | `/v1/research/capability-notices/{issue_id}/analyze` | one AI analysis or the stored one |
| POST | `/v1/research/capability-notices/{issue_id}/repair` | approve one plan (idempotent) |
| POST | `/v1/research/capability-notices/{issue_id}/reject-plan` | reject the plan |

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
| `CAPABILITY_REPAIR_GITHUB_REPO` | `andre84o/tradingcenter` | |
| `CAPABILITY_REPAIR_WORKFLOW` | `capability-repair-agent.yml` | |
| `CAPABILITY_REPAIR_BUDGET_USD` | 5.0 | Claude Code budget cap per job |
| `CAPABILITY_REPAIR_POLL_SECONDS` | 300 | GitHub poll interval per job |
| GitHub secret `ANTHROPIC_API_KEY` | — | in the GitHub environment `capability-repair` only |

## Activation (operator, not done)

1. Deploy the release (`docs/staged-backend-release.md`).
2. Apply `094_capability_repair.sql` with the "Deploy VPS" workflow's
   `migrate` mode (`docs/manual-vps-deploy.md`); without it the diagnosis,
   statuses and prompt work and the AI parts report `available: false`.
3. Optional AI repair: create the GitHub environment `capability-repair`
   with `ANTHROPIC_API_KEY`; create the fine-grained token; set
   `CAPABILITY_REPAIR_GITHUB_TOKEN` and `CAPABILITY_REPAIR_AGENT_ENABLED=true`
   in the research worker's and the API's environment; move the research
   worker and the API to the release.

## Tests

`backend/tests/test_capability_dashboard.py` (classification, statuses,
reference cases, grouping), `test_capability_dashboard_repository.py` (the
query against PostgreSQL), `test_capability_prompt.py`,
`test_capability_analysis.py`, `test_capability_repair.py` (binding, stale
approvals, lifecycle), `test_capability_repair_repository.py` (idempotence,
concurrent approvals, leases against PostgreSQL),
`test_capability_center_api.py` (endpoints and worker steps with fakes),
`test_capability_center_dashboard_contract.py`, and
`app/dashboard/capability-center-model.test.ts` (`npm test`).
