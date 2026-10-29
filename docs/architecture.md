# TradingCenter architecture and roadmap

## Design principle

Target architecture: AI analyzes evidence; deterministic Python decides what action is requested, what is mathematically true, what is permitted and what reaches execution. Python-chief is now the default with `PYTHON_CHIEF_TRADER_ENABLED=true`; the legacy OpenAI-chief path remains only for compatibility.

TradingCenter is intentionally split into three concerns:

1. **Research and intelligence** produce structured opinions, macro context and risk warnings. AI output cannot create an executable trade.
2. **Deterministic trading code** combines configured evidence into BUY/SELL/HOLD, calculates position sizing/accounting and applies risk limits.
3. **Execution** is isolated behind an exchange adapter and can never bypass the deterministic Risk Guard.

The runtime boundary is implemented as `ExecutionVenue` in `app/services/execution.py`. PAPER is the only registered execution venue and reuses the existing deterministic PAPER fill/accounting path. It supports SPOT only; futures PAPER orders (phase C, merged in PR #424 and deployed without a caller, `docs/okx-futures-long-short.md`) use a separate PAPER-only engine (`app/services/futures_paper_engine.py`) with its own futures Risk Guard, and no LIVE path. While futures margin is reserved, `PaperExecutionVenue` refuses a SPOT BUY that would spend it. Every SPOT PAPER fill also requires a mandatory venue execution context (P1 of `docs/multi-venue-masterplan.md`, `app/services/execution_context.py`, contract in `docs/multi-venue-inventory.md`, "ExecutionContext"): `execute_approved` takes a required `execution_context` built from the same market reference the decision and Risk Guard used (colony `_latest_market_reference`, realtime execution's ticker), and `assert_execution_matches_context` checks the venue (the venue's own `market_data_provider`), market type, symbol, the venue and market type of the price source, the SPOT symbol table of that venue, the FX record for a USDC price in the USD ledger, and that the order price is the context's own ask (BUY) or bid (SELL/CLOSE), falling back to `last` only when that side is absent from the same observation. A missing or mismatching context returns "not executed" and logs `[execution] NO_EXECUTION venue_integrity code=<code>`; there is no default and no fallback to another exchange. The context snapshot is stored in the decision's existing `agent_decisions.market_snapshot` under `execution_context` (not part of `decision_context_fingerprint`). Since P2 (migration 109) the decision and its risk evaluation also carry `venue`, `market_type`, `instrument_id` and `execution_protocol_version` columns read from that context (all NULL when it is missing, never inferred), the order points at its approving `risk_evaluation_id`, and every FX quote behind a USD-valued OKX price is stored in `fx_observations` and referenced as `fx_observation_id`. Colony and realtime execution refuse to start while an open SPOT position cannot be priced by the active venue, in both directions (`assert_spot_venue_preflight`). A future private exchange adapter must implement this boundary rather than adding venue-specific branching to Colony or Risk Guard. Unimplemented providers fail closed; LIVE remains unavailable.

## Runtime architecture

~~~text
                    Public market/news sources
                              |
                              v
                    Deterministic Python
               ingestion / Quant / event risk
                              |
                              v
                        AI ANALYSTS
             DeepSeek Quant every 15 minutes
             Claude Sonnet 5 Macro cached for 3 hours
             Claude Sonnet 5 Critic only on disagreement
             OpenAI synthesis only on conflict/risk
             OpenAI decision weight = 0
             role kill switches -> local neutral/deterministic fallback
                              |
                              v
                   Python Decision Engine
             agent genome + deterministic score
                              |
                     BUY / SELL / HOLD
                              |
                              v
                    Python Risk Guard
          event risk + critic veto/risk sizing
                              |
                    +---------+---------+
                    |                   |
                    v                   v
                PAPER fill         LIVE adapter
                simulator          (future Kraken)
~~~

## Application layers

### Next.js / Vercel

The web application is the authenticated control and observability layer.

Responsibilities:

- Supabase Auth session handling;
- live colony dashboard;
- agent state, genealogy and lifecycle visibility;
- PnL and AI-cost reporting;
- quant/intelligence visibility;
- persisted backtest results.

The browser never receives Supabase service credentials or exchange secrets.

### Python / VPS

The VPS is the trusted trading runtime.

Responsibilities:

- Kraken market-data ingestion;
- deterministic Quant Engine;
- shared AI Intelligence worker;
- autonomous PAPER colony;
- deterministic Risk Guard;
- paper execution;
- lifecycle/reproduction;
- backtest engine;
- future live exchange adapter and reconciliation.

### Data persistence and Supabase Auth

Supabase Auth remains the identity/session layer. TradingCenter application data uses a selectable persistence backend: Supabase REST is the rollout-safe default, while a dedicated PostgreSQL 17 database on the VPS is supported for local storage. The two concerns are deliberately separated so moving application data does not simultaneously replace authentication.

Important tables include:

~~~text
agents
paper_accounts
paper_positions
trades
agent_decisions
agent_ledger
market_snapshots
market_candles
market_order_book_snapshots
historical_candles
historical_market_structure
quant_snapshots
intelligence_runs
intelligence_outputs
ai_usage
backtest_runs
~~~

RLS is enabled on trading tables. Trusted backend services use server-side credentials.

## Economic Surprise v1

Market Events may optionally add a consensus economic-calendar source. Released US macro events persist the provider's `actual`, consensus `forecast`, `previous`, importance and point-in-time event timestamp. Deterministic Python computes a bounded relative surprise magnitude from actual versus consensus and passes that value through the existing Market Events → Market Intelligence Snapshot → Shared Intelligence path.

The signed economic surprise is retained for audit, but v1 deliberately sets market impact to neutral rather than assuming that a numerically positive macro surprise is automatically bullish or bearish for BTC/ETH. The source is opt-in with `TRADING_ECONOMICS_CALENDAR_ENABLED=false` by default and requires `TRADING_ECONOMICS_API_KEY`. No new Intelligence worker or execution gate is introduced.

## Multi-factor trend research profiles (no execution authority)

The existing closed-candle Quant and research-rule adapter provide
RSI(7/9/10/12), EMA20, +DI/-DI(14), and nearest confirmed resistance
distance in ATR units, beyond the existing RSI(14), EMA50, ADX(14)
and relative volume features. Three fixed Research Hub profiles A/B/C
are registered with the Test-Robot for BTC/USD and ETH/USD LONG-only
research on 1h, with optional 4h EMA200 context. All three share
identical 2.5 ATR initial stops and 3 ATR trails for filter comparison,
with no custom AI scoring or automatic activation. The 4h A v2 clone
and seven isolated BTC/USD-only 4h v3 follow-ups use the same runner
and Research Hub profile registry. New `development_only` profiles
refuse the previously observed 2025–2026 holdout at both queue
construction and entry validation; no new PAPER/LIVE rights. The same
applies to `multi_factor_trend_v1.1_4h` (profile
`multi-factor-trend-v1-1-4h`, spec v4, BTC/USD and ETH/USD), which also
uses the research-only Quant `choppiness_14`, and to
`multi_factor_trend_v1.2_4h` (profile `multi-factor-trend-v1-2-4h`,
spec v5, BTC/USD and ETH/USD), a loosening of v1.1 that drops the
rising-ADX, Choppiness and three-bar EMA50 gates and the
two-closes-below-EMA20 exit. See
[`multi-factor-trend-research.md`](multi-factor-trend-research.md).

## Market data

The initial market-data provider is Kraken Spot.

Current research and PAPER symbols:

~~~text
BTC/USD
ETH/USD
~~~

Live workers maintain:

- ticker and 24-hour statistics;
- 1m / 5m / 15m / 60m trading OHLC state;
- 4h / 1d OHLC state for macro market structure;
- order-book snapshots;
- spread and depth;
- deterministic order-book imbalance.

The Quant Engine calculates:

- **Research-only ADX(14)** using Wilder-smoothed +DM/-DM/TR followed
  by Wilder-smoothed DX. Requires 28 completed candles; returns `None`
  before warm-up. It is a Quant snapshot feature `adx_14`, not a new
  weighting or veto in PAPER decisions.
- **Research-only EMA50 distance (%)**, `(close - EMA50) / EMA50 * 100`,
  across all native frames including 240m. Returns `None` until 50
  candles; its snapshot key is `ema_50_distance_pct`.
- RSI 14;
- MACD 12/26/9;
- EMA 200 plus distance-to-EMA and explicit warm-up state;
- Bollinger Bands 20/2, bandwidth and closed-candle breakout flags;
- 20-candle relative volume ratio;
- ATR 14;
- rolling VWAP;
- momentum;
- volatility;
- support/resistance;
- order-book imbalance;
- a normalized score from -1 to 1.

Research history enhancement (2026-10-20, code review only; no VPS
release verification): the engine allows current `{"feature":"adx_14"}`
numeric nodes and `lag.feature` / `slope.feature`, making strict
previous-close comparisons expressible (ADX now > ADX lag1 and EMA50
now > EMA50 lag1 > EMA50 lag2) without relying on a positive linear
regression slope as a substitute for monotonic increases. It also
allows `lag.feature` and
`slope.feature` using the same bounded, point-in-time Quant-derived
history as `rolling.feature`. `ema_50` is an exposed numeric
Quant snapshot feature, with a 50-candle warm-up on 1/5/15/60/240/1440m;
`slope(ema_50,3)` therefore measures an actual EMA50 slope, not
`ema_50_distance_pct`. Missing values and partial history are `None`.

For a **new BBW 20-bar minimum at least once within 6 closed candles**,
the new `recent_low` history node compares each of six values with its
own **20 prior** BBW values, not the final value with a global
25-bar minimum. With BBW(20) warm-up the required closed-candle
history is 45 bars. Strict `lt` excludes ties; `lte` allows ties.
This must not be mistaken for a nested minimum that is algebraically
equivalent to a single 25-bar min.

The history provenance verifier additionally permits a clearly tagged,
unvalidated `system_hypothesis` with a nonempty hypothesis ID,
substantive rationale, `research_only=true`, no claimed source
segment indexes and `execution_authority=false`.
No source citation is fabricated. PAPER activation rejects any such
adapter. Existing research candidate persistence/manual validation still
apply: this change does **not** create a `system_hypothesis` SQL
`origin_type`, migrate prior candidates or grant them an automatic
runner queue. Independent validation/evidence gates remain in force.

The research genome's existing `research_entry_risk` now has a second,
strictly research-only `structure-20-atr-research-v1` policy.
It reuses `build_research_entry_risk_plan` / `EntryRiskPlan`,
with the Quant `resistance_20` (`high_20`) or `support_20`
(`low_20`) and `atr_14`. Stop =
`reference - buffer_atr_multiple * ATR`; require a positive stop below
long entry and `min_distance_atr <= (entry-stop)/ATR <= max_distance_atr`.
Optional `cap_distance_atr` (added for `multi_factor_trend_v1.1_4h`,
2026-10-24; `min_distance_atr <= cap <= max_distance_atr`): a stop farther
than `cap x ATR` is raised to `entry - cap x ATR` before the range check
instead of being rejected, and the plan records `structure_stop_capped`.
Specs without the key validate, fingerprint and replay exactly as before.
No missing/invalid references are repaired. The suggested high20
minus half ATR cannot meet a minimum 1 ATR stop distance for a long
entry at or below high20, hence fails closed. Low20 may be tested
separately if the strategy definition allows it. A third reference,
`prior_high_20` (added for `breakout-trend-v2`, 2026-10-20), is the highest
high of the 20 closed candles *before* the latest closed candle (`prior_high_10`,
added the same day for breakout-trend-v2 spec v2, uses the 10 before it), read from
the replay's feature history (`gate_context["feature_history"]`, which ends
on the snapshot's source candle); this is the level a breakout candle broke,
so a breakout entry can meet the ATR distance bounds. Missing, short or
misaligned history fails closed with `missing_structure_atr_reference`. Both PAPER
activation compatibility and PAPER entry-risk planning explicitly
reject this policy; existing `atr-entry-risk-v1` and all active
PAPER/LIVE code settings remain unchanged. Evidence outcomes still
require an independent forward validation before any activation.

The research backtest result also records up to 10 rejected entry-risk plans
in `entry_risk_plan_rejections_detail` with timestamp, actual plan
`rejection_reason`, entry price, ATR, and available prior-high/reference and
stop-distance-in-ATR diagnostics; `entry_risk_plan_rejections_omitted_count`
counts additional rejections. This is observational and does not change the
risk-policy result. Both preflight (`payload.result`) and walk-forward
(`payload.result.strategy`) retain these fields in
`research_validation_checkpoints`; the compact validation summary need not.

The existing research Feature Engine v2 extends `rolling.min/max/mean` with a
`feature` input beside the existing raw `field` input. Numeric values
already included in strictly closed-candle feature history can be
aggregated for any supported feature; for `bollinger_bandwidth_pct`,
`adx_14` and `ema_50_distance_pct`, the same Quant implementation
reconstructs point-in-time values from OHLC and warm-up history.
For example `{"rolling":{"op":"min","feature":"bollinger_bandwidth_pct","lookback":30,"offset":0}}`
takes the minimum over the **30 most recent closed candles** and requires
49 consecutive candles (20-band warm-up + 29 additional); `offset:1`
excludes the current closed candle and requires 50. The original
`field` form and default `offset:1` remain unchanged. Unsupported or
nonnumeric/unavailable features, partial windows, missing warm-up and
mixed feature-value provenance return `None` (fail closed). All history
parameters still require source evidence; no arbitrary code or future
candles are consulted. This is a research feature, not an activation,
PAPER weighting or trading-risk change.

EMA200, Bollinger and relative-volume fields are deterministic research/context
features in v1. They are persisted and available to Research Learning, but they
are deliberately not added to the existing normalized Quant score or seed-agent
PAPER decision weights without historical validation. EMA200 also exposes an
explicit warm-up flag; research that depends on EMA200 must use at least 200
closed candles and fail closed when that flag is false.

Each genome applies its own trading weights to 1m/5m/15m/60m. The 4h/1d snapshots are kept outside those direct weights and provide broader support/resistance and breakout/breakdown context to shared Intelligence.

## Deterministic market structure

The Quant layer now derives reproducible support/resistance zones from closed OHLCV candles before AI analysis.

For each configured timeframe the engine:

- confirms local pivot highs/lows without using future candles beyond the current snapshot;
- clusters nearby pivots with an ATR-aware price tolerance;
- scores zone strength from repeated touches, post-touch reaction in ATR units, relative volume, recency and role reversal;
- exposes strong/moderate/weak labels plus nearest-level distance;
- stores structured support/resistance zones in `quant_snapshots`.

The legacy 20-candle extrema remain available, but they are no longer the only market-structure representation. Live analysis now calculates the same deterministic zone model on 4h and 1d candles, giving roughly 20 days and 120 days of structural context with the default 120-candle history. Those macro snapshots are advisory context and are not direct genome timeframe weights; structure-aware trading rules still require historical and out-of-sample validation.

Historical structure is also persisted separately in `public.historical_market_structure`. The cache stores absolute zone prices/widths, strength, touches, reaction/volume metadata and the structure algorithm version, but not `distance_pct`. Distances and support/resistance side must be rebased against the actual decision price when consumed. This keeps historical structure reusable and prevents stale timeframe-close distances from being treated as entry-price distances.


## Research Results persistence

Research experiment history is persisted in PostgreSQL as an observability-only subsystem:

- `public.research_experiments` stores run identity, immutable configuration snapshots, lifecycle status and aggregate summaries.
- `public.research_experiment_windows` stores one row per test window, benchmark deltas, retrospective regime metadata, historical-structure cache statistics and the full audit result.
- `(experiment_id, window_index)` is unique, so checkpoint resume can safely upsert already-known windows instead of duplicating them.
- `run_walk_forward_benchmark.py` keeps its JSON output/checkpoint behavior and makes zero AI provider calls. PostgreSQL persistence is best-effort and is not part of the strategy calculation path.
- Walk-forward execution itself lives in `app/services/walk_forward_runner.py`; the CLI and the post-trade experiment orchestrator call the same execution core. Post-trade runs use a frozen genome, frozen execution protocol, strict persistence and a dedicated PostgreSQL session-level advisory lease. Existing `running` rows found without an active owner are logged as recovery states and are never restarted automatically.
- `scripts/run_post_trade_experiment.py` is a manual research-only entrypoint. It materializes deterministic experiment variants from a `post_trade` candidate and stops after `completed` / `failed` / `interrupted`; it does not start Historical Validation, Evidence Policy, Strategy Version creation, Challenger creation, PAPER Shadow or PAPER/LIVE mutation.
- Protected `GET /v1/research/experiments*` endpoints expose stable read-only schemas to the Next.js Research dashboard. Strategy Lab reads `GET /v1/research/strategies` (one entry per strategy with all its runs, server-paginated; see "Strategy Lab: origin, test history and reusability").
- Challenger History is infrastructure/observation only. It does not perform promotion, PAPER activation, regime routing or production mutation.

The Research dashboard separates Walk-forward Runs, Strategy Experiments, Challenger History and the existing Research Learning source pipeline. Walk-forward details provide Overview, Windows, Regimes and Benchmarks without presenting research controls as execution controls.

Walk-forward execution supports process-based `--workers N` parallelism. Completed windows are returned to one parent process, sorted by window index, checkpointed atomically and persisted into the same Research Experiment. On the current 4-vCPU / 8-GB VPS, `--workers 3` is the verified operational default for heavy runs: the three child processes each consume roughly one CPU core while the parent remains lightweight, leaving one vCPU available for PostgreSQL/API/other services. The current ETH validation observed roughly 450–470 MB RSS per worker. A low CPU percentage on the parent PID is expected and is not evidence that the run is idle.

### Selection Bias Evidence v1

The shared walk-forward summary now derives observational selection-bias evidence from frozen out-of-sample test-window returns. A single frozen strategy receives a Probabilistic Sharpe Ratio against a zero Sharpe reference; real parameter/exit sweeps propagate their actual trial count into a Deflated-Sharpe trial-count proxy so the best-looking result is not treated as though it appeared without prior search. v1 does not claim the stronger cross-variant Sharpe-dispersion estimate until matched variants are persisted on identical partitions.

This layer is evidence only. It does not alter Challenger eligibility, Promotion Gate decisions, Risk Guard, sizing, PAPER execution or LIVE authority. `PBO` is explicitly reported as unavailable unless multiple competing variants are matched over identical evaluation partitions. `CPCV` is explicitly deferred until TradingCenter persists a separately frozen combinatorial-path protocol. Ordinary rolling walk-forward windows must not be relabeled as CPCV merely to produce a more impressive acronym.

Completed Research Results can be passed directly into Learning Analyzer through the Historical Validation Adapter:

~~~bash
/opt/tradingcenter/app/backend/.venv/bin/python \
  scripts/run_learning_analyzer.py \
  --source historical_validation \
  --research-experiment-id <experiment-uuid> \
  --output /tmp/historical-validation-analysis.json
~~~

The authority boundary remains explicit:

~~~text
RESEARCH != PAPER != LIVE
~~~

Research persistence cannot place orders, alter strategy thresholds/genomes, change Risk Guard or Python Chief behavior, activate a PAPER strategy, or promote a challenger.

## Research source uploads (video, image, text, PDF/EPUB books)

`POST /v1/research/sources/upload` (multipart: optional `file`, optional
`notes`) accepts video (`.mp4/.mov/.webm/.mkv/.m4v`, `video_learning`),
images (`.jpg/.jpeg/.png/.webp`, `multimodal_learning` with one vision pass),
pasted strategy text (no file, `source_type = 'text'`, capped at
`RESEARCH_MAX_SOURCE_TEXT_CHARS`, default 12000, unchanged) and **text PDFs**
(`.pdf`, `application/pdf`) and **DRM-free EPUBs** (`.epub`,
`application/epub+zip`). `classify_upload()` in
`backend/app/services/research_ingestion.py` returns `video`, `image`, `pdf`
or `epub`; anything else is `400 Unsupported research upload format`.

### PDF/EPUB books: one `document` source (migration 098)

Contract: `docs/research-document-books.md`. A PDF or EPUB is no longer turned
into a 12 000-character text source. The whole book becomes **one**
`research_sources` row with `source_type = 'document'`, `job_type =
'multimodal_learning'`, `retention_mode = 'keep_source'`, the stored original
at `uploads/<source_id>/source.pdf|.epub` (`storage_key`), `content_sha256` /
`size_bytes` of the original and `mime_type` `application/pdf` or
`application/epub+zip`. There is no character cap on the book. The upload flow
(`_research_document_upload` in `backend/app/main.py`):

1. bounded read (`RESEARCH_MAX_DOCUMENT_UPLOAD_BYTES`, default 20 MiB);
2. SHA-256 of the original and a **duplicate check** against the owner's
   sources (`find_duplicate_source`, index `research_sources_owner_sha256_idx`):
   a non-failed source with the same file is returned as
   `{source, job, duplicate_of}` and nothing is parsed or stored again
   (`create_document_source` re-checks under an advisory lock, so two
   concurrent uploads of one file create one source; a failed source may be
   uploaded again);
3. `parse_document()` in a thread (pure function, nothing stored). A rejected
   book (encrypted, DRM, damaged, scanned, zip bomb) is a `400` and leaves no
   database row;
4. `create_document_source` (source `ingesting`, job `queued`/`ingest`; the
   ingest worker only claims YouTube jobs), then `store_document_files` writes
   the original and the figures `frames/<source_id>/doc-<n>.<ext>` (atomic
   `.part` writes);
5. `complete_document_source` writes in **one transaction**: the source
   (`metadata.document` per the contract, `title` from the book when empty),
   every section as a `research_segments` row and every figure as a
   `research_frames` row with `frame_kind = 'document_image'`, and moves the
   job to `ready_for_analysis` at `analyze_visuals` (figures exist) or
   `extract_rules` (no figures). On any failure after files were written the
   files are removed and the source is marked failed.

The notes sent with the upload stay separate in `metadata.input.manual_text`
(still capped at `RESEARCH_MAX_SOURCE_TEXT_CHARS`); they are never part of a
section's text.

**Sections (`doc-split-v1`).** The extracted text is the concatenation of the
chapter texts joined by a blank line. Chapters are EPUB spine documents with
text, or PDF outline (bookmark) entries; a single top-level outline entry with
two or more children is treated as the book title and its children are the
chapters; text before the first outline chapter is a front-matter section
with an empty heading path. A PDF without an outline is one page run
(`chapter_count` null). Inside a chapter longer than
`RESEARCH_DOCUMENT_SECTION_MAX_CHARS` (default 24000) the split prefers, in
order: headings (EPUB `h1`-`h3`; PDF outline sub-entries located on their
page, or, without an outline, conservatively detected lines such as
`Chapter 7 ...`, `Part II ...`, `2.3 Title`), PDF page boundaries, blank-line
paragraphs, line breaks, sentence ends, and only then a hard cut at
whitespace. Adjacent pieces are packed greedily up to the cap. Every
character belongs to exactly one section: `char_start`/`char_end` are
contiguous and the parser fails closed if the concatenation of the sections
differs from the extracted text. Each section stores its full text
(`transcript`, never truncated), `text_sha256`, `split_version` and
`metadata.locator`: `{"pdf": {"page_start", "page_end"}}` (1-based pages) or
`{"epub": {"chapter_index" (1-based), "chapter_title", "href"}}`, plus
`heading_path` (the heading stack at the section start) and `part`/`parts`
(position of the section within its chapter).

**Figures.** PDF image XObjects (page resources, form XObjects recursed up to
three levels): JPEG (`DCTDecode`) bytes are stored as they are; 1/2/4/8-bit
gray, 8-bit RGB and RGB-indexed raw images are re-encoded as PNG with the
standard library. EPUB `<img src>` / SVG `<image href>` targets are resolved
inside the zip; dimensions are read from the file header (no Pillow). Only
what Research Vision accepts is stored: JPEG, PNG, GIF or WebP detected from
the bytes, readable size, each side at most 8192 px, at most 32 MiB.
Everything else is counted: `unsupported_format` (JPEG 2000, CCITT, JBIG2,
raw CMYK, image masks, non-default `/Decode`, SVG, BMP), `unknown_size`,
`too_large`, `missing` (absent/external EPUB targets). Images below
`RESEARCH_DOCUMENT_IMAGE_MIN_PIXELS` (default 40000 = width x height),
exact duplicates (same XObject, same zip entry or same SHA-256) and images
beyond `RESEARCH_DOCUMENT_MAX_IMAGES` (default 200) are skipped and counted
in `metadata.document.image_skipped` (`too_small`, `duplicate`, `cap`,
`unsupported_format`, `unknown_size`, `too_large`, `missing`, `budget`). A figure is tied to the section containing its
position (EPUB: its place in the chapter text; text-less spine documents such
as a cover attach to the next text; PDF: the start of its page), stored in
the frame's `metadata.segment_index` with `locator`, `image_sha256`, `width`,
`height`.

Fail-closed errors (all `400`):

- upload size `RESEARCH_MAX_DOCUMENT_UPLOAD_BYTES` ("Document exceeds the
  configured upload limit"); the same value is the EPUB total-uncompressed
  budget ("EPUB expands beyond the configured size limit"). All chapter text is
  read before any image, so the budget never drops text: an image that no
  longer fits is skipped and counted as `budget`;
- PDF (`pypdf`, text layer only): encrypted -> "PDF is encrypted or password
  protected; upload an unprotected PDF"; no text -> "PDF contains no
  extractable text; it may be a scanned PDF (scanned/image-only PDFs are not
  supported)"; damaged -> "PDF could not be read; the file may be damaged";
- EPUB (standard library `zipfile` + `html.parser`): `META-INF/container.xml`
  -> OPF -> spine order (title/author from the OPF), falling back to all
  `.xhtml/.html/.htm` entries in name order when the OPF is unusable;
  script/style/head are skipped. At most 2000 zip entries ("EPUB has too many
  entries to be processed safely"); entries are read with a bounded read that
  ignores the declared size. `META-INF/rights.xml` or any `encryption.xml`
  `CipherReference` that is not a font (`.otf/.ttf/.woff/.woff2`, i.e. IDPF
  font obfuscation) -> "EPUB is DRM-protected or encrypted; upload a DRM-free
  EPUB"; no text -> "EPUB contains no extractable text"; damaged -> "EPUB
  could not be read; the file may be damaged".

Extracted text is whitespace-normalised (`normalize_extracted_text`: NUL and
control characters dropped, runs of spaces collapsed, at most one blank line).
`GET /v1/research/jobs` and `GET /v1/research/jobs/{id}` return
`content_sha256` and, for document sources, `document` (=
`metadata.document`: `format`, `title`, `author`, `page_count`,
`chapter_count`, `section_count`, `image_count`, `image_skipped`,
`text_chars`, `parser`, `split_version`). `duplicate_of` appears only in the
upload response. Only `PostgresResearchRepository` implements these methods
(there is no Supabase research repository). `pypdf` is a backend dependency
(`backend/pyproject.toml`, BSD-3-Clause, pinned `>=6.21.2,<7`: 6.21.2 is the
first release with fixes for all published pypdf advisories as of
2026-10-21, mostly denial-of-service on malformed PDFs; the 20 MB upload cap
bounds the input). The dependency change is a `dependency_change` blocker in
`deploy/backend_release_preflight.py`: an operator reviews it and the release
needs a fresh release venv, which the staged release flow builds.

**Retention.** Document sources are `keep_source`, so the worker cleanup never
deletes their original or figures. In addition `get_sources_due_cleanup`
never selects any source with unresolved research: an open
`research_feature_gaps` row (by `research_source_id` or through its
candidate; `resolved_at is null` and status not `resolved_existing` /
`resolved_derived` / `informational`), a queued
`research_source_reextractions` row, a `strategy_candidates` row in
`needs_feature`, or (document sources) a job that is not `completed`. The
cleanup loop in `workers/research.py` also skips `keep_source`/`document`
rows defensively. Removing a kept source remains an explicit operator action.

## Research Vision provider

Research Vision sends selected video/image frames and document figures to the `vision` role in batches (`RESEARCH_VISION_BATCH_SIZE`) through `AIProviderClient.call_vision()`. The provider is chosen by `RESEARCH_VISION_PROVIDER`:

- `deepseek` (default): `deepseek-flash` through the chat completions API, thinking disabled, `max_tokens` 6000. The user message `content` is an array: the prompt text, then per image a text block `Image reference: frame_id=<id>` followed by an `image_url` block with a base64 data URL (`detail: "auto"`). The MIME type of the data URL is detected from the image bytes (JPEG/PNG/GIF/WebP); images appear only in the user message. DeepSeek offers only `response_format=json_object`, so `VISION_RESPONSE_SCHEMA` is embedded in the system text and `parse_vision_response()` validates the answer strictly. Timeout 180 s. Before anything is sent, the documented limits are enforced and fail closed with `VisionImageRejectedError` (no call, no cost): at most 600 images per request, at most 32 MiB base64 per image, at most 8192 px per side (4096 px from 15 images per request), request body at most 48 MiB, and a pixel size must be readable from the image header. An empty answer or `finish_reason=length` raises.
- `gemini`: `gemini-3.8-flash` through the Interactions API with the schema as `response_format` (the previous behaviour).

There is no automatic fallback: an error from the selected provider follows the normal job retry path and never calls the other provider. `call_vision()` checks the role kill switch (`ai_role_enabled("vision")`) and the global/provider AI budget guard before the request; the spec is resolved with `resolve_model_spec("vision", settings)` (`backend/app/ai/catalog.py`), which leaves every other role unchanged. A pre-call cost bound counts each image as at most 1 024 input tokens for DeepSeek (vision guide; images are billed as input tokens) and 2 048 for other providers: `max_cost_usd(spec=…, input_tokens=…, image_count=n)`. The real cost comes from the reported `usage` like any DeepSeek call.

Document figures (`frame_kind='document_image'`, `docs/research-document-books.md`) rank with `source_image` frames: first in selection, not limited by the scene/trigger quotas and not subject to the video spacing rule, but still under `RESEARCH_VISION_MAX_FRAMES` and exact-duplicate rejection. A figure's prompt context is the start of its own section, and its summary is attached to `metadata.segment_index` (labelled `[figure frame_id=N]`, up to 12 figures per section) instead of by timestamp; a document section never borrows frames by timestamp. Video frames keep the timestamp matching.

## Research Vision content-filter isolation

Provider content filters are respected, never circumvented: images and prompts are not altered to get past a refusal and refused content is not sent to another provider.

- **Copyright-safe prompt.** `VISION_SYSTEM` asks only for short labels in `visible_text` (symbol/timeframe/axis/price-level labels, indicator names, short chart annotations and short strategy notes). Slides, paragraphs, book/article pages, subtitles and other substantial text are summarized by their trading meaning instead of being transcribed. The existing evidence-vs-claims safety constraints are unchanged.
- **Detection.** `ProviderContentFilterError` (a `ProviderCallError` subclass) is raised for Gemini only for HTTP 400 responses whose body contains `copyright/recitation content` or `may contain material that resembles existing copyrighted works` (case-insensitive). Every other 400 stays an ordinary `ProviderCallError`; a content-filter refusal is never retried inside the HTTP retry loop. For DeepSeek it is raised only for the documented `finish_reason=content_filter` ("content was omitted due to a flag from our content filters", stored with `http_status` 200); DeepSeek documents no HTTP error body for content refusals, so every DeepSeek HTTP error stays an ordinary `ProviderCallError`.
- **Isolation.** A refused multi-frame subset is bisected in order (first half first) and only refused halves are split further, so `[A,B,C,D]` with `C` blocked costs `ABCD → AB, CD → C, D`. A batch of n frames needs at most 2n−1 provider calls; the bound is enforced. Successful subsets are saved immediately with their real `ai_usage`; refusals report no usage and no token counts are invented. Any non-filter error (network, transient provider, invalid JSON/missing frames, database) keeps the existing job retry behavior, and subsets already saved are not resent.
- **Terminal frames.** A refused single frame is persisted once with `analyzed_at` set and `metadata.vision_processing = {status: "provider_content_filtered", terminal: true, reason: "provider_content_filter", provider, model, http_status, provider_message, visual_evidence_available: false, processed_at}` and no `metadata.vision`. `analyzed_at` therefore means "vision processing is terminal" (it was already set for unselected frames); genuine visual evidence is `metadata.vision` with `vision_processing.status = "analyzed"` (older rows have only `metadata.vision`). A selected frame is pending only while it has neither outcome, so restarts never resend analyzed or filtered frames.
- **Continuation.** `complete_vision()` accepts any mix of analyzed and filtered frames. Only analyzed frames feed `build_segment_visual_summaries()`; filtered frames contribute nothing. Source metadata `vision` records `selected_frames`, `analyzed_frames`, `content_filtered_frames`, `skipped_frames`, `segments_with_visuals` and `visual_evidence` (`complete` / `partial` / `transcript_only`), and the job moves to `extract_rules` (DeepSeek extraction, then the `research_rules_critic` review). If every frame was refused the source continues transcript-only; an image source without any transcript/notes then fails closed at rule extraction because no evidence exists.
- **Logs.** `[research] vision_content_filtered job_id=… frame_id=… provider=<deepseek|gemini> reason=provider_content_filter terminal=true`, `[research] vision_batch_isolated …` and `[research] vision_ready … analyzed=… content_filtered=… transcript_only=…`.

### Recovering one failed vision job

Jobs that exhausted their attempts at `analyze_visuals` before this change are not requeued automatically. An operator recovers exactly one job at a time:

~~~bash
cd /opt/tradingcenter/app/backend
.venv/bin/python scripts/recover_research_vision_job.py --job-id <job-uuid>          # dry-run plan
.venv/bin/python scripts/recover_research_vision_job.py --job-id <job-uuid> --apply  # requeue
~~~

The script refuses unless the job exists, is `failed` at stage `analyze_visuals`, its source is `failed` and not cleaned up (`source_deleted_at` is null), transcript segments and frames exist, and every frame that still needs vision is present on disk. The guarded update re-checks status/stage/cleanup under a row lock and then sets the job to `ready_for_analysis` at `analyze_visuals` with `attempt_count = 0`, no lease/worker and no error, and the source to `ready_for_analysis` with a `metadata.vision_recovery` provenance record (previous error/attempts and frame counts). Media, transcript, frames and existing analyzed/filtered results are kept. There is no multi-job or all-failed option, and nothing PAPER/LIVE, Risk Guard or Champion related is touched. Failed sources are cleaned up after `RESEARCH_FAILED_RETENTION_HOURS` (default 24h) unless retained, after which recovery is refused and the source must be re-submitted.

## Document rule extraction (whole PDF/EPUB books)

Contract: `docs/research-document-books.md` (migration 098). Status: on
branch `feat/research-document-books`, not merged, not deployed, nothing
verified on the VPS.

For a `source_type = 'document'` source, `_process_rule_extraction()` in
`backend/app/workers/research.py` branches to
`_process_document_rule_extraction()`. Video, image and text sources keep the
single-call extraction unchanged. The pure helpers live in
`backend/app/services/research_document_analysis.py`, the persistence in the
"Research documents" section of `PostgresResearchRepository`.

- **One call per section.** Sections are the `research_segments` rows in
  reading order. Each gets one `research_rules` call (DeepSeek Flash, the same
  role and model, reasoning `low`, 16 000 output tokens). The prompt holds the
  section text with its locator (`SECTION i [pages 41-47 | Part II > ...]`),
  the section's figure analyses marked `VISUAL EVIDENCE` (`FIGURE <frame id>`)
  and the upload notes marked `USER NOTES (operator-supplied, not book text)`.
  Evidence above `RESEARCH_RULE_MAX_EVIDENCE_CHARS` raises an error. It is
  never truncated.
- **Checkpoints.** Every section result is a `completed` row in
  `research_document_section_analyses` (`analysis_kind = 'rules'`). The
  fingerprint is the sha256 of the section `text_sha256`, a figure-summary sha
  (visual summary, frame ids, figure texts), the model, the prompt version
  (`doc-rules-v2` since 2026-10-22: one side per candidate, see "Research
  candidate direction") and `RULE_FEATURE_SCHEMA_VERSION`. A pure locator or metadata change reuses the
  row. A restart reruns only the section that was in flight. A forced schema
  re-extraction (`should_force_provider_reextraction`) adds the re-extraction
  id to the fingerprint, so it re-reads the book instead of reusing.
- **Cost reservation.** Before each call the conservative maximum
  (`max_cost_usd` with every prompt byte counted as a token and 16 000 output
  tokens, about 0.04 USD for a full 60 000-character section) is reserved on
  the section row by `reserve_document_section_cost()`, under advisory lock
  `research_document_ai_budget` in one transaction. Two limits apply.
  `RESEARCH_DOCUMENT_DAILY_COST_LIMIT_USD` (1.00) covers today's UTC
  `ai_usage` rows with purpose `research_document_%`, every open reservation
  and the unsettled amounts updated today, across all document sources.
  `RESEARCH_DOCUMENT_MAX_SOURCE_COST_USD` (3.00) covers this source's
  recorded, reserved and unsettled cost over all days. After the call:
  - success: `record_document_section_call()` adds an `ai_usage` row
    (purpose `research_document_rules`, `research_job_id`), adds the real
    cost to the section and releases that call's hold in one transaction;
    `finish_document_section()` then stores the section result;
  - answer cut at the output-token limit (`finish_reason=length`): the call
    is recorded the same way and the section is **split, not retried**: its
    text is cut in two at the boundary nearest the middle (blank line, line
    break, sentence end, whitespace; `split_section_text()`, the halves
    concatenate to the original) and each half is analysed on its own, with
    its own reservation, at most `SECTION_SPLIT_MAX_DEPTH` = 2 levels (four
    parts). The section's stored result is then `{"parts": [...]}`. If even
    the smallest part hits the limit, the section is finished as `skipped`
    (error `output_token_limit`), terminal for its fingerprint and never sent
    again on resume; the book continues and is marked incomplete
    (`metadata.rule_extraction_deepseek.document_sections.analysis_complete
    = false`, `sections_skipped`). Verified need: on 2026-10-22 one section
    of a real thesis PDF hit the 16 000-token limit three times in a row,
    which with the earlier retry-the-job behaviour failed the whole book;
  - `AIBudgetBlockedError` (global guard, no request was made): the hold is
    released;
  - timeout or provider error (outcome unknown): the hold is kept as
    `unsettled_cost_usd` and counts as spent once;
  - answer received but invalid JSON: the real cost is recorded, the hold
    released and the job goes through the normal retry path.

  At the start of every claim, `settle_stale_document_reservations()` turns a
  reservation left by a crashed call into unsettled cost. The global
  `AIBudgetGuard` still applies to every call.
- **Budget stop.** When the daily cap blocks a section, the job goes back to
  `ready_for_analysis` at `extract_rules` with `available_at` = next UTC
  midnight. The claim's attempt is given back and
  `progress_detail.document.status = 'paused_budget'`. When the per-source cap
  blocks, the job and source fail with an error that names
  `RESEARCH_DOCUMENT_MAX_SOURCE_COST_USD`, and the status is
  `source_cost_cap`. In both cases the finished sections are kept, the
  blocked section's row stays `pending` and the job is never completed with
  unanalysed sections.
- **Lease.** The job keeps the normal `RESEARCH_WORKER_LEASE_MINUTES` lease,
  and `heartbeat_document_job()` renews it after every section. The renewal
  is conditional on `worker_id` and status `extracting_rules`, and it also
  writes `progress_pct` (70-89 while analysing, 90 at the end) and
  `progress_detail.document = {status, sections_done, sections_total,
  cost_usd}`. A failed renewal means the lease was lost, and the worker stops
  without completing. The design does not process N sections per claim.
- **Validation of each answer** (`validate_section_extraction`). The answer
  is first normalised with the existing `normalize_extraction`, one candidate
  at a time. Then:
  - a citation quote must occur in the section text, whitespace-normalised
    and case-sensitive. A quote with `figure_frame_id` must occur in that
    frame's stored vision summary, visible text or annotations. A quote with
    `user_note` must occur in the notes. Any other quote is dropped;
  - every numeric parameter of an entry or exit rule must appear in a kept
    book or figure quote of that rule. This covers the rule value and the
    period embedded in the feature name (`rsi_14` → 14). Number words count;
    zero and categorical values are exempt. A rule with an unstated
    parameter loses the value, moves to `unresolved_rules` and gets the
    blocker `document_parameters_missing`;
  - history lookbacks, `max_hold_minutes` and numbers in the stop and target
    references are checked against all of the candidate's kept book
    citations. An unstated history lookback removes the `history_spec`, so
    the normal `needs_feature` path follows. Each unstated parameter is
    listed in `parameters_missing`;
  - user notes never state a parameter and never count as book evidence;
  - a candidate without a kept `source_text` or `visual` citation becomes
    `evidence.kind = 'hypothesis'` with blocker
    `document_hypothesis_without_source_citation`.

  `claim_candidate_validation_job()` never moves a candidate with either
  document blocker to `queued_backtest`. Such a candidate stays `draft` as a
  research idea.
- **Merge.** `merge_section_results()` makes no AI call. Candidates with an
  identical normalised rule set (direction, entry, exit and unresolved rules
  without rationale, and required features) become one candidate with every
  citation. Different directions never merge: a long, a short and an
  ambiguous candidate with the same rules stay three candidates. The result is capped at `RESEARCH_DOCUMENT_MAX_CANDIDATES` (24).
  The order is fixed: source rules before hypotheses, then more book
  citations, then the earliest section, then the title. The merged result is
  stored as `metadata.rule_extraction_deepseek`, which is what the critic
  reviews, without a second `ai_usage` row. The candidates then go through
  `save_segment_concepts`, `save_strategy_candidates` and the unchanged
  `complete_rule_extraction` to `backtest_candidates`.
  `document_candidate_record()` keeps the `candidate_record` id and adds the
  contract's `kind`, `document`, `citations` (with locator), `parameters_stated`,
  `parameters_missing` and `user_notes_used`.
- **Critic.** For a document, `research_review.py` builds the review evidence
  from the cited sections only (`build_document_review_evidence`). When the
  full sections do not fit the evidence limit, it sends labelled excerpts of
  1 500 characters on each side of every citation. When even those do not
  fit, the review fails visibly instead of receiving truncated evidence.
- **Not covered.** The timeframe (`timeframe_minutes`) is not checked against
  quotes; books rarely state it in minutes. Nothing here touches PAPER, LIVE,
  Risk Guard or execution.

## Research candidate validation

Research-video hypotheses cannot move directly into PAPER. After rule extraction and deterministic feature normalization, every `research_rule_spec_v1` candidate follows a provider-free validation path:

~~~text
draft candidate
    |
    v
direction gate (short / ambiguous are parked at creation; safety net here)
    |
    +--> short / both / unspecified -> needs_feature (short_side_execution)
    |
    v
logical consistency gate
    |
    +--> contradictory / unsupported -> rejected
    |
    v
180-day historical preflight
    |
    v
chronological walk-forward
2019-01-01 -> 2026-07-01 by default
(clamped to common data coverage)
    |
    +--> fee/slippage-aware buy-and-hold
    +--> lookahead-free 4h SMA trend benchmark
    |
    v
challenger eligibility
    |
    +--> validated
    +--> rejected
~~~

The contradiction gate is deterministic Python. It detects impossible ALL-entry combinations such as mutually exclusive pivot states, structure-direction conflicts, conflicting equalities and numeric constraints with an empty intersection.

### Research candidate direction

Status: deployed 2026-10-22 on `b0e8308` (research, research-review and
research-runner moved; migration `099_research_short_side_parking.sql`
applied; 32 candidates parked, 2 left rejected for `no_required_timeframes`).
Full contract: `docs/research-document-books.md`, "Direction".

The research backtest adapter is long-only spot, and so is PAPER. Rule
extraction (video/text and documents) returns exactly one side per
candidate; a two-sided strategy is returned as a `long` and a `short`
candidate with their own rules and citations and a shared deterministic
`pair_id` (`app.services.research_direction`). A candidate whose direction
is `both`, missing or unknown is kept as `both`/`unspecified` and marked
`direction_ambiguous`; it is never defaulted to `both` silently and never
converted to long.

Long candidates are unchanged. Short and ambiguous candidates are **parked,
not rejected**: `status = 'needs_feature'`, `validation_summary.feature_gap
= {feature: 'short_side_execution', reason: 'short_side_execution_not_supported'
| 'direction_ambiguous', field: 'direction', allowed_values: ['long'], ...}`,
set at candidate creation (`park_non_long_record`) and, as a safety net, by
`validate_strategy_candidate` before any data read. Before this change the
same candidates were rejected with `long_only_spot_adapter`. A short
candidate with another hard blocker is still rejected for that blocker.

Parked candidates are never claimed for validation (only `draft` is moved
to `queued_backtest`), and the Feature Builder queue, the legacy schema
re-extraction queue and the source-wide re-extraction reset/exhaustion skip
them. Each gets one `research_feature_gaps` row (`short_side_execution`,
`external_gap`, `SHORT_SIDE_EXECUTION_MISSING`, status `blocked`, resolver
`short-side-park-v1`) that the Capability Center shows as a known external
capability gap; the capability backfill and the B1 input skip it. They are
re-testable once short execution and a short-capable backtest adapter
exist; that requeue is a separate, explicit change. Status 2026-10-25: the
futures PAPER engine exists without a caller and no agent has a SHORT
permission; the OKX futures LONG/SHORT backtest engine exists (P8c1, PR #450)
is used only by the manual futures validation script (P8c2, PR #451, merged;
run manually twice on 2026-10-25 on one LONG candidate, gate not passed), not by Kraken candidate validation, so
parked candidates stay parked (`docs/okx-futures-long-short.md`, "Phases"). **Nothing here enables
short trading or changes PAPER/LIVE, Risk Guard, orders or activation.**

Default walk-forward policy uses 365 training days, 90 test days, a 1-day purge and a 7-day embargo. A candidate is challenger-eligible only if the configured minimum evidence gate passes; since 2026-10-20 that gate is `challenger-eligibility-v2` (see "Challenger eligibility" below), which keeps the original v1 gate as one of two paths.

### Running research scripts from a clone

`backend/.venv` on the VPS installs the backend as an editable package
(`pip install -e`, `deploy/bootstrap-vps.sh`) pointing at
`/opt/tradingcenter/app/backend`. A script started as
`$PY scripts/<script>.py` from another checkout, such as the research clone
`~/tc-research/backend`, loads its own file but imports `app.*` (validation,
settings, backtest engine) from `/opt/tradingcenter/app/backend`, because
Python puts the script's directory, not the current directory, first on
the path. **Verified on the VPS 2026-10-20:** from the clone,
`Settings()` came from `/opt/tradingcenter/app/backend/app/` and did not
have `research_challenger_symbol_mode`, so
`RESEARCH_CHALLENGER_SYMBOL_MODE=per_symbol` was silently ignored.

Run research scripts from a clone with `PYTHONPATH` set to that clone's
`backend/`, and check which code is loaded first:

```bash
cd ~/tc-research/backend
export PYTHONPATH=$PWD
(cd /tmp && $PY -c "import app; print(app.__file__)")   # must print ~/tc-research/backend/app/__init__.py
```

Earlier research runs from the clone without `PYTHONPATH` used the `app`
code that `/opt/tradingcenter/app` had at the time, not the clone's. That
only differs when the two checkouts differ.

### Research orchestrator

**Status:** implemented 2026-10-20. Run once on the VPS on 2026-10-20 from
the research clone (breakout-trend-v2 v2, 2020–2021, BTC/USD) and stopped by
the operator during validation because breakout-trend-v2 was being fixed;
no entry has completed on the VPS yet. Research-only, zero PAPER/LIVE
authority. An operator can start it
from the research clone; since the AI-proposal change (migration 093) it
can also run nightly from `tradingcenter-research-orchestrator.timer`
(02:00 Europe/Stockholm, installed but not yet enabled on the VPS; see
"Nightly run, AI proposals and approved reruns" below).

The Test-Robot `backend/scripts/run_research_orchestrator.py` runs a queue of
frozen research strategies through the same commands an operator ran by hand
(see the `breakout-trend-v2` run below), one entry at a time, and records
the outcome in the queue. It automates testing only: it never changes a
frozen spec or a parameter, never retries a rejected strategy with other
settings, never writes a Knowledge Bank verdict and never activates,
promotes or touches PAPER, Risk Guard, v3 or Champion state.

**Strategy queue** (JSON, default
`/var/lib/tradingcenter/research-orchestrator/queue.json`, outside the
checkout so the clone stays clean; example in
`backend/scripts/research_orchestrator_queue.example.json`). Format
`research-orchestrator-queue-v1`, one entry per test:

| Field | Meaning |
|---|---|
| `id` | Unique, lower case, e.g. `breakout-trend-v2-1h-v2-2020-2021-btc` |
| `strategy_family` | The candidate lineage, e.g. `breakout-trend-v2-1h` (A) or `breakout-trend-v2-1h-adx` (B) |
| `spec_version` | The runner's frozen `--spec`, e.g. `v2` |
| `test_period` | `{"start": "2020-01-01", "end": "2021-12-31"}` |
| `symbols` | e.g. `["BTC/USD"]` |
| `status` | `pending`, `running`, `completed`, `rejected`, `failed` or `skipped_insufficient_data` |
| `intelligence_poll_seconds` | Optional override, see below |
| `diagnose_days` | Optional `diagnose --days` (default: the runner's) |
| `profile`, `step` | A research profile test (see "Research test profiles" below): family, spec, period and poll must match the profile and step exactly |

The queue module (format, validation, locks) is
`backend/app/services/research_queue.py`, shared by the robot and the API.

The robot writes `started_at`, `finished_at`, `current_step`,
`run_environment`, `runner`, `result`, `error`, `proposed_verdict` and
`verdict_not_proposed_reason`. Every change is a locked read-modify-write
with an atomic replace, so `add` and `reset` are safe during a run; a second
`run` refuses to start while one holds `queue.json.run.lock`. The whole file
is validated before anything runs and a malformed entry fails closed.

**Runner resolution.** `strategy_family` + `spec_version` must be built by
exactly one allow-listed step 5b runner (`run_breakout_trend_candidates.py`,
`run_breakout_trend_v2_candidates.py`, `run_trend_following_candidates.py`,
`run_mean_reversion_candidates.py`, `run_liquidity_sweep_candidates.py`,
and the later ones in `research_test_profiles.RUNNER_SCRIPTS`);
the matching candidate gives the label, id and genome. Unknown or ambiguous
fails closed.

**Trend following 1h** (`run_trend_1h_candidates.py`, profile
`trend-following-1h`, family `trend-following-1h`, spec `v1`; owner's
specification 2026-10-25, replacing Breakout Trend v2 1h). One frozen long
candidate on BTC/USD and ETH/USD. Entry on closed candles: 1h close > EMA20
and EMA20 > EMA50, ADX(14) > 18 and +DI > -DI, RSI(14) 45–75,
`volume_ratio_20 >= 1.1`, and 4h close above EMA200 with the warm-up
complete. Stop `structure-20-atr-research-v1` on `low_20` (the 20-candle
1h low, Quant's `support_20`) minus 0.3 ATR, capped at 2.2 ATR, refused
under 1.0 ATR. Exit: 3 × ATR(14) 1h trail from +1R, no target, no partial,
at most 7 days; 0.9 % risk per trade. The comparisons are snapshot
`derived_expression` adapters (no history mode); the structure stop is
research-only today, so the strategy is "Behöver i PAPER" until PAPER
learns it. Tests: `backend/tests/test_trend_1h_candidates.py`.

**Per entry**, each step a subprocess of the runner script with
`--spec <spec_version>` and the candidate's label, logs and JSON outputs in
`/var/lib/tradingcenter/research-orchestrator/runs/<id>/`:
`create --apply`, `validate` (PostgreSQL checkpoints, so an interrupted
entry reruns only the unfinished window), `report`, `diagnose`, and
`persist --apply --diagnosis-file diagnose.json`. Environment overrides on
top of the caller's (`set -a; source /etc/tradingcenter/.env; set +a`):

- `RESEARCH_VALIDATION_START_DATE` / `RESEARCH_VALIDATION_END_DATE` from
  `test_period`, `MARKET_DATA_SYMBOLS` from `symbols`;
- `INTELLIGENCE_POLL_SECONDS`: `intelligence_poll_seconds` if set. Else a
  genome with `research_evaluation_interval_minutes` (5m/15m breakout,
  mean_reversion, liquidity_sweep) keeps the runtime default 900, because
  that field may only lower the cadence. Else the replay decides every
  poll ÷ 60 minutes, so the poll is the signal timeframe (the first entry
  rule) × 60, never below 900: 3600 for `breakout-trend-v2` (1h), so it
  decides on every closed 1h candle instead of every 15 minutes, and 86400
  for `trend-following-1d`. The cadence is part of the checkpoint
  fingerprint, so this replays windows that earlier manual runs at 900
  checkpointed; set `intelligence_poll_seconds: 900` on the entry to
  reproduce such a run. An explicit value below the genome's research
  cadence is refused before anything runs.
  `NEWS_CACHE_TTL_SECONDS` is raised to at least the poll, which settings
  require;
- `PYTHONPATH` = this checkout's `backend/` (see above); the robot itself
  refuses to start when `app` is imported from another checkout.

A non-zero step marks the entry `failed` with the step and log, and the
robot continues with the next entry. An entry left `running` by a run that
died is marked `failed` (`orphaned_running_entry`) by the next run, never
guessed; `reset <id>` puts a `failed` or `skipped_insufficient_data` entry
back to `pending`, and `remove <id>` removes a `pending`, `failed` or
`skipped_insufficient_data` entry (the same rules as the Research Hub's
"Kör igen" and "Ta bort", `research_hub_queue.reset_job`/`remove_job`). A completed or
rejected test is never rerun: a new period or spec is a new entry.

**Outcome.** `rejected` when candidate validation rejected the candidate,
otherwise `completed`. `result` holds the candidate id and status,
`rejection_reason`, the `breakout-trend-evidence-label-v1` level from
`report`, per-symbol trades, wins and losses, win rate, average R,
compound return, net and gross PnL, fees and slippage, exit reasons,
`all_rules_pass_count` and the experiment ids. Since 2026-10-21 it also
stores `window_capital_usd` (the fresh capital every walk-forward window of
candidate validation starts with, `RESEARCH_WINDOW_CAPITAL_USD = 100` in
`research_test_profiles.py`, used by `research_validation`) and
`window_test_days` (the run's `RESEARCH_WALK_FORWARD_TEST_DAYS`). A test's
net PnL is the sum over its windows; its return compounds the windows. **Deployed on the VPS on 2026-10-21 on `8ab2951` (#377):** API through
Deploy VPS `deploy-api` (`DEPLOY_API_OK 8ab2951…`, rollback `1f6eb8f`);
`setup-research-orchestrator.sh 8ab2951…` pinned the nightly and "Kör nu"
services to that release (path unit `active`). A test stored with the new
fields is not yet verified.

**Strategy Lab and diagnose.** `persist` stores one `research_experiments`
row per symbol (Strategy Lab, through `GET /v1/research/strategies`, and
`GET /v1/research/experiments` read them).
With `--diagnosis-file` (all five runners accept it; without it the summary
is unchanged), the experiment summary gets `diagnosis`
(`research-diagnosis-summary-v1`): that candidate's and symbol's
`trade_diagnosis` (exit reasons, holding time, profit before loss, window
and entry regimes), `rule_pass_rates` (per-rule pass rate and
`all_rules_pass_count`) and `no_history` rows, readable through
`GET /v1/research/experiments/{id}`. `persist` keeps running the existing
historical-validation Knowledge Bank projection, as in the manual runs.

**Verdicts need an operator.** For a rejected entry whose report evidence
level is `REJECTED` and which has an experiment for every symbol, the robot
only writes `proposed_verdict` (`status = proposed`, `evidence_state =
TESTED_NOT_SUPPORTED`, the experiment ids, costs and a verdict code such as
`BREAKOUT_TREND_V2_1H_V2_2020_01_01_2021_12_31_NO_EDGE`). Any other
rejection (for example a positive symbol that failed the challenger gates)
gets `verdict_not_proposed_reason` instead. The operator decides with
`backend/scripts/apply_research_verdict.py <id>`: the dry run rebuilds the
item from the stored `research_experiments` rows (not from the queue file
and not from the candidate's latest validation, which a later period
replaces) and prints it; `--apply` writes one `STRATEGY_FAMILY_VERDICT` item
(`projector_name = operator-verdict`, `source_kind = operator_verdict`,
`subject_key = strategy_family:<strategy_family>`, scoped to the spec,
period and symbols, `decided_by = operator`) through the normal idempotent
projection and marks the proposal `applied`; `--decline [--note ...]` marks
it `declined` and writes nothing. It fails closed when an experiment is
missing, not completed, from another candidate or not `REJECTED`
(`knowledge_operator_verdict.build_experiment_verdict_item`; the
hand-registered `register_operator_verdict.py` verdicts are unchanged).

```bash
cd ~/tc-research/backend
set -a; source /etc/tradingcenter/.env; set +a
export PYTHONPATH=$PWD
PY=/opt/tradingcenter/app/backend/.venv/bin/python
Q=/var/lib/tradingcenter/research-orchestrator/queue.json
$PY scripts/run_research_orchestrator.py --queue $Q add --id breakout-trend-v2-1h-v2-2020-2021-btc \
  --strategy-family breakout-trend-v2-1h --spec-version v2 --start 2020-01-01 --end 2021-12-31 --symbols BTC/USD
$PY scripts/run_research_orchestrator.py --queue $Q plan       # resolves runners, prints commands and environment, runs nothing
$PY scripts/run_research_orchestrator.py --queue $Q run > /var/lib/tradingcenter/research-orchestrator/run.log 2>&1
$PY scripts/run_research_orchestrator.py --queue $Q list
$PY scripts/apply_research_verdict.py breakout-trend-v2-1h-v2-2020-2021-btc            # dry run
$PY scripts/apply_research_verdict.py breakout-trend-v2-1h-v2-2020-2021-btc --apply    # operator approval
```

Validation of one candidate on a new period replaces that candidate's
`validation_summary` and prunes its checkpoints for the same symbols, as in
the manual runs; the persisted experiment of each earlier entry stays, and
that is what a verdict is built from.

### Nightly run, AI proposals and approved reruns

**Status:** implemented 2026-10-20. **Installed on the VPS on 2026-10-21**
with `setup-research-orchestrator.sh b1c6b223…` and moved the same day to
the #369 release with `setup-research-orchestrator.sh 78ef98f5…`: the timer
is enabled (next run 02:00 Europe/Stockholm) and the service is pinned to
`/opt/tradingcenter/releases/78ef98f529eea0898af1291fbebf23205b695043/backend`
(`WorkingDirectory` and `PYTHONPATH`). No nightly run has completed yet.
Research only; no PAPER, Risk Guard, v3 or Champion state.

**Nightly run.** `deploy/systemd/tradingcenter-research-orchestrator.service`
(oneshot, user `andre`, `PYTHONPATH` = its own checkout, no start timeout)
runs `run_research_orchestrator.py run` from
`tradingcenter-research-orchestrator.timer` at 03:00, 09:00, 15:00 and 21:00
Europe/Stockholm (`Persistent=true`; until 2026-10-22 once a night at 02:00).
`tradingcenter-strategy-lab-discovery.timer` runs `run_research_orchestrator.py
discover` (Strategy Lab only: interrupted builds, test learnings, discovery
when due, the research-only autopilot; no backtest) three hours earlier, at
00:00, 06:00, 12:00 and 18:00, so every discovery learns from fresh results
and every test run has new strategies. For discovery to run at each slot,
`STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS` must be at most 6 (5 recommended);
the test runs also call discovery when it is due, which the interval then
skips. The daily AI cost cap (`STRATEGY_LAB_DAILY_COST_LIMIT_USD`) is shared
by all runs. A run that finds another one holding its lock (`run`: the run
lock; `discover`: `queue.json.discover.lock`) exits with 75 (EX_TEMPFAIL),
listed as `SuccessExitStatus` in all three services, so an overlap is a
skip, not a failed unit; "Kör nu" pressed during a test run then waits for
the next scheduled test run. Installed on the VPS 2026-10-22 with
`setup-research-orchestrator.sh ce10b2c…` (all three services pinned to
`ce10b2c`, both timers active, `STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS=5` in
`/etc/tradingcenter/.env`); the changed test timer caught up the missed
03:00 slot at once (`Persistent=true`, 06:32), the first scheduled
discovery is 12:00. Before each entry it runs the pre-run
data check (see "Research test profiles"): an entry without the candles
for its period is marked `skipped_insufficient_data` and the run continues. `sudo bash
deploy/setup-research-orchestrator.sh <release-sha>` installs both units,
pins the service to a staged release with a `90-tradingcenter-release.conf`
drop-in (`WorkingDirectory`, `PYTHONPATH` and `ExecStart` on the release)
and enables the timer; `bootstrap-vps.sh` enables it with
`RESEARCH_ORCHESTRATOR_NIGHTLY_ENABLED=true`. The run works through every
`pending` entry exactly as a manual `run` (a second run refuses to start
while one holds the run lock) and never reruns a rejected entry by itself.
Since the Strategy Lab change (2026-10-21; Test-Robot on the `569e7a7` release on the VPS since 2026-10-21) a nightly
`run` (not `run --requested` or `--entry`) first resumes interrupted
Strategy Lab builds and runs Strategy Lab discovery when it is enabled and
due (`strategy_lab_maintenance`; never fatal for the tests);
`run_research_orchestrator.py discover [--force]` does the same by hand.
With the knowledge-driven chain (migration 100, not deployed yet) the same
step first records the missing Strategy Lab test learnings and afterwards
runs the research-only autopilot when `STRATEGY_LAB_AUTOPILOT_ENABLED=true`;
after each Strategy Lab test in the run the robot records its learning and
may queue the next period of a promising strategy. See
`docs/strategy-lab-ai-discovery.md`.
With `RESEARCH_ROBUSTNESS_REPORTS_ENABLED=true` (off by default; migration
104, merged 2026-10-22 in #403; migration, API and Test-Robot on the VPS on `128d1da`, flag on since 2026-10-22) the robot also stores a
Volatility Intelligence profile and a Monte Carlo stress report per
experiment of every finished test (plus BTC/ETH together), after each test
and at the start of `strategy_lab_maintenance`, before Strategy Lab learns
from it; at most `RESEARCH_ROBUSTNESS_MAX_ENTRIES_PER_RUN` entries each
time, from stored results and candles only (no backtest, no AI). See
`docs/research-robustness.md`.

**"Kör nu" (run now).** A waiting job need not wait for 02:00. `POST
/v1/research/queue/{id}/run-now` sets `run_now_requested_at` on a `pending`
entry and writes `run-now.request` next to the queue file; the API starts
nothing. `deploy/systemd/tradingcenter-research-orchestrator-now.path`
(`PathExists` on that file) starts
`tradingcenter-research-orchestrator-now.service`, which removes the file
(`ExecStartPre`) and runs `run_research_orchestrator.py run --requested`:
only entries with `run_now_requested_at`, same user, same release pin and
same run lock as the nightly run. A click during a run writes the file
again, so one more run follows; if the nightly run holds the lock, the
requested run exits and the nightly run takes the pending job. Starting an
entry clears `run_now_requested_at`, and so does "Kör igen". "Kör nu" sets
the mark whenever it is empty (`None` after "Kör igen" counts as empty) and
keeps an existing one; until 2026-10-25 it used `setdefault`, so "Kör igen"
followed by "Kör nu" left the block unmarked, `run --requested` skipped it
and the later blocks of its batch waited behind it for the nightly run.
`setup-research-orchestrator.sh` installs and pins both services and
enables the path unit; `bootstrap-vps.sh` enables it with the nightly flag. **Installed on the VPS on
2026-10-21:** API on `1f6eb8f` (Deploy VPS `deploy-api`, `DEPLOY_API_OK
1f6eb8f…`, rollback `f8c6ad4`); `sudo bash deploy/setup-research-orchestrator.sh
1f6eb8f290f018cddf75c4af449c6509e8d0871e` from `/opt/tradingcenter/app`
pinned `tradingcenter-research-orchestrator.service` and
`tradingcenter-research-orchestrator-now.service` to
`/opt/tradingcenter/releases/1f6eb8f…/backend` (`WorkingDirectory` and
`PYTHONPATH`), the path unit is `active` and the nightly timer is listed. **"Kör nu"
verified on the VPS on 2026-10-21 on `1f6eb8f`:** a click in the Research
Hub (dashboard on main with #372) started
`tradingcenter-research-orchestrator-now.service` at 16:49, which ran only
the requested entry `breakout-trend-v2-btc-usd-s1-ai`
(`run_breakout_trend_v2_candidates.py`, candidate A
`504326ca-8739-525b-a508-7f90152b92e8`) through `create` and into
`validate`, with logs under
`/var/lib/tradingcenter/research-orchestrator/runs/<entry>/`.

**Since Research Validation v2 (2026-10-22, see that section)** this
per-entry proposal applies only to legacy step entries; a validation batch
is analysed once as a whole, after all its relevant blocks, with several
possible changes and an approve/decline per change.

**AI proposal after a failed test.** When an entry ends `rejected`, or
`completed` without a single trade, the robot calls the
`research_proposal` AI role (DeepSeek Flash, thinking off, 2000 output
tokens since 2026-10-24, 700 before, JSON mode; kill switch `RESEARCH_AI_PROPOSAL_ENABLED`, default
`true`) once, with the prompt (`research-ai-proposal-v2`, the operator's
wording of 2026-10-21) "Du är en trading-expert. Här är resultatet: [DATA].
Förklara på enkel svenska vad problemet är. Föreslå EN parameter att ändra
(t.ex. stop-loss) och ett nytt värde. Välj parametern från denna lista:
[stoppavstånd min/max, stoppbuffert, ATR-stopp, trail-ATR,
trail-aktivering, maxhålltid, volymtröskel]." plus the rule to use the exact
name from `tillatna_parametrar` and a value inside its bounds; the system
prompt asks for the JSON object `{"forklaring", "parameter",
"nytt_varde"}`, which is stored as structured data. `[DATA]` is the entry
(with `teststeg` for a profile test), the outcome
(candidate status, rejection reason, evidence level, per-symbol metrics,
rule pass rates) and the allow-listed parameters the strategy has, with
their current values and bounds
(`backend/app/services/research_ai_proposals.py`). The cost is recorded in
`ai_usage` (`research:proposal`). The answer is stored in the entry as
`ai_proposal` and in `research_ai_proposals` (migration 093) with the
entry's experiment ids: `status = proposed` for one valid change, `invalid`
(explanation kept, not approvable) for anything outside the allow-list or
its bounds. A missing key, a blocked budget or a provider error is recorded
as `ai_proposal.status = unavailable` and never changes the entry's
outcome.

**Allow-list** (`backend/app/services/research_parameter_overrides.py`,
`research-parameter-overrides-v1`): `stop_min_distance_atr` (0.3–3),
`stop_max_distance_atr` (0.5–6), `stop_buffer_atr` (0–2) for
`structure-20-atr-research-v1`; `atr_stop_multiple` (0.5–6) for
`atr-entry-risk-v1`; `trail_atr_multiple` (0.5–8) and `trail_activation_r`
(0–5) for an ATR trail; `max_hold_days` (1–120); `volume_ratio_min`
(0.5–3) when the strategy has one `volume_ratio_20` entry rule. A parameter
the strategy does not use, or a minimum stop distance above the maximum,
fails closed.

**Approval and rerun.** The Research Hub shows a job's proposal;
"Godkänn förslag och kör igen" calls
`POST /v1/research/proposals/{id}/approve` (409 unless `proposed`). It never
runs anything. For a **profile test** it appends, at once, one `pending`
entry on the profile's **next test step** (step 0 → 1 → 2) with
`parameter_overrides` (the parent's overrides plus the approved change),
`parent_id` and `proposal_id`, and marks the proposal `queued` with the new
entry id; on the last step there is no unused period, so the approve is
refused (409) and the button is not shown. If the API cannot write the
queue, the proposal stays `approved` and the next `run` queues it the same
way. For a **free-form operator entry** the next `run` turns the approved
proposal into an entry (`<parent>-ai<n>`) on the next unused period of the
same length (starting the day after the parent's end; only when that period
would not be complete before today is the parent's period reused, recorded
as `period_reused: true`). Both paths use
`research_ai_proposals.rerun_entry` and queue a proposal once. The entry passes
`RESEARCH_PARAMETER_OVERRIDES` to the runner, whose candidate selection
(`run_breakout_trend_candidates._selected`, shared by all five runners)
builds a **derived candidate**: the frozen candidate with the change, its
own fingerprint and id and the overrides in its provenance. The frozen spec,
its candidate, checkpoints and experiments are unchanged; the derived
candidate is validated, reported and persisted like any other. Without the
variable the runners build exactly the frozen candidates as before.

**Migration 093 (`093_research_ai_proposals.sql`):** `research_ai_proposals`
(queue entry id unique, family, spec, symbols, period, earlier overrides,
experiment ids, status `proposed`/`invalid`/`approved`/`queued`,
explanation, parameter, current and proposed value, provider, model,
tokens, cost, approval and queue timestamps, rerun entry id). The API's
approve endpoint and the Research Hub cards read it, and the robot writes
it, so apply it before moving the API or enabling the timer.

### Research test profiles and the semi-automatic test loop

**Status:** implemented 2026-10-21 (#367), tested in CI and against a local
PostgreSQL. **Deployed on the VPS on 2026-10-21:** API on `b1c6b22` through
Deploy VPS `deploy-api` (`API_RELEASE_VERIFIED b1c6b223…`, rollback
`702a653e`), then on `78ef98f` with "Kör igen" and "Ta bort" (#369, Deploy
VPS run 21, green), nightly timer on the same release (see "Nightly run"
above). The failed pre-profile entry `breakout-trend-v2-1h-v2-2020-2021-btc`
was removed from the queue by the operator. **Verified on the VPS on
2026-10-21 on `78ef98f`:** two step-0 tests started from the Research Hub
(`breakout-trend-v2-btc-usd-s0`, `mean-reversion-btc-usd-s0`, BTC/USD,
2020-01-01..2021-12-31) ran through `tradingcenter-research-orchestrator.service`
at 14:21 (a run outside the 02:00 schedule; `entries_run=2`, about 5.5
minutes) with create, validate, report, diagnose and persist; both ended
`rejected` with `proposed_verdict=TESTED_NOT_SUPPORTED` and a stored
DeepSeek proposal (`ai_proposal=proposed`). A run triggered by the 02:00
timer and an approved next-step rerun are not yet verified. Research only; no PAPER, Risk Guard, v3, Champion or LIVE
authority.

The backend owns the test rules, so a wrong combination of strategy,
timeframe and period cannot be queued from the UI, and a parameter change
is only ever proven on data it was not derived from
(`backend/app/services/research_test_profiles.py`, `research-test-profiles-v1`).

**Retired profiles (2026-10-26).** The queue validates every stored entry
against its profile, so a profile that has stored tests is never deleted
from `PROFILES`: deleting one made the whole queue unreadable (every
`/v1/research/queue` request answered 503 on `7d7e459a`). Such a profile
gets `retired: True` (`is_retired_profile`): `describe_profiles` hides it
from the picker, `profile_entry` and `validation_batch_entries` refuse any
new test for it (`ResearchProfileError`), and its stored tests load and show
as before (`backend/tests/test_retired_research_profiles.py`).

**Test steps** (legacy; superseded for new tests by "Research Validation
v2: validation batches and generations" below): step 0 in-sample
2020-01-01 – 2021-12-31, step 1 out-of-sample 2022-01-01 – 2023-12-31,
step 2 out-of-sample 2024-01-01 – 2026-06-30. Entries queued before
Validation v2 keep this model: an approved AI proposal is tested on the
next step only; after step 2 there is no rerun. A new test (Research Hub,
`add --profile`, the autopilot) is a validation batch instead.

**Profiles** (profile → frozen candidate, timeframe, replay cadence;
symbols BTC/USD, ETH/USD, XRP/USD, DOGE/USD each):

| Profile | Lineage, spec | Timeframe | `INTELLIGENCE_POLL_SECONDS` |
|---|---|---|---|
| `breakout-trend-v2` | `breakout-trend-v2-1h` v2 | 1h | 3600 (every closed 1h candle) |
| `trend-following` | `trend-following-1d` v3 | 1d | 900 (as the validated v3 runs) |
| `mean-reversion` | `mean-reversion-60m` v6 | 1h | 900 (v6 sets a 15-minute research cadence) |

A profile entry carries `profile` and `step`, and `research_queue.validate_entry`
refuses it unless family, spec, period, poll and symbols are exactly the
profile's; the robot also refuses it (`failed`) when the resolved
candidate's signal timeframe is not the profile's. Free-form entries from
the operator's `add --id …` keep working unchanged.

**Strategy Lab profiles** (2026-10-21; API and Test-Robot on `ae79b4f` on the VPS since 2026-10-21). Every timeframe of
a built Strategy Lab strategy is a profile with key
`strategy-lab-<12 hex>-v<n>-<timeframe>` (`lab_profile`,
`parse_lab_profile_key`): the key encodes family, spec and timeframe, and
the cadence follows from the timeframe (`lab_poll_seconds`: every closed
candle up to 1h, at most hourly above, never below 900 s), so the queue
validates a lab entry without a database. `GET /v1/research/profiles` lists
them after the fixed profiles (`source: strategy_lab`, `steps[2].holdout`);
`POST /v1/research/queue` resolves the symbols from the stored build; the
robot checks the proposal is still `ready_for_test` and the symbol belongs
to it, and runs `scripts/run_strategy_lab_candidates.py`, which loads the
frozen candidate from `strategy_candidates` and reuses the step 5b commands.
The robot refuses an entry whose candidate signal timeframe is not the
profile's (`check_profile_timeframe`). For a lab candidate that timeframe is
the lowest rule timeframe (`_resolve_lab_runner`), not the first entry rule:
confirmation rules must lie above the signal timeframe and the compiler keeps
the spec's rule order, so a 4h filter may come first. Until 2026-10-24 the
robot read the first rule and refused such a strategy before any window
(`candidate signal timeframe 240 is not profile …-v1-1h's 60`).
On a lab profile step 2 is the holdout (discovery may not read that period;
whether a result on it is unseen by the strategy chain is its evidence
status, `research_evidence_status`, never "independent"). A 1m lab profile
uses the short 1m steps (`TEST_STEPS_1M`) and carries its walk-forward
windows in the entry (`walk_forward`), which the robot passes to the runner
as `RESEARCH_WALK_FORWARD_*`.
`POST /v1/research/queue/{id}/next-step` ("Testa nästa period") appends the
unchanged spec on the next step once per completed or rejected lab entry;
the fixed profiles still advance only through an approved AI proposal.
Every queue result now also stores `costs` (fee and slippage bps per side).
See `docs/strategy-lab-ai-discovery.md`.

**Pre-run data check** (`backend/app/services/research_data_check.py`,
`data-check-v1`). Before validating an entry the robot reads
`historical_candles` (exchange `MARKET_DATA_PROVIDER`) for every symbol and
every timeframe the genome needs (a synthesized research timeframe on its
source): the first candle at most one day (or two candles) after the period
start, the last one at most that long before its end, and at least 90 % of
the expected candles. Otherwise the entry becomes
`skipped_insufficient_data` with `data_check` (`missing`, e.g.
`DOGE/USD 1440m: no_candles`), the reason is logged and the run continues
with the next entry; nothing is raised. A skipped test can be queued again
once the data exists.

**Queue API** (Research Hub; it only writes the queue, the nightly robot or
the "Kör nu" service runs every test):

- `GET /v1/research/profiles`: the profiles with timeframe, symbols and steps.
- `GET /v1/research/queue`: one job per entry, newest first, with status,
  step, period, result (trades, net PnL, evidence level, rejection reason),
  missing data, the strategy's human name and the AI proposal with its
  approval state from `research_ai_proposals` (`can_approve` only for a
  `proposed` proposal with a next step).
- `POST /v1/research/queue` `{"profile", "symbol"}`: appends a validation
  batch (Research Validation v2; 409 when a generation-0 test of that
  profile and symbol is already pending, running, completed or rejected;
  400 for an unknown profile or symbol).
- `POST /v1/research/proposals/{id}/decline`: declines a batch proposal.
- `POST /v1/research/proposals/{id}/approve`: see "Approval and rerun".
- `POST /v1/research/queue/{id}/reset` ("Kör igen"): a `failed` or
  `skipped_insufficient_data` job back to `pending` (409 for any other
  status, 404 for an unknown id).
- `DELETE /v1/research/queue/{id}` ("Ta bort"): removes a `pending`, `failed`
  or `skipped_insufficient_data` job. Running, completed and rejected jobs
  cannot be removed; they are the record of what was tested. The robot skips
  an entry removed before or while it ran and continues. The dashboard no
  longer calls it (the API's CORS allows only GET and POST); its "Ta bort"
  uses the audited `POST …/delete` below.
- `POST /v1/research/queue/{id}/delete` (operator deletion, docs/deletion.md):
  every job carries `deletion` (`{allowed, reason}`); besides pending,
  failed and skipped jobs it also deletes a `completed` or `rejected` test
  when no later step or rerun has it as parent and its candidate is not
  protected (in validation, validated, Challenger, Champion), re-checked
  under the queue lock, and writes one `operator_deletions` row. Running
  jobs answer 409 `running`. No candidate or experiment row is deleted.
- `POST /v1/research/queue/{id}/run-now` ("Kör nu"): marks a `pending` job
  (`can_run_now`, `run_now_requested_at` in the job) and writes the run-now
  request file (409 for any other status, 404 for an unknown id;
  idempotent while the job waits). See the "Kör nu" (run now) paragraph above.

The API and the robot both run as `andre` and share the queue file through
the same locks; the path is `RESEARCH_ORCHESTRATOR_QUEUE_PATH` (default
`/var/lib/tradingcenter/research-orchestrator/queue.json`).

```bash
$PY scripts/run_research_orchestrator.py --queue $Q add --profile breakout-trend-v2 --symbol BTC/USD   # a validation batch, same as "Starta test"
```

**Tests.** `backend/tests/test_research_test_profiles.py` (steps, every
profile resolves to its candidate and timeframe, tampered entries fail,
next step and last step, data-check rules and a PostgreSQL read, the run
skipping an entry without data and continuing, queue jobs, API start and
approve).

### Research Validation v2: validation batches and generations

**Status:** implemented 2026-10-22 (#401, CI fix #402). **Deployed on the
VPS on 2026-10-22:** migration 103 through Deploy VPS `migrate`
(`MIGRATE_OK 447c5db…`), API on `447c5db` through `deploy-api`
(`API_RELEASE_VERIFIED 447c5db…`, rollback `ce10b2c`); the Test-Robot,
"Kör nu" and the Strategy Lab discovery services pinned to the same release
with `deploy/setup-research-orchestrator.sh 447c5db…` (all three
`WorkingDirectory` and `PYTHONPATH` on
`/opt/tradingcenter/releases/447c5db…/backend`; timers active, next test run
09:00, next discovery 12:00). No batch has run against production data
yet. Research only; no PAPER, Risk Guard, Champion, promotion or LIVE
authority.

A new research test is no longer one step but a **validation batch**: one
frozen strategy version run on chronological **evaluation blocks**, all
automatically and in order, before any AI looks at it.

**Blocks** (`research_test_profiles.VALIDATION_BLOCKS`, calendar quarters,
together 2020-01-01 – 2026-06-30 without gaps or overlap):

| Block | Kind | Period |
|---|---|---|
| 1 | development | 2020-01-01 – 2021-03-31 |
| 2 | development | 2021-04-01 – 2022-06-30 |
| 3 | validation | 2022-07-01 – 2023-09-30 |
| 4 | validation | 2023-10-01 – 2024-12-31 |
| 5 | holdout (locked) | 2025-01-01 – 2026-06-30 |

1m strategies keep their three verified short periods as blocks
(`VALIDATION_BLOCKS_1M`: 2023-09/10 development, 2023-11/12 validation,
2024-01/02 holdout) with the short 1m windows; no 1m range was added.

**Blocks are not walk-forward windows.** Each block entry validates with
`walk_forward.anchor = "test_start"` (`RESEARCH_WALK_FORWARD_ANCHOR`, new
setting, default `train` for every other caller): its internal walk-forward
test windows (90 days, 1-day purge, 7-day embargo) tile the block itself
instead of starting `train_days` after it, and every window loads its
indicator warmup from the real history before its test start. The
validation end date is the day after the block (exclusive), so contiguous
blocks leave no day out. The train span stays reserved and unevaluated, as
before. A 456-day block gets four 90-day windows (about 79 % of the block
tested; `tested_share` is shown per block), the holdout five. The anchor is
part of the checkpoint fingerprint only when it is not the default, so
existing checkpoints stay valid and an interrupted block resumes from its
own checkpoints.

**One verdict over the blocks.** A finished block is always `completed`:
its own challenger gate (a few windows) is stored as `result.block_gate`
and is never the verdict. Every walk-forward window is an independent
fresh-capital test with its own warmup, so the union of the development
blocks' windows is exactly one continuous validation grouped by block. The
batch verdict is the **unchanged** challenger gate
(`research_validation.challenger_eligibility`, same version, symbol mode and
thresholds) over those windows (`research_validation_batches.combined_gate`).
The runner's `validate` output now carries minimal per-window rows
(`windows`) that the robot stores in the block result. No threshold was
lowered; a single block never fails for having few windows.

**Candidate validation is frozen once promoted; Test-Robot runs stay off the
candidate (2026-10-24).** Until 2026-10-24 the runner's `validate` and
`persist` wrote every Test-Robot run onto `strategy_candidates.status` and
`validation_summary`: the last legacy step or block won, so a generation-0
batch left its holdout block (block 5) as the candidate's status, and a
2020–2021 legacy step on BTC/USD rewrote Challenger "Isak Jonsson"
(`trend-following-1d`, promoted on 2026-10-20 over 2019–2026) to `rejected`.
Now:

- The robot sets `RESEARCH_RUN_SUMMARY_FILE` to
  `<run dir>/validation_summary.json` for each entry
  (`run_research_orchestrator.run_entry`, never inherited). With it the
  runner (`run_breakout_trend_candidates._record_validation` /
  `_with_run_summary`, reused by the trend-following, multi-factor and
  Strategy Lab runners) stores the entry's status and summary in that file
  and `report`, `diagnose` and `persist` read them from there; the candidate
  row is not written. Without a `validate` in the same run they fail closed.
  The queue entry, `research_experiments` and the batch verdict are
  unchanged. A plain `validate` run outside the robot still writes the row.
- A candidate tested only by the robot therefore keeps the status `create`
  gave it (`draft`); its results are its batches and experiments.
- `update_strategy_candidate_validation` never rewrites a candidate that is
  `challenger` or `promoted` or has a `challengers` or `strategy_versions`
  row: it raises `CandidateValidationFrozen` (fail closed) and leaves the
  row as it was. Promotion Gate already reads the frozen
  `strategy_versions.provenance.candidate_validation_summary`.
- Rows overwritten before the change: `backend/scripts/restore_promoted_candidate_validation.py`
  (`app/services/candidate_validation_restore.py`). Dry run by default: one
  decision per candidate with a Strategy Version. Only a candidate with a
  Challenger and a frozen `provenance.candidate_validation_summary` is
  restored, to `challenger` with that summary; the replaced status and
  summary are kept under `validation_summary.restored` (operator, reason,
  time, Strategy Version). Others are skipped (`no_challenger`,
  `no_frozen_validation_summary`, `already_intact`). `--operator-approved
  --operator <id> --reason "..."` writes all restores in one transaction and
  only for rows unchanged since they were read. It changes no Challenger,
  Strategy Version, PAPER Shadow, Risk Guard or LIVE state. Robot-only
  candidates without a Challenger (a generation-0 holdout status such as
  "Kerstin Nyström") are not touched by it.

Development evidence (`classify_development`): `passed` / `failed` (the
gate), or insufficient evidence — `insufficient_data` (a block skipped for
missing candles, or less than half a block tested), `insufficient_trades`
(fewer than `RESEARCH_CHALLENGER_MIN_TRADES`, or a gate that failed only on
its sample checks) and `gate_unavailable` (a block without stored windows;
no verdict is guessed). A block the validation refused before any window
(an invalid spec, a missing feature) makes the batch `blocked` with that
reason. Too few trades or missing data is never shown as an unprofitable
strategy.

**Order and resume** (`scripts/run_research_orchestrator.py`). A block runs
only when every earlier block of its batch is terminal (completed, rejected
or skipped for missing data); a failed block holds the rest, so the
holdout always runs last. A block left `running` (orphaned) or interrupted
by a stop goes back to `pending` at most `MAX_AUTO_RESUMES` (2) times and
reuses its checkpoints; any other failure stays failed for "Kör igen".
"Kör nu" marks every pending block of the batch; "Ta bort" is shown only
while no block has a result and uses the operator deletion below; operator deletion (docs/deletion.md)
removes a finished batch as a whole when no later generation depends on it
and none of its candidates is protected.

**Generations.** Generation 0 is the original strategy on every block.
After the whole run (generation 0: all blocks; generation 1+: the
development blocks) the robot makes **one** `research_proposal` analysis
(DeepSeek Flash) of the development blocks only
(`research_validation_batches.analysis_payload`: per block and together —
trades, net result, fees and slippage, drawdown, window Sharpe, regimes,
exit reasons — the evidence classification, the parent comparison, the
versions the lineage already tested or was offered, and the allow-listed
parameters with bounds). The answer explains why the strategy works or
fails and may contain up to `RESEARCH_AI_PROPOSAL_MAX_PER_ANALYSIS` (3)
separate changes, each one allow-listed parameter with its own rationale.
`validate_proposals` refuses a change outside the allow-list or bounds, one
that changes nothing, and one that repeats a version the lineage already
tested or was offered (or another change of the same answer). Each change
is a `research_ai_proposals` row (migration 103: `batch_id`,
`proposal_index`, `generation`, `lineage_root`, `resulting_overrides`,
`variants_tested`, `invalid_reason`, status `declined`). The analysis is
stored once per batch (`batch_analysis` on its first block entry); a failed
call is retried at most twice; with the flag off or after
`RESEARCH_AI_PROPOSAL_MAX_ANALYSES_PER_DAY` (12) analyses in 24 hours it is
deferred, not lost. The robot never acts on a proposal.
Until 2026-10-24 the 700-token cap cut this whole-batch answer off mid-JSON;
the analysis was then stored as `completed` with the raw JSON as its
explanation and no risks. Now an answer that is not a complete JSON object
or ends with `finish_reason=length` fails closed (`unavailable`, retried
within the usual two attempts), and a stored analysis of that cut-off shape
(`cut_off_analysis`: `completed`, explanation starting with `{`, no risks)
gets one more attempt within the daily budget.

The operator approves (`POST /v1/research/proposals/{id}/approve`) or
declines (`POST /v1/research/proposals/{id}/decline`) each proposal. An
approval appends the next generation: a derived, frozen version
(`research_parameter_overrides.derive_candidate`, cumulative overrides,
own fingerprint and id) on the development blocks only, linked to its
parent (`parent_batch_id`, `lineage_root`, `proposal_id`). There is no
generation limit and no limit on the number of improvements over time;
what is bounded is concurrency (at most one waiting or running batch per
lineage, `MAX_ACTIVE_BATCHES_PER_LINEAGE`; a further approval answers 409
until it finished), cost (one analysis per batch, the daily cap, the flag)
and repetition (idempotent per proposal, no repeated versions). The
research-only Strategy Lab autopilot does not approve these proposals.

**A variant on the other standard symbol** ("Testa på <symbol>", operator
decision 2026-10-25). An approved variant runs only on the symbol whose
analysis proposed it, and "Starta test" always queues the original, so a
variant could never pass on both BTC/USD and ETH/USD, which "Kör full
validering" requires. `POST /v1/research/queue/batches/{batch_id}/test-on-symbol`
(`{"symbol": …}`, `research_hub_queue.add_variant_symbol_test`) queues the
same frozen version (profile, spec, cumulative overrides) on another
standard symbol of the profile, as a child of that symbol's original
(generation 0) test, with the **source batch's generation**, on the
development blocks only (generation 1+ never runs the holdout). The derived
candidate's id comes from the base candidate and the overrides, never the
symbol, so the robot reports the same candidate on both symbols and
`full_candidate_validation.candidate_batches` finds both as its newest
generation. The entries carry `added_by = research-hub-variant-symbol`,
`variant_of_batch_id` and `variant_of_proposal_id`, never `proposal_id`
(which marks a batch an approval queued). It is refused (409, codes in
`VARIANT_SYMBOL_REFUSALS`, shown translated before the click through each
batch's `variant_symbols` in `GET /v1/research/queue`) for a batch that is
not a variant, an archived variant, a symbol outside the profile's standard
symbols or the variant's own, a version already tested on that symbol, a
symbol whose original was never tested ("Starta test" first), and while
another batch of that symbol's lineage waits or runs. The robot analyses the
new batch like any generation (one analysis, the daily cap). No gate, block
or PAPER rule changes; a strategy PAPER cannot run (for example a
`system_hypothesis` one) still gets no full validation.

**Comparison with the parent** (`compare_generations`): every development
block through `strategy_comparison.compare` (identical symbol, timeframe,
period, fees, slippage, window capital and length, data source), then the
development totals. `improved` needs a higher net result and mean window
return without a deeper drawdown; `worse`, `mixed`, `insufficient_evidence`
or `not_comparable` (with the reasons) otherwise. `needs_verification` is
always true: the development blocks were used to choose the change.

**Holdout protection.** Block 5 runs once, for generation 0, and its result
is shown (`holdout.used_for_ai = false`) but never sent to an AI, Research
Learning, discovery or a comparison. Generation 1+ cannot run it (the queue
refuses such an entry). A generation-0 batch leaves the holdout out when
its strategy chain (`research_evidence_status`: the Strategy Lab idea, else
the strategy family) already has a holdout look (`holdout_skipped`), so the
holdout is not reused to pick a winner across symbols or related
strategies. `holdout_exposure` counts the lineage's holdout runs and every
evidence status follows `entry_is_holdout` (the holdout of the entry's own
timeframe). Fixed profiles explicitly marked `development_only=True` (the 4h
Multi-factor A v2 and its post-holdout v3 isolated hypotheses) suppress
block 5 even in generation 0. `validation_batch_entries` and
`validate_profile_entry` both enforce this; manually constructing a
block-5 entry cannot bypass it. The one *already completed* 2026-10-22
BTC/USD Multi-factor A 4h baseline block-5 record is readable via a narrow
archival exception (known ID, generation 0, completed status and pre-policy
timestamps). It cannot be reset, requeued, rerun or newly created. This
prevents existing Research Hub queue data from failing validation after a
new development-only rule is deployed. This is separate from the existing
same-family `chain_saw_holdout` guard, which does not by itself detect
related lineages with different family names.

Final verification needs data no selection has used, or
forward PAPER shadow; it is not part of this change.

**Selection bias.** `variants_tested` counts the frozen versions of the
lineage that finished the development blocks; it is shown in the Research
Hub, sent to the AI and stored with each proposal for a later
selection-bias control.

**Research Learning and discovery.** A batch is learned from once, as
`<batch_id>:development` (the development blocks together); single blocks
and the holdout are never learned from. Discovery reads data up to the end
of block 4 (2024-12-31) and no holdout result (`holdout-filter-v3`; runs
recorded with v2 stay verified because v2 was stricter).

**Legacy entries.** Queue entries from before this change keep the step
model (`TEST_STEPS`, `validation_model` absent) and its per-entry proposals;
the legacy step 2 (2024-01-01 – 2026-06-30) still counts as a holdout look.

**API.** `GET /v1/research/queue` returns `jobs` (unchanged, plus `batch_id`,
`block`, `generation`, `lineage_root`, `parent_batch_id`) and `batches`
(`research_hub_queue.queue_batches`: blocks with progress and results,
development total, gate and evidence, holdout, parent comparison, lineage
history, tested variants, holdout exposure, and the analysis with its
proposals once the batch finished). `POST /v1/research/queue` appends a
batch. Code: `research_test_profiles.py`, `research_validation_batches.py`,
`research_hub_queue.py`, `research_ai_proposals.py`,
`scripts/run_research_orchestrator.py`; tests:
`backend/tests/test_research_validation_v2.py`.

**Deploy order.** Apply migration 103 before the API or the robot runs
this code (`--apply-explicit 103_research_validation_batches.sql
--acknowledge-legacy-ledger`): the proposal queries use its columns and the
new unique key.

### Research risk analysis: CVaR, liquidity stress and regime performance

**Status:** implemented 2026-10-22 (#408, merged as `def9e8e`); verified
by unit, API-shape and frontend model tests and a rendered preview with
synthetic data only. **API deployed on the VPS on 2026-10-22** through Deploy
VPS `deploy-api` run 70 (`API_RELEASE_VERIFIED`/`DEPLOY_API_OK def9e8e…`,
rollback `1a1c17d`, workers unchanged), and the Test-Robot the same day
with `setup-research-orchestrator.sh def9e8e…`: the test, run-now and
discovery services run from
`/opt/tradingcenter/releases/def9e8e…/backend` (`WorkingDirectory`,
`PYTHONPATH`, `ExecStart`), both timers active. **Backfill and v2 (#412,
`e7c6c6e`):** API on `e7c6c6e` (Deploy VPS run 73 `DEPLOY_API_OK e7c6c6e…`,
rollback `e89d018`), and the Test-Robot the same day with
`setup-research-orchestrator.sh e7c6c6e…` (test, run-now and discovery
services on `/opt/tradingcenter/releases/e7c6c6e…/backend`, both timers
active), so new blocks get v2 analyses from `diagnose`. **Backfill applied on the VPS on 2026-10-22** from
`/opt/tradingcenter/releases/e7c6c6e…/backend` for batch
`strategy-lab-9266fe1fd179-v1-1h-btc-usd-g0` (BTC/USD, 1h, generation 0):
dry-run first (5 of 5 blocks `ready`, 0 refused; 93 + 57 + 66 + 80 + 90 =
386 trades, all with a point-in-time regime; base interval and entry
timeframe 60m; 1 + 5 + 1 + 6 + 9 = 22 missing 60m candles, none at a
day-end mark or a fill; development blocks 1–4 combined, holdout not;
combined CVaR `ok`: VaR 95 % 0.83 %, CVaR 95 % 1.10 % daily loss; stress
`ok`, worst scenario `combined_severe`; regime `transition` negative
evidence over 131 trades, `range` and `low_volatility` insufficient), then
`--apply` (`written=5 conflicts=0`, backup
`queue.json.risk-backfill-20261022T092832Z.bak`); a second run wrote
nothing (`computed=0 written=0 backup=None`). The batch AI analysis
stayed `completed` and was not re-run. Blocks that finish later get the
analysis from the robot's `diagnose`. No migration. Research only; no PAPER, Risk
Guard, Champion, promotion or LIVE authority, and no extra AI call.

Three deterministic analyses of a finished test
(`backend/app/services/research_risk_analysis.py`,
`research-risk-analysis-v2` since the backfill, see "Data gaps" and
"Backfill" below). They reuse what already exists and never run
a backtest: the full walk-forward window results in
`research_validation_checkpoints` (every trade with fills, fees, slippage
and its decision-time regime) and the historical candles the `diagnose`
step already loads.

**Relation to the robustness reports** (`docs/research-robustness.md`,
Volatility Intelligence and Monte Carlo Stress Testing v1). They are
separate and complementary: Monte Carlo re-orders and re-sizes the stored
trade outcomes (path risk, cost and degraded-market multipliers) per
experiment; this analysis gives the time-based daily CVaR, the execution
side of costs (spread, slippage, fees, partial and skipped fills on candle
volume) and the per-batch, development-only regime evidence the batch AI
and the Strategy Advisor read. Volatility Intelligence groups trades by
realized-volatility state; Regime Performance by the decision-time
six-state `primary_regime`. Both learnings are recorded side by side.

**Where it runs.** `_trade_diagnosis_for` (step 5b runner, shared by all
five runners and the v2 runner's own `diagnose`) calls `analyze_block`
with the checkpointed windows and the candles of the backtest's base
interval (`validation_summary.per_symbol[symbol].base_interval_minutes`,
loaded with `load_research_timeframe_candles` when it differs from the
signal timeframe, so synthesized timeframes use the shared synthesis). The
result is the `research_analysis` key of the diagnose row (so `persist`
stores it in the experiment's `summary.diagnosis`); the robot copies it per
symbol into the queue result (`result.research_analysis`, current run only).
A failure is stored as `{"status": "unavailable", "reason"}` and never
changes the test outcome. Per block it stores the daily returns (integers in
parts per million, about 2.5 KB a block), the stress sums per scenario and
the per-regime sums, so blocks add up exactly.

**Combined per batch** (`research_validation_batches.development_analysis`
→ `research_risk_analysis.combine_blocks`): the development blocks only
(1–4; 1m: its development and validation blocks). `combine_blocks` raises on
a holdout block, so the holdout cannot reach an AI, a learning, a comparison
or a ranking through it. A finished block without an analysis is reported
in `missing_blocks` and makes the result `insufficient_evidence`, never a
guess. `batch_summary` shows it as `development.analysis` only once
`analysis_ready` (generation 0: all five blocks; generation 1+: its four
development blocks) — the same moment the batch AI may analyse.

**CVaR / Expected Shortfall.** Observation: the daily mark-to-market
return of the window equity after fees and slippage (each window starts
with its fresh capital, an open position is marked at the last closed
candle of the UTC day minus its entry fee, a closed trade counts with its
recorded net P&L). Trade results are a different distribution and are not
mixed in. Historical simulation at 95 %: the tail is the worst
`ceil(0.05 n)` days, VaR the best of them, CVaR their mean, both as
positive daily loss percentages. `insufficient_evidence` (figures `null`,
reasons listed) below 250 days, 10 tail days, 60 days with a position, 200
effective observations (`n (1-ρ1)/(1+ρ1)` with the lag-1 autocorrelation,
because multi-day holds make days dependent) or when the tail is mostly flat
days. With sufficient evidence a 90 % moving-block bootstrap interval
(500 resamples, fixed seed, block length max(n^(1/3), mean holding days))
is added. `is_safety_rating` is always false: a favourable CVaR never
classifies a strategy as safe, and no UI text calls one safe.

**Data gaps (v2).** A gap in the candles is reported and never filled.
Per block `data_quality` counts the missing candles on the base interval's
UTC grid inside the windows, the position days whose day-end mark has no
candle of its own (`stale_mark_days`: the last close is older than one
interval; `unmarked_open_days`: no close at all, marked at the entry fill)
and the fills whose candle is missing (`fill_candles_missing`). When gap
marks exceed 1 % of the days with a position (`MAX_MARK_GAP_SHARE`) the
CVaR is `insufficient_evidence` with `mark_to_market_data_gaps`. A fill
candle without volume is looked up exactly (the candle closing at the fill
time, as the backtest fills; another candle's volume is never borrowed);
a volume scenario with such a trade is `insufficient_evidence`
(`fill_volume_missing_for_<n>_trades`), has no `edge_survives` and is never
the worst scenario. Blocks analysed with v1 carry no gap counts and are
listed as `data_quality.unknown_blocks`.

**Liquidity stress.** Each trade is re-priced with its own recorded costs
(slippage per side from its fills, the fee rate from its fees) plus the
scenario's simulated assumptions; the quantity is kept (first-order stress)
and the recorded net P&L stays the exact baseline (only the delta is
simulated). Thinner liquidity uses the backtest's own model
(`historical_liquidity.limit_fill_to_candle_liquidity`, the window's
`max_volume_participation_pct`) on a reduced candle volume: an entry is
filled in part, or not taken below `min_fill_fraction`; a non-protective
exit remainder pays `unfilled_exit_penalty_bps` (protective exits are not
volume-capped, as in the backtest). There is no historical order book, so
"order book" degradation is simulated on candle volume. Defaults
(`DEFAULT_STRESS_SCENARIOS`): `wider_spread` (+10 bps), `higher_slippage`
(×3), `higher_fees` (×2), `thin_order_book` (volume ×0.25, +25 bps exit
remainder), `partial_fills` (volume ×0.05, min fill 0.25, +50 bps),
`combined_severe` (+20 bps, slippage ×2, fees ×1.5, volume ×0.25, +50 bps).
`RESEARCH_LIQUIDITY_STRESS_SCENARIOS` (JSON list, validated at startup:
known fields, bounds, unique names) replaces them. Per scenario: executable,
partial and skipped trades, net P&L and its change against the normal
backtest, execution costs, mean window return and the daily mark-to-market
drawdown; `edge_survives` only when the normal result is positive. Fewer
than 10 trades is `insufficient_evidence`. The stress never changes a
strategy.

**Regime performance.** Each trade belongs to the regime of its entry
decision (`entry_market_regime.primary_regime` from
`market_regime.classify_point_in_time_regime`, which reads snapshots built
from candles closed before the decision; a test changes every later candle
and checks the label is unchanged). A label without `point_in_time_only` is
`unverified` and never evidence; the retrospective window labels
(`classify_test_window_regime`) are not used here. Per regime: trades, net
P&L after costs, costs, mean trade return with its t-statistic, win rate,
windows with trades and the share of them positive, the worst within-window
drawdown, and the net result of the earlier (development) and later
(validation) blocks. `positive_evidence` needs ≥ 20 trades in ≥ 2 windows,
t ≥ 1.645, a positive net result, ≥ half of the windows positive and both
block halves positive with ≥ 5 trades each; `negative_evidence` needs
t ≤ −1.645 and a negative net result; otherwise `no_clear_edge` or
`insufficient_evidence` with the reasons. Only positive evidence lists a
regime under `best`; insufficient evidence never becomes a recommendation.
Blocks 1–4 were seen by the strategy chain, so every result carries
`independent_validation: false`; final verification still needs unseen
data or forward PAPER Shadow.

**Comparison of generations.** `compare_generations` adds `analyses`
(`compare_analyses`): CVaR (only when both are sufficient), the stress net
P&L per scenario and the regime evidence of child and parent on the same
blocks, `needs_verification: true`.

**Batch AI analysis** (`research-batch-proposal-v2`). `analysis_payload`
adds `analyses` (`ai_summary`: statuses, figures and evidence classes, no
raw observations, about 2.5 KB). The prompt asks the AI to list the risks it
sees (`risker`) and, per change, which analyses it rests on (`analyser`:
risk, likviditet, regim, resultat). `ground_citations` keeps only citations
of analyses with sufficient evidence (`usable_analyses`); the others are
stored as `unsupported_analyses`. The stored `batch_analysis` gets
`analysis_basis` (status of each analysis when the AI read it), `risks` and
per proposal `analyses_used`. Still one call per batch, the same budget and
flag; the order (no proposal before every planned block finished, the next
generation tested through its whole planned flow before it is analysed, no
limit on generations) is unchanged.

**Research Learning.** `development_entry` carries the combined analysis;
`strategy_lab_learning.analyze_entry` records `analysis.research_analyses`
(risk, worst stress scenario, regimes with positive/negative/insufficient
evidence) and the problems `edge_disappears_under_liquidity_stress` and
`loses_in_regime:<regime>`; discovery's T items carry
`regimes_positive_evidence`, `regimes_negative_evidence`, `cvar_95_pct`
(only when sufficient) and `edge_survives_liquidity_stress`.

**Strategy Advisor.** `agent_advisor_repository` reads the Test-Robot queue
(`RESEARCH_ORCHESTRATOR_QUEUE_PATH`) into
`evidence.research_strategy_analyses`
(`research_validation_batches.research_strategy_profiles`: per lineage its
latest batch with a finished analysis, plus per-regime rankings that only
compare batches with identical symbol, timeframe, development period and
costs). It is not a report section: an unreadable queue gives
`available: false` and never makes the PAPER diagnosis `INCOMPLETE`. The
report returns it as `research_strategy_analyses` and adds one INFO
finding `research_regime_profile` per strategy (at most six; category
research), which the AI synthesis sees like any finding (no extra call). The
code is in `EXCLUDED_CODES`, so it never becomes an advisor issue.

**API (backward-compatible additions).** `GET /v1/research/queue`:
`batches[].development.analysis`, `batches[].parent_comparison.analyses`,
`batches[].analysis.{analysis_basis, risks, proposals[].analyses_used}`.
`GET /v1/strategy-lab/proposals`: `proposals[].tests.validation_analyses`
(per batch: generation, progress, `analysis_ready`, the analysis, the parent
comparison and what the AI cited) and `tests[].learning.research_analyses`.
`GET /v1/advisor/report`: `research_strategy_analyses`.

**Dashboard.** `app/dashboard/research-analysis.tsx` (panels) and
`research-analysis-model.ts` (pure mapping, `npm test`): the Research Hub
popup shows "Validation analysis" (Risk Analysis with VaR/CVaR 95 %, the
interval and the daily return histogram with its 5 % tail; Liquidity Stress
Testing as a table of normal against stressed results; Regime Performance
with net P&L, drawdown, trades, stability and the reasons), the
original-vs-improved comparison under the parent comparison, and "Risks
identified by AI" and "Based on: …" under the AI analysis. Strategy Lab
shows the same per tested version ("Validation analysis (n)") once every
planned test window finished, otherwise "Shown when all N planned test
windows are finished". The Strategy Advisor shows "Research strategies by
market regime" (best and worst regimes with why, tail risk, liquidity, the
AI's risks and proposal basis, comparable strategies per regime). Historical
evidence, stressed simulations and Insufficient Evidence are labelled apart;
insufficient evidence shows no figure. Texts are Swedish and English, with
trading terms and the section titles English in both (`t.researchAnalysis`,
docs/dashboard-i18n.md); clicking a figure or a column heading opens its
explanation (`info-popover.tsx`).

**Tests.** `backend/tests/test_research_risk_analysis.py` (CVaR figures,
small, dependent and flat samples, daily observations, stress baseline,
partial and skipped fills, protective exits, scenario validation, regime
evidence and its floors, block-half consistency, unverified labels, the
lookahead check, holdout exclusion, readiness, AI payload and citations,
generations, rankings, learning, advisor, unchanged inputs, no authority);
`app/dashboard/research-analysis-model.test.ts`.

**Deploy order.** No migration. Deploy the robot (its `diagnose` computes
the analyses) and the API together; the learning worker reads the queue for
the advisor only if it can read `RESEARCH_ORCHESTRATOR_QUEUE_PATH`
(otherwise the advisor shows the analyses as unavailable).

**Backfill** (`backend/app/services/research_risk_backfill.py`,
`backend/scripts/backfill_research_risk_analysis.py`,
`research-risk-backfill-v1`). Blocks that finished before the robot
computed the analysis get it from their **own persisted experiment**:
`research_experiment_windows.result` of the experiment in the block's
`result.experiments` (never the candidate's latest validation checkpoints,
which a later block of the same candidate replaces). Before using it the
backfill verifies the link and refuses (`refused` with reasons, nothing
written) when it does not hold: exactly one experiment for the symbol,
status `completed`, same symbol and candidate, every window inside the
block's period, the same windows (index, period, return, trades) as the
block's stored gate rows (or totals), and a trade sample that reconciles
(`research_trade_sample`, no fatal issue). Candles are those of the
backtest's base interval (`strategy.interval_minutes` of the stored
windows, which can differ from the entry timeframe; both are reported),
loaded through `load_research_timeframe_candles`; an entry off that
interval's grid refuses the block. The analysis is the unchanged
`analyze_block` plus `provenance` (source, experiment, candidate, base and
entry timeframe, candle source). Every block is analysed alone, the holdout
too, as the robot stores it; `development_analysis` combines blocks 1–4 only,
so the holdout never reaches the AI evidence, a ranking or a learning.

Writes: dry-run by default. `--apply` holds the robot's run lock (exits 75
while a test run is active, like an overlapping timer), then one locked
queue update (`Queue.apply`) that copies the queue file to
`queue.json.risk-backfill-<UTC timestamp>.bak` first and writes only
`result.research_analysis[<symbol>]` of entries whose state is unchanged
since they were read (`entry_fingerprint`, everything but the analysis;
a changed entry is `conflict_entry_changed`, never overwritten). A check
inside the update refuses the whole write if anything but the analysis
would change. Idempotent: a block with an analysis is `already_present`,
a recorded failure (`{"status": "unavailable"}`) is kept unless
`--retry-unavailable`; a run with nothing to write does not touch the file.
It never runs a backtest or an AI call, and a batch whose AI analysis is
`completed` is not analysed again. A Strategy Lab batch whose result gets an
analysis is learned from once more (Research Learning is append-only and
keyed by the result fingerprint, so the earlier learning stays). The
report (`--output`) lists per block the action, the checks (experiment,
windows, trades, base and entry timeframe, point-in-time regime coverage,
missing candles, gap marks, fills without volume) and per batch what the
Research Hub would show (`batches_after`: development blocks, holdout not
combined, AI analysis status). Exit code 1 when a block was refused or a
write conflicted.

VPS procedure (as `andre`, outside the robot's slots 03/09/15/21 and the
discovery slots 00/06/12/18):

```bash
cd /opt/tradingcenter/releases/<sha with the backfill>/backend
set -a; source /etc/tradingcenter/.env; set +a
.venv/bin/python scripts/backfill_research_risk_analysis.py --batch-id <id> \
  --output /tmp/risk-backfill-dry.json                 # dry-run: read, compute, print
# check: every block "ready", refused=0, checks per block, batches_after
.venv/bin/python scripts/backfill_research_risk_analysis.py --batch-id <id> --apply \
  --output /tmp/risk-backfill-apply.json
.venv/bin/python scripts/backfill_research_risk_analysis.py --batch-id <id>   # again: already_present
# rollback (only the analyses were added): restore the backup, but only
# while no robot run, API action or discovery has written the queue since
# (compare its mtime with the backup's); otherwise those changes are lost
# cp /var/lib/tradingcenter/research-orchestrator/queue.json.risk-backfill-<ts>.bak \
#    /var/lib/tradingcenter/research-orchestrator/queue.json
```

The API needs no restart: it reads the queue on every request.

**Tests** (backfill). `backend/tests/test_research_risk_backfill.py`
(dry-run, identical to `analyze_block` on the experiment's own windows,
base interval vs entry timeframe, apply writes only the analysis, backup,
idempotence, recorded failures, concurrent change, run lock, no new AI
analysis, refused links: other candidate, changed windows, window outside
the block, missing experiment, unknown or inconsistent base interval, off
grid entries; data gaps: missing fill candle, stale day-end marks beyond
and within tolerance; holdout never combined, ranked or in the AI payload;
no authority).

### Capability Center (dashboard)

**Status:** implemented 2026-10-21 in the repository; not yet deployed or
verified on the VPS (migration 094 not applied). Full contract:
`docs/capability-center.md`.

The tile `sg-capability` (`app/dashboard/capability-center.tsx`) reads
`GET /v1/research/capability-notices`. The backend
(`capability_diagnosis.py`, `capability_dashboard.py`) diagnoses every
`research_feature_gaps` row from evidence already stored by A3/B1/B2/B2.1/B3,
`research_jobs`, `research_source_reextractions` and the feature registry,
in one query. A candidate parked for short-side execution (see "Research
candidate direction") has a `short_side_execution` gap that is shown as a
known missing capability (`needs_external_development`, never auto-repaired);
its other gaps are shown closed until short execution exists. Cases are grouped by feature and diagnosed cause; each keeps
its candidate, source, status and history. Statuses are proven by stored
jobs and observations. The popup answers ten plain-language questions,
shows technical evidence, generates a deterministic prompt
(`capability_prompt.py`), runs an on-demand `capability_diagnosis` AI
analysis (`capability_analysis.py`, migration 094) and, when the
deterministic assessment allows it and the operator clicks "Godkänn AI-fix",
creates one bound repair job that the research worker dispatches to the
`capability-repair-agent` GitHub workflow and follows to a draft PR, merge,
deployment (merge commit in the running release) and a resolved
re-observation (`capability_repair*.py`). Repair policy v3 (migration 096)
lets the API authorize exactly one GitHub workflow run per dispatch, checked
with the run's GitHub OIDC token (`POST /v1/capability-repair/authorize-run`),
with operator revoke and a single-use restart grant; the workflow's tests job
is red unless the trusted test verdict is `passed`. The AI repair is off by
default and needs a GitHub token and `ANTHROPIC_API_KEY`. Zero PAPER/LIVE/Risk Guard
authority; nothing merges or deploys.

### Research Hub (dashboard)

**Status:** implemented 2026-10-20 (#364); chosen cards and stored
explanations added the same day (#365, migration 092). Presentation and
explanation only; zero PAPER/LIVE authority. **Verified on the VPS on
2026-10-20:** migration 092 applied with `--apply-explicit` from the
research clone on `5499d39`; the API runs release `5499d39` and serves
`/v1/research/explain`, `/v1/research/hub/cards` and
`/v1/research/hub/cards/{experiment_id}` (`openapi.json`); the dashboard's
Research Hub loads (empty until a card is added). A stored AI explanation
on the VPS is not yet verified.

The dashboard section **Research Hub** (`app/dashboard/research-hub.tsx`,
nav id `sg-research-hub`, texts in `app/i18n/dashboard/research.ts`) is a
separate view, not part of Strategy Lab and not the Strategy Advisor:

Since 2026-10-21 (research test profiles, above) the hub is the front of
the semi-automatic test loop:

- **Validation batches (Research Validation v2, 2026-10-22; API on
  `447c5db` on the VPS):** a batch card per original strategy and symbol
  (`research-hub-batch.tsx`, `lineageCards`) shows the latest generation's
  block progress (one segment per block, the holdout outlined), status,
  development trades and net PnL, open proposals and "Kör nu". Its popup
  has a tab per generation and shows every block (kind, period, status,
  trades, net PnL, return, drawdown, fees and slippage, window Sharpe,
  windows, share tested), the development blocks together with the
  verdict and its evidence class, generation 0's locked holdout (or why it
  was skipped) with the holdout exposure, the comparison with the parent
  generation, the generation history with each change, the tested
  variants, and the AI analysis with its proposals only after the run
  finished ("Godkänn och testa som ny generation", "Avböj"). Legacy step
  jobs keep the cards below.

- **Header notification (2026-10-22):** next to the title a chip "{n} nya
  att testa" counts the built Strategy Lab strategies (profiles with
  `source = strategy_lab`) for which no test has started: no queue job, or
  only `pending` ones such as an autopilot test waiting for the nightly run
  (`newLabStrategies` in `research-hub-model.ts`). A strategy leaves the
  count once a job of its profile runs, finishes, fails or is skipped; fixed
  research profiles never count. The chip is shown only above zero, lists
  the strategies in its tooltip, and a click opens the hub and preselects
  the first one in the start form; it queues nothing. It is derived from
  the profiles and the queue the hub already loads (the queue every 30 s,
  the profiles again on `strategy-lab:built`), with no new endpoint.
- **Start form:** only *Strategi* (the profiles from
  `GET /v1/research/profiles`). There is no symbol choice since
  2026-10-24 (operator decision): "Starta test" tests BTC/USD and ETH/USD
  together, as far as the profile has them
  (`research_hub_queue.add_profile_tests`, `STANDARD_TEST_SYMBOLS`; the form
  shows them as "Symboler (testas tillsammans)", `testSymbols`). One
  validation batch per symbol; the holdout is decided once for the test
  (`holdout_allowed`), so the second symbol never skips it because the first
  one's holdout is already queued. A symbol already tested or queued is
  skipped and reported; a profile's XRP/USD or DOGE/USD is not tested from
  the form. A Strategy Lab profile always has BTC/USD and ETH/USD (unless
  the build found no data for one), even when its AI proposal named only
  one of them (`research_test_profiles.lab_profile`, 2026-10-25). `POST /v1/research/queue` with only `profile` does this; an older
  client that still sends `symbol` queues that one symbol.
  *Strategi* opens as a popup in the middle of the page (`StrategyPicker`,
  with a search field, the fixed research profiles and the Strategy Lab
  strategies in separate groups, each row with its timeframe and symbols
  and when it was created (`built_at` from `GET /v1/research/profiles`: a
  Strategy Lab strategy's stored `build.built_at`; for a fixed profile its
  `added_at` in `research_test_profiles.py`, the UTC time of the commit that
  added it, set from that commit for every new profile), plus the profile
  key and the human strategy names the queue already carries for that key
  (`profileStrategyNames`, e.g. `multi-factor-trend-a-4h-adx` · "Lisa
  Jönsson"); the search matches the key, the label, the timeframe/symbols
  and those names. Each row also shows the original (generation-0) BTC/USD
  and ETH/USD test of that profile as chips with their outcome, and "✓ BTC
  och ETH testade" once both finished (`profileTests`, `bothTested`, from the
  batches the hub already loads; 2026-10-24). Under the search field
  (2026-10-26) filter chips narrow the list by direction (LONG, SHORT,
  LONG + SHORT, from the profile's `direction`), timeframe and status ("Att
  testa", "Pågår", "Klar"; `pickerStatus`); only the directions and
  timeframes present are offered. A finished strategy (both symbols'
  original tests completed and not passed on both, `finishedOption`) is
  hidden until "Visa färdigtestade (n)"; a search, the "Klar" status and the
  selected strategy show it anyway, and one that passed on both stays
  (`filterPickerOptions`, `research-hub-model.ts`). A waiting test shows "i kön", a
  running one "pågår" (yellow), a failed one "misslyckades" (red). Once every
  standard symbol of the chosen strategy has an original test that is not
  failed, "Starta test" is disabled as "Redan startad" with a hint; when only
  one is, the form says that only the other is queued (`startStatus`). Batch cards and their popup show the profile key under
  the label, so the same strategy can be found by any of its three names;
  Escape or a click outside closes it), since the
  list and the Strategy Lab names are long. The
  timeframe and the step-0 period are shown as text, never chosen.
  "Starta test" calls `POST /v1/research/queue` and shows "Test köat för
  BTC/USD, ETH/USD …" (plus any skipped or missing symbol); nothing runs
  from the dashboard.
- **Cards are test chains of queue jobs** (`GET /v1/research/queue`, every
  30 seconds): a test and the reruns its approved proposals queued
  (`parent_id`, the next test steps) share one card, grouped by
  `jobChains` in `app/dashboard/research-hub-model.ts`; approving never
  opens a new card. The card shows the first test's name (the strategy's
  human name once the robot created it, else the profile) with the latest
  step's profile, symbol, step, trades, return in % (when stored), "N tidigare steg" and a status chip: *Väntar*
  (`pending`), *Körs* (`running`), *Klar* (`completed`), *Misslyckad*
  (`rejected` or `failed`), *Saknar data* (`skipped_insufficient_data`).
  The mapping is pure code in `app/dashboard/research-hub-model.ts`.
- **Links from Strategy Lab:** `#research-hub/job/<entry id>` opens the
  popup of that job's card on that job's step and `#research-hub/profile/<key>`
  preselects the profile in the start form (`parseHubHash` in
  `research-hub-model.ts`); closing the popup drops the hash. A link never
  queues or approves anything.
- **Popup:** opens on the clicked card's latest step (or the linked job);
  with more than one step a row of step tabs ("Steg 0", "Steg 1", …)
  switches between them, each with its own derived strategy name. Per step:
  trades, net PnL, return (compounded over the windows), starting capital
  ("100 $ per fönster × N fönster"), win rate, Max Drawdown, fees and
  slippage, a sentence explaining that every window starts a fresh 100 $
  account and that net PnL sums the windows after costs (from
  `GET /v1/research/queue`'s `result`: `return_pct`, `win_rate_pct`,
  `max_drawdown_pct` for one-symbol jobs, `fees_and_slippage_usd`,
  `window_count`, `window_capital_usd`, `window_test_days`; results stored
  before 2026-10-21 show only what they hold, with the capital from the
  constant and no window length), a per-symbol table for a job tested on
  several symbols, evidence level, the rejection reason or error,
  the missing data, an applied change, DeepSeek's explanation and proposed
  change, and "Godkänn förslag och kör igen" when the proposal can be
  approved; approving queues the next step on the same card, closes the
  popup and shows the queued entry id. A failed or skipped job has "Kör igen" and, with a
  confirmation, "Ta bort" (also for a pending job); both only change the
  queue. The operator deletion (docs/deletion.md) also offers a finished
  test whose result nothing depends on.
- **Volatility & stress (merged 2026-10-22 in #403; on the VPS on `128d1da` since 2026-10-22):** the popup of a
  finished test has a collapsed section "Volatility & stress (research
  only)" that reads the stored robustness reports of each experiment
  (`GET /v1/research/experiments/{id}/robustness`, read-only): realized
  volatility states of the real trades, the Monte Carlo stress scenarios and
  the BTC/ETH joint stress. It computes nothing; see
  `docs/research-robustness.md`.
- **Strategy Lab strategies** (2026-10-21; deployed with the API on `ae79b4f`): the strategy
  list also offers every built Strategy Lab strategy ("Strategy Lab · …",
  one entry per timeframe, symbols from its build); a Strategy Lab link
  preselects it. Its cards carry a "Strategy Lab" chip, step 2 a "holdout"
  chip and note (the evidence status chip and reasons when known), and a completed or rejected step offers "Testa nästa
  period (oförändrad strategi)" (`POST .../next-step`), which appends the
  next step on the same card. See `docs/strategy-lab-ai-discovery.md`.
- **"Kör nu" on the card:** a card whose latest step (or, for a batch, a
  block) is `pending` has a "Kör nu" button (POST `.../run-now`). The area
  has one look per phase (`RunNowControl` in
  `app/dashboard/research-hub-run-now.tsx`, `jobRunNow`/`batchRunNow` in
  `research-hub-model.ts`): the green button ("Startar…" with a spinner
  while the request is sent), then an amber status bar "Startad – väntar på
  Test-Robot" without a button (shown at once after the click and from
  `run_now_requested_at`), then a green bar "Körs nu · block X av Y" with the
  robot's `current_step`. The list reloads every 8 seconds while a job is
  requested or running, otherwise every 30 seconds. The popup is unchanged.
- **Mobile popup:** below the `md` breakpoint (768 px) the popup fills the
  screen with square edges (`AgentModal`, `100dvh`, safe-area padding), like
  every dashboard popup; from `md` up it is the centered rounded modal shared
  with the colony agent popup.
- **No longer in the UI:** the hand-picked experiment cards ("Lägg till
  kort"), the timeframe and period dropdowns and the per-experiment
  "Förklara med AI" button. Their endpoints (`/v1/research/hub/cards`,
  `/v1/research/explain`) and migration 092's tables stay in the API, unused
  by the dashboard.

Before 2026-10-21 the hub worked as described below (kept for the endpoints
that still exist):

- **"Förklara med AI":** `POST /v1/research/explain` with
  `{"experiment_id": …}` (or `{"summary": {...}}`, at most 20,000
  characters). The API loads the experiment and its windows, sends a compact
  view (result keys of the summary, up to 24 windows, the cost assumption;
  the per-window list inside the summary is left out) to the new
  `research_explain` AI role with the prompt "Du är en trading-expert. Här
  är resultatet av ett strategitest: [DATA]. Förklara på enkel svenska (som
  om du pratade med en utvecklare) vad problemet är och vad som behöver
  lösas. Var kortfattad och konkret." and returns `explanation`, `provider`,
  `model`, `estimated_cost_usd`, `created_at` and `cached`
  (`backend/app/services/research_explain.py`). DeepSeek is called in JSON
  mode (`response_format: json_object` for every DeepSeek role in
  `app/ai/providers.py`), so the system prompt asks for
  `{"forklaring": "..."}` and the text is read from that field;
  `research-explain-v1` (#364/#365) asked for plain text, which JSON mode
  does not allow, and was replaced by `research-explain-v2` before any
  explanation was verified on the VPS.
- **AI proposal and rerun:** a card whose test was rejected or made no
  trades shows the Test-Robot's latest proposal (explanation and "Föreslagen
  ändring: parameter från x till y"). For a `proposed` one the button
  "Godkänn förslag och kör igen" approves it; the popup closes and the hub
  shows "Nytt test köat. Det körs i natt kl. 02:00 på nästa oanvända
  period." See "Nightly run, AI proposals and approved reruns".
- **Stored answers.** An experiment's answer is stored in
  `research_experiment_explanations` per experiment version
  (`research_experiments.updated_at`) and prompt version
  (`research-explain-v2`). `POST /v1/research/explain` returns a stored
  answer for the current version without a new call (`cached: true`), and
  `GET /v1/research/hub/cards` attaches each card's latest answer, so the
  popup shows it as soon as it opens. An answer written for an older version
  is shown with a note and a "Förklara igen" button (`current: false`); a
  current one shows no button. A supplied `summary` is explained but not
  stored.

**Cost and gating.** `research_explain` is DeepSeek Flash with thinking off
and at most 900 output tokens (`backend/app/ai/catalog.py`), one call per
click, through `AIProviderClient` and its budget guard (429 when blocked).
Each call is recorded in `ai_usage` with purpose `research:explain`, so it
counts against the AI budgets. The stored answer replaces the earlier
in-process cache: an experiment version costs one call, across restarts.
Kill switch `RESEARCH_EXPLAIN_AI_ENABLED` (default `true`; `false` returns
409).

**Migration 092 (`092_research_hub.sql`):** `research_hub_cards`
(`experiment_id` primary key referencing `research_experiments` with
`on delete cascade`, `added_by`, `added_at`) and
`research_experiment_explanations` (one row per experiment version and
prompt version, with text, provider, model, tokens and estimated cost,
`on delete cascade`). The API's new hub endpoints and the explanation store
need it, so apply it before moving the API.

**Tests.** `backend/tests/test_research_explain.py` (endpoint, prompt,
cost recording, stored answer, gating, card endpoints),
`backend/tests/test_research_hub_repository.py` (migration 092 and the
repository against PostgreSQL) and
`backend/tests/test_research_hub_dashboard_contract.py` (section wiring,
form with strategy and symbol only, start only appends to the queue, "Kör
nu" only calls the run-now endpoint, job
cards with the five states, popup with result, explanation and approve,
both languages). The job, form and approve logic is covered by
`app/dashboard/research-hub-model.test.ts` with Node's built-in runner
(`npm test`, no extra dependencies); the pytest contract test runs it when
`node` is installed, so CI exercises it. `tsconfig.json` sets
`allowImportingTsExtensions` for that test's `.ts` import.


The owner's SHORT strategies (2026-10-25) are fixed profiles with
`direction = "short"` (`futures-short-bearish-trend-4h`, its capped-stop
version `futures-short-bearish-trend-4h-v3`, its loosened-entry v1.1
`futures-short-bearish-trend-4h-v1-1` (and `-v1-1-nostructure`), Bear Rally
Short `futures-short-bear-rally-1d` (daily; a coin + BTC/USD downtrend from
the `bear-rally-features-v1` feature provider, which reads BTC/USD's daily
candles next to the coin's; inventory, "Bear Rally Short (1d)"), Bearish
Pullback Short `futures-short-bearish-pullback-4h-rsi70` and `-rsi80` (RSI(14)
≥ 70 / ≥ 80 as the overbought SHORT signal in a 1d downtrend, exit EMA20 >
EMA50; 2026-10-26, blocks 1–4 only) and its v2 entry
`futures-short-bearish-pullback-4h-v10-rsi70-adx25-vol-bearish`,
`-v11-rsi70-adx25-vol` and `-v12-rsi80-adx25-vol-bearish` (same stop, 45 %
at 1.4R, trail, 1d regime, 0.9 % risk and 30 bars; ADX(14) > 25 and
`volume_ratio_20` ≥ 1.2; v10 and v12 also require a bearish closed candle,
close < open; v8/v9 stay frozen; blocks 1–4 only; the RSI-band versions
`-v3-regime` and `-v3-regime-aggressive` are retired the same day:
`retired: True` hides a profile from the picker and refuses new tests while
its stored tests stay readable; a profile with stored tests is never
deleted, since the queue validates every entry against its profile),
`futures-short-overbought-fade-1h` and its capped `-v3` version; the 15m
Overbought Fade profiles were removed from the picker on 2026-10-26, their
strategies stay in the runner), and the
two-sided `futures-trend-long-short-4h` (`direction = "both"`: Bullish Trend
Long + Bearish Trend Short v3, marked "LONG + SHORT"; contract in the
inventory, "Strategier med LONG och SHORT (alternativ 2)"), and the owner's
mirrored `multi-factor-trend-a-4h-health` on the futures engine:
`futures-mft-health-long-4h` (`direction = "long"`, `engine = "futures"`, so
it is a futures-engine profile and never runs as SPOT),
`futures-mft-health-short-4h` and the two-sided
`futures-mft-health-long-short-4h`, and the SHORT-only downside version
`futures-mft-health-short-4h-v2` (2026-10-26: + ADX(14) > 20, −DI > +DI and
1d close < 1d EMA200, no RSI, swing stop capped at 2.3 ATR;
`development_only`, blocks 1–4; inventory, "MFT A 4h Health SHORT v2
(nedsida)"); SPOT PAPER refuses any genome with
`futures_risk` or `two_sided` (`futures_risk_not_paper_supported`). The
Test-Robot runs them with `backend/scripts/run_futures_short_candidates.py`:
Kraken price history through the futures engine with OKX futures costs,
funding not modelled, Kraken gaps carried over; labelled
`kraken-price:okx-futures-costs`, never written to `research_experiments` or
`futures_research_validations`, no AI batch analysis. `GET /v1/research/queue`
carries `direction` on each batch and job (`short` for these profiles, `long`
otherwise), and the dashboard marks such cards with a SHORT badge and a note
(Kraken prices, OKX futures costs, funding not modelled, sell-and-hold as the
comparison, never OKX evidence; `isShortBatch` in `research-hub-model.ts`).
Contract:
`docs/multi-venue-inventory.md`, "SHORT i Research Hub på Kraken-historik".

### Challenger eligibility

`challenger-eligibility-v1` (unchanged): at least four walk-forward windows,
at least ten completed trades, positive mean out-of-sample return, positive
mean delta versus both benchmarks (buy & hold and the 4h SMA trend, both
fully invested) and worst maximum drawdown no greater than 20%.

#### `challenger_eligibility_v2`

**Status:** Implementerad 2026-10-20 och verifierad på VPS:en samma dag på
`b0a08a5` (trendföljning v3, BTC/USD och ETH/USD i en körning:
`status=validated`, `raw_benchmark=false`, `risk_adjusted=true`, Sharpe
0,6498 och 1,0864). Standard för Research candidate
validation (`RESEARCH_CHALLENGER_ELIGIBILITY_VERSION=challenger-eligibility-v2`,
`challenger-eligibility-v1` återställer det gamla beteendet).

**Varför:** `v1` kräver att en strategi slår fullt investerade benchmarks i rå
avkastning. Det är omöjligt för en strategi med låg exponering (~10 %) i
tjurmarknader, oavsett kvalitet; trendföljning v3 klarade alla
kvalitetskrav men föll på just de två jämförelserna. `v2` lägger till ett
riskjusterat alternativ så att riskskalade strategier kan kvalificera sig på
kvalitet i stället för rå avkastning.

**Nya krav (OR):**
- `v1`: slår buy & hold och SMA-trend i rå avkastning (vägen
  `raw_benchmark`), ELLER
- riskjusterat (vägen `risk_adjusted`): **varje** symbols annualiserade
  fönster-Sharpe ≥ `RESEARCH_CHALLENGER_MIN_SHARPE` (standard 0,5).

**Båda vägarna kräver:** minst 4 fönster, minst 10 trades, positiv
snittavkastning, max drawdown ≤ 20 %.

**Måttet:** Sharpe, inte avkastning per enhet exponering. Fönster-Sharpe =
medel / stickprovsstandardavvikelse av fönstrens avkastning × √(365 /
testdagar), samma formel som forskningsrapportens `window_sharpe_annualized`
(verifierat på v3:s 24+24 fönster). Det går att räkna ur de sparade
fönsteravkastningarna; exponering (andel av kassan och tid i marknaden)
sparas inte i valideringssammanfattningen. Kravet gäller varje symbol för
sig, så att en stark symbol inte döljer en svag, och en symbol utan
definierad Sharpe (färre än två fönster eller noll varians) fäller vägen
(fail closed).

**Utdata:** `challenger_eligibility` får `version`, `paths`
(`raw_benchmark`, `risk_adjusted`) och `risk_adjusted_checks`
(`minimum_window_sharpe` med `per_symbol`, `actual_min`, `required`). Fältet
`checks` är v1:s kontroller oförändrade, så Promotion Gate, som läser
enskilda kontroller, ser samma värden som förut. `reason` blir
`all_challenger_gates_passed` (v1-vägen), `risk_adjusted_challenger_gates_passed`
eller `one_or_more_challenger_gates_failed`, och
`missing_history_for_symbol` i alla versioner när en efterfrågad symbol
saknar historik (se "Missing symbol handling"). Valideringssammanfattningen
får `challenger_eligibility_version`.

**Versionering:** inställningen gäller nya valideringar. Sparade
sammanfattningar räknas aldrig om; en sammanfattning utan
`challenger_eligibility_version` är v1. En kandidat som valideras om får den
version som gäller vid omvalideringen. `challenger_eligibility(...)` har v1
som standard, så autonom parameterevolution och förälder–barn-jämförelsen
(som anropar funktionen direkt) är oförändrade.

**Påverkar inte:** PAPER, Risk Guard, LIVE. Endast `challenger_eligibility`.
Promotion Gate godtar sedan `promotion-gate-v2` (2026-10-20) samma
riskjusterade väg som alternativ till `beats_buy_and_hold_mean` och
`beats_sma_trend_mean`, se "`promotion_gate_v2` – riskjusterad väg". Före
det avvisade den på `benchmark_underperformance`, så en kandidat som bara
klarade den riskjusterade vägen kunde bli Challenger men inte Champion.

**Känd svaghet:** Sharpe är skalfritt. En strategi med mycket låg och mycket
jämn avkastning kan få hög Sharpe; positiv snittavkastning och minst 10
trades är det enda golvet. Ett minimum för absolut avkastning är inte
infört.

#### Per-symbol challenger eligibility

**Verifierat på VPS:en 2026-10-20 på `74ac672`** (research-klonen med
`PYTHONPATH` satt till klonen, se "Running research scripts from a clone"):
trendföljning v3 omvaliderad med `MARKET_DATA_SYMBOLS=BTC/USD` och
`RESEARCH_CHALLENGER_SYMBOL_MODE=per_symbol` återanvände alla 24 fönster
(`reused_windows=24`, `saved_windows=0`) och gav `status=validated`,
`reason=per_symbol_challenger_gates_passed`. Per symbol: BTC/USD `validated`
(Sharpe 0,6498, 87 trades), ETH/USD `validated` (1,0864, 63 trades,
överförd), XRP/USD `rejected` (0,3801, 75 trades, överförd), DOGE/USD
`insufficient_data` (`below_minimum_sample`, 20 fönster, 30 trades,
överförd).

**Status:** Implementerad 2026-10-20, inte aktiverad. Standard är
`RESEARCH_CHALLENGER_SYMBOL_MODE=all` (en bedömning över alla symboler,
utdata oförändrad). `per_symbol` väljs per körning, till exempel i skalet
före `validate`; den ska inte läggas i `/etc/tradingcenter/.env` utan ett
eget beslut, eftersom den då gäller alla nya valideringar.

**Varför:** En strategi kan fungera på vissa symboler men inte på andra. Att
kräva att alla symboler klarar Sharpe ≥ 0,5 blockerar strategier som
fungerar på BTC/ETH men inte på XRP/DOGE. Trendföljning v3 blev `rejected`
när XRP/USD (Sharpe 0,38) och DOGE/USD (−0,13) kördes på samma kandidat,
eftersom tidigare symbolers resultat följer med och v2 kräver att den
svagaste symbolen klarar gränsen.

**Logik:** Varje symbol utvärderas separat med samma grind som annars
(`RESEARCH_CHALLENGER_ELIGIBILITY_VERSION`). En kandidat kan vara `validated`
för en symbol och `rejected` för en annan. `insufficient_data` exkluderas
från bedömningen: symbolen varken godkänner eller blockerar. Kandidaten blir
`validated` när minst en symbol är `validated`. Utdata får `symbol_mode`,
`symbols` (en rad per symbol med `status`, `reason`, `windows`, `trades`,
`window_sharpe`), `validated_symbols`, `rejected_symbols`,
`insufficient_data_symbols` och `evaluated_symbols`. Fälten `checks`,
`paths` och `risk_adjusted_checks` är den vanliga grinden över de godkända
symbolerna, så Promotion Gate läser bara dem i sin Sharpe-kontroll. `reason`
blir `per_symbol_challenger_gates_passed`, `no_symbol_passed_challenger_gates`
eller `insufficient_data_for_every_symbol`.

**Tröskel för insufficient_data:** minst 20 fönster och minst 50 trades per
symbol (`RESEARCH_CHALLENGER_SYMBOL_MIN_WINDOWS`,
`RESEARCH_CHALLENGER_SYMBOL_MIN_TRADES`). 20 fönster à 90 dagar är fem år
och täcker flera marknadsfaser; under det är osäkerheten i årlig
fönster-Sharpe runt ±0,45, lika stor som själva gränsen 0,5. 50 trades ger
en snittavkastning per trade som inte styrs av ett fåtal utfall. DOGE/USD
(20 fönster, 30 trades) blir `insufficient_data`; BTC (87), ETH (63) och XRP
(75) bedöms. En symbol utan historik blir också `insufficient_data`
(`reason = no_history`). Tröskeln gäller bara `per_symbol`; i `all` gäller
de vanliga minimikraven (4 fönster, 10 trades) som förut, så de korta
testerna med fem fönster påverkas inte.

**Påverkar inte:** PAPER, Risk Guard, LIVE, `challenger-eligibility-v1` och
läget `all`. Autonom parameterevolution och förälder–barn-jämförelsen
anropar `challenger_eligibility` utan `symbol_mode` och är oförändrade.
Promotion Gate läser fortfarande alla symbolers fönster i
`validation_summary.per_symbol` för sin historiska bedömning
(fönsterkonsistens, regimer); det är inte ändrat.

**Relaterade buggar:** `LATEST_RUN_ONLY_OVERWRITES_PREVIOUS` (åtgärdad).

#### `LATEST_RUN_ONLY_OVERWRITES_PREVIOUS`

**Status:** Åtgärdad 2026-10-20.

**Bugg:** checkpoint-fingeravtrycket innehåller symbollistan, och varje
validering raderade alla kandidatens checkpoints med ett annat fingeravtryck.
En validering med bara ETH/USD raderade därför BTC/USD:s färdiga fönster och
skrev över `validation_summary`, så `report`, `persist` och
`challenger_eligibility` bara såg den senaste symbolen.

**Åtgärd:**
- `prune_validation_checkpoints(..., symbols=...)` raderar bara rader för
  symbolerna i den aktuella körningen. Fingeravtrycket är oförändrat, så inga
  befintliga checkpoints invalideras.
- Varje `per_symbol`-post får `checkpoint_fingerprint` och
  `checkpoint_symbols`; `checkpointing` får `symbols` och
  `carried_over_symbols`.
- En tidigare symbol tas med i den nya sammanfattningen (`carried_over: true`)
  bara om dess fingeravtryck är exakt det kandidaten, genomet och
  inställningarna ger för den körningens symbollista, alltså när körningen
  bara skilde sig i vilka symboler den täckte. Allt annat släpps (fail
  closed). Äldre sammanfattningar utan `symbols` provas mot alla ordningar av
  sina symboler.
- `challenger_eligibility` utvärderar alla symboler i sammanfattningen. En
  symbol i den aktuella körningen utan historik fäller bedömningen (se
  "Missing symbol handling").
  `report`, `persist` och `diagnose` läser varje symbols fönster under dess
  eget fingeravtryck; `report` visar version, vägar, symboler och vilka som
  tagits med.

**Befintliga experiment:** oförändrade. Checkpoints som redan raderats (som
trendföljning v3:s BTC-fönster, raderade av ETH-körningen) kommer inte
tillbaka; symbolen måste valideras om. Det enklaste är att validera alla
symboler i samma körning (`MARKET_DATA_SYMBOLS=BTC/USD,ETH/USD`).

A `validated` candidate remains `research_only=true`. The Research worker may now materialize that exact validated snapshot as an immutable `strategy_versions` row and an eligible Challenger. The bridge freezes the genome, validation summary and source evidence behind a SHA-256 evidence fingerprint, then moves the mutable candidate status to `challenger`. It still does not permit PAPER or LIVE promotion.

Promotion hardening remains locked to this order:

~~~text
purged walk-forward
→ regime analysis
→ regime-aware safety gate
→ consistency/evidence gates
→ PAPER shadow
→ Champion
→ later regime-controlled activation
~~~

Regime analysis is derived from the completed test-window/trade results and remains observational until its later safety-gate stage. This order prevents promotion thresholds from being tuned around incomplete regime samples.

## Evidence Policy v1

The first post-walk-forward evidence layer is implemented as an immutable, read-only replication gate. It consumes persisted `historical_validation` Learning Analysis runs and never mutates their findings.

`evidence-policy-v1` returns one of:

~~~text
NOT_ENOUGH_EVIDENCE
EVIDENCE_SUPPORTED
DATA_QUALITY_BLOCKED
~~~

The v1 support path is deliberately structural rather than tuned around the first BTC result. Compatible evidence must use the same lineage, strategy version, analyzer version, descriptive analysis policy and feature registry, while coming from distinct Research Experiments. A finding is only structurally supported when its direction is reproduced in at least one independent same-symbol analysis whose Research Experiment evaluation period does **not overlap** the primary period, and confirmed in a compatible analysis for another symbol. Re-running the same BTC history under a new experiment ID therefore cannot manufacture replication.

Sample size, independent windows, effect size, direction consistency, feature coverage, regime coverage and multiple-comparison metadata are persisted in the evaluation snapshot but **not assigned invented numeric cutoffs in v1**. These dimensions can receive explicit thresholds only in a later version after more real validation data exists.

Each evaluation stores a SHA-256 fingerprint of the complete Learning Analysis evidence set. Re-running against an unchanged evidence set is idempotent; adding a new replication creates a new append-only evaluation instead of overwriting the prior reference point.

The policy has no Strategy Proposal, Challenger creation, PAPER, Risk Guard, Champion, promotion or LIVE authority. `EVIDENCE_SUPPORTED` means only that the v1 replication structure is satisfied.

Protected observability:

~~~text
GET /v1/learning/analyses/{run_id}/evidence-policy
~~~

Run an immutable evaluation with:

~~~bash
python scripts/run_evidence_policy.py \
  --learning-analysis-run-id <learning-analysis-run-uuid> \
  --output /tmp/evidence-policy.json
~~~

## Challenger Registry, PAPER Shadow and Promotion Gate v2

The persistence layer for future champion/challenger evolution is implemented independently from the evidence policy. Existing `strategy_candidates` remain research hypotheses; a Challenger instead references an immutable `strategy_versions` snapshot.

~~~text
strategy_versions (immutable)
        |
        v
challengers (immutable definition)
        |
        +--> challenger_events (append-only lifecycle + rejection reasons)
        +--> challenger_research_experiments (exact validation provenance)
        |
        v
paper_shadow_runs (execution_authority=false)
        |
        +--> paper_shadow_events
        +--> paper_shadow_observations
        +--> paper_shadow_results
        |
        v
champion_history (append-only transition / rollback provenance)
~~~

Autonomous Strategy Evolution v1 reuses the same registry with `source_kind='autonomous_evolution'`; see that section for its readiness gate. The dashboard and protected API remain read-only. A narrow Strategy Proposal bridge runs inside the Research worker for `research_source` candidates that are already `validated`, have `challenger_eligibility.eligible=true`, and have a matching immutable Evidence Policy evaluation with `status=EVIDENCE_SUPPORTED`. The bridge itself does not manufacture evidence support: it fails closed until that evidence exists. When allowed, it creates exactly one immutable Strategy Version and Challenger per source candidate, records `created`, `validation_passed` and `marked_eligible` events, and freezes the exact candidate validation plus Evidence Policy snapshot behind a SHA-256 fingerprint.

### Operatörsväg för manuella kandidater

**Status:** Implementerad 2026-10-20 (`operator-manual-challenger-v1`).
**Körd på VPS:en 2026-10-20 (release `d09157f`)** för trendföljning v3:
torrkörning `allowed = true` (BTC/USD 0,6498, ETH/USD 1,0864, `symbol_mode =
per_symbol`), därefter operatörsbeslut av `andre` 15:28:15 UTC (evidens-
fingeravtryck `98107b55…`). Challenger `817e1a99-1586-48b1-8ead-420d05a710a4`;
PAPER Shadow startade en minut senare körning
`96f09809-5d37-4fb8-becc-2b522adf15ea` med `paper-shadow-daily-v1`, 60
observationer, horisont 1440.

**Varför:** Manuella kandidater (origin_type='manual') kan inte bli Challenger automatiskt – de saknar `research_source`-koppling och PAPER-utfall för `EVIDENCE_SUPPORTED`. Operatörsvägen gör det möjligt att manuellt befordra en validerad kandidat till Challenger, med explicit loggning.

**Krav:** `challenger_eligibility_v2` godkänd (per-symbol, Sharpe ≥ 0,5). Explicit `--operator-approved`-flagga.
I detalj (`operator_manual_challenger.manual_promotion_refusals`):
`origin_type = 'manual'`, `status = 'validated'`, `final_status =
'validated'`, `challenger_eligibility_version = challenger-eligibility-v2`
och `eligible = true`, minst en symbol med fönster-Sharpe ≥ 0,5 (vid
`symbol_mode = per_symbol` bara symboler med status `validated`),
`strategy_type = research_rule_spec_v1` och ett genom som PAPER kan köra
(`paper_runtime_compatibility`). Utan `--operator-approved`, `--operator` och
en skriven `--motivation` skrivs ingenting; standard är en torrkörning som
visar om kandidaten får gå vägen.

**Kommando:** `scripts/promote_manual_candidate_to_challenger.py
<candidate-id> --operator-approved --operator <id> --motivation "<text>"`.
Skapar samma oföränderliga rader som den automatiska vägen: Strategy Version
(`version = candidate-<id>`), Challenger med `source_kind = 'manual'` och
händelserna `created` → `validation_passed` → `marked_eligible` med
`source = 'manual'`. Kandidaten blir `challenger`. Idempotent: en andra
körning returnerar samma Challenger. Därefter tar PAPER Shadow den som vilken
Challenger som helst (daglig Shadow för v3), inte direkt till PAPER.

**Ersätter:** `EVIDENCE_SUPPORTED`-kravet. Daglig Shadow + Promotion Gate gör jobbet istället.
Challengerns provenance får `evidence_policy_substitute` (`kind =
paper_shadow_and_promotion_gate`). Promotion Gate godtar den bara för en
`manual`-Challenger med godkänt operatörsbeslut och bara när ingen Evidence
Policy-utvärdering finns för lineagen; en befintlig utvärdering vinner alltid,
oavsett status. Alla historiska kontroller, fönsterkonsistens, Shadow-golv och
Shadow-kvalitet gäller som förut. Vägen sätter aldrig den äldre
`promotion_evidence_override`, som hoppar över alla historiska kontroller.

**Loggas:** candidate_id, operator_id, timestamp, motivation, challenger_eligibility_version, symbols.
Som `operator_decision` i Challengerns och Strategy Versionens provenance och
i händelsernas `source_ref`/`reason_details`; alla tre tabeller är
append-only/oföränderliga.

**Systemvägen (autonom kedja, ägarbeslut 2026-10-27):** `promote_autonomously`
går samma väg utan person: samma `manual_promotion_refusals`, samma
substitut, samma rader, men beslutet heter `system_decision`
(`policy_version = autonomous-challenger-promotion-v1`, `actor =
system:autonomous-chain`, `system_approved = true`, `basis` och
`validation_fingerprint_sha256` över genom + valideringssammanfattning) och
provenance får `decision_actor`. Händelsernas `source_ref` bär `actor`
(operatörens id eller systemaktören) i stället för `operator_id`. En kandidat
vars strategi fått `failed_in_paper` i `strategy_paper_verdicts` avvisas i
den befordrande transaktionen på båda vägarna. Promotion Gate godtar
substitutet för `operator_decision.operator_approved` **eller**
`system_decision.system_approved`, med samma övriga kontroller. Paper-shadow-
arbetaren kör den bakom `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` (se
"Research Hub to Challenger", "The chain without clicks").

**Påverkar inte:** `weighted_signal_v1`-agenter, PAPER, Risk Guard, LIVE.
Den automatiska vägen (`strategy_proposal`) och Evidence Policy för andra
kandidater är oförändrade.

**Känt:** Promotion Gates historiska evidens (`_historical_evidence`)
summerar alla symboler i den frysta valideringen, även de som per-symbol-
bedömningen avvisade eller saknade data för; själva challenger-kontrollen
(riskjusterad väg) läser bara de godkända symbolerna.


PAPER Shadow v1 is a separate non-executing worker. It bootstraps the first incumbent Champion from an active, unhalted PAPER agent, preferring agents with reliable Lifecycle evidence and then normalized net equity. Once `champion_history` exists, that append-only history is the source of the incumbent snapshot. A Challenger may now receive multiple immutable `paper_shadow_runs` records across its lifecycle, all with `execution_authority=false`. The first run starts from eligibility; a DEFERRED decision caused by thin Shadow evidence starts a larger follow-up sample, while an INVALIDATED stale-Champion comparison starts a fresh run against the current Champion. The worker reuses already-completed shared Intelligence runs, evaluates Champion and Challenger on the same market snapshot, persists at most one observation per run/symbol, and makes zero additional AI provider calls.

Shadow v1 evaluates forward signal quality after a frozen horizon (default 240 minutes) and completes after a frozen observation minimum (default 192 observations). The result is descriptive only: it records BUY/SELL/HOLD counts, action-quality statistics, disagreement rate and Challenger-minus-Champion deltas. It cannot place orders, create PAPER positions, mutate an agent, change Risk Guard or grant trading authority.

**Daily Shadow (`paper-shadow-daily-v1`, operator decision 2026-10-20).** The default Shadow observes every 15-minute Intelligence run on a 4-hour horizon, so a daily strategy (whose 1d decision changes once a day) completes in about 28 hours on roughly two independent daily decisions per symbol pair. A challenger whose every required timeframe is daily or longer (`paper_shadow.daily_shadow_profile`) therefore gets a daily run, frozen into its `config_snapshot` at start: one observation per symbol per UTC day (the first Intelligence run at or after 01:00 UTC, once the closed daily candle is stored; `observation_bucket`, enforced per run and symbol under an advisory lock in `append_observation_if_new`), scored on the 24-hour forward return (`forward_horizon_minutes = 1440`), with floors of 60 matured observations (about 30 days with two symbols) and 10 actionable signals per side. A DEFERRED retry adds 60 observations, as the default adds 192. Promotion Gate reads the floors from the run's frozen config (`promotion_gate.shadow_floors`) and records them in `checks.shadow_floors`; the policy snapshot carries both sets (`daily_shadow_floors`). Every other challenger keeps the default run and the 192 / 24 floors.

**Follow-up runs reach the gate (fix 2026-10-28).** Every completed run
appends its own `shadow_completed` challenger event (`complete_run`, once
per run: `source_ref.paper_shadow_run_id`). Before the fix the event was
written only for a challenger's first completion, so a follow-up run after
DEFERRED completed without it, the challenger's latest event stayed
`shadow_started` and the Promotion Gate never decided it: #280 and #368's
second runs completed on 2026-10-28 14:52Z with no decision and no new run.
Each paper-shadow cycle now also runs `reconcile_missing_completions`, which
appends the missing event for a challenger whose newest run is completed
with a result while its latest event is still `shadow_started`
(`reconciled_missing_completion: true`; idempotent, append-only), so such
runs are decided on the next cycle by the unchanged gate. In production
since 2026-10-28 17:15Z: it reconciled #280 and #368 once, the gate deferred
both (decisions 3 and 4) and their new runs `bdb420ae` and `61bde3f4` keep a
ledger.

### PAPER Shadow ledger (S4 steg A, migration 120)

`docs/self-improving-system-plan.md`, S4: Shadow ska mäta pengar, inte bara
signalkvalitet. Bakom `PAPER_SHADOW_LEDGER_ENABLED` (av som standard) håller
paper-shadow-arbetaren två virtuella PAPER-konton per aktiv Shadow-körning,
en per sida (Championens och Challengerns frysta strategiversion), och
handlar varje sidas Shadow-beslut på varje Intelligence-körning med PAPER:s
egna delar (`backend/app/services/paper_shadow_ledger.py`, ren):

- **Storlek, stop och take-profit** från Risk Guard (`evaluate_risk`) med
  sidans eget konto (`agent_birth_capital_usd`, i dag 1 000 USD), samma
  riskpolicy som en lifecycle-v1-agent (`risk-guard-recovery-v1`), en
  forskningsgenoms ATR-ingångsplan och, medan `PAPER_RISK_CLASSES_ENABLED`,
  riskklasserna (`evaluate_risk_class`): sidan börjar i LOW, och ett
  klassbrott betyder att strategin misslyckats: dess positioner stängs och
  sidan handlar inte mer (`failed`).
- **Fyllning** med `execute_paper_order`, PAPER:s avgift (`paper_spot_fee`,
  under `FEE_MODEL=okx-fees-v1` OKX SPOT taker) och `PAPER_SLIPPAGE_BPS`.
- **Utgångar** som colonyns reservväg: stop (eller ATR-trailen, som höjs ur
  de stängda bascandlarnas högsta high sedan öppningen, precis som
  `raise_research_atr_trailing_stop`), take-profit, maximal hålltid
  (`champion_max_holding_minutes`), sedan den validerade delvinsten när
  `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED`.

Varje steg (`paper_shadow_ledger_steps`, ett per körning, sida och
Intelligence-körning, unikt) sparar sidans hela tillstånd efter steget
(kassa, positioner, net equity till stegets priser, toppen, realiserat
resultat, avgifter, slippage, stängda affärer, riskklass); dess fyllningar,
stopflyttar och klasshändelser ligger i `paper_shadow_ledger_events`. Båda
tabellerna vägrar UPDATE, DELETE och TRUNCATE, och `execution_authority` är
alltid `false`. Ett upprepat varv handlar aldrig två gånger, och ett fel i
ledgern stoppar inte Shadow-varvet (`ledger_error` i loggen).

Kända skillnader mot en PAPER-agent, med avsikt: sidan fyller på beslutets
referenspris (Intelligence-körningens quant-pris) ± slippage, inte på live
bid/ask; dess utgångar kontrolleras en gång per Intelligence-körning, inte
på realtidstick; kolonins tak gäller inte. Ledgern skrivs till inga
agenttabeller. Promotion Gate läser den bara bakom
`PAPER_SHADOW_LEDGER_GATE_ENABLED` (steg B, nästa avsnitt); steg C (kontrakt
och provtid i PAPER) bygger på samma kontrakt.

Status: i produktionen sedan 2026-10-28 14:54Z (alla tjänster på `a36d8ce8`,
migration 120 applicerad 14:51:46Z); `PAPER_SHADOW_LEDGER_ENABLED=true` sedan
2026-10-28 15:55:20Z (ägarens ja; backup `.env.bak-20261028-165520`, bara
paper-shadow omstartad). Första cykeln skrev ett steg per sida i de fyra
aktiva körningarna; #75:s Challenger-sida köpte direkt (`strategy_signal`).

### Strategy contract and the Shadow ledger gate (S4 steg B, migration 121)

Ägarbeslut 2026-10-28 ("bygg steg B och C, 90 dagar"; siffrorna i plan
avsnitt 8, punkt 5). Bakom `PAPER_SHADOW_LEDGER_GATE_ENABLED` (av som
standard; kräver `PAPER_SHADOW_LEDGER_ENABLED` och
`PAPER_PROMOTION_GATE_ENABLED`) bedöms en Challenger på vad dess
Shadow-konto tjänade, inte på signalkvalitet.

**Kontraktet** (`backend/app/services/strategy_contract.py`,
`strategy_contracts`, migration 121, append-only): vad valideringen lovade,
räknat ur strategiversionens oföränderliga
`provenance.candidate_validation_summary`, fönster för fönster
(`test_start`/`test_end`): förväntade affärer per dag (summan över
symbolerna), genomsnittlig och sämsta fönsteravkastning och djupaste
fönsternedgång. Raden skrivs första gången den behövs och ändras aldrig.
Utan daterade fönster finns inget kontrakt, och grinden väntar
(`missing_strategy_contract`); inget kontrakt gissas.

**När en Shadow-körning avslutas:** först när ledgern är redo
(`shadow_ledger_gate.ledger_evidence`): minst 90 dagar mellan första och
senaste steget och minst `max(10, ⌈0,70 × förväntade affärer under
perioden⌉)` stängda affärer på Challenger-sidan. En sida som fallerat i sin
riskklass avslutar körningen direkt, och efter 180 dagar avslutas den även
om affärerna inte räckte. Signalobservationerna och deras resultat är
oförändrade; ledgerns bevis fryses i resultatet
(`comparison_metrics.shadow_ledger`, `evaluator_version =
paper-shadow-ledger-gate-v1`). Eftersom körningen väntar startas de 90
dagarna aldrig om; en körning som avslutades utan ledger
(`missing_shadow_ledger`) får en ny körning.

**Grinden** (`ledger_gate_checks`, i policyögonblicksbilden som
`shadow_ledger_gate`, så policyfingeravtrycket ändras):

| Kontroll | Utfall |
| --- | --- |
| Ledger saknas | DEFERRED `missing_shadow_ledger` |
| Kontrakt saknas | DEFERRED `missing_strategy_contract` |
| Under 90 dagar | DEFERRED `insufficient_shadow_ledger_days` |
| Riskklassen fallerade | REJECTED `shadow_ledger_risk_class_failed` |
| För få affärer efter 90 dagar / efter 180 dagar | DEFERRED `insufficient_shadow_ledger_trades` / REJECTED `shadow_ledger_insufficient_trades` |
| Nettoavkastning ≤ 0 efter avgifter och slippage | REJECTED `shadow_ledger_non_positive_net_return` |
| 95 %-gränsen för daglig överavkastning mot köp-och-behåll (samma symboler, lika vikt) ≤ 0 | REJECTED `shadow_ledger_not_superior_to_buy_and_hold` |
| 95 %-gränsen mot Championsidans konto ≤ 0, bara när Championen är validerad | REJECTED `shadow_ledger_not_superior_to_champion` |

Testet är en moving-block-bootstrap (10 000 omdragningar av 5-dagarsblock,
fast frö, minst 30 dagliga avkastningar) av medelvärdet av den dagliga
överavkastningen; den nedre ensidiga 95 %-gränsen måste vara över noll. Mot
den ovaliderade seeden gäller bara de absoluta kontrollerna (ägarens
alternativ A). Under grinden fäller golvet för `actionable` signaler inte
längre (det registreras med `deferring: false`), och signalkvalitetens
kontroller tillämpas bara när Challengern har tillräckligt många signaler;
de historiska kontrollerna, Evidence Policy eller substitutet, marknadsidentiteten
och allt annat är oförändrat. Grinden ger aldrig exekveringsrätt;
PENDING → ACTIVE är fortfarande ägarens.

Status: i produktionen sedan 2026-10-28 (migration 121 16:41:14Z);
`PAPER_SHADOW_LEDGER_GATE_ENABLED=true` sedan 17:18:44Z (ägarens ja). Pågående
körningar avslutas först när deras ledger är redo, tidigast i slutet av januari 2027.

### PAPER probation against the strategy contract (S4 steg C)

Ägarbeslut 2026-10-28 ("bygg steg B och C"). Bakom
`PAPER_STRATEGY_PROBATION_ENABLED` (av som standard; kräver
`PAPER_RISK_CLASSES_ENABLED`) håller colonyn varje PAPER-agent som handlar
en validerad strategiversion mot versionens kontrakt (föregående avsnitt,
`backend/app/services/strategy_probation.py`, steget
`_process_strategy_probation` direkt efter riskklasserna).

- **Provtid:** de första 90 dagarna på versionen (räknat från agentens
  första riskklasshändelse på den) bedöms ingenting. Därefter prövas varje
  löpande 90-dagarsfönster.
- **Brutet kontrakt:** `contract_breach_loss` när agenten under de senaste
  90 dagarna förlorat pengar (nettoequity efter avgifter, från S1:s
  equity-snapshots) och mer än det sämsta 90-dagarsfönster valideringen
  någonsin hade (`worst_window_return_pct`, aldrig över 0), eller
  `contract_breach_inactive` när den stängt färre än 70 % av de affärer
  kontraktet väntar sig på 90 dagar och kontraktet väntar sig minst 5 (en
  strategi som handlar sällan med avsikt bedöms aldrig på en handfull
  affärer). Valideringens avkastning är genomets storlek och agenten
  handlar sin riskklass, oftast mindre, så förlustgränsen är generös med
  avsikt: den fångar en strategi som fallerar, inte ett lugnt kvartal.
- **Följd:** som ett riskklassbrott. Positionerna stängs normalt
  (`strategy_contract_breach_exit`), versionen får en append-only
  `failed_in_paper`-dom (`strategy_paper_verdicts`, `policy_version =
  strategy-probation-v1`, med kontrollens siffror som evidens) som varje
  senare tilldelning vägrar, och agenten pausas (`lifecycle_decisions` med
  samma policyversion). Den automatiska ersättningen ger den sedan nästa
  validerade strategi.
- **Kontrakt för tilldelade versioner:** en version från operatörs- eller
  systemtilldelningen (migration 114) bär ingen valideringssammanfattning
  själv; kontraktet läses då ur dess validerade kandidats
  `validation_summary` och fryses i `strategy_contracts` vid första
  användningen.
- **Utanför:** Agent #1:s autonoma genom (egen fast policy), Championen
  (egen hälsospärr och automatisk rollback) och agenter vars version saknar
  kontrakt (legacy). Utan kontrakt, start eller equity 90 dagar bakåt
  döms ingenting (fail closed, ingen dom utan bevis). Inget här ändrar Risk
  Guard, en riskklassgräns eller LIVE.

Status: `PAPER_STRATEGY_PROBATION_ENABLED=true` sedan 2026-10-28 17:18:46Z
(ägarens ja); kontrakten för de fem strategier agenterna och Shadow handlar
skrevs 17:18:45Z. Ingen agent har 90 dagar på sin version än, så inget
bedöms förrän tidigast i slutet av januari 2027.

Promotion Gate v2 is the only component allowed to convert the frozen promotion evidence package into a Champion-registry decision. Each immutable `PromotionEvidenceSnapshot v1` identifies the exact Shadow run, Shadow evidence fingerprint, frozen Champion baseline/config/metrics, historical economic and window-consistency evidence, retrospective regime evidence and Evidence Policy snapshot. Decisions are append-only and lifecycle-linked with `evaluation_sequence_number` and `previous_evaluation_id`; identical policy/evidence fingerprints are idempotent. `PROMOTED` means the complete evidence package passed. `REJECTED` means sufficient evidence exists and the Challenger failed. `DEFERRED` means more evidence is required and records an explicit `next_evaluation_condition`. `INVALIDATED` means the comparison itself is no longer valid, for example because the Champion changed. A stale baseline is therefore never treated as Challenger failure. PROMOTED appends a new `champion_history` row with `previous_champion_version_id` preserved for rollback provenance. Promotion changes no PAPER agent, Risk Guard, order flow or LIVE authority; `execution_authority=false` remains explicit. Since P8a (migration 112) every strategy version has a venue and market type (NULL = a pre-existing Kraken SPOT version), the gate rejects a futures Challenger (`futures_champion_requires_owner_decision`) and a Challenger of another venue or market type (`champion_market_mismatch`) before weighing evidence, and a trigger on `champion_history` refuses the same for every writer (`docs/multi-venue-inventory.md`, "Börs och marknadstyp på strategier (P8a)").

Promotion evaluations preserve `primary_reason_code`, the complete `reason_codes[]`, structured `reason_details`, and any `next_evaluation_condition`. Challenger current status remains derived from the latest append-only event. Lifecycle aggregates such as first/latest evaluation time and evaluation counts are derived from append-only decisions rather than duplicated as mutable Challenger columns.

### Evidensgolv i kod (`evidence-floors-v1`, S2b)

Forskningsgrindens trösklar är kod (`EVIDENCE_MINIMUMS` och
`EVIDENCE_MAXIMUMS` i `backend/app/config.py`,
`docs/self-improving-system-plan.md`, S2). En inställning (`.env` eller
konstruktor) får bara skärpa dem; ett lösare värde gör att `Settings` vägrar
ladda, så tjänsten startar inte i stället för att släppa igenom svagare
evidens. Golven är lika med standardvärdena och VPS-värdena som verifierades
2026-10-27, så inget befintligt beteende ändras. Samma golv gäller sparade
D4-testplaners framgångskriterier (`_criteria_settings` i
`historical_parent_child_comparison.py`): en plan med lösare krav vägras.

| Inställning | Golv |
| --- | --- |
| `RESEARCH_CHALLENGER_MIN_WINDOWS` | ≥ 4 |
| `RESEARCH_CHALLENGER_MIN_TRADES` | ≥ 10 |
| `RESEARCH_CHALLENGER_MIN_SHARPE` | ≥ 0,5 |
| `RESEARCH_CHALLENGER_SYMBOL_MIN_WINDOWS` | ≥ 20 |
| `RESEARCH_CHALLENGER_SYMBOL_MIN_TRADES` | ≥ 50 |
| `RESEARCH_CHALLENGER_MAX_DRAWDOWN_PCT` | ≤ 20 |
| `RESEARCH_MAX_VOLUME_PARTICIPATION_PCT` | ≤ 0,10 |

Inte golvade här, med avsikt: fönsterlängder, purge och embargo (1m-profilen
sätter dem per körning), `PAPER_SLIPPAGE_BPS` och avgifterna (avgiftskällan
byts till OKX i S2, avsnitt 6b). Ett test som behöver lägre värden för en
liten syntetisk serie sätter dem med `Settings().model_copy(update=...)`,
som går förbi validatorn; produktionskod gör aldrig det. Att sänka ett golv
kräver en kodändring i en granskad PR och ett nytt `EVIDENCE_FLOORS_VERSION`.

### Första Champion utan validerad baslinje (S2, ägarens alternativ A)

Ägarbeslut 2026-10-27: Champion-baslinjen är en validerad strategi, aldrig
"högst equity". PAPER Shadow seedar sin incumbent automatiskt ur en agent
(`paper_shadow.ensure_incumbent_champion`, `champion_history` med
`action = seeded`, `reason_code = paper_incumbent_seed`); i produktionen är
det den pausade legacy-agenten `news-reactive-day` (version `f82e7a66`),
aldrig validerad. Seeden ligger kvar som den referensstrategi Shadow behöver
för att köra (kolumnen `champion_strategy_version_id` är NOT NULL), men
Promotion Gate (`is_unvalidated_incumbent_seed` i `promotion_gate.py`)
behandlar den inte som en baslinje:

- **Champion-relativa krav tillämpas inte** när den aktuella Champion är
  seeden: Championsidans `actionable`-golv och båda deltan
  (`mean_action_quality_not_superior`, `positive_action_rate_not_superior`)
  sparas men fäller inte. `checks.champion_baseline_validated = false` och
  `reason_details.first_champion_without_validated_baseline` visar det.
- **Alla absoluta krav gäller oförändrat:** observationer, Challengerns egna
  `actionable`-golv, kvalitet > 0, positiv andel ≥ 50 %, historisk evidens
  (buy & hold och SMA eller riskjusterade vägen), drawdown, netto-PnL,
  kostnadsevidens, Evidence Policy eller operatörens substitut, regimer.
- **Ingen återgång till seeden:** den första Champion skrivs med
  `previous_champion_version_id = NULL` och `reason_details.first_champion =
  true` (seedens version i `replaced_unvalidated_seed_version_id`), så den
  automatiska rollbacken aldrig kan välja seeden.
- Regeln ingår i `promotion_policy_snapshot`
  (`first_champion_without_validated_baseline`), så policyfingeravtrycket
  ändras och pågående Challengers får ett nytt beslut.

Följd: den Challenger som först klarar Shadow och grinden blir den första
Champion. Därefter blir de andra Shadow-körningarna inaktuella
(`stale_champion_baseline`) och körs om mot den nya, validerade Champion,
som de då måste slå. En `PROMOTED` ger som förut bara en `PENDING`-aktivering;
inget handlar förrän `PAPER_CHAMPION_EXECUTION_ENABLED` slås på (ägarens
beslut).

**Aktiveringen av den första Champion** (`PENDING → ACTIVE`,
`PostgresPaperActivationRepository.transition`): en uppgradering tar över
agenten som körde den föregående Championens version och skapar aldrig nytt
kapital. Den första Champion har ingen föregående version, så den tar i
stället över agenten bakom seeden den ersatte (`reason_details.first_champion
= true` och `replaced_unvalidated_seed_version_id` → seedens
`champion_history.reason_details.source_agent_id`), med samma krav som annars
(PAPER-agent, `active` eller `paused`, inte stoppad, inga öppna positioner,
aldrig Agent #1). En RETIRED seedagent vägras (RETIRED är terminalt). Seeden
blir fortfarande inget rollbackmål: `previous_champion_version_id` förblir
`NULL`. Före rättelsen 2026-10-28 vägrade övergången med "Champion upgrade is
missing previous Champion provenance", så en första Champion kunde aldrig
aktiveras (`tests/test_first_champion_baseline.py`).

Status: i produktionen sedan 2026-10-27 17:09Z (paper-shadow på `005123a5`);
aktiveringsrättelsen i produktionen sedan 2026-10-28 14:41Z (`3a153ef5`, nu
`a36d8ce8`).

### `promotion_gate_v2` – riskjusterad väg

**Status:** Implementerad 2026-10-20 (`promotion_gate_version =
promotion-gate-v2`). Driftsatt på VPS:en 2026-10-20 (PAPER Shadow-workern,
där Promotion Gate körs, på release `d09157f`).

**Varför:** `v1` kräver att en strategi slår fullt investerade benchmarks i
rå avkastning. Det är matematiskt omöjligt för en strategi med låg
exponering (~10%) i tjurmarknader. `v2` lägger till ett riskjusterat
alternativ (Sharpe ≥ 0,5) så att riskskalade strategier kan bli
Champion/PAPER på kvalitet istället för rå avkastning.

**Logik:** `(raw_benchmark_checks) OR (risk_adjusted_checks)`. De råa
kontrollerna (`beats_buy_and_hold_mean`, `beats_sma_trend_mean` i
`challenger_eligibility.checks`) är oförändrade och prövas först; bara när
någon av dem har fallit prövas den riskjusterade vägen
(`risk_adjusted_benchmark_path` i `promotion_gate.py`). Den godtas bara från
en `challenger-eligibility-v2`-sammanfattning som är `eligible` via
`paths.risk_adjusted` med alla fem `risk_adjusted_checks` godkända, och
grinden kontrollerar dessutom mot egna konstanter att varje symbols
fönster-Sharpe är ≥ 0,5 och att drawdown är ≤ 20 %. En lägre
forskningsinställning (`RESEARCH_CHALLENGER_MIN_SHARPE`) kan alltså inte
vidga promotion. Allt som saknas fäller vägen (fail closed): sparade
v1-sammanfattningar och sammanfattningar med en symbol utan historik
(`missing_history_for_symbol`) kan inte använda den.

**Båda vägarna kräver:** minst 4 fönster, minst 10 trades, positiv
snittavkastning, max drawdown ≤ 20%.

**Utdata:** beslutet får `promotion_gate_version`. Godkänd riskjusterad väg
syns i `reason_details.benchmark_path` (`path = risk_adjusted`, Sharpe per
symbol); avvisning ger som förut `benchmark_underperformance`, nu med
`reason_details.benchmark_underperformance.risk_adjusted_path.failed`.

**Versionering:** `policy_snapshot` (sparad och fingeravtryckt med varje
beslut) får `promotion_gate_version` och `risk_adjusted_benchmark_path`.
Sparade beslut utan fältet är `promotion-gate-v1` och räknas aldrig om.
`policy_version` förblir `paper-promotion-gate-v2` (databasens
check-constraint i migration 039 kräver det värdet); det nya
policy-fingeravtrycket gör att en Challenger som utvärderas igen får ett
nytt, append-only beslut i stället för det gamla idempotenta.

**Påverkar inte:** PAPER, Risk Guard, LIVE. Endast Promotion Gate. Ett
`PROMOTED`-beslut ger som förut bara en `PENDING`-aktivering; PAPER Shadow,
Evidence Policy och alla andra Promotion Gate-krav gäller oförändrat.

**Fönsterkonsistens (riskjusterad väg, 2026-10-20):** grinden kräver att
medianen av alla fönsters avkastning är > 0 (`poor_window_consistency`).
Fönster utan trades har 0 % avkastning, så en strategi med låg exponering
får median 0 utan att ha förlorat något. När benchmarkjämförelsen har
godkänts via den riskjusterade vägen får medianen i stället räknas över
exponerade fönster (fönster med `trade_count > 0`):
`median_exposed_window_return_pct > 0` med minst 4 sådana fönster
(`risk_adjusted_window_consistency`). En strategi som klarar de råa
benchmarks får inget alternativ. `window_consistency` i evidensen får
`exposed_windows` och `median_exposed_window_return_pct`; det ändrar
evidensens fingeravtryck, så en Challenger som utvärderas igen får ett nytt
beslut. Godkänd väg syns i `reason_details.window_consistency_path`.

**Trendföljning v3 kvalificerar historiskt.** Med de verkliga fönstren
(BTC/USD Sharpe 0,6498, ETH/USD 1,0864, drawdown 2,59 %) godkänns
benchmarkjämförelsen via den riskjusterade vägen, och fönsterkonsistensen
via exponerade fönster: medianen över alla 48 fönster är exakt 0 (21
positiva, 8 utan trades), över de 40 exponerade +0,243 %. Per symbol är
medianen över exponerade fönster negativ för BTC/USD (−0,278 %, 8 av 20
positiva) och positiv för ETH/USD (+0,576 %, 13 av 20); grinden mäter som
förut poolat över symbolerna. Det som återstår före PAPER: PAPER håller nu
en rule-spec-Champion i `research_max_hold_minutes` (90 dagar för v3),
sätter ATR-startstoppet från `research_entry_risk` (3×ATR(14) på 1d, inget
fast mål), flyttar upp stoppet med chandelier-trailingen och köper inte till
en öppen position. v3:s genom är därmed PAPER-kompatibelt, och PAPER och
PAPER Shadow räknar v3:s 1d-snapshot på 240 stängda candles
(`research_history_candles`, se "Research history window"), så
`ema_200_warmup_complete` kan bli sann. PAPER Shadow mäter v3 med daglig
Shadow (`paper-shadow-daily-v1`): en observation per symbol och dygn,
24-timmars avkastning, minst 60 observationer och 10 handlingsbara per sida
(cirka 30 dagar). Därmed är alla beslut från 2026-10-20 genomförda i kod
och driftsatta (alla tjänster på `d09157f`, migration 088 tillämpad, se
`docs/staged-backend-release.md`). v3 blev Challenger via operatörsvägen
2026-10-20 (`817e1a99…`, se "Operatörsväg för manuella kandidater"; den
automatiska vägen kan aldrig ta en `manual`-kandidat dit) och är i daglig
PAPER Shadow (körning `96f09809…`, startad 17:28:16 CEST). Första
observationen kommer vid första Intelligence-körningen efter 01:00 UTC; efter
cirka 30 dagar bedömer Promotion Gate. Därefter krävs operatörens PENDING →
ACTIVE för PAPER.

## Champion PAPER Activation v1

Champion registry status and PAPER execution authority remain separate concerns.

~~~text
champion_history
      |
      v
paper_strategy_activations (immutable)
      |
      +--> paper_strategy_activation_events (append-only)
      |      PENDING -> ACTIVE
      |      ACTIVE -> DRAINING / SUSPENDED / REVOKED
      |      SUSPENDED -> ACTIVE / REVOKED
      |      DRAINING -> REVOKED
      |
      +--> current_paper_strategy_activations (read-only view)
      |
      +--> paper_strategy_activation_agents
             |
             v
        canonical Champion PAPER agent
             |
             v
       Activation Authority Gate
             |
             v
          Risk Guard
             |
             v
         PAPER execution
~~~

Every promoted Champion first becomes an immutable `PENDING` activation. The activation copies the exact Promotion Gate `evidence_fingerprint`; it never recomputes it. Each authority event stores `state_machine_version=activation-state-machine-v1`, actor, reason and evidence. Activation status is derived from the latest append-only event rather than stored as mutable truth.

A valid transition to `ACTIVE` upgrades the existing incumbent PAPER agent in place instead of provisioning a replacement agent. The target must resolve from immutable Champion/activation provenance and must be flat before the swap. The agent keeps its ID/number, lineage, generation, birth capital, current capital/account, lifecycle state/policy, Risk Guard policy and reproduction history while `genome` + `strategy_version_id` move to the exact immutable `strategy_version.config_snapshot`. Every swap is recorded append-only in `agent_strategy_assignments`. While the exact activation is ACTIVE the agent uses `execution_role=champion`; it remains in normal lifecycle evaluation and may reproduce under the existing 300% birth-capital rule. Reproduction does not inherit Champion activation authority: children keep the existing `evolution` role and normal execution gates. Research-only strategy types remain globally blocked without exact Champion PAPER authority.

The Activation Authority Gate runs before the existing deterministic Risk Guard. `ACTIVE` may request entries and exits. `DRAINING` and `SUSPENDED` block new entries while preserving exits and protective execution. `REVOKED` is terminal and may only be applied after the canonical Champion agent is flat.

Two separate kill switches preserve rollout safety:

~~~text
PAPER_CHAMPION_ACTIVATION_ENABLED=false
PAPER_CHAMPION_EXECUTION_ENABLED=false
~~~

Activation registration may be enabled independently so promoted Champions can be recorded as `PENDING`. `PENDING -> ACTIVE` fails closed while Champion execution is disabled and additionally requires explicit `no_lookahead_approved=true` plus `operator_approved=true`. No MANUAL_OVERRIDE activation reason exists in v1; only `PROMOTION_GATE_PROMOTED` and `ROLLBACK` are valid.

Regime-controlled activation remains a later, separately versioned policy. v1 does not invent regime thresholds inside the activation service.

Promotion Gate v2 is functionally frozen after hardening, with one deliberate change since: `promotion-gate-v2` (2026-10-20) accepts the risk-adjusted path of `challenger-eligibility-v2` as an alternative to the raw benchmark comparison (see "`promotion_gate_v2` – riskjusterad väg"). Historical promotion evidence fails closed unless net PnL, execution-cost evidence, drawdown evidence, window consistency and retrospective regime evidence are present; bad economics, excessive drawdown or poor window consistency cannot promote. The current Shadow floors of 192 matured observations and 24 actionable signals per side are explicitly provisional and uncalibrated. They may only change through the separate Evidence Calibration process after genuinely independent forward evidence exists. Exception, by explicit operator decision on 2026-10-20 rather than calibration: daily strategies use the daily Shadow with its own floors of 60 daily observations and 10 actionable signals per side (see "Daily Shadow" above). These are equally provisional and uncalibrated.

## Operator strategy assignment (migration 114)

**Owner decision 2026-10-25:** PAPER is the test environment, so the
operator may give an agent a validated research strategy directly, without
the Champion path (Promotion Gate, PAPER Shadow, activation), to see how it
trades on live prices. `backend/app/services/operator_strategy.py`,
`backend/scripts/assign_agent_strategy.py`.

- **Only the operator assigns.** `assign_agent_strategy.py assign
  --agent-number N --strategy-number M --operator <id> --motivation "…"` is a
  dry run that prints the agent, the strategy, the new plan
  (`agent_plan.explain_genome`) and every refusal; `--operator-approved`
  writes. `revert` restores the agent exactly; `show` prints its current
  plan. No agent, evolution step, advisor or AI writes an assignment.
- **What an assignment does.** In one transaction under the agent's row
  lock: freezes the strategy's `strategy_versions` row (creating
  `operator-candidate-<id>` for a validated candidate without one), records
  the previous genome, strategy version, role, trading style and hold limit in
  `operator_strategy_assignments` (at most one active row per agent), and
  swaps the agent's genome in place for the frozen `config_snapshot` with
  `execution_role = 'operator'`. The agent keeps its id, number, capital,
  lineage, lifecycle and Risk Guard policy; the hold limit becomes the
  strategy's `research_max_hold_minutes`.
- **Refused** (`assignment_refusals`): not an active PAPER agent, Agent #1
  (reserved for the autonomous trader; allowed only with `--include-agent1`,
  the owner's decision of 2026-10-25, and never while
  `AGENT1_AUTONOMOUS_TRADER_ENABLED` is true: revert her assignment before
  enabling the autonomous trader), the Champion, open positions (flat
  first, like a Champion upgrade), a candidate that is not validated /
  challenger / promoted or not `research_rule_spec_v1`, a non-SPOT strategy
  version or a non-long direction (futures and SHORT are a later, separately
  reviewed step), and anything PAPER cannot run as validated
  (`strategy_lab_paper_capabilities.genome_blockers`: PAPER's activation
  check, the fast-cadence and synthetic-timeframe gaps).
- **PAPER execution.** The colony reads the active assignments once per
  cycle (`_operator_assignments`; off, not PostgreSQL or unreadable = none)
  and lets an `operator` agent run its research genome only while
  `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED` is true and the agent's
  `strategy_version_id` equals its active assignment
  (`operator_paper_authorized`); otherwise the genome holds, as any research
  genome without authority. The paper feature history accepts the same
  check. Risk Guard, the research entry risk, research exits, the ATR trail
  and hold limits are those a Champion gets; nothing Champion-specific
  (Promotion Gate, health halt, automatic rollback, `champion_history`)
  applies. An operator agent goes through the normal lifecycle and may
  reproduce like a Champion: its children keep the `evolution` role
  (`reproduction_events.parent_execution_role` accepts `operator`).
- **Closing positions first** (`backend/scripts/close_agent_positions.py`,
  owner decision 2026-10-25): an agent that should switch but holds a
  position may be closed by the operator instead of waiting for its own
  exits. A dry run lists the open positions; `--operator-approved` closes
  them through the colony's own lifecycle path
  (`_close_all_positions_for_lifecycle`): a CLOSE decision, Risk Guard's
  forced-exit approval with reason `operator_close:<operator>:<reason>` and
  the normal PAPER fill at the latest price with fees and slippage. A
  position the colony closed in the meantime is refused `no_open_position`,
  so nothing closes twice; run it right after a colony cycle. SPOT only,
  one agent, never LIVE.
- **Migration 114** (`114_operator_strategy_assignments.sql`, additive):
  the table and the widened `agents.execution_role` and
  `reproduction_events.parent_execution_role` checks. Apply it before moving
  the workers that read it (colony) and before using the script: Deploy VPS
  `migrate` with that file, or `--apply-explicit
  114_operator_strategy_assignments.sql --acknowledge-legacy-ledger`.
- Tests: `backend/tests/test_operator_strategy.py` (authority and flag,
  fail-closed colony read, feature history, refusals, script dry run,
  approval and revert, migration, a PostgreSQL round trip).

## Autonomous replacement (migration 119)

**Owner decision 2026-10-27** ("the whole system is self-running: it
creates new strategies, validates them and has them ready to replace"). When
the risk classes (v2) pause an agent because its strategy failed in PAPER,
the colony gives that agent the next validated strategy through the
operator assignment path above, with the system as the writer.
`backend/app/services/autonomous_replacement.py`, behind
`PAPER_AUTONOMOUS_REPLACEMENT_ENABLED` (default off).

- **Who is replaced.** Only an agent whose latest `lifecycle_decisions`
  row is the risk class `pause` (`policy_version` `risk-class-policy-*`)
  or, since S4 step C, the probation's `pause` after a contract breach
  (`strategy-probation-*`, "PAPER probation against the strategy
  contract"):
  `status = 'paused'`, PAPER, not RETIRED. An agent the operator paused, or
  that the lifecycle retired, is never touched. The step runs at the start
  of every colony cycle, before the cycle's agents are read
  (`run_autonomous_replacements`; off, not PostgreSQL or an error = nothing,
  logged `[colony] autonomous replacement …`).
- **The pool and its order** (`candidate_pool`, `rank_candidates`): every
  manual `validated` / `challenger` / `promoted` `research_rule_spec_v1`
  candidate without a `failed_in_paper` verdict (on the candidate or its
  version) that no active agent trades or holds an assignment for (two
  agents never run the same strategy), ranked by the evidence it already
  earned: a Promotion Gate `PROMOTED` first, then a completed PAPER Shadow
  (`paper_shadow_results`), then a Challenger, then a plain validated
  candidate; newest `updated_at` first within a tier. The first one the
  **unchanged** `assignment_refusals` allow is taken (`allow_paused` lets
  the paused agent through; everything else — Agent #1, the Champion, open
  positions, non-SPOT, non-long, PAPER blockers — refuses as for the
  operator). Nothing is lowered to find a strategy.
- **What the replacement writes** (`replace`, one transaction under the
  agent's row lock; the agent must still be paused and flat): the failed
  strategy's assignment becomes `replaced` (`reverted_at`, `reverted_by =
  system:autonomous-chain`); a new `operator_strategy_assignments` row with
  `operator = system:autonomous-chain`, the fixed motivation and a
  `system_decision` in its provenance (`autonomous-replacement-v1`, the
  evidence tier, the failed version, the skipped candidates); the version is
  frozen as the operator path does (`operator-candidate-<id>`); the agent's
  genome, `strategy_version_id`, `execution_role = 'operator'`, trading
  style and hold limit are swapped in place and `status` goes back to
  `active` with a `lifecycle_decisions` row `decision = resume` (no
  transition). On its first cycle the risk classes see the changed version
  and give it **LOW** with the current net equity as the new baseline and
  peak (`strategy_version_changed`), so the failed strategy's drawdown never
  counts against the new one.
- **No strategy available.** The agent stays paused and gets one `waiting`
  row in `agent_strategy_replacements` (unique per agent while waiting) with
  `checks` (cycles that looked), `last_checked_at`, `last_reason`
  (`no_validated_strategy_available`, or an agent-side refusal such as
  `agent_has_open_positions:1`) and the skipped candidates in `evidence`;
  the row becomes `replaced` with the assignment id when a strategy
  arrives. That row is the dashboard's signal (the API and UI reading are a
  later step); until then
  `select agent_id, status, checks, last_reason from agent_strategy_replacements where status = 'waiting'`.
- **What stays as before.** The agent trades the new strategy only while
  `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED` is true and its version equals
  the active assignment (`operator_paper_authorized`); Risk Guard, exits,
  hold limits, the risk class limits and the strategy version binding are
  unchanged; `assign_agent_strategy.py --revert` can still take the system's
  assignment back. No Champion, futures, SHORT or LIVE.
- **In production:** migration 119 applied 2026-10-27 21:03:15Z and
  `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED` on since 21:07:59Z (owner's
  decision); no agent has been paused by its risk class yet, so nothing has
  been replaced. Agent #1 is never replaced (the unchanged refusals reserve
  her for the autonomous trader): a failure leaves her waiting with
  `agent1_is_reserved_for_the_autonomous_trader`.
- **Migration 119** (`119_autonomous_replacement.sql`, additive): widens
  `operator_strategy_assignments.status` with `replaced` (closed rows carry
  `reverted_at`) and adds `agent_strategy_replacements`. Apply it before
  switching the colony to a release with the flag, and before enabling it:
  `--apply-explicit 119_autonomous_replacement.sql --acknowledge-legacy-ledger`.
- Tests: `backend/tests/test_autonomous_replacement.py` (tiers and ranking,
  shared-strategy exclusion, the unchanged refusals, agent-side refusals
  that stop the search, the colony pass with one strategy and two agents, a
  refused write, the flag default, the migration, and the PostgreSQL round
  trip: pause by the risk class only, waiting counted per cycle, the
  replacement's rows, the resume decision, no verdict on the new strategy,
  no second replacement of an active agent).

## Strategy version binding (S2, `PAPER_STRATEGY_VERSION_REQUIRED`)

`docs/self-improving-system-plan.md`, "S2. Stäng sidodörrarna". A trading
agent's stored genome must be exactly the frozen
`strategy_versions.config_snapshot` its `strategy_version_id` points at, so
what was validated and recorded is what trades. The colony reads the
version's snapshot with the active agents (`get_active_agents`, one left
join) and `_apply_strategy_version_gate` (`colony.py`, policy
`strategy-version-binding-v1`) compares canonical fingerprints:

- `strategy_version_missing`: the agent has no version.
- `strategy_version_snapshot_unavailable`: the snapshot could not be read
  (also the Supabase backend, which does not join it).
- `genome_differs_from_strategy_version`: the stored genome differs.

Only a BUY is affected. With the flag on (default off) such a BUY becomes a
HOLD (`strategy_version_gate=<reason>`, `paper_entry_allowed = false`);
SELL, stops, protective exits and every other action are never held. With
the flag off nothing changes, but every BUY records
`strategy_version_binding` (`bound`, `reason`, `enforced`) in its decision
snapshot, so the effect of turning it on can be read from stored decisions
first. Agent #1's active genome is versioned by her own generations and is
exempt.

How agents get a version today: the Champion activation and the operator
assignment (`scripts/assign_agent_strategy.py`) both copy the version's
snapshot into `agents.genome` and set `strategy_version_id`. Verified
2026-10-27 (read-only, VPS session): the three active agents (#1, #3, #4,
all `operator`) have versions whose snapshot equals their genome; the two
legacy `weighted_signal` agents (#2, #5) have none and are paused. With the
flag on a paused legacy agent cannot enter again until it gets a version
through one of those paths. No PAPER, Risk Guard, LIVE or permission
change; turning the flag on changes PAPER behaviour and is the owner's
decision.
Status: deployed to the colony 2026-10-27 15:49Z (`c74501e3`), flag off;
the first BUY decisions record `bound = true` for the operator agents. Flag
on since 2026-10-27 16:33Z (owner's decision); no BUY held so far.

## Risk classes (S2, `PAPER_RISK_CLASSES_ENABLED`, migration 117)

Owner decision 2026-10-27: the system, not a person and not the genome,
chooses how much risk an agent may take, and a strategy that does badly is
out. `backend/app/services/risk_classes.py` (`risk-class-policy-v2`) holds
the rules as code; no agent, evolution, advisor or AI can change them.

| Class | Risk per trade | Largest position | Drawdown = strategy failed | Half of it = one class down |
| --- | --- | --- | --- | --- |
| LOW | 0.5 % | 25 % | 15 % | (LOW only fails) |
| NORMAL | 1 % | 50 % | 25 % | 12.5 % |
| HIGH | 2 % | 75 % | 35 % | 17.5 % |

v1 (10 / 20 / 30 %, death = RETIRED) ran in production from 2026-10-27
18:10Z until v2 replaced it the same day: validation allows a 20 % drawdown
at 1 % risk per trade, so a LOW agent at half that risk is expected to see
about 10 %, and the v1 line sat on the validated swing instead of above
it.

- **Start:** an agent without a class, or one whose strategy version changed,
  starts in LOW with its current net equity as the baseline.
- **Drawdown** is measured from the highest net equity since the class
  started (`agent_risk_class_peaks`, raised by the colony every cycle, may
  only rise), not from the agent's lifetime peak.
- **Review:** after at least 30 days and 20 closed trades in the class, net
  equity above the baseline (after fees) moves the agent one class up, below
  it one class down. Every move starts a new baseline and peak.
- **Failure:** drawdown at the class limit closes the agent's positions
  through the normal forced-exit path (`risk_class_failure_exit`), writes
  the strategy version the agent traded an append-only `failed_in_paper`
  verdict (`strategy_paper_verdicts`, migration 118: UPDATE, DELETE and
  TRUNCATE refused) and pauses the agent: `status = 'paused'`, the
  lifecycle state untouched, and a `lifecycle_decisions` row (`decision =
  pause`, no transition, policy `risk-class-policy-v2`). The strategy is
  judged, not the agent: a failed version is refused by every later
  assignment (`assignment_refusals`: `strategy_failed_in_paper`), while the
  paused agent can trade again once it gets a new validated strategy. While
  a close is pending the agent makes no new decisions.
- **Sizing:** the colony puts the class in `RiskContext.risk_class`;
  `evaluate_risk` then uses the class's risk per trade and largest position
  instead of the genome's (the genome's stop, entry-cash share and ATR plan
  are unchanged). Futures sizing reads the same largest position. Exits are
  never sized by a class.
- **Colony caps:** the colony's daily loss and total exposure caps are
  derived from the agents' classes (equity-weighted mean of a quarter of the
  drawdown limit, and of the largest position), never above 5 % and 60 %.
  `COLONY_MAX_DAILY_LOSS_PCT` / `COLONY_MAX_TOTAL_EXPOSURE_PCT` may only
  tighten them. The dashboard's colony risk figures still show the settings;
  the colony log line `[colony] risk guard` shows the caps in force.
- **Record:** every class an agent gets is an append-only
  `agent_risk_class_events` row (UPDATE, DELETE and TRUNCATE refused).
- **Exempt:** Agent #1's autonomous genome keeps its own fixed policy
  (`autonomous_trader_risk_policy.py`).

Status: deployed 2026-10-27 (migration 117 applied 17:19Z, colony on
`bd2131cd`), flag off.

With the flag off (default) nothing changes. Turning it on changes PAPER
sizing (today's operator agents start in LOW, half of today's 1 % / 50 %) and
can pause agents, so it is the owner's decision; apply migrations 117 and
118 first. On in production since 2026-10-27 18:10Z (owner's decision; the
three operator agents got LOW at 18:11:21Z with baselines 100.00 / 97.40 /
97.27).

## Shared AI Intelligence

AI research is shared by the colony so agents do not pay to rediscover the same market state independently.

Current roles:

~~~text
Gemini
  optional event/news classification and interpretation
  Google Search discovery currently disabled

DeepSeek
  quantitative interpretation of deterministic measurements

Claude Sonnet 5 — Macro Agent
  macro and cross-asset interpretation only
  separate persisted role/output/cost/shadow metrics

Claude Sonnet 5 — Critic Agent
  independent adversarial risk review
  emits risk_level / block_entry warnings only
  separate persisted role/output/cost/shadow metrics

OpenAI Research Critic
  optional Research Learning rule/evidence review
  resolved through the provider-neutral research_rules_critic role
  no legacy Kimi API key is required

OpenAI
  synthesis / explanation only
  cannot create or alter BUY / SELL / HOLD
~~~

The deterministic Quant worker runs every 60 seconds. DeepSeek Quant interpretation follows the 15-minute Intelligence cadence. Macro runs on DeepSeek Flash (`deepseek-flash`) with thinking explicitly disabled (`thinking.type=disabled`, no `reasoning_effort`), a cost measure that keeps the Claude-era prompt, JSON contract and cache rules; its answer is refreshed every 3 hours by default (`MACRO_ANALYSIS_CACHE_SECONDS=10800`), and only cache produced by the active Macro provider/model may be reused, so the first cycle after the switch recomputes. Because DeepSeek JSON mode only guarantees syntax, `validate_macro_output` checks the fields after parsing: an unknown `macro_regime` becomes `neutral` and the raw value plus every coercion is persisted in `macro_output_validation`. The kill switch keeps its name, `CLAUDE_MACRO_ENABLED`. Python calls the separate Claude Sonnet 5 Critic only when DeepSeek direction and the Macro regime disagree. OpenAI synthesis is conditional on that conflict/risk path and has no decision authority. `scripts/compare_macro_models.py` replays recent real Macro inputs through both Claude Sonnet 5 and DeepSeek Flash and reports label agreement, latency and cost.

Gemini Google Search discovery is currently disabled with NEWS_RESEARCH_ENABLED=false. When local market-event feeds are enabled, deterministic Python ingestion supplies the news/event context instead of giving an LLM open-ended discovery control. News Hardening v1 applies a bounded market-event freshness window (24 hours by default) to timestamped directional events while retaining explicit macro observations such as BLS/BEA releases as non-directional context. Directional News Score v2 sums signed per-event risk strength and ignores neutral or observation-only events, preventing a single medium-confidence headline from normalizing to a full +/-1 signal. GDELT remains implemented but is gated behind GDELT_NEWS_ENABLED=false by default because live VPS verification showed repeated rate limiting, non-JSON responses and roughly 30-second failed requests even after provider-compliant cooldown. Alpha Vantage NEWS_SENTIMENT is premium-only and is therefore gated behind ALPHA_VANTAGE_NEWS_ENABLED=false by default even when an API key is configured. SEC press releases use the current canonical RSS endpoint and text-feed HTTP requests follow redirects, preventing a successful SEC redirect from being parsed as an empty XML body. Deterministic event-risk labels are calibrated to the reachable local-feed scale: low < 0.20, medium < 0.30, high < 0.40 and critical >= 0.40. Risk Guard uses 0.40 as the default max_event_risk threshold unless a genome explicitly overrides it, so critical Fed/SEC events can actually block new entries. Individual feed failures remain fail-soft. News remains disabled by default until PAPER activation is explicitly configured.

In Python-chief mode, AI output is advisory. DeepSeek Flash Macro provides the configured macro interpretation; DeepSeek remains primarily analytical/shadow because the numeric Quant component comes from deterministic Python. Claude Critic is a separate agent role and may only reduce risk through structured flags. OpenAI is not part of the trade score and its synthesis call is fail-soft. Final trade actions are produced by deterministic Python and then passed through deterministic Risk Guard. With the feature flag disabled, the legacy OpenAI chief-decision path remains available for compatibility.

## Agent strategy

The initial colony contains five generation-0 lineages:

~~~text
momentum-day
balanced-day
news-reactive-day
conservative-day
macro-swing
~~~

Each genome controls:

- component weights for Quant / News / Macro, plus the legacy OpenAI-chief weight. In Python-chief mode that chief weight is structurally absent and, since `score-agent-availability-v2`, excluded from the score denominator (it is still reported as `neutral_reserve` in the decision snapshot);
- timeframe weights;
- primary and confirmation timeframes, and the News entry filter (step 5, see below);
- entry and exit thresholds;
- minimum confidence;
- risk per trade;
- maximum position allocation;
- stop loss;
- take-profit risk/reward;
- maximum drawdown;
- cooldown;
- maximum event-risk threshold;
- trading style.

### Agent plan (read-only, 2026-10-25)

Owner request: see how each PAPER agent trades and what its plan is. The
agent popup in the colony tile has a **Plan** tab (between Översikt and
Handelshistorik) backed by `GET /v1/agents/{agent_id}/plan`
(`backend/app/services/agent_plan.py`, read-only, PostgreSQL).

- **Explained from the genome, never hand-written.** `explain_genome` turns
  the genome the agent runs into codes with values: the strategy kind
  (`weighted_signal`: the AI-weighted seed genomes; `rule_spec`: fixed
  research rules; `two_sided`; `other`), direction and market, timeframes,
  whether it pays for AI calls, what makes it buy (score threshold and
  weights, higher-timeframe bias, news veto, or each entry rule with its
  comparison adapter written out, e.g. `ema_20 < ema_50`), what makes it
  sell (exit score or rules, stop, target, ATR trail, breakeven, partial
  exit, the futures swing stop, profit lock and exit confirmation) and its
  risk (risk per trade, largest position, entry cash, drawdown stop,
  cooldown, max hold; a seed genome's hold limit comes from the agent row).
  Fields it does not recognise are listed under "Övriga inställningar"
  rather than guessed at. A changed genome is a changed plan.
- **Latest decisions.** The ten newest `agent_decisions` rows with action,
  score and the stored `rationale_summary`, and what Risk Guard did with each
  (the latest `risk_evaluations` row: "Genomförd (12.19 USD)" or "Nekad:
  väntetid mellan affärer"; none for a HOLD, also not for its `strategy_hold`
  row). A strategy that keeps signalling
  BUY while it holds a position shows a refused BUY each cycle, never a
  second trade (`decisionOutcome`).
- **Trail wording.** An ATR trail without `activation_r` runs from the buy
  ("Trailing 3 × ATR från köpet").
- **Which strategy.** `strategy` names what the agent runs: the frozen
  `strategy_versions` row's source candidate (number, name, family) and, for
  an operator assignment, who assigned it and when ("#368 Daniel Pettersson ·
  multi-factor-trend-a-4h-stop · Tilldelad av andre"); an agent without a
  strategy version shows its seed family ("Startgenom: balanced-day").
- **Why each decision** (`explain_decision`, from the decision's own
  `strategy_snapshot`): for research rules every entry condition that did
  not hold, with the value it saw ("Uppfylls inte: mft_ema_bullish_240 =
  True (4h) – är false"), and any exit rule that fired; for AI-weighted
  genomes the score against the entry threshold, the Quant/News/Macro values
  and every filter or veto that blocked. Read from what the decision stored,
  never recomputed.
- **Open position on the colony card.** Under "Senaste affär" each agent
  card says how many positions are open now ("Öppen: 1" or "Ingen öppen
  position"), from the overview's open `positions`
  (`app/dashboard/colony-positions.ts`).
- **Words.** The dashboard words every code in Swedish and English
  (`t.colony.agent.plan`, `app/dashboard/agent-plan-model.ts`).
- Nothing here changes an agent, a genome, Risk Guard or PAPER. Tests:
  `backend/tests/test_agent_plan.py`, `app/dashboard/agent-plan-model.test.ts`.

### Human agent names (presentation only)

Migration `089_agent_human_names.sql` adds `agents.first_name`,
`agents.last_name` and the generated `agents.full_name`
(`first_name || ' ' || last_name`, NULL until both are set; indexed for
search). The names are metadata for the dashboard only: `id`, `lineage`,
`generation`, genome, strategy, Risk Guard and PAPER behaviour are
unchanged, and `lineage` stays the technical identity used by
`SEED_AGENT_GENOMES` and `knowledge_items`.

- **Lists** live in `backend/app/services/agent_names.py` (110 Swedish first
  names, 55 Swedish last names).
- **Last name = family.** A child inherits `parent.last_name` (also across
  generations); an agent without a parent (a generation-0 seed, including a
  reseeded lineage) starts a new family and prefers a last name nobody
  carries yet.
- **First name reuse gap.** A first name may not be drawn while it is held by
  any of the `FIRST_NAME_REUSE_GAP = 20` agents immediately before or after
  the new agent in `agent_number` order, so at least 20 other agents separate
  two uses. The draw is seeded by the agent id (reproducible dry runs).
- **At birth.** `PostgresColonyRepository.ensure_seed_agents` and
  `clone_agent` name the new agent in the same transaction, under the
  advisory lock `tradingcenter:agent_human_names`, inside a savepoint: a
  naming failure is logged and leaves the agent unnamed, it never blocks a
  birth. A child whose parent is still unnamed (backfill not yet run) is left
  unnamed rather than starting a false family. The Supabase repository does
  not name agents (its schema stops before 089).
- **Existing agents.** `backend/scripts/backfill_agent_names.py` (dry run by
  default, `--apply` writes) names every agent without a name in
  `agent_number` order with the same rules; existing names are kept.
- **Dashboard.** The overview and colony cards show `full_name` as the
  headline and `lineage · G<generation>` as a grey sub-line
  (`app/dashboard/agent-identity.ts`); an unnamed agent falls back to its
  lineage. Parent references read "child of Lars Svensson · balanced-day ·
  G1".

### Human strategy names (presentation only)

**Status:** live in the API. **Verified on the VPS 2026-10-20:** migration
090 applied with `--apply-explicit` (columns verified), API on release
`b3f88b2` (`api-verified=b3f88b21…`), backfill applied from that release:
89 of 89 candidates named. The research, learning and research-runner
workers were not moved, so candidates they create stay unnamed until they
run a release with this code or `backfill_strategy_names.py` is run again.

Migration `090_strategy_human_names.sql` adds
`strategy_candidates.first_name`, `strategy_candidates.last_name` and the
generated `strategy_candidates.full_name`, so every strategy shown in
Strategy Lab has a human name like the agents. Presentation metadata only:
`id`, `lineage`, genome, status, validation, Challenger, promotion and PAPER
are unchanged, and `lineage` stays the technical identity (checkpoints,
experiments, Knowledge Bank).

- **Same scheme as the agents** (`backend/app/services/strategy_names.py`,
  reusing the lists and draw functions of `agent_names.py`).
- **Last name = family = lineage.** A candidate has no parent, so every
  candidate of one `lineage` shares one last name (for example all versions
  and test periods of `trend-following-1d`); A and B variants with different
  lineages (`breakout-trend-v2-1h`, `breakout-trend-v2-1h-adx`) are separate
  families. A new lineage, or a candidate without one, starts a new family
  with the least used last name, counting strategy and agent families: an
  unused one while any remain, and once all 55 are taken the one the fewest
  families share.
- **First name reuse gap.** As for agents: `FIRST_NAME_REUSE_GAP = 20`
  candidates on either side in `(created_at, id)` order. Seeded by the
  candidate id, so a dry run shows what `--apply` writes.
- **No duplicate full names** (added 2026-10-20 after the first backfill
  gave three strategies the same name: research-video lineages are one
  family each, so families share last names and the 20-candidate first-name
  gap alone allowed a repeat). A first name already used with the
  candidate's last name is never drawn while the family has a free one
  (110 first names × 55 last names). Only a family that used all 110 may
  repeat a full name, and never within `FULL_NAME_REUSE_GAP = 30`
  candidates.
- **At creation.** All four `strategy_candidates` inserts
  (`create_manual_research_candidate`, `create_post_trade_candidate`,
  `create_advisor_candidate` and research-source extraction in
  `save_strategy_candidates`) name the candidate in the same transaction,
  under the advisory lock `tradingcenter:strategy_human_names`, in a
  savepoint: a naming failure (for example before migration 090) is logged
  and leaves the candidate unnamed, it never blocks a candidate. Research-
  source drafts that extraction replaces are deleted with their names.
- **Existing strategies.** `backend/scripts/backfill_strategy_names.py`,
  run from a release's `backend/` as `PYTHONPATH=$PWD .venv/bin/python
  scripts/…` (dry run by default, `--apply` writes; `--rename-duplicates`
  also gives every candidate whose full name an earlier one carries a new
  first name, the oldest keeps it and the family is unchanged) names every candidate without a
  name with the same rules; existing names are kept.
- **Strategy Lab.** Since 2026-10-21 Strategy Lab reads
  `GET /v1/research/strategies` and shows one row per strategy with its name,
  `#strategy_number` and every run (see "Strategy Lab: origin, test history
  and reusability"); the paragraph below describes the earlier per-experiment
  rows. `GET /v1/research/experiments` joins the experiment's
  candidate and returns `strategy_full_name` and `strategy_last_name` (null
  for experiments without a candidate, such as baselines). The Strategy Lab
  row showed the name as headline, `lineage · symbol · type · status` as the
  sub-line and the technical experiment name as tooltip (the helper
  `app/dashboard/strategy-identity.ts` was removed with the per-strategy
  rows; `labStrategyName` in `strategy-lab-model.ts` now falls back from the
  name to the candidate title and the lineage). `GET /v1/research/experiments/{id}` and the Knowledge
  Bank projection read the experiment unchanged.
- **Run numbers** (migration `091_strategy_and_experiment_numbers.sql`, the
  same pattern as `agents.agent_number` in 056). A strategy's name belongs
  to the strategy, so every run (experiment) of it carries the same name:
  trend-following v3 appears three times in Strategy Lab (ETH/USD, BTC/USD
  and an older BTC/USD run with another validation fingerprint). To tell
  rows apart without showing UUIDs, `strategy_candidates.strategy_number`
  and `research_experiments.experiment_number` number every row: existing
  rows in `(created_at, id)` order, new rows from a counter table
  (`strategy_number_counter`, `experiment_number_counter`) in a `BEFORE
  INSERT` trigger, so every insert path and every worker release is covered
  without code changes. Numbers are unique and never reused; an insert that
  rolls back or ends in `ON CONFLICT` (research-source drafts) leaves a gap.
  The listing returns `experiment_number` and the candidate's
  `strategy_number`; Strategy Lab shows "Isak Jonsson #12" on the strategy
  row and "… · körning 7" (`t.lab.strategy.run`) on each run in its test
  history. `id` stays the
  technical identity. **Verified on the VPS 2026-10-20:** 091 applied
  (89 strategies numbered 1–89, 45 experiments 1–45, counters at 89 and
  45), API on `133854e`.

### Strategy Lab: origin, test history and reusability

**Status:** implemented 2026-10-21 (#371). No migration: it reads
existing tables only. **Deployed on the VPS on 2026-10-21:** API switched
from `78ef98f` to `8c73520` through Deploy VPS (`verify` → `VERIFY_OK
8c73520…`, then `deploy-api` → `API_RELEASE_VERIFIED`/`DEPLOY_API_OK
8c73520…`, `/health` and the 401 check passed, rollback `78ef98f`, workers
unchanged). The content of `GET /v1/research/strategies` against production
data (grouping, origins, Research Hub links) is not yet verified. Read-only presentation; zero PAPER/LIVE
authority, no validation, queueing, promotion or activation.

Strategy Lab shows one entry per **strategy** (a `strategy_candidates` row)
with every saved test run of it, instead of one row per experiment. Runs on
BTC/USD and ETH/USD (or another period, or another validation fingerprint)
are runs of the same strategy, never separate strategies. Experiments
without a candidate (baselines, or a candidate that was deleted) are grouped
by `lineage` and shown with an unknown origin. Since 2026-10-24 the library lists strategies only: these lineage items
(baselines, agents' seed genomes such as `momentum-day`, Agent #1's
validation runs) come from `GET /v1/research/strategies?without_strategy=true`
and are shown in a collapsed group "Körningar utan strategi" below the
library, loaded when opened. They cannot be archived or deleted (no
candidate); they are history.

**"Klarar kraven (BTC + ETH)" (2026-10-25).** A library tab that lists only
strategies whose newest Research Hub generation finished and passed on
BTC/USD **and** ETH/USD (`strategy_lab.passed_ranking`, the same rule as
"Kör full validering"; archived strategies excluded), via
`GET /v1/research/strategies?passed=true`. Order: the weaker symbol's
development-block window Sharpe high to low (so one strong market cannot
hide a weak one; unknown last), then the trades of both symbols, then the
newest test (`passed_order`); each entry carries `passed`
(`min_window_sharpe`, `trade_count`, `generation`) and the card shows it.
The figures come from `hub_batch_verdict`, which now also returns the
development aggregate's `window_sharpe` and `trade_count`, never the
holdout. The batch summary stores them as strings (`"1.1304"`);
`passed_ranking` parses them as numbers before it takes the minimum and
the sum (a lexicographic minimum would pick `"10.2"` over `"9.5"`) and
returns `min_window_sharpe` as a number, `null` when either symbol's
figure is missing or unreadable (the string comparison made `?passed=true`
return 500 until 2026-10-25). The list is read whole (`get_strategy_lab_page(candidate_ids=…)`,
at most 100) and sorted and paged in the API; without a readable queue it
answers 503 instead of an empty list. It is a ranking only: no PAPER,
promotion or Challenger decision is derived from it.

**Futures validations (migration 113).** Each library entry carries
`futures_validations`: the candidate's newest stored OKX FUTURES research
validations from `futures_research_validations` (written only by
`backend/scripts/validate_futures_candidate.py`), labelled `market =
okx:FUTURES` and `research_only = true`, `null` when the table cannot be
read. They are kept out of `research_experiments` on purpose, so no Kraken
SPOT reader (Challenger gate, calibration, learning, Knowledge Bank,
discovery) sees them, and they never change the entry's status, origin,
reusability or Challenger path (`docs/multi-venue-inventory.md`,
"Futures-valideringsresultat"). The dashboard shows them with P9.

**Research Hub to Challenger (2026-10-24).** Operator decisions of
2026-10-24 (`app/services/full_candidate_validation.py`, Strategy Lab
"Vägen till Challenger"):

1. A strategy whose **newest** Research Hub generation is `completed` and
   `passed` on **both** BTC/USD and ETH/USD (a later generation, i.e. an
   approved AI change, may take the path too) is offered **"Kör full
   validering"**. Refused up front, with the reason shown: a symbol not
   tested, not finished or not passed, PAPER cannot run it
   (`paper_incompatible:*`, the same `paper_runtime_compatibility` the
   promotion uses), already `validated` or a Challenger, not a manual
   `research_rule_spec_v1` candidate, or a full validation already queued.
   `promotion` on each `GET /v1/research/strategies` entry carries the
   decision; `POST /v1/research/strategies/{candidate_id}/full-validation`
   re-checks it and only **appends a queue entry** (`kind:
   "candidate_validation"`, `add_full_validation` under the queue lock, 409
   with the refusals otherwise). The API never runs a test. While the
   entry waits, "Vägen till Challenger" and the Research Hub test popup
   show "Kör nu" for it right below the queued message (2026-10-25; the
   same `POST /v1/research/queue/{entry_id}/run-now` and phases as a card,
   `promotion.full_validation_entry.run_now_requested_at`), because its own
   Research Hub card is an older-style card far down the list and was not
   found on a phone.
2. The Test-Robot runs that entry like a plain runner `validate`: the tested
   version (family, spec, approved overrides) on BTC/USD and ETH/USD over
   `RESEARCH_VALIDATION_START_DATE`..`END_DATE` (2019-01-01..2026-07-01), the
   unchanged challenger gate. It is the one Test-Robot run that writes the
   candidate row (no `RESEARCH_RUN_SUMMARY_FILE`); it refuses when the
   version resolves to another candidate, and proposes no Knowledge Bank
   verdict and no AI change. The period includes the holdout years
   (decision **A**): the entry's `validation_context`
   (`holdout_independent: false`) is stored in the candidate's
   `validation_summary` (`RESEARCH_VALIDATION_CONTEXT`) and frozen into the
   Strategy Version at promotion; Strategy Lab says the years were already
   seen. It never counts as independent evidence; PAPER Shadow is.
3. A `validated` candidate shows **"Förhandsgranska befordran"**
   (`GET …/challenger-preview`: `operator_manual_challenger.plan`, the
   validation context and an evidence fingerprint over status, `updated_at`
   and `validation_summary`; `qualifying_symbols` is `{symbol: window
   Sharpe}`, shown through `qualifyingSymbolsText` — until 2026-10-25 the
   dashboard called `.join` on it and the whole page crashed when the
   preview arrived) and, for `CHALLENGER_APPROVER_EMAILS` only
   (decision: only the owner; empty = nobody), **"Befordra till
   Challenger"** (`POST …/promote-challenger` with a motivation of at least 10
   characters and the preview's fingerprint; 409 when the candidate changed
   or `manual_promotion_refusals` refuses). It calls the existing operator
   path unchanged (`promote(operator_approved=True)`), so PAPER Shadow and
   Promotion Gate follow as for any Challenger.

**The chain without clicks (owner decision 2026-10-27, "the whole system is
self-running: it creates new strategies, validates them and has them ready
to replace").** Steps 1 and 3 above also run by themselves; the human
buttons stay and do the same thing.

- *Full validation:* the research-only autopilot's step 5
  (`strategy_lab_autopilot.queue_full_validations`, `strategy-lab-autopilot-v2`)
  queues the same `candidate_validation` entry for every built Strategy Lab
  strategy whose newest generation passed on BTC/USD and ETH/USD, with the
  same `full_validation_refusals` (PAPER compatibility through
  `full_candidate_validation.paper_compatibility_of`), under the autopilot's
  pending-test cap, `requested_by = strategy-lab-autopilot`, and records
  `auto_full_validation_queued` on the proposal. A refusal is silent and is
  retried the next night; the queue lock refuses a duplicate. One tested
  version gets one full validation: `full_validation_already_ran` refuses a
  candidate whose newest batches already have a completed or rejected
  `candidate_validation` entry (2026-10-29: a rejected DOGE 1d validation was
  re-queued every few hours); a later generation may run again, and a
  technical failure (`failed`) does not count.
- *Challenger:* the paper-shadow worker promotes validated candidates with
  a **system decision** (`operator_manual_challenger.promote_autonomously`,
  `autonomous-challenger-promotion-v1`, actor `system:autonomous-chain`)
  behind `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` (default off), at most
  `AUTONOMOUS_CHALLENGER_MAX_PER_CYCLE` (default 1) per cycle, before it
  looks for the incumbent. `list_promotable_candidates` takes `validated`
  manual `research_rule_spec_v1` candidates without a Strategy Version and
  without a `strategy_paper_verdicts` row, newest first, and every one still
  has to pass `manual_promotion_refusals`; a candidate whose strategy failed
  in PAPER is refused in the promoting transaction too ("never promoted
  again"). The rows written are the operator path's (Strategy Version,
  Challenger with `source_kind = 'manual'`, the three events), with
  `system_decision` (`system_approved`, `basis`, the
  `validation_fingerprint_sha256` of genome + validation summary) in place of
  `operator_decision` and `decision_actor` in the provenance. Promotion Gate's
  `_evidence_policy_substitute` accepts either decision; everything else in
  the gate (Shadow floors, historical checks, the first-Champion rule) is
  unchanged, so PAPER Shadow and the gate still decide. A `validated`
  candidate that the worker has not reached yet still shows
  "Befordra till Challenger" for `CHALLENGER_APPROVER_EMAILS`.
- *In production:* autopilot v2 runs in the Test-Robot since `227cbfad`
  (2026-10-27 19:26Z); `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` is on since
  21:07:59Z (owner's decision). The first system promotion followed at
  21:08:00Z: #371 "Multi-factor A 4h: 1.9 x 4h ATR trail" became
  Challenger `363994c1-…` and PAPER Shadow started run `2f7f2cc0`
  (`docs/multi-venue-inventory.md`, "S2 tredje omgången och den
  självgående kedjan").
- *Still a person:* PENDING → ACTIVE activation
  (`run_paper_champion_activation.py --operator-approved`; the first
  Champion with `previous_champion_version_id = NULL` cannot pass
  `paper_activation`'s rollback check at all today, a known gap),
  `PAPER_CHAMPION_EXECUTION_ENABLED`, every `.env` flag and LIVE. The
  automatic replacement of a paused agent (risk-class failure) by the next
  validated strategy is "Autonomous replacement (migration 119)" below.

The Research Hub test popup offers the same "Kör full validering" on the
newest generation (`fullValidationOffer`: that candidate's newest generation
`completed` and `passed` on BTC/USD and ETH/USD, from every batch the hub
loaded; "queued" while a `candidate_validation` job waits or runs, from the
`kind` and `candidate_id` that `GET /v1/research/queue` now returns per
job). It calls the same API, so the backend refuses what Strategy Lab
refuses (for example `paper_incompatible:*`). Once the strategy is `validated` (or a
Challenger) the box shows that result instead of the button
(`fullValidationOffer` with the batch's `strategy_status`: "Full validering
klar och godkänd" or "redan Challenger"), and "Full validering klar men
underkänd" when a finished full validation left it `rejected`; the card
itself moves to **Visa validerade** (`docs/deletion.md`). An approved variant's popup
also has "Testa på <symbol>" for the other standard symbol (see "A variant
on the other standard symbol" under Research Validation v2), so the variant
can pass on both symbols before this offer appears. The queue cannot know that
refusal in advance, so the 409 is shown in the full-validation box itself,
where the button was (2026-10-25; before, it only reached the error line at
the bottom of the popup, off screen on a phone, and the button seemed to do
nothing): "Stöds inte i PAPER än" with what PAPER lacks written out when
`paper_incompatible:*` codes are the only refusals, otherwise the list of
reasons.

When `paper_incompatible:*` codes are the only refusals (the Research Hub
tests passed, only PAPER support is missing), Strategy Lab shows in place of
"Kör full validering" a short "Stöds inte i PAPER än", with what PAPER
lacks in its tooltip (`paperOnlyBlockers`); with any other
refusal it lists every reason as before (`challengerReasonText` renders
`paper_incompatible:<x>` as "Ej körbar i PAPER: <x>"). Display only; the
backend refusal is unchanged.

**The missing symbol test in Strategy Lab** (operator request 2026-10-25).
"Vägen till Challenger" also offers the test a strategy still lacks on
BTC/USD or ETH/USD, one button per missing symbol, so the operator does not
have to find the right Research Hub card (a variant's batch sits in the
lineage card named after the newest generation, which can be under **Visa
validerade** because another variant was validated). Each Strategy Lab
batch row (`hub_batch_verdict`) carries its `profile`, the Research Hub's
`variant_symbols` and `original_symbols`
(`research_hub_queue.original_symbols`: an original batch's other standard
symbols, `already_tested` when an original test there is active or has a
result, the check `add_profile_test` makes). `missingTests` turns them into
"Testa på <symbol>" (an approved variant, `POST …/batches/{batch_id}/test-on-symbol`)
or "Testa originalet på <symbol>" (`POST /v1/research/queue` with the
profile and that one symbol), the latter both for an original tested on one
symbol only and for a variant whose refusal is `original_not_tested`. Not
shown once the strategy is validated or a Challenger. Both endpoints
re-check everything; a batch the API cannot read offers nothing
(`_lab_symbol_offers`) rather than hiding the strategy's outcomes. Only
queue entries are written; no gate, block or PAPER rule changes.

No migration and no lowered gate. Tests: `backend/tests/test_full_candidate_validation.py`,
the full-validation cases in `test_research_orchestrator.py`,
`test_breakout_trend_candidates.py` and `test_strategy_lab.py`,
`challengerStep` in `strategy-lab-model.test.ts`.

**Research Hub outcome (2026-10-24).** Each entry's `research_hub.batches`
lists the candidate's validation batches (Research Validation v2), newest
generation first: `hub_batch_verdict` of the queue's own `batch_summary`
(the development blocks' evidence class `passed`, `failed`,
`insufficient_trades`, `insufficient_data`, `gate_unavailable`, `blocked` or
`incomplete`; never the holdout, never the candidate row). The dashboard
shows the newest generation per symbol as chips under the strategy
(`hubOutcomes`) and in its Research Hub section, and says "no full candidate
validation yet" when the candidate is still `draft`. A Test-Robot run no
longer writes the candidate status (see "Candidate validation is frozen once
promoted"), so for a strategy tested only in the Hub this, not the candidate
status, is how its tests went. Computed per request from the queue file; no
new table. When the queue is unreadable the list is empty.

**API.** `GET /v1/research/strategies?limit=20&offset=0[&include_untested=true]`
(`backend/app/main.py`, assembled in `backend/app/services/strategy_lab.py`,
read by `PostgresResearchResultsRepository.get_strategy_lab_page`). Paginated
on the server by strategy, ordered by the latest run (an untested candidate
by its creation time; untested candidates only with `include_untested`,
which the dashboard no longer sends: since 2026-10-24 the library lists
tested strategies only, and the never-tested candidates — mostly rules the
research ingestion extracted from videos and other sources, `needs_feature`,
`draft` or refused before testing — have their own view, "Idéer från
forskning", from `GET /v1/research/strategy-ideas?limit=100&offset=0`
(`get_strategy_ideas`: candidates without a `research_experiments` row,
newest first, with their research source, status, rejection reason and
required features, and the same `deletion` field as the library). The
dashboard groups them by source (`ideasBySource`) and says why each is not
tested (`ideaReason`). The library does not poll: it re-reads when the Research Hub (which already polls the queue) sees a job leave pending/running (`someJobFinished`, window event `research-hub:test-finished`, 2026-10-24), so a finished test shows its new figures, graph and outcome without a page reload. Clicking a strategy's name copies "name #number · lineage" (`strategyCopyText`, shared `CopyName` component; the Research Hub cards and test popup do the same with the profile key, `hubCopyText`) without opening the card; on narrow (mobile) cards the full name wraps over lines instead of being cut with "…" (`CopyName wrap`, the `#number` stays on one line): sparkline and name keep at least 12rem, and the status chip with the archive/delete controls moves to its own line when it does not fit beside them, so the name is never squeezed to one letter per line, and the text of a collapsed card can be selected (the `Expandable` header is no longer a `<button>`; a click after selecting text does not toggle).
One request returns the page's strategies, all their runs and windows in
four SQL queries whatever the page size (identities, candidates with their
research source, latest Challenger, Promotion Gate decision, PAPER
activation and Evidence Policy status, experiments, windows), so the
dashboard no longer issues one windows request per experiment. Experiment
summaries are returned without their heavy `windows`, `diagnosis`, `trades`
and `trade_audit` payloads; `GET /v1/research/experiments*` is unchanged.

**Origin** (`classify_origin`) comes only from stored provenance; whatever
the rows do not state is `unknown`, never guessed. `origin_type = 'manual'`
alone does not mean a person wrote the strategy:

| Stored evidence | Created by | Source |
| --- | --- | --- |
| `origin_type = research_source`, `research_sources.source_type` | Research Learning (rule extraction) | YouTube (`youtube`) or document (`upload`); unknown when the source row is missing |
| `manual` + `evidence.origin = system_hypothesis` (the five research runners) | System (research runner) | system-generated hypothesis; `provenance.hypothesis_source` shown as stored |
| `manual` + `provenance.parameter_overrides.approved_in = research_hub` | AI (Test-Robot proposal), approved by the operator | derived from the base candidate (`base_candidate_id`) |
| `manual` + `evidence.schema_version = manual-research-candidate-design-v1` | Operator (approved manual design) | derived from `source_candidate_id` |
| `manual` + `evidence.origin = strategy_lab_ai` | AI (Strategy Lab discovery), approved by the operator | the Strategy Lab proposal (`strategy_lab_proposal_id`, discovery run, AI model); see "Strategy Lab: AI strategy discovery" |
| `manual` without any of these | unknown | unknown |
| `post_trade` + `provenance.created_by` = `post-trade-candidate-v2` / `autonomous-strategy-evolution-v1` / `agent-strategy-advisor-*` | System (PAPER Learning Analysis / Autonomous Strategy Evolution / Strategy Advisor) | earlier trading results (PAPER) when `evidence.data_source = paper` or a `source_analysis_run_id` is stored |

The hypothesis is `hypothesis.statement` (else the title). The Python runner
is named from the spec prefix of `evidence.design_version` (or
`provenance.spec_version`) through `RUNNER_SCRIPTS`, now defined in
`app/services/research_test_profiles.py` and imported by
`run_research_orchestrator.py`; the rule definition is `strategy_type` plus
that spec version. `basis` lists the stored fields the classification used.

**Test history.** Each run shows test date (`created_at`), historical
period (`evaluation_start` – `evaluation_end`), market, timeframe (the first
entry rule of the genome in the run's `config_snapshot`, else of the
candidate, else unknown), spec version, approved parameter change and
`experiment_number`, trades, net PnL after the test's fee and slippage model
(`summary.strategy.net_pnl_usd`), return, win rate, Profit Factor, Max
Drawdown, status and evidence level, the rejection reason
(`evidence_level_detail.reason` for a `REJECTED` run) or error, and the
existing run detail (walk-forward windows, selection bias, benchmarks,
diagnostics). The header says whether the history holds one run or several.

**Reusability** (`evaluate_reusability`) reuses the backend's own gates and
lists every reason; returns are not an input, so a historically profitable
strategy is never PAPER eligible on that basis:

- `paper_eligible` — only when the strategy's Challenger has a Promotion
  Gate `PROMOTED` decision and `paper_runtime_compatibility` accepts the
  genome; the Activation Authority Gate still decides activation.
- `eligible_for_challenger` — already a Challenger (PAPER Shadow and
  Promotion Gate pending), or the Challenger path for its origin accepts it:
  `operator_manual_challenger.manual_promotion_refusals` for `manual`
  (operator approval required), the `strategy_proposal` research-source
  query (validated, eligible, rule review finished, latest Evidence Policy
  `EVIDENCE_SUPPORTED`) for `research_source`. `post_trade` candidates reach
  the registry only through Autonomous Strategy Evolution.
- `requires_validation` — a runnable genome not yet validated (draft,
  queued, backtesting, walk-forward), or validated but missing evidence the
  Challenger path needs (no `challenger-eligibility-v2` verdict, no
  `EVIDENCE_SUPPORTED`, rule review pending).
- `reusable_for_testing` — rejected, or validated but failing the
  Challenger requirements, while a Research Hub profile tests exactly this
  spec (lineage and spec version, no parameter override).
- `research_only` — no candidate, no genome, `needs_feature`, or a genome
  PAPER cannot run (`paper_incompatible:*`).
- `not_eligible` — everything else that is rejected, archived, refused by
  the Promotion Gate or a rejected/archived Challenger.

**Research Hub link.** The API reads the Test-Robot queue best-effort (as
`GET /v1/research/queue` does). A job belongs to the strategy when its result
names the candidate or one of its experiments, or when it is a pending job
of the strategy's exact profile without a parameter change. Strategy Lab
links to such a job (`#research-hub/job/<entry id>` opens its detail in the
Research Hub) or, without a job, to the profile
(`#research-hub/profile/<key>` preselects it in the start form). It says
when the Hub only tests another spec of the family, when no compatible
profile exists, and when the queue could not be read. Starting tests,
approving AI proposals and "Kör igen"/"Ta bort" stay in the Research Hub.
`GET /v1/research/strategies` writes nothing; the only Strategy Lab writes
are the AI proposal decisions below (approve and build, reject, rebuild,
code-work decision), which never start a test. A built Strategy Lab
strategy is its own Research Hub profile, so its link is always `exact`.

**Dashboard.** `app/dashboard/sage-live-tiles.tsx` (`StrategyLabTile`, placed beside the Research Hub as section 3; `ChampionChallengersTiles` further down;
`LabStrategyRow`), pure mapping in `app/dashboard/strategy-lab-model.ts`
(`npm test`), hash helpers in `app/dashboard/research-hub-model.ts`, texts
in `t.lab.strategy` (`app/i18n/dashboard/lab.ts`, Swedish and English).
Tests: `backend/tests/test_strategy_lab.py`,
`backend/tests/test_strategy_lab_api.py` (the page query runs against
PostgreSQL when `TEST_DATABASE_URL` is set).

### Strategy Lab: AI strategy discovery, approval and automatic build

**Status:** implemented 2026-10-21 (#382), migration
095; deployed on the VPS on 2026-10-21 (API and Test-Robot on `ae79b4f`, discovery enabled; see the area document for what is verified). Discovery is off by default
(`STRATEGY_LAB_DISCOVERY_ENABLED=false`) and approval stays closed until
`STRATEGY_LAB_APPROVER_EMAILS` names the operator. The detailed contract is
`docs/strategy-lab-ai-discovery.md`; this is the summary.

- **Discovery** (`backend/app/services/strategy_lab_discovery.py`, run by
  the Test-Robot before the nightly queue or with `discover`): budget and
  interval gates without AI, a testable universe from `data-check-v1`
  (symbols from `MARKET_DATA_SYMBOLS`, the profile symbols and
  `STRATEGY_LAB_EXTRA_SYMBOLS`; timeframes `STRATEGY_LAB_TIMEFRAMES`), a
  deterministic evidence pack with citable ids (research results, Knowledge
  Bank verdicts, regime hypotheses, PAPER findings, market regimes,
  Strategy Lab results) that excludes the holdout period, a skip when the
  evidence is unchanged, and one `strategy_discovery` DeepSeek Flash call
  (`ai_usage` purpose `strategy_lab:discovery`) that first reserves its
  conservative maximum cost atomically inside
  `STRATEGY_LAB_DAILY_COST_LIMIT_USD` (migration 097; a conservative
  estimate, not a provider-guaranteed cap).
- **Validation** (`strategy_lab_spec.py`): a curated indicator catalog,
  operators, testable symbols and timeframes, long-only spot, bounded risk,
  cited evidence that exists, no percent figure that is not in the evidence,
  declared new capabilities; duplicate check by spec and logic fingerprint
  and against existing research candidates.
- **PAPER capabilities and tempo** (`strategy_lab_paper_capabilities.py`,
  2026-10-25): what PAPER runs is computed from PAPER's own activation
  check on compiled probe genomes (plus the fast-cadence and synthetic
  timeframe gaps that check does not catch), shown to the AI as `[PAPER]`
  with a `[TEMPO]` spread (fast, medium, slow), part of the evidence
  fingerprint, and returned per proposal as `paper_readiness` and `tempos`
  ("PAPER-klar" / "Behöver i PAPER"). Labels and a priority nudge only:
  no proposal is refused for it, and activation keeps its own check.
- **Approval and build** (`strategy_lab_proposals.py`, migration 095
  tables `strategy_lab_proposals`, `strategy_lab_discovery_runs`, append-only
  `strategy_lab_proposal_events`): operator allow-list checked in the
  backend, conditional status transitions with an event per change,
  idempotent and restart-safe build into one frozen `research_rule_spec_v1`
  candidate per timeframe (`evidence.origin = strategy_lab_ai`), or the
  Capability Center hand-off with a copyable Claude Code prompt when a
  capability is missing (approving that code work records the decision only).
- **Research Hub**: every built timeframe is a profile
  (`strategy-lab-<12 hex>-v<n>-<tf>`, see "Research test profiles"), run by
  `scripts/run_strategy_lab_candidates.py` through the unchanged step 5b
  chain; step 2 is the holdout; "Testa nästa period" runs the unchanged spec
  on the next step. 1m runs only on the bounded 1m profile (three 2-month
  steps, 7/2-day walk-forward windows) and only where 1m candles exist.
- **Results**: compared only on the same symbol, timeframe, period and
  costs (`result.costs` is now stored with every queue result), with the
  number of Strategy Lab strategies tested on the same data, and fed back
  into the next discovery and the Knowledge Bank through the existing
  `persist` projection and verdict flow. Strategy Comparison
  (`strategy_comparison.py`) compares results only under identical
  conditions (symbol, timeframe, period, fees, slippage, capital, window
  length, data source and version, position model) with deltas, benchmark,
  evidence grade and a verdict that never calls a higher return better on
  its own; it never queues a test. Every job has an evidence status
  (`DEVELOPMENT`, `VALIDATION`, `HOLDOUT_CHAIN_UNSEEN`, `HOLDOUT_EXPOSED`,
  `HOLDOUT_INDEPENDENCE_UNVERIFIED`).
- **Knowledge-driven chain** (migration 100; implemented 2026-10-21, not
  deployed): discovery also reads the rules and hypotheses Research
  Learning extracted from books, videos, images and text (only for the
  owners in `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS`), the Knowledge Bank
  historical-validation and regime results, and the Research Learning record
  of every finished Strategy Lab test (`strategy_lab_test_learnings`,
  `strategy_lab_learning.py`); it ranks them for a research focus
  (`strategy_lab_knowledge.py`, `knowledge_retrieval.rank_for_research_focus`).
  Every proposal needs a trading thesis with a falsification criterion
  (`strategy_lab_thesis.py`); invented references and quotes, hidden
  contradicting evidence and profit claims are refused, and the AI may
  abstain. The research-only autopilot (`strategy_lab_autopilot.py`,
  `STRATEGY_LAB_AUTOPILOT_ENABLED`, off by default) approves and builds
  validated proposals, queues their historical tests, continues only
  promising ones (the holdout once per idea) and retries a failed test a
  bounded number of times; code work, PAPER and LIVE stay manual.
- **Volatility profiles in discovery** (merged in #410; on the VPS on `e89d018` since 2026-10-22 (API, Test-Robot and discovery)): the stored
  Volatility Intelligence profile of every completed, pre-cut-off experiment
  (ordinary Research Hub tests included) is attached to the evidence item of
  that experiment as `derived_analysis` (Knowledge Bank historical test, else
  research result, else its own `V` reference), never as independent
  evidence; holdout and unverifiable reports are excluded and Monte Carlo is
  never read. See `docs/strategy-lab-ai-discovery.md`, "Knowledge retrieval".

### Primär tidsram, 1m och News som filter (steg 5)

**Status:** i drift. Verifierat på VPS:en 2026-10-20 på release `2e42860`
(`tradingcenter-colony`, bytt från `5a02f17`): de fyra aktiva seed-agenterna
har synkade genom (`primary_timeframe` 15/15/5/60, vikter utan 1m),
`momentum-day` (paused) är oförändrad, beslut från 09:31:55 bär
`primary_timeframe_entry_filter` och `news_veto_applied`, och colony-journalen
är fri från fel. `tradingcenter-research` och `tradingcenter-research-runner`
byttes samma dag från `7def6fc` till `2e42860` (inga aktiva leases vid bytet),
så valideringens replay kör också primärfiltret.

Beteendeändring för PAPER: seed-agenter som inte
är bundna till en strategiversion eller champion får sitt genom synkat från
`SEED_AGENT_GENOMES` i varje colony-cykel (`ensure_seed_agents`), så ändringen
gäller från första cykeln efter deploy. Champion- och strategibundna agenter
behåller sina sparade genom och därmed det gamla beteendet.

Före steg 5 viktade `weighted_signal_v1` ihop alla tidsramar utan filter, och
1m kunde ensam ge en entry. En stark News-signal kunde också ensam nå
tröskeln (`balanced-day`: (0,9 + 0,7) / 2,6 = 0,615 ≥ 0,34 med quant 0).

**Ändringar i `SEED_AGENT_GENOMES`** (`momentum-day`, RETIRED, är oförändrad och
behåller 1m):

| Lineage | `timeframe_weights` före → efter | `primary_timeframe` | `confirmation_timeframes` |
|---|---|---|---|
| `balanced-day` | 1/5/15/60 = 0,25/0,30/0,30/0,15 → 5/15/60 = 0,40/0,40/0,20 | 15 | 5, 60 |
| `news-reactive-day` | 0,35/0,30/0,25/0,10 → 0,461/0,385/0,154 | 5 | 15, 60 |
| `conservative-day` | 0,15/0,25/0,35/0,25 → 0,294/0,412/0,294 | 15 | 5, 60 |
| `macro-swing` | 15/60 = 0,40/0,60 (oförändrad) | 60 | 15 |

1m-nyckeln är borttagen, inte satt till 0: mutation (`lifecycle.py`)
normaliserar alla nycklar i `timeframe_weights` och skulle annars kunna ge 1m
vikt igen. Övriga vikter är proportionellt omskalade till summa 1 (avrundade
till tre decimaler). Quant-scoren är ett viktat medelvärde, så bara kvoterna
påverkar den.

**`primary-timeframe-entry-filter-v1`** (`evaluate_primary_timeframe_entry_filter`):
BUY kräver att primär tidsrams Quant-score är minst genomets `entry_threshold`
och att minst en bekräftande tidsram är positiv. Det är ett hårt BUY-veto som
körs efter tröskeln, Critic, required-component-gaten och HTF-filtret; det
påverkar inte SELL. Saknad primär tidsram, saknade bekräftelser eller ogiltig
konfiguration blockerar (fail closed). Genom utan `primary_timeframe` får
tidigare beteende.

**`news-entry-filter-v1`** (`evaluate_news_entry_filter`, genomfält
`news_entry_filter = {"version": "news-entry-filter-v1", "veto_below": -0.5}`):
tillgänglig News under −0,5 blockerar BUY. News behåller sin vikt i scoren
men kan inte längre ge en entry på egen hand, eftersom primärfiltret avgör om
en entry alls är möjlig. Otillgänglig News blockerar aldrig.

**Replay:** `replay-decision-semantics-v2` kör samma primärfilter i
`weighted_replay_decision` (`entry_vetoes` får `primary_timeframe_filter`,
räknas i `replay_decision_semantics.primary_timeframe_vetoes`).
`required_timeframes_for_genome` laddar filtrets tidsramar. News-filtret
blockerar aldrig i replay, eftersom News saknar historik. Protokoll med
`replay-decision-semantics-v1` är oförändrade.

**Andra strategityper:** `research_rule_spec_v1`, `trend_pullback_v1` och
`research_entry_gate_overlay_v1` returnerar innan filtren och har inga av de
nya fälten. Kandidat-id:n (uuid5 av hela genomet) för breakout v3 A–D,
mean_reversion v1/v2 och liquidity_sweep A/B är oförändrade
(`tests/test_agent_score_v5.py`).

**Golden values:** `V5_BASELINE` (`tests/agent_score_v5_baseline.py`), härledd
oberoende av koden i `tests/agent_score_v5_derivation.py`. Ingen score ändras;
38 live-rader går från BUY till HOLD (`primary_timeframe_veto` 36,
`news_veto` 2). `V4_BASELINE` och tidigare testas mot genomen före steg 5
(`tests/seed_genome_history.py`).

**Följder att känna till:**
- Seed-genomens ändrade signalnycklar (`SIGNAL_KEYS` innehåller nu de tre nya
  fälten) gör att PAPER-observationer från före deploy inte längre matchar den
  frysta seed-parenten i parameterspåret; evidensen byggs upp på nytt.
- Valideringscheckpoints för seed-genomen invalideras, eftersom genomet ingår i
  checkpoint-identiteten. Det är en verklig ändring av exekveringen.
- Autonom parameterevolution kan föreslå `timeframe_weights.1` för en avkomma.
  Primärfiltret gäller ändå, så 1m kan inte ge en entry ensam.

### Registrerade gap

#### `MISSING_DETERMINISTIC_MACRO_SCORE`

Macro reaches the weighted score only as Claude Macro's binary `macro_regime` label (risk_on / neutral / risk_off → +1 / 0 / −1); FRED observations are only prompt input, not a score. That single word can steer `macro-swing` and also feeds `balanced-day` and `conservative-day`. As a safety measure (not an improvement) `macro-swing`'s macro weight was lowered from 1.7 to 0.5 and its entry threshold raised from 0.30 to 0.35, so that neither Macro alone (0.5 / 1.9 = 0.263) nor Quant alone (0.6 / 1.9 = 0.316) reaches the threshold while Quant plus positive Macro does ((0.6 + 0.5) / 1.9 = 0.579). A deterministic, point-in-time macro score (FRED-based or equivalent) is required before the macro weight may be raised again. Known side effect: News now carries the largest `macro-swing` weight share (0.8 / 1.9 = 0.421), so a strongly positive News score can reach the 0.35 threshold on its own; since step 5 the primary-timeframe filter blocks such an entry unless 60m reaches 0.35 as well.

##### Plan B – höj macro-vikten när deterministisk macro finns

**Status:** Väntar på att `MISSING_DETERMINISTIC_MACRO_SCORE` är löst.

**Bakgrund:** I steg 4 sänktes `macro-swing`s macro-vikt från 1,7 till 0,5 och
`entry_threshold` höjdes från 0,30 till 0,35. Detta var en kompromiss, inte ett
slutgiltigt val. Matematiken visade att inget enskilt macro-värde kunde uppfylla
alla tre kraven med binärt macro (±1/0):
- `q=1, n=0, m=+1` ska vara ≥ tröskel (macro + quant ska räcka)
- `q=1, n=0, m=0` ska vara < tröskel (quant ensam ska inte räcka)
- `q=0, n=0, m=+1` ska vara < tröskel (macro ensam ska inte räcka)

Med binärt macro krävde krav 2 att `m > 0,6`, medan krav 3 krävde `m < 0,6`.
Ingen lösning existerade. Alternativ A (m=0,5, tröskel=0,35) uppfyllde alla tre
strikt genom att höja tröskeln.

**När deterministisk macro-score finns** (FRED-baserad eller motsvarande,
kontinuerlig i `[-1, 1]` med backfill för 2019–2026):
1. Verifiera att scoren är kontinuerlig och backfillad.
2. Kör grid över `m ∈ {0,9, 1,1, 1,3, 1,5, 1,7}` och `threshold ∈ {0,28, 0,30, 0,32}`.
3. Välj det par som uppfyller alla tre kraven med marginal ≥ 0,03 och är närmast
   det ursprungliga (1,7 / 0,30).
4. Skapa nästa baseline (`V6_BASELINE`; `V5_BASELINE` är steg 5). Tidigare
   baselines kvar som referens.
5. Verifiera att de fyra andra seed är byte-identiska med `V5_BASELINE`.
6. Stäng gapet.

**Viktigt:** kompromissen 0,5 + 0,35 var avsiktlig. Om du höjer vikten utan att
sänka tröskeln, eller tvärtom, bryter du mot de tre kraven. Båda måste justeras
tillsammans.

**Verifieringsnotering (tillagd vid registreringen):** med oförändrade vikter
q/n = 0,6/0,8 uppfyller ingen av gridens 15 kombinationer krav 3 – macro ensam
ger m/(1,4+m) = 0,39–0,55, över varje tröskel i griden – och krav 2/3 är
oförenliga för varje m vid tröskel 0,30 oavsett macro-källa, eftersom kraven
testar `m=+1`, som även en kontinuerlig score kan anta. Plan B kräver därför
dessutom ett beslut om att antingen omdefiniera krav 3 för en deterministisk
macro-score (t.ex. att macro ensam får räcka, eller att kraven prövas på
realistiska score-kvantiler i stället för ±1), eller justera quant-/news-vikten
i samma ändring.

#### `COMPONENT_DOMINANCE_UNBALANCED`

**Status:** Öppen. Ej åtgärdad i steg 4.

**Beskrivning:** Efter steg 4 är news den största vikten för `macro-swing`
(0,8/1,9 = 0,421 mot tröskel 0,35). Starkt positivt news (≥ 0,83) räcker ensamt
för BUY; news = −1 räcker ensamt för SELL. Detta är samma dominansproblem som
macro hade före steg 4, men med en källbaserad signal istället för ett LLM-label.

**Varför det inte åtgärdades i steg 4:** Steg 4 löste macro-dominansen. Att
samtidigt balansera news skulle göra PR:en större och kräva eget beslut med egen
evidens. News-dominans är en annan familj av problem: macro var en gissning som
styrde, news är en källbaserad signal som styr.

**Möjliga lösningar (kräver eget beslut):**
- **A:** Höj `entry_threshold` till 0,43. Då ger news ensam 0,421 < 0,43, medan
  quant + macro ger 0,579 ≥ 0,43. Enkel ändring, men ny tröskel kräver verifiering
  mot alla scenarier.
- **B:** Inför en strukturell regel: ingen enskild komponent får dominera scoren.
  T.ex. max vikt per komponent, eller krav på minst två komponenter för BUY.
  Detta löser problemet för alla agenter, inte bara `macro-swing`, men kräver
  designbeslut och påverkar alla seed.
- **C:** Acceptera news-dominansen. Motivering: news är källbaserat, inte en
  gissning. `news ≥ 0,83` kräver flera bullish events. `news = −1` vid en enda
  stark negativ händelse är en legitim SELL-signal.

**Rekommendation:** B är strukturellt riktigt men större. A är enkel men flyttar
problemet. C är försvarbart men bör inte väljas utan evidens att news-dominans
faktiskt är skadlig. **Utred innan beslut.**

**Följd om gapet lösas:** `macro-swing`s genom-fingerprint ändras. Autonom
evolution och parent-kohorter behöver nya PAPER-utfall.

#### `MISSING_ATR_STOP_IN_GENOME`

**Status:** Delvis åtgärdad i research 2026-10-20: genomfältet
`research_entry_risk` (`atr-entry-risk-v1`) ger ett ATR-stopp vid entry i
replay och kandidatvalidering (se "Research exit policy and ATR entry risk"
under Walk-forward evaluation contract). Kvar: profilernas strukturstopp
(under stöd, under sweep-botten). PAPER: sedan 2026-10-20 sätter Risk Guard
ATR-stoppet från `research_entry_risk` för `research_rule_spec_v1`-Champions
(se samma avsnitt); för övriga genom gäller beskrivningen nedan.

**Beskrivning:** Forskningsprofilen för `momentum-day` (`breakout_trend` i
`agent_strategy_research.py`) anger stopp som ATR×[1,5; 2,0; 2,5] på 5m eller
under en bekräftad breakout/retest-struktur. Genomet har bara `stop_loss_pct`
och `take_profit_rr`. ATR- och strukturstopp finns endast som `EntryRiskPlan`
i `backtest_analysis.py` (`build_atr_entry_risk_plan` m.fl.), och de används
bara av `scripts/analyze_structure_risk_reward.py`. Sedan 2026-10-20 bygger
walk-forward-runnern och Research candidate validation en ATR-`entry_risk_plan`
från genomfältet `research_entry_risk`; strukturplanerna nås fortfarande inte
därifrån. Live-stoppet och
positionsstorleken beräknas i Risk Guard (`risk.py`) från `stop_loss_pct`.
Därför replayas och handlas profilen med ett fast procentstopp, inte med sin
egen stoppmodell (se "Kända begränsningar i replay").

**Vad som krävs för att lösa det (eget projekt, eget beslut):**
- Ett nytt, versionerat genomfält för stoppmodellen, t.ex. modell
  (`fixed_pct` | `atr` | `structure`), ATR-multipel, ATR-tidsram och
  strukturbuffert. `stop_loss_pct` ska vara fallback eller default så att
  befintliga genom är oförändrade.
- ATR-beräkning vid signaltillfället i `evaluate_agent_signal`, så att signalen
  bär stoppavståndet. Risk Guard (`risk.py`) måste använda det för storlek och
  stopp-/målpris i stället för `stop_loss_pct`. Det är en ändring av Risk Guard-
  och PAPER-beteende och kräver ett separat, uttryckligt beslut.
- Samma stoppmodell i replay, genom `run_multitimeframe_backtest`,
  walk-forward-runnern och candidate validation. Det ska ske via den befintliga
  `EntryRiskPlan`-kroken, inte via en parallell implementation, och den måste
  fail-closed när ATR saknas.
- Fältet måste ingå i genom-fingerprint, checkpoint-identitet och
  parameterregistret.
- Nya golden values och en ny baseline för poäng och riskplan.
- Påverkan på alla seeds måste prövas. Även om bara `momentum-day` byter modell
  ändras genom-schemat för alla, och autonom evolution och mutation måste
  hantera fältet. Seeds som byter modell får nya genom-fingerprints och behöver
  nya PAPER-utfall.

**Följd tills gapet är löst:** `breakout_trend`-resultat från walk-forward är
en förenklad variant av profilen, inte profilen själv.

#### `RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR`

**Status:** Öppen. Registrerad i steg 5b. Kringgås med fyra kandidater och är
inte åtgärdad.

**Beskrivning:** `research_rule_spec_v1` utvärderar entry-regler med
`entry_logic=all` (alla måste gälla) och exit-regler med `exit_logic=any`.
Språket kan inte uttrycka antingen–eller i en entry. `_momentum_gate`
(`breakout_trend`, `momentum-day`) har två sådana val: 5m eller 15m, och
Bollinger-breakout eller breakout-retest. Gaten kan därför inte vara en enda
kandidat.

**Workaround i steg 5b:** `backend/scripts/run_breakout_trend_candidates.py`
(spec `breakout-trend-candidates-v2` sedan 2026-10-20: `trading_style=swing`
och `research_evaluation_interval_minutes` lika med kandidatens tidsram; v3
lägger till `stop_loss_pct` 2,5 % och `take_profit_rr` 1,5; välj med `--spec`)
fryser en kandidat per gren (A 5m/Bollinger, B 5m/retest, C 15m/Bollinger,
D 15m/retest). Varje kandidat kräver alla sju villkoren på sin tidsram.
`tests/test_breakout_trend_candidates.py` visar att de fyra tillsammans ger
samma beslut som `_momentum_gate`. Kandidaterna valideras var för sig.
Profilens samlade beslut, där vilken gren som helst får trigga, valideras
därför aldrig som en strategi. Fyra separata tester ökar också risken för
selektionsbias (multipla jämförelser).

**Delvis möjligt redan i dag (upptäckt 2026-10-20):** en feature-adapter i
läget `derived_expression` stöder operatorerna `or`, `and`, `not` och
jämförelser mellan två features (`research_feature_builder.py`,
`ALLOWED_DSL_OPS`). Antingen–eller **inom samma tidsram**, till exempel
Bollinger-breakout eller retest på 5m, går alltså att uttrycka som en härledd
boolesk feature. Det som saknas är antingen–eller **mellan tidsramar** (5m
eller 15m), eftersom en adapter utvärderas på en enda tidsrams snapshot.

**Vad som krävs för att lösa det (eget beslut):**
- En versionerad utökning av regelspråket, t.ex. `entry_logic` som ett
  booleskt uttrycksträd (`any`/`all` i nivåer) eller namngivna
  regelgrupper.
- Utökningen måste ingå i checkpoint-identiteten (exekveringssemantik) och i
  Feature Builder/extraktionsschemat.
- Befintliga kandidater ska bete sig byte-identiskt.

**Kända avvikelser mellan körningskonfigurationen och kontrakten i steg 5b:**
- Origin: se gapet `ORIGIN_TYPE_SCHEMA_MISMATCH`.
- Evidensnivå: se gapet `EVIDENCE_LEVEL_NOT_IN_KNOWLEDGE_BANK`.
- Den isolerade runnern köar bara validering för kandidater med research
  source. Skriptet anropar därför `validate_strategy_candidate` direkt, med
  samma PostgreSQL-checkpoints. Det ska köras när runnern är idle.

#### `ORIGIN_TYPE_SCHEMA_MISMATCH`

**Status:** Öppen. Registrerad i steg 5b; inte åtgärdad.

**Beskrivning:** Steg 5b skulle spara kandidaterna med
`origin=system_hypothesis`. `strategy_candidates.origin_type` har en
DB-constraint (`003_research_learning.sql`) som bara tillåter
`research_source`, `post_trade` och `manual`. Kandidaterna sparas därför som
`origin_type=manual`. Det systemgenererade ursprunget och provenance till
`breakout_trend`-profilen ligger i `evidence.origin` och
`evidence.provenance`, där bara steg 5b-skriptet läser dem.

**Följder:**
- En systemhypotes går inte att skilja från en manuellt designad kandidat på
  kolumnnivå. Filter, rapporter och audit som läser `origin_type` blandar
  ihop dem.
- Flera kedjor filtrerar på `origin_type='research_source'` och kräver en
  `research_source_id`: runnerns claim av candidate validation,
  Feature Builder-återköningen av `needs_feature` och Strategy Proposal
  (`strategy_proposal.py`). En systemhypotes kan därför aldrig köas av runnern
  och aldrig nå challenger-kedjan automatiskt, även om den valideras. Det är
  fail-closed, men det betyder också att vägen till challenger saknas.

**Vad som krävs för att lösa det (eget beslut):**
- En migration som lägger till `system_hypothesis` i check-constrainten, plus
  en repository-metod för att skapa sådana kandidater idempotent, med
  provenance-fingerprint som i `create_manual_research_candidate`.
- Ett beslut om vilka kedjor som ska acceptera `system_hypothesis`:
  runner-claim (kräver en jobbväg utan research source) och Strategy
  Proposal. Varje sådan utvidgning behöver egna tester och samma
  fail-closed-krav som `research_source`.
- Eventuell backfill av steg 5b-kandidaterna (`evidence.origin =
  'system_hypothesis'`) till det nya värdet, så att historiken blir
  konsekvent.

#### `EVIDENCE_LEVEL_NOT_IN_KNOWLEDGE_BANK`

**Status:** Öppen. Registrerad i steg 5b; inte åtgärdad.

**Beskrivning:** Steg 5b skulle sätta en evidensnivå per kandidat:
`EXPLORATORY_SIGNAL`, `REPLICATED_SIGNAL`, `REGIME_CONDITIONAL`, `SUPPORTED`
eller `REJECTED`. Den vokabulären finns inte i systemet. Det finns tre andra,
oberoende skalor:
- `knowledge_items.evidence_quality` (`048_knowledge_bank.sql`):
  `insufficient` / `weak` / `medium` / `strong` / `unknown`.
- `knowledge_items.evidence_state`: `OBSERVED` / `ASSOCIATION_ONLY` /
  `TESTED_SUPPORTED` / `TESTED_NOT_SUPPORTED` / `INSUFFICIENT`.
  Historical-validation-projektorn sätter alltid `OBSERVED` när fönster finns.
- Evidence Policy v1: `NOT_ENOUGH_EVIDENCE` / `EVIDENCE_SUPPORTED` /
  `DATA_QUALITY_BLOCKED`.

Steg 5b sparar därför sin beskrivande etikett
(`breakout-trend-evidence-label-v1`: `REJECTED` / `EXPLORATORY_SIGNAL` /
`REGIME_CONDITIONAL`) i experimentets sammanfattning
(`summary.evidence_level`) och i kandidatens valideringssammanfattning.
Knowledge-items får `evidence_quality=insufficient` vid 0 trades, annars
`weak`. `REPLICATED_SIGNAL` och `SUPPORTED` sätts aldrig, eftersom körningen
saknar oberoende, icke-överlappande fönster.

**Följder:**
- Etiketten är osynlig för allt som läser Knowledge Bank: retrieval,
  hypothesis ranking och Evidence Policy. Hypothesis ranking viktar bara
  `weak`/`medium`/`strong`. En `insufficient`-post (0 trades) ger ingen
  kvalitetspoäng.
- Ett negativt resultat (`REJECTED`) och ett ofullständigt (`insufficient`)
  syns båda men skiljs bara åt i experimentets sammanfattning. Knowledge Bank
  kan inte fråga efter "avfärdade strategier" som kategori, så det
  upprepningsskydd som negativa resultat ska ge är svagare än avsett.
- Etikettreglerna är en körspecifik konvention i skriptet, inte en versionerad
  policy i `app/`.

**Vad som krävs för att lösa det (eget beslut):**
- Välj en enda kanonisk skala. Antingen mappas steg 5b-vokabulären på
  befintliga fält (t.ex. `REJECTED` → `evidence_state=TESTED_NOT_SUPPORTED`,
  vilket kräver att projektorn får sätta det utifrån ett testat utfall), eller
  så införs ett versionerat fält med egen constraint.
- Flytta etikettreglerna från skriptet till en versionerad policy i `app/`.
  `REPLICATED_SIGNAL` och `SUPPORTED` får bara sättas av Evidence Policy
  (oberoende, icke-överlappande replikering), aldrig av en enskild körning.
- Backfill av steg 5b-experimentens `summary.evidence_level` till den valda
  skalan.

#### `BREAKOUT_TREND_NO_EDGE`

**Status:** REJECTED. Registrerad 2026-10-20.

**Vad testades:** `breakout-trend`, gren A (5m Bollinger-breakout,
`breakout-trend-5m-bollinger`, spec `breakout-trend-candidates-v3`, kandidat
`890f768b-6826-5d69-9491-42681b2f85e5`) på BTC/USD. 10 bps avgift + 5 bps
slippage per sida, beslut var 5:e minut, 72 h maxhålltid, stopp 2,5 %,
`take_profit_rr` 1,5 (mål +3,75 %). Walk-forward-fönster 10–14 (testperioder
2022-06-02 → 2023-09-27), research experiment
`e5098bfb-a505-4f83-92fe-f30173f3a9ff`.

**Resultat** (från `report.json` och `diagnose_A.json` på VPS:en): 261 trades,
38,3 % win rate, −0,13 R per trade, −8,62 USD netto, 1 av 5 fönster positivt.
92,5 % av förlust-trades låg på vinst innan de vände (78,3 % skulle ha varit
lönsamma efter kostnader om de stängts på toppen).

**Varför det inte fungerar:** signalen hittar rörelser, men exit-strategin ger
tillbaka vinsten. Med 10 + 5 bps per sida ger målet cirka +3,45 % och stoppet
cirka −2,80 % netto, så break-even ligger på cirka 45 % vinnande trades. 38,3 %
är cirka 6,5 procentenheter under. Brutto var resultatet nära noll
(−0,88 USD); avgifter och slippage (7,74 USD) står för cirka 90 % av
nettoförlusten.

**Omfattning:** beslutet bygger på gren A och en symbol. B, C och D är inte
körda med v3. Tidigare körningar stöder samma bild men är inte jämförbara:
v1 (40 bps, A–D, arkiverad som felkonfigurerad) och v2 (stopp 1,8 %, RR 2,0,
A på BTC/USD, avbruten efter 9 fönster). Parametrarna i v3 valdes efter att
v2 setts, och testet kördes därför på fönster som inte ingick i diagnosen.

**Vad som inte testades:**
- EMA200 på 240m. Trendvillkoret ligger på samma tidsram som signalen (5m).
- ATR-stopp (saknas i genomet, se `MISSING_ATR_STOP_IN_GENOME`).
- Regimfilter. Alla entries klassas som `transition`, men det är en artefakt:
  kandidaten har bara 5m-snapshots, och utan högre tidsram sätter
  `market_regime.py` `transition` så fort 5m-trenden inte är neutral. Ett
  filter skulle ha blockerat alla entries.

**Nästa steg:** gå vidare till `mean_reversion`. `breakout-trend` ska inte
köras igen utan nya primitiver (ATR-stopp, EMA200 på 240m) eller ny data.

**Knowledge Bank:** experimentets fem poster från historical-validation-
projektorn (`evidence_state = OBSERVED`) ligger kvar oförändrade, eftersom
`knowledge_items` och `knowledge_relations` är append-only. Avvisningen
registreras som en ny post med `evidence_state = TESTED_NOT_SUPPORTED` (det
finns inget värde `REJECTED`), `projector_name = operator-verdict`, och samma
subject och scope som experimentets `STRATEGY_HISTORICAL_VALIDATION`-post. De
fem observationerna kopplas till den med relationen `SUPPORTS`, inte
`SUPERSEDES`: en ersatt post döljs i sökning och listning
(`knowledge_repository.py`), och då skulle själva resultaten försvinna ur
kunskapsbanken. **Verifierat på VPS:en 2026-10-20 (release `af57b86`):**
avvisningen `b20fd8c8-8bab-417f-8b77-42545ad3959d` på experiment
`e5098bfb-a505-4f83-92fe-f30173f3a9ff`, med 5 `SUPPORTS`-relationer.

**Relaterade gap:** `MISSING_ATR_STOP_IN_GENOME`,
`RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR`.

#### `breakout-trend-v2` (1h, kompression, 4h-trend, strukturstopp)

**Status:** v1 körd 2026-10-20 på BTC/USD, fönster 10–14: 0 trades
(`REJECTED`), men **på grund av ett fel i `prior_high_20`**, inte trösklarna
(se v1-resultat nedan; rättat samma dag, omkörning krävs). v2 med lägre
trösklar byggd samma dag, **inte körd än**. Ny
hypotes (operatörsförslag från ChatGPT/Grok), inte bevisad. Körs på VPS:en
från en klon (se "Running research scripts from a clone").

**Kandidater** (`backend/scripts/run_breakout_trend_v2_candidates.py`, spec
`breakout-trend-v2-candidates-v1`, BTC/USD och ETH/USD, alla 24 fönster):
A utan ADX (`breakout-trend-v2-1h`, `ddd17b82-1264-56a8-8062-83838236fb46`)
och B med ADX (`breakout-trend-v2-1h-adx`, `9534264d-2f0d-57f7-b231-9eb46818ae70`).
Beslut var 15:e minut (runtime-takten) på senaste stängda 1h- och 4h-ljus.
`research_evaluation_interval_minutes` får bara sänka takten under 15
minuter; en första version med 60 (`56474299-…`, `f2274c35-…`) avvisades med
`invalid_research_evaluation_interval` innan något fönster kördes.

| Regel | Tidsram | Uttryck |
|---|---|---|
| Kompression | 1h | BBW(20, 2,0) gjorde ett nytt 20-bar-lågt (`lte`) minst en gång inom de 6 senaste stängda ljusen (history `recent_low`) |
| Trend | 4h | EMA200 varm, `ema_200_distance_pct > 0`, EMA50 stigande: EMA50 nu > lag 1 > lag 2 (history på `ema_50`) |
| Breakout | 1h | close > högsta high i de 20 stängda ljusen före (history `rolling max`, offset 1) |
| Volym | 1h | `volume_ratio_20 >= 1,3` |
| Endast B | 1h | `adx_14 > 20` och ADX nu > ADX förra ljuset |

Exit: stopp `structure-20-atr-research-v1` med referens `prior_high_20`
(breakout-nivån − 0,5 × ATR(14) 1h), entry hoppas över om stoppet inte är
1,0–2,5 ATR under entry. Trail `research-exit-policy-v2` 3 × ATR(14) 1h från
högsta pris, aktiv från +1R. Inget fast mål, ingen delexit, ingen
regel-exit, 30 dagars maxhålltid. Storlek som trendföljning v3 (1 % risk per
trade, kassa- och positionstak 50 %), så resultaten kan jämföras per
riskenhet.

**Avvikelser från specifikationen (alla dokumenterade i kandidatens
provenance):**
- "close > föregående 20 highs + 0,1 × ATR" är ingen egen regel: ett stopp
  minst 1,0 ATR bort kräver att close ligger minst 0,5 ATR över nivån, så
  villkoret är alltid uppfyllt för en godkänd entry. History-motorn har
  ingen ATR.
- Kompressionen använder `recent_low` (nytt 20-bar-lågt inom 6 ljus), inte
  `rolling_min(bbw, 30)`; det senare är ett annat villkor.
- "EMA50 stigande" använder EMA50-värdet (`ema_50`), inte
  `ema_50_distance_pct`, som mäter priset mot EMA50.
- Ingen maxhålltid angavs; 30 dagar är satt som tak, annars skulle swing-
  standarden 72 h stänga trenderna.

**Ny primitiv:** referensen `prior_high_20` (se Research history enhancement
ovan). `high_20` i Quant-snapshoten inkluderar breakout-ljuset självt, så
stoppet hamnar över entry och varje breakout skulle underkännas.

**Ingen PAPER-behörighet:** PAPER-aktivering avvisar både
`system_hypothesis`-adaptrarna och strukturstoppet
(`research_structure_stop_not_paper_supported`). Inga ändringar i PAPER,
Risk Guard, v3 eller seed-agenterna.

**Jämförelse:** trendföljning v3 (BTC fönster-Sharpe 0,65, ETH 1,09) och
`BREAKOUT_TREND_NO_EDGE` (5m, −0,13 R per trade). Resultaten läggs in här
efter körningen.

**v1-resultat** (VPS 2026-10-20, klon på `f54a579`, kandidat A `ddd17b82`,
BTC/USD, fönster 10–14, valideringsfingerprint `764bd1b9…`, experiment
`49bd8e01-2ce9-4490-9fd2-f748f1dc074c`): 0 trades, experimentet sparat som
`REJECTED`. **Resultatet är ogiltigt.** Fönstren gav 31 entry-signaler
(9, 2, 13, 6, 1; varje 1h-signal räknas upp till fyra gånger med
15-minuterstakten) och `entry_risk_plan_rejections` var lika med signalerna i
alla fem fönster, alltså stoppade strukturstoppet varje entry. En
skrivskyddad omräkning av de 11 signaltimmarna juli–oktober 2022 gav
`missing_structure_atr_reference` på alla 11, även när stoppet låg inom
gränserna: PostgreSQL på VPS:en lämnar ljusens tider i sessionens tidszon
(`+02:00`) medan snapshoten anger UTC, och `_prior_high` jämförde tiderna som
text. Stoppavstånden vid de 11 timmarna: fem under 1,0 ATR (0,59–0,94), fyra
inom 1,0–2,5 ATR (1,06, 1,38, 1,53, 1,88) och två över 2,5 ATR (2,87, 3,24).
Med rättelsen hade alltså minst fyra blivit affärer i fönster 1.

**Rättelse (2026-10-20):** `_prior_high` jämför tidpunkter, inte text
(`backtest_analysis.py`). `PRIOR_HIGH_REFERENCE_VERSION =
"prior-high-reference-v2"` ingår i valideringens checkpoint-fingerprint för
genom med `prior_high_20`/`prior_high_10`, så en omkörning räknar om fönstren
i stället för att återanvända de felaktiga; andra genom får oförändrat
fingerprint. Test:
`test_prior_high_matches_candle_times_from_a_non_utc_session`.

Diagnosens `all_rules_pass_count = 2` gäller bara de 60 dagarna fram till
2023-10-04, inte testfönstren. Regelpassage där: `close_above_prior_20_high` 3,6 %, `bbw_new_20_low_within_6`
32,7 %, `volume_ratio_20 >= 1,3` 25,4 %, `ema_200_distance_pct > 0` 19,2 %,
`ema50_rising_3_closed` 37,0 %.

**v2** (spec `breakout-trend-v2-candidates-v2`, standard i skriptet sedan
2026-10-20; v1 återskapas med `--spec v1` och behåller sina id). Kandidat A
`6fce62c9-ee5f-5e3d-8d2e-d82b553aaf19`, B
`17b3a08c-1936-5342-b2b8-85cd37b49dfa` (utan 60-minuterstakten; de tidigare
v2-id:na `593cdaf8-…`/`440f3eb8-…` hade den och kan inte valideras). Samma entry-principer, tre trösklar
sänkta, allt annat oförändrat (kompression, 4h-trend, ATR-trail, maxhålltid,
storlek):

| Regel | v1 | v2 |
|---|---|---|
| Breakout | close > högsta high i de 20 ljusen före | close > högsta high i de 10 ljusen före (`close_above_prior_10_high_60`) |
| Volym | `volume_ratio_20 >= 1,3` | `volume_ratio_20 >= 1,0` |
| Strukturstopp | `prior_high_20` − 0,5 × ATR, 1,0–2,5 ATR | `prior_high_10` − 0,5 × ATR, 1,0–3,5 ATR |

Stoppet räknas från samma 10-bar-nivå som breakouten. Med `prior_high_20`
skulle en close över 10-bar-högsta men under 20-bar-högsta få ett stopp över
entry (`invalid_long_structure_stop`), så de nya signalerna skulle avvisas
av stoppet i stället för att testas. Den nya referensen `prior_high_10` är
research-only och ändrar inte `prior_high_20`; PAPER avvisar fortfarande hela
strukturstoppet.

v2:s trösklar valdes innan felet hittades. Av v1:s 11 analyserade
signaltimmar låg fem under nedre gränsen 1,0 ATR och två över 2,5 ATR; v2
höjer den övre till 3,5 men behåller den nedre och bufferten. Kör v1 igen
med rättelsen innan v2 bedöms, så att trösklarna bedöms på giltiga fönster.

**Körning med Test-Roboten:** samma kedja kan köas, se "Research
orchestrator" ovan (exempelposten där är kandidat A, spec v2, BTC/USD
2020-01-01 → 2021-12-31).

**Körning** (research-klonen, fönster 10–14, bara BTC/USD, kandidat A):

```bash
cd ~/tc-research/backend
set -a; source /etc/tradingcenter/.env; set +a
export PYTHONPATH=$PWD RESEARCH_VALIDATION_START_DATE=2021-06-01 RESEARCH_VALIDATION_END_DATE=2023-10-04 MARKET_DATA_SYMBOLS=BTC/USD
PY=/opt/tradingcenter/app/backend/.venv/bin/python
OUT=/var/lib/tradingcenter/breakout-trend-v2
$PY scripts/run_breakout_trend_v2_candidates.py create --only A --apply
$PY scripts/run_breakout_trend_v2_candidates.py validate --only A --output $OUT/validate_v2.json > $OUT/validate_v2.log 2>&1
$PY scripts/run_breakout_trend_v2_candidates.py report --only A --output-dir $OUT --output $OUT/report_v2.json > /dev/null
$PY scripts/run_breakout_trend_v2_candidates.py diagnose --candidate A --symbol BTC/USD --output $OUT/diagnose_v2.json
$PY scripts/run_breakout_trend_v2_candidates.py persist --only A --apply
```

#### `mean_reversion` (balanced-day): kort test

**Status:** klart 2026-10-20. Avvisat, se `MEAN_REVERSION_NO_EDGE` nedan.

**Kandidat:** `backend/scripts/run_mean_reversion_candidates.py` (spec
`mean-reversion-candidates-v1`, lineage `mean-reversion-15m`). Profilens gate
(`_balanced_gate`) har en enda gren och blir därför en kandidat som ger exakt
samma beslut som gaten (`tests/test_mean_reversion_candidates.py`). Alla villkor
på 15m: `rsi_divergence = bullish` (lägre botten i pris men högre RSI mellan de
två senaste bekräftade bottnarna), stängning på eller under `vwap_20`,
`nearest_support_strength >= 70`, `nearest_support_distance_pct <= 1` och
EMA200-uppvärmning klar. Jämförelsen mot VWAP är en verifierad härledd feature
(`derived_expression`, `lte(close_price, vwap_20)`). Bara long.

**Inställningar:** beslut var 15:e minut, 240 candles, 72 h maxhålltid
(`swing`), stopp 2,0 % (seedens värde) och `take_profit_rr` 1,5 (mål +3,0 %;
seedens 2,1 sänkt för testet), övrig risk från `balanced-day`-seeden
(positionsstorlek 8 % av kassan). 10 + 5 bps per sida ger break-even vid cirka
46 % vinnande trades. Ingen exit vid VWAP: bara stopp, mål och maxhålltid, som
i breakout-testet. Profilens stopp under stödet går inte att uttrycka i
genomet (`MISSING_ATR_STOP_IN_GENOME`).

**Testupplägg:** BTC/USD, walk-forward-fönster 10–14 (samma perioder som
breakout v3, 2022-06-02 → 2023-09-27), så att strategierna jämförs på samma
marknad. Skriptet återanvänder breakout-skriptets kommandon oförändrade. Det
har ingen baslinje: `balanced-day`-seeden kräver Macro, som saknar historik,
så dess FAITHFUL-replay kan aldrig köpa. Skriptet körs från en separat klon,
aldrig från deploy-checkouten `/opt/tradingcenter/app`.

#### `mean_reversion` v2: VWAP-exit och lägre mål

**Status:** klart 2026-10-20. Avvisat, se `MEAN_REVERSION_NO_EDGE` nedan.

**Syfte:** se om exit-ändringar förbättrar v1, där 72 % av förlust-trades låg
på nettovinst innan de vände. Samma entry-regler, stopp 2,0 %, 72 h
maxhålltid, BTC/USD, fönster 10–14. Spec `mean-reversion-candidates-v2`
(standard i `run_mean_reversion_candidates.py`), kandidat
`bc5a1f10-97f9-575e-a82d-d0c3e0a15644`. v1 återskapas med `--spec v1` och ger
fortfarande kandidat `28df8de0-19d7-5b75-a3ca-1817c7d1c207`.

**Två ändringar:**
- `take_profit_rr` 1,5 → 1,2 (mål +2,4 %).
- VWAP-exit: exit-regeln `close_above_vwap_20` på 15m, en härledd feature
  `gt(close_price, vwap_20)`. `research_rule_spec_v1` kör exit-regler i
  replay: en träffad regel ger SELL, som stänger hela positionen med
  exit-orsaken `signal_exit`. Breakout-testerna gav aldrig SELL bara för att
  deras `exit_rules` var tomma. Villkoret är strikt större än, inte `>=`: en
  exit-signal går före entry i `research_rule_spec_v1`, så `>=` skulle också
  blockera entries när stängningen ligger exakt på `vwap_20` och därmed ändra
  entry-reglerna.

**Break-even:** med 10 + 5 bps per sida ger målet cirka +2,10 % och stoppet
cirka −2,30 % netto, så trades som bara stängs på mål eller stopp behöver
cirka 52 % vinnande (mot cirka 46 % med RR 1,5). Det lägre målet höjer alltså
break-even. VWAP-exits stänger med mindre belopp än både mål och stopp, så
win rate går inte att jämföra med v1; avkastning och R per trade avgör.

#### `mean_reversion` v3: RR 1,0 utan VWAP-exit

**Status:** klart 2026-10-20. Avvisat (TESTED_NOT_SUPPORTED), se
`MEAN_REVERSION_NO_EDGE` nedan.

**Syfte:** se om ett lägre mål räcker för att ta v1 (brutto −0,44 USD) över
break-even. Enda ändringen mot v1 är `take_profit_rr` 1,5 → 1,0 (mål +2,0 %).
Stopp 2,0 %, 72 h maxhålltid, inga exit-regler, samma entry-regler, BTC/USD,
fönster 10–14. Spec `mean-reversion-candidates-v3` (nu standard i
`run_mean_reversion_candidates.py`), kandidat
`744aa050-335b-5a8f-b60a-9fffad1b9ffc`. v1 och v2 återskapas med `--spec v1`
respektive `--spec v2` och ger oförändrade kandidat-id.

**Break-even:** med 10 + 5 bps per sida blir målet cirka +1,70 % och stoppet
cirka −2,30 % netto, så trades som stängs på mål eller stopp behöver cirka
57,5 % vinnande (52 % med RR 1,2, 46 % med RR 1,5). Lägre mål höjer alltså
break-even; win rate måste stiga mer än så för att det ska löna sig.

**Körning** (VPS, separat klon, inte `/opt/tradingcenter/app`):

```bash
$PY scripts/run_mean_reversion_candidates.py create --only A --apply
$PY scripts/run_mean_reversion_candidates.py validate --only A --output $OUT/validate_mr_v3.json
$PY scripts/run_mean_reversion_candidates.py report --only A --output-dir $OUT --output $OUT/report_mr_v3.json > /dev/null
$PY scripts/run_mean_reversion_candidates.py diagnose --candidate A --symbol BTC/USD --output $OUT/diagnose_mr_v3.json
```

#### `mean_reversion` v4: exit policy v2

**Status:** klart 2026-10-20. Avvisat, men testet mätte inte det som var
avsett, se resultatet nedan.

**Syfte:** testa Groks fullständiga exit på den signal som v1–v3 visade
hittar rörelser men tappar dem (67–72 % av förlust-trades var nettopositiva
innan de vände). Samma entry-regler och stopp 2,0 % som v1, 72 h maxhålltid,
BTC/USD, fönster 10–14. Spec `mean-reversion-candidates-v4` (nu standard),
kandidat `1a865b81-2238-57b6-8fe9-8def79d5ae95`. v1–v3 behåller sina id.

**Exit** (`research-exit-policy-v2`): sälj 50 % vid +1R (+2,0 %), flytta
stoppet till +0,1R (+0,2 %) vid +1,5R (+3,0 %), trail resten med
2 × ATR(14) på 60m från högsta pris sedan entry. Två avsteg att känna till:
- Genomets `take_profit_rr` läses av Risk Guard i replay och kan inte vara
  null med procentstopp. RR 10 (+20 % inom 72 h) står för "inget fast mål";
  rapporten ska visa noll `take_profit_exit`.
- ATR-trailen har ingen aktivering och gäller från första candle. 2 × ATR på
  15m är långt under 2 % och skulle ersätta stoppet direkt, därför 60m, där
  2 × ATR ligger nära 2 %.

**Bedömning:** vinsterna varierar i storlek, så win rate räcker inte. R per
trade och netto efter avgifter avgör. Positivt netto och minst 3 av 5
positiva fönster motiverar fler fönster; annars är `mean_reversion` avvisad
även med fullständig exit.

**Resultat** (VPS, research-klonen på main `7ff7d1c`, `saved_windows=5`,
`status=rejected`, `one_or_more_challenger_gates_failed`): 256 trades, 75
vinster, 29,3 % win rate, 0 av 5 fönster positiva, snitt −1,22 % per fönster
(bear −1,23 % över tre fönster, bull −1,40 %, range −0,98 %). Exits: 248
`research_atr_trailing_stop_exit`, 5 `stop_loss_exit`, 1
`research_breakeven_stop_exit`, 2 slut på backtest. Medianhålltid 375
minuter. 97 av 181 förlust-trades (54 %) låg på nettovinst innan de vände.

**Tolkning:** ATR-trailen låg över 2 %-stoppet nästan direkt efter varje köp
och blev i praktiken stoppet; bara 5 trades nådde det ursprungliga stoppet.
Trades stängdes innan +1R, så scale-out och breakeven kom nästan aldrig i
spel. Testet mätte alltså ett snävt rullande stopp från första candlen, inte
Groks upplägg där trailen tar över efter scale-out. Orsaken är att
`atr_trail` i `research-exit-policy-v2` saknar aktiveringsnivå; procent-
trailen har `activation_pct`. Ett v5 med aktivering vid +1R krävs för att
testa den avsedda exiten.

**Körning** (research-klonen på main, inte `/opt/tradingcenter/app`):

```bash
$PY scripts/run_mean_reversion_candidates.py create --only A --spec v4 --apply
$PY scripts/run_mean_reversion_candidates.py validate --only A --spec v4 --output $OUT/validate_mr_v4.json
$PY scripts/run_mean_reversion_candidates.py report --only A --spec v4 --output-dir $OUT --output $OUT/report_mr_v4.json > /dev/null
$PY scripts/run_mean_reversion_candidates.py diagnose --candidate A --spec v4 --symbol BTC/USD --output $OUT/diagnose_mr_v4.json
```

#### `mean_reversion` v5: ATR-trail aktiverad vid +1R

**Status:** klart 2026-10-20. Avvisat. Körd på 24 fönster, inte 5, se
resultatet nedan.

**Syfte:** testa den exit v4 var avsedd att testa. Enda ändringen mot v4 är
`atr_trail.activation_r` 1,0: trailen börjar först när högsta pris sedan entry
är +1R (+2,0 %), samtidigt som scale-out. Innan dess gäller 2 %-stoppet.
Allt annat lika v4: samma entry-regler, sälj 50 % vid +1R, stopp till +0,1R
vid +1,5R, trail 2 × ATR(60m), RR 10 som inget fast mål, 72 h maxhålltid,
BTC/USD, fönster 10–14. Spec `mean-reversion-candidates-v5` (nu standard),
kandidat `79dd0add-a094-5954-b697-acb2305e1075`. v1–v4 behåller sina id.

**Bedömning:** som v4, R per trade och netto efter avgifter. Väntat jämfört
med v4: färre `research_atr_trailing_stop_exit` före +1R, fler
`stop_loss_exit` och fler scale-outs. Faller v5 också är `mean_reversion`
avvisad även med Groks fullständiga exit.

**Resultat** (VPS, research-klonen på main `51f52a9`, `saved_windows=24`,
`status=rejected`, `one_or_more_challenger_gates_failed`): körningen startades
i ett skal utan `RESEARCH_VALIDATION_START_DATE`/`END_DATE`, så den använde
standardperioden 2019 → 2026 med 24 fönster i stället för fönster 10–14. Den
är därför inte direkt jämförbar med v1–v4 men täcker alla marknadstyper.
805 trades, 389 vinster, 48,3 % win rate. Snitt per fönster: bear −1,33 %
(9 fönster), bull −0,17 % (10), range −0,42 % (5), totalt cirka −0,66 %.
Exits: 383 `stop_loss_exit`, 358 `research_atr_trailing_stop_exit`, 53
maxhålltid, 3 `research_breakeven_stop_exit`, 8 slut på backtest.
Medianhålltid 1 035 minuter. 289 av 416 förlust-trades (69 %) låg på
nettovinst innan de vände.

**Tolkning:** aktiveringen fungerade; trailen tog inte längre över före +1R
(jämför v4: 248 av 256 trail-exits). Groks fullständiga exit, scale-out vid
+1R, breakeven och ATR-trail efter +1R, gav ändå negativt netto i alla tre
marknadstyper, även bull. Signalen bär inte kostnaderna oavsett exit.

**Körning** (research-klonen på main, inte `/opt/tradingcenter/app`):

```bash
$PY scripts/run_mean_reversion_candidates.py create --only A --spec v5 --apply
$PY scripts/run_mean_reversion_candidates.py validate --only A --spec v5 --output $OUT/validate_mr_v5.json
$PY scripts/run_mean_reversion_candidates.py report --only A --spec v5 --output-dir $OUT --output $OUT/report_mr_v5.json > /dev/null
$PY scripts/run_mean_reversion_candidates.py diagnose --candidate A --spec v5 --symbol BTC/USD --output $OUT/diagnose_mr_v5.json
```

#### `mean_reversion` v6: 1h-signal

**Status:** klart 2026-10-20. Avvisat (TESTED_NOT_SUPPORTED), bästa
mean_reversion-versionen hittills.

**Syfte:** se om längre tidsram ger rörelser som är stora nog att bära
kostnaderna. v1:s design (inga exit-regler, fast stopp och mål) med alla fem
entry-regler på stängd 1h-candle i stället för 15m. Stopp 3,0 % (från 2,0 %),
`take_profit_rr` 1,5 (mål +4,5 %), maxhålltid 168 h, `research_history_candles`
240, beslut fortfarande var 15:e minut. Ingen VWAP-exit, ingen scale-out,
ingen trailing. Spec `mean-reversion-candidates-v6` (nu standard), lineage
`mean-reversion-60m`, kandidat `e23aa3ba-d6a9-557d-9e57-2dac10ba8fdf`.
v1–v5 behåller sina id.

**Maxhålltid:** replay hårdkodar 72 h för `swing` och 18 h för `day`. v6 sätter
genomfältet `research_max_hold_minutes` = 10080 (168 h), samma fält som
trend-following använder (beskrivet under "Research exit policy and ATR entry risk" nedan). PAPER använder
fältet för en aktiverad `research_rule_spec_v1`-Champion (sedan
2026-10-20), annars `agents.max_holding_minutes` som förut.

**Break-even:** mål +4,5 % och stopp −3,0 % ger netto cirka +4,20 % och
−3,30 % vid 10 + 5 bps per sida, alltså cirka 44 % vinnande.

**Resultat** (VPS, research-klonen på main `bdc0b31`, BTC/USD, fönster 10–14,
`saved_windows=5`, `status=rejected`, `one_or_more_challenger_gates_failed`):
60 trades, 23 vinster, 38,3 % win rate mot break-even cirka 44 %. 2 av 5
fönster positiva: bull +0,11 %, range +0,16 %; bear −0,93 % i snitt över tre
fönster; totalt cirka −0,51 % per fönster. Exits: 19 mål, 33 stopp, 6
maxhålltid, 2 slut på backtest. Medianhålltid 2 190 minuter. 30 av 37
förlust-trades (81 %) låg på nettovinst innan de vände. Diagnose på senaste
fönstret: `rsi_divergence` uppfylld i 2,8 % av punkterna, inga entries.
Replay-basen blev 60m eftersom alla regler ligger på 1h, så beslut och
stopp/mål-kontroll sker per timme; det ger samma entry-tidpunkt som 15 min
men grövre intrabar-upplösning (stopp först vid samma candle).

Ett första försök körde ETH/USD i stället (skalet hade
`MARKET_DATA_SYMBOLS=ETH/USD`); synliga fönster: −1,55 %, −1,62 %, −0,37 %,
alla bear.

**Tolkning:** 1h minskade kostnadsbördan (60 trades mot 152 i v1) men inte
tillräckligt. Hela förlusten kommer från bear-fönstren; bull och range är
svagt positiva. Kvarvarande, otestad hypotes: entries bara när 4h-biasen
inte är bearish.

**Körning** (research-klonen på main). Valideringen tar period och symboler
från miljön, inte från scriptet: utan `RESEARCH_VALIDATION_START_DATE`/`END_DATE`
blir det standardperioden med 24 fönster (som i v5), och utan
`MARKET_DATA_SYMBOLS=BTC/USD` körs varje konfigurerad symbol (första
v6-försöket startade på ETH/USD). Sätt alla tre:

```bash
export RESEARCH_VALIDATION_START_DATE=2021-06-01 RESEARCH_VALIDATION_END_DATE=2023-10-04 MARKET_DATA_SYMBOLS=BTC/USD
$PY scripts/run_mean_reversion_candidates.py create --only A --spec v6 --apply
$PY scripts/run_mean_reversion_candidates.py validate --only A --spec v6 --output $OUT/validate_mr_1h.json
$PY scripts/run_mean_reversion_candidates.py report --only A --spec v6 --output-dir $OUT --output $OUT/report_mr_1h.json > /dev/null
$PY scripts/run_mean_reversion_candidates.py diagnose --candidate A --spec v6 --symbol BTC/USD --output $OUT/diagnose_mr_1h.json
```

#### `MEAN_REVERSION_NO_EDGE`

**Status:** TESTED_NOT_SUPPORTED (valideringsstatus `rejected`). Registrerad
2026-10-20.

**Vad testades:** `mean_reversion` (`balanced-day`-profilen, 15m, BTC/USD) i
två versioner, båda med 10 bps avgift + 5 bps slippage per sida, beslut var
15:e minut, 72 h maxhålltid och walk-forward-fönster 10–14 (testperioder
2022-06-02 → 2023-09-27, samma som `BREAKOUT_TREND_NO_EDGE`):
- v1 (kandidat `28df8de0-19d7-5b75-a3ca-1817c7d1c207`): SL 2,0 %, TP RR 1,5,
  bara stopp, mål och maxhålltid.
- v2 (kandidat `bc5a1f10-97f9-575e-a82d-d0c3e0a15644`): SL 2,0 %, TP RR 1,2,
  plus VWAP-exit (`close > vwap_20`).
- v3 (kandidat `744aa050-335b-5a8f-b60a-9fffad1b9ffc`): SL 2,0 %, TP RR 1,0,
  bara stopp, mål och maxhålltid.
- v4 (kandidat `1a865b81-2238-57b6-8fe9-8def79d5ae95`): SL 2,0 %,
  `research-exit-policy-v2` med ATR-trail från entry.
- v5 (kandidat `79dd0add-a094-5954-b697-acb2305e1075`): som v4 men
  ATR-trail aktiverad vid +1R; körd på 24 fönster 2019 → 2026.
- v6 (kandidat `e23aa3ba-d6a9-557d-9e57-2dac10ba8fdf`): v1:s design på 1h,
  SL 3,0 %, TP RR 1,5, 168 h maxhålltid.

Båda kördes på VPS:en 2026-10-20 från en separat klon (v1 på `d259e59`, v2 på
`a0169a7`, som efter rebase på main är `e4299fb` med samma innehåll). Valideringen gav `status=rejected`
(`one_or_more_challenger_gates_failed`) med `saved_windows=5` för båda.

**Resultat** (från `report` och `diagnose` på VPS:en):
- v1: 152 trades, 38,8 % win rate, −0,16 R per trade, −4,06 USD netto,
  0 av 5 fönster positiva. Brutto −0,44 USD, avgifter och slippage
  3,62 USD. 72 % av förlust-trades låg på nettovinst innan de vände.
- v2: 306 trades, 23,9 % win rate, −0,14 R per trade, −7,20 USD netto,
  0 av 5 fönster positiva. VWAP-exit stängde 288 av 306 trades, medianhålltid
  75 minuter. Brutto +0,08 USD, avgifter och slippage 7,28 USD.
- v3: 166 trades, 77 vinster, 46,4 % win rate mot break-even cirka 57,5 %,
  1 av 5 fönster positiva (range +0,36 %), snitt −0,87 % per fönster (bear
  −1,27 % över tre fönster, bull −0,91 %). Exits: 71 mål, 73 stopp, 19
  maxhålltid, 3 slut på backtest. Medianhålltid 945 minuter. 60 av 89
  förlust-trades (67 %) låg på nettovinst innan de vände. Validering
  `status=rejected` (`one_or_more_challenger_gates_failed`), `saved_windows=5`,
  körd från research-klonen på main `fa5da04`.

**Varför det inte fungerar:** v1 var nära noll brutto men under break-even
(cirka 46 % vid 10 + 5 bps). v2 visade att VWAP-exit stänger för tidigt:
priset når VWAP inom någon timme, långt innan målet, så vinsterna blir för små
för att bära kostnaderna. Brutto var v2 i stort sett noll, men dubbelt så många
trades gav dubbelt så höga kostnader. Signalen ger ingen rörelse som är större
än kostnaden för en tur och retur (cirka 0,30 %). v3 visade att ett lägre fast
mål inte hjälper: win rate steg 7,6 punkter (38,8 → 46,4 %) men break-even steg
11,5 punkter (46 → 57,5 %), så avståndet till lönsamhet växte. Mål och stopp
träffades ungefär lika ofta, och två av tre förlust-trades var nettopositiva
innan de vände till stoppet. Kvarvarande hål är exit-tajmingen, inte målets
nivå.

**Vad som inte testades:**
- Bredare stopp (2,5 %).
- Stopp under stödet. Profilens stoppmodell går inte att uttrycka i genomet
  (`MISSING_ATR_STOP_IN_GENOME`).
- Trailing stop. Backtestmotorn har en research-trailing
  (`profit-protection-trailing-v1`); sedan 2026-10-20 kan en kandidat sätta
  den med genomfältet `research_exit_policy`. Inte testad på mean_reversion.
- Tidsbaserad exit utöver maxhålltiden.

**Nästa steg:** antingen testa v1 med bredare stopp eller trailing stop, eller
gå vidare till de strategifamiljer som återstår (se
"Strategitestning – sammanfattning" nedan). `mean_reversion` ska inte köras
igen med samma entry och samma exits.

**Knowledge Bank:** registreras för hela familjen (v1–v6) med
`scripts/register_operator_verdict.py`, se `MEAN_REVERSION_NO_EDGE`
(slutsats) under "Strategitestning – sammanfattning". Posten kopplas inte med
`SUPPORTS`-relationer till experimentens `OBSERVED`-poster; den refererar
kandidaterna i `provenance.candidate_ids`.

Tidigare, för v2 ensam: verdict-posten `ac9f193e-7b84-461c-8089-e077c415beff` (`TESTED_NOT_SUPPORTED`,
`operator-verdict`) skapades för v2:s experiment
`6bfd992b-353b-4342-bdb9-62b838aa2f4f` och har 5 `SUPPORTS`-relationer från
dess `OBSERVED`-poster. **Verifierat på VPS:en 2026-10-20 (release
`af57b86`).** Familjeposten ovan ersätter den inte; Knowledge Bank är
append-only.

**Relaterade gap:** `MISSING_ATR_STOP_IN_GENOME`,
`RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR`.

#### `LIQUIDITY_SWEEP_NO_TRADES`

**Status:** TESTED_NOT_SUPPORTED. Registrerad 2026-10-20.

**Vad testades:** `liquidity_sweep_reversal` (`conservative-day`), kandidat A
(15m) på BTC/USD, fönster 10–14, i två versioner: v1 lika med profilens gate
(kandidat `6f7412a6-c333-5f69-baed-11b31ab94085`) och v2 med lättade trösklar
för stöd och volym (kandidat `5b9927e7-f28c-59c6-9d79-6cc1eb0c2aea`; v2 på
`2c03c4b`).

**Resultat:** 0 trades i båda. `all_rules_pass_count = 0`: de sex villkoren
var aldrig uppfyllda samtidigt, inte heller när stödstyrkan sänktes till 50,
stödavståndet höjdes till 2 % och volymkravet sänktes till 0,8.

**Varför:** `liquidity_sweep_reclaim` (senaste candlens low under senaste swing
low och stängning över den) är i sig ovanlig och kräver att en sweep just
hänt. Den sammanfaller sällan med `macd_histogram > 0`, eftersom histogrammet
oftast är negativt direkt efter ett fall under en swing low. Villkoren
motverkar varandra. Det är ett resonemang, inte uppmätt: `diagnose` mäter
regelpassage över de senaste dagarna, inte över testperioden, och mäter inte
samförekomst.

**Vad som inte testades:** att släppa `macd_histogram > 0` eller ersätta det
med en bekräftelse candlen efter sweepen; gren B (60m).

**Nästa steg:** inga fler körningar med samma villkor. Vill man pröva
sweep-idén igen är MACD-villkoret det som ska ändras först, och det är ett
beslut, inte en tröskeljustering.

**Knowledge Bank:** registreras som `TESTED_NOT_SUPPORTED` med
`projector_name = operator-verdict`, som de tidigare avvisningarna.
**Verifierat på VPS:en 2026-10-20 (release `af57b86`):** v2 kandidat A
sparades först (experiment `1b0aa524-5a3c-473d-aa58-c421ed98f9bc`, 5
observationer trots 0 trades); avvisningen
`8f469d9f-2577-44ce-b04b-950241fa7cc2` har 5 `SUPPORTS`-relationer.

**Relaterade gap:** `MISSING_ATR_STOP_IN_GENOME`,
`RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR`.

#### `trend_following` (1d trend, 4h struktur): kort test

**Status:** avvisat 2026-10-20 efter två körningar (v1 kandidat
`4d455cb1-4ea0-546b-90d9-6511789044b4` på `1cfac7a`, v2 kandidat
`1e4b6b7e-1fbc-5712-905b-1beaef340846` på `dce5b6d`, båda VPS, BTC/USD,
fönster 10–14). Se `TREND_FOLLOWING_NO_EDGE` nedan. v1:s exit-tes prövades
knappt (41 av 52 exits var maxhålltiden 72 h); v2 med 30 dagars hålltid
prövade den, och den höll inte.

**Resultat (BTC/USD, fönster 10–14):** 52 trades, 36,5 % win rate, −0,04 R
per trade, brutto +0,60 USD, kostnader 1,09 USD, netto −0,49 USD, 1 av 5
fönster positivt. Fönster 1–2 (björn 2022) gav 0 trades: 1d låg under
EMA200, så regimvillkoret höll strategin utanför kraschen. Fönster 3 (tjur):
+2,19 % mot +38,6 % buy & hold; fönster 5 (björn): −1,50 % mot −13,1 %.
Exits: 41 maxhålltid, 5 ATR-stopp, 4 trailing, 2 slut på fönster;
medianhålltid 4320 min = taket. Förlusttrades som låg på vinst först: 72,7 %
netto (78,8 % brutto), alltså oförändrat mot mean_reversion v1 (72 %) och
något lägre än breakout v3 (78,3 % netto).

**Regelpassage** (`diagnose`, 30 dagar till 2023-10-04, en punkt per dag):
EMA200 varm 100 %, 1d över EMA200 16,7 %, `bullish_structure_240` 0 %, alla
tre samtidigt 0 av 30. Månaden var sidledes-svag, så det stämmer med att
villkoret ska hålla strategin utanför; det säger inget om testperioden som
helhet.

**Tolkning:** första kandidaten med positivt brutto. Per trade gav signalen
cirka +0,17 % brutto på en notional om 7 USD, mot 0,30 % tur och retur, så
kostnaden är fortfarande större än bruttokanten. Orsaken är inte entryn utan
hålltiden: villkoret är ett tillstånd som ofta håller (475 entrysignaler av
2700 steg), och med 72 h maxhålltid och 90 min cooldown blev strategin
"var lång i trenden, uppstyckad i 3-dygnsbitar", med 0,30 % kostnad per bit.
Trailingen (2 % aktivering, 6 % trail) hann sällan verka på tre dygn. Den
återlämnade vinsten minskade därför inte; den mäter här mest att en trade
låg plus någon gång under tre dygn och stängdes på tid.

**v2-resultat** (spec `trend-following-candidates-v2`; enda ändringen mot
v1 är `research_max_hold_minutes = 43200`): 23 trades, 26,1 % win rate,
−0,05 R per trade, brutto −0,18 USD, kostnader 0,48 USD, netto −0,66 USD,
1 av 5 fönster positivt. Exits: 14 trailing, 5 ATR-stopp, 3 slut på fönster,
1 maxhålltid; medianhålltid 5,2 dygn, längsta 30 dygn. Förlusttrades som låg
på vinst först: 88,2 % (15 av 17), upp från 72,7 % i v1. Fönster 3 (tjur):
+1,71 % mot +38,6 % buy & hold; fönster 1–2 fortsatt 0 trades; fönster 5
(björn): −1,39 % mot −13,1 %.

**v3, "daily trend + chandelier" (körd 2026-10-20, VPS, kod `0625012`,
alla 24 fönster; resultat nedan):** spec
`trend-following-candidates-v3`, kandidat
`60e369dc-b5e4-50b9-8f5f-a6a64cffec32`. Utformad efter en
extern bedömning av v1/v2-resultaten (lågfrekvent, regimfiltrerad
trendföljning med volatilitetsbaserad exit är den enda klassen med rimlig
chans efter 0,30 % kostnad); behandlas som hypotes, inte som känt resultat.
- Entry: 1d EMA200 varm och 1d close över EMA200. Inget 4h-villkor (det var
  4h-strukturen plus trailen som skakade ut v2). Inget EMA50-filter: EMA50
  finns inte som primitiv än.
- Stopp: 3 × ATR(14) på 1d vid entry (`research_entry_risk`), inget fast mål.
- Trail: `research-exit-policy-v2` med `atr_trail` 3 × ATR(14) på 1d, utan
  `activation_r`, alltså klassisk chandelier-semantik: högsta pris sedan
  entry minus 3 × ATR, uppåtlåst från entrystoppet. Samma motorkod som
  mean_reversion v4/v5 använder; ingen egen implementation (en separat
  `chandelier-atr-trailing-v1` byggdes och togs bort som dubblett innan
  merge). Inga delexits eller breakeven i första körningen.
- Exit-regel: 1d close under EMA200 (`exit_rules`). Maxhålltid 90 dagar
  (`research_max_hold_minutes`).
- **`signal_exit` är exit-regeln** (granskad 2026-10-20, legitim). Regeln är
  `ema_200_distance_pct < 0` på 1d (`exit_rules("daily_close_below_ema200")`
  i `run_trend_following_candidates.py`), alltså senaste stängda dagens close
  under EMA200. `research_rule_spec_v1` utvärderar exit-regler före entry och
  ger då SELL (`strategy_registry.py`, "research rule exit condition
  matched"); replay stänger hela positionen och sätter orsaken
  `signal_exit` för varje stängning som inte har en tvingad orsak
  (`backtest.py`, `reason = forced_reason or "signal_exit"`). För ett
  registrerat genom kommer SELL bara från strategins signal, så i v3 betyder
  `signal_exit` att trendvillkoret upphört. Regeln är deterministisk och
  point-in-time: tidsramar läses bara upp till `now - interval`, så bara
  stängda dagscandles används, och utan varm EMA200 är
  `ema_200_distance_pct` 0 och regeln slår inte till. Etiketten används också
  om en tvingad stängning (stopp, trail, maxhålltid) bara delvis fylls av
  volymgränsen och resten stängs ett senare beslut; det påverkar orsaksräkningen,
  inte P&L, och är inte troligt med 100 USD kapital på BTC/ETH 1d.
- Storlek: 1 % risk per trade genom ATR-stoppet; kassa- och positionstaken
  höjda till 50 % i research-genomet så att riskbudgeten styr.
- Körs på BTC/USD över **alla 24 fönster** (2019-01-01 → 2026-07-01), inte
  bara 10–14. Bedöms på netto efter kostnader, brutto per trade, max drawdown
  och avkastning mot buy & hold över alla fönster.

**v3-resultat** (BTC/USD, 24 fönster, testperioder 2020-01-02 → 2026-06-03,
`saved_windows=24`, `status=rejected` på challenger-kraven): **första
kandidaten med positivt netto efter kostnader.** 87 trades, 30 vinster,
34,5 % win rate, **+0,20 R per trade**, brutto +19,95 USD, kostnader 2,28 USD,
netto **+17,67 USD**, sammansatt +18,6 %, 8 av 24 fönster positiva,
fönster-Sharpe 0,65 (annualiserad), största drawdown i ett fönster 2,6 %.
Exits: 48 ATR-trail, 26 regel-exit (1d under EMA200), 13 slut på fönster,
inget fast mål och ingen maxhålltid nådd. Medianhålltid 11 dygn, längsta 49.

| Regim | Fönster | Positiva | Snitt per fönster |
|---|---|---|---|
| Tjur | 10 | 8 | +2,58 % |
| Björn | 9 | 0 | −0,51 % (fyra fönster utan en enda trade) |
| Range | 5 | 0 | −0,71 % |

**Tolkning:** kanten kommer helt från tjurfönstren, och förlusterna i björn
och range är små eftersom regimfiltret håller strategin ute. Det är
trendföljningens förväntade form: få, stora vinster och många små förluster
(65 % förlusttrades, 93 % av dem låg på vinst först, vilket här är väntat med
ett 3 × ATR-stopp som ska ge trenden utrymme). Absolut avkastning ligger långt
under buy & hold (snitt +0,74 % mot +15,1 % per fönster), men exponeringen är
bara cirka 10 % av kassan per trade (1 % risk / cirka 10 % stoppavstånd).
Skalat till den exponeringen fångade strategin ungefär hälften till två
tredjedelar av rörelsen i de stora tjurfönstren (t.ex. fönster 4: +7,6 % mot
+180 %, fönster 15: +4,1 % mot +61 %), och den stod utanför kraschfönstren
2022 och 2025–2026.

**ETH/USD** (samma kandidat och kod, 24 fönster, 2026-10-20): 63 trades,
29 vinster, **46,0 % win rate, +0,33 R per trade**, brutto +22,39 USD,
kostnader 1,31 USD, netto **+21,08 USD**, sammansatt +23,0 %, 13 av 24
fönster positiva, fönster-Sharpe 1,09, största fönsterdrawdown 2,2 %. Exits:
41 ATR-trail, 12 regel-exit, 10 slut på fönster.

| Regim (ETH) | Fönster | Positiva | Snitt per fönster |
|---|---|---|---|
| Tjur | 11 | **11** | +2,02 % |
| Björn | 11 | 1 | −0,23 % (fyra fönster utan trades) |
| Range | 2 | 1 | +0,69 % |

Kanten håller på en andra symbol med samma form: alla tjurfönster positiva,
små förluster i björn. ETH är starkt korrelerad med BTC, så det är en
bekräftelse av mekanismen, inte ett oberoende bevis.

**Förbehåll:**
- Två korrelerade symboler, 150 trades sammanlagt. Ett positivt resultat,
  inte ett bevis.
- Körningsloggen på VPS:en innehåller två valideringspass. Det är två olika
  kandidater, inte ickedeterminism: först den borttagna egna chandeliern
  (`ec36c1d1`, kod `3fb86ea`), sedan v3 på `research-exit-policy-v2`
  (`60e369dc`), som rapporten bygger på. De gav samma tecken i alla 24
  fönster och samma 8 positiva fönster, med skillnader på några tiondels
  procent (fast 22-dagarsfönster och ATR per bascandle i den borttagna
  versionen). En oavsiktlig korskontroll som bekräftar att de två
  trail-implementationerna var samma mekanism.
- Absolut avkastning beror på risknivån (1 % per trade); att höja den skalar
  både vinst och drawdown och är ett separat beslut.

**Challenger-kraven** (`research_validation`, ETH-körningens sparade
`validation_summary`; valideringen sparar bara den senaste körningen på
kandidaten, och sedan 2026-10-24 aldrig en Test-Robot-körning eller en körning
på en befordrad kandidat, se "Candidate validation is frozen once promoted"):

| Krav | Resultat | Klarar |
|---|---|---|
| `minimum_windows` (≥ 4) | 24 | ja |
| `minimum_trades` (≥ 10) | 63 | ja |
| `positive_mean_return` (> 0) | +0,88 % | ja |
| `drawdown_limit` (≤ 20 %) | 2,22 % | ja |
| `beats_buy_and_hold_mean` (> 0) | −18,30 procentenheter | **nej** |
| `beats_sma_trend_mean` (> 0) | −10,82 procentenheter | **nej** |

Alla kvalitetskrav klaras. De två som fäller kandidaten jämför rå
snittavkastning mot benchmarks som är fullt investerade (buy & hold hela
tiden, SMA-trend med hela kassan när den är lång), medan v3 har cirka 10 %
av kassan i en position. En riskskalad strategi med låg exponering kan inte
klara en rå jämförelse mot full exponering i tjurfönster, oavsett kvalitet.

**Beslut 2026-10-20:** ett riskjusterat alternativ infördes som
`challenger_eligibility_v2` (se "Challenger eligibility" under Research
candidate validation). Med v3:s verkliga fönsteravkastningar ger det
fönster-Sharpe 0,65 (BTC) och 1,09 (ETH), båda över golvet 0,5, och övriga
kvalitetskrav klaras, så v3 kvalificerar via den riskjusterade vägen
(verifierat offline i `tests/test_challenger_eligibility_v2.py`).
**Verifierat på VPS:en 2026-10-20 på `b0a08a5`:** omvalidering med
`MARKET_DATA_SYMBOLS=BTC/USD,ETH/USD` återanvände alla 48 fönster
(`reused_windows=48`, `saved_windows=0`) och gav `status=validated`,
`challenger_eligibility_version=challenger-eligibility-v2`,
`paths={"raw_benchmark": false, "risk_adjusted": true}` och fönster-Sharpe
0,6498 (BTC) och 1,0864 (ETH), exakt som de offline-beräknade värdena. Promotion
Gate avvisar fortfarande på `benchmark_underperformance`, så vägen mot
Champion och PAPER kräver ett separat beslut. Därefter eventuella
förbättringar (EMA50-filter, delexits) mot samma 24 fönster.

**Resultat per symbol verifierat på VPS:en 2026-10-20 på `c4ad343`:** en
omvalidering med bara `MARKET_DATA_SYMBOLS=BTC/USD` (24 fönster omräknade,
`reused_windows=0`, nytt fingerprint `6f3c4546…`) gav `status=validated` och
behöll ETH/USD. `persist --spec v3 --apply` skrev därefter ett experiment per
symbol: ett nytt för BTC/USD (`2e0e6690-…`) och det befintliga för ETH/USD
(`54853c4d-…`). `research_experiments` har nu båda symbolerna; den äldre
BTC/USD-raden från körningen med båda symbolerna ligger kvar eftersom den har
ett annat valideringsfingerprint.

**v4, "SMA200" (ägarbeslut 2026-10-27, inte körd än):** spec
`trend-following-candidates-v4`, lineage `trend-following-1d-sma200`,
Research Hub-profilen `trend-following-sma200` (BTC/USD och ETH/USD,
bara utvecklingsblocken eftersom v3:s holdout redan setts). Exakt v3 med
SMA200 i stället för EMA200 i alla regler: entry `sma_200_warmup_complete`
och `sma_200_distance_pct > 0` på 1d, exit `sma_200_distance_pct < 0`
(`exit_rules("daily_close_below_sma200")`); allt annat (ATR-stopp, chandelier,
90 dagar, storlek) är v3:s, och `provenance.derived_from` pekar på v3. v1–v3
och deras fingeravtryck är oförändrade. SMA200 räknas i Quant
(`_sma_200_series`, enkelt glidande medel över 200 stängda candles, inget
värde före 200), i snapshoten och i researchens snabbväg med samma kod;
EMA200 finns kvar för alla befintliga strategier. Ellen #4 handlar v3 tills
v4 klarat Research Hub, full validering, Challenger och PAPER Shadow och
ägaren godkänt en ny operatörstilldelning.
Första testet (2026-10-28 10:56–10:58Z) är ogiltigt för ETH b1–b4 och BTC b1:
de återanvände förberäknade cachefiler utan `sma_200` och tog inga trades
("Prepared quant cache and the snapshot schema", #523). Dess avvisade poster
står kvar som historik; omkörningen är profilen
`trend-following-sma200-r2` (samma familj, spec v4, utvecklingsblocken,
`rerun_of = trend-following-sma200`), köad på ägarens begäran 2026-10-28 och
körd 14:12–14:14Z utan cacheträffar: alla 8 block avvisade (bäst ETH b1
Sharpe 2,70 och BTC b1 1,03; övriga block −2,64 till 1,16, låg drawdown men
långt under köp och behåll). v4 ersätter alltså inte v3.

#### `TREND_FOLLOWING_NO_EDGE`

**Status:** REJECTED. Registrerad 2026-10-20. Gäller den testade
konfigurationen: 1d EMA200-trend med 4h-struktur som entry, 2 × ATR(14)-stopp
och procentuell trailing (2 % aktivering, 6 % trail), långt bara, BTC/USD,
fönster 10–14, 72 h (v1) respektive 30 dagar (v2) maxhålltid.

**Vad testerna visade:**
- Längre hålltid halverade kostnaderna (1,09 → 0,48 USD) men vände brutto
  från +0,60 till −0,18 USD. Netto blev sämre (−0,49 → −0,66 USD).
- Trailingen minskade inte den återlämnade vinsten; den ökade den till 88 %.
  Orsaken är strukturell: med aktivering 2 % och trail 6 % ligger
  trailingstoppet på 94 % av högsta kursen, så en trade som toppat på +3 %
  stängs på −3,2 %. Trailingen skyddar ingen vinst förrän traden nått +6,4 %,
  och i 2022–2023 års marknad var sådana rörelser utan 6 % rekyl sällsynta.
- Strategin fångade inte trenden den är byggd för: +1,7 % av +38,6 % i
  tjurfönstret, med åtta trades som alla skakades ut av rekyler.
- Regimvillkoret är det enda som höll: 0 trades i kraschfönstren 2022 och
  −1,4 % mot −13 % i björnfönstret 2023.

**Vad som inte testades:** ATR-baserad trailing (chandelier, 3 × ATR från
högsta kursen, utan aktiveringströskel); exit när trendvillkoret upphör
(1d under EMA200 eller 4h-struktur bearish) i stället för en priströsel,
vilket `research_rule_spec_v1` redan kan uttrycka med `exit_rules`; 24
fönster och en tjurperiod (2020–2021). Underlaget är en symbol, fem fönster
och 23 trades: tillräckligt för att avvisa konfigurationen, inte idén.

**Nästa steg:** görs som trendföljning v3 nedan (regelbaserad exit på
trendvillkoret, ATR-trail i stället för procenttrail, 90 dagars hålltid).

**Knowledge Bank:** registreras som `TESTED_NOT_SUPPORTED` med
`projector_name = operator-verdict` på v2:s experiment, kopplad med
`SUPPORTS` från observationerna. **Verifierat på VPS:en 2026-10-20 (release
`af57b86`):** v2 sparades först (experiment
`abcfb214-ed4e-4f8a-9c82-83e6c7edbf7c`, 5 observationer); avvisningen
`5404393d-5454-4b35-9607-335f9bb54bd5` har 5 `SUPPORTS`-relationer. v3 är
inte avvisad och sparades som två experiment med observationer (BTC/USD
`91b3b070-fda9-4dad-abb2-59ab56b6deea`, 6 poster; ETH/USD
`54853c4d-8389-4132-bf45-722c83d73a90`, 7 poster), så den kan gå vidare till
Evidence Policy.

**Relaterade gap:** `MISSING_ATR_STOP_IN_GENOME` (strukturstopp kvar),
`RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR`.

**Syfte:** första kandidaten som använder de research-only exitfälten i
stället för fast procentstopp och mål. De tre korta testerna visade att
brutto låg nära noll och att 72–92 % av förlusttradesen låg på vinst innan de
vände; testet prövar om ATR-stopp och trailing minskar den återlämnade vinsten
och om färre, större trades bär kostnaden på 0,30 % tur och retur.

**Kandidat:** `backend/scripts/run_trend_following_candidates.py` (spec
`trend-following-candidates-v1`, lineage `trend-following-1d`, kandidat A).
Ingen seed-profil beskriver hypotesen; den är operatörens förslag efter de tre
avvisningarna. Risknycklar (positionsstorlek 7 % av kassan, cooldown 90 min)
från `macro-swing`-seeden.
- Entry: 1d `ema_200_warmup_complete`, 1d `ema_200_distance_pct > 0` och
  240m `bullish_structure_240`, en härledd feature
  `or(market_structure_shift_bullish, higher_low)`. Bara long.
- Stopp: `research_entry_risk` med 2,0 × ATR(14) på 1d vid entry, inget fast
  mål (`take_profit_rr: null`).
- Exit: `research_exit_policy` `profit-protection-trailing-v1` med aktivering
  2 % och trail 6 % (bråkdelar 0,02 / 0,06 i genomet), ATR-stoppet eller
  maxhålltiden 72 h (`swing`).
- 240 candles historik (EMA200 på 1d kräver 200 stängda dagar), beslut var
  15:e minut (standard). Minsta regeltidsram är 240m, så stopp och trailing
  kontrolleras på stängda 4h-candles.

**Testupplägg:** BTC/USD, fönster 10–14 (2022-06-02 → 2023-09-27), från en
separat klon. Kända begränsningar: 72 h maxhålltid klipper trendtrades (det
finns inget research-fält för hålltid), trailingen mäts i procent av priset
och inte i ATR, och antalet trades per 90-dagarsfönster blir lågt. 1d- och
240m-candles måste finnas från cirka 2021-10 (240 dagar före första
fönstret); saknas de stannar valideringen med `insufficient_history`.

### Strategitestning – sammanfattning (2026-10-20)

Korta tester av seed-profilerna som `research_rule_spec_v1`-kandidater. Alla
på BTC/USD, walk-forward-fönster 10–14 (2022-06-02 → 2023-09-27), 10 bps
avgift + 5 bps slippage per sida, 72 h maxhålltid.

| Strategi | Version | Trades | Win rate | Genomsnittlig R | Netto | Positiva fönster | Status |
|---|---|---|---|---|---|---|---|
| `breakout-trend` | v3 (5m, SL 2,5 %, RR 1,5) | 261 | 38,3 % | −0,13 | −8,62 USD | 1 av 5 | REJECTED |
| `mean_reversion` | v1 (15m, SL 2,0 %, RR 1,5) | 152 | 38,8 % | −0,16 | −4,06 USD | 0 av 5 | REJECTED (nära noll brutto) |
| `mean_reversion` | v2 (15m, SL 2,0 %, RR 1,2, VWAP-exit) | 306 | 23,9 % | −0,14 | −7,20 USD | 0 av 5 | REJECTED |
| `liquidity_sweep_reversal` | v1 (15m, gaten) och v2 (lättade trösklar) | 0 | – | – | – | – | TESTED_NOT_SUPPORTED (inga trades) |
| `trend_following` | v1 (1d/4h, ATR-stopp, 6 % trail, 72 h) | 52 | 36,5 % | −0,04 | −0,49 USD (brutto +0,60) | 1 av 5 | REJECTED |
| `trend_following` | v2 (samma, 30 dagars hålltid) | 23 | 26,1 % | −0,05 | −0,66 USD (brutto −0,18) | 1 av 5 | REJECTED |
| `trend_following` | v3 (1d > EMA200, 3 × ATR-stopp och trail, exit under EMA200, 90 d; **24 fönster**) | 87 | 34,5 % | **+0,20** | **+17,67 USD** (brutto +19,95) | 8 av 24 | positivt, ej validerat |
| `trend_following` | v3 på **ETH/USD** (samma kandidat, 24 fönster) | 63 | 46,0 % | **+0,33** | **+21,08 USD** (brutto +22,39) | 13 av 24 | positivt, ej validerat |

**Slutsats:** ingen av de korta 15m/5m-strategierna har en edge efter
kostnader. Brutto ligger alla nära noll (−0,88, −0,44 och +0,08 USD); det är
kostnaderna som gör resultatet negativt. VWAP-exit gjorde resultatet sämre.
Trendföljning v3 (daglig trend, ATR-stopp och trail, exit när trenden
upphör) är den första kandidaten med positivt netto, +0,20 R per trade över
24 fönster; kanten kommer från tjurfönstren och regimfiltret håller
förlusterna små.

**Vad testerna lärde oss:**
- Kostnaderna avgör. Med 0,30 % tur och retur måste en strategi fånga
  rörelser som är tydligt större än så. Fler och kortare trades gör det
  sämre, inte bättre.
- Förlust-trades låg ofta på vinst innan de vände (92,5 % i breakout v3, 72 %
  i mean_reversion v1). Det betyder inte att ett tidigare exit räcker: v2
  stängde tidigt och tjänade ändå inget brutto.
- `research_rule_spec_v1` kör exit-regler i replay; breakout-testerna saknade
  dem bara.
- Ett lägre mål höjer break-even (RR 1,2 kräver cirka 52 % vinnande mot
  cirka 46 % för RR 1,5).
- En procentuell trailing med trail större än aktivering skyddar ingen vinst
  förrän traden nått trail-avståndet över entry; den ökade den återlämnade
  vinsten till 88 %. Ett EMA200-regimvillkor på 1d höll däremot strategin ur
  kraschen 2022 utan kostnad.
- Testen bygger på en symbol och fem fönster. De räcker för att avvisa, inte
  för att godkänna.

#### `MEAN_REVERSION_NO_EDGE` (slutsats)

**Status:** TESTED_NOT_SUPPORTED. Registrerad 2026-10-20. Detaljer per
version under `mean_reversion` ovan.

**Vad testades:** `mean_reversion` på 15m (v1–v5) och 1h (v6), BTC/USD,
10 bps avgift + 5 bps slippage per sida.

**Resultat:**
- 15m v1: 152 trades, 38,8 % win rate, −4,06 USD netto. Brutto −0,44 USD
  (nära noll, under break-even cirka 46 %).
- 15m v2–v5: inte bättre. VWAP-exit (v2, −7,20 USD), lägre mål (v3, −0,87 %
  per fönster), ATR-trail från entry (v4, −1,22 % per fönster) och
  scale-out, breakeven och ATR-trail efter +1R (v5, 24 fönster, −0,66 % per
  fönster, negativt i bull, bear och range).
- 1h (v6): 60 trades, 38,3 % win rate mot break-even cirka 44 %, cirka
  −0,51 % per fönster. Bull +0,11 % och range +0,16 % (ett fönster var),
  bear −0,93 % i snitt över tre fönster.

**Varför det inte fungerar:** signalen hittar rörelser som är ungefär lika
stora som kostnaden för en tur och retur (cirka 0,30 %). Två av tre
förlust-trades låg på nettovinst innan de vände, men ingen exit (fast mål,
VWAP, ATR-trail, scale-out, breakeven) gjorde netto positivt. Längre tidsram
(1h) sänkte antalet trades och kostnaderna men inte tillräckligt; förlusten
kommer från bear-fönstren.

**Vad som inte testades:** 4h-tidsram, och entries bara när 4h-biasen inte
är bearish (den enda kvarvarande hypotesen från v6). Inget av testerna visade
att ett regimfilter skulle blockera alla entries.

**Knowledge Bank:** en post med `evidence_state = TESTED_NOT_SUPPORTED`,
`knowledge_type = STRATEGY_FAMILY_VERDICT`, `subject_key =
strategy_family:mean_reversion`, `projector_name = operator-verdict`,
`source_kind = operator_verdict`, `source_id =
mean_reversion:MEAN_REVERSION_NO_EDGE`. Den byggs bara från de sex
kandidaternas lagrade valideringar och vägrar om någon saknas eller inte är
`rejected`. Ingen ny backtest körs. Torrkörning först, sedan `--apply`
(idempotent):

```bash
$PY scripts/register_operator_verdict.py MEAN_REVERSION_NO_EDGE
$PY scripts/register_operator_verdict.py MEAN_REVERSION_NO_EDGE --apply
```

**Verifierat på VPS:en 2026-10-20 på `c4ad343`:** torrkörningen hittade alla
sex kandidaterna med `status=rejected` (1 745 trades, 49 fönster, snitt per
fönster −0,51 % i bästa fallet, v6, och −1,44 % i sämsta, v2). `--apply`
skrev en post (`projection_run_id = 048ef25f-3ee6-4831-85fa-a736997a16bb`,
`item_count = 1`, `reused = false`).

**Nästa steg:** inga fler `mean_reversion`-varianter med samma entry.
Fokus flyttas till trendföljning på 1d.

**Strategifamiljer som återstår:**
- `market_structure_shift` (`macro-swing`): `research_testable` med
  befintliga features. Trendföljningstestet ovan använder
  `market_structure_shift_bullish` på 240m som en del av entryn.
- `event_retracement` (`news-reactive-day`): blockerad
  (`blocked_historical_event_context`) tills det finns historisk event-data.
- `liquidity_sweep_reversal`: testad, inga trades
  (`LIQUIDITY_SWEEP_NO_TRADES`).

**Möjliga nästa steg:**
1. Testa `mean_reversion` v1 med bredare stopp (2,5 %), eller trailing stop
   (`research_exit_policy`) och ATR-stopp (`research_entry_risk`).
2. Kort test av `liquidity_sweep_reversal` eller `market_structure_shift` med
   samma metod.
3. Förbättra primitiverna (ATR-stopp i genomet, EMA200 på 240m, orderbok)
   innan fler strategier testas.

#### `liquidity_sweep_reversal` (conservative-day): kort test

**Status:** avvisat. v1 och v2 gav båda 0 trades på BTC/USD, fönster 10–14
(VPS 2026-10-20). Se `LIQUIDITY_SWEEP_NO_TRADES` nedan.

**v1-resultat** (kandidat A, BTC/USD, fönster 10–14, VPS 2026-10-20): 0
trades, `all_rules_pass_count = 0`. Regelpassage enligt `diagnose`:
`liquidity_sweep_reclaim` 4,5 %, `volume_ratio_20 >= 1` 29,9 %,
`macd_histogram > 0` 47,9 %, `nearest_support_strength >= 70` 35,1 %,
`nearest_support_distance_pct <= 1` 93,1 %. Alla villkor var aldrig uppfyllda
samtidigt.

**v2** (spec `liquidity-sweep-candidates-v2`, standard i skriptet; v1 återskapas
med `--spec v1` och ger fortfarande samma kandidat-id): tre trösklar lättade,
övrigt oförändrat. `volume_ratio_20 >= 0,8` (var 1), `nearest_support_strength
>= 50` (var 70) och `nearest_support_distance_pct <= 2` (var 1).
`liquidity_sweep_reclaim`, `macd_histogram > 0`, EMA200, stopp 2,0 %, RR 1,5
och 72 h maxhålltid är oförändrade. Kandidater: A
`5b9927e7-f28c-59c6-9d79-6cc1eb0c2aea` (15m), B
`4ef21121-dc5b-5a5c-a3c7-4fe049c3ff5b` (60m). v2 ger inte längre samma beslut
som `_conservative_gate`; det är avsiktligt och står i kandidatens provenance
(`threshold_overrides`, `gate_thresholds`).

**Kandidater:** `backend/scripts/run_liquidity_sweep_candidates.py` (spec
`liquidity-sweep-candidates-v1`). Profilens gate (`_conservative_gate`) har två
grenar, 15m eller 60m. Regelspråket kan inte uttrycka antingen–eller mellan
tidsramar (`RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR`), så varje gren blir en
kandidat: A (`liquidity-sweep-15m`, kandidat
`6f7412a6-c333-5f69-baed-11b31ab94085`) och B (`liquidity-sweep-60m`, kandidat
`87dae641-fba7-52f1-8cd0-ba06ced96a24`). Tillsammans ger de exakt samma beslut
som gaten (`tests/test_liquidity_sweep_candidates.py`). Varje kandidat kräver
på sin tidsram: `liquidity_sweep_reclaim` (senaste candlens low under senaste
bekräftade swing low och stängning över den, `price_action.py`),
`volume_ratio_20 >= 1`, `macd_histogram > 0`, `nearest_support_strength >= 70`,
`nearest_support_distance_pct <= 1` och EMA200-uppvärmning klar. Bara long.
`market_structure_shift_bullish` ingår inte; den hör till `macro-swing`.

**Inställningar:** beslut var 15:e minut för båda (B läser senaste stängda
60m-candle), 240 candles, 72 h maxhålltid (`swing`), stopp 2,0 % och
`take_profit_rr` 1,5 (mål +3,0 %), samma som i de tidigare korta testerna.
Seedens stopp 1,5 % och RR 2,4 ersätts. Övrig risk från `conservative-day`-
seeden, bland annat positionsstorlek 5 % av kassan (mot 8 % för
`mean_reversion`), så USD-belopp jämförs inte rakt av; R per trade och win
rate gör det. Inga exit-regler. Profilens stopp under sweep-botten med
ATR-buffert går inte att uttrycka i genomet (`MISSING_ATR_STOP_IN_GENOME`).
10 + 5 bps per sida ger break-even vid cirka 46 % vinnande trades.

**Testupplägg:** BTC/USD, walk-forward-fönster 10–14 (2022-06-02 →
2023-09-27), samma som de tidigare testerna. A körs först; B bara om A ger
för få trades för att bedöma. Skriptet återanvänder breakout-skriptets
kommandon oförändrade och körs från en separat klon, aldrig från
`/opt/tradingcenter/app`.

### Differentiated seed-agent research profiles v1

The five seed lineages now also have frozen research-only strategy hypotheses.
These profiles do not change seed genomes, normalized Quant scoring, Risk Guard
or PAPER/LIVE execution authority until historical validation justifies a
separate activation decision.

- `momentum-day`: breakout/trend. Bollinger breakout or confirmed
  breakout/retest, relative volume, RSI, MACD, EMA200, momentum, ATR and
  order-book context. Stop research tests 1.5/2.0/2.5 x ATR and stops below a
  confirmed breakout/retest structure.
- `balanced-day`: mean reversion. Bullish RSI divergence near verified
  support, VWAP/fair-value context, MACD, EMA200 and ATR. Stop research places
  invalidation below support with optional ATR buffers.
- `news-reactive-day`: event impulse -> retracement/retest. ATR expansion,
  relative volume, VWAP, MACD, EMA200 and bullish fair-value-gap context.
  Stop research tests 2.0/2.5/3.0 x ATR. Full historical entry research remains
  fail-closed until point-in-time event context is available.
- `conservative-day`: liquidity-sweep reversal. Confirmed sweep below a prior
  swing/support reference followed by reclaim, relative volume, MACD, EMA200
  and support context. Stop research is below the actual sweep low with
  optional ATR buffer.
- `macro-swing`: higher-timeframe market-structure shift. A lower-high break
  followed by a confirmed higher low, with MACD, EMA200, ATR and
  support/resistance context. Stop research is tied to the higher low belonging
  to that validated structure-shift sequence.

Full profile research uses at least 200 closed candles for EMA200 readiness and
a 240-candle research history window. Runtime Quant history remains unchanged.
Walk-forward reaches that window through the genome field
`research_history_candles` (see "Walk-forward evaluation contract").

### Directional support/resistance swing research v1.1

The next research hypothesis deliberately moves away from high-frequency
breakout/scalp behavior and tests fewer, longer-lived entries around verified
support/resistance. It is research-only and does not replace current PAPER
authority.

Common policy:

- directions: LONG and synthetic SHORT;
- entry location: strong support for LONG, strong resistance for SHORT;
- confirmation: deterministic momentum/structure evidence appropriate to the
  lineage;
- no minimum holding time: a trade may close minutes after entry when a rapid
  favorable move occurs;
- hard maximum holding time: 8 days;
- structural invalidation remains active immediately and can close before day 8;
- profit protection arms after a 2% favorable move, tightens after 3%, and a
  5% favorable move is captured;
- from day 6 the research simulator exits if price revisits a cost-adjusted
  break-even level;
- from day 7 it may accept a very small loss (up to 0.25% of trade notional)
  rather than carry a stale position to the hard deadline;
- one directional position is open at a time;
- setup score is descriptive entry-quality evidence only and does not size
  positions;
- position size is cost-aware and stop-risk-based: the frozen research budget
  is 0.5% of current account capital at the structural stop, including modeled
  entry/exit fees and slippage, with an absolute 25% allocation cap and no
  leverage;
- an entry needs enough economic room to the next relevant opposing level:
  required gross room is at least 3.0% and never less than modeled round-trip
  friction plus a 2.0% desired net-profit margin;
- after a structural-stop or structure-reversal exit, the same directional
  support/resistance zone is locked against immediate re-entry. The lock is
  released only by a materially different zone, a genuinely new sweep/MSS
  event, or after price first departs the zone and later retests it.

Lineage differences remain explicit:

- `momentum-day`: buys pullbacks to 1h/4h support in an aligned trend and
  shorts rallies into 1h/4h resistance in an aligned downtrend;
- `balanced-day`: mean-reversion around 15m/1h support/resistance with
  RSI/VWAP context;
- `conservative-day`: requires a directional liquidity sweep/reclaim or
  sweep/rejection around stronger 1h/4h levels;
- `macro-swing`: requires a higher-timeframe structure shift around 4h/1d
  support/resistance;
- `news-reactive-day`: remains fail-closed for full historical entry research
  until point-in-time event context exists.

The v1.1 changes were frozen after the first BTC/USD April 2026 v1 probe
showed that setup score did not rank stop-loss quality reliably and that trading
friction plus repeated same-zone entries dominated the result. The original v1
probe remains a historical baseline; v1.1 is evaluated against the same period
before any broader validation.

Directional swing research persistence reuses the canonical Research Results
store rather than creating a parallel schema:

- every symbol/month run is an idempotent `strategy_experiment` row in
  `public.research_experiments`;
- the immutable experiment fingerprint includes policy/profile, symbol,
  entry-window boundaries, 8-day exit tail, starting capital, modeled
  fee/slippage and execution protocol;
- the directional result is upserted as window 1 in
  `public.research_experiment_windows`, including the full trade audit,
  sizing, economic-room diagnostics, zone-lock events, rejection counts and
  friction totals in the JSON `result`;
- rerunning the identical experiment reuses the same experiment identity and
  window instead of creating duplicate evidence;
- PostgreSQL persistence is fail-closed for the runner: a research run is not
  reported as successfully persisted if its database write fails;
- JSON output remains an export/debug artifact, while PostgreSQL is the durable
  research record;
- legacy directional JSON artifacts can be backfilled idempotently with
  `scripts/import_directional_swing_research_json.py`.

Economic-room threshold research is executed as a bounded persisted sweep
rather than by editing the frozen v1.1 policy between manual reruns:

- `scripts/run_directional_swing_economic_room_sweep.py` prepares the
  point-in-time historical feature set once per symbol/month and reuses that
  immutable prepared dataset across all threshold variants;
- the default effective room targets are 2.00, 2.25, 2.50, 2.75 and 3.00%;
- each target derives only the minimum net-profit margin needed to keep
  modeled fee/slippage from silently overriding the requested effective room
  threshold;
- the 3.00% target keeps the exact frozen v1.1 profile, so its experiment
  fingerprint reuses the existing v1.1 baseline instead of manufacturing a
  duplicate baseline;
- every lower target is persisted as its own idempotent research experiment,
  with the same risk sizing, structural stop, zone-lock, exit policy and
  historical inputs;
- sweep ranking is descriptive research output only and grants no automatic
  promotion, PAPER, Risk Guard or LIVE authority.

SHORT in this research runner is synthetic price-direction research only.
Fees and slippage are modeled symmetrically, but borrow, funding, liquidation,
margin and exchange-specific derivatives rules are intentionally excluded.
Therefore a positive synthetic SHORT result is evidence about directional edge,
not executable Kraken Spot authority. Real SHORT/COVER execution requires a
separate explicit capability and Risk Guard decision. The OKX X-Perps
futures backtest (P8c1, `app/services/futures_backtest.py`) is a separate
engine that does model funding, isolated margin and liquidation; it does not
change this runner (`docs/okx-futures-long-short.md`).

Agents consume the same shared Intelligence run but can reach different decisions because deterministic Python applies each genome's own component/timeframe weights and thresholds. OpenAI synthesis is explicitly excluded from this calculation. Claude is not converted into trade direction: `block_entry=true` deterministically changes a candidate Python BUY to HOLD and remains a second hard check in Risk Guard. `risk_level=high` reduces approved BUY notional by the configured multiplier (default 0.50); exits are never blocked by the critic.

## Market Intelligence snapshot contract

External news/event and macro collection can be separated from Intelligence request execution through an immutable read-model boundary:

~~~text
external event / macro APIs
        |
        v
Market Intelligence snapshot worker
        |
        v
public.market_intelligence_snapshots
        |
        v
Shared Intelligence
~~~

`MARKET_INTEL_SNAPSHOT_ENABLED=false` is the default. When enabled, the worker persists source identifiers, source timestamps, `observed_at`, `available_at`, source manifest and a deterministic snapshot fingerprint. The snapshot has no execution, PAPER mutation, Risk Guard, promotion or LIVE authority.

When snapshot mode is enabled, Shared Intelligence reads the latest fresh persisted snapshot. It does not silently fall back to request-time Market Event/FRED collection if the snapshot is missing. News/event input becomes neutral and Macro fails soft to a persisted neutral/disabled output. This keeps the external-data boundary auditable and prevents an invisible second ingestion path.

### Snapshot chain hardening (Macro reachability)

- `snapshot_fingerprint` binds `observed_at`/`available_at`, so it changes on every worker poll. `market-intel-content-v1` remains the timestamp-free grounding fingerprint for News + point-in-time FRED evidence. Actual Claude Macro cache reuse uses `macro-cache-input-v2`, which additionally hashes the Quant interpretation and the stable News fields actually supplied to the Macro prompt. This prevents a content-identical Market Intelligence snapshot from reusing a stale Macro answer after Quant changes while still avoiding cache misses caused only by per-cycle transport/status metadata. Cached disabled/neutral fallbacks are never reused. The persisted Macro output records the exact snapshot id/fingerprint, `market_intel_snapshot_content_fingerprint`, `macro_analysis_input_fingerprint` and Macro prompt version.
- A News output written because the required snapshot was missing is reported as `temporarily_unavailable` (`market_intel_snapshot_missing`), not as `available_neutral`.
- The snapshot worker logs the source of each effective setting (`process_env`, `working_directory_dotenv`, `code_default`). If its effective environment has `MARKET_INTEL_SNAPSHOT_ENABLED=false` it exits with `78`; the unit sets `RestartPreventExitStatus=78`, so a misconfigured unit is visibly `failed` instead of silently `active` while persisting nothing.
- `backend/scripts/verify_market_intel_macro_chain.py` is a read-only VPS check of the whole chain: unit state, `/proc/<pid>/environ` vs `/etc/tradingcenter/.env`, processes started before the last env change (settings are cached per process), systemd drop-ins, `backend/.env` fallback, snapshot freshness/cadence, run→snapshot FK link, News/Macro grounding, Macro disabled/budget fallbacks and component reachability. `--wait-for-new-run-minutes` verifies the next new Intelligence run without triggering one.

## Required-component gate and score normalization

Three stages are separate: (1) `required-component-gate-v2` capability gate from `seed_genome_capability.py`, (2) score normalization (`legacy-retained-v1` or `active-contributors-v2`), (3) strategy threshold, followed by the critic and higher-timeframe entry filters. The gate is BUY-only and never blocks exits. Under `active-contributors-v2` it is always enforced and fails closed when no contract resolves, so rescaling over available contributors can never let a lineage buy without a component it requires. Since `required-component-gate-v2` it is also enforced under `legacy-retained-v1` whenever a contract resolves (every seed lineage, or an explicit `required_components` genome contract): a missing required component returns HOLD with `reason=required_component_unavailable` instead of silently diluting the score. A legacy genome without a resolvable contract stays observational unless it sets `required_component_gate_policy: required-component-gate-v1`. Seed genomes remain `legacy-retained-v1`; in PAPER and PAPER Shadow they are scored with the runtime policy `paper-nonzero-contributors-v3` described below.

Both policies share one pure scorer, `score_agent` in `agent_strategy.py`, recorded as `score_formula_version=score-agent-availability-v2` in each weighted decision snapshot. An unavailable component never adds a numerator term, whatever value it carries; a missing availability entry counts as unavailable, and an available component without a value is an error. `legacy-retained-v1` keeps the weights of *temporarily* unavailable components (News/Macro outage, a failed legacy AI chief) in the denominator, so missing evidence dilutes rather than inflates the score. The structurally absent Python-Chief reserve is excluded in Python-chief mode only; with the legacy AI-chief engine the chief weight stays, so a failed chief cannot raise the score. Persisted decisions keep their stored score, denominator and formula version and are never recomputed; only new evaluations use this denominator. Live-aligned replay (`replay-decision-semantics-v2`, below) uses the same live denominator; experiments frozen under `replay-decision-semantics-v1` keep the pre-fix chief reserve.

The reachability audit (`component-availability-genome-reachability-audit-v1.5`, aligned with `score-agent-availability-v2` and `required-component-gate-v2`) classifies each lineage/symbol as `technically_broken`, `component_blocked`, `mathematically_unreachable`, `reachable_but_currently_below_threshold`, `legitimately_hold` or `ready`, with the exact blocking gate, score denominator components, critic veto and higher-timeframe filter state.

### PAPER runtime normalization `paper-nonzero-contributors-v3` (2026-10-20)

**Ändring:** I PAPER och PAPER Shadow räknas en komponent som är otillgänglig *eller* neutral (värde exakt 0, t.ex. Macro `neutral` eller News utan händelser) bort ur nämnaren för `weighted_signal_v1`-seed-agenter. Exempel balanced-day (Q/N/M = 1,0/0,9/0,7, tröskel 0,34) med Quant 0,6, News 0, Macro neutral: legacy 0,6 / 2,6 = 0,23 → HOLD; v3 0,6 / 1,0 = 0,60 → BUY. En komponent med ett värde ≠ 0 (även negativt) stannar i nämnaren, så motsägande evidens späder fortfarande ut poängen.

**Varför:** Med legacy-nämnaren kunde balanced-day bara nå tröskeln när Macro och News samtidigt var positiva, så agenten berodde på andra komponenters data i stället för sin egen signal.

**Påverkar inte:** historiska backtester/replay, v3 (`research_rule_spec_v1`), forskningen, Risk Guard, PAPER total risk, required-component-gaten.

Detaljer:

- Policyn väljs av `PAPER_SCORE_NORMALIZATION_POLICY` (standard `paper-nonzero-contributors-v3`, tillåtet även `legacy-retained-v1` som rollback). Colonyn (`colony.py`) och PAPER Shadow-workern skickar värdet som `runtime_score_normalization` till `evaluate_agent_signal`. Replay och walk-forward skickar det inte och får exakt samma poäng som före ändringen.
- Ett genom kan inte välja v3 självt: `score_normalization_policy: paper-nonzero-contributors-v3` i ett genom ignoreras (blir `legacy-retained-v1`), så v3 kan aldrig nå en backtest via genomet. Ett genom med en uttrycklig policy behåller den även i PAPER (`reason=genome_explicit_policy`).
- v3 tillämpas bara när genomets required-component-kontrakt löses (alla seed-linjer). Gaten är alltid enforced under v3: balanced-day utan *tillgänglig* Macro (avstängd, saknad snapshot) blockeras fortfarande med `required_component_unavailable`. Neutral Macro är tillgänglig och passerar gaten. Genom utan kontrakt behåller legacy (`reason=required_component_contract_unresolved`).
- Varje beslut loggar `score_normalization_policy`, `runtime_score_normalization` (`requested`/`applied`/`reason`), `score_denominator` och `score_denominator_components` i `agent_decisions.strategy_snapshot`.
- Reachability-auditen (UI-lamporna, dashboardens monitoring och Strategy Advisors reachability-del, som alla anropar `build_component_reachability_audit`) använder samma regel och `PAPER_SCORE_NORMALIZATION_POLICY`, så lamporna visar samma nämnare som PAPER. Strukturellt max blir då samma som `active-contributors-v2`.
- Tester: `backend/tests/test_paper_score_normalization.py` (balanced-day når tröskeln med neutral Macro och News 0, replay oförändrad, genomet kan inte välja v3, gaten blockerar vid otillgänglig Macro, Shadow lika som PAPER, agenten oberoende av andra agenters förluster med koloni-spärrarna på 0).
- Driftsättning kräver ny release för colony, paper-shadow och API (monitoring). **Verifierad på VPS 2026-10-20, release `7e30217`:** colony, paper-shadow och API flyttade, inga fel i journalen. Från cykeln 19:23:40 CEST har balanced-day och macro-swing `score_normalization_policy=paper-nonzero-contributors-v3`, `reason=applied`, nämnare 1,0 (balanced-day, tidigare 2,6) och 0,6 (macro-swing, tidigare 1,9). balanced-day gav BUY på ETH/USD i första v3-cykeln; föregående legacy-cykler gav HOLD.

## PAPER agent diagnostics v1

`backend/scripts/report_paper_agent_diagnostics.py` (module `paper_agent_diagnostics.py`) is read-only over existing evidence (`trade_learning_outcomes`, per-minute `agent_decisions`, `risk_evaluations`, `intelligence_outputs`, `quant_snapshots`, 1m `market_candles`). It runs no walk-forward and calls no AI provider. Sections:

- `attribution` — every closed PAPER episode with entry context, risk/notional, execution friction, MFE/MAE and failure modes (no opportunity, whipsaw/giveback, friction-flipped winner, score-reversal loss, late/extended entry, regime mismatch, sizing cap, scale-in), aggregated per lineage and exit reason with explicit evidence-strength labels.
- `normalization` — legacy (the pre-`score-agent-availability-v2` formula that produced the persisted decisions) vs v2, plus a diagnostic configured-components variant that only removes the Python-Chief neutral reserve and equals today's runtime legacy denominator, on identical persisted inputs: distributions, crossings before/after the required gate and entry filters, false newly-reachable cases, chief-reserve and unavailable-component effects.
- `momentum-ablation` — momentum-day timeframe variants (1m, 1m+5m, 1m+15m, current, ex-order-book, higher-timeframe tilt, in-sample IC weighted) replayed from persisted timeframe scores. The persisted per-timeframe Quant score contains the same live order-book imbalance on every timeframe (1/5 of each score, including the 4h/1d bias used by higher-timeframe filters); the ex-order-book variant removes it exactly as `(5*score - imbalance)/4`.
- `exit-counterfactuals` — the same actual entries under A runtime (SL/TP/max hold/score exit), B SL/TP/max hold, C `profit-protection-trailing-v1`, D score exit isolated; policy A is checked against actual exits before B–D are interpreted.
- `economic-gate` — `economic-entry-gate-v1` candidate (`economic_entry_gate.py`): BUY requires available upside (nearest valid resistance over 5/15/60m, rebased to decision price; explicit ATR fallback or fail-closed) ≥ round-trip PAPER friction (reusing `round_trip_friction_pct`) + safety margin; optional calibrated `expected_slippage_bps`. Applied to actual entries and to the momentum replay at several margins.

All output is counterfactual diagnostics with zero PAPER, Risk Guard, promotion or LIVE authority. Any resulting genome/threshold change must go through Replay → purged walk-forward → regime analysis → regime safety gate → consistency → PAPER shadow → Champion.

## Controlled PAPER experiments

Controlled PAPER experiments remain inside the existing Colony and never become a second execution engine.

- experiment definitions are immutable and fingerprinted;
- Control/Treatment assignment is deterministic per stable agent UUID + frozen assignment salt;
- assignment and decision exposure are append-only;
- database foreign keys bind exposure to the exact experiment, agent and variant;
- runtime sizing v1 is separately operator-gated by `PAPER_EXPERIMENT_RUNTIME_ENABLED=false` by default and supports only bounded `entry_cash_pct` in the inclusive `0.05..0.10` range;
- every started experiment must define the same explicit runtime parameter keys for every variant, and at least two variants must have genuinely different normalized values;
- the selected variant is applied only to an ephemeral Risk Guard genome view; the stored agent genome, deterministic signal, Strategy Version and Champion identity are unchanged;
- Champion agents are excluded from enrollment, and an evolution agent that later becomes Champion stops receiving experiment effects;
- overlapping active experiments that try to control the same runtime parameter fail closed for that parameter instead of silently stacking;
- only assignments whose runtime effect was actually applied receive decision-exposure rows;
- outcomes are derived from existing `trade_learning_outcomes`, including net/economic PnL, MFE/MAE, fees, slippage and AI cost;
- experiment state grants no direct execution, Risk Guard bypass, promotion, Champion or LIVE authority.

The Colony still writes the normal deterministic `agent_decisions` row and passes the resulting intent through the unchanged Risk Guard and execution path. Runtime sizing provenance, base/effective genome fingerprints and the applied assignment IDs are persisted in the decision/risk audit snapshots so Control and Treatment are causally distinguishable without mutating strategy identity.

## Runtime Experience Recall v1

Runtime Experience Recall is a per-agent, per-symbol observational context layer inside Colony:

~~~text
existing trade_learning_outcomes
        |
        v
same lineage + same symbol
closed_at < decision_as_of
        |
        v
deterministic recall ranking
strategy version -> genome -> regime -> adverse outcome -> recency
        |
        v
persist exact outcome IDs in decision strategy_snapshot
        |
        v
Decision Provenance
~~~

The current regime is produced by the existing point-in-time Market Regime classifier and the genome identity uses the existing canonical fingerprint. Recall has no vector store, embedding service, new outcome table or second learning engine. v1 never changes the deterministic signal, confidence, Risk Guard result, sizing or execution. Repository-read failure is persisted as unavailable observational context rather than becoming a hidden trade veto.

### Knowledge Bank strategy recommendations v1 (2026-10-20)

**Ändring:** I början av varje colony-cykel läses Knowledge Bank en gång, och varje `weighted_signal_v1`-agents beslut får blocket `knowledge_recommendations` i `agent_decisions.strategy_snapshot`, t.ex. `consider ATR-trailing from trend-following-1d (win_rate 46%, BTC/USD)`.

**Varför:** Agenterna ska kunna se vilka validerade strategier (t.ex. v3) som har exits de själva saknar, utan att det blir ett tyst beroende.

**Påverkar inte:** beslut, storlek, confidence, genom, Risk Guard, PAPER-exekvering, v3, forskningen, `research_rule_spec_v1`-agenter.

Detaljer (`backend/app/services/knowledge_strategy_recommendations.py`, version `knowledge-strategy-recommendations-v1`):

- Källa: `knowledge_items` med `knowledge_type=STRATEGY_HISTORICAL_VALIDATION`, `source_kind=research_experiment`, `evidence_state=OBSERVED`, `claim.scope_kind=aggregate`, joinat mot `research_experiments` för genomet i `config_snapshot.genome` (de 200 senaste raderna). Bara Postgres-backend; annars `status=unavailable`, `reason=postgres_backend_required`.
- Urval: senaste raden per (lineage, symbol); inte agentens egen lineage; strategin har en `research_exit_policy` som agenten saknar (ATR-trailing, procent-trailing, breakeven, partial exit); minst 30 trades; positiv sammansatt avkastning (`compound_strategy_return_pct > 0`). Win rate visas men krävs inte (trendföljning vinner under hälften av affärerna).
- Observationellt: blocket läggs till *efter* beslutet och bär `authority.decision_effect=none_observational_v1` och alla mutationsflaggor `false`. Ingen rekommendation tillämpas automatiskt; att använda en kräver ett separat genombeslut.
- Fel vid läsning loggas (`[colony] knowledge recommendations unavailable …`) och sparas som `status=unavailable`, `reason=read_failed:<typ>`; cykeln fortsätter.
- Läs i efterhand: `select strategy_snapshot->'knowledge_recommendations' from agent_decisions where agent_id = … order by created_at desc limit 1;`
- **Verifierad på VPS 2026-10-20, release `7e30217`:** första cykeln (19:23:40 CEST) gav `status=available` med 2 rekommendationer för både balanced-day och macro-swing på BTC/USD och ETH/USD.
- Tester: `backend/tests/test_knowledge_strategy_recommendations.py` (urval, uteslutningar, fail-safe, DB-läsning mot projicerad historisk validering) och `backend/tests/test_colony_runtime_decision_cycle.py` (en läsning per cykel, beslutet oförändrat).

## Feature Effectiveness v1

Feature Effectiveness is part of Learning Analyzer v1.3 and reuses the existing Feature Registry and `learning_analysis_findings.result_json`. For each existing continuous numeric feature it reports descriptive rank IC against realized net return, partition IC mean/std and ICIR when estimable, partition/regime/cross-symbol sign consistency, sample coverage and a median-split positive-return rate.

The layer does not convert findings from `unscored` to actionable signals, does not perform automatic feature selection and does not create candidates, experiments, Strategy Versions or promotion decisions. Decay half-life remains `not_estimated_v1` until a fixed-forward-horizon factor dataset exists; inventing decay from trade-level holding-period outcomes would be false precision.

### Automatic PAPER Learning Analysis v1

`tradingcenter-learning.service` may run the existing Learning Analyzer over closed PAPER outcomes when `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED=true`. Targets are isolated by lineage + symbol. The full deterministic observation set is fingerprinted, and `learning_analysis_runs.dataset_fingerprint` is unique for the analyzer/policy/feature-registry + lineage + symbol identity. An unchanged dataset is therefore a no-op across normal polling, process restarts and overlapping invocations.

With `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED=false` (default) this runtime path persists descriptive Learning Analyzer runs and their ordinary feature findings only. It deliberately bypasses `create_post_trade_candidate_from_analysis` and has no candidate creation, historical-validation, Strategy Version, Challenger, Risk Guard, PAPER mutation, promotion or LIVE authority. The manual `scripts/run_learning_analyzer.py --source paper` entrypoint retains its explicit post-trade candidate behavior for operator-driven research. With the flag enabled, each *newly created* analysis run is handed once to Autonomous Strategy Evolution v1 (below); the analysis itself stays descriptive.

## Autonomous Strategy Evolution v1

Autonomous Strategy Evolution connects existing components into one research-only loop. It adds no second learning engine, candidate store, experiment engine, Challenger registry or Shadow engine.

~~~text
tradingcenter-learning.service
  trade_learning_outcomes
    -> Automatic PAPER Learning Analysis (unique dataset fingerprint)
    -> PAPER Knowledge projection -> C4 -> F4 ---------------> rule_knowledge run
    -> autonomous_strategy_evolution (evidence floors) -----> post_trade candidate
                                                              + parameter_genome run
tradingcenter-research-runner.service (priority order)
  1. candidate-validation
  2. closed_learning_evolution_runs (rule_knowledge; parameter_genome when enabled)
       rule:      D4 -> E1 -> E2 -> E3 (RESEARCH mode) -> E4 -> Knowledge
       parameter: P1 plan -> P2 discovery -> P3 selection -> P4 holdout
                  -> P5 comparison -> P6 adapter + Evidence Policy v1
                  -> candidate validated/rejected
  3. autonomous challenger bridge (when enabled and idle)
       readiness: historical_success -> replay_runtime_faithful
                  -> purged_walk_forward -> regime_analysis -> regime_safety
                  -> consistency -> evidence_policy (exact child identity)
       READY -> PostgresStrategyProposalService.create_from_autonomous_evolution
             -> strategy_versions + challengers(source_kind=autonomous_evolution)
             -> challenger_events created / validation_passed / marked_eligible
tradingcenter-paper-shadow.service (unchanged)
  marked_eligible -> paper_shadow_runs -> Promotion Gate v2 -> champion_history
  -> PENDING activation -> ACTIVE only with operator approval
~~~

Flags, all default `false` and independent of existing PAPER/Shadow/Promotion/activation flags: `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED` (requires `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED`), `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED` and `RESEARCH_AUTO_CHALLENGER_ENABLED` (both require `RESEARCH_ISOLATED_RUNNER_ENABLED`).

**Parameter track.** `autonomous-parameter-evidence-v1` requires a PAPER analysis with ≥30 outcomes (≥10 wins, ≥10 losses) and a finding with ≥80 % coverage, |effect| ≥ 0.30, ≥0.60 partition direction consistency, a rank IC whose sign agrees with the win/loss direction and ≥2 IC partitions with ≥0.60 sign consistency. These are provisional floors for *starting* research, never for promotion. Every PAPER observation's persisted entry genome must equal the frozen seed parent on all parent keys. Mapping: `entry_strategy_score → entry_threshold`, `entry_confidence → min_confidence`, `quant_component → weights.quant`, `timeframe_score_{1,5,15,60}m → timeframe_weights.{key}` (existing keys only). News/Macro/Chief weights fail closed because FAITHFUL replay keeps those components neutral. The Strategy Parameter Registry adds an explicit autonomous allow-list (`autonomous-parameter-registry-v1`) whose bounds are the canonical hard bounds, wildcard families resolve only for real runtime keys, sweeps are capped at four children, and `risk_per_trade_pct`, `entry_cash_pct`, `max_position_pct`, `max_drawdown_pct` are hard-forbidden. One candidate per analysis run and one queued run per hypothesis identity (lineage + parent genome fingerprint + parameter + direction + policy versions) are enforced by unique indexes.

The runner freezes the seed parent, rejects parent drift, builds children that each change exactly one existing key, and splits `RESEARCH_VALIDATION_START_DATE..END_DATE` into non-overlapping discovery and holdout halves (each must fit `train_days + test_days * RESEARCH_CHALLENGER_MIN_WINDOWS`). Discovery runs the parent and every child per symbol (symbols sequential, walk-forward workers capped at 3); a child is selectable only if it clears the existing challenger eligibility gate and beats the parent's paired window returns on every symbol; the conservative winner is the best worst-symbol delta, then the smallest move. Holdout re-runs only parent and winner. Paired window identity reuses `historical_parent_child_comparison.paired_window_deltas`, the same function E4 uses. Experiments persist through the shared `execute_persisted_experiment_plan` with `experiment_type='autonomous_parameter_evolution'`, `candidate_id=null` and a fingerprint of genome + protocol + costs + mode + selection trial count only, so identical parent baselines and children are reused instead of re-running history. An orphaned in-progress experiment after a restart blocks the run for explicit recovery without rejecting the hypothesis. On SUCCESS the selected child's discovery and holdout experiments go through the existing Historical Validation Adapter and Evidence Policy v1 (primary = holdout of the first symbol, same-symbol non-overlapping replication = discovery half, cross-symbol confirmation = other symbols).

**Score normalization.** `legacy-retained-v1 → active-contributors-v2` is a versioned categorical child. FAITHFUL replay now honours v2 (denominator = Quant weight, the only historically available contributor) and enforces `required-component-gate-v1` as a BUY-only veto; legacy replay is unchanged. The trigger requires persisted runtime snapshots showing a legacy denominator retaining unavailable component weight and a required-component contract that replay can satisfy, so only `momentum-day` qualifies; Macro/News-required lineages fail closed before compute.

**Bridge.** The readiness gate is pure and re-evaluated inside the proposal transaction against the latest Evidence Policy row for the exact child `(lineage, strategy_version)`. Only READY creates rows: the child Strategy Version (`auto-<lineage>-<genome fp16>`, exact genome as `config_snapshot`), a frozen authority-free parent baseline Strategy Version when none exists, the Challenger with full provenance (evolution run, hypothesis, knowledge IDs, experiments, protocols, mutation, parent/child fingerprints, comparison and evidence fingerprints, readiness gates), `challenger_research_experiments` links and the three canonical events. `NOT_ENOUGH_EVIDENCE` or missing evaluations mean WAITING; FAILED/INCONCLUSIVE, research-only gates, regime degradation, missing purge/embargo or non-positive median window return mean BLOCKED. Rule-track children are BLOCKED at `replay_runtime_faithful` because PAPER runtime/Shadow cannot evaluate a `research_entry_gate_spec`. Promotion Gate only becomes stricter: provenance carries `evidence_policy_identity.exact_match_required=true`, so the gate reads Evidence Policy only for the child's exact Strategy Version, never the parent lineage.

## Agent #1 Autonomous Trader v1

Status: active in production since 2026-10-22 (release `dd6b6f1`, main flag only; learning and validation flags off; her 2026-10-20 operator pause lifted for her alone). Contract: `docs/agent1-autonomous-trader.md`.

One PAPER agent, identified by `agents.id` and `agent_number` (`AGENT1_AUTONOMOUS_TRADER_AGENT_ID`, `AGENT1_AUTONOMOUS_TRADER_AGENT_NUMBER=1`), never by lineage, decides with her own registered strategy `autonomous_trader_v1` (`backend/app/services/autonomous_trader.py`): indicator- and timeframe-weighted scores from stored closed-candle Quant fields, her own primary/confirmation and higher-timeframe filters, no News, Macro, Chief, Critic, required-component gate or shared AI budget pause. Her active genome lives in `autonomous_trader_genome_versions`/`_events` (migration 105, append-only; G0 bootstrapped by the colony from her seed genome); `agents.genome` is never written, so turning the flag off restores her previous behaviour. Risk Guard applies the fixed `agent1-autonomous-risk-policy-v1` (`autonomous_trader_risk_policy.py`) outside her genome; a genome above it is rejected. A deterministic risk adaptation scales her size from her own outcomes (down after losses, up only with evidence, capped by the policy).

Learning (`autonomous_trader_learning.py`, `tradingcenter-learning.service`, `AGENT1_AUTONOMOUS_LEARNING_ENABLED`) writes reference-only memory (`autonomous_trader_memory`) and queues at most one hypothesis per 24 h as single-parameter children. Validation (`autonomous_trader_validation.py`, `tradingcenter-research-runner.service`, `AGENT1_AUTONOMOUS_VALIDATION_ENABLED`, after candidate validation and closed-learning evolution) reuses the parameter-genome discovery/holdout/comparison and Evidence Policy against her active genome, research lineage `agent1-autonomous-trader`. Activation and rollback are operator commands (`backend/scripts/autonomous_trader_generation.py`); there is no automatic activation because no per-agent PAPER Shadow exists. While the flag is on, the global Champion upgrade refuses her as target. Agents #2–#5, their genomes, AI controls, risk budgets and the Champion flow are unchanged.

## Champion Health v1

Champion Health is a thin observational evaluator over the exact current Champion and its post-promotion `trade_learning_outcomes`. It reports `HEALTHY`, `WATCH`, `DEGRADED` or `INSUFFICIENT_EVIDENCE` from recent net return, excess return, economic PnL after entry AI cost, positive-return rate, prior-vs-recent deterioration and consecutive losses. It is evaluated by the existing PAPER Shadow worker and exposed read-only at `GET /v1/champion-health/current`. The base Champion Health evaluator remains observational and has no execution authority.

A separate default-off `champion-health-halt-v1` consumer may set the exact ACTIVE promoted Champion agent's existing `execution_halted` flag when `PAPER_CHAMPION_HEALTH_HALT_ENABLED=true`. It requires at least 20 reliable post-activation outcomes and at least four of five severe signals, with both negative recent net return and negative economic PnL mandatory. Missing metrics, small samples, non-ACTIVE/non-promoted identity, Strategy Version mismatch and overlapping authority state fail closed. The halt reason embeds the immutable health-evidence fingerprint. This policy cannot roll back or activate anything by itself; `PAPER_AUTOMATIC_ROLLBACK_ENABLED=true` is a required parent gate.

## Agent Strategy Advisor v2

`agent-strategy-advisor-v2` is a read-only operator view that answers, per PAPER agent, why it does not trade, why it is not profitable, what in the flow keeps it from working, and what should be tested next. It is exposed at `GET /v1/advisor/report?decision_hours=24&outcome_days=30` and rendered as the "Strategy advisor" dashboard section. Everything in the report is descriptive: it never mutates genomes, thresholds, Risk Guard, PAPER execution, Champion state or LIVE authority.

**Evidence.** `agent_advisor_repository.py` reads sources that already exist, each independently with autocommit: systemd worker health, data freshness, AI budget blocks, component availability, aggregated `risk_evaluations` reasons, decision scores, veto flags and a 0.01-wide strategy-score distribution per strategy identity, PAPER BUY approval → order → fill reconciliation, closed `trade_learning_outcomes`, closed position episodes without outcomes, the latest PAPER Learning Analyzer run per lineage and symbol, challenger states, Promotion Gate reasons, counterfactual research recommendations, `parameter_genome` evolution runs with their candidate state, Champion Health and the `agents_execution_halt_reason_check` definition. A failing source marks the report `INCOMPLETE` instead of silently presenting partial evidence as healthy. Decisions and outcomes are attributed to the agent's current Strategy Version (or genome fingerprint for legacy agents); older identities are excluded and counted.

**Root cause (`agent_root_cause.py`).** For each weighted-signal genome the live genome is audited with the existing reachability audit under its own policy and under both `legacy-retained-v1` and `active-contributors-v2`. The classification separates `missing_ai_component` (a required component does not contribute), `neutral_market_signal` (every component available but the current News/Macro state cannot lift the score to the threshold even with Quant at +1), `weak_signal` (reachable, not crossed: max score, gap and near misses within 0.05 are reported), `safety_filter_block` (critic, higher-timeframe or required-component veto), `risk_guard_block` (BUY intents rejected; a genome whose `min_confidence` exceeds `entry_threshold` is called out explicitly), `mathematically_unreachable`, `technically_broken`, `execution_halted`, `not_evaluated` and `insufficient_evidence` (fewer than 30 decisions). The normalization comparison calls `evaluate_required_component_gate` directly for v2 and reports `v2_unlocks_buy` only when the score becomes reachable *and* the enforced gate passes; if the gate were ever not enforced under v2 the advisor raises a critical `normalization_gate_integrity` finding. Normalization can therefore never be recommended as a way around a required component.

**Profitability (`agent_advisor_statistics.py`).** Negative net results, fees, slippage, MFE/MAE, losses without opportunity (MFE below the break-even move) and givebacks (MFE above it) are attributed to entry, exit, risk or regime. Each finding carries an `evidence_tier`: `observation`, `indicative` or `statistically_supported`, from a one-sample t statistic on returns or a Wilson 95 % interval on shares, so an operator can tell a pattern in a handful of trades from a supported conclusion. Profitability rules need 5 closed outcomes and stay `info` below 10.

**Recommendations (`agent_recommendations.py`).** At most four per agent, each with root cause, evidence and tier, an expected-effect proxy with its basis (for example how many persisted decisions would have crossed each candidate threshold), uncertainty, the proposed change and how it would be validated. Parameter proposals reuse the Strategy Parameter Registry (allow-list, hard bounds, `numeric_sweep_values`) and compute exactly the `hypothesis_identity` the autonomous parameter track uses, so the report shows whether the same hypothesis is already `queued`, `running`, `validated`, `rejected` or a `challenger`. Proposals are blocked, not hidden, when the agent genome differs from the frozen seed parent, the parameter is risk-forbidden or not historically reconstructable, or the lineage's required components cannot be replayed under v2. Operational causes (kill switches, budget, flow locks such as `max_drawdown_guard` under the legacy risk policy) map to operator decisions; entry-quality, exit and regime hypotheses that are not sweepable map to the existing research steps.

**Validation hand-off.** `POST /v1/advisor/recommendations/{id}/queue-validation` is default off (`ADVISOR_VALIDATION_QUEUE_ENABLED=false`). When enabled it persists one post_trade candidate (`created_by=agent-strategy-advisor-v2`, `autonomous_evolution` provenance with the frozen seed parent) and one queued `parameter_genome` evolution run through the existing `enqueue_parameter_run`, idempotent on the hypothesis identity. It executes nothing: the isolated research runner performs the bounded discovery/holdout sweep later under `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED`, and results flow through Evidence Policy, the autonomous challenger bridge, PAPER Shadow and Promotion Gate as for any other hypothesis. There is no automatic genome change, threshold change or promotion.

**AI synthesis (`agent_advisor_ai.py`).** Default off (`ADVISOR_AI_ENABLED=false`). `POST /v1/advisor/ai-synthesis` asks the `advisor` AI role (Claude Opus 5.5 through the shared provider client, budget guard and `ai_usage` with purpose `agent_advisor:synthesis`) to explain the findings and rank the recommendation ids in Swedish and English. The answer is validated against the report: unknown agent or recommendation ids are dropped and recorded; since `agent-advisor-ai-synthesis-v4` (2026-10-22) every agent explanation also lists the `finding_ids` it rests on, citations of unknown findings or of another agent's findings are dropped (`dropped_finding_citations`), an explanation without a valid citation is marked `grounded=false`, and "proven/verified" wording without a deterministic or statistically supported cited finding is marked `unsupported_certainty` (the dashboard shows both warnings). The result is cached in `agent_advisor_ai_syntheses` by a semantic fingerprint of findings, root causes and recommendation states, so one unchanged situation costs one call. The deterministic report remains the source of truth; the synthesis has no authority of any kind.

**Automatic daily synthesis (`agent_advisor_auto_synthesis.py`).** Default off (`ADVISOR_AI_AUTO_SYNTHESIS_ENABLED=false`, requires `ADVISOR_AI_ENABLED` and `LEARNING_ENABLED`). `tradingcenter-learning.service` builds the report once per `ADVISOR_AI_AUTO_SYNTHESIS_INTERVAL_HOURS` (24), computes the semantic fingerprint and, when no synthesis exists for it, makes one `advisor`-role call through the same `synthesize_advisor_report` path as the dashboard button, into the same cache table. Bounds: no call on an unchanged fingerprint, none while the report is `INCOMPLETE`, at most one call per interval measured from the newest stored synthesis (so the cap survives restarts), and the provider budget guard. The dashboard shows the stored synthesis automatically because `GET /v1/advisor/report` attaches it. Each non-idle cycle logs `[learning] advisor_auto_synthesis status=… calls=… cost_usd=…`. `GET /v1/advisor/report` also returns the report's own `semantic_fingerprint`, so the dashboard can compare it with the attached synthesis: the Strategy Advisor header shows "Explained HH:MM" (not clickable) while they match, and only turns into a clickable "New diagnosis, explain" control (one Opus call) when the diagnosis has changed since the stored synthesis or no synthesis exists yet. The report's own refresh control is an "Updated HH:MM" indicator; the report polls itself every two minutes. `ai_synthesis` is only ever the synthesis of the current fingerprint. When none matches, the newest stored one is returned separately as `ai_synthesis_previous` (with `ai_synthesis_stale=true` for compatibility) and the dashboard shows it collapsed as "Earlier AI explanation (for a previous diagnosis, not current)"; its agent explanations and priorities are never shown on the agent cards. A result the dashboard keeps in local state from the button counts only while its fingerprint equals the report's (`currentSynthesis` in `app/dashboard/advisor-issues-model.ts`), and the report is re-read after the click (fixed 2026-10-22: before, the newest synthesis of an earlier diagnosis and an old local result were shown as current). The fingerprint (`agent-advisor-ai-synthesis-v4`) buckets the rolling-window numbers it includes (BUY request and approved-entry counts by order of magnitude, P&L and friction to whole dollars, win rate to 5 points, max score to 0.1) because in production on 2026-10-20 the exact values changed the key three times in a few hours without a single closed trade; classification, blockers, gate state, evidence tiers, recommendation ids and their validation state remain exact.

**Research strategies by regime.** Since 2026-10-22 the report also carries `research_strategy_analyses` and one INFO `research_regime_profile` finding per research strategy (decision-time regime evidence, CVaR and liquidity stress of the development blocks, never the holdout; never an advisor issue). See "Research risk analysis: CVaR, liquidity stress and regime performance".

**Database.** Migration 077 widens `agents_execution_halt_reason_check` to the exact `CHAMPION_HEALTH_DEGRADED_V1:<sha256>` shape that `champion-health-halt-v1` writes, which the original constraint rejected. Migration 078 adds the synthesis cache table.

**Report cache and error visibility.** Building the report runs tens of evidence queries, so the API keeps the last built report per `(decision_hours, outcome_days)` in process memory for `ADVISOR_REPORT_CACHE_SECONDS` (default 120, `0` disables) and serializes concurrent builds for the same window behind one lock (single-flight). `GET /v1/advisor/report?refresh=true` bypasses the cache, which is what the dashboard refresh button sends; the AI synthesis and queue endpoints read the cached report, and a successful queue invalidates it. The cache holds the deterministic report only; the AI synthesis is attached per request from its own fingerprinted table. Separately, the API registers an unhandled-exception handler that returns `500 {"detail": "Internal server error"}` with CORS headers for an allowed origin, because Starlette builds that response outside the CORS middleware and the browser would otherwise report only "Failed to fetch".


## Agent Strategy Advisor phase 3: Autonomous Learning Integration

Phase 3 lets TradingCenter identify, investigate and propose validated improvements for its PAPER agents without manual SQL analysis, while keeping every existing safety boundary: PAPER stays active, LIVE stays locked, no agent genome, threshold or Risk Guard value is changed automatically, and every proposal still has to earn its way through Replay, purged walk-forward, Evidence Policy, the autonomous challenger bridge, PAPER Shadow and the Promotion Gate. All new automatic behaviour is default off.

**Legacy genome comparability (`legacy_genome.py`, `legacy-genome-comparability-v1`).** Older agents lack keys such as `entry_cash_pct`; Risk Guard applies fixed runtime defaults (`entry_cash_pct=1.0`, `take_profit_rr=2.0`, …) and the seed sync deliberately preserves the absence. The advisor now reports, per agent, a `genome_identity`: the stored genome and its fingerprint remain the identity used by decisions, outcomes and Strategy Versions (`identity_basis=stored_genome_fingerprint`); the *effective* genome (stored plus documented defaults) is described with a separate fingerprint and is never written anywhere. Against the frozen seed parent an agent is `equal`, `legacy_sizing_only` (only sizing keys absent) or `mutated`. The Advisor reports signal comparability separately, but the existing runner validates economic outcomes against the frozen seed. Even a signal hypothesis from a `legacy_sizing_only` agent is blocked with `legacy_genome_outcome_not_replay_faithful:<keys>` until versioned legacy sizing can be faithfully replayed. The proposal is still visible; no persisted genome is mutated. A `mutated` genome, including unknown extra strategy keys, blocks every hypothesis (`agent_genome_differs_from_seed_parent`), as before. `tests/test_agent_advisor_phase3.py` asserts the runtime defaults stay in sync with `risk.py` and `agent_strategy.py`.

**Inactive agent learning (`agent_inactivity_learning.py`, `agent-inactivity-learning-v2`).** The repository aggregates `agent_decisions` and BUY `risk_evaluations` per ISO week and deterministic market regime (`strategy_snapshot.deterministic_market_regime.primary_regime`) over `ADVISOR_INACTIVITY_WINDOW_DAYS` (default 90, bounded 14–120) for each agent's current strategy identity. The analysis classifies the inactivity as `trading` (entries occurred), `insufficient_evidence` (under 100 decisions or fewer than 2 qualified weeks of 20+ decisions), `structural` (structural 24-hour root cause such as a missing component, or the score never came within 0.15 of the threshold in any week or regime), `miscalibrated_threshold` (near misses within 0.05 in at least half of 3+ qualified weeks and in 2+ regimes; or BUY signals deterministically rejected because `min_confidence` exceeds `entry_threshold`) or `legitimate_waiting` (near misses confined to a few weeks or one regime). The near-miss share gets an evidence tier from the shared Wilson test against a 5 % null. A `miscalibrated_threshold` result carries one hypothesis expressed with the autonomous track's `hypothesis_identity` (seed parent, `entry_threshold`/`min_confidence`, `decrease`) and its blockers; `structural` carries a research question only. The result is descriptive (`execution_authority=false`), fingerprinted by its dataset, shown per agent in the report (`agents[].inactivity`, findings `inactivity_*`) and persisted in `agent_advisor_inactivity_analyses` only by the autonomous job.

**Autonomous validation hand-off (`agent_advisor_autonomy.py`, `agent-advisor-autonomy-v1`).** Runs in `tradingcenter-learning.service` behind `ADVISOR_AUTO_HYPOTHESIS_ENABLED=false`, which requires `LEARNING_ENABLED=true` and `ADVISOR_VALIDATION_QUEUE_ENABLED=true` (config validators). At most once per `ADVISOR_AUTO_HYPOTHESIS_INTERVAL_HOURS` (default 24) it builds the deterministic report over 168 hours of decisions, persists each agent's inactivity analysis (unchanged datasets update the hand-off state only) and queues at most `ADVISOR_AUTO_HYPOTHESIS_DAILY_LIMIT` (default 1, max 5) eligible hypotheses per UTC day, counted from persisted advisor runs (including operator-queued ones) across restarts, through the very same `queue_recommendation_validation` an operator uses, so every check applies unchanged: seed parent resolved, replay faithful for the parameter, registry sweep allowed, evidence above observation tier (the multi-period evidence can lift a 24-hour `weak_signal` proposal out of observation tier), no prior `not_supported` outcome in the ledger, not already queued. If any required source (agents, inactivity periods, validation runs or hypothesis ledger) is unavailable, automatic queueing fails closed even though read-only reports may degrade gracefully. It never calls an AI provider and never runs a historical validation itself; the isolated research runner executes queued runs only under `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED`. The hand-off result (`queued`, `existing`, `blocked:<reason>`, `deferred:daily_limit_reached`, `not_applicable`) is stored with the analysis and shown in the UI.

**Automatic follow-up (`agent_advisor_followup.py`, `agent-advisor-followup-v1`).** Behind `ADVISOR_FOLLOWUP_ENABLED=false` (requires `LEARNING_ENABLED=true`), the learning worker derives `agent_advisor_hypothesis_outcomes` from persisted chain state for every advisor-created hypothesis: evolution run status/stage/error, `artifacts.autonomous_bridge`, candidate status and `validation_summary`, the challenger's latest event, PAPER Shadow events, the Promotion Gate decision and `champion_history`. Stages run `queued → running → validated → bridge_waiting/bridge_blocked → challenger → shadow → shadow_completed → promotion_* → promoted → rolled_back`, with outcomes `pending`, `supported`, `not_supported`, `inconclusive` or `blocked` (technical or policy bridge stops remain `blocked`, not evidence against strategy returns) and a bilingual lesson (`walk_forward_rejected`, `bridge_gate_failed`, `shadow_did_not_beat_champion`, `promoted_then_rolled_back`, `bridge_waiting_stale`, …). Promotion Gate rejects count as negative evidence only for recognized economic reason codes; unknown or policy reasons remain blocked without a profitability verdict. A promoted hypothesis records Champion Health as PAPER monitoring; the automatic rollback policy remains the enforcement. Stage transitions append to `stage_history`. The advisor consults the ledger: a hypothesis whose outcome is `not_supported` is blocked from requeue (`hypothesis_previously_not_supported:<reason>`) and its lesson is shown on the recommendation; stale bridge waits (over 14 days) and advisor runs queued while the runner is disabled become findings. `GET /v1/advisor/hypotheses` returns the ledger, the latest analysis per agent and the autonomy flags; the report carries `hypothesis_outcomes` and `autonomy`.

**Migration safety.** The VPS database carries no `tradingcenter_schema_migrations` rows although its schema predates the ledger. `deploy/apply-postgres-migrations.sh --apply` refuses such a legacy ledger and also refuses a *gap* (recorded files that are not a manifest prefix) so one recorded row can never make it re-run every earlier migration. `--apply-explicit <file>... --acknowledge-legacy-ledger` applies only the named manifest entries, records only those, and skips entries already recorded; nothing historical is fabricated or re-run. The procedure, with backup and verification, is in `docs/migration-ledger-legacy.md`.

**Acceptance criteria.**

1. A legacy agent (`entry_cash_pct` absent) keeps its stored genome and fingerprint; the report shows `genome_identity.relation=legacy_sizing_only`, an `entry_threshold` hypothesis is reported but not queueable, and a `take_profit_rr` hypothesis is also blocked with `legacy_genome_outcome_not_replay_faithful`, and a mutated genome blocks every hypothesis.
2. With 8 qualified weeks of near misses across 3 regimes the inactivity analysis is `miscalibrated_threshold` with an `entry_threshold decrease` hypothesis in the autonomous identity; near misses confined to one regime are `legitimate_waiting`; a missing component or a 0.15 gap is `structural` with a research question only; under 100 decisions is `insufficient_evidence`.
3. `Settings()` defaults have `ADVISOR_AUTO_HYPOTHESIS_ENABLED=false` and `ADVISOR_FOLLOWUP_ENABLED=false`; enabling the former without `LEARNING_ENABLED` or `ADVISOR_VALIDATION_QUEUE_ENABLED` is a configuration error; the job skips inside the interval and queues at most the daily limit, through `queue_recommendation_validation`, with no AI call.
4. A hypothesis rejected in walk-forward is `rejected/not_supported` in the ledger with lesson `walk_forward_rejected`, is not queueable again, and its lesson appears on the recommendation; a promoted one is `promoted/supported` with Champion Health monitoring; a rollback is `rolled_back/not_supported`.
5. On a copy of a legacy database, `--apply` refuses, `--apply-explicit 077 078 079 --acknowledge-legacy-ledger` records exactly those three rows, a subsequent `--apply` refuses the gap, and a re-run of the explicit mode applies nothing.
6. No code path in phase 3 writes to `agents.genome`, Risk Guard settings, PAPER execution, Champion state or LIVE authority; all new tables carry `execution_authority=false` check constraints.


## Agent Strategy Advisor phase 4: Autonomous Learning Recovery

Phase 4 closes the loop for agents that never produce BUY signals: the system investigates why, forms and validates hypotheses through the existing chain, registers what evidence is still missing and reassesses on its own when the data changes. Nothing new executes trades, mutates an active genome, Risk Guard or LIVE, and every new automatic behaviour stays behind the phase 3 flags (`ADVISOR_AUTO_HYPOTHESIS_ENABLED`, `ADVISOR_FOLLOWUP_ENABLED`, both default off).

**Versioned legacy runtime parent (`legacy_runtime_parent.py`, `legacy-runtime-parent-v1`).** A `legacy_sizing_only` agent (stored genome lacks seed sizing keys such as `entry_cash_pct`; Risk Guard applies fixed defaults) previously blocked economic validation because the parameter runner replayed the seed's sizing. The resolver `resolve_validation_parent(lineage, agent_genome)` now returns, for such an agent, a frozen parent equal to the seed genome with every missing key set to the documented runtime default (`legacy_genome.RISK_RUNTIME_DEFAULTS`, asserted in sync with `risk.py`), typed like the seed value, under `source=legacy_runtime`. Its hypothesis identity therefore differs from the seed's. The parent is carried on the recommendation (`validation.parent`), the inactivity hypothesis and the candidate's `autonomous_evolution.parent.legacy` block (seed fingerprint, missing keys, filled defaults, versions). The isolated runner's `build_parameter_evolution_plan` rebuilds the parent from the seed and the recorded key list through `rebuild_parent_from_block` and refuses the plan on any fingerprint, version or key mismatch, so no arbitrary genome can be injected as a parent. Parent and child then replay through the unchanged faithful backtest (`evaluate_risk` reads the explicit sizing), Evidence Policy, challenger bridge, PAPER Shadow and Promotion Gate. The stored agent genome is never modified; explicitly mutated genomes stay blocked.

**Technical faults and evidence gaps (`agent_inactivity_learning.py`).** The multi-period analysis now separates `technical_fault` (24-hour root cause `technically_broken`, `not_evaluated`, `colony_not_deciding`, `execution_halted`, `lifecycle_no_new_entry`, or decisions that all carry another strategy identity than the agent's current genome) from `structural` (missing component, unreachable threshold, gap above 0.15), `miscalibrated_threshold`, `legitimate_waiting` and `insufficient_evidence`. Every analysis carries `evidence_gaps`: the floor, the observation, what remains and what the gap blocks (`assessment`, `hypothesis` or `hand_off`): total decisions, qualified weeks, known-regime coverage, regime diversity of near misses and the near-miss evidence tier; plus a `reassessment` block (trigger `dataset_fingerprint_change`, decision rate per day, estimated days to the decision floor). Migration `080` adds the classification value and the `evidence_gaps` column.

**Automatic continuation.** The autonomy job records `hand_off.status=waiting_for_evidence` with the gaps for agents below the floor or with observation-only evidence, persists the analysis per dataset fingerprint and reassesses on its next cycle as soon as the fingerprint changes; a hypothesis that becomes eligible is queued through `queue_recommendation_validation` with all its checks. The follow-up ledger distinguishes an `INCONCLUSIVE` walk-forward (`outcome=inconclusive`, lesson `validation_inconclusive` with `missing_evidence`) from a real rejection, and a bridge waiting on `evidence_policy_not_enough_evidence` from a blocked one; `not_supported` outcomes express negative evidence, while `inconclusive` remains non-terminal. The original rejected run keeps its immutable identity; `agent_advisor_retry.py` now allows an independently versioned, bounded follow-on run only for a completed `INCONCLUSIVE` research validation. The worker requires a fixed 90-day extension with >=95% archived Kraken candles for **every required replay interval and symbol**, plus versioned market-structure rows, verified against the exact extended date interval; verifies an actually new holdout walk-forward window under the unchanged validation protocol, then freezes that new research end date in the retry candidate, so the runner actually replays the extended history despite the ordinary static `RESEARCH_VALIDATION_END_DATE`. At most two retries per base hypothesis are permitted, and the next retry must extend beyond the prior retry's end. Unique retry identities bind base identity, prior run, attempt and dates; the previous run and negative verdicts remain immutable. The same archive/period cannot launch again; the persisted Advisor daily queue cap and existing evidence/parent guards still apply. No new data means `waiting_for_evidence`, an exhausted retry budget means `inconclusive_retry_limit_reached`. The default-off flags remain unchanged.

**Process view (`agent_advisor_process.py`).** Each agent row carries `process`: the ordered steps `diagnosis_24h → inactivity_multi_period → evidence_floor → hypothesis → hand_off → historical_validation → evidence_policy → challenger_bridge → challenger → paper_shadow → promotion_gate → paper_monitoring`, each `done`, `active`, `waiting`, `blocked`, `failed`, `not_started` or `not_applicable` with a reason and a bilingual detail, derived from the root cause, the inactivity analysis, the recommendation's validation state and the follow-up ledger. The dashboard renders it as a step strip with the blocking step first; evidence gaps and the legacy runtime parent are shown on the agent card.

**Acceptance criteria.**

1. A `legacy_sizing_only` agent gets a queueable signal hypothesis whose identity uses the legacy runtime parent; the candidate built from it is accepted by `build_parameter_evolution_plan`, parent and every child carry the agent's runtime sizing (`entry_cash_pct=1.0`), and a tampered parent block (wrong fingerprint, version or key) is refused by the plan builder.
2. A 24-hour root cause of `technically_broken` or decisions that all carry another strategy identity classify as `technical_fault` with a research question and no parameter hypothesis.
3. Below the evidence floor the analysis lists `evidence_gaps` with required/observed/remaining and a reassessment estimate; the autonomy job persists `waiting_for_evidence` and, once the dataset grows past the floor, forms and queues the hypothesis in a later cycle without operator action.
4. An `INCONCLUSIVE` walk-forward remains non-terminal, and a new immutable child attempt may be queued automatically only once 90 days of new replay-timeframe candles and market-structure data exists for every symbol. The old run is never reset; at most two new attempts are allowed, subject to the daily queue budget. The isolated runner verifies the new retry identity and frozen end date before replay. An economic `FAILED_SUCCESS_CRITERIA` rejection remains terminal and never triggers a retry.
5. The report's per-agent `process` names the blocking step and reason for blocked, waiting and failed chains, and `promoted` ends at `paper_monitoring`.
6. `Settings()` defaults keep both automatic flags off; no phase 4 code path writes `agents.genome`, Risk Guard settings, PAPER execution, Champion state or LIVE authority.


## Agent Strategy Advisor: autonomous activation readiness

The phase 3/4 chain could not run unattended. These gaps are closed; the step-by-step activation plan and the PAPER self-repair gap analysis are in `docs/advisor-autonomous-activation.md`.

* **Loss path for legacy genomes.** The Learning Analyzer track (`build_numeric_parameter_candidate`, `build_score_normalization_candidate`) required every PAPER outcome's entry genome to equal the seed, so trading legacy agents never produced a hypothesis. `resolve_paper_evidence_parent` keeps that rule and additionally accepts one verified legacy runtime parent when every observation resolves to the same parent and stored identity; mixed, mutated or missing entry genomes still fail closed, and the runner re-verifies the parent before planning.
* **No silent stalls.** Every autonomy cycle writes a heartbeat to `agent_advisor_autonomy_runs` (migration `081`) with its status, counts, missing evidence sources, the settings it saw and one entry per agent (analysed or the reason it was not). The interval guard reads the heartbeat: a completed cycle waits the configured interval, a blocked or failed cycle retries after one hour instead of re-reading 90 days of decisions every poll. Every status is logged. The report shows the latest cycle and raises `advisor_autonomy_not_running` / `advisor_autonomy_blocked`.
* **No pile-up behind the runner.** At most `MAX_ADVISOR_RUNS_AWAITING_RUNNER` (1) advisor run may wait unclaimed; further hand-offs defer with `research_runner_backlog`, alongside the persisted UTC daily limit.
* **Faults are not waiting.** Technical faults and structural problems hand off as `blocked` with their cause instead of `waiting_for_evidence`.
* **Flag dependency.** `ADVISOR_AUTO_HYPOTHESIS_ENABLED` requires `ADVISOR_FOLLOWUP_ENABLED`, so autonomous results are always learned from.
* **One ledger for both tracks.** The follow-up ledger covers advisor and Learning Analyzer hypotheses.
* **Process view.** Trading agents show the Learning Analyzer track (disabled, waiting on its evidence floors, or the attributed run, matched by recomputing the hypothesis identity from the agent's own parent). Disabled downstream stages are named (`research_auto_challenger_disabled`, `paper_shadow_disabled`, `paper_promotion_gate_disabled`), and a promoted hypothesis states that activation requires operator approval.


## Strategy Advisor economic objective

TradingCenter's learning, research and self-repair serve one purpose: long-term risk-adjusted net profit, with as few and as small losses, drawdowns and loss days as possible. The advisor now makes that purpose explicit for every agent and every hypothesis, reusing existing metrics; it changes no trading decision, genome or Risk Guard value.

**Economic case per agent (`agent_economic_case.py`, `agent-economic-case-v1`).** From the closed-outcome profile and the profitability findings with their statistical tiers, each agent is `losing`, `profitable`, `inactive` or `insufficient_evidence`, with one economic problem: flow fault, fees and slippage, bad entries, bad exits, stop losses dominating, regime mismatch, signal adding no value, AI cost exceeding profit, or, for inactive agents, missed profitable opportunities versus no profitable opportunities. Metrics: net P&L, gross before costs, costs, expected net value per trade, mean net return with its t-test, losses without opportunity and after giveback, round-trip cost.

**Missed trades are valued, not counted.** For inactive agents the report reads `decision_forward_outcomes` for near-miss decisions (score within 0.05 below the agent's threshold) and for BUY intents Risk Guard rejected on confidence. Each is valued conservatively with the agent's own effective stop and take-profit: a trade whose adverse move reached the stop is counted as stopped even when the target was also reached; otherwise the target or the horizon return (240 min for day, 1440 min for swing agents) is used; the full round-trip cost is always subtracted. The mean value and its t-test tier give a verdict: `profitable`, `unprofitable` or `unknown`.

**Economic rationale per hypothesis.** Every recommendation and every multi-period hypothesis carries `economic_rationale`: why (the problem), mechanism, expected effect, the evidence it rests on, the proof the chain requires, blockers and a priority. Activity-increasing changes (`entry_threshold`/`min_confidence` decrease, normalization v2) are only eligible when the trades they would add are shown profitable after costs; `unprofitable` means abstaining is correct (`abstaining_is_economically_correct`, no hypothesis); `unknown` waits for more forward outcomes. Losing agents never get "more trades" hypotheses; their changes must target an established loss cause (indicative or better) in the change's own domain. Sizing parameters stay forbidden. Blockers make a recommendation unqueueable for the operator as well as for the autonomy job, which also ranks eligible hypotheses by expected net value per week instead of agent number.

**Risk-adjusted comparison against the parent.** The parameter track previously accepted a child that beat its parent on mean window return, with drawdown only checked against an absolute 20 % limit. Discovery selection and holdout confirmation now also require, per symbol, that the child's drawdown-adjusted return (mean return / max(worst drawdown, 0.5 pp)) and its share of losing windows are not worse than the parent's (`child-vs-parent-risk-adjusted-v1`, comparison policy `discovery-selection-holdout-confirmation-v2-risk-adjusted`). A higher-return child with disproportionate risk fails with `CHILD_NOT_BETTER_RISK_ADJUSTED`; missing risk metrics fail closed as `INCONCLUSIVE`/`RESEARCH_REVIEW_REQUIRED`.

**Learning from the economic result.** The follow-up ledger stores, per tested hypothesis, `economic_result` from the persisted holdout comparison (`improved_net_return_and_risk`, `higher_return_with_disproportionate_risk`, `did_not_improve_net_return`, `insufficient_evidence`) with per-symbol return, drawdown, risk-adjusted and loss-window deltas, and the lesson `not_better_risk_adjusted` where it applies.

**UI.** Each agent card shows an economics block: current economic problem and metrics, the value of trades passed on, why the system wants a change and what it expects, the required proof, the tested result for net return and risk, what was learned, and the next step.

## Strategy Advisor issue lifecycle

Status (2026-10-22): merged in PR #393 (main `90474aa`) and deployed:
migration `101_agent_advisor_issues.sql` applied through the "Deploy VPS"
`migrate` mode (run 39706261582, four tables and their indexes created,
`MIGRATE_OK 90474aa…`, no historical migration re-run); the API switched to
`90474aa` through `deploy-api` (run 39706323311, `API_RELEASE_VERIFIED`,
`DEPLOY_API_OK`, rollback `3ec17d7`). On the VPS `/etc/tradingcenter/.env`
has `ADVISOR_ISSUE_APPROVER_EMAILS` set to the operator; after the restart
`tradingcenter-api.service` is `active` from the `90474aa` release,
`/health` answers 200 and an unauthenticated `GET /v1/advisor/issues` 401.
Verified in production on 2026-10-22: the dashboard shows the issue cards
(31 issues observed); a rejection was recorded; "Analyze with AI" ran first
on Opus (03:50, 0.063 USD) and, after PR #395 (API on `b5f1193`), on
DeepSeek Flash (04:31, `deepseek-flash`, valid, Swedish text, 0.00255 USD).
`tradingcenter-learning.service` moved from `d09157f` to `90474aa` with
`ADVISOR_ISSUE_SYNC_ENABLED=true`; its first cycle logged
`advisor_issue_sync observed=31 created=0 resolved=0 reopened=0
pull_requests_checked=0 errors=0`. Not yet observed: an approved action, a
linked pull request and a `RESOLVED_VERIFIED` transition.

The follow-up of PR #396 (probes that re-check the detection condition,
`approval_effect`) is deployed on the API: Deploy VPS `verify` (run 57)
and `deploy-api` (run 58) on 2026-10-22 on main `824d55a`
(`API_RELEASE_VERIFIED`, `DEPLOY_API_OK 824d55ac…`, rollback `b5f1193`,
workers unchanged). **Learning-worker sync enabled on the VPS on
2026-10-22:** the operator set `ADVISOR_ISSUE_SYNC_ENABLED=true`
(`LEARNING_ENABLED=true`) and moved `tradingcenter-learning` from `90474aa`
to `824d55a` with the worker procedure (`docs/worker-release-operations.md`;
drop-in backup `.bak-90474aa…`): `ActiveState=active`, `NRestarts=0`, and
the first cycle logged `[learning] advisor_issue_sync observed=31 created=0
resolved=0 reopened=0 pull_requests_checked=0 errors=0`. The flag was on
while the worker still ran `90474aa` (the probe before #396) for a short
time; a read-only query on `agent_advisor_issues` right after the move
returned no `RESOLVED_VERIFIED` issue (0 rows), so nothing was resolved by
the old probe. Not yet verified on the VPS: a probe result or an approval
effect on a live issue, and PR follow-up (needs
`CAPABILITY_REPAIR_GITHUB_TOKEN` in the learning worker's environment).

The advisor report is recomputed from current evidence, so a finding used to
disappear as soon as its window moved or a source was down. The issue ledger
(`agent_advisor_issues.py`, `agent_advisor_issue_repository.py`) keeps one
persistent issue per finding identity and drives one chain: problem →
evidence → AI analysis → prompt/proposal → approval → action → test →
verified resolution → history. It is a layer on the existing advisor, the
Capability Center's reusable pieces and the existing research chain, not a
second diagnosis engine or repair engine.

**Identity.** `issue_identity` hashes problem type (finding code), scope
type, agent id, component/unit, symbol, candidate, recommendation key and,
for agents, `strategy_version_id` and `genome_fingerprint`. A repeated
diagnosis updates the same row (`observation_count`, `last_observed_at`);
concurrent syncs are serialized by a transaction-scoped advisory lock and a
unique `issue_key`. Positive or contextual findings (`agent_profitable`,
`historical_strategy_outcomes_excluded`, `worker_health_unobservable`) are
not issues.

**Evidence.** Each issue carries an evidence label, separate from severity:
`VERIFIED` (read from persisted state or computed from the genome: workers,
schema, settings, halts, reachability), `OBSERVED` (a pattern with an
indicative or statistically supported tier), `HYPOTHESIS` (pipeline and
hypothesis findings), `INSUFFICIENT_EVIDENCE` (observation tier, or the
agent is below the outcome/decision floor even when the finding is
critical) and `STALE` (not observed for 24 h). `data_completeness` lists
unavailable report sections, the window, row caps, excluded older-strategy
outcomes, legacy genomes and statistical tiers.

**Statuses.** `OPEN`, `ANALYZING` (an AI call in progress; a marker older
than 10 minutes is released), `AWAITING_APPROVAL` (an approvable action
without blockers), `FIX_PENDING`, `FIX_IN_PROGRESS`, `VERIFYING`,
`RESOLVED_VERIFIED`, `REOPENED`, `BLOCKED`. `presence` says what the latest
report showed: `observed`, `clean` (the healthy condition was observed),
`not_observed` (absent, not proof), `source_unavailable`, `superseded` (the
agent left or its strategy version changed; the issue is kept, never
resolved, and listed under "Superseded").

**Verification.** `probe` defines, per problem type, what positive evidence
looks like: the unit healthy in systemd, the source fresh, the component
contributing, the budget not blocked, the evidence section available,
approved entries after new BUY requests (Risk Guard), executed fills after
approvals, sufficient decisions with the finding absent (reachability), a
different inactivity classification, or for profitability findings at least
10 closed outcomes **and** 5 new current-strategy outcomes since the issue
was last seen (a finding that only left the 30-day window proves nothing).
Since the 2026-10-22 follow-up every probe re-checks **the detection
condition itself** on current values, because a finding can also be absent
when the advisor skipped the agent or a source: `agent_capital_eroding` is
clean only when the report row's net equity and birth capital are readable,
the change is above −10 % and the lifecycle state is readable and not
`PROBATION` (shared `capital_erosion_state` in `agent_advisor.py`; unreadable
capital or lifecycle → `source_unavailable`, `RETIRED`/`DEAD` →
`not_observed`); Risk Guard probes apply the detection's own
`entry_block_code` to buy requests, approvals and rejections (a still
≥ 50 % rejected agent is not clean); execution probes read the findings'
own counts (`approved_buy_decisions`, `missing_buy_orders`,
`unfilled_buy_orders` in the agent row) instead of "some buys filled";
`risk_evaluations_missing_for_decisions` needs evaluations; the halt-reason
schema probe needs the constraint to allow `CHAMPION_HEALTH_DEGRADED`
(`halt_reason_constraint_ok`), not merely a readable schema; the settings
probes read the flags (`learning_enabled`, `IMPROVEMENT_LOOP_FLAGS`, the
parameter-evolution runner or no queued advisor run) instead of returning
clean; a legacy-genome probe needs a readable genome identity; and every
agent flow, risk or profit probe is `not_observed` for a halted or retired
agent. Problem types without a probe never resolve on their own. Two clean
observations at least one hour apart are required for `RESOLVED_VERIFIED`;
a missing source, a PR, a merge, a queued job or an AI answer never closes
an issue. A problem observed again during `VERIFYING` fails the
verification; after `RESOLVED_VERIFIED` it reopens the same issue
(`reopen_count + 1`, history kept). The operator can reopen a resolved or
superseded issue by hand.

**Routing (`route_for`, `plan_action`).** Only three routes have an approval,
and the card shows exactly what it will do before the click. Since
2026-10-22 the proposed action also carries `approval_effect`
(`queues_research_validation`, `records_manual_code_fix`,
`records_manual_decision` or `nothing_to_approve`) and `starts_ai_repair`
(always `false`); the card and the confirmation dialog show the effect in
plain text. "Approve Fix" never starts the Capability Center AI repair:
every advisor code plan names `agent_advisor.py`, and the two code-defect
types need a migration (`backend/postgres/*`) or shared gate code, all
outside the unchanged hard repair policy (pinned by
`test_no_advisor_code_plan_is_inside_the_ai_repair_policy`). Dispatching
advisor issues to the repair workflow would need those files in
`REPAIR_ALLOWED_PATHS`, a separate decision that was not taken; until then
the code route is "Generate Prompt" with Claude Code and a reviewed pull
request.

| Problem kind | Route | What happens |
| --- | --- | --- |
| Strategy parameters, losing strategy or inactive agent **with** a queueable advisor recommendation | `research_validation` | Approval queues that recommendation through `queue_recommendation_validation` (Research Runner: Replay → purged walk-forward → Regime Safety → Evidence Policy → challenger → PAPER Shadow → Promotion Gate). Queue states move the issue to `FIX_PENDING`/`FIX_IN_PROGRESS`; a rejected/failed run fails the action (`OPEN`); a validated one is `VERIFYING` / `research_supported_awaiting_strategy_activation`, because Champion activation stays a separate operator decision. |
| Code defect (`halt_reason_constraint_mismatch`, `normalization_gate_integrity`) | `code_change` | Approval records the plan and the SHA-256 of the generated prompt; the change is made with Claude Code in a reviewed pull request, linked with "Link pull request". The Capability Center's hard repair policy (`approved_files_for_plan`) is reused unchanged: the advisor's own and every shared trading module are outside it, so no automatic AI code repair is dispatched. With `CAPABILITY_REPAIR_GITHUB_TOKEN` the learning worker follows the PR read-only (open → merged → contained in the running release) and the issue then waits for observations; a problem still observed after the grace period fails the action (`problem_persists_after_deploy`). Nothing merges or deploys. |
| Broken service (workers, freshness, components, execution flow, evidence source errors) | `service_repair_plan` | Approval records the plan; the operator performs it with the existing release and worker procedures; no command is executed. |
| Losing strategy without a queueable hypothesis | `learning_analysis` | Tracked: Learning Analyzer track and strategy validation. No approval. |
| Inactive agent / parameters without a queueable hypothesis | `inactivity_learning` | Tracked: Root Cause + Inactivity Learning hand-off. No approval. |
| Missing evidence | `evidence_collection` | Waits for the existing collection (learning outcomes, forward labels). No approval. |
| Risk Guard block, halt, configuration or budget | `manual_decision` | `BLOCKED` / `separate_manual_decision_required`. The advisor cannot change Risk Guard, flags or budgets. |
| Agent issue caused by an unavailable component, an already queued/running hypothesis, pipeline findings | `link_existing` | Linked to the existing issue or run (`duplicate_of_key`, `linked`). |

Every approval binds the `action_fingerprint` (route, issue, evidence
fingerprint, steps, recommendation and hypothesis identity) and the
`evidence_fingerprint`; a changed evidence or plan is refused as stale, a
rejected plan is never offered again, a partial unique index keeps one open
action per issue (double clicks and concurrent approvals end with one
action), and every decision is an append-only event with the operator's id
and e-mail. Authorization is on the backend: `ADVISOR_ISSUE_APPROVER_EMAILS`
(empty allows no one). No table can carry execution authority
(`execution_authority = false`, `merge_allowed = false` check constraints).

**AI analysis (`agent_advisor_issue_ai.py`).** "Analysera med AI" / "Analyze
with AI" uses its own role `advisor_issue`: DeepSeek Flash with thinking
disabled, 2500 output tokens (`app/ai/catalog.py`), behind the advisor's kill
switch `ADVISOR_AI_ENABLED`, the provider budget guard and `ai_usage` purpose
`agent_advisor:issue_analysis`. It ran on the Opus `advisor` role at first
(about 0.06 USD per analysis on 2026-10-22) and was moved by operator decision
the same day to cut cost, without a model comparison; the deterministic
validation below applies unchanged, so a weaker answer loses claims rather
than gaining authority. The report synthesis stays on the `advisor` role
(Opus). Prompt version `advisor-issue-analysis-v2` asks for Swedish free text
(JSON keys, fact codes, references, paths and trading terms unchanged); v1
analyses are shown as earlier analyses. The per-issue payload is bounded to
12 000 characters. Input is the
issue's facts (observed values with codes), linked references, the planned
route and the files. The answer is validated: cited facts, "already handled
in" references and files must be supplied ones; the certainty is capped by
the evidence label (`VERIFIED` → verified, `OBSERVED`/`HYPOTHESIS` →
probable, otherwise unknown) and is unknown without a supported fact;
certainty wording (English or Swedish) on an unverified cause and a "handled" claim without a
reference are flagged. Invalid or truncated answers are stored as `invalid`
and never shown. A valid analysis is reused for the same evidence
fingerprint; at most `ADVISOR_ISSUE_AI_MAX_CALLS_PER_ISSUE_PER_DAY` (3,
invalid answers included) calls per issue per 24 h. Only an analysis of the
current evidence is "current"; an older one is shown separately as earlier
analysis.

**Prompt (`agent_advisor_issue_prompt.py`).** "Generate Prompt" builds an
English Claude Code prompt deterministically: problem, scope, evidence
label and completeness, where it was classified and the files to read, the
observed facts, linked work, expected behaviour, the planned route and
steps, the current AI analysis quoted as data, previous actions, the
repository's safety rules, and tests and acceptance criteria. Free text is
redacted with the Capability Center's `redact`.

**Where it runs.** No new worker or timer. The API observes the ledger
whenever it builds a fresh default-window (24 h / 30 d) report, i.e. at
most once per `ADVISOR_REPORT_CACHE_SECONDS` while the dashboard is open
(best effort: a missing migration only sets `report.issue_ledger.available
= false`). With `ADVISOR_ISSUE_SYNC_ENABLED=true` (default false, requires
`LEARNING_ENABLED`) `tradingcenter-learning.service` also observes once per
`ADVISOR_ISSUE_SYNC_INTERVAL_MINUTES` (60) and follows at most five linked
PRs per cycle, each at most every 10 minutes (log line
`[learning] advisor_issue_sync …`). No GitHub Actions run is started.
The step runs at the end of `run_learning_cycle`, builds its own
default-window report from `collect_evidence` (not from the dashboard), so
observation, PR follow-up and verification continue with the dashboard
closed; with the default 60-minute interval two clean observations are at
least an hour apart, as verification requires. PRs are followed only when
`CAPABILITY_REPAIR_GITHUB_TOKEN` is set. An exception earlier in the
learning cycle (outcome production) ends that cycle before the sync runs;
the next cycle tries again. Enabled on the VPS on 2026-10-22 (status
above).

**Endpoints.**

| Method | Path | Effect |
| --- | --- | --- |
| GET | `/v1/advisor/issues?bucket=active\|resolved\|superseded\|all` | issues with evidence, proposed action, open action, current/previous analysis and the buttons the caller may use; summary; permissions |
| GET | `/v1/advisor/issues/{id}` | the issue plus its events, analyses and actions |
| GET | `/v1/advisor/issues/{id}/prompt` | deterministic prompt and its SHA-256 |
| POST | `/v1/advisor/issues/{id}/analyze` | one `advisor`-role analysis or the stored one |
| POST | `/v1/advisor/issues/{id}/approve` | approve exactly the shown action (approvers only, idempotent) |
| POST | `/v1/advisor/issues/{id}/reject` | reject the shown plan (approvers only) |
| POST | `/v1/advisor/issues/{id}/link-pr` | link the pull request of an approved code action (approvers only) |
| POST | `/v1/advisor/issues/{id}/reopen` | reopen a resolved or superseded issue (approvers only) |

**Overlap review (2026-10-22).** The advisor already composes Root Cause,
Self Diagnosis, Inactivity Learning, the Learning Analyzer summaries and the
economic case; Capability Center diagnoses research capability gaps, which
no advisor finding covers; Strategy Lab and Autonomous Strategy Evolution
own candidates. None of them persisted advisor problems or verified their
resolution, so nothing was removed. Reused instead of rebuilt: the advisor
findings and recommendations, `queue_recommendation_validation` and the
follow-up ledger, the `advisor` AI role and its budget guard, the
Capability Center's redaction, hard repair policy, GitHub client
(`get_pull` was added, read-only) and release-SHA detection, the Strategy
Lab approver check. On the dashboard the issue cards replace the plain
findings list (the same findings were otherwise shown twice); the list
remains as the fallback while the ledger is unavailable.

**Tests.** `backend/tests/test_agent_advisor_issues.py` (identity, labels,
routing, probes, lifecycle, AI validation, prompt, synthesis grounding,
settings), `test_agent_advisor_issue_repository.py` (PostgreSQL: no
duplicates under concurrent syncs, one action under concurrent approvals,
rejection, analysis marker, reopen), `test_agent_advisor_issue_api.py`
(authorization, stale decisions, research/code/service routes, PR
follow-up, AI cache, failures and the daily cap),
`test_agent_advisor_issue_probes.py` (every probe against its detection
condition, unreadable values, approval effects, the repair-policy boundary),
`test_agent_advisor_issue_chain.py` (PostgreSQL: problem → AI analysis →
prompt → approval → action → verification → `RESOLVED_VERIFIED`, a deployed
fix that did not help stays open, a returning problem reopens; the learning
worker sync interval and PR follow-up) and
`app/dashboard/advisor-issues-model.test.ts` (`npm test`).

## Portfolio period P&L (dashboard)

`GET /v1/portfolio/pnl?start=YYYY-MM-DD&end=YYYY-MM-DD` (`portfolio-period-pnl-v2`, `backend/app/services/portfolio_pnl.py`) reports the colony's PAPER figures over a period for the Portfolio tile's Day / Week / Month presets and calendar range (the calendar popover fills the screen with square edges below `md`). Everything comes from persisted rows; nothing is estimated, and a missing source is returned as `available=false` with its reason.

- **P&L.** Start equity is the first persisted `colony_daily_risk` baseline on or after `start`, the same start-of-day rows the colony daily loss guard reads. End equity is the live colony net equity when the period ends today, otherwise the baseline of the day after `end`. Missing rows return `insufficient_history`; the response states which dates were actually used.
- **Loss.** From the same equity series: the worst single day (next day-start minus day-start, or live minus today's start) with its date, that day's cap (`COLONY_MAX_DAILY_LOSS_PCT` × that day's start equity) and utilization, plus peak-to-trough max drawdown with the dates. Only consecutive baseline days count as a day; gaps are counted, not bridged.
- **Exposure.** The PAPER `trades` ledger (every fill is written there by `apply_fill`) is replayed in time order into open quantity and average entry cost per agent and symbol; the reported figure is the peak open notional at entry cost inside the period, with its timestamp and the number of fills. Positions opened before the period count from its first instant. When the period ends today the live marked exposure and the current limit are included as well.
- **AI cost.** `sum(ai_usage.cost_usd)` with `start <= created_at < end`.

Periods are capped at 366 days, dates are UTC, and the endpoint is read-only with no Risk Guard, PAPER or LIVE effect. Both colony repositories (`SupabaseColonyRepository`, `PostgresColonyRepository`) implement the three reads; a test asserts the parity. The Day preset in the UI keeps the monitoring snapshot's live Risk Guard numbers, which is the same calculation for today.

## Smart Money Concepts features (price-action-v2, owner decision 2026-10-27)

The owner asked whether to switch from "traditional" trading to Smart Money
Concepts. The decision: **add, never switch**. SMC is a vocabulary for
price movement with no proven edge of its own; the validated strategies keep
trading, and SMC enters the system as deterministic closed-candle features
that the research chain tests like everything else (Strategy Lab proposal
with a thesis → Research Hub → full validation → Challenger → Shadow). What
has an edge on BTC/USD and ETH/USD shows in the same measures as every other
idea; what has none gets the same `TESTED_NOT_SUPPORTED`.

Several SMC concepts already existed in the catalog (`price_action.py`,
`RULE_FEATURE_SCHEMA_VERSION = price-action-v2`): confirmed swing highs and
lows (`swing_high`, `swing_low`, `higher_high`, …, from the one pivot
detector `market_structure.extract_confirmed_pivots`, pivot radius 2, so a
swing is known only two candles later), `equal_highs` / `equal_lows`
(liquidity pools), `liquidity_sweep_reclaim` / `liquidity_sweep_rejection`
(a sweep of the last swing and a close back), the latest three-candle
`fair_value_gap`, `market_structure_shift_bullish` / `_bearish` and
`breakout_retest_confirmation`. `price_action.compute_smart_money_features`
adds, on the same pivots and candles (`SMC_FEATURE_KEYS`):

| Feature | Meaning |
| --- | --- |
| `break_of_structure` (`bullish`/`bearish`/`none`), `change_of_character` (same), `structure_break_level` | The latest candle is the **first** close beyond the newest confirmed swing high (bullish) or swing low (bearish); each swing breaks at most once and a reader at candle *j* only knows swings confirmed by *j*. Broken in the direction of the previous swing pair (a higher high broken upward, a lower low broken downward) it is a BOS, against it (a lower high broken upward, a higher low broken downward) a CHoCH; two confirmed swings are needed, otherwise `none`. The level is the broken swing. |
| `bullish_fvg_low` / `_high` / `_age_bars`, `price_in_bullish_fvg`, and the `bearish_` four | The newest three-candle gap (bullish: a low above the high two candles back) that no later candle has traded through (a bullish gap is filled by a low at or below its bottom, a bearish by a high at or above its top), at most `SMC_FVG_LOOKBACK` (50) candles old; the zone, its age and whether the close sits inside. `None`/`False` without one. |
| `bullish_order_block_low` / `_high` / `_age_bars`, `price_in_bullish_order_block`, and the `bearish_` four | The last opposite candle (bearish before a bullish break, bullish before a bearish break) within `SMC_ORDER_BLOCK_SEARCH` (20) candles before a structure break at most `SMC_ORDER_BLOCK_LOOKBACK` (100) candles back, while no later close has left it on the far side (a close below a bullish block, above a bearish one). |
| `dealing_range_low` / `_high`, `equilibrium`, `dealing_range_position_pct`, `in_discount`, `in_premium` | The newest confirmed swing low and swing high (ordered), their midpoint, and where the close is in them (0 = low, 100 = high; outside the range is below 0 or above 100). Below the midpoint is discount, above is premium. `None`/`False` without two swings or with a zero range. |

Rules: the features are in `research_rules.SUPPORTED_FEATURES` and
`FEATURE_VALUE_GUIDANCE`, in the Capability Center as `price_action`
(`capability_registry.PRICE_ACTION_FEATURES`), in the Strategy Lab catalog
(`strategy_lab_spec`: enums, booleans, the age/position numerics with
bounds, and the zone edges as **levels** compared only with other levels,
with their `WARMUP_BARS`) and in the knowledge family `price_action`. The
backtest computes them per candle in the same price-action pass as before
(nothing new is cached or re-priced), and the fast research path does not
cover them (they are not rolling numerics). `price-action-v2` is unchanged
because no existing feature's value changed, so research checkpoints keep
their identity. Nothing here starts a test or changes PAPER, Risk Guard or
a Champion: an SMC strategy earns its way like any other. Tests:
`backend/tests/test_smart_money_concepts.py` (BOS/CHoCH, the mirrored
bearish side, order block life cycle, fair value gap until filled, dealing
range, candle-by-candle equals the full series, registration everywhere, the
Quant snapshot).

### SMC only as a filter (owner decision 2026-10-28)

"Använd SMC som filter/bekräftelse till indikatorer vi använder, inte som
huvudmotor." The `SMC_FEATURE_KEYS` above are a filter or a confirmation on
top of the ordinary indicators, never a strategy's engine:

- **Strategy Lab** (`strategy_lab_spec.smc_filter_violation`, refusal
  `smc_not_a_filter`): a proposal needs at least one non-SMC entry
  condition, never has more SMC entry conditions than non-SMC ones, and its
  exits are never SMC alone (a rule is SMC when its feature or `compare_to`
  is). The catalog the AI sees carries `smc_features` with
  `role = filter_only`, and the discovery prompt's rule 13 says the same.
  The older price-action features (swings, `fair_value_gap`,
  `liquidity_sweep_*`, `market_structure_shift_*`) are unchanged.
- **Tests of the strategies we use:** each is an existing strategy with
  exactly one SMC entry filter, development blocks only (specified after
  the bases' holdouts):

  | Research Hub profile | Base | SMC filter |
  | --- | --- | --- |
  | `multi-factor-trend-a-4h-trail-smc-discount` (v6) | Multi-factor A 4h trail (Challenger #371) | `in_premium = false` on 4h |
  | `multi-factor-trend-a-4h-trail-smc-orderblock` (v6) | Multi-factor A 4h trail | `bullish_order_block_age_bars ≤ 30` on 4h |
  | `trend-following-smc-discount` (v5) | Trend following v3 (Ellen #4, EMA200 1d) | `in_premium = false` on 1d |

  The base candidates' fingerprints are unchanged
  (`backend/tests/test_smc_filter_variants.py`); a genome reading SMC gets
  the conditional `quant_feature_set_version` checkpoint key, so nothing
  stale is reused. A variant earns its way like any other strategy.

Status: in production since 2026-10-28 17:14–17:17Z (`5477d32e`); the three
profiles are queued for the nightly Test-Robot (8 development entries each).

**The bases on the same footing (owner's request 2026-10-28).** The bases'
first tests ran on 2026-10-24 under the legacy fee model, and trend
following v3 never ran on BTC/USD with these blocks, so a variant's
difference could be the fees rather than the filter. The frozen bases run
again as their own profiles, development blocks only, on BTC/USD and
ETH/USD under the current `FEE_MODEL` (`rerun_of` names the first test,
whose entries stay the record): `multi-factor-trend-a-4h-trail-okx-fees`
(family `multi-factor-trend-a-4h-trail`, v3) and `trend-following-okx-fees`
(family `trend-following-1d`, v3). A variant is compared only with these
reruns, block by block.

**Outcome (2026-10-28, same blocks and fees, BTC/USD and ETH/USD, summed
over the four development blocks): no SMC filter improved a strategy.**
`trend-following-smc-discount` +9.8 % (BTC) and +12.8 % (ETH) against the
base's +14.9 % and +18.5 %, about 40 % fewer trades on BTC and a quarter
fewer on ETH; `multi-factor-trend-a-4h-trail-smc-discount` +1.4 % and +3.0 %
against +16.7 % and +7.1 % (it removed the strong block 1); and
`-smc-orderblock` traded exactly as the base in every block (the order
block condition already held whenever the trail entered). No variant
passed the gate. The profiles stay as the record; SMC stays available to
Strategy Lab only as a filter.

## Market chart indicators (dashboard)

The Portfolio tile "Marknad & utförda affärer" (`app/dashboard/executed-trades-chart.tsx`) draws real OHLC candles, the actual PAPER fills and the indicators the strategies read: EMA 20, EMA 50 and SMA 200 over the price (each can be hidden; SMA 200 replaced EMA 200 by the owner's decision of 2026-10-27, and Ellen #4's v3 still reads EMA 200 until its SMA version is validated), RSI 14 with 30 / 70 in its own pane, ADX 14 in its own pane, and ATR 14 (the distance the ATR stop and trail use) as a value. It requests `GET /v1/agent-replay/live?…&indicators=true`; the API then reads `CHART_INDICATOR_WARMUP_BARS` (260) extra candles before the window, computes the series with Quant's own code (`quant.chart_indicator_series`: the snapshot's `ewm(span, adjust=False)` EMA, `_sma_200_series`, `_rsi_14_series`, `_adx_14_series`, `_atr_14_series`) and returns them in `indicators` (`chart-indicators-v1`, `agent_replay.chart_indicators`) for the visible window only. The warm-up candles are not returned, and a value inside its warm-up (`CHART_INDICATOR_WARMUPS`, SMA 200 needs 200 bars) is left out rather than drawn from too little history. Without `indicators=true` the response is unchanged; when an older API sends no indicators the chart falls back to its browser RSI and says so. Display only: nothing here enters a decision, Risk Guard or PAPER.

## Correlated Exposure Context v1

The existing Colony Risk snapshot now adds observational cross-symbol concentration context from current PAPER exposure by symbol plus recent 60m market candles. Pairwise return correlation, highly correlated clusters and correlation-weighted overlap are stored in the existing Risk evaluation audit snapshot. Raw `colony_total_exposure_usd` (which, with futures phase C, also includes open futures notional, see `docs/okx-futures-long-short.md`) remains the only exposure value used by the current Risk Guard; correlated exposure has `risk_guard_effect=false` and is deliberately not a second risk gate.

## Decision provenance read model

Decision provenance is reconstructed read-only from persisted identities and foreign keys:

~~~text
Knowledge / Learning Analysis provenance
        -> immutable Strategy Version
        -> PAPER decision
runtime Intelligence outputs -> PAPER decision
PAPER decision -> Risk evaluation -> fill -> learning outcome
~~~

The read model explicitly distinguishes **strategy provenance** from **runtime consumption**. A Knowledge item may explain where a Strategy Version came from without proving that the Knowledge item was supplied to a runtime AI call. The API therefore reports runtime Knowledge consumption as unproven unless such a link is explicitly persisted.

Decision Provenance additionally reconstructs Runtime Experience Recall from the exact outcome IDs persisted in the decision snapshot. These edges mean “recalled before decision” and are explicitly non-causal in v1 because recall does not yet modify the signal. Provenance v5 also adds AI source-grounding explanations from the exact Intelligence Run's quant snapshot IDs, Market Intelligence snapshot/source manifest and persisted source URLs. Grounding v1 proves evidence linkage only; it explicitly does not claim semantic fact-checking of every AI sentence. This is distinct from Knowledge-to-AI runtime consumption, which remains unproven.

## Risk and execution

Trade intent does not equal permission to trade.

The deterministic Risk Guard verifies:

- agent lifecycle status;
- net equity;
- confidence;
- drawdown;
- cooldown;
- risk budget;
- available cash (free cash: `cash_balance_usd - reserved_margin_usd`, identical while no futures margin is reserved; since P3 the shared `app/services/paper_capital.py` `free_cash_usd` also subtracts `insolvency_deficit_usd` and an unrealized futures loss, floored at 0, see `docs/okx-futures-long-short.md`, "Capital model");
- current position;
- maximum position size;
- deterministic event-risk threshold;
- Claude critic `block_entry` flag for new exposure;
- stop-loss and take-profit constraints.

Risk-reducing exits can bypass entry restrictions that should not prevent a position from being closed.

Exception, one agent only: for the verified Agent #1 autonomous trader (`AGENT1_AUTONOMOUS_TRADER_ENABLED`, default off) and for any `autonomous_trader_v1` genome in replay, the Critic `block_entry` flag, the Critic high-risk size cap and the News `event_risk_guard` do not apply; instead the fixed `agent1-autonomous-risk-policy-v1` (≤ 1 % planned loss at the stop incl. fees and slippage, ≤ 15 % of cash per entry, ≤ 15 % position, stop 0.5–4 %, 10 % drawdown pause, PAPER only) applies on top of every other check above. See "Agent #1 Autonomous Trader v1" and `docs/agent1-autonomous-trader.md`.

### Per-agent risk (2026-10-20)

**Ändring:** De globala koloni-spärrarna (`colony_max_daily_loss_pct` och `colony_max_total_exposure_pct`) är avstängda i produktion. Varje agent har sin egen kassa, egen `max_drawdown_pct` och egen `max_position_pct`.

**Varför:** En agents förlust ska inte stoppa andra agenter. Med självständiga agenter ska varje agent hantera sin egen risk.

**Påverkar inte:** v3, forskning, Risk Guard (per agent).

Detaljer. Avstängt betyder värdet `0` för båda (`config.py:142-143`,
standard i koden); då hoppar colonyn över koloni-snapshoten helt
(`colony.py:1208-1210`, `_colony_risk_snapshot` returnerar
`NOT_EVALUATED`), så `colony_daily_loss_guard` (`risk.py:340-365`) och
`colony_total_exposure_guard` (`risk.py:631-654`) kan inte slå till.
`COLONY_MAX_TOTAL_EXPOSURE_PCT=1.0` valdes inte: den håller snapshoten
igång och avvisar fortfarande köp när kolonins summerade equity är ≤ 0.
`deploy/setup-colony-risk.sh` har `0` som standard, så en omkörning slår
inte på spärrarna igen. Produktionsvärdet ligger i
`/etc/tradingcenter/.env` (tidigare 0,10 och 0,60 enligt colony-loggen
2026-10-20) och läses av colony (riskbeslut) och API:t
(dashboardens riskrapport, `monitoring.py`), som båda måste startas om.
**Verifierat på VPS:en 2026-10-20 (release `d09157f`):** båda satta till `0`
i env-filen, colony och API omstartade 18:41:49 CEST; colony-loggen visar
inte längre `[colony] risk guard …` (loggas bara när en spärr är på) och
`agents=2` från 18:42:53 utan fel.

När exponeringstaket är på (> 0) nekar Risk Guard sedan P2 även nya köp med
`colony_exposure_price_stale` om någon öppen SPOT-position saknar pris eller
har ett pris äldre än `SPOT_VALUATION_MAX_PRICE_AGE_SECONDS` (standard 120 s);
exponeringen värderas då inte på ett gammalt pris. Stängningar påverkas inte.
Med taket 0 (produktion) är spärren inaktiv. Kontrakt:
`docs/multi-venue-inventory.md`, "Börsidentitet och proveniens (P2)".

Vad som är per agent (oförändrat): kassa (`paper_accounts`), position,
equity (uppdateras i varje agents egen cykel, `colony.py:1345`, oberoende
av koloni-inställningarna), cooldown, `max_position_pct` och
`risk_per_trade_pct` i storleken (`risk.py:438-519`). Obs: för agenter med
`risk-guard-recovery-v1` (alla fyra seed-agenter, verifierat 2026-10-20)
används genomets `max_drawdown_pct` inte; `max_drawdown_guard` gäller bara
legacy (`risk.py:387-394`). Drawdown skalar i stället storleken
(`drawdown_cap`: < 10 % → 1, < 15 % → 0,75, < 25 % → 0,5, annars 0,25,
`risk.py:107-114`), och livscykeln sätter PROBATION/DEAD
(`lifecycle_v2.py`, död vid net equity ≤ 25 % av startkapitalet).

Delade indata som finns kvar (inte förluster eller positioner hos andra
agenter): samma Intelligence-körning (Macro, News, kritikerns
`block_entry`, `ai_budget_paused` för alla), samma news-`event_risk`,
AI-kostnaden per körning delad lika mellan aktiva agenter
(`colony.py:1300-1306`), och den globala `paper_entry_pause`
(operatörsspärr, `docs/paper-entry-pause.md`). Portfolio heat och
korrelerad exponering beräknas bara när en koloni-spärr är på och har
aldrig blockerat något (`risk_guard_effect: False`).

Oberoendet är testat i `backend/tests/test_paper_score_normalization.py::test_agent_entry_is_independent_of_other_agents_losses`: med standardvärdena 0 godkänns en agents köp trots att kolonin tappat 40 % samma dag; med 0,10 avvisas samma köp med `colony_daily_loss_guard`.

Maximum holding time is deterministic:

~~~text
day   = 18 hours
swing = 72 hours
~~~

The current PAPER broker models long spot positions only:

- BUY opens or increases a long position;
- SELL reduces an existing long position;
- CLOSE closes the full long position;
- HOLD performs no trade.

Short selling, leverage, futures and derivatives must be implemented as explicit exchange capabilities rather than being faked into the current spot model.

That work is under way for OKX EEA X-Perps (`docs/okx-futures-long-short.md`; status on 2026-10-25: phases A–C done, phase D partly done, phase E not done, see that document's "Phases"). Phase B (merged as PR #421 and deployed; migration 107 applied on the VPS 2026-10-22, verified by inventory run 39838169618) adds the separate `MarketType`/`PositionSide`/`PositionEffect` model with a derived order side, migration 107 (legacy rows stay SPOT/LONG, futures symbols carry a `:XPERP` suffix and never share a row with spot), operator-owned `agent_trading_permissions` outside the genome, and a read-only OKX futures adapter. The PAPER venue still declares SPOT only and refuses FUTURES orders, so the broker behaviour listed above is unchanged.

Phase C (merged in PR #424, `0f0ec8b7`, 2026-10-22; migration 108 applied 2026-10-24; first deployed on `a154e01d` 2026-10-24, and since 2026-10-26 the workers and the watchdog run `2f0aa406`, the API and the Test-Robot units `12f1f7fb`; current releases: `docs/multi-venue-inventory.md`, section 1) adds a separate futures PAPER engine with isolated margin, funding, liquidation and a futures Risk Guard; the colony does not call it, nothing else does either, and the futures maintenance worker (`python -m app.workers.futures_paper`) is not started (its unit was installed on the VPS on 2026-10-25, disabled and inactive); P10 added its unit, setup script, `PAPER_FUTURES_WORKER_ENABLED` flag (required by `PAPER_FUTURES_EXECUTION_ENABLED`) and flag-gated watchdog (`docs/okx-futures-long-short.md`, "Worker service (P10)"). Every futures execution flag is off and no agent has a futures or SHORT permission (confirmed by the read-only inventory run 40142603807, #90, 2026-10-24 23:24Z: `PAPER_FUTURES_EXECUTION_ENABLED` and `OKX_FUTURES_*` unset, 0 `agent_trading_permissions` rows, reserved margin 0); only the futures fee rates are set (maker 0.0002, taker 0.0005, owner-approved). Its effect on the SPOT path, when an agent has futures positions: futures margin is reserved from the same `paper_accounts.cash_balance_usd`, so the Risk Guard context, protective exits and reproduction see free cash (cash − `reserved_margin_usd`) as available cash; `refresh_agent_equity` adds futures unrealized PnL at mark, subtracts `insolvency_deficit_usd`, and is skipped (previous equity kept) when a futures mark or FX is missing or stale; `colony_total_exposure_usd` includes each futures position's notional (conservative, never 0, when the mark is unusable); SPOT readers of `paper_positions` filter `market_type = 'SPOT'`. With no futures position and nothing reserved, every SPOT number is unchanged. Since P3 (`docs/multi-venue-inventory.md`, "Gemensamt kapital och skydd (P3)") there is one free-capital function for both (`app/services/paper_capital.py`, which also subtracts an unrealized futures loss); a colony SPOT entry refuses while a futures loss cannot be valued, counts futures notional on the same underlying asset toward `max_position_pct` and applies the agent's SPOT + FUTURES cap; a futures add passes the SPOT entry protections (`risk.evaluate_entry_protections`: lifecycle, colony daily loss, drawdown, cooldown, colony exposure; PROBATION and the recovery caps shrink its position cap) and Agent #1's adds are refused; the cooldown counts FUTURES fills. Since P4 a futures add also passes market-risk caps (spread, slippage against the mid, the funding rate its side pays, liquidation distance; `docs/multi-venue-inventory.md`, "Marknadsrisk på futures-ökningar (P4)"), needs a fresh order book, and its approved Risk Guard decision is stored on the order. Since P5 (migration 110) a futures OPEN needs a stop-loss, and the futures worker's own stop-loss/take-profit monitor (`run_protective_exits`, `origin = 'protective_exit'`) closes on mark before the liquidation check without flag, permission or decision; the SPOT protective exit still never acts on a futures position. Since P6 every reader of `trades`, `position_episodes` and `execution_fills` filters `market_type = 'SPOT'` or is listed as market-neutral with a reason (`backend/tests/test_market_type_readers.py`; `docs/multi-venue-inventory.md`, "Marknadstypsfilter för läsare (P6)"). Contract and the full reader list: `docs/okx-futures-long-short.md`, "Futures PAPER execution (phase C)".

## PAPER cost control

Shared Intelligence and caching reduce duplicate AI cost. A deterministic global AI spend guard is backed by `public.ai_usage`:

- configurable hourly and daily USD limits;
- a pre-call budget check for provider requests;
- automatic refusal of new provider calls after a configured cap is reached;
- fail-closed behavior when an enabled budget cannot be verified.

Provider-specific spend guards add a second layer:

- DeepSeek, Anthropic/Claude, OpenAI and Gemini have independent hourly/daily soft and hard limits; Research Critic usage is accounted under OpenAI because that is its current catalog provider;
- Anthropic spend is Claude Critic plus on-demand Advisor synthesis; DeepSeek spend combines Quant and Macro because they share the same provider;
- soft-limit crossings are warnings/observability only and do not alter provider priority, role selection, BUY/SELL/HOLD, Risk Guard or execution;
- hard-limit crossings reject only new calls to the affected provider;
- PAPER Intelligence persists an auditable local `python/budget-guard-v1` fallback for blocked calls while optional synthesis is skipped and legacy AI-chief mode falls back to HOLD.

Role-scoped provider kill switches:

~~~env
DEEPSEEK_QUANT_ENABLED=true
CLAUDE_MACRO_ENABLED=true
CLAUDE_CRITIC_ENABLED=true
OPENAI_SYNTHESIS_ENABLED=true
~~~

A disabled paid role is replaced by an auditable local `python/kill-switch-v1` output with zero provider cost. DeepSeek Quant falls back to deterministic Quant snapshots. Disabled Macro is neutral. Disabled Critic is low-risk/non-vetoing. OpenAI synthesis is simply omitted as it has no decision authority. Existing deterministic protective exits remain independent of all AI provider calls.

## Accounting

An agent's lifecycle is based on net equity, not gross trading performance.

~~~text
net_equity =
  gross_equity
  - AI costs
  - exchange fees
  - funding fees
  - slippage costs
  - direct data costs
~~~

Lifecycle thresholds:

~~~text
death        <= 25% of birth capital
reproduction >= 300% of birth capital
~~~

These lifecycle thresholds remain global across agent lineages for the current evaluation phase. Strategy diversity belongs in the genome (weights, thresholds, risk, sizing, exits and timeframe use); family-specific death/reproduction thresholds would introduce different selection pressure and make lineage comparisons harder to interpret before there is evidence to justify that change.

A child is funded from the parent's available paper capital. Reproduction does not create artificial money.

Child genomes inherit the parent strategy with bounded deterministic mutation.

**Gated reproduction (S2, `LIFECYCLE_GATED_REPRODUCTION_ENABLED`, default
`false`; `docs/self-improving-system-plan.md`, "S2. Stäng sidodörrarna").**
The mutation above also moves risk parameters (`risk_per_trade_pct`,
`max_position_pct`, `max_drawdown_pct` …) and the child trades at once,
without validation, Shadow or Promotion Gate. With the flag on, both
lifecycle paths (legacy and v1) return
`reproduction_gated_awaiting_validation` instead of cloning: the parent
keeps trading, no child is created, no cash moves, and strategy evolution
reaches PAPER only through the validated path (candidate → Challenger →
Shadow → Promotion Gate). With the flag off the behaviour is unchanged.
Turning it on changes PAPER behaviour and needs the owner's decision.
Status: **on** in production since 2026-10-27 15:30Z (owner's decision;
colony on `eb291ef0`; `docs/multi-venue-inventory.md`, "Stängda
sidodörrar: S2a och S2b").

### PAPER-kostnadsantagande (avgift och slippage)

**S2, `FEE_MODEL` (standard `legacy`):** med `FEE_MODEL=okx-fees-v1`
(ägarbeslut 2026-10-27, bara OKX-avgifter) läser PAPER inte längre
`PAPER_FEE_BPS`: kolonin, Risk Guard, skyddsorder, PAPER-utförandet, Agent
#1:s lärande, advisorn och episod-replay tar avgiften genom
`backtest_fees.paper_spot_fee`, OKX SPOT taker ur spot-profilen
(`OKX_SHADOW_TAKER_FEE_BPS`), samma värde som research tar för en
SPOT-strategi. Futures kostar `PAPER_FUTURES_TAKER_FEE_RATE`. Varje fill sparar
`fee_bps` och `fee_source`. Detaljer: `docs/multi-venue-inventory.md`,
"Avgifter per börs i backtest (P8b)". Resten av avsnittet beskriver
`legacy`.

`PAPER_FEE_BPS` och `PAPER_SLIPPAGE_BPS` gäller per sida. Avgiften läses av
kolonin, realtidsexekveringen och skyddsorder, Learning/Advisor och
PAPER-diagnostiken; slippage gäller också forskningen. Risk Guards
storleksberäkning tar också med avgiften (`risk.py`). Research candidate
validation, walk-forward-protokollen, checkpoint-fingeravtrycket,
`POST /v1/backtest/run` och Test-Robotens kostnadsuppgift läser avgiften
genom `app/services/backtest_fees.py`. För Kraken SPOT-historik returnerar den
`PAPER_FEE_BPS`, eller med `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES` (ägarens
beslut 2026-10-25, nedan) OKX FUTURES taker-avgiften
`PAPER_FUTURES_TAKER_FEE_RATE` och vägrar utan den; för OKX-historik kräver
den ett verifierat värde (`RESEARCH_OKX_SPOT_TAKER_FEE_RATE`,
`PAPER_FUTURES_TAKER_FEE_RATE`) eller vägrar (`docs/multi-venue-inventory.md`, "Avgifter per börs i backtest
(P8b)"). Aktuellt (2026-10-25, inventory #90): `PAPER_FUTURES_MAKER_FEE_RATE=0.0002`
och `PAPER_FUTURES_TAKER_FEE_RATE=0.0005` är satta (verifierade från
OKX-kontot, ägarens godkännande); `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` är
fortfarande inte satt.

| Var | Värde | Roll |
|---|---|---|
| `backend/app/config.py` (`paper_fee_bps`, `paper_slippage_bps`) | 40 / 5 bps | Fallback när miljön inte sätter något. Ska inte ändras. |
| `/etc/tradingcenter/.env` på VPS:en | 10 / 5 bps sedan 2026-10-20 | Auktoritativt. Alla tjänster läser filen via `EnvironmentFile=`. |
| `OKX_SHADOW_MAKER_FEE_BPS` / `OKX_SHADOW_TAKER_FEE_BPS` / `OKX_SHADOW_SLIPPAGE_BPS` / `OKX_SHADOW_PROFILE_VERSION` | `config.py`: 10 / 20 / 5, `okx-eea-spot-regular-2026-09-25-v1` (fallback). `.env` sedan 2026-10-20: 8 / 10 / 5, `okx-eea-spot-regular-2026-10-20-v1` | OKX-shadow-profilen, läses av `learning` när `PAPER_VENUE_SHADOW_ENABLED=true`. I OKX PAPER-läge kräver `config.py` att PAPER-värdena är lika med taker och slippage här. |

**Ändring 2026-10-20:** avgiften sänktes från 40 till 10 bps (OKX spot taker,
Regular user). Slippage är oförändrad 5 bps. Värdet lades till i `.env`
(variablerna var inte satta där tidigare, så fallbacken 40/5 gällde).
Tjänsterna `api`, `colony`, `realtime-execution`, `learning`, `research` och
`research-runner` startades om, och värdet verifierades i varje körande
process (`/proc/<pid>/environ`). Konfigurationen kontrollerades före omstarten
med koden i release `7def6fcd`; vilken release de omstartade tjänsterna körde
registrerades inte.

Följder:

- **PAPER-historiken har två kostnadsmodeller.** Trades före ändringen har
  40 bps, trades efter har 10 bps. Positioner som var öppna vid ändringen
  öppnades med 40 bps och stängs med 10 bps.
- **Forskningsresultat är bara jämförbara inom samma kostnadsmodell.**
  Avgiften ingår i checkpoint-identiteten och i det frysta
  walk-forward-protokollet. Valideringar som startar efter ändringen
  återanvänder därför inga checkpoints från före ändringen.
- **Steg 5b (`breakout_trend` A–D) är räknat med 40 bps** och är inte
  jämförbart med körningar på 10 bps.
- **Marknadsdata kommer fortfarande från Kraken (BTC/USD).** 10 bps är
  OKX-avgiften. Fram till OKX-bytet simulerar PAPER alltså OKX-avgift på
  Kraken-priser.
- **OKX PAPER-lägets kostnadskrav är uppfyllt.** Sedan shadow-profilen
  uppdaterades (nedan) är `PAPER_FEE_BPS` = `OKX_SHADOW_TAKER_FEE_BPS` = 10 och
  `PAPER_SLIPPAGE_BPS` = `OKX_SHADOW_SLIPPAGE_BPS` = 5. Ändras det ena av
  värdena senare utan det andra stoppar konfigurationskontrollen alla
  tjänster vid start i OKX-läget.

**Ändring 2026-10-20, OKX-shadow-profilen:** shadow-värdena sattes till de
OKX spot-avgifter användaren verifierat för Regular user (EEA): maker 8 bps,
taker 10 bps, slippage oförändrad 5 bps. Profilversionen bumpades till
`okx-eea-spot-regular-2026-10-20-v1`, vilket `config.py` kräver när de frysta
standardvärdena ändras. Den tidigare profilen (`okx-eea-spot-regular-2026-09-25-v1`)
angav taker 20 och maker 10; värdena lades till i `.env` eftersom nycklarna
inte var satta där, så standardvärdena gällde tidigare. Bara `learning` läser
profilen och startades om; värdena verifierades i processen
(`/proc/<pid>/environ`) på release `adf716d`, där `learning` körde. Tidigare shadow-mätningar behåller den gamla
profilversionen och blandas inte med nya. PAPER-handeln, forskningen och
checkpoint-identiteten påverkas inte, eftersom `PAPER_FEE_BPS` är oförändrat.

**Ägarens beslut 2026-10-25, forskningens avgift:** research, Research Hub
och Strategy Lab ska räkna med OKX FUTURES taker-avgiften
`PAPER_FUTURES_TAKER_FEE_RATE` = 0,0005 (5 bps per sida) på Kraken-historik,
för LONG och SHORT, i stället för `PAPER_FEE_BPS` (10 bps), eftersom PAPER och
LIVE ska handla på OKX. Det styrs av `RESEARCH_BACKTEST_FEE_MARKET`
(`kraken:SPOT` som standard, `okx:FUTURES` enligt beslutet) i `.env`.
Status: satt på VPS:en 2026-10-25 15:44:48Z (ägarens ja; `tc-env-set`, backup `/etc/tradingcenter/.env.bak-20261025-164448`); research, research-runner, research-review och API omstartade 15:44:48–15:45:12Z och verifierade (`/proc/<pid>/environ`, `backtest_fee` = 5 bps); Test-Robot-enheterna läser den vid nästa start. Slippage är oförändrad 5 bps.
Följder när den är satt:

- Avgiften ingår i checkpoint-identiteten och i walk-forward-protokollet:
  valideringar efter ändringen återanvänder inga checkpoints från före den,
  och resultat före och efter (10 resp. 5 bps) jämförs inte med varandra.
  Champion, Challengers och tidigare godkända strategier behöver valideras
  om innan de jämförs med nya resultat.
- PAPER på Kraken räknar fortfarande med `PAPER_FEE_BPS` (10 bps) tills
  OKX PAPER finns; research och PAPER har alltså olika avgifter under tiden.
- Funding finns inte i Kraken-historiken; den bekräftas med en
  OKX-validering (P8c2) innan något går vidare mot PAPER.
- Utan satt `PAPER_FUTURES_TAKER_FEE_RATE` vägrar research
  (`backtest_fee_unverified`); ingen reserv till `PAPER_FEE_BPS`.
- Kostnadsraden som AI:n får (batchanalysens förslag, `research_ai_proposals`)
  och förklaringen (`research_explain`, prompt `research-explain-v3`) skrivs av
  `backtest_fees.research_cost_text` ur samma avgift och `PAPER_SLIPPAGE_BPS`
  (med beslutet: 5 + 5 bps per sida, 0,20 % tur och retur), aldrig en hårdkodad
  siffra. Före 2026-10-26 stod där alltid 0,30 % (Kraken PAPER).

Med `stop_loss_pct` 1,8 % och `take_profit_rr` 2,0 krävs ungefär 50 %
vinnande trades för att gå jämnt ut vid 40 + 5 bps, och ungefär 39 % vid
10 + 5 bps.

## Backtesting architecture

Backtesting uses the same deterministic Quant, Risk Guard and paper execution logic as the PAPER colony wherever historical inputs exist.

Historical candles are aligned by close time. A higher-timeframe candle is never visible before it has closed.

### Replay decision semantics

Every walk-forward execution protocol freezes `replay_decision_semantics`:

- `replay-decision-semantics-v2` (new protocols, direct backtests and Research candidate validation) replays the live weighted decision through the same functions: `score_agent` with the live Python-Chief denominator, `evaluate_required_component_gate` as a BUY veto (seed contracts are enforced, so lineages that require News/Macro cannot BUY in replay) and the live `higher-timeframe-entry-filter-v1` over 4h/1d history (`required_timeframes_for_genome` now includes the filter's timeframes). Since step 5 it also applies the live `primary-timeframe-entry-filter-v1`; the News entry filter never vetoes in replay because News has no history. The Claude Critic veto is **not replayable**: it depends on an LLM output with no point-in-time history, so replay never applies it (`critic_veto=not_replayable_no_historical_llm_output`). Live order-book imbalance remains 0 in history.
- `replay-decision-semantics-v1` is the pre-alignment replay (chief reserve in the legacy denominator, no live entry vetoes, v2 required-gate score cap, RESEARCH on raw Quant). Protocols frozen before the key existed resolve to v1, so queued, in-flight and historical experiments finish and stay reproducible unchanged; their results are not comparable with v2 experiments. Research candidate checkpoints of `weighted_signal_v1` genomes carry the semantics version, so incompatible checkpoints are not reused; other strategy types keep their checkpoints.

### FAITHFUL mode

"faithful" keeps the same Quant component weight used by the live genome.

Unavailable historical components remain neutral:

~~~text
News                 = 0
Macro                = 0
Legacy chief/reserve = 0
~~~

This mode answers:

> What would this genome do if only the historically reconstructable Quant evidence were available?

It must not be treated as a full replay of the live AI strategy.

### RESEARCH mode

Under `replay-decision-semantics-v2` "research" scores a `weighted_signal_v1` genome exactly like "faithful" (genome weights, live denominator and live entry vetoes); it differs only in allowing research-only strategy types. Normalized raw multi-timeframe Quant, to study the deterministic Quant/timeframe signal in isolation, requires the explicit `research_raw_quant_score=True` opt-out, which also skips every agent veto and is therefore not agent-architecture evidence.

This mode is for:

- threshold research;
- timeframe-weight research;
- trade-frequency analysis;
- risk-setting experiments;
- rejecting weak deterministic variants before PAPER testing.

It must not be presented as the performance of the full live strategy.

### Kända begränsningar i replay

Följande skillnader mot live är kända och inte åtgärdade. Replay-resultat som
berörs ska redovisas med begränsningen.

- **Orderbokens obalans är 0 i historiken.** `historical_candles` saknar
  orderboksdata, så replay anropar Quant med `order_book_imbalance=0.0`
  (`backtest.py`). I live bidrar orderbokstermen med upp till ±0,2 till varje
  tidsrams Quant-score (`clip(imbalance)/5` i `quant.py`), och
  `order_book_imbalance` är en uttalad indikator i `breakout_trend`-profilen
  (`momentum-day`). `breakout_trend`-resultat i replay är därför **inte
  jämförbara med live på orderbokstermen**. Termen går inte att rekonstruera
  förrän historisk orderboksdata finns. Detsamma gäller i mindre grad alla
  genom som läser Quant-scoren.
- **`breakout_trend` replayas med `stop_loss_pct`, inte ATR-stopp.** Profilens
  stoppmodell (ATR×1,5/2,0/2,5 på 5m eller breakout-struktur) finns inte i
  genomet. Walk-forward-körningar av `breakout_trend` använder genomets fasta
  `stop_loss_pct` och `take_profit_rr`. Resultatet är därför en **förenklad
  variant av profilen, inte profilen själv**. Se gapet
  `MISSING_ATR_STOP_IN_GENOME` under "Agent strategy" → "Registrerade gap".
- **Profilens entry-gate körs inte i walk-forward.** `_momentum_gate`
  (`agent_strategy_research_gates.py`) anropas i dag bara från
  `scripts/analyze_structure_risk_reward.py --agent-strategy-profile`.
  Walk-forward-runnern och candidate validation har ingen koppling till
  profilgaterna. En walk-forward-körning av `breakout_trend` kräver därför att
  gaten först uttrycks som kandidat (till exempel `research_rule_spec_v1` eller
  `research_entry_gate_spec`). Det är ett separat beslut.

### Diagnostics

Backtest output includes:

- min/max/mean Quant score;
- min/max/mean strategy score;
- entry/exit threshold;
- entry/exit signal counts;
- closest gap to entry/exit threshold;
- fees;
- slippage;
- assumed AI cost;
- drawdown;
- wins/losses;
- evaluated steps.

This is deliberately more useful than merely reporting "0 trades" and then changing thresholds blindly.

## Historical research dataset

A separate `public.historical_candles` table keeps research archives isolated from live market data.

OKX history (P7, migration 111) lives in its own tables, `venue_historical_candles` (SPOT trade; FUTURES trade, mark and index candles, in the instrument's own price currency) and `venue_funding_history`, filled only by `backend/scripts/import_okx_history.py` (dry-run by default, more than 31 days only with `--long-range-approved`). `historical_candles` and every Kraken research checkpoint are unchanged: `validation_checkpoint_fingerprint` adds `market.history_source` only for a non-Kraken history. Historical (2026-10-24): migration 111 applied, no OKX history imported. Current (2026-10-25): the owner-approved import is done (BTC and ETH X-Perps trade 60m and 240m and mark 60m from 2026-04-01, funding from 2026-07-20 08:00Z, 290 rows each; 0 gaps). The P8c1 futures backtest engine (`app/services/futures_backtest.py`, PR #450) reads no database itself; only the manual futures validation script of P8c2 (`backend/scripts/validate_futures_candidate.py`, PR #451 with follow-ups #453 and #454; a manual script, not a deployed service, run manually twice on 2026-10-25, gate not passed) reads these tables; Kraken candidate validation does not. Contract: `docs/multi-venue-inventory.md`, "OKX-historik (P7)".

Current Kraken coverage:

~~~text
BTC/USD
  1m:   2019-01-01 → 2026-06-30   3,832,190 rows
  5m:   2019-01-01 → 2026-06-30   787,108 rows
  15m:  2019-01-01 → 2026-06-30   262,576 rows
  60m:  2019-01-01 → 2026-06-30    65,681 rows
  240m: 2019-01-01 → 2026-06-30    16,426 rows
  1d:   2019-01-01 → 2026-06-30     2,738 rows

ETH/USD
  1m:   2019-01-01 → 2026-06-30   3,519,254 rows
  5m:   2019-01-01 → 2026-06-30   783,552 rows
  15m:  2019-01-01 → 2026-06-30   262,536 rows
  60m:  2019-01-01 → 2026-06-30    65,679 rows
  240m: 2019-01-01 → 2026-06-30    16,425 rows
  1d:   2019-01-01 → 2026-06-30     2,738 rows
~~~

The 2019-2026 archive now includes 1m/5m/15m/60m/4h/1d for BTC/USD and ETH/USD. The 1m series is Kraken-sparse rather than a synthetic every-minute grid and is used for short-horizon confirmation, protective-exit replay and path diagnostics. A consistency query confirmed that every stored 5m candle has at least one corresponding 1m candle within its five-minute interval.

**XRP/USD and DOGE/USD archive support and verified data (2026-10-20):**
`import_kraken_full_history.py` now accepts these two additional symbols
through the same parser, storage factory, PostgreSQL upsert, six native
intervals (1/5/15/60/240/1440m), and the same 2019-01-01 to
2026-07-01 UTC filter as BTC/ETH. Kraken pair identifiers are defined
once in `app.services.market_data.kraken.KRAKEN_PAIRS` (`XRPUSD`,
`XDGUSD`); archive import additionally accepts the `DOGEUSD` filename
alias, rejecting ambiguous duplicates. The command validates SHA-256,
all requested members, and optional `--dry-run` before constructing the
repository or modifying the database. Writes are `exchange=kraken`,
keyed by `(exchange,symbol,interval_minutes,open_time)`, and safe to
retry as upserts. A missing archival candle is **not** synthesized.
The dates specify the shared research window, not equal market listing
dates or guaranteed data continuity.

**VPS research-database import verified 2026-10-20** with
`~/tc-research` checkout SHA `f88f9d1a` and SHA-256-verified Kraken
full-2026Q2 archive. The existing `public.historical_candles` table
contains twelve confirmed `exchange=kraken` series (COUNT/MIN/MAX audit):

| Interval (minutes) | XRP/USD | DOGE/USD |
| --- | ---: | ---: |
| 1 | 2,718,558 | 2,074,708 |
| 5 | 747,843 | 579,716 |
| 15 | 261,546 | 206,163 |
| 60 | 65,676 | 54,576 |
| 240 | 16,425 | 14,190 |
| 1440 | 2,738 | 2,386 |
| **Total candles** | **3,812,786** | **2,931,739** |

XRP covers 2019-01-01 through 2026-06-30 UTC; DOGE covers
2019-12-19 through 2026-06-30 UTC. Minute coverage is trade-sparse;
a missing historical minute is not reconstructed.

**Historical replay + result persistence verified 2026-10-20:** The
existing `scripts/run_historical_backtest.py` completed separate one-day
`momentum-day`, `research` mode runs for both symbols and persisted
them in PostgreSQL `public.backtest_runs`. SQL confirmed XRP run
`3e973171-b529-4127-9a58-cf540b7d2ba0`
(2 trades, 0 wins, return -0.17731015%, drawdown 0.17731015%)
and DOGE run `16c5bf2b-bb93-429b-af7b-b61296be8003`
(2 trades, 1 win, return -0.01615679%, drawdown 0.11403012%).
This is a **bounded plumbing/persistence smoke test**, not evidence of
profitable strategies or broad historical strategy validation.
The single-symbol historical backtest and walk-forward benchmark accept
`--symbol XRP/USD` or `--symbol DOGE/USD`, using the existing repositories. Default research
candidate validation still takes `MARKET_DATA_SYMBOLS` from runtime,
which must **not** be expanded for this archival task. No runtime
market-data collection, PAPER signal, Risk Guard, LIVE authority, worker
deployment, schema migration or Vercel change is activated. See README
"XRP/USD and DOGE/USD research archive" for the operator command.


A separate `public.historical_market_structure` cache stores deterministic absolute support/resistance zones. The default precompute scope is 15m/60m/4h/1d with 120 closed candles of point-in-time context. The cache is resume-safe and versioned by algorithm/history length. It deliberately does not persist `distance_pct`; support/resistance side and distance are recalculated against the actual decision price.

Kraken OHLCVT archives do not contain historical order books or VWAP. Historical research therefore:

- uses order-book imbalance = 0 when historical order-book state is unavailable;
- uses the marked OHLC-derived VWAP proxy;
- does not reconstruct old News/Macro/Chief outputs;
- uses the imported 1m history for short-horizon confirmation and protective-exit/path replay; no synthetic candles are inserted for Kraken intervals with no recorded 1m candle;
- never pretends unavailable historical AI context existed.

## Current status

### Implemented foundation

The repository now contains the complete controlled path from source research to guarded PAPER execution:

- authenticated Next.js/Vercel observability with protected FastAPI APIs;
- selectable Supabase REST / PostgreSQL application-data backend with Supabase Auth kept separate;
- BTC/USD and ETH/USD market ingestion, deterministic Quant, support/resistance and Market Regime v2;
- Python-chief decision authority, deterministic Risk Guard, PAPER broker, lifecycle and cost accounting;
- Post-Trade Learning, forward outcome labels and AI-shadow evaluation;
- multimodal Research Learning for video, YouTube, image and text sources, and whole text-PDF / DRM-free EPUB books as `document` sources (see "Research source uploads");
- deterministic Feature Builder / Feature Engine v2 with source-grounded stateful history specs;
- purged/embargoed walk-forward evaluation, checkpoints/resume and isolated Research Runner;
- Historical Validation, Evidence Policy v1, immutable Strategy Versions, Challenger Registry, PAPER Shadow and Promotion Gate v2;
- Champion PAPER Activation v1 with append-only authority state;
- PAPER Feature History runtime with exact ACTIVE Strategy Version binding, finalized input provenance, append-only per-decision audit and deterministic fingerprints;
- focused Stateful Champion PAPER E2E proving source-grounded stateful history -> ACTIVE Champion -> Feature History Provider -> Activation Gate -> unchanged Risk Guard -> PAPER execution without future-candle access;
- realtime PAPER protective exits over Kraken WebSocket quotes;
- lifecycle-policy-v1 / risk-guard-recovery-v1 implemented as an opt-in pair;
- AI Contamination Probe v1 and the existing entry/exit diagnostic research stack.

The completed Stateful Champion Feature History work is no longer backlog.

### Current authority boundaries

- Research, Historical Validation, Evidence Policy, Challenger and PAPER Shadow do not grant execution authority.
- Promotion Gate v2 may change Champion registry provenance but does not activate trading by itself.
- Champion PAPER activation remains explicit and operator-controlled; repository defaults keep Champion execution disabled.
- Existing production agents remain on legacy lifecycle/risk policy until explicitly migrated.
- Automatic rollback execution is not implemented.
- Regime-controlled Champion routing is deferred.
- LIVE exchange execution is not implemented.

### Provenance migration history

The duplicate historical `045_*` filenames are intentionally frozen rather
than renamed or rewritten. Runtime provenance is already canonical on
`public.finalized_candle_versions`.

Migration `046_provenance_canonicalization.sql` completes the compatibility
bridge:

- `public.finalized_feature_history_candles` remains append-only legacy
  history and is not a runtime source;
- every legacy candle fingerprint is mapped to a canonical
  `finalized_candle_versions.id`;
- old `paper_feature_history_audits` rows remain immutable;
- legacy audit fingerprints are verified against the mapping before the
  transaction may commit;
- no PAPER, Risk Guard, Champion or LIVE behavior changes.

### Evidence state

The historical diagnostic branches remain research-only. The frozen Profit Protection `+1.0% activation / 0.5% trail` hypothesis is `RULE_TESTED_NOT_BENEFICIAL` and closed for this research cycle.

Evidence Policy must remain `NOT_ENOUGH_EVIDENCE` until genuinely independent, non-overlapping same-symbol replication plus cross-symbol confirmation exists. Promotion thresholds must not be tuned to one historical run.

### Deferred research

The following remain deliberately deferred unless explicitly selected as a new research cycle:

- point-in-time signal replay for `LATE_ENTRY`;
- reranking remaining entry-failure families and one new frozen single-rule counterfactual;
- Replay Take-Profit Historical Adapter;
- additional staged-entry/scale-in policy changes beyond current bounded `entry_cash_pct`;
- regime-controlled Champion activation;
- local ML/meta-labeling until materially more forward labeled data exists.

No deferred item grants PAPER, Champion, promotion or LIVE authority automatically.


## Research strategy family: trend-pullback

`trend-pullback-v1` is implemented as a separate registered strategy, not a renamed or mutated `momentum-day` genome. It is marked `research_only=true`, so the PAPER colony returns HOLD if a research-only genome is ever supplied accidentally.

Deterministic hierarchy:

~~~text
4h / 1d
  both must grant higher-timeframe trend permission
        ↓
15m / 60m
  at least one strong support close to decision price
        ↓
5m / 15m
  both must have sufficient room to nearest resistance
        ↓
1m / 5m
  bounce confirmation on both short timeframes
        ↓
candidate BUY
~~~

The v1 registry configuration starts with intentionally round, untuned research parameters:

~~~text
higher-timeframe minimum score       +0.05
higher-timeframe exit invalidation   both <= -0.10
strong support minimum strength      70 / 100
maximum support distance             1.00%
minimum 5m + 15m resistance room     1.00%
bounce confirmation                  >=2 on 1m, >=1 on 5m, >=3 total
~~~

The bounce checks are positive momentum and MACD histogram on 1m/5m plus a 1m close above VWAP. These values are hypotheses to validate, not claims of edge.

The evaluator combines the absolute level sets, reclassifies each zone as support or resistance against the actual decision price, and recalculates distance there. It does not trust the old timeframe-relative side or `distance_pct`.

Historical research now has a direct `historical_market_structure` cache adapter. It overlays persisted zones only when the cache row matches the prepared snapshot's exact source candle open time, expected algorithm version and history length. The adapter checks that the source candle was fully closed before the decision timestamp. In `prefer` mode a miss leaves the existing candle-computed point-in-time structure untouched; in `require` mode a miss aborts the run. This prevents a nearby older cache row from silently becoming future/stale evidence.

The registry separates **scoring timeframes** from **required context timeframes**. Trend-pullback keeps 1m/5m/15m/60m as weighted diagnostic timeframes while 4h/1d are required strategy context. Historical backtests therefore prepare all six timeframes without silently adding 4h/1d to the legacy weighted Quant score.

Because the first execution scope is long spot only, v1 emits BUY only after every entry gate passes, HOLD otherwise, and a SELL/close signal only when both 4h and 1d are materially bearish. Fixed deterministic Risk Guard, stop loss, take profit and maximum holding time remain downstream. No AI output is required for this research strategy.

## Walk-forward evaluation contract

The deterministic walk-forward layer is intentionally separated from strategy logic.

~~~text
rolling training partition
        |
      purge
        |
        v
frozen out-of-sample test
        |
   strategy result
   buy-and-hold
   SMA trend baseline
        |
      embargo
        |
        v
next chronological partition
~~~

The current v1 does not fit or mutate strategy parameters on the training partition. That partition is reserved for future candidate selection. This means current results are fixed-strategy rolling out-of-sample measurements, not an optimized walk-forward training claim.

Benchmark rules are fixed before results are inspected:

- buy-and-hold enters at the first test bar open and liquidates at the last closed test bar;
- round-trip fee and slippage assumptions are applied;
- the SMA baseline is long/flat;
- its decision for a bar is based only on closes from earlier bars;
- any transition executes at the current bar open;
- regime labels are retrospective reporting metadata and never become strategy inputs;
- the point-in-time realized-volatility states of Volatility Intelligence v1 (`docs/research-robustness.md`) are a separate, non-retrospective analysis of stored trades; they are not strategy inputs either;
- high-volatility labels require at least four test windows and use the top quartile of observed test-window volatility.

The framework reports per-window results, compound/mean returns, positive-window counts, worst drawdown, trade totals, strategy-minus-benchmark paired deltas and regime-grouped summaries. Correlated windows and symbols must still not be treated as statistically independent evidence.

Monte Carlo Stress Testing v1 (`docs/research-robustness.md`) resamples the stored trades of these windows offline, keeping each window's capital, period and trade count. Its simulated paths are not new trades, independent evidence or additional out-of-sample windows.

### Missing symbol handling

**Status:** Åtgärdad 2026-10-20 (`MISSING_SYMBOL_PASSES_ELIGIBILITY`,
`DIAGNOSE_CRASHES_WITHOUT_HISTORY`). Driftsatt samma dag på
`tradingcenter-research` och `tradingcenter-research-runner` (release
`1305bc1`, verifierat på VPS:en: aktiva, inga omstarter, inga fel i
journalen).

**Regel:** Om en symbol i `MARKET_DATA_SYMBOLS` saknar historik
(`per_symbol[symbol].status == "insufficient_history"`, alltså inga candles
för någon av valideringens tidsramar) ska `challenger_eligibility` faila med
`reason = missing_history_for_symbol` och lista symbolerna i
`missing_history_symbols`. Det gäller alla versioner (`v1`, `v2` och
senare): kontrollen ligger i `challenger_eligibility()` efter versionens egen
bedömning. Versionens `checks`, `paths` och `risk_adjusted_checks` är
oförändrade; bara `eligible` och `reason` stängs. Valideringen blir
`rejected` med `rejection_reason = missing_history_for_symbol`. Undantag:
symboler som är "carried over" från en tidigare körning räknas som giltiga;
de tas bara med när de har walk-forward-fönster, så de kan aldrig ha
`insufficient_history`.

**Diagnose:** `diagnose` returnerar för en sådan symbol
`{"symbol", "status": "no_history", "reason": "insufficient_history",
"windows": 0, "trades": 0}` under `no_history` i stället för att krascha
(`KeyError: 'history_end'`), och diagnostiserar bara symbolerna som har
historik.

**Varför:** Tidigare kunde en körning rapportera "validated" trots att den
efterfrågade symbolen aldrig testades. Det gjorde att XRP/DOGE-körningen såg
ut som en validering, men saknade data. **Observerat på VPS:en 2026-10-20**
(valideringskod som i release `af57b86`): trendföljning v3 med
`MARKET_DATA_SYMBOLS=XRP/USD` respektive `DOGE/USD` gav `status=validated`
med 0 fönster, enbart från BTC/USD- och ETH/USD-resultaten som togs med;
`historical_candles` hade inga XRP- eller DOGE-rader.

**Påverkar inte:** `paper_shadow`, Promotion Gate, PAPER, Risk Guard, LIVE.
Sparade sammanfattningar räknas inte om. Trendföljning v3 (BTC/USD och
ETH/USD) förblir `validated`. Autonom parameterevolution och
förälder–barn-jämförelsen skickar bara poster med walk-forward-resultat och
påverkas inte.

**Kvar, inte åtgärdat:** en symbol som har candles men för kort historik
för ett enda fönster får `status = insufficient_walk_forward_history` och
ignoreras fortfarande av `challenger_eligibility`. `baseline` i
`run_breakout_trend_candidates.py` läser `history_start`/`history_end` utan
kontroll och kraschar på en symbol utan historik. Båda kräver eget beslut.

### Research history window (`research_history_candles`)

Each replay Quant snapshot is computed from the last `history_candles` closed candles per timeframe. The execution protocol freezes that value, and by default it equals the runtime `QUANT_HISTORY_CANDLES` (120). At 120 candles `ema_200_warmup_complete` is always false, so EMA200-dependent research can never pass a warm-up gate through the standard protocol. A genome may set the research-only field `research_history_candles` (an integer from the runtime value up to 1000; anything else is rejected as `invalid_research_history_candles`). `build_walk_forward_execution_protocol(settings, genome=...)` freezes it, candidate validation uses it for warm-up loading, preflight and every window, and the checkpoint identity records the effective value. Genomes without the field keep byte-identical protocols and checkpoints. `execute_walk_forward` fails closed when a genome's override does not match the frozen protocol. The window changes only how much closed history precedes each test bar; window count, purge and embargo are unchanged (24 windows for 2019-01-01 -> 2026-06-30 with 365/90-day train/test). LIVE ignores the field. PAPER and PAPER Shadow (since 2026-10-20, `paper-research-history-v1`, decision to run trend-following v3 as validated) honour it for `research_rule_spec_v1` genomes only: each colony cycle, and each Shadow observation as of its Intelligence run, recomputes the genome's required timeframes with `compute_quant_snapshot` on the last `research_history_candles` closed candles from `market_candles` (`app/services/research_history_runtime.py`); every other genome and timeframe keeps the runtime snapshot (`QUANT_HISTORY_CANDLES`). With fewer stored candles it first bootstraps them from the market-data adapter, as the quant worker does for its own window; if they are still short, the runtime snapshot stays for that timeframe, so entries that need the warm-up stay blocked while exit rules still evaluate. The colony also uses these snapshots for the ATR entry plan and the ATR trail. Differences from replay: the live order-book imbalance instead of 0, and `market_candles` instead of `historical_candles`.

`breakout_trend` (`momentum-day` profile) uses 240: EMA200 then completes its warm-up flag (>= 200 candles) at every step. Numerically, the EMA seed still carries about 9% weight at 240 candles (0.7% at 500); Indicator Stability evaluates EMA200 only from 500 candles.

### Research decision cadence (`research_evaluation_interval_minutes`)

Replay decides at every `evaluation_interval_minutes`. The execution protocol freezes that value, and by default it equals the runtime `INTELLIGENCE_POLL_SECONDS // 60` (15). A 5m rule is then evaluated only on the 5m candle that closes on a quarter hour, so two of three 5m signals are never tested. A genome may set the research-only field `research_evaluation_interval_minutes` (an integer from 1 up to the runtime value, so it can only lower the cadence; anything else is rejected as `invalid_research_evaluation_interval`). It is resolved exactly like `research_history_candles`: `build_walk_forward_execution_protocol(settings, genome=...)` freezes it, candidate validation uses it for the preflight and every window, the checkpoint identity records the effective value, and `execute_walk_forward` fails closed when a genome's override does not match the frozen protocol. Genomes without the field (all weighted seeds) keep byte-identical protocols and checkpoints. PAPER/LIVE ignore the field and keep the runtime poll. A 5-minute cadence triples the decision points per 90-day window (about 25,900 instead of 8,640) and the replay time with it.

### Research exit policy and ATR entry risk (`research_exit_policy`, `research_entry_risk`)

Status (2026-10-20): in code; trend-following v3 is validated with both.
Two genome fields let a candidate replace the fixed percent exits of the
short tests. PAPER executes `research_entry_risk` and the ATR chandelier
shape of `research_exit_policy` for `research_rule_spec_v1` Champions (see
the PAPER bullets below); any other exit policy is refused at PAPER
activation. Risk Guard itself reads neither genome field
(`tests/test_research_exit_and_entry_risk.py`).

- `research_exit_policy`: `{"policy_version": "profit-protection-trailing-v1",
  "activation_pct": <0..1>, "trail_pct": <0..1>}`. The backtest engine's
  trailing exit (`research_trailing_stop_exit`): once a prior closed base
  candle's high is `activation_pct` above the entry, the position exits when a
  low touches `trail_pct` below the high-water mark. Stop, target and max hold
  still apply; the earliest trigger wins.
- `research_entry_risk`: `{"policy_version": "atr-entry-risk-v1",
  "atr_timeframe_minutes": <int>, "atr_multiple": <number>, "take_profit_rr":
  <number or null>}`. At entry the stop is `atr_multiple × ATR(14)` of that
  timeframe's snapshot below the price (`build_atr_entry_risk_plan`), and the
  Risk Guard sizing in replay uses that distance instead of `stop_loss_pct`.
  `take_profit_rr` null means no fixed target: the trade exits on the stop, the
  trailing policy, a rule exit or the maximum hold. An entry without an ATR
  value is rejected (`missing_atr_for_dynamic_stop`), never sized blind.

- Rule exits are not part of `research_exit_policy`. A
  `research_rule_spec_v1` genome's `exit_rules` produce a strategy SELL
  (evaluated before entry rules on closed candles only), and replay records
  that close as `signal_exit`; the label is the fallback for every full close
  without a forced reason (stop, target, trail, breakeven, max hold, end of
  backtest). Stop, trail and max hold still run alongside; the earliest
  trigger wins. Trend-following v3's `daily_close_below_ema200` is such a rule.
- `research_max_hold_minutes` (added 2026-10-20): an integer from 1 to 129600
  (90 days) that replaces the `trading_style` hold limit (swing 4320, day
  1080) in research replay. `run_multitimeframe_backtest` rejects the field
  outside `BacktestMode.RESEARCH`, candidate validation rejects invalid
  values (`invalid_research_max_hold_minutes`), and the result echoes the
  effective `max_hold_minutes`. PAPER (since 2026-10-20, decision to run
  trend-following v3's validated exits): Champion activation of a
  `research_rule_spec_v1` genome writes the field to
  `agents.max_holding_minutes` (`champion_max_holding_minutes` in
  `paper_activation.py`), so `paper_positions.max_exit_at` and the existing
  protective `maximum_holding_time_exit` enforce it. Positions opened before
  an activation keep their frozen `max_exit_at`. On any other strategy type
  the field makes activation fail (`research_max_hold_minutes_not_paper_supported`),
  an invalid value too (`invalid_research_max_hold_minutes`). Genomes
  without the field keep the genome's `max_holding_minutes` or the style
  default, as before. Seed agents are unchanged.
- PAPER `research_exit_policy` (2026-10-20, step three of the same
  decision, `paper-research-atr-trail-v1`, migration
  `088_paper_research_atr_trail.sql`): PAPER runs exactly one shape, a
  `research-exit-policy-v2` with only `atr_trail` (trend-following v3),
  since 2026-10-24 (operator decision, `paper-research-atr-trail-v2`, no
  migration) optionally with `activation_r` (multi-factor 4h A: 3 ATR after
  +1R). With `activation_r` the trail starts only once the high water is
  `activation_r` × R above the entry, R = entry (`average_entry_price_usd`)
  − initial stop, exactly replay's rule (`_scan_research_exit_v2`); until
  then the high water is recorded and the initial stop stays. Before the
  trail starts the stored stop is still the initial one, and once it ran
  (`stop_source = 'atr_trail'`) it stays active, so no new column is needed
  (`paper_research_exits.research_trail_active`). Without a valid R it never
  starts. Parity test: `test_paper_and_replay_move_the_stop_identically_with_activation_r`;
  PostgreSQL: `test_colony_starts_an_activation_r_trail_only_after_one_r`.
  Every colony cycle,
  `_update_research_trailing_stops` ratchets the open position's
  `paper_positions.stop_loss_price_usd` to the highest high of base
  candles (the strategy's lowest timeframe, 1440 for v3) that closed after
  the position opened, minus `atr_multiple` × ATR(14) of `atr_timeframe` from
  the cycle's quant snapshot (`raise_research_atr_trailing_stop`, one
  transaction with a row lock). The stop only rises; without ATR it stays.
  `research_high_water_usd` and `stop_source = 'atr_trail'` record the
  state, and the realtime worker and the colony fallback enforce the stored
  stop as before, exiting as `research_atr_trailing_stop_exit` once the
  trail has raised it (`stop_loss_exit` before). Differences from replay,
  which checks closed base-candle lows and fills at `min(stop, open)`: PAPER
  triggers on the live bid and fills at the bid, and a base candle that
  opened before an intraday entry but closed after it counts toward the
  high water (replay enters at a candle close, so it has no such candle).
  Breakeven and the v1 percent trail are
  refused at activation, and so are partial exits while
  `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` is off (next item)
  (`research_exit_policy_not_paper_supported:<key>`,
  `research_exit_policy_version_not_paper_supported`); before 2026-10-20 the
  research fields were silently ignored, so a Champion would have traded
  different exits than were validated. The new exit reason is not one of
  the reasons the loss-path analyzer tags; it counts as other.
- PAPER partial exit (owner decision 2026-10-26, `paper-research-partial-exit-v1`,
  migration `115_paper_research_partial_exit.sql`, applied on the VPS
  2026-10-26 16:23Z, flag `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED`, off by
  default; deployed in `aed331d4` and enabled in production on 2026-10-26 at
  17:26Z for the API, colony and realtime-execution by the owner's decision): with the flag on,
  PAPER also runs a `research-exit-policy-v2` whose `atr_trail` is
  accompanied by a `partial_exit` (`trigger_r`, `fraction`), the shape of
  Multi-factor A 4h partial (#364: 50 % at +1.5R, 3 ATR trail after +1R).
  At the BUY the colony's entry plan (`paper_entry_risk_plan`) carries the
  partial exit into Risk Guard's audit snapshot, and `apply_fill` stores the
  trigger, entry (`average_entry_price_usd`) + `trigger_r` × (entry −
  initial stop), in `paper_positions.research_partial_exit_price_usd`:
  replay's `r_unit`, fixed at entry because the trail later overwrites the
  initial stop. No valid R, no trigger (replay then never scales out). The
  realtime worker copies the trigger onto its cached position rows
  (`attach_research_partial_exit_state`); when the live bid reaches it and
  no stop, take-profit or maximum hold is due first (replay's order),
  `execute_paper_protective_exit` re-reads the state and sells `fraction`
  of the position through Risk Guard (`evaluate_risk(...,
  forced_exit_fraction=...)`: action SELL, notional = quantity × fraction ×
  SELL fill price, so exactly that quantity is sold) as
  `research_partial_exit`; the colony fallback does the same. `apply_fill`
  sets `research_partial_exit_at` in the same transaction and refuses a
  second scale-out per position episode (`Stale research partial exit:
  already taken`, the fill rolls back). The rest keeps its entry price,
  stop, trail and maximum hold. Differences from replay, which scales out
  at the trigger when a closed base candle's high reaches it: PAPER sells on
  the live bid and fills at the bid with PAPER slippage. The columns are
  read and written only while the flag is on, so apply migration 115 before
  enabling it, and set the flag for the API and the workers alike (the
  Strategy Lab label and the activation check read it). Other exit
  mechanisms stay refused. Tests: `backend/tests/test_paper_research_partial_exit.py`.
- No add-ons (2026-10-20, separate decision): Risk Guard rejects a BUY from
  a `research_rule_spec_v1` genome carrying any of `research_entry_risk`,
  `research_exit_policy` or `research_max_hold_minutes` while a position is
  open (`research_rule_spec_position_open`). Replay enters only when flat,
  and an add-on would size like a new entry (v3: up to `max_position_pct`
  0.5 instead of ~13 %) and overwrite the ratcheted stop. Other genomes keep
  PAPER's previous add-on behaviour.
- PAPER `research_entry_risk` (2026-10-20, step two of the same decision,
  `paper-research-entry-risk-v1`): for every BUY of a `research_rule_spec_v1`
  genome with the field, the colony builds the replay plan
  (`build_research_entry_risk_plan`, via
  `paper_research_exits.paper_entry_risk_plan`) from the cycle's quant
  snapshots (`quant_context[symbol][<atr_timeframe>]["atr_14"]`, the same
  field replay reads) and passes it on `RiskContext.entry_risk_plan`. Risk
  Guard then sizes on the plan's `stop_loss_pct`, sets the stop at
  `price × (1 − stop_loss_pct)` (= price − `atr_multiple` × ATR) and no
  take-profit when the plan has no `take_profit_rr`; both are persisted on
  `paper_positions` and enforced by the existing protective exit. The plan
  is recorded in the risk evaluation's audit snapshot. An unapproved plan
  rejects the entry with its reason (`missing_atr_for_dynamic_stop`,
  `invalid_atr_stop_distance`, `invalid_research_entry_risk`); on any other
  strategy type the field is refused at activation and at entry
  (`research_entry_risk_not_paper_supported`). The 1440 snapshot has no
  separate freshness check: the quant worker recomputes it every minute from
  closed daily candles only (`compute_quant_snapshot` drops candles with
  `open_time > now − interval`), as for every analysis timeframe. Replay
  passes no plan on the context (it applies its plan to the genome), so
  replay results are unchanged.

Both are resolved from the genome by `strategy_registry` (`normalize_research_
exit_policy`, `normalize_research_entry_risk`; unknown keys, wrong versions or
out-of-range values raise). Candidate validation rejects invalid specs
(`invalid_research_exit_policy`, `invalid_research_entry_risk`) and passes
the frozen values into the preflight and every window, parallel and serial.
`execute_walk_forward` accepts them as arguments too, but the genome's value
is authoritative and a differing argument fails closed; the frozen values are
carried in the window payload and the run summary. The ATR timeframe is part
of `required_timeframes_for_genome`, so its candles are loaded, and both fields
are in the genome and therefore in the checkpoint identity. Genomes without
the fields keep byte-identical protocols, checkpoints and replays.

#### `research-exit-policy-v2`: scale-out, move-to-breakeven, ATR trailing

Status (2026-10-20): in code, not used by any candidate yet, no validation
run. A second policy version for `research_exit_policy`; v1 keeps its exact
validation and replay path. Research replay only: PAPER/LIVE, Risk Guard and
every non-research strategy type ignore it.

```json
{"policy_version": "research-exit-policy-v2",
 "partial_exit": {"trigger_r": 1.0, "fraction": 0.5},
 "breakeven":    {"trigger_r": 1.0, "offset_r": 0.1},
 "atr_trail":    {"atr_multiple": 2.0, "atr_timeframe": 15},
 "activation_pct": 0.01, "trail_pct": 0.01}
```

Every block is optional, at least one must be present. An absent block turns
the mechanism off; a present block with a missing or out-of-range value
raises (fail closed) instead of being skipped. `offset_r` defaults to 0 and
must be below `trigger_r`; `fraction` is strictly between 0 and 1;
`activation_pct`/`trail_pct` (percent trail) must be set together. When
`atr_trail` is present it replaces the percent trail.

**R.** One R is `entry fill price − initial stop` (the ATR stop from
`research_entry_risk` or the genome's `stop_loss_pct` stop). Without a valid
initial stop below the entry, scale-out and breakeven stay off for that
trade; the ATR trail still runs.

**Order per closed base candle** (`_scan_research_exit_v2`): (1) the
effective stop known from earlier candles, which is the highest of initial,
breakeven and trail stop, exits the whole position at `min(stop, open)`;
(2) the fixed take-profit, if any; (3) scale-out at `entry + trigger_r × R`;
(4) breakeven moves the stop to `entry + offset_r × R`; (5) the high-water mark
updates and the trail stop is recomputed. A stop raised in a candle applies
from the next candle, so a candle never stops itself out on its own high, and
the stop only ever rises. Stop before target stays the conservative tie
break. Exit reasons: `stop_loss_exit`, `research_breakeven_stop_exit`,
`research_trailing_stop_exit`, `research_atr_trailing_stop_exit`,
`take_profit_exit`.

**Scale-out** reuses the engine's existing partial-SELL accounting: a SELL
fill of `fraction × quantity` at the trigger price (fee and slippage
applied) updates cash and position and accumulates `partial_exit_*` on the
open trade, so the round trip stays one `trade_audit` record whose exit price
is the quantity-weighted blend and whose net P&L is the cash difference. The
scan then resumes after the trigger candle for the rest of the position. A
scale-out is deferred while a liquidity-limited order is still pending, and
it is not itself limited by candle volume (its size is at most the
already-filled position).

**ATR trail** is `high since entry − atr_multiple × ATR(14)` of
`atr_timeframe`. Optional `activation_r` (positive) delays it until the high
since entry is `activation_r × R` above the entry; until then the initial or
breakeven stop applies, and without a valid R it never starts. Without
`activation_r` the trail runs from the first candle (mean_reversion v4 showed
that this effectively replaces a wider initial stop). The ATR used for candles after an evaluation is the snapshot
value as of that evaluation (the entry snapshot for the first scan), so no
future candle informs it. The timeframe is in `required_timeframes_for_genome`.

**Audit.** Each trade record carries `research_exit_events`: `partial_exit`
(`partial_exit_r`, `partial_exit_fraction`, `partial_exit_price`, fill and
remaining quantity), `breakeven` (`breakeven_triggered_at_r`,
`breakeven_stop_price`, `stop_raised`) and every `atr_trail_update`
(`atr_trail_stop_price`, high-water mark, ATR). The run result adds
`research_exit_v2_counts`. Both keys exist only for a v2 policy.

**Unchanged, proven.** A full-result SHA-256 of `run_multitimeframe_backtest`
on the same candles was identical before and after the change for all five
seed genomes (FAITHFUL and RESEARCH) and for a `research_rule_spec_v1`
candidate without policy, with the v1 trailing policy, with ATR entry risk and
with both. The agent-score baselines (`agent_score_v2`–`v5`) are unaffected
because exits are not part of the score, so no new baseline was needed. Tests:
`tests/test_research_exit_policy_v2.py` (hand-derived candle paths).

## Roadmap

The remaining work is intentionally shorter than the historical roadmap. Completed research/build phases have been removed from this section.

### 1. Accumulate independent forward PAPER evidence

- collect real forward PAPER/PAPER-Shadow observations;
- keep current Shadow sample floors provisional until enough independent evidence exists;
- keep Evidence Policy fail-closed until non-overlapping same-symbol replication and cross-symbol confirmation exist.

### 2. Calibrate Promotion Gate from real evidence

- keep the evidence contract fixed;
- version any threshold recalibration;
- calibrate window/regime consistency and economics only from accumulated independent evidence;
- do not tune thresholds to force a promotion.

### 3. Build automatic rollback execution

**Implementation status: automatic Champion rollback v1 is implemented and remains default-off.** Its trigger is deliberately narrow: the exact current promoted Champion must have an `ACTIVE` immutable PAPER activation whose exact canonical Champion agent has `execution_halted=true`. The non-null `execution_halt_reason` is frozen into rollback evidence/provenance. When the halt came from `champion-health-halt-v1`, the full health evidence and matching fingerprint are also frozen into the rollback provenance. A trigger appends an immutable `rollback` Champion-history transition to the exact `previous_champion_version_id` with frozen evidence/reason provenance. Existing Activation Authority is then reused to materialize only a `PENDING` rollback activation; no rollback can become `ACTIVE` automatically and Risk Guard is never bypassed. Rollback to the original seeded incumbent is supported through immutable seeded Champion-history provenance, so the first promoted Champion is also reversible without inventing Promotion Gate evidence. `PAPER_AUTOMATIC_ROLLBACK_ENABLED` defaults to false and requires the Champion activation registry; the optional health-derived halt source is separately gated by `PAPER_CHAMPION_HEALTH_HALT_ENABLED=false`.

### 4. Run a constrained Champion PAPER canary

After promotion/rollback controls are accepted:

- explicitly enable the approved Champion activation path;
- start with constrained PAPER allocation/exposure;
- compare realized forward behavior with frozen promotion evidence;
- retain operator control and fail-closed shutdown behavior.

### 5. Canary Lifecycle/Risk Guard v1 operational migration

Repository implementation is complete, but legacy agents remain unchanged. Migrate only explicitly selected PAPER agents to the paired `lifecycle-policy-v1` + `risk-guard-recovery-v1` policy, verify PROBATION/recovery/reactivation forward behavior, then decide whether broader rollout is justified.

### 6. Complete pre-LIVE production hardening

Required before real-money execution:

- stronger authentication/rate limiting;
- database/RLS review;
- exchange startup and continuous reconciliation;
- persistent exchange order/fill IDs;
- duplicate-order protection and idempotent order submission;
- native exchange-side conditional protection/fail-safe handling;
- emergency stop;
- operational alerting;
- LIVE-side enforcement equivalent to PAPER colony daily-loss and total-exposure guards.

### 7. Implement the Kraken LIVE adapter

The first LIVE execution provider remains Kraken Spot. LIVE requires private authentication, order submission/status, balances, private order/fill tracking, persistent exchange identifiers, reconciliation and deterministic Risk Guard enforcement.

### 8. Controlled LIVE rollout

Real-money activation comes last and begins with deliberately small capital. Exposure may increase only after real-fill execution, reconciliation, accounting and emergency controls are proven.

### Later expansion

A non-executing OKX EEA venue-economics shadow is implemented for closed PAPER episodes. It compares the same reconstructed source-market path under a frozen OKX fee/slippage profile and has zero execution authority.

A separate public OKX venue observer now captures sampled `bbo-tbt` and `books5` evidence for BTC-USDT and ETH-USDT. Raw five-level depth is persisted for later deterministic execution-impact calibration. This observer has no private credentials or order authority and leaves Kraken PAPER execution unchanged.

Only after the first exchange and strategy loop are stable:

- additional spot symbols;
- multi-exchange market data;
- optional second execution venue;
- OKX BBO/depth-backed slippage calibration and private demo/live execution adapter;
- additional agent lineages and improved evolutionary selection;
- reliable historical news/macro archives;
- local models for selected numeric AI roles when forward labels justify them.


## Security

- AI providers never receive exchange secrets.
- Frontend never receives exchange secrets.
- Exchange credentials live only in the VPS backend environment.
- Withdrawal permissions must be disabled.
- LIVE cannot be enabled from the dashboard.
- LIVE requires explicit backend configuration.
- Real orders must always pass the deterministic Risk Guard.
- Backtest/PAPER/LIVE data must remain distinguishable in storage and reporting.


## Isolated Research Runner v1

Heavy Research Learning validation is separated from the ingestion/orchestration worker when `RESEARCH_ISOLATED_RUNNER_ENABLED=true`.

- `tradingcenter-research.service` continues ingestion, transcription, frame/vision analysis, rule extraction, Feature Builder backlog processing, Challenger proposal and cleanup, but does not claim candidate-validation jobs while isolation is enabled.
- `tradingcenter-research-runner.service` owns the `candidate-validation` task and prioritizes it. When candidate validation is idle, the same isolated runner may claim one persisted Closed Learning Evolution job and continue an F4-selected hypothesis through D4 → E1–E4 using the shared research-only walk-forward runner. The evolution queue is idempotent by C4 trigger fingerprint and has no PAPER/LIVE authority. With `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED=true` the same queue also yields `parameter_genome` runs (Autonomous Strategy Evolution v1); with `RESEARCH_AUTO_CHALLENGER_ENABLED=true` the runner, only when idle, bridges fully gated SUCCESS into the canonical Challenger Registry.
- Candidate validation still uses the same `validate_strategy_candidate`, PostgreSQL data, validation fingerprints, checkpoint table, Evidence/Challenger rules and fail-closed behavior.
- Native-timeframe walk-forward windows use the shared `walk_forward_runner.execute_walk_forward` process pool. `RESEARCH_WALK_FORWARD_WORKERS` is hard-capped at 3, which is a global maximum because symbols are validated sequentially.
- Existing completed validation windows are passed into the shared runner as initial checkpoint results. Newly completed windows are persisted to `research_validation_checkpoints` before validation continues, so an interrupted isolated runner resumes instead of duplicating completed windows.
- Research timeframe synthesis is centralized in `research_timeframe_synthesis.py`. The allow-listed v1 mappings are 30m-from-15m and 180m-from-60m, using complete UTC-aligned closed-candle buckets only; synthetic candles remain in-memory and are never written into the historical archive.
- Candidate preflight and the shared walk-forward process runner now use the same synthesis loader, so approved synthesized-timeframe windows may use the normal capped parallel worker path without semantic drift.
- The systemd unit applies `CPUQuota=200%`, `MemoryMax=3G`, `Nice=10` and low `IOWeight`. Child process-pool workers inherit the same cgroup budget.
- The isolated runner has zero order authority. It cannot activate Champions, bypass Risk Guard, mutate PAPER, or enable LIVE.

- Validation checkpoint identity is based on execution semantics, not Feature Builder/registry metadata versions. A builder-only version bump must preserve checkpoints; changes to rules, feature adapters, history specs, Feature Engine version, market inputs or validation/execution settings must invalidate them.
- **Prepared quant cache and the snapshot schema (fix 2026-10-28).** Each walk-forward window stores its prepared snapshots in `/tmp/tradingcenter-prepared-cache/<symbol>-<fingerprint>.pkl.gz` (`backtest_cache.py`). Until 2026-10-28 the fingerprint covered only the candles and settings (`prepared-quant-v1`), so a file built before a Quant feature existed was reused without it: the SMA200 v4 Research Hub test took 0 trades on ETH/USD in every block and on BTC/USD block 1, all of them cache hits on files from 2026-10-20 and 2026-10-24 that had `ema_200` but no `sma_200`, while the blocks that built a new file traded. The fingerprint and the stored version now carry `quant_snapshot_schema()`, a hash of the key set `compute_quant_snapshot` returns, derived from the code at run time; a file with another key set is never reused, and a future feature invalidates old files without a manual version bump (all existing files are rebuilt once). Checkpoints computed on such files are invalid too: a genome whose rules or adapters read a feature added after the cache existed (`LATE_QUANT_FEATURES`: the three SMA200 keys and every Smart Money Concepts key) gets the conditional `execution.quant_feature_set_version` key, so its checkpoints are recomputed while every other checkpoint stays byte-identical. Tests: `backend/tests/test_quant_feature_cache_schema.py`.
- On service startup the isolated runner releases orphaned leases owned by its stable host worker id before claiming new validation work. This mirrors the main research worker restart-recovery behavior and prevents a crashed runner from parking a backtest behind the long lease timeout.