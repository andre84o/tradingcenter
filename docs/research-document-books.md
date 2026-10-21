# Research Learning: whole PDF/EPUB books

Status: in development on branch `feat/research-document-books` (not merged,
not deployed). Migration `098_research_document_books.sql`.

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
  "image_skipped": {"too_small": 12, "duplicate": 3, "cap": 0},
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
equals the extracted text.

## Figures (`research_frames`, `frame_kind='document_image'`)

Images embedded in the PDF pages / EPUB items are stored under
`frames/<source_id>/doc-<n>.<ext>`, `timestamp_seconds = 0`, and
`metadata = {"segment_index": i, "locator": {...page or chapter...},
"image_sha256": "...", "width": w, "height": h}`. Tiny images (icons,
bullets; below `RESEARCH_DOCUMENT_IMAGE_MIN_PIXELS`), exact duplicates and
images above `RESEARCH_DOCUMENT_MAX_IMAGES` are skipped and counted in
`metadata.document.image_skipped` — never silently.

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

Fingerprint = sha256 of (section `text_sha256`, figure summary sha, model,
prompt version, `RULE_FEATURE_SCHEMA_VERSION`). A restart reruns only the
section that was in flight.

After the last section, a deterministic merge (no AI call) combines section
candidates into book candidates (same normalised rule set → one candidate
with all citations), caps them at `RESEARCH_DOCUMENT_MAX_CANDIDATES`, and
writes them through the existing `save_strategy_candidates` /
`complete_rule_extraction`. The critic review receives the cited sections only.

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

## Duplicates

On upload the SHA-256 of the original is compared with the owner's existing
sources (index `research_sources_owner_sha256_idx`). An identical file whose
source is not `failed` is not stored again: the endpoint returns the existing
source with `duplicate_of`. A failed one may be uploaded again.

## Retention

Document sources are stored with `retention_mode='keep_source'`. The cleanup
selection additionally never deletes the original or frames of any source
with unresolved research: an open `research_feature_gaps` row, a queued
`research_source_reextractions` row, a candidate in `needs_feature`, or an
unfinished document analysis. Removing a kept source remains an explicit
operator action.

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

## Not in this version

OCR of scanned pages, DRM removal, LIVE/PAPER effects of any kind.
