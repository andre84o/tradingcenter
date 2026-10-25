# Deleting items from the dashboard

Status: deployed 2026-10-22 on `e07dfbd` for research sources, Research Hub
tests and Strategy Lab library strategies
(`backend/app/services/operator_deletion.py`). Migration
`102_operator_deletions.sql` applied through Deploy VPS `migrate`; API
switched with `deploy-api` (`DEPLOY_API_OK e07dfbd…`, rollback `824d55a`).
Verified: deleting the failed research source `Ondrej_Bucek_Bc_thesis.pdf`
(`c0b3cfae-218c-448b-9a9e-4eee282fcb1a`) from the dashboard wrote its
`operator_deletions` row (05:34:42 CEST). Research Hub test and library
strategy deletion are deployed but not yet exercised. The Postgres
integration tests (`TEST_DATABASE_URL`) run in CI only. Note: until the API
serves the `deletion` field (new release), the dashboard shows no delete
buttons by design. **Strategy Lab AI proposal deletion is not implemented**: the
schema does not allow it (see "Strategy Lab AI proposals" below). The
dashboard control (`DeleteControl`) is on the Research-inläsning rows, Research Hub test cards and Strategy Lab library cards; AI proposal cards show no button (no `deletion` field).

One shared way to delete things from the dashboard so that the item is
really removed from the database and disk on the VPS, never silently, and
never something that is in use.

## Principles

- **Only safe items can be deleted.** The backend decides, per item, and
  says why not. Protected: anything running or queued, a Challenger, a
  promoted or Champion strategy, a strategy in validation, and the source or
  test that such a strategy came from. Everything else (failed, rejected,
  unused, drafts) can be deleted.
- **Checked twice.** Every list payload carries the decision so the button
  can be disabled with a reason; the delete endpoint re-checks inside the
  deleting transaction and answers `409` with the reason if the item became
  protected in between.
- **Traceable.** Each deletion writes one `operator_deletions` row (type, id,
  who, a JSON summary of what was removed: title, status, counts of rows and
  files) in the same transaction.
- **Nothing in PAPER/LIVE, Risk Guard, orders or activation is ever touched.**
  `ai_usage` rows stay (their research job link becomes NULL), so costs are
  never lost.

## API contract

Every list item that can be deleted gets:

```json
"deletion": { "allowed": true, "reason": null }
"deletion": { "allowed": false, "reason": "is_challenger" }
```

Endpoints (POST, because the API's CORS allows GET/POST/OPTIONS; authenticated
user, owner check where the resource has an owner):

| Resource | List payload | Delete endpoint |
| --- | --- | --- |
| Research source (Research-inläsning) | jobs/sources list | `POST /v1/research/sources/{source_id}/delete` |
| Research Hub test | `GET /v1/research/queue` items | `POST /v1/research/queue/{entry_id}/delete` |
| Strategy (Strategy Lab library) | `GET /v1/research/strategies` items | `POST /v1/research/strategies/{id}/delete` |
| Strategy Lab AI proposal | `GET /v1/strategy-lab/proposals` items | `POST /v1/strategy-lab/proposals/{id}/delete` |

Responses: `200 {"deleted": true, "resource_type": ..., "resource_id": ...}`;
`404` unknown; `409 {"detail": {"reason": "<code>", "message": "..."}}` when
not allowed (raised as `operator_deletion.DeletionBlocked`, mapped in
`main.py`); `503` when PostgreSQL or the queue cannot be read.

`{"allowed": false, "reason": null}` means the decision could not be read
(database or queue unavailable): no button, nothing is guessed.

Reason codes (stable, translated in the UI under `common.delete.reasons`):

| Code | Meaning |
| --- | --- |
| `running` | the job or test is running or queued |
| `in_validation` | a strategy from it is being validated (queued_backtest, backtesting, walk_forward) |
| `validated` | a strategy from it is validated |
| `is_challenger` | it is, or produced, a Challenger |
| `is_champion` | it is, or produced, a promoted / Champion strategy (or one with a PAPER Shadow run) |
| `has_dependent_tests` | later test steps or results depend on it |
| `not_owner` | belongs to another user |

## Rules per resource (backend)

Shared candidate rules (`operator_deletion.candidate_protection` /
`candidate_reason`). A `strategy_candidates` row is **protected** when its
status is `queued_backtest`, `backtesting`, `walk_forward` (`in_validation`),
`validated` (`validated`), `challenger` (`is_challenger`) or `promoted`
(`is_champion`), when a `challengers` or `strategy_versions` row has it as
`source_candidate_id` (`is_challenger`), or when a `champion_history`,
`paper_shadow_runs` or `paper_strategy_activations` row belongs to that
version or Challenger (`is_champion`). Deleting it with its experiments is
additionally refused when a Research Hub entry that is `pending` or
`running` tests or produced it, or the queue cannot be read (`running`),
and when it would break or lose evidence (`has_dependent_tests`): a
`closed_learning_evolution_runs` row of it, an experiment of it referenced
by `challenger_research_experiments`, `learning_analysis_runs`,
`research_data_usage`, `historical_research_hypotheses` or
`historical_research_candidate_precommits` (all `on delete restrict`, most
append-only), or a `strategy_lab_proposals.build` that lists it (its
Research Hub profile). Only `draft`, `rejected`, `needs_feature` and
`archived` candidates are ever deleted.

**Research source** (`GET /v1/research/jobs` items carry `deletion` for
their `source_id`). Owner only (`not_owner`). `running` while a job is not
`completed`/`failed` or has a live lease, a rule review runs with a live
lease, a re-extraction is `queued`, or a document section analysis holds a
cost reservation (`reserved`). Every candidate of the source must be
deletable by the rules above, otherwise the strongest reason. The delete
locks the source's jobs, the source and its candidates (`for update
nowait`; a row a worker holds answers `running`), re-checks, deletes the
candidates' experiments and the candidates, then the `research_sources` row
(cascading jobs, segments, frames, section analyses, re-extractions,
feature gaps, capability gap events) and writes the audit row, all in one
transaction. The candidates' experiments are deleted with them (their FK
would only set `candidate_id` to NULL and leave undeletable `lineage:`
items in Strategy Lab). After the commit the files are removed
(`delete_stored_source` for `storage_key`, `delete_source_workdir` for
`uploads`, `downloads`, `audio`, `frames`, `tmp`); a refused or failed
delete keeps every file. Summary: filename, title, source type, status,
`storage_key`, counts of jobs, segments, frames, section analyses,
candidates and experiments.

**Research Hub test** (`GET /v1/research/queue` items). `pending`, `failed`
and `skipped_insufficient_data` as the existing "Ta bort"; `running` gives
`running`; `completed` and `rejected` only when no entry has it as
`parent_id` (next period or AI rerun: `has_dependent_tests`) and no
candidate it tested (`candidate_id`) or produced (`result.candidate_id`) is
protected. The delete locks those candidates in the audit transaction,
removes the entry with `Queue.update` (the rules checked again on the
locked queue; a candidate that appeared since the check refuses with
`running`) and commits the audit row (profile, family, symbols, step,
status, period, candidate id). No database row of the candidate is
deleted; `research_ai_proposals` and `strategy_lab_test_learnings` rows of
the entry stay as the record. The queue file is written just before the
commit: a failed commit at that moment is the only case of an entry gone
without its audit row. The existing `DELETE /v1/research/queue/{id}` is
unchanged (no audit row) but no longer called by the dashboard: the API's
CORS allows only GET and POST, so the browser blocked it ("Failed to
fetch").

A block of a Research Validation v2 batch (docs/architecture.md) is deleted
with its whole batch: `running` while any block runs, `has_dependent_tests`
while a later generation has the batch as `parent_batch_id`, otherwise
allowed when every block is pending/failed/skipped or no candidate of the
batch is protected. The candidates of every block are locked, every block
entry is removed, and one audit row is written for the entry the operator
deleted. "Ta bort" in the batch popup is shown only while no block has a
result and calls the same `POST …/delete` (first block) through the
delete popover. The batch card's delete control uses the latest
generation's first block.

**Strategy (Strategy Lab library)** (`GET /v1/research/strategies` items).
A library `id` is the candidate id; the delete removes that candidate and
all its `research_experiments` (cascading windows, Research Hub cards and
explanations; the candidate cascades checkpoints, feature gaps, diagnoses,
counterfactuals, entry backfills and rankings, capability gap events and,
since migration 113, its stored OKX FUTURES research validations,
`futures_research_validations`).
Rules: the shared candidate rules. A `lineage:<lineage>` item (experiments
without a candidate: baselines) is never deletable here
(`has_dependent_tests`). Strategy Lab AI-built candidates are therefore not
deletable while their proposal lists them.

**Strategy Lab AI proposals: not implemented.** Every proposal has rows in
`strategy_lab_proposal_events` (`on delete restrict`, and an append-only
trigger that refuses any delete), tested proposals have
`strategy_lab_test_learnings` rows (`on delete restrict`, append-only) and
duplicates point at it through `duplicate_of`. A proposal row can therefore
not be removed without a schema decision (for example a migration that
lets the operator deletion remove the events and learnings, or keeps them
with the proposal id set to NULL). `GET /v1/strategy-lab/proposals` items
carry no `deletion` field and `POST /v1/strategy-lab/proposals/{id}/delete`
does not exist yet.

Kept on every deletion: `ai_usage` (its `research_job_id` becomes NULL),
the capability ledgers without a foreign key
(`research_capability_operationalization_decisions`, `..._approval_requests`,
`..._approval_events`, `..._feature_generations`), Knowledge Bank items that
name a deleted experiment or source as `source_id`, and the agent advisor
ledgers that name a candidate id as text.

## Frontend contract

`app/dashboard/delete-control.tsx` exports `DeleteControl`:

```tsx
<DeleteControl
  deletion={item.deletion}          // { allowed, reason }
  what="källan"                     // short noun for the question
  onDelete={async () => { ...POST...; reload(); }}
/>
```

- A small trash icon button. Disabled (with the translated reason as
  tooltip) when `allowed` is false.
- Click opens a small popover next to the button: question in `text-xs`
  ("Ta bort {what}? Det går inte att ångra."), two `text-xs` buttons:
  **Avbryt** with green background, **Ta bort** with red background.
  Escape or a click outside closes it. While deleting, both buttons are
  disabled; an error is shown in the popover in `text-xs`.
- Clicks never bubble to a surrounding card/expandable.
- All texts in `app/i18n/dashboard/common.ts` under `delete` (sv and en).

Implementation notes (frontend):

- `deletion` undefined (an older API payload) renders nothing.
- The popover is portalled to `<body>` with `position: fixed`, so scrolling
  tiles and `overflow-hidden` cards never clip it; `popoverPosition` in
  `app/dashboard/delete-model.ts` keeps it inside the viewport (right-aligned
  with the button near the right edge, upwards when there is no room below).
  Focus moves to **Avbryt** on open and back to the button on Escape.
- `label` renders a text button instead of the trash icon (`className` then
  styles the whole button); deletions never use `window.confirm`.
- Inside another `<button>` (Expandable title, ingestion row) pass `nested`:
  the trigger is then a `span role="button"`, so the HTML stays valid.
- `deleteRequest(url, token, t.common.delete)` in `delete-model.ts` POSTs the
  endpoint; a `409` becomes an Error with the translated reason (or the
  backend `message` for an unknown code), any other failure a generic text.
  Node tests: `app/dashboard/delete-model.test.ts` (`npm test`).
- Placement: Research-inläsning rows use the job's `source_id` with the
  endpoint for sources; a Research Hub card deletes its chain's latest step
  (an earlier step answers `has_dependent_tests`), and the existing
  "Ta bort" in the card popup (pending, failed and skipped jobs) calls the
  same `POST /v1/research/queue/{id}/delete` with `deleteRequest` and asks
  through the same popover
  (`DeleteControl` with `label`, a text button instead of the trash icon); Strategy Lab library cards and AI proposal
  cards carry the control next to their status chip.

New card types use the same component and the same `deletion` field.

## Archiving Strategy Lab strategies (2026-10-24)

Archiving is the reversible alternative to deleting a strategy that does
not work (`backend/app/services/strategy_archive.py`). `POST
/v1/research/strategies/{candidate_id}/archive` sets
`strategy_candidates.status = 'archived'` (allowed since migration 033) and
records the previous status, who and when under
`validation_summary.archive`; `POST …/unarchive` ("Återställ") puts the
previous status back and moves the record to
`validation_summary.archive_history`. Nothing else changes: runs, batches,
learnings and Knowledge Bank items stay, so a failed idea is still evidence. An archived or deleted Strategy Lab strategy is also left out of the
Research Hub's *Strategi* picker (2026-10-26: `lab_profiles_from(...,
archived=...)`, the ids from `PostgresStrategyArchive.hidden_ids`: archived,
or no `strategy_candidates` row any more); "Återställ" brings an archived one
back. The proposal itself stays (`ready_for_test`; proposal deletion is not
implemented). If the state cannot be read the picker shows the strategy, as
before.

Refused (409 `{reason}`), re-checked under a row lock in the archiving
transaction: `already_archived`, `is_challenger` (a Challenger, promoted, or
with a `challengers` or `strategy_versions` row) and `test_running` (an
active Research Hub test or full candidate validation; the API fails closed
with 503 when the queue is unreadable). An archived candidate is not offered
a full validation (`archived` refusal).

`GET /v1/research/strategies` leaves archived strategies out unless
`archived=true` (then only archived ones), and the ideas list leaves them
out. Each library entry has `archive {archived, allowed, reason}`. Strategy
Lab shows **Arkivera** / **Återställ** per strategy, a third view
**Arkiverade**, and **Arkivera alla röda (n)**: after the operator confirms
it archives every strategy on the page with a red label — "Ej behörig"
(`not_eligible`) or a red Research Hub outcome (`failed`, `blocked`) on a
symbol (`archiveSuggested`); a refused one stays. Tests:
`backend/tests/test_strategy_archive.py` (PostgreSQL case in CI),
`archiveSuggested` in `strategy-lab-model.test.ts`.

### Archiving Research Hub test cards

A Research Hub card is a lineage of validation batches in the Test-Robot
queue (the original test and its generations), not a candidate, so it is
archived in the queue: `POST /v1/research/queue/lineages/{lineage_root}/archive`
(`research_hub_queue.archive_lineage`) stamps `archived_at` and
`archived_by` on every block entry of the lineage under the queue lock;
`…/unarchive` removes them. Refused (409 `{reason}`) while any of its blocks
waits or runs (`test_running`), and restoring a card that is not archived
(`not_archived`). Nothing else changes: results, AI analyses, learnings,
holdout exposure and the candidate stay, and a new "Starta test" of the
profile sees the archived test as before. Each batch view carries
`archived`. The hub hides archived cards (`visibleCards`), shows **Visa
arkiverade (n)** and, for failed cards (newest generation finished with
development evidence `failed` or `blocked`, `failedCard`), **Arkivera alla
underkända (n)** after a confirmation; the test popup has **Arkivera** /
**Återställ**. Archiving a card does not archive its Strategy Lab strategy,
or the reverse. Test: `test_a_research_hub_card_is_archived_and_restored_without_deleting`.

Older cards (before Research Validation v2: a chain of step jobs linked by
`parent_id`) are archived the same way as a whole chain:
`POST /v1/research/queue/{entry_id}/archive` with any job of the chain
(`research_hub_queue.archive_chain`) stamps every step; `…/unarchive`
restores them. Same refusals (`test_running` while a step waits or runs,
`not_archived`), each job in `GET /v1/research/queue` carries `archived`, the
hub filters the chains with the same **Visa arkiverade** toggle, counts them
in **Arkivera alla underkända** when the latest step was rejected or failed
(`failedChain`), and the step popup has **Arkivera** / **Återställ**. Test:
`test_an_older_research_hub_card_is_archived_as_a_whole_chain`.

**Validated strategies (2026-10-25)** are not archived but get their own
view: every job and batch in `GET /v1/research/queue` carries
`strategy_status` (the candidate's `strategy_candidates.status`, read with
its name). A card any of whose generations' strategy is `validated`,
`challenger` or `promoted` (`validatedCard`; an older chain by its latest
job, `validatedChain`), and that is not archived, leaves the active list and
shows under **Visa validerade (n)** with a "Validerad" or "Challenger" chip.
Nothing is changed in the queue or the database; an archived card stays
under **Visa arkiverade**. Without the database no status is known and
nothing is moved.
