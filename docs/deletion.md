# Deleting items from the dashboard

Status: in development (contract). Migration `102_operator_deletions.sql`.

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
not allowed.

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
- Inside another `<button>` (Expandable title, ingestion row) pass `nested`:
  the trigger is then a `span role="button"`, so the HTML stays valid.
- `deleteRequest(url, token, t.common.delete)` in `delete-model.ts` POSTs the
  endpoint; a `409` becomes an Error with the translated reason (or the
  backend `message` for an unknown code), any other failure a generic text.
  Node tests: `app/dashboard/delete-model.test.ts` (`npm test`).
- Placement: Research-inläsning rows use the job's `source_id` with the
  endpoint for sources; a Research Hub card deletes its chain's latest step
  (an earlier step answers `has_dependent_tests`), and the existing
  "Ta bort" in the card popup (`DELETE /v1/research/queue/{id}` for pending
  and failed jobs) is unchanged; Strategy Lab library cards and AI proposal
  cards carry the control next to their status chip.

New card types use the same component and the same `deletion` field.
