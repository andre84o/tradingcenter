# Research Learning: whole PDF/EPUB books

Status: deployed 2026-10-21 on `b40f3f4` (main). Migration
`098_research_document_books.sql` applied through the Deploy VPS workflow
(`migrate`), the API switched with `deploy-api`, and
`tradingcenter-research`, `tradingcenter-research-review` and
`tradingcenter-research-runner` moved to the `b40f3f4` release by hand
(all `active`, `NRestarts=0`). Verified live 2026-10-22 on `b2e041b` (the
output-limit split fix): a real 8-section thesis PDF was analysed end to end
with DeepSeek (vision 1 call, rules 14 calls, 0.103 USD in total); one
section hit the 16 000-token output limit and was split into 3 parts instead
of failing the book; 10 candidates (6 cited source rules, 4 hypotheses).
Not yet verified: the Postgres integration tests (`TEST_DATABASE_URL`).

Goal: Research Learning reads a whole trading book (PDF or EPUB), including
its figures, section by section, and turns it into traceable strategy
candidates without silently dropping text, without guessing parameters and
without redoing finished work after an interruption. Nothing here activates
PAPER or LIVE, changes Risk Guard or grants execution authority: candidates
enter the existing candidate-validation path exactly like video candidates.

## Source model

| Input | `source_type` | Limit | Notes |
| --- | --- | --- | --- |
| Pasted strategy text | `text` | `RESEARCH_MAX_SOURCE_TEXT_CHARS` (12 000) | unchanged |
| PDF / EPUB file | `document` | `RESEARCH_MAX_DOCUMENT_UPLOAD_BYTES` (20 MB) | no character cap on the book; sections are analysed one by one |

A document source is **one** `research_sources` row
(`source_type='document'`, `job_type='multimodal_learning'`,
`retention_mode='keep_source'`, `storage_key` = the stored original under
`uploads/<source_id>/source.pdf|.epub`, `content_sha256` = SHA-256 of the
original bytes, `mime_type` = `application/pdf` or `application/epub+zip`).

`research_sources.metadata.document`:

```json
{
  "format": "pdf | epub",
  "title": "...", "author": "...",
  "page_count": 312,            // pdf only
  "chapter_count": 24,          // epub spine documents, or pdf outline chapters
  "section_count": 57,
  "image_count": 41,            // extracted figures stored as document_image frames
  "image_skipped": {"too_small": 12, "duplicate": 3, "cap": 0,
                    "unsupported_format": 2, "unknown_size": 0,
                    "too_large": 0, "missing": 0, "budget": 0},
  "text_chars": 612345,
  "parser": {"name": "pypdf", "version": "6.x"} | {"name": "epub-stdlib", "version": "1"},
  "split_version": "doc-split-v1"
}
```

User notes sent with the upload stay in `metadata.input.manual_text` and are
always presented to the AI as `USER NOTES (operator-supplied, not book text)`;
they can never be cited as book evidence.

## Sections (`research_segments`)

One row per section part, `segment_index` 0..n-1 in reading order,
`start_seconds = end_seconds = 0`, `transcript` = the section text (full, never
truncated), and:

```json
"metadata": {
  "source_kind": "document",
  "format": "pdf | epub",
  "locator": {
    "pdf": {"page_start": 41, "page_end": 47},
    "epub": {"chapter_index": 3, "chapter_title": "...", "href": "OEBPS/ch03.xhtml"},
    "heading_path": ["Part II", "Chapter 7 Breakouts", "Volume confirmation"],
    "part": 1, "parts": 2
  },
  "char_start": 120400, "char_end": 151020,
  "text_sha256": "...",
  "split_version": "doc-split-v1"
}
```

Splitting (`doc-split-v1`): chapters first (EPUB spine documents; PDF outline
entries when present, otherwise page runs), then headings inside a chapter,
then paragraph boundaries so that no section exceeds
`RESEARCH_DOCUMENT_SECTION_MAX_CHARS` (default 24 000, well under the 60 000
evidence limit so section text plus its figures and notes fit). A split never
cuts inside a paragraph unless a single paragraph is longer than the cap;
then it cuts at a sentence boundary and records `part`/`parts`. Every
character of extracted text belongs to exactly one section
(`char_start`/`char_end` are contiguous); a test asserts the concatenation
equals the extracted text, and the parser itself fails closed if it does not.

Implementation details (`parse_document` in
`backend/app/services/research_ingestion.py`):

* The extracted text is the chapter texts (PDF: page texts) joined by one
  blank line; the separator belongs to the preceding section, so a section's
  text may end with `\n\n`.
* Pages and `chapter_index` are 1-based. `chapter_count` is the number of
  EPUB spine documents with text, or of PDF outline chapters; it is `null`
  for a PDF without an outline (one page run). A single top-level outline
  entry with two or more children is the book title; its children are the
  chapters. Text before the first outline chapter is a front-matter section
  with an empty `heading_path`.
* Cut preference inside a chapter longer than the cap: headings (EPUB
  `h1`-`h3`; PDF outline sub-entries located on their page; without an
  outline, conservatively detected `Chapter/Part/Section/Appendix N ...` and
  `N.N Title` lines), PDF page starts, blank-line paragraphs, line breaks,
  sentence ends, hard cut at whitespace. Adjacent pieces are packed up to the
  cap. A PDF text layer has no paragraph marks, so for PDFs a line break is the
  paragraph boundary.
* `part`/`parts` give the section's position within its chapter (1/1 when
  the chapter is one section).
* `heading_path` is the heading stack in effect at the section start.

## Figures (`research_frames`, `frame_kind='document_image'`)

Images embedded in the PDF pages / EPUB items are stored under
`frames/<source_id>/doc-<n>.<ext>`, `timestamp_seconds = 0`, and
`metadata = {"segment_index": i, "locator": {...page or chapter...},
"image_sha256": "...", "width": w, "height": h}`. Tiny images (icons,
bullets; below `RESEARCH_DOCUMENT_IMAGE_MIN_PIXELS`), exact duplicates and
images above `RESEARCH_DOCUMENT_MAX_IMAGES` are skipped and counted in
`metadata.document.image_skipped` — never silently. Only figures Research
Vision accepts are stored: JPEG, PNG, GIF or WebP detected from the bytes,
pixel size readable from the header, each side at most 8192 px, at most
32 MiB. Further counters: `unsupported_format` (cannot be stored without an
image library: JPEG 2000, CCITT, JBIG2, raw CMYK, image masks, non-default
`/Decode`, SVG, BMP, ...), `unknown_size` (header unreadable), `too_large`
(a side over 8192 px, over 32 MiB, or raw pixels over 64 MiB before PNG
encoding), `missing` (EPUB target absent, external or a data URI) and
`budget` (EPUB images that no longer fit the uncompressed budget; all
chapter text is read before any image, so the budget never drops text). Frame metadata also carries `source_kind: "document"` and `mime_type`.
PDF figures are stored as their JPEG bytes or re-encoded as PNG (standard
library); a PDF figure belongs to the section containing the start of its
page, an EPUB figure to the section containing its place in the chapter (a
text-less spine document such as a cover attaches to the next text).

The existing vision stage analyses them (selection keeps `document_image`
like `source_image`). Visual summaries are attached to the frame's
`metadata.segment_index` (not by timestamp) and stored in that section's
`research_segments.visual_summary` / `metadata.vision_frame_ids`.

## Vision provider

`RESEARCH_VISION_PROVIDER` = `deepseek` (default, `deepseek-flash` through the
OpenAI-compatible chat completions API with `image_url` data URLs) or
`gemini`. There is no automatic fallback: a DeepSeek failure follows the
normal retry path and never triggers a Gemini call. The `vision` role keeps
the same response schema (`VISION_RESPONSE_SCHEMA`); with DeepSeek the schema
is given in the prompt and validated strictly by `parse_vision_response`.
Images are priced at up to 1 024 tokens each (DeepSeek vision guide) in the
pre-call cost bound.

## Section-by-section rule extraction

Job stages for a document: `analyze_visuals` (when figures exist) →
`extract_rules` → `backtest_candidates` → unchanged validation.

`extract_rules` for a document processes sections in order. For each section
without a `completed` row in `research_document_section_analyses`
(`analysis_kind='rules'`, current fingerprint):

1. Reserve the conservative maximum cost of the call (`max_cost_usd`) under
   advisory lock `research_document_ai_budget`, inside both
   `RESEARCH_DOCUMENT_DAILY_COST_LIMIT_USD` (all document sources, UTC day:
   `ai_usage` rows with purpose `research_document_%` plus open reservations
   and unsettled amounts) and `RESEARCH_DOCUMENT_MAX_SOURCE_COST_USD` (this
   source, all days). The global AI budget guard still applies on the call.
2. If the reservation does not fit: stop, keep finished sections, set the job
   back to `ready_for_analysis` with `available_at` = next UTC day (daily cap)
   or leave it `failed` with a clear error (per-source cap), and record
   `progress_detail.document = {status: "paused_budget" | "source_cost_cap", sections_done, sections_total}`.
   The source is never reported as fully analysed.
3. Call `research_rules` (DeepSeek) with one section's evidence: the section
   text with its locator, the section's figure summaries (marked as visual
   evidence) and the user notes (marked as operator-supplied).
4. Persist the section result and real cost (`ai_usage` purpose
   `research_document_rules`) and release the reservation; an unknown outcome
   keeps the reservation as unsettled (counted as spent, never twice).
5. An answer cut at the output-token limit is recorded, then the section is
   split in two at a paragraph boundary and each half analysed separately
   (at most two levels, four parts). If the smallest part still hits the
   limit the section is `skipped` (terminal, never re-sent) and the book is
   reported incomplete (`document_sections.analysis_complete = false`,
   `sections_skipped`), not failed.

Fingerprint = sha256 of (section `text_sha256`, figure summary sha, model,
prompt version, `RULE_FEATURE_SCHEMA_VERSION`). A restart reruns only the
section that was in flight. The prompt version is `doc-rules-v2` since
2026-10-22 (the direction rule below); sections analysed under `doc-rules-v1`
are re-analysed only when that book is processed again, never automatically.
`RULE_FEATURE_SCHEMA_VERSION` was not changed, so no source is re-extracted.

After the last section, a deterministic merge (no AI call) combines section
candidates into book candidates (same normalised rule set → one candidate
with all citations), caps them at `RESEARCH_DOCUMENT_MAX_CANDIDATES`, and
writes them through the existing `save_strategy_candidates` /
`complete_rule_extraction`. The direction is part of the merge identity: a
long and a short candidate (or an ambiguous one) never merge, even with
identical rules. The critic review receives the cited sections only.

### Direction (long, short, parked)

Status: deployed 2026-10-22 on `b0e8308`: `tradingcenter-research`,
`-research-review` and `-research-runner` moved to that release (all
`active`, `NRestarts=0`, no errors in the journal), then migration
`099_research_short_side_parking.sql` applied through the Deploy VPS
workflow. Verified with SQL afterwards: 32 candidates moved from
`rejected / long_only_spot_adapter` to `needs_feature /
short_side_execution`; 2 stay rejected because they also have
`no_required_timeframes`. Not yet verified: a new extraction producing a
long/short pair.

The research backtest adapter and the PAPER ledger are long-only spot. A
candidate has one set of entry/exit rules, so a two-sided rule cannot be
split into a long half afterwards without AI. Therefore:

* The extraction prompt (video/text `extraction_prompt` and document rule 6)
  asks for exactly one side per candidate. A two-sided strategy (for
  example Turtle: buy the 20-day breakout, sell short the 20-day breakdown)
  comes back as two candidates, one `long` and one `short`, each with its own
  rules and citations and the same `pair_id`. The model's `pair_id` is
  normalised to a slug and stored as a deterministic per-source id
  `pair-<16 hex>` in `hypothesis.pair_id` and `evidence.direction` (never in
  the executable `rule_spec`).
* A candidate whose direction is `both`, missing or unknown is kept, not
  guessed into a side and never silently defaulted to `both`: `both` stays
  `both`, anything else becomes `unspecified`, and it is marked
  `direction_ambiguous` (`hypothesis.direction_ambiguous`,
  `evidence.direction`).
* `long` candidates are `draft` and go to candidate validation unchanged.
* `short` and ambiguous candidates are **parked at creation**
  (`candidate_record` / `document_candidate_record` via
  `park_non_long_record`): `status = 'needs_feature'` with

  ```json
  {"final_status": "needs_feature", "stage": "direction_parked",
   "feature_gap": {"feature": "short_side_execution",
                   "reason": "short_side_execution_not_supported | direction_ambiguous",
                   "field": "direction", "observed_value": "short",
                   "allowed_values": ["long"], "direction_ambiguous": false,
                   "next_action": "await_short_side_execution_support | resolve_direction_from_source_evidence",
                   "resume_policy": "revalidate_after_short_execution_and_short_backtest_adapter",
                   "required_features": [], "concept_evidence": [], "resolutions": []},
   "challenger_eligibility": {"eligible": false, "paper_promotion_allowed": false}}
  ```

  `claim_candidate_validation_job` moves only `draft` candidates to
  `queued_backtest`, so a parked candidate is never validated. As a safety
  net, `validate_strategy_candidate` parks a non-long candidate that still
  reaches it the same way instead of rejecting it (a candidate with another
  hard blocker, such as contradictory rules, is still rejected and lists
  `long_only_spot_adapter` last).
* Parked candidates are skipped by the Feature Builder queue, the legacy
  schema re-extraction queue and the source-wide re-extraction reset and
  exhaustion rejection, so they cost no AI call and keep their state. They do
  not pin a non-`keep_source` original for retention (their rules are in the
  database).
* Each parked candidate gets one `research_feature_gaps` row:
  `normalized_feature_key = 'short_side_execution'`, `status = 'blocked'`,
  `gap_domain = 'external_gap'`, `gap_code = 'SHORT_SIDE_EXECUTION_MISSING'`,
  `resolver_version = 'short-side-park-v1'`. The Capability Center shows it
  as a known missing capability, not a defect (see
  `docs/capability-center.md`, "Short-side gap").
* Re-testing is a later, explicit step and is not implemented: once short
  execution **and** a short-capable backtest adapter exist, a separate change
  moves parked candidates back to `draft` and requeues their source's
  validation job. They are found with
  `validation_summary #>> '{feature_gap,feature}' = 'short_side_execution'`. Nothing in this
  change enables short trading, touches PAPER/LIVE, Risk Guard, orders or
  activation.

Migration `099_research_short_side_parking.sql` moves existing candidates
that were `rejected` with `rejection_reason = 'long_only_spot_adapter'` and
no other hard blocker (`adapter_blockers` exactly
`["long_only_spot_adapter"]`) to the same parked state, keeps the old reason
as `validation_summary.previous_rejection_reason`, and adds the gap rows.
Idempotent. Apply it with `--apply-explicit 099_research_short_side_parking.sql
--acknowledge-legacy-ledger` (or Deploy VPS `migrate`) before or together
with the research worker release; older workers keep rejecting new short
candidates until they run this release.

### Citations, parameters and hypotheses

Each extracted rule must carry citations
`[{segment_index, quote, figure_frame_id?}]`. Deterministic checks after
parsing:

* A `quote` must occur in the cited section text (whitespace-normalised,
  case-sensitive) — or, for `figure_frame_id`, in that figure's stored vision
  summary/visible text. Otherwise the citation is dropped.
* `evidence_type` per rule: `source_text` (book text quote), `visual`
  (figure only), `user_note`, or `ai_inference`.
* Every numeric trading parameter (candle counts, indicator periods,
  thresholds, stop/target distances) must appear in a kept citation of that
  rule. A number that does not is removed and listed in
  `parameters_missing`; the AI is instructed to leave unknown parameters
  null, never to guess.
* A candidate with no kept `source_text`/`visual` citation is stored as a
  research idea: `evidence.kind = "hypothesis"`, status `draft`, never
  eligible for the rule adapter and never presented as a source rule.

`strategy_candidates.evidence` for a document candidate adds:

```json
{
  "kind": "source_rule | hypothesis",
  "document": {"source_id": "...", "content_sha256": "...", "format": "pdf"},
  "citations": [{"segment_index": 12, "locator": {...}, "quote": "...", "evidence_type": "source_text"}],
  "parameters_stated": {"rsi_period": 14},
  "parameters_missing": ["breakout lookback candles"],
  "user_notes_used": false
}
```

### Use in Strategy Lab

The stored candidates of a book (and of videos, images and text) are read
by Strategy Lab discovery as S items (`strategy_lab_knowledge.py`, migration
100), only for the owners in `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS`. Nothing is
re-read or re-analysed: the item is built from `strategy_candidates.evidence`
(citations with locator and quote, evidence type, missing parameters,
critic review). A `book_quote` is only a verified book-text citation; figure
summaries are `figure_analysis`, user notes `user_note`, and a candidate
without a verified book or figure citation is an `unsourced_hypothesis`. A
book rule is labelled `untested_source_claim` until a test on
discovery-period data exists. See `docs/strategy-lab-ai-discovery.md`,
"Knowledge retrieval".

## Duplicates

On upload the SHA-256 of the original is compared with the owner's existing
sources (index `research_sources_owner_sha256_idx`). An identical file whose
source is not `failed` is not stored again: the endpoint returns the existing
source with `duplicate_of`. A failed one may be uploaded again.
The response is `{source, job, duplicate_of}`; the check runs before the book
is parsed and again under an advisory lock in `create_document_source`, so two
concurrent uploads of one file create one source. `GET /v1/research/jobs` and
`GET /v1/research/jobs/{id}` return `content_sha256` and, for documents,
`document` (= `metadata.document`).

## Retention

Document sources are stored with `retention_mode='keep_source'`. The cleanup
selection additionally never deletes the original or frames of any source
with unresolved research: an open `research_feature_gaps` row, a queued
`research_source_reextractions` row, a candidate in `needs_feature`, or an
unfinished document analysis. A candidate parked for short-side execution
and its `short_side_execution` gap row do not count (its rules live in the
database). Removing a kept source remains an explicit
operator action: the delete button on the source in Research-inläsning
(`POST /v1/research/sources/{source_id}/delete`, docs/deletion.md) removes
the source's rows, its deletable candidates with their experiments and its
files, but only when nothing of it runs and no strategy from it is in
validation, validated, a Challenger or a Champion.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `RESEARCH_MAX_DOCUMENT_UPLOAD_BYTES` | 20971520 | upload size; EPUB uncompressed budget |
| `RESEARCH_DOCUMENT_SECTION_MAX_CHARS` | 24000 | max characters per section |
| `RESEARCH_DOCUMENT_MAX_IMAGES` | 200 | figures stored per document |
| `RESEARCH_DOCUMENT_IMAGE_MIN_PIXELS` | 40000 | smaller images are skipped as decoration |
| `RESEARCH_DOCUMENT_DAILY_COST_LIMIT_USD` | 1.00 | all document AI calls per UTC day |
| `RESEARCH_DOCUMENT_MAX_SOURCE_COST_USD` | 3.00 | lifetime AI cost per document source |
| `RESEARCH_DOCUMENT_MAX_CANDIDATES` | 24 | merged candidates per book |
| `RESEARCH_VISION_PROVIDER` | `deepseek` | `deepseek` or `gemini`; no automatic fallback |

### Upload size: API and nginx

The API's `RESEARCH_MAX_DOCUMENT_UPLOAD_BYTES` is only reached when the
reverse proxy lets the request through. nginx's default
`client_max_body_size` is 1 MB; a larger upload is answered with 413 by
nginx itself, without CORS headers, so the browser reports
"Failed to fetch" / a CORS error and the API log shows only the `OPTIONS`
preflight. The nginx limit must therefore be at least the API limit.

On the VPS (2026-10-22): a 37 MB EPUB failed this way
(`/var/log/nginx/error.log`: "client intended to send too large body:
37410030 bytes"). Fixed by hand:

- `/etc/nginx/sites-available/tradingcenter-api` (linked from
  `sites-enabled`): `client_max_body_size 64m;` in both
  `server_name api.tradingcenter.intenzze.com` blocks; backup
  `tradingcenter-api.bak-<timestamp>`; `nginx -t` ok, reloaded.
- `/etc/tradingcenter/.env`: `RESEARCH_MAX_DOCUMENT_UPLOAD_BYTES=67108864`
  (64 MiB, also the EPUB uncompressed budget), then
  `systemctl restart tradingcenter-api.service` (`/health` ok).

The nginx config is not in this repository; keep both values in step when
either changes. Video uploads have their own API limit
(`RESEARCH_MAX_UPLOAD_BYTES`, 8 GiB) but go through the same 64 MB nginx
limit.

## Not in this version

OCR of scanned pages, DRM removal, LIVE/PAPER effects of any kind.
