# TradingCenter

TradingCenter is an autonomous crypto-trading research and PAPER-trading platform.

The architecture is intentionally split:

- **Next.js / Vercel** — authenticated dashboard, observability and control-plane UI.
- **Python / VPS** — market data, deterministic Quant, AI intelligence, research, learning, Risk Guard, lifecycle and PAPER execution.
- **PostgreSQL / Supabase** — application data can use local PostgreSQL; Supabase Auth remains the authentication boundary.
- **Tauri 2** — optional Windows desktop shell around the same web application.

> **LIVE trading is not implemented.** The backend exposes `live_execution_implemented=false`, LIVE cannot be enabled from the dashboard, and research/promotion paths do not grant exchange authority.

## Documentation map: where to start

All documents follow one governing plan. Read them in this order; when two
disagree, the higher one wins for rules and plans, and for facts the current
verified code and operations win. Earlier owner decisions are never changed
by a document edit.

| Level | Document | Role |
| --- | --- | --- |
| 1 | [`AGENTS.md`](AGENTS.md) | Mandatory working and safety rules. They apply to every code agent (human or AI) and every change. |
| 2 | [`docs/multi-venue-masterplan.md`](docs/multi-venue-masterplan.md) | **The governing development plan** (Kraken + OKX, Spot, Futures, LONG/SHORT, autonomous AI). Read it in full before changing anything. Sections 16, 17, 18, 21 and 23 hold the verified current state and the P1–P11 order. |
| 3 | [`docs/multi-venue-inventory.md`](docs/multi-venue-inventory.md) | **Verified status**: inventory, owner decisions of 2026-10-22, file ownership per agent, the actual PR order and per-PR/migration/service status. On conflicting status claims the inventory wins, as far as its evidence goes. |
| 4 | [`docs/architecture.md`](docs/architecture.md) | System architecture. |
| 5 | Area documents in `docs/` | Technical contracts and operating instructions (see the "Where to look" table in `AGENTS.md` and [Detailed documentation](#detailed-documentation)). |
| 6 | This `README.md` | Overview and entry point to the right document. Dated sections below are historical checkpoints unless they say otherwise. |

## Current state (as of 2026-10-25)

Summary only; the per-PR, per-migration and per-service evidence is in
[`docs/multi-venue-inventory.md`](docs/multi-venue-inventory.md), section 1
("Nuläge"), and the masterplan, sections 16 and 23. Every other dated status
in this README is a historical checkpoint.

- **Active venue:** Kraken Spot PAPER (BTC/USD, ETH/USD). LIVE is off and not
  implemented. The old global OKX cutover (`MARKET_DATA_PROVIDER=okx` /
  `OKX_PAPER_CUTOVER_ENABLED`) is implemented but **not active** and must not
  be activated (see [OKX: the old global cutover versus the multi-venue architecture](#okx-the-old-global-cutover-versus-the-multi-venue-architecture)).
- **Merged:** #424 phase C (`0f0ec8b7`), #427 P0, #428 `api-verified` adopt,
  #429 P1, #438 P2 (migration 109), #442 P3, #444 P4, #445 P5 (migration 110),
  #446 P6, #447 P7 (migration 111), #448 P8a (migration 112), #449 P8b,
  #450 P8c1, #451 P8c2 (futures validation, `24c9a47c`), #453 (shorter
  futures test windows), #454 (P8c2 window rows v2, `e7333766`). P8c2 is a
  manual script run from a locked release, not a deployed service.
- **Migrations:** 106–112 applied on the VPS (latest ledger row 112), each
  with `--apply-explicit <file> --acknowledge-legacy-ledger`, never `--apply`.
  Migration 115 was applied on 2026-10-26 at 16:23Z (ledger 37 rows, latest
  115). Migrations 079–105 were verified applied by the 2026-10-22 inventory.
- **Releases:** the API, all active workers, the knowledge maintenance
  services, the futures worker's unit (not started) and the Test-Robot units
  run `aed331d4` (PR #497, PAPER partial exit with its flag off; 2026-10-26
  16:23–16:27Z); the worker watchdog still runs `2f0aa406` (its root-owned
  drop-in needs the owner's sudo). Current releases and their history:
  `docs/multi-venue-inventory.md`, section 1. Every release is staged and
  locked before activation (`docs/staged-backend-release.md`); the API is
  switched with `deploy/api_release_switch.py`, workers with
  `deploy/worker_release_switch.py` (in production since `a154e01d`,
  2026-10-24). Services may intentionally run different releases.
- **Futures:** the phase C engine plus P3–P5 is deployed **without a caller**:
  the futures worker's unit is installed (P10, 2026-10-25) but not enabled
  or started and `PAPER_FUTURES_WORKER_ENABLED` is unset, all
  futures execution flags are off (`PAPER_FUTURES_EXECUTION_ENABLED` and all
  `OKX_FUTURES_*` unset), and no agent has a futures or SHORT permission
  (`agent_trading_permissions` has 0 rows).
- **OKX history (P7):** imported 2026-10-25 with the owner's approval: BTC and
  ETH X-Perps trade candles 60m and 240m and mark candles 60m from
  2026-04-01, funding from 2026-07-20 08:00Z (290 rows each); 0 gaps.
  A continuous archive (S0b, owner's decision 2026-10-27) keeps these tables
  growing every 15 minutes because OKX only keeps a few months of candles:
  `import_okx_history.py --archive`, `tradingcenter-okx-candle-archive.timer`.
  Merged (PR #501) and deployed 2026-10-27: the timer runs on release
  `75337b2b` (first run 30 532 new candles), the owner's one-time 400-day
  backfill started the same day (`docs/multi-venue-inventory.md`,
  "Löpande OKX-candlearkiv").
- **Equity snapshots (S1-lite, migration 116):** an hourly, append-only,
  hash-chained record of every agent's equity and of BTC/USD and ETH/USD
  benchmark prices (`scripts/snapshot_equity.py`,
  `tradingcenter-equity-snapshot.timer`); the newest hash per chain is
  printed by `inventory`. Deployed 2026-10-27 (PR #503, migration 116;
  first snapshot 14:00Z, chain verified with 0 broken links;
  `docs/multi-venue-inventory.md`, "Equity-snapshots med hash-kedja").
- **Futures fees:** `PAPER_FUTURES_MAKER_FEE_RATE=0.0002` and
  `PAPER_FUTURES_TAKER_FEE_RATE=0.0005` set in `.env` (owner-approved,
  verified from the OKX account, Lv1); `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` is
  still unset.
- **First futures validation (P8c2, manual, 2026-10-25):** candidate
  `37cb374d` (LONG BTC/USD:XPERP, 2026-07-21..2026-10-24, 1x) did **not**
  pass the gate (v2: mean −3.48 % per window, profit factor 0.33, execution
  cost ≈ the whole net loss; buy-and-hold mean +5.08 %). Nothing was written
  to candidate, Challenger or Champion; no service was switched.
- **Inventory (2026-10-24 23:24Z):** read-only GitHub "Deploy VPS"
  `inventory` run 40142603807 (#90) on `e7333766`, `INVENTORY_OK`: app
  checkout clean on `main`, API `445395f7` = `api-verified`, ledger 34 rows
  all applied (latest 112), 0 open positions, 0 unsettled orders, reserved
  margin 0, `LIVE_TRADING_ENABLED=false`. Agent #1 is active on G0 with
  `AGENT1_AUTONOMOUS_LEARNING_ENABLED=true` and
  `AGENT1_AUTONOMOUS_VALIDATION_ENABLED=true` (G1's single validation
  failed). The former deviation that
  `tradingcenter-knowledge-daily/-weekly.service` ran unpinned is closed:
  after the daily run failed on 2026-10-25 (candidate scan stopped at 500),
  the paged scan (PR #469) was deployed and both services were pinned to
  `f75a2cc7` with `deploy/setup-knowledge-maintenance.sh`; a manual daily
  run then passed (`docs/research-knowledge-strategy-evolution-plan.md`,
  "Kandidatskanningen").

### Capability Center: history-spec gaps

A `CAPABILITY_MISSING` observation that also has Feature Builder reason
`feature_engine_v2_requires_source_grounded_history_spec` is diagnosed as
**incomplete research input**, not automatically as missing executable code.
Feature Engine v2 can already run bounded historical sequences, but the
`bull_trap_sequence` case from `Symmetrical Triangle.jpg` lacks an
independently verified source-grounded sequence. Its blocked remediation
stays unchanged (the candidate, rejected for `long_only_spot_adapter`, is
parked by migration 099 when that was its only hard blocker, see below),
and the gap is **not resolved** without new source evidence and an A3 re-observation. See
`docs/capability-center.md`. This does not alter PAPER, LIVE or Risk Guard.

### Research history extensions and isolated hypothesis stops

Additional research-only history nodes reuse Quant's indicator series.
A current closed-candle numeric feature is `{"feature":"adx_14"}`, so
`{"op":"gt","args":[{"feature":"adx_14"},{"lag":{"feature":"adx_14","bars":1}}]}`
checks rising ADX. Strictly rising EMA50 over three closed 240m candles
can be expressed by AND-combining `EMA50_now > EMA50_lag1` and
`EMA50_lag1 > EMA50_lag2`, rather than relying on a positive regression
slope alone.
`{"lag":{"feature":"adx_14","bars":1}}` and
`{"slope":{"feature":"ema_50","lookback":3,"offset":0}}`.
Quant exposes `ema_50` (50 completed candles) on all native timeframes,
including 240m. Slope means the least-squares slope of **EMA50 values**,
not slope of the price-to-EMA50 distance. Missing warm-up, nonnumeric
features or absent closed-candle history fail closed.

A **new 20-bar low within the past six closed candles**, distinct from
a flat minimum of minima, is supported as a bounded event:
`{"recent_low":{"feature":"bollinger_bandwidth_pct","reference_lookback":20,"within":6,"op":"lt"}}`.
It tests each of the last six closed points against its **previous** 20
BBW observations. This requires 45 completed candles (BBW 20-bar warm-up
+ 20 comparison bars + 5 preceding event candles). `op:"lte"`
permits ties; `op:"lt"` requires a strictly new low. Future bars
are never consulted.

Historical adapters can also explicitly identify an **unvalidated
system hypothesis**, with `history_spec.research_only=true` and
`parameter_provenance={"source":"system_hypothesis","hypothesis_id": "...",
"rationale":"...","execution_authority":false}`. This is *not*
`source_evidence`. Research validation accepts such specifications;
PAPER activation rejects them. Existing manual/system research candidate
paths may persist the provenance in evidence; this does not add a new
`origin_type` database value or automatically enqueue previously manual
candidates in the research runner.

Research entry-risk now also accepts
`structure-20-atr-research-v1` through the **existing** `EntryRiskPlan`
infrastructure. Fields: `atr_timeframe_minutes`, `reference`
(`high_20` or `low_20`), `buffer_atr_multiple`,
`min_distance_atr`, `max_distance_atr`, `take_profit_rr`.
It uses the Quant 20-bar high/low and ATR from the same completed
timeframe and rejects missing references, stops above the long entry,
or stop distances outside the requested ATR range. The proposed
`high_20 - 0.5*ATR` together with a **minimum 1*ATR**
stop distance is mathematically incompatible with a long entry
at or below that 20-bar high; such entries are rejected, not silently
rewritten. `low_20 - 0.5*ATR` is a viable alternative only when the
actual ATR distance passes the gate. This new version is **research-only**:
PAPER activation and PAPER entry-risk execution both reject it;
the existing `atr-entry-risk-v1` is unchanged. No LIVE authority.

In research replay, rejected entry-risk plans retain their original
`rejection_reason` plus entry price, ATR and available structural reference /
ATR stop distance in `entry_risk_plan_rejections_detail` (first 10 per
backtest), with `entry_risk_plan_rejections_omitted_count` for the remainder.
The full strategy result is stored in validation preflight/walk-forward
checkpoints; the rejection decision itself is unchanged.

### Multi-factor trend Research Hub profiles (research only)

Three manual Research Hub test profiles compare BTC/USD and ETH/USD LONG
hypotheses on closed 1h/4h candles: A (RSI + EMA20/50 + resistance room),
B (RSI + EMA20/50 + ADX/DI + relative volume), and C (B + resistance
room + 4h EMA200). Quant exposes research RSI(7/9/10/12), EMA20,
+DI/-DI and confirmed resistance room in ATR units, without modifying
the PAPER Quant score or live trading authority. All three frozen v1
candidates have identical 1h ATR stops and trails. Their tests are
**not queued or executed by code installation**. See
[`docs/multi-factor-trend-research.md`](docs/multi-factor-trend-research.md)
for exact rules, warmup, limitations and the manual test workflow.

The frozen 4h A v2 port and seven *isolated*, BTC/USD-only v3 experiments
(ADX rising >25, 50% scale-out at +1.5R, 1.9 ATR trail, 96h max hold,
3 ATR resistance room, 2.2 ATR fixed stop, two-closes-below-EMA20 exit)
are separately selectable in Research Hub **after deployment**. None
runs the previously exposed 2025–2026 holdout or queues itself on
installation. Original v1/v2 candidates remain unchanged. The previously completed 4h A
BTC/USD block-5 result stays readable as an archival record, but new 4h
research batches remain blocks 1–4 only. Research only; see the
multi-factor document for the per-variant contract and limits.

`multi_factor_trend_v1.1_4h` (Research Hub profile
`multi-factor-trend-v1-1-4h`, runner `--spec v4`, BTC/USD and ETH/USD) is
a separately frozen successor of the 4h A with looser trend gates plus
ADX/DI, relative volume, Choppiness(14) and EMA50 regime filters, a
structure stop capped at 2.3 ATR, a 45% scale-out at +1.4R and a 2 ATR
trail. It is `development_only` (blocks 1–4) like the other 4h profiles
and is not queued by installation.

`multi_factor_trend_v1.2_4h` (Research Hub profile
`multi-factor-trend-v1-2-4h`, runner `--spec v5`, BTC/USD and ETH/USD) is
a separately frozen loosening of v1.1: no rising-ADX, Choppiness or
three-bar EMA50 gate, volume >= 1.0, resistance room >= 1.5 ATR, the same
capped structure stop and scale-out, and no two-closes-below-EMA20 exit.
It is `development_only` (blocks 1–4) and is not queued by installation.
v1–v4 stay unchanged.

### Research indicators: ADX14, EMA50 distance, feature rolling

The existing Quant Engine exposes two research-only numeric snapshot
features on all native intervals (1/5/15/60/240/1440 minutes):
`adx_14` (Wilder +DM/-DM/TR, +DI/-DI, DX and smoothed ADX;
`None` before 28 closed candles) and `ema_50_distance_pct`
(`(close-EMA50)/EMA50*100`, `None` before 50 closed candles).
Both are accepted by the `research_rule_spec_v1` feature registry.
They do not contribute to the existing Quant score or PAPER decisions.

The existing research Feature Engine `rolling` DSL now accepts either
`field` (legacy OHLC) or `feature` for numeric closed-candle values.
For instance, 30-candle Bollinger compression from the native Quant
bandwidth feature can use:

```json
{
  "rolling": {
    "op": "min",
    "feature": "bollinger_bandwidth_pct",
    "lookback": 30,
    "offset": 0
  }
}
```

An `offset` of zero includes the latest **closed** candle, not an
in-progress candle; omitted `offset` retains the old default of 1.
The computed Bollinger feature needs 49 source candles for this example
(20 to warm up the earliest bandwidth plus 29 subsequent closes).
Rolling `max` and `mean` accept the same `feature` form. Any
supported numeric feature **already present** in the historical feature
values can be rolled. Quant-derived values for
`bollinger_bandwidth_pct`, `adx_14` and
`ema_50_distance_pct` can also be reconstructed from OHLC by the
shared Quant implementation. Other supported features that are not in
the history input, or nonnumeric features, return `None` rather than
guessing their missing historical context. Parameters remain
source-evidence-bound and insufficient or partial windows fail closed.
No PAPER/LIVE/Risk Guard configuration or strategy execution changed.



### XRP/USD and DOGE/USD historical research archive (VPS import verified 2026-10-20)

The existing Kraken OHLCVT importer and `public.historical_candles` PostgreSQL
table now accept `XRP/USD` and `DOGE/USD`, alongside BTC/ETH. Use the same
six archive intervals: **1, 5, 15, 60, 240 and 1440 minutes**. The
2019-01-01 to 2026-07-01 UTC window is a *filter*, not a guarantee that
every asset was traded throughout that period. Kraken archives omit intervals
with no trades; coverage and gaps must be measured after import.

The importer uses the shared Kraken pair mapping (`XRPUSD`, `XDGUSD`),
also recognizing `DOGEUSD` as an alternate DOGE CSV basename. Before writing,
it checks the verified archive checksum and requires exactly one source file
for every requested pair and interval. Reimports upsert on the existing
`(exchange, symbol, interval_minutes, open_time)` key.

Run from `backend/` with configured PostgreSQL credentials and an **already
available** verified full Kraken 2026Q2 OHLCVT ZIP:

```bash
python scripts/import_kraken_full_history.py \
  --archive /path/to/Kraken_OHLCVT_Full_2026Q2.zip \
  --symbols XRP/USD,DOGE/USD \
  --intervals 1,5,15,60,240,1440 \
  --start 2019-01-01T00:00:00Z \
  --end 2026-07-01T00:00:00Z \
  --dry-run
```

Review the preflight; remove `--dry-run` to actually persist candles.

**Historical checkpoint — VPS research database verified 2026-10-20:** The checked-out research code at
`~/tc-research` was `f88f9d1a`. The SHA-256-verified Kraken full-2026Q2
archive was imported using the existing PostgreSQL repository and checked with
`COUNT(*)`, `MIN(open_time)`, `MAX(open_time)` against
`public.historical_candles` for all twelve symbol/interval combinations:

| Native interval | XRP/USD candles | DOGE/USD candles |
| --- | ---: | ---: |
| 1m | 2,718,558 | 2,074,708 |
| 5m | 747,843 | 579,716 |
| 15m | 261,546 | 206,163 |
| 60m | 65,676 | 54,576 |
| 240m | 16,425 | 14,190 |
| 1440m | 2,738 | 2,386 |
| **Total** | **3,812,786** | **2,931,739** |

**Combined 6,744,525 persisted candles.** XRP/USD coverage starts at
2019-01-01 (1m starts 00:01 UTC); DOGE/USD starts 2019-12-19 (the first
1m/5m candle is 18:20 UTC). Both end on 2026-06-30 UTC.
Kraken OHLCVT is *trade-sparse*: these counts do not prove uninterrupted
minute-by-minute market coverage. At the final verification the VPS had
36 GB of free disk space. The active service/release SHA was **not**
reverified: this is a database and research-checkout verification, not
an API/worker deployment or PAPER trading check.

No migration, new service, live/PAPER symbol change, automated research job
or Vercel deploy was performed as part of this import.

**Historical checkpoint — backtest and persistence verified on the VPS, 2026-10-20
(16:03 CEST):** Using `~/tc-research/backend` with the production
PostgreSQL connection, the existing deterministic
`scripts/run_historical_backtest.py` completed separately for
`XRP/USD` and `DOGE/USD`: `--lineage momentum-day --days 1 --modes
research --structure-cache-mode off --ai-cost 0`. Both printed
`backtest_id` and were subsequently queried from `public.backtest_runs`:

| Symbol | Backtest ID | Trades | Wins | Losses | Return (%) | Max drawdown (%) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| XRP/USD | `3e973171-b529-4127-9a58-cf540b7d2ba0` | 2 | 0 | 2 | -0.17731015 | 0.17731015 |
| DOGE/USD | `16c5bf2b-bb93-429b-af7b-b61296be8003` | 2 | 1 | 1 | -0.01615679 | 0.11403012 |

These are **one-day research plumbing smoke tests**, not strategy
validation or evidence of future returns. AI-provider calls and PAPER
orders were not part of the script. No current VPS runtime release SHA
or worker status was re-audited in this test; archival research does
not authorize expanding `MARKET_DATA_SYMBOLS`.
Keep `MARKET_DATA_SYMBOLS` on its approved PAPER assets. The existing
single-symbol backtest and walk-forward scripts can select XRP/DOGE explicitly;
normal Research candidate validation still follows runtime-configured
symbols, so do not change the runtime setting merely to validate these assets.



## Historical checkpoint: 2026-10-19 production deployment (PAPER-only)

**Historical checkpoint, verified on the production VPS on 2026-10-19.** It superseded the runtime status of the 2026-10-10/11 checkpoints further below, and is itself superseded by [Current state (as of 2026-10-25)](#current-state-as-of-2026-10-25) and `docs/multi-venue-inventory.md`. The releases, SHAs and the "no worker release manager" caveat in the table are the state of 2026-10-19, not current release or operator instructions. The migration notes after the table keep their apply instructions; their "applied / not yet applied" lines are dated snapshots (see the status note below them).

| Area | Verified result | Boundary / remaining caveat |
| --- | --- | --- |
| Backend release | All **12 workers** and `tradingcenter-api.service` run from the detached release `/opt/tradingcenter/releases/0e4d69b2e91eeb5b456114f7f6bcbd7c324347e6/backend`. All 13 process working directories were verified. | The mutable `/opt/tradingcenter/app` checkout remained at `ead4aa88a83c57cb39d4b8afdf3c1dda31147a4e`; it is **not** the running backend. Do not deploy from this older checkout by mistake. |
| API / release manager | `deploy/api_release_switch.py activate --sha 0e4d69b... --apply` completed with `API_RELEASE_VERIFIED`; `/health` returned **200**, unauthenticated `/v1/advisor/report` returned **401**, and `api-verified` records the new SHA. | API rollback is pinned to prior detached release `7ec664135be64a2d78b69fc627fbbd1950f32f8e`; HTTP 401 is not an authenticated Advisor functional test. |
| Worker deployment | All 12 worker overrides were staged before activation, then the OKX observer, four market/analysis workers, four research/shadow workers, Realtime Execution + Colony, and Learning were switched in controlled groups, with active-PID and actual process-path checks. | **As of 2026-10-19: no tested worker release/rollback manager existed.** Since `a154e01d` (2026-10-24) the reviewed per-service `deploy/worker_release_switch.py` exists and is used in production (`docs/worker-release-operations.md`); it switches one worker service at a time by design. Worker drop-ins live at `/etc/systemd/system/tradingcenter-*.service.d/90-tradingcenter-release.conf`; preserve and inspect them before upgrades. |
| Watchdog | The watchdog service was switched to the same release, passed its standalone health check, and `tradingcenter-worker-watchdog.timer` was restarted and verified active. | The watchdog runs approximately every 60 seconds and can restart deliberately stopped workers. Stop/coordinate its timer and service for maintenance; restore them afterwards. |
| Trading-only lifecycle P&L (migration 086) | `086_trading_only_lifecycle_r.sql` explicitly applied: **99/99** reliable legacy records updated to `lifecycle-r-trading-only-v2`, **99/99** matched `net_trade_pnl_usd`, and **99/99** preserved prior AI-inclusive evidence under `prior_ai_inclusive_metric`. | Trading lifecycle P&L/R uses actual fill cashflows, exchange fees and realized slippage, **excluding AI overhead**. AI costs remain recorded separately. No trade or AI-cost ledger rows were rewritten by this migration. |
| Transaction-safe PAPER pause (migration 087) | `087_paper_entry_pause.sql` explicitly applied. The row-locking trigger on `paper_positions` blocks new/increased entries during a pause (even from older workers) but permits position reductions and exits. The operator paused entries during cutover, then **resumed at 2026-10-19 22:48:57 CEST**, verifying `entries_paused=false`. | The pause is a PAPER-entry guard, not an alternative to worker/order reconciliation; it grants no LIVE authority. |
| Learning recovery (PR #312) | Post-trade candidate persistence now serializes nested `Decimal` values as exact strings without altering the original hypothesis/genome/evidence. Focused PR retest: **17 passed, 3 skipped**. Final release checks: **42 passed, 3 skipped**. Post-deploy Learning cycles showed **0 PAPER-analysis errors**, **0 autonomous-evolution errors**, and no observed recurrence of `Decimal is not JSON serializable`. | **One autonomous strategy-evolution research attempt was queued** in the inspected Learning cycle; queueing alone is not a validated improvement, promotion or execution authorization. |
| Post-resume trading | The inspected Colony cycle covered **5 agents**, resulting in **10 HOLD**, **0 trades**, **0 open positions**, and **0 new orders**; watchdog remained active. | Deployment health is proven, **not strategy profitability**. Investigate impossible score thresholds versus legitimate HOLD, independent strategy validation and new forward PAPER outcomes. |
| Execution safety | `EXCHANGE_PROVIDER=paper`, `EXECUTION_MODE=paper`, `LIVE_TRADING_ENABLED=false` were verified during cutover. Trading remains **Kraken BTC/USD and ETH/USD PAPER**. | The OKX EEA public observer continues reading `BTC-USDT,ETH-USDT` order books; healthy observation **does not enable OKX execution**. Risk Guard and Champion execution authorization were not relaxed. |

**Migration 088 (`088_paper_research_atr_trail.sql`, 2026-10-20):** adds the nullable `paper_positions.research_high_water_usd` and `stop_source` columns for the PAPER ATR chandelier trail of rule-spec Champions (see `docs/architecture.md`, "Research exit policy and ATR entry risk"). The colony and realtime-execution code that reads them must not run before the migration: apply it first, by exact filename with `--apply-explicit 088_paper_research_atr_trail.sql --acknowledge-legacy-ledger`, after a scoped `paper_positions` backup. Existing rows stay NULL and keep their fixed stops. **Applied on the VPS on 2026-10-20 at about 17:22 CEST** (`applied_rows=10 unrecorded_manifest_entries=69`, only 088 recorded; both columns verified). The script has no execute bit in the checkout: run it as `bash deploy/apply-postgres-migrations.sh …`. The workers had already been moved to `9cd6aee` before the migration, so realtime-execution failed its position read (`column p.stop_source does not exist`) from about 17:16 until its restart at 17:23; there were no open positions and no trades in that window, and the colony fallback covered protective checks. Check the columns before moving workers.

**Migration 089 (`089_agent_human_names.sql`):** adds the nullable `agents.first_name`, `agents.last_name` and the generated `agents.full_name` (see `docs/architecture.md`, "Human agent names"). Presentation metadata only; lineage, generation, strategy, Risk Guard and PAPER are unchanged. The API dashboard query reads the columns, so apply the migration before moving the API: `--apply-explicit 089_agent_human_names.sql --acknowledge-legacy-ledger`. Births in an older or newer worker are unaffected (naming is best-effort in a savepoint). Then name the existing agents from `backend/` with `.venv/bin/python scripts/backfill_agent_names.py` (dry run) and `--apply`. When written: not yet applied on the VPS. **Status 2026-10-25:** applied (the 2026-10-22 inventory verified migrations 079–105 in the ledger); whether the agent-name backfill ran is not recorded here.

**Migration 090 (`090_strategy_human_names.sql`):** adds the nullable `strategy_candidates.first_name`, `strategy_candidates.last_name` and the generated `strategy_candidates.full_name`, so every strategy in Strategy Lab gets a human name like the agents (see `docs/architecture.md`, "Human strategy names"). Presentation metadata only; id, lineage, genome, validation, Challenger, promotion and PAPER are unchanged. The API's `GET /v1/research/experiments` listing reads the columns, so apply the migration before moving the API: `--apply-explicit 090_strategy_human_names.sql --acknowledge-legacy-ledger`. Candidate creation in an older or newer worker is unaffected (naming is best-effort in a savepoint). Then name the existing strategies from the release's `backend/` with `PYTHONPATH=$PWD .venv/bin/python scripts/backfill_strategy_names.py` (dry run) and `--apply`; without `PYTHONPATH` `app` resolves outside the release source and the script fails with `No module named 'app.services.strategy_names'` (as for the agent backfill). **Verified on the VPS on 2026-10-20:** 090 applied with `--apply-explicit` from the research clone on main after #362, columns `first_name`, `last_name`, `full_name` verified; API switched to `b3f88b2` through Deploy VPS `deploy-api` (`api-verified=b3f88b21…`); backfill applied from the `b3f88b2` release: 89 of 89 candidates named. The workers were not moved, so candidates they create stay unnamed until they run a release with #362 or the backfill is run again. Full names are unique while a family has a free first name; the three duplicates from that first backfill are renamed with `scripts/backfill_strategy_names.py --rename-duplicates` (dry run, then `--apply`).

**Migration 096 (`096_capability_repair_run_binding.sql`):** extends migration 094's `research_capability_repair_jobs` with `dispatch_manifest_sha256`, `dispatched_at`, `authorized_run_attempt`, `restart_allowed` and `restart_allowed_at`, and widens the `research_capability_repair_events` type check with `run_authorized`, `run_refused`, `publish_authorized`, `restart_allowed` and `revoked`. Capability Center AI code repair only (repair policy v3: the API authorizes exactly one GitHub workflow run per dispatch through GitHub OIDC; revoke and a single-use restart grant). The research worker and the API on a release with v3 write these columns, so apply it before moving them: `--apply-explicit 096_capability_repair_run_binding.sql --acknowledge-legacy-ledger`. No PAPER, LIVE or Risk Guard change. **Applied on the VPS on 2026-10-21** (Deploy VPS `migrate`, run 39668541553, `MIGRATE_OK f2cabc7…`); the API (`deploy-api`, run 39668634466, `API_RELEASE_VERIFIED f2cabc7…`, rollback `0ffc9e9`) and `tradingcenter-research.service` (worker procedure, `NO_RECENT_ERRORS` after 20 minutes) were moved to `f2cabc7`; the API later moved on to `569e7a7` with #388 and the research worker to `b40f3f4`. The AI code agent was activated by the operator the same day; see `docs/capability-center.md`. See `docs/capability-center.md`, "One run per dispatch".

**Migration 099 (`099_research_short_side_parking.sql`):** short and two-sided research candidates are parked, not rejected. Rule extraction (video/text and PDF/EPUB, document prompt `doc-rules-v2`) now returns one side per candidate: a two-sided strategy becomes a `long` and a `short` candidate with a shared `pair_id`; `both` or a missing direction is kept and marked `direction_ambiguous`, never guessed into long. Long candidates are validated as before. Short and ambiguous candidates get `status = 'needs_feature'` with `validation_summary.feature_gap.feature = 'short_side_execution'` (at creation, and as a safety net in validation instead of the old `long_only_spot_adapter` rejection), are never claimed for validation, are skipped by the Feature Builder and re-extraction queues, and appear in the Capability Center as one known external capability gap (`SHORT_SIDE_EXECUTION_MISSING`, never auto-repaired). The migration moves existing candidates rejected only for `long_only_spot_adapter` to that state (old reason kept as `previous_rejection_reason`) and adds their gap rows; idempotent. Apply it with `--apply-explicit 099_research_short_side_parking.sql --acknowledge-legacy-ledger` before or with the research worker release. `RULE_FEATURE_SCHEMA_VERSION` is unchanged (no automatic re-extraction). **Nothing here enables short trading**; short candidates stay parked until short execution and a short-capable backtest adapter exist. When written: not yet applied or verified on the VPS. **Status 2026-10-25:** applied (inventory 2026-10-22, migrations 079–105 verified); SHORT candidates are still parked: P8c1 can backtest an explicit `direction = short` strategy, and P8c2 (PR #451, merged 2026-10-25, never run) validates one only through its manual futures script; Kraken validation still parks them. See `docs/research-document-books.md`, "Direction", and `docs/capability-center.md`, "Short-side gap".

**Migration 095 (`095_strategy_lab_proposals.sql`):** adds `strategy_lab_proposals` (AI strategy proposals and their lifecycle from proposal to approval and build), `strategy_lab_discovery_runs` (every discovery attempt with its cost, skip reason and lessons) and the append-only `strategy_lab_proposal_events` audit. The API's `/v1/strategy-lab/*` endpoints and `GET /v1/research/profiles` read them, and the Test-Robot writes discovery runs, so apply it before moving the API or the Test-Robot: `--apply-explicit 095_strategy_lab_proposals.sql --acknowledge-legacy-ledger`. **Applied on the VPS on 2026-10-21** (Deploy VPS `migrate`, `MIGRATE_OK 3aa99ab…`; API on `ae79b4f`). Research only; see `docs/strategy-lab-ai-discovery.md`.

**Migration 097 (`097_strategy_lab_ai_reservations.sql`):** adds `reserved_cost_usd` and `unsettled_cost_usd` to `strategy_lab_discovery_runs` for the Strategy Lab AI cost reservation (reserve the call's conservative maximum before each DeepSeek call, release after booking, keep an unknown outcome as unsettled). The API's `/v1/strategy-lab/proposals` and the Test-Robot's discovery read and write them, so apply it before moving either: Deploy VPS `migrate` with that file, or `--apply-explicit 097_strategy_lab_ai_reservations.sql --acknowledge-legacy-ledger`. **Applied on the VPS on 2026-10-21** (Deploy VPS `migrate`, `MIGRATE_OK 569e7a7…`; API and Test-Robot on `569e7a7`). See `docs/strategy-lab-ai-discovery.md`, "AI cost cap".

**Migration 100 (`100_strategy_lab_research_chain.sql`):** adds the trading thesis, the resolved knowledge references, the research focus, `autopilot_eligible` and `approval_mode` to `strategy_lab_proposals`, `abstain_reason` to `strategy_lab_discovery_runs`, and the append-only `strategy_lab_test_learnings` (one Research Learning record per finished Strategy Lab test). Backward compatible; existing rows are not rewritten. The API's `/v1/strategy-lab/proposals` and the Test-Robot read and write them, so apply it before moving either: Deploy VPS `migrate` with that file, or `--apply-explicit 100_strategy_lab_research_chain.sql --acknowledge-legacy-ledger`. When written: not applied on the VPS yet. **Status 2026-10-25:** applied (inventory 2026-10-22, migrations 079–105 verified). Research only; see `docs/strategy-lab-ai-discovery.md`, "Knowledge retrieval", "Trading thesis", "Test learning" and "Autonomous research".

**Migration 103 (`103_research_validation_batches.sql`):** extends `research_ai_proposals` for Research Validation v2: several proposals per analysed validation batch (`batch_id`, `proposal_index`, unique per entry and index instead of per entry), the generation and lineage they belong to, the resulting override set, the number of tested variants, an `invalid_reason`, and the status `declined`. The API's `GET /v1/research/queue`, `POST /v1/research/proposals/{id}/approve|decline` and the Test-Robot's batch analysis use it, so apply it before moving the API or the robot: `--apply-explicit 103_research_validation_batches.sql --acknowledge-legacy-ledger`. **Applied on the VPS on 2026-10-22** (Deploy VPS `migrate`, `MIGRATE_OK 447c5db…`; API, Test-Robot, "Kör nu" and discovery on `447c5db`). Research only; see `docs/architecture.md`, "Research Validation v2: validation batches and generations".

**Migration 104 (`104_research_robustness_reports.sql`):** adds the append-only `research_robustness_reports` table for Volatility Intelligence v1 profiles and Monte Carlo Stress Testing v1 reports of stored walk-forward experiments (one row per report kind, version and input fingerprint; deleting an experiment deletes its reports). The read-only `GET /v1/research/experiments/{id}/robustness` reads it (`503` until the migration is applied), and the Test-Robot writes it only with `RESEARCH_ROBUSTNESS_REPORTS_ENABLED=true` (off by default), so apply it before enabling the flag or running `scripts/run_research_robustness.py … --apply`: `--apply-explicit 104_research_robustness_reports.sql --acknowledge-legacy-ledger`. **Applied on the VPS on 2026-10-22** (Deploy VPS `migrate`, `MIGRATE_OK 128d1da…`; API, Test-Robot, "Kör nu" and discovery on `128d1da`; `RESEARCH_ROBUSTNESS_REPORTS_ENABLED=true`; first reports stored the same day). Research only; no PAPER/LIVE, Risk Guard, Challenger or Champion table is touched. See `docs/research-robustness.md`.

**Migration 114 (`114_operator_strategy_assignments.sql`):** adds `operator_strategy_assignments` (an agent's operator-assigned research strategy, with its previous genome, version and role for `--revert`; at most one active row per agent) and widens `agents.execution_role` and `reproduction_events.parent_execution_role` to include `operator`. The colony reads it (fail closed: unreadable = no assignment) and `scripts/assign_agent_strategy.py` writes it, so apply it before moving the workers or running the script: `--apply-explicit 114_operator_strategy_assignments.sql --acknowledge-legacy-ledger`. When written: not yet applied on the VPS. PAPER only, behind `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED` (off by default); no LIVE, futures, SHORT, Risk Guard or Champion change. See `docs/architecture.md`, "Operator strategy assignment".

**Migration 115 (`115_paper_research_partial_exit.sql`):** adds the nullable `paper_positions.research_partial_exit_price_usd` (the scale-out trigger fixed at the BUY) and `research_partial_exit_at` (when it was taken, once per position) for the PAPER partial exit of research genomes (owner decision 2026-10-26; Multi-factor A 4h partial, #364). The code reads and writes them only while `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` is true (off by default), so the order is: deploy, apply `--apply-explicit 115_paper_research_partial_exit.sql --acknowledge-legacy-ledger`, then enable the flag for the API and the workers. **Applied on the VPS on 2026-10-26 at 16:23Z** (after a `paper_positions` backup; `applied_rows=37`, both columns verified); the flag was enabled in production on 2026-10-26 at 17:26Z (API, colony and realtime-execution). No LIVE, futures, SHORT, Champion or risk-limit change. See `docs/architecture.md`, "PAPER partial exit".

**Migration 117 (`117_agent_risk_classes.sql`):** adds the append-only `agent_risk_class_events` (every risk class an agent gets, with its baseline) and `agent_risk_class_peaks` (the highest net equity since the latest class, may only rise). Read and written by the colony only while `PAPER_RISK_CLASSES_ENABLED` is true, so apply it before enabling the flag: `--apply-explicit 117_agent_risk_classes.sql --acknowledge-legacy-ledger`. See `docs/architecture.md`, "Risk classes".

**Migration 118 (`118_strategy_paper_verdicts.sql`):** adds the append-only `strategy_paper_verdicts` (a strategy version's `failed_in_paper` verdict written by the colony when its agent reaches the risk class drawdown; `assign_agent_strategy.py` refuses such a version). Written only while `PAPER_RISK_CLASSES_ENABLED` is true, so apply it before switching the colony to risk classes v2: `--apply-explicit 118_strategy_paper_verdicts.sql --acknowledge-legacy-ledger`.

**Migration 119 (`119_autonomous_replacement.sql`):** widens `operator_strategy_assignments.status` with `replaced` and adds `agent_strategy_replacements` (one `waiting` row per agent the risk classes paused while no validated strategy is available; `replaced` with the assignment once one is). Written by the colony only while `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED` is true (`docs/architecture.md`, "Autonomous replacement"). Apply it before switching the colony to a release that carries it: `--apply-explicit 119_autonomous_replacement.sql --acknowledge-legacy-ledger`.

**Migration 120 (`120_paper_shadow_ledger.sql`):** adds the append-only `paper_shadow_ledger_steps` and `paper_shadow_ledger_events` (S4 step A: each Shadow run's two virtual paper accounts, one step per side per Intelligence run, with fills, stop moves and risk class events). Written by the paper-shadow worker only while `PAPER_SHADOW_LEDGER_ENABLED` is true, so apply it before enabling the flag: `--apply-explicit 120_paper_shadow_ledger.sql --acknowledge-legacy-ledger`. See `docs/architecture.md`, "PAPER Shadow ledger".

**Migration 121 (`121_strategy_contracts.sql`):** adds the append-only `strategy_contracts` (one row per strategy version: the trades per day, window returns and deepest window drawdown its validation promised, frozen on first use from `candidate_validation_summary`). Read and written by the paper-shadow worker only while `PAPER_SHADOW_LEDGER_GATE_ENABLED` is true: `--apply-explicit 121_strategy_contracts.sql --acknowledge-legacy-ledger`. See `docs/architecture.md`, "Strategy contract and the Shadow ledger gate".

**S2, closing side doors (`docs/self-improving-system-plan.md`, S2):** `LIFECYCLE_GATED_REPRODUCTION_ENABLED` stops lifecycle reproduction from cloning an unvalidated, risk-mutated trading child (on in production since 2026-10-27 15:30Z; `docs/architecture.md`, "Gated reproduction"); the research gate thresholds are code floors that a setting may only tighten (`evidence-floors-v1`, "Evidensgolv i kod"); `PAPER_STRATEGY_VERSION_REQUIRED` (default off) holds a BUY whose agent's genome is not exactly its strategy version, never an exit ("Strategy version binding"). `FEE_MODEL=okx-fees-v1` (default `legacy`) makes OKX the only fee source: SPOT on any history and Kraken SPOT PAPER charge the OKX SPOT taker fee, futures the OKX futures taker fee, and every PAPER fill records its `fee_source` (`docs/multi-venue-inventory.md`, P8b). `PAPER_RISK_CLASSES_ENABLED` (default off, migration 117) lets the system choose each agent's risk class (LOW/NORMAL/HIGH), pauses an agent past its class drawdown with a permanent `failed_in_paper` verdict on its strategy version (migration 118) and derives the colony caps ("Risk classes").

**Migration 102 (`102_operator_deletions.sql`):** adds the append-only-by-convention `operator_deletions` audit table: one row per item the operator deleted from the dashboard, written in the deleting transaction. The API's delete endpoints (`POST /v1/research/sources/{id}/delete`, `POST /v1/research/queue/{id}/delete`, `POST /v1/research/strategies/{id}/delete`) write it, so apply it before moving the API: `--apply-explicit 102_operator_deletions.sql --acknowledge-legacy-ledger`. When written: not yet applied on the VPS. **Status 2026-10-25:** applied (inventory 2026-10-22, migrations 079–105 verified). Research rows only, never PAPER/LIVE; see `docs/deletion.md`.

**Migration 093 (`093_research_ai_proposals.sql`):** adds `research_ai_proposals`, the Test-Robot's DeepSeek proposal (one allow-listed parameter change) for a rejected or no-trade research test, with its approval and the queued rerun entry. The Research Hub reads and approves it, the robot writes it and queues approved reruns, so apply it before moving the API or enabling the nightly timer: `--apply-explicit 093_research_ai_proposals.sql --acknowledge-legacy-ledger`. **Applied on the VPS** (the ledger had it on 2026-10-21; the GitHub "Deploy VPS" `migrate` run of 2026-10-21 on `702a653e` reported `skip applied` and `MIGRATE_OK`). See `docs/architecture.md`, "Nightly run, AI proposals and approved reruns".

**Migration 092 (`092_research_hub.sql`):** adds `research_hub_cards` (the research tests the operator added to the Research Hub) and `research_experiment_explanations` (the stored DeepSeek explanation per experiment version and prompt version), both cascading from `research_experiments`. Presentation and explanation only; no candidate, experiment, Knowledge Bank, PAPER or LIVE state changes. The API's `GET/POST/DELETE /v1/research/hub/cards` and `POST /v1/research/explain` use the tables, so apply it before moving the API: `--apply-explicit 092_research_hub.sql --acknowledge-legacy-ledger`. **Applied on the VPS on 2026-10-20** from the research clone on `5499d39`; the API runs `5499d39`. See `docs/architecture.md`, "Research Hub (dashboard)".

**Migration 091 (`091_strategy_and_experiment_numbers.sql`):** adds `strategy_candidates.strategy_number` and `research_experiments.experiment_number` (not null, unique), numbers existing rows in creation order and assigns new ones from a counter in a `BEFORE INSERT` trigger, like `agents.agent_number` (see `docs/architecture.md`, "Human strategy names"). Presentation identity only; `id` and every other column are unchanged. The API listing reads `strategy_number`, so apply it before moving the API: `--apply-explicit 091_strategy_and_experiment_numbers.sql --acknowledge-legacy-ledger`. Workers on older releases keep inserting unchanged (the trigger numbers their rows). **Verified on the VPS on 2026-10-20:** 091 applied with `--apply-explicit` from the research clone on `4978354` after a scoped backup of `strategy_candidates`, `research_experiments` and the ledger (`applied_rows=13`, no historical migration re-run); 89 strategies numbered 1–89 and 45 experiments 1–45, both counters at their maximum; API switched to `133854e` (main with #363) through Deploy VPS `deploy-api`.

**Migration status note (2026-10-25):** the per-migration "applied / not yet applied" lines above are snapshots from when each note was written. The read-only inventory of 2026-10-22 verified migrations 079–105 as applied (ledger checksums equal to `main`); 106–112 were applied afterwards (106/107 on 2026-10-22, 108–112 on 2026-10-24), all with `--apply-explicit … --acknowledge-legacy-ledger`. Current per-migration evidence: `docs/multi-venue-inventory.md`, section 1. The futures migrations 107–112 are described in [OKX X-Perps FUTURES LONG/SHORT](#okx-x-perps-futures-longshort-phases-b-and-c-merged-not-activated-default-off).

**Migration/rollback discipline:** The legacy production migration ledger has older unrecorded manifest entries. Migrations 086/087 were applied **by exact filename** using `deploy/apply-postgres-migrations.sh --apply-explicit ... --acknowledge-legacy-ledger`, after scoped backups. **Never run blanket `--apply` on the legacy database**, auto-baseline its missing ledger history, or replay either migration. Scoped `pg_dump -Fc` backups covered Learning outcomes plus migration ledger ahead of 086 and PAPER positions/accounts plus migration ledger ahead of 087; **these are not full-database recovery backups**. Migration 086 changes existing metric semantics, so reverting to an old Learning worker is **not automatically safe**. Confirm database/code compatibility, maintain a reversible entry pause, and verify all workers before a rollback.

**Follow-up (as written 2026-10-19):** Observe decisions and score reachability across all five agents, track the queued strategy candidate through prospective parent provenance and bounded independent evidence gates, and evaluate *new* after-fee/slippage trading P&L, losses and drawdown. Neither a successful deploy nor a queued candidate proves profitable autonomous learning. LIVE remains locked and OKX trading requires its own reviewed activation.

### Opt-in deterministic historical candidate proposals (PR #300)

`LEARNING_AUTO_HISTORICAL_CANDIDATE_PRECOMMIT_ENABLED=false` is a **separate, default-off** Learning-worker switch; it only works together with `LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED=true`. **Migration 085 must be applied explicitly before turning it on**, after a verified PostgreSQL backup. Migration 085 adds `selection_origin` and `selection_policy_version` to the existing migration-084 immutable precommit ledger, with a bounded rolling-window index and a database CHECK. Existing manually committed candidates remain labeled `operator`, without rewriting them.

Policy `conservative-entry-threshold-v1` is intentionally minimal: for a qualifying completed `weighted_signal_v1` historical hypothesis with an exactly reconstructable seed parent, suggest **one** `entry_threshold` increase by the existing canonical 5% relative step. It does **not** choose a parameter, direction, amount, optimized regime filter or best child by reusing the historical losing windows. This is only a prospective falsifiable **research question**, not evidence that stricter entry improves net returns. Unsafe/unreconstructable hypotheses are skipped. Each source has at most one immutable precommit; a cross-process PostgreSQL advisory lock, per-source identity lock and persisted count cap admission to **2 automatic precommits in any rolling 24 hours**. It never calls AI, runs a backtest, queues a Strategy Candidate or changes the PAPER/LIVE trading stack.

When enabled, Learning logs `historical_auto_candidate_precommit created=… existing=… ineligible=… quota_blocked=… errors=… queued=0 jobs_started=0` and runs the existing strict `historical_independent_preflight`. Future independent validation begins after both source discovery **and** the actual database commitment. No historical windows inspected to create the original hypothesis may serve as fresh holdout evidence. Existing engine gaps (fresh continuous 1m/5m bars, source-bound runner ranges, full economic/evidence gates) still prevent automatic historical validation or promotion. **Do not turn on the switch on VPS without separately deciding that automated immutable proposals are wanted.** Tests: `test_historical_auto_candidate_precommit.py`, `test_historical_auto_candidate_precommit_db.py`.

### DeepSeek Quant completion headroom and reliability counters

Quant continues to use DeepSeek Flash with `reasoning_effort=low`, but the
first-pass `max_tokens` budget is now **6144** (formerly 4096) so the
shared thinking+completion token limit has room for final JSON. The existing
bounded second attempt stays non-thinking at 2048 tokens; malformed and
truncated outputs are still charged to `ai_usage` and the neutral Python
fallback remains after two invalid responses. This change does **not**
alter prompts, deterministic quant evidence, PAPER/LIVE, or Risk Guard. It
may raise first-call token cost. A production improvement is *not* proven
until live retry/fallback rates and cost are compared after rollout.

The real `AI budgets` tile now includes a diagnostic **DeepSeek Quant
reliability** row with UTC-day first calls, retries, retry percentage and
invalid-output Python fallback counts, read from `ai_usage` and
`intelligence_outputs`. Missing/contradictory telemetry displays
unavailable; counters are not provider-billing reconciliation and may omit
failed HTTP requests with no usage. No schema migration is necessary.

### Post-precommit finalized candle capture (PR #302)

A separate, default-off `LEARNING_PROSPECTIVE_CANDLE_CAPTURE_ENABLED=false` flag permits Learning to **copy only recent finalized Kraken 1m/5m candle versions** from existing `finalized_candle_versions` (written by the regular market-data worker) into `historical_candles`. It never contacts another AI or market API. Both the research discovery and automatic immutable precommit features must already be enabled, and the source-pinned preflight/contract must verify the frozen candidate. The capture requires a whole UTC day after the candidate's commit, only reads the last **15 minutes** of indexed source history, requires capture to occur at least 2 minutes after the exchange candle closed, and bounds every symbol query to **129 candidate rows**. Historical row writes are INSERT-only with ON CONFLICT DO NOTHING; differing existing OHLCV causes a transaction failure and a visible error (no silent correction). Source provenance remains in the existing immutable finalized-candle ledger. No DB migration, new service, or new API key is needed.

This is **capture, not continuity certification**. Missing bars remain missing. PR #301's independent daily 1m/5m probe reports gaps and strict cross-timeframe mismatch; passing one day never proves full-period integrity. Some Kraken data or sampling schedules may produce gaps and never pass. There is deliberately **no** auto-execution bridge to the parameter-genome runner, OOS research jobs, challenger promotion, PAPER, or LIVE. The full new multi-year independent period and its holistic point-in-time/cost/regime validation remain future blockers. Enable the flag on VPS only after verification of market-data provenance and existing services; inspect `[learning] prospective_candle_capture` logs before relying on this captured history.

### Prospective source-pinned validation contract & bounded data integrity (PR #301)

`historical_prospective_validation_contract.py` derives a **non-executable**, fingerprinted discovery/holdout validation contract from an already verified, immutable candidate precommit and the existing independent preflight. Every `evaluation_start`/`evaluation_end` is source-specific and strictly after the later of the hypothesis/source evaluation and database-assigned candidate commitment time. Both BTC/USD and ETH/USD get identical future periods and existing cost/structure/purge/embargo walk-forward protocol floors. **The legacy global 2019–2026 evaluation settings are never reused as new evidence.** Contract is a design input only; the existing isolated parameter-genome runner still has no approved, verified binding to the frozen candidate and cannot enqueue this research track.

`historical_prospective_data_quality.py` audits **at most the first fully completed prospective UTC day** per eligible source symbol once actual historical_candles 1m/5m bars extend to that day. It uses two index-ranged, row-capped PostgreSQL reads (1441 1m and 289 5m maximum); checks every expected timestamp, finite/sane OHLCV and strict 1m-to-5m consistency. It **never** reads retrospectively selected source windows, starts imports/backfills or treats a good day as proof of continuous history over the complete discovery/holdout spans. Present historical_candles may lack fresh post-October-2026 data, so the probe can remain `not_observed` until an independently vetted future ingestion path exists. These checks are read-only, share the existing Learning preflight flag and do not create queues, tests, signals, candidates, changers, PAPER/LIVE permissions or trading decisions.

**Remaining blockers for independent execution:** a safe prospective ingestion and finalized data/provenance feed, a full continuous 1m/5m range audit for *both* markets, a production-grade runner with an explicit precommit-verified date/candidate identity binding, point-in-time signal consistency, cost-aware parent/child cross-symbol comparison, purge/walk-forward, regime safety, and Evidence Policy. No auto-validation or historical job is enabled here.

### Independent Historical Validation + Immutable Candidate Precommit (research-only, no queue)

When `LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED=true`, Learning runs `historical_independent_validation.py` for at most ten existing research hypotheses. It reads the original completed walk-forward experiment, the immutable precommit (if any), and the latest indexed Kraken 1m/5m candle timestamps. It does not scan millions of candles, submit research jobs, create TradingCenter Strategy Candidates, activate strategies, or touch PAPER/LIVE.

**Migration 084:** `084_historical_research_candidate_precommits.sql` introduces a separate append-only, one-per-hypothesis frozen candidate record. The database assigns `committed_at`, enforces source identity and prohibits UPDATE/DELETE. `historical_candidate_precommit.py` exposes an **explicit operator-only** create method; Learning does not call it. A proposal must identify one permitted, historically reconstructable parameter, one direction, one in-bounds child value and the exact immutable source hypothesis. The complete runtime seed and exactly one modified child parameter are fingerprinted; risk-sizing, market-regime hindsight and historically unavailable News/Macro weights are excluded. Missing, mismatched or drifted commitments block admission. The new table/migration must be present **before** deploying/restarting the new Learning code on a VPS with this discovery flag enabled.

**Independent time boundary:** the first full UTC day strictly after the latest of original source-window end, completed source-experiment evaluation end, hypothesis creation **and the database-created candidate commitment timestamp**. Earlier bars, including July–October 2026, are not fresh evidence for hypotheses selected in October 2026. The protocol reserves separate discovery and untouched holdout periods, each of minimum `RESEARCH_WALK_FORWARD_TRAIN_DAYS + RESEARCH_WALK_FORWARD_TEST_DAYS * RESEARCH_CHALLENGER_MIN_WINDOWS + RESEARCH_WALK_FORWARD_EMBARGO_DAYS * RESEARCH_CHALLENGER_MIN_WINDOWS`. Configured evidence floors are preserved.

The preflight returns `missing_or_invalid_frozen_candidate_precommit` if no fixed candidate has been explicitly committed, `waiting_for_new_independent_history` when either timeframe lacks sufficiently new candles, or `fresh_timestamps_not_continuity_or_candidate_proof` when the latest bar date alone is inadequate. **All three block the queue.** Before a real validation hand-off, the existing isolated runner still needs a strictly source-anchored date override and evidence of continuous 1m/5m quality, precommitted point-in-time conditions, cross-symbol/cost-aware paired comparisons, regime safety and complete Evidence Policy checks. Neither precommit nor preflight is a claim of improved profitability. See tests `test_historical_independent_validation.py` and `test_historical_candidate_precommit.py`.

### Historical Research Hypothesis Discovery (research-only, default off)

The optional `LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED=false` Learning-worker track reads **already completed** walk-forward experiments (`research_experiments` and their persisted `research_experiment_windows`). It never reruns 2019–2026 history, asks an AI provider, queues an execution, changes an agent, or creates an executable `strategy_candidates` row. Migration `083_historical_research_hypotheses.sql` provides a deduplicated **append-only research ledger**; an atomic PostgreSQL advisory lock limits admission to **two new research questions per rolling 24 hours**, also across process restarts. Repeated experiments for the same strategy and symbol are not treated as independent evidence.

Discovery requires >=20 fully evaluated, chronological, non-overlapping test windows and >=2 windows plus >=5 trades in a non-profitable retrospectively labeled trend/volatility group. The worst supported group becomes **one falsifiable, research-only question**, preserving all source-window indexes, trial count, return evidence, and source experiment identity. This is descriptive *selection* only: retrospective regime labels cannot be traded, the source experiment cannot count as out-of-sample validation, and this track grants no PAPER or LIVE authority. **No next-stage backtest is queued:** a fresh, temporally independent test and a precommitted, point-in-time-reconstructable signal are prerequisites for a future hand-off to the existing Research/Challenger pipeline. This intentionally prevents promoting discoveries from already-inspected 2019–2026 windows as new proof.

Rollout: apply migration 083 before enabling the flag, confirm Learning logs `historical_research_discovery`, inspect `public.historical_research_hypotheses` as *unvalidated* research questions, and leave PAPER/LIVE/Risk Guard unchanged. The default-off flag means merging code alone does not activate discovery. Test file: `backend/tests/test_historical_research_discovery.py`.

## Historical checkpoint: 2026-10-11 (API release and Advisor)

**Historical checkpoint, confirmed on the VPS on 2026-10-11.** The API release `7518f22` and its rollback pointers below are long superseded (current releases: [Current state](#current-state-as-of-2026-10-25)).

| Area | Verified result | Scope / limitation |
| --- | --- | --- |
| Advisor cold-signal autonomous research (#293) | PR #293 merged to `main` as `7518f22cff2586d405fa527a631e8b9e205be119`; 98 focused tests passed, 4 skipped. | Implementation and test success are **not** proof of a profitable strategy or a completed autonomous research cycle. |
| Learning Worker | `tradingcenter-learning.service` restarted `active`; startup logs showed `advisor_followup=True`, `advisor_auto_hypothesis=True`, and `auto_strategy_evolution=True`. | Observed evolution attempts were still skipped due to missing parent provenance / insufficient evidence; no strategy mutation or execution authority was granted. |
| Cold normalization hypothesis source | Read-only production database call to `PostgresAgentAdvisorRepository._cold_normalization_candidates` succeeded with `COLD_SOURCE_OK`, five agents inspected and two candidate rows returned. | Research hypotheses only. Their downstream scheduling, validation, economic benefit and eventual promotion have **not** been proven end-to-end in production. |
| API release `7518f22` | Isolated release import succeeded; 98 focused tests passed / 4 skipped; FastAPI smoke returned `GET /health = 200` and unauthenticated `GET /v1/advisor/report = 401`. | The expected `401` tests the authentication boundary, **not** the authorized Advisor report contents. One non-blocking Starlette/httpx deprecation warning remained. |
| Production API cutover | `tradingcenter-api.service` switched to the detached `/opt/tradingcenter/releases/7518f22cff2586d405fa527a631e8b9e205be119/backend` via systemd override; API remained `active`, `NRestarts=0`, with `200/401` HTTP checks and no startup errors in the inspected logs. | Cutover health was verified; wider authenticated API / learning integration still needs observational checking. |
| Final release registration | VPS printed `RELEASE_VERIFIED`; `/var/lib/tradingcenter-release/api-verified` now contains the full `7518f22` SHA, and the pending marker was removed. | This is the verified production **API** version, not proof that every worker is on an identical release. |
| Rollback recovery | Detached candidate `0f2b271971d51b7f0b41cc21a96168a9404cd535` was staged with its own Python environment and Uvicorn launcher; local `health=200` / `advisor=401` checks passed. VPS retains `api-rollback-sha` and `api-rollback.conf`. | A recovery target is available, but the full failure-and-rollback path was **not** fault-injection tested on the live API. The previous legacy verified release `7e48652` lacked the Advisor endpoint (`404`) and is not the appropriate functional rollback. |

**Temporary operational implementation (complete for this one cutover, not a reusable deployment solution):** the VPS-only `/var/lib/tradingcenter-release/api-safe-cutover.sh` performed a guarded switch, health checks and a rollback attempt on failure. The deployed override is `/etc/systemd/system/tradingcenter-api.service.d/90-tradingcenter-release.conf`. These VPS-local files are **not** a replacement for a tested, version-controlled release manager in the repository. This deployment did **not** change PAPER/LIVE modes, Risk Guard policy, database migrations or trading-worker services.

**Planned next work as of 2026-10-11 (historical list).** Status 2026-10-25: items 1–5 have since been delivered in the repository: `deploy/api_release_switch.py` replaces existing managed drop-ins, pins rollback to the previous verified release, verifies before promoting `api-verified`, and has `recover` and `adopt` (PR #428); see `docs/api-release-operations.md`. The VPS-local `api-safe-cutover.sh` above is no longer the procedure. Item 6 (end-to-end Advisor learning) is still open.

1. **Harden the existing release manager**, `deploy/api_release_switch.py`, rather than adding a second framework. The current repository rollback removes the override and falls back to the mutable `/opt/tradingcenter/app`, which can point to newer code and is not a pinned rollback. The current activation also refuses an existing managed drop-in, so it does not support the now-normal persistent-release state.
2. **Introduce explicit verified-release transitions**: determine the last verified detached API SHA, validate both release directories and executable dependencies, allow a controlled replacement of an existing managed drop-in, use an atomic state/override update and locking, and pin rollback to the previous known-good isolated version. Preserve recoverable state if rollback itself fails.
3. **Make verification part of the deploy contract**: check the running process's actual release directory, service state, health `200`, protected Advisor `401`, and recent startup errors; only promote `api-verified` and clear `api-cutover-pending` when the final checks succeed. An authenticated Advisor read requires a separate authorized test.
4. **Extend `backend/tests/test_api_release_switch.py`** with isolated/mock tests for sequential releases, existing drop-ins, failed start, failed health check, interrupted cutover, rollback failure and idempotent state handling. Avoid unnecessary GitHub Actions consumption; validate locally/VPS without touching PAPER workers.
5. **Implement through a reviewed PR**, update operator documentation and merge only after approval. Do not modify the already-running `7518f22` service merely to deliver documentation or unit-test changes.
6. **Verify Advisor learning end-to-end** from a genuinely admissible cold/loss-only hypothesis through bounded research queue, persisted result and evidence gate. Inspect actual skip reasons and the 24-hour admission budget. Do not fabricate original entry genomes, relax sample gates, rerun the entire 2019–2026 backtest without new evidence, or confuse research generation with profitable strategy learning.

**Unverified production detail (as of 2026-10-11):** the prior prospective parent-epoch feature's migration `082_paper_learning_parent_epochs.sql` and eligible cohort enrollment still required a dedicated read-only VPS/database audit; repository implementation and restarted Learning Worker alone do not establish successful migration or cohort eligibility. Status 2026-10-25: migration 082 is in the ledger (the 2026-10-22 inventory verified 079–105); eligible cohort enrollment is still not verified.

## Prospective PAPER learning parent recovery (repository implementation; production epoch eligibility not yet verified)

The Learning Worker now records append-only `paper_learning_parent_epochs` by lineage and symbol. Prospective enrollment is based on recent PAPER decisions and open PAPER positions **before** closed-trade outcomes are considered. Each period's boundary comes from PostgreSQL time and cannot be moved backward or edited to favor results.

When existing historical PAPER research is blocked by missing or incompatible original entry genomes, Learning attempts the existing provenance-only recovery first. An independent coverage audit then compares closed `position_episodes`, `trade_learning_outcomes`, BUY decision provenance and linked PAPER fills for a prospective period. Original entry decision IDs, symbol, agent, stored genome, fingerprint and strategy version must agree. Missing coverage, mixed identities, risk overlays or unsupported parent genomes fail closed. The prior 13 historically unproven momentum-day episodes remain unchanged and do not become trusted evidence through date inference.

A structurally incomplete BUY decision can freeze a **new future** epoch, leaving earlier epochs intact and excluded from the new cohort. The ordinary immutable analysis, candidate deduplication, admission quotas, research/validation and promotion gates remain mandatory; the recovery path has **no execution, Risk Guard, PAPER mutation or LIVE authority**. A minimum of 15 observations is only the separate loss-only *research* trigger; ordinary statistically supported evolution still requires its original evidence floors.

**Rollout requirement:** apply migration `082_paper_learning_parent_epochs.sql` through the reviewed migration runner **before** updating/restarting the Learning Worker. Do not replay older migrations against a legacy VPS or switch execution modes. The implementation was tested against a disposable PostgreSQL database; code in the repository and passing tests do not establish that a production epoch has enough faithful evidence. (Migration 082 itself is applied: inventory 2026-10-22.)

## Self-learning chain and execution-provenance status

This section describes what the self-learning chain implements. Its "VPS-verified" remarks are from the dates of the respective rollouts; the current release and migration state is in [Current state (as of 2026-10-25)](#current-state-as-of-2026-10-25).

The controlled self-learning chain is implemented through **Champion PAPER Activation v1**:

```text
Research source
    -> deterministic extraction / feature resolution
    -> historical validation / walk-forward
    -> immutable Strategy Version
    -> eligible Challenger
    -> PAPER Shadow
    -> Promotion Gate v2
    -> Champion registry transition
    -> immutable PENDING PAPER activation
```

A promoted Champion still receives **no automatic trading authority**. `PAPER_CHAMPION_EXECUTION_ENABLED` remains the global execution kill switch and activation requires explicit operator approval.

Stateful/history-based `research_rule_spec_v1` PAPER execution is implemented for the exact current ACTIVE Champion. The runtime uses `public.finalized_candle_versions` as canonical immutable provenance, persists per-decision history audits and fails closed on missing history, cutoff/provenance mismatches or wrong Strategy Version.

Execution provenance hardening is implemented and VPS-verified. Risk Guard now persists the pre-policy requested notional separately from the approved notional, each runtime position has a canonical `position_episode_id` shared across its fills and learning outcome, and Kraken WebSocket v2 quotes are stored as append-only `realtime_market_observations`. New PAPER decisions are FK-bound to the exact observation used; executed trades carry both the exact `market_observation_id` and their canonical `position_episode_id`.

Current execution/provenance hardening rollout status:

1. requested vs approved notional: implemented and VPS-verified;
2. canonical `position_episode_id`: implemented and VPS-verified;
3. append-only realtime market observations: implemented and VPS-verified;
4. stable seed/agent identity: implemented;
5. normalized ID/FK provenance across decision, execution and learning records: implemented;
6. execution-path provenance hardening: implemented;
7. Confidence Calibration v1: implemented, deployed and VPS-verified; the latest 53-observation run has 0 successes / 53 failures and therefore correctly reports `INSUFFICIENT_CLASS_SUPPORT` rather than granting calibration authority;
8. Execution Order/Fill Identity + Order Lifecycle v1: implemented, deployed and VPS-verified. Migration `072_execution_order_lifecycle.sql` created append-only `execution_order_events` plus the derived `execution_order_aggregates` view. Existing 106 PAPER orders were backfilled into 106 lifecycle events; all 106 aggregates currently report zero remaining quantity. Venue capability validation is active inside the existing `ExecutionVenue` boundary without adding a new strategy/Risk Guard veto. `tradingcenter-api`, `tradingcenter-colony` and `tradingcenter-realtime-execution` are active and the post-deploy execution error check returned `NO_RECENT_EXECUTION_ERRORS`. Historical migration-072 orders intentionally contain only their known terminal `filled [migration_072_backfill]` event; the migration does not invent unobserved historical `submitted` events. Fresh PAPER orders persist the full `submitted -> filled` lifecycle naturally; no synthetic trade is required.
9. Runtime Recall / Protective Exit / Decision Provenance hardening: implemented, merged in PR #230, deployed and VPS-verified. A Colony integration test proves `trade_learning_outcomes -> runtime recall -> persisted agent_decisions.strategy_snapshot`; a Protective Exit integration test proves `protective exit -> ExecutionVenue -> canonical apply_fill/order lifecycle`; Decision Provenance read model v4 reads `execution_order_events` and derived `execution_order_aggregates` directly from the canonical execution store and exposes them in the existing Provenance UI. VPS verification passed all 28 focused tests, the real-database provenance smoke returned `decision-provenance-read-model-v4` with linked order events/aggregate data, and no duplicate execution or learning subsystem was introduced.
10. Learning/risk/provenance hardening v1: implemented, merged in PR #231, deployed and VPS-verified on `main` commit `2e0c1cf`. Closed Learning now consults canonical C4/evolution history and applies an explicit `NOVEL / VARIANT / RETEST_ELIGIBLE / DUPLICATE_NOOP` gate without a second hypothesis registry. Champion Health v1 evaluates the exact current Champion's forward `trade_learning_outcomes` as read-only `HEALTHY / WATCH / DEGRADED / INSUFFICIENT_EVIDENCE` context and is observed by the existing PAPER Shadow worker without gaining rollback or execution authority. Correlated Exposure Context v1 reuses open PAPER positions plus recent 60m market candles and is persisted inside the existing Risk Guard audit snapshot with `risk_guard_effect=false`. Decision Provenance v5 adds source-grounding explanations for AI outputs using existing quant snapshot IDs, Market Intelligence snapshots/source manifests and source URLs; this is provenance linkage, not a semantic fact-check, and creates no separate grounding ledger. Focused VPS verification passed `45` tests; `tradingcenter-api`, `tradingcenter-colony` and `tradingcenter-paper-shadow` all restarted active, and the five-minute post-deploy log check returned `NO_RECENT_ERRORS`.
11. Selection Bias Evidence + Economic Surprise v1: implemented in repository code. Walk-forward summaries now persist observational PSR/Deflated-Sharpe trial-count proxy evidence from OOS test-window returns and carry real sweep trial counts through the shared runner; the evidence has no Challenger, Promotion Gate, Risk Guard, sizing, PAPER or LIVE authority. PBO remains explicitly unavailable until matched competing variants exist on identical partitions, and CPCV remains deferred until a separately frozen combinatorial-path protocol exists. Market Events can optionally ingest a consensus economic calendar and persist `actual / forecast / previous` plus deterministic surprise magnitude; market direction is deliberately not inferred from the sign of the macro surprise. The calendar source is default-off and requires explicit operator configuration.
12. Trading hardening v1: **COMPLETE, merged, deployed and VPS-verified.** Recursive Indicator Stability compares the exact Quant implementation at one candle cutoff across 60/120/250/500/1000-candle histories, while EMA200 and EMA200 distance are evaluated only from 500 candles onward to avoid false warmup drift. Final real-data VPS verification returned `PASS` for both BTC/USD and ETH/USD; EMA200 max drift was `0.016563%` for BTC and `0.019924%` for ETH, using only 500/1000-candle comparisons. The diagnostic remains observational with zero execution authority. Portfolio Heat Evidence v1 derives current stop-risk from open PAPER positions, persisted stops and current marks, exposes it in the existing Portfolio tile and records projected post-BUY heat inside the existing Risk Guard audit with `risk_guard_effect=false`; deployment smoke verified the current FLAT state correctly as zero heat when no positions were open. A shared UTC clock seam standardizes domain-time fallbacks in Quant, Risk Guard, lifecycle, holding, protective execution, Colony and monitoring while preserving explicit `now=` injection and exchange-observed timestamps. Final focused VPS checks passed and the API restarted `active` with `NO_RECENT_ERRORS`.
13. Autonomous Strategy Evolution v1 (PAPER): implemented in repository code, **default-off in repository configuration; explicitly enabled for the VPS Learning Worker as of 2026-10-10, but still evidence-blocked** (flags verified `true` on 2026-10-27, inventory #115; no Challenger has come this way yet). PAPER outcomes can now continue — behind three explicit flags — through Learning Analysis / Knowledge into bounded, deterministic, evidence-gated research (rule track: C4 → D4/E1–E4; parameter track: post-trade candidate → registry-bounded one-parameter sweep with discovery + holdout halves) and, when the full locked validation order passes, into one immutable Strategy Version and one `marked_eligible` Challenger in the existing registry. PAPER Shadow, Promotion Gate, Champion Health, rollback and PENDING activation are unchanged; PENDING → ACTIVE still requires `operator_approved=true` + `no_lookahead_approved=true`. See [Autonomous Strategy Evolution v1](#autonomous-strategy-evolution-v1).


Automatic Champion rollback v1 is implemented behind a default-off flag and may only restore the previous Champion registry version plus a PENDING rollback activation after the exact ACTIVE Champion agent has `execution_halted=true`. The persisted halt reason is audit provenance, not a second trigger filter. Automatic ACTIVE authority remains locked; regime-controlled Champion routing and LIVE exchange execution remain locked.

## Historical checkpoint: 2026-10-10 (VPS and autonomous learning)

**Historical checkpoint (2026-10-10). Snapshot, not proof of profitability.** PRs #285–#291 have been merged. VPS was updated to `0f2b271` (PR #291), and `tradingcenter-learning.service` restarted with `active` status. The last inspected Learning cycle persisted **8 PAPER analyses**, reported **0 analysis/evolution errors**, skipped all **8 strategy evolution attempts** and queued **0 autonomous research runs**. Infrastructure completion is not evidence that any strategy improves or makes positive net returns.

| System | Verified status and remaining limitation |
| --- | --- |
| Kraken history/realtime, Quant, market structure, shared AI, PAPER Colony, Risk Guard and simulated execution | Implemented; core PAPER execution and exact market/order/position provenance previously VPS-verified. This does not establish that every seed currently trades or makes money. |
| Outcomes, Learning Analyzer, loss/failure diagnostics and automatic worker | Implemented. The worker completes dataset-fingerprinted analyses and records explicit skip reasons. |
| Loss-only triggers, bounded historical research plans, 1m/5m integrity preflight and persisted queue budget (#285–#289) | Implemented; separate opt-in enabled on VPS. Admission allows at most **one new loss-only parameter-genome run per rolling 24 h** and none while parameter-genome research is queued/running. No new run was admitted in the last observed cycle. |
| Parent-cohort diagnosis (#290) and recovery from frozen original entry decisions (#291) | Deployed, reporting missing or unfaithful parent provenance, failing closed. No missing historical genome could be reconstructed from the original snapshots. |
| Walk-forward/discovery/holdout, Strategy Version, Challenger, PAPER Shadow and Promotion Gate | Implemented, not proven to complete an autonomous improvement cycle with the latest loss-only evidence. |
| Champion activation and LIVE | Champion ACTIVE still requires operator approval and execution kill-switch permission. LIVE exchange execution is **not implemented**. |

### Blocking historical parent evidence (verified on VPS, 2026-10-10)

| `momentum-day` | BTC/USD | ETH/USD |
| --- | ---: | ---: |
| Outcomes with known, coherent `legacy_sizing_only` entry genomes | 16 | 11 |
| Outcomes missing `entry_genome` | 7 | 6 |
| Successfully reconstructed from original entry-decision snapshots | 0 | 0 |
| Missing-genome outcomes with a saved strategy version, outcome fingerprint or linked decision fingerprint | 0 | 0 |
| Existing minimum cohort size | 15 | 15 |

Known cohorts differ from the seed by legacy `entry_cash_pct` sizing semantics. BTC's **16 known outcomes** meet the raw 15-observation floor, but both symbols are **still blocked** by `missing_trade_parent_provenance` because other historical episodes lack identifiable parents. ETH has only 11 known episodes. PR #291 reports `verified_from_decisions=0` and `original_entry_decision_genome_missing` for all 13 unidentified episodes. Identity recovery from the inspected canonical sources is exhausted; neither original snapshots nor stored version/fingerprint columns contain a trustworthy identity for these episodes.

**Never fabricate parent genomes, silently drop unidentified losses, choose cohorts by profit/outcome, lower sample/economic gates or grant automated execution authority.** Assess fixed, independently justified time/identity eligibility for a research-only known-parent cohort and retain a separate explicit ledger of excluded/unattributable history. A raw 16-trade count does not establish profitable or unbiased validation. See `docs/advisor-autonomous-activation.md`.

## What is built

| Area | Current implementation |
| --- | --- |
| Authentication | Supabase Auth, SSR sessions, protected FastAPI `/v1/*` routes |
| Dashboard | Live system state, agents, risk, AI cost, learning, research, backtests and trading chart |
| Windows desktop | Tauri 2 / NSIS shell using the same Next.js dashboard |
| Market data | Kraken Spot public REST ingestion plus Kraken WebSocket v2 realtime quotes for BTC/USD and ETH/USD; latest-price cache is retained while exact realtime observations are persisted append-only |
| Realtime PAPER protection | Kraken Spot WebSocket v2 quote path for stop loss, take profit and max-hold exits, with exact triggering observation provenance |
| Quant | Deterministic 1m / 5m / 15m / 60m Quant plus 4h / 1d market-structure context; Recursive Indicator Stability v1 compares identical cutoffs across multiple history lengths without execution authority |
| Market structure | Confirmed pivots, clustered support/resistance zones and point-in-time regime metadata |
| Shared AI intelligence | DeepSeek Quant interpretation, DeepSeek Flash Macro (thinking disabled) with optional point-in-time FRED grounding, Claude Critic, optional Gemini news classification, optional OpenAI synthesis |
| PAPER colony | Seed agents, genomes, deterministic strategy requests, lifecycle, reproduction and mutation; `balanced-day`, `conservative-day` and `macro-swing` use versioned 4h/1d higher-timeframe entry filters without adding 4h/1d to the weighted short-horizon score. On 2026-10-20 `conservative-day` and `news-reactive-day` were operator-paused (`status = 'paused'`, see `docs/agent-lifecycle-policy-v1.md`); on 2026-10-22 the pause was lifted for Agent #1 only (`conservative-day`, `agent_number` 1, `docs/agent1-autonomous-trader.md`), while `news-reactive-day` stays paused; `balanced-day` and `macro-swing` remain active. Colony-wide guards were `max_daily_loss_pct=0.10` and `max_exposure_pct=0.60` on the VPS (2026-10-20 colony log) and were switched off (`0`) on 2026-10-20 at 18:41 CEST for per-agent risk, see `docs/architecture.md` "Per-agent risk" |
| Risk Guard | Per-trade sizing, drawdown/lifecycle caps, cooldowns, total exposure and daily-loss controls; audit records preserve requested notional separately from approved notional. Portfolio Heat Evidence v1 records current/projected stop-risk observationally with no Risk Guard effect. Confidence Calibration v1 measures Brier/reliability evidence from closed PAPER episodes but has no authority to change thresholds |
| Post-trade learning | Forward labels, MFE/MAE, barrier outcomes and canonical `position_episode_id` linkage across PAPER fills and learning outcomes, plus deterministic raw/benchmark/excess-return attribution, descriptive cost-drag attribution (market reference → slippage → fees → AI cost → economic return) and AI-shadow outcomes |
| Alternative venue shadow | Non-executing OKX EEA PAPER venue economics for the same closed PAPER episodes; persists simulated fee/slippage/economic return against the reconstructed source-market path without changing Risk Guard, PAPER fills or LIVE authority |
| OKX venue observer | Public OKX EEA `bbo-tbt` + `books5` observer for BTC-USDT and ETH-USDT; stores sampled spread/depth evidence only, with no order authority and no change to Kraken PAPER execution |
| Execution provenance | Point-in-time Kraken WebSocket market snapshots (bid/ask/last) persisted at PAPER execution events; position episode identity tracking (opened_at/closed_at per agent+symbol) for append-only audit provenance |
| Research Learning | Video, YouTube, image and text sources with source-aware multimodal routing; a whole text PDF (no OCR) or DRM-free EPUB book becomes one `document` source with the stored original, full-text sections with page/chapter locators, extracted figures, duplicate detection and `keep_source` retention (`docs/research-document-books.md`, `docs/architecture.md` "Research source uploads") |
| Feature Builder | Native aliases, safe expressions and source-grounded historical/stateful feature specs |
| Capability Registry | Machine-readable, provenance-backed inventory of features, timeframes, data fields/sources and execution capabilities with per-capability fingerprints; descriptive only, never execution authority |
| Capability Operationalization Policy | Deterministic B1 policy decisions for capability gaps: auto-build eligibility, operator/re-extraction routing and append-only provenance; no proposal/build/PAPER/LIVE authority |
| Capability Approval Gate | Fingerprint-bound B2 auto/operator gate with append-only review audit; manual approval authorizes remediation only, while generator handoff requires a fresh B1 AUTO_BUILDABLE decision |
| Capability Feature Generator | B3 declarative research-only generator: re-verifies B2-eligible feature specs, persists immutable generation provenance and promotes only the exact non-stale proposed registry spec to verified |
| Capability Center (Kapabilitetscenter) | Dashboard view of capability gaps: per-candidate cases grouped by feature and diagnosed cause, deterministic class/cause/certainty with facts kept apart from hypotheses, statuses proven by queued or leased jobs (never "working" from a policy flag), a deterministic redacted prompt for ChatGPT/Claude Code, an on-demand `capability_diagnosis` AI analysis and an operator-approved, scope-limited AI code repair in GitHub Actions that ends in a draft PR (off by default; never merges or deploys). See `docs/capability-center.md` |
| Research Timeframe Synthesis | B4 shared deterministic in-memory synthesis for approved research timeframes (30m←15m, 180m←60m), with complete UTC-aligned closed buckets and identical validation/process-runner semantics |
| Historical validation | No-lookahead validation, checkpoints/resume, walk-forward and isolated heavy research runner, plus observational PSR/Deflated-Sharpe trial-count proxy selection-bias evidence from OOS windows; no execution authority |
| Closed Learning Evolution | Persisted F4 handoff from C4/D1–D3 into D4 → E1–E4 parent-vs-child research, with paired E4 evidence written back to Knowledge Bank; zero PAPER/LIVE authority |
| Controlled PAPER Experiments | Immutable definitions + fixed Control/Treatment cohorts with operator-gated bounded runtime sizing effects (`PAPER_EXPERIMENT_RUNTIME_ENABLED`, `entry_cash_pct` 5–10 % v1) applied only to an ephemeral Risk Guard genome view; exposures are recorded only when the assigned effect was actually applied, while stored genomes, signals, Champion identity, Risk Guard rules and execution/promotion/LIVE authority remain unchanged |
| Decision Provenance | Read-only chain across Strategy Version/Knowledge provenance, runtime AI outputs, exact realtime market observation, deterministic decision, Risk Guard, canonical execution order/fill IDs, position episode, PAPER trade rows and learning outcomes; runtime Knowledge consumption is never claimed unless explicitly persisted |
| Market Intelligence Snapshots | Operator-gated background ingestion of immutable news/event + point-in-time FRED context; current VPS PAPER rollout is enabled and end-to-end verified. Each consuming Intelligence run is FK-bound to the exact persisted snapshot used; optional consensus economic-calendar releases add actual/forecast/previous and deterministic surprise magnitude without inventing market direction |
| Challenger registry | Immutable strategy versions and challenger eligibility |
| PAPER Shadow | Champion-vs-Challenger comparison with no execution authority |
| Promotion Gate v2 | Frozen evidence snapshot and PROMOTED / REJECTED / DEFERRED / INVALIDATED lifecycle decision; since `promotion-gate-v2` (2026-10-20) the historical benchmark check is raw benchmarks OR the risk-adjusted path of `challenger-eligibility-v2`, and on that path window consistency may use the median over exposed windows (see `docs/architecture.md`) |
| Champion PAPER Activation v1 | Immutable PENDING activation, append-only authority state and exact promotion provenance |
| Research diagnostics | Research Candidate Failure Diagnosis v1, Exit/Entry Failure Analyzers, rule behavior/threshold attribution, feature-loss associations, regime/symbol analysis, diagnosis confidence, counterfactual recommendations/review, staged-entry/scale-in and profit-protection research |
| AI contamination diagnostics | Masked historical probe infrastructure with no promotion authority |

## Runtime architecture

```text
Kraken REST / WebSocket
        |
        v
Market Data
        |
        +--------------------------+
        |                          |
        v                          v
Deterministic Quant          Realtime PAPER prices
                              + append-only observations
        |                          |
        v                          v
Market Structure / Regime    Protective exit worker
        |
        v
Shared AI Intelligence
        |
        v
Agent strategy request
        |
        v
Champion Activation Gate
        |
        v
Risk Guard
        |
        v
PAPER execution
        |
        v
Post-trade learning
```

Research is a separate authority domain:

```text
Video / YouTube / Image / Text / PDF / EPUB
        |
        v
Research ingestion
        |
        v
Transcription / vision / rule extraction
        |
        v
Feature Builder / Feature Engine
        |
        v
Historical validation / walk-forward
        |
        v
Strategy Version / Challenger
        |
        v
PAPER Shadow
        |
        v
Promotion Gate v2
        |
        v
PENDING Champion activation
```

No research step may bypass the activation boundary, Risk Guard or PAPER execution controls.

## Core backend areas

### Market data and deterministic analysis

- `backend/app/services/market_data/` — Kraken REST/WebSocket integration and market persistence.
- `backend/app/services/quant.py` — deterministic Quant calculations.
- `backend/app/services/market_structure.py` — support/resistance and pivot structure.
- `backend/app/services/market_regime.py` — point-in-time regime metadata.
- `backend/app/workers/market_data.py` and `quant.py` — scheduled ingestion/calculation.

### Intelligence and AI

- `backend/app/ai/` — provider catalog, provider clients and budget controls.
- `backend/app/services/intelligence.py` — shared Intelligence pipeline.
- `backend/app/workers/intelligence.py` — Intelligence worker.
- `backend/app/workers/market_intelligence.py` — operator-gated Market Intelligence snapshot worker; repository default remains off, while the current VPS PAPER rollout is explicitly enabled.
- `backend/app/services/market_intelligence_snapshot.py` — immutable source/timestamp/fingerprint snapshot contract.
- `backend/app/services/economic_surprise.py` — deterministic actual-vs-consensus surprise normalization; no directional market inference.
- `backend/app/services/ai_contamination_probe.py` — diagnostic contamination probing.

VPS rollout status for Market Intelligence Snapshots (historical checkpoint, as last documented with the 2026-10-07 E2E verification; not re-inventoried since):

- `MARKET_INTEL_SNAPSHOT_ENABLED=true`;
- `tradingcenter-market-intel.service` is `enabled` and `active`;
- the worker persists immutable `market-intel-snapshot-v1` rows and Intelligence consumes the latest fresh snapshot instead of performing a hidden request-time Market Event/FRED fallback;
- the 2026-10-07 PAPER E2E verification completed successfully: Intelligence run `56725ffc-79c1-42cf-b6e1-4fed909ec6ca` finished with `news_provider=market_intel_snapshot`, `snapshot_available=true`, exact snapshot FK linkage and `event_risk=0.2375` propagated into all five seed lineages for BTC/USD and ETH/USD;
- the Postgres timestamp serialization defect discovered during first activation was fixed in PR #248; PR #250 added the missing regression-test import, and the focused VPS regression test passed before reactivation;
- `MARKET_EVENT_FEEDS_ENABLED=true` remains active. Fed, SEC, BLS and BEA are the current local/public inputs;
- `GDELT_NEWS_ENABLED=false` because the VPS receives persistent HTTP 429 responses even after respecting the documented request interval;
- `ALPHA_VANTAGE_NEWS_ENABLED=false` because the configured `NEWS_SENTIMENT` endpoint is premium for the current key;
- Trading Economics calendar and Gemini News remain disabled by operator decision;
- the snapshot layer has no execution, PAPER mutation, Risk Guard mutation, promotion or LIVE authority.

Snapshot-chain hardening: Claude Macro persists the timestamp-free snapshot content fingerprint (`market-intel-content-v1`) for grounding, but cache reuse is keyed by `macro-cache-input-v2`, which also hashes the actual Quant interpretation and the stable News evidence consumed by the Macro prompt. A content-identical snapshot therefore cannot reuse a stale Macro answer after Quant changes. A snapshot-missing News fallback is reported as `temporarily_unavailable`; the worker logs effective-setting provenance and exits `78` (unit `RestartPreventExitStatus=78`) when its effective environment has the worker disabled. Verify the whole chain read-only on the VPS with `backend/scripts/verify_market_intel_macro_chain.py [--wait-for-new-run-minutes 20]`.

AI output is advisory input. Deterministic Python remains the execution authority.

### Colony, lifecycle, risk and PAPER

- `backend/app/workers/colony.py` — PAPER colony orchestration.
- `backend/app/services/strategy_registry.py` — deterministic strategy registry, including `weighted_signal_v1`, `trend_pullback_v1` and `research_rule_spec_v1`.
- `backend/app/services/risk.py` — Risk Guard and recovery sizing; preserves requested notional separately from approved notional for audit.
- `backend/app/services/paper.py` — simulated fills, fees and slippage.
- `backend/app/services/postgres_repositories.py` — transactional PAPER persistence, canonical position episodes and exact realtime market-observation linkage for decisions/trades.
- `backend/app/services/paper_protective_execution.py` — protective exits.
- `backend/app/services/lifecycle.py` / `lifecycle_v2.py` — legacy and versioned lifecycle policy.
- `backend/app/services/paper_activation.py` — Champion PAPER activation and runtime compatibility.
- `backend/app/services/paper_experiments.py` / `paper_experiment_repository.py` — observation-only controlled PAPER experiment assignment, exposure tracking and outcome comparison.
- `backend/app/services/autonomous_trader.py` (+ `_risk_policy`, `_repository`, `_learning`, `_validation`) — Agent #1 Autonomous Trader v1: one agent (by id and number) decides on her own `autonomous_trader_v1` strategy without News/Macro/Chief/Critic, under a fixed external risk policy (≤ 1 % planned loss incl. costs, ≤ 15 % cash per entry, ≤ 15 % position, stop 0.5–4 %, 10 % drawdown pause, PAPER only), keeps a reference-only memory and develops validated generations G0, G1 …; activation/rollback are operator commands. All flags default off; in production since 2026-10-22 with the main flag on. Her learning/validation flags: the area document records them as off at activation, while the read-only inventory later on 2026-10-22 lists `AGENT1_AUTONOMOUS_LEARNING_ENABLED` and `AGENT1_AUTONOMOUS_VALIDATION_ENABLED` as `true`; her current generation state is UNKNOWN until checked read-only (`scripts/autonomous_trader_generation.py`). Contract: `docs/agent1-autonomous-trader.md`.

### Research Learning

- `backend/app/services/research_ingestion.py` — source validation/storage; `parse_document()` turns a text PDF (`pypdf`) or EPUB (standard library) into sections (`doc-split-v1`) and figures.
- `backend/app/services/research_media.py` / `research_vision.py` — media processing.
- `backend/app/services/research_rules.py` — source-grounded rule extraction/review.
- `backend/app/services/research_direction.py` — one side per candidate; short and ambiguous candidates are parked as `needs_feature` / `short_side_execution` (never rejected for their side, never converted to long).
- `backend/app/services/research_document_analysis.py` — PDF/EPUB books: section-by-section extraction with checkpoints, cost reservation, citation/parameter checks and a deterministic merge (`docs/research-document-books.md`).
- `backend/app/services/research_feature_builder.py` — feature resolution.
- `backend/app/services/agent_plan.py` — the agent's plan, read-only: `GET /v1/agents/{agent_id}/plan` explains the genome an agent runs (strategy kind, when it buys, when it sells, risk, whether it pays for AI) and its latest decisions; shown in the agent popup's **Plan** tab. See `docs/architecture.md`, "Agent plan".
- `backend/app/services/research_feature_engine.py` — deterministic feature execution.
- `backend/app/services/research_validation.py` — historical candidate validation.
- `backend/app/services/walk_forward.py` / `walk_forward_runner.py` — walk-forward evaluation and persisted observational selection-bias evidence.
- `backend/app/services/selection_bias.py` — PSR/Deflated Sharpe diagnostics over OOS walk-forward returns; PBO/CPCV are not fabricated from ordinary rolling windows.
- `backend/app/services/research_hub_queue.py` — `add_variant_symbol_test`: Research Hub "Testa på <symbol>" (`POST /v1/research/queue/batches/{batch_id}/test-on-symbol`) repeats an approved variant's frozen version on the other standard symbol (development blocks only, same derived candidate), so it can pass on BTC/USD and ETH/USD before "Kör full validering"; see `docs/architecture.md`, "A variant on the other standard symbol". Strategy Lab's "Vägen till Challenger" offers the same missing BTC/USD or ETH/USD test (variant or original, `research_hub_queue.original_symbols`); see "The missing symbol test in Strategy Lab".
- `backend/app/services/volatility_intelligence.py` / `monte_carlo_stress.py` / `research_robustness.py` — research-only robustness reports of stored experiments: point-in-time realized-volatility states of the real trades (Quant's `volatility_20_pct`, ATR and Bollinger bandwidth on closed candles; no implied volatility) and a reproducible block-bootstrap Monte Carlo stress test per walk-forward window with cost and market scenarios, plus BTC/ETH together on synchronized windows (`correlated_exposure`). Stored in `research_robustness_reports` (migration 104) by the Test-Robot (`RESEARCH_ROBUSTNESS_REPORTS_ENABLED`, off by default) or `backend/scripts/run_research_robustness.py`; read by `GET /v1/research/experiments/{id}/robustness` and the Research Hub popup. Strategy Lab discovery reads volatility profiles (never Monte Carlo) as `derived_analysis` attached to the experiment's existing evidence item, without the holdout or unverified provenance (`strategy_lab_knowledge.attach_volatility_profiles`). Simulations are never evidence and change no decision; see `docs/research-robustness.md`.
- `backend/app/workers/research.py` / `research_runner.py` — ingestion and isolated heavy validation.
- `backend/scripts/run_strategy_lab_candidates.py` — runs a built Strategy Lab strategy (`--family strategy-lab-<12 hex> --spec v1-5m`) through the unchanged step 5b chain; it loads the frozen candidate from the database and fails closed for anything not built by the Strategy Lab. The Test-Robot calls it for Strategy Lab profiles. `run_research_orchestrator.py discover [--force]` runs Strategy Lab discovery by hand (see `docs/strategy-lab-ai-discovery.md`).
- `backend/scripts/run_research_orchestrator.py` — Research Test-Robot: runs a JSON queue of frozen research strategies (family, spec, test period, symbols) through the step 5b `create`/`validate`/`report`/`diagnose`/`persist` chain with the entry's validation dates, symbols and `INTELLIGENCE_POLL_SECONDS`, so the results land in `research_experiments` (Strategy Lab) with the diagnose result in `summary.diagnosis`. It only proposes a `TESTED_NOT_SUPPORTED` verdict; the operator approves with `backend/scripts/apply_research_verdict.py`. Research Validation v2: a new test is a validation batch of one frozen version on five chronological blocks run automatically in order (blocks 1–4 development/validation 2020-01-01 – 2024-12-31, block 5 the locked holdout 2025-01-01 – 2026-06-30; 1m keeps its three verified short periods), each block with its own walk-forward windows inside it and real warmup before it; the verdict is the unchanged challenger gate over all development windows together. Only after the whole run does it make one DeepSeek analysis of the development blocks (`research_proposal` role, never the holdout) with up to three separate allow-listed changes; each change approved in the Research Hub becomes the next generation (a derived candidate on the development blocks, compared with its parent on the same blocks; the frozen spec is never edited), with no generation limit but one active batch per lineage. Research test profiles (`backend/app/services/research_test_profiles.py`) own strategy, timeframe, cadence and the blocks; the Research Hub only picks profile and symbol (`POST /v1/research/queue`) and shows one card per strategy and symbol with block progress, results, parent comparison, generation history and the proposals (`GET /v1/research/queue` `batches`). Entries queued before v2 keep the legacy steps (step 0 2020–2021, step 1 2022–2023, step 2 2024-01-01 – 2026-06-30) and their per-step proposal. Before validating, the robot checks `historical_candles` coverage and marks an entry without data `skipped_insufficient_data` instead of failing. Runs at 03:00, 09:00, 15:00 and 21:00 from `tradingcenter-research-orchestrator.timer`, with Strategy Lab discovery (`discover`, no backtests) at 00:00, 06:00, 12:00 and 18:00 from `tradingcenter-strategy-lab-discovery.timer` (`STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS` <= 6), or at once for a waiting card with "Kör nu" (`POST /v1/research/queue/{id}/run-now` writes `run-now.request`; `tradingcenter-research-orchestrator-now.path` starts `run --requested` under the same run lock); both from `deploy/setup-research-orchestrator.sh <sha>`. No PAPER/LIVE authority; see `docs/architecture.md`, "Research orchestrator" and "Nightly run, AI proposals and approved reruns".
- `backend/app/services/research_risk_analysis.py` — deterministic CVaR / Expected Shortfall (historical, 95 %, daily mark-to-market returns after costs, `insufficient_evidence` for small or dependent samples), liquidity stress scenarios (wider spread, higher slippage and fees, thinner candle volume with partial or skipped fills; `RESEARCH_LIQUIDITY_STRESS_SCENARIOS`) and decision-time regime performance with evidence classes, computed by the Test-Robot's `diagnose` step from the stored walk-forward results (no new backtest). A batch combines its development blocks (never the holdout); the Research Hub, Strategy Lab, the batch AI analysis, Research Learning and the Strategy Advisor read it. Research only; see `docs/architecture.md`, "Research risk analysis: CVaR, liquidity stress and regime performance". Blocks that finished before it are backfilled from their own `research_experiment_windows` with `backend/scripts/backfill_research_risk_analysis.py` (dry-run by default, `--apply` with run lock, backup and only `result.research_analysis` written).

Unknown concepts are not silently guessed. They flow into a feature-resolution/re-extraction path and fail closed when deterministic source-grounded semantics cannot be established.

Research Vision runs on DeepSeek Flash by default (`RESEARCH_VISION_PROVIDER=deepseek`, images as base64 `image_url` data URLs, schema in the prompt and validated strictly); `RESEARCH_VISION_PROVIDER=gemini` selects Gemini instead. There is no automatic fallback between them. Research Vision respects provider content filters instead of bypassing them. When the provider refuses a vision batch (Gemini's copyright/recitation filter, or DeepSeek's `finish_reason=content_filter`), the batch is split deterministically until the refused frame(s) are isolated; each refused frame is persisted as terminal `provider_content_filtered` (no visual evidence, never resent) while the rest of the batch is analyzed normally. The source continues to rule extraction with the transcript plus the remaining visual evidence, or transcript-only when every frame was refused. A job that already FAILED at `analyze_visuals` can be requeued explicitly, one job at a time, with `backend/scripts/recover_research_vision_job.py --job-id <uuid> [--apply]`; see `docs/architecture.md`.

### Required-component gate and PAPER agent diagnostics

`required-component-gate-v2` keeps the seed capability contracts (`seed_genome_capability.py`) separate from score normalization and the entry threshold. It is enforced under `active-contributors-v2` (fail-closed without a contract) and, since v2, also under `legacy-retained-v1` for every resolvable contract (all seeds): a missing required component blocks BUY with `required_component_unavailable`; it never blocks exits. Since `score-agent-availability-v2`, unavailable components never add to the score numerator, and in Python-chief mode the structurally absent chief weight is no longer kept as a neutral reserve in the `legacy-retained-v1` denominator (the legacy AI-chief engine is unchanged). New walk-forward protocols freeze `replay-decision-semantics-v2`, which replays the same score, required-component gate and 4h/1d entry filter as live (the Claude Critic veto is not replayable); older frozen protocols keep `replay-decision-semantics-v1`. The reachability audit now classifies each lineage as technically broken / component-blocked / mathematically unreachable / below threshold / legitimately HOLD / ready with the exact blocking gate.

In PAPER and PAPER Shadow, seed agents are scored with the runtime policy `paper-nonzero-contributors-v3` (`PAPER_SCORE_NORMALIZATION_POLICY`, rollback `legacy-retained-v1`): unavailable or neutral (zero) components leave the denominator, so a neutral Macro or empty News no longer dilutes Quant. Replay and backtests never use it, and the required-component gate still blocks BUY without an available required component. Each weighted agent decision also logs observational Knowledge Bank strategy recommendations (`knowledge_recommendations`, e.g. `consider ATR-trailing from trend-following-1d`) that never change the decision; see `docs/architecture.md`.

`backend/scripts/report_paper_agent_diagnostics.py` is a read-only diagnostic over existing PAPER data: per-episode attribution, legacy vs v2 normalization on identical inputs, momentum-day timeframe ablation from persisted decision inputs, exit-policy counterfactuals on the actual entries and the `economic-entry-gate-v1` candidate (upside room vs round-trip friction + margin). It runs no walk-forward and has no PAPER/LIVE authority; see `docs/architecture.md`.

### Confidence Calibration v1

Confidence calibration is an observational learning layer over closed PAPER position episodes. It uses exactly one prediction per episode: the first BUY decision confidence. The success label is cost-aware and requires `economic_pnl_after_entry_ai_cost_usd > 0`.

The learning worker persists versioned calibration observations and fingerprinted summaries with Brier score, reliability bins and expected calibration error. Evidence is segmented by agent, lineage, Strategy Version, symbol, market regime and combined agent + Strategy Version + regime scope. A scope requires both the minimum total sample floor and minimum support in both outcome classes before it may become `OBSERVATIONAL`; otherwise it remains `INSUFFICIENT` or `INSUFFICIENT_CLASS_SUPPORT`.

The first VPS calibration run contains 53 closed PAPER episodes, 0 successes and 53 failures. Mean first-BUY confidence is 0.35277415, observed success rate is 0, Brier score is 0.13058539 and expected calibration error is 0.35277415. Because there is no positive class support, the latest persisted run correctly reports `INSUFFICIENT_CLASS_SUPPORT` with `execution_authority=false`.

Calibration evidence has **no PAPER or LIVE authority** and does not mutate `min_confidence` or Risk Guard sizing. Any future use of calibrated probabilities in execution requires a separately versioned policy and forward evidence.

### Execution order/fill identity

PostgreSQL PAPER execution now persists the canonical chain:

```text
decision_id
    -> execution_order_id
    -> execution_fill_id
    -> position_episode_id
```

`execution_orders` carries the internal/client order identity plus optional unique `exchange_order_id`. `execution_fills` carries the fill identity plus optional unique `exchange_trade_id`. PAPER currently produces one immediate simulated fill per order, while the schema supports multiple fills per decision/order for a future private exchange adapter. New PAPER market execution uses the persisted executable quote side from the decision snapshot when available: BUY references realtime ask, while SELL/CLOSE references realtime bid, before the existing deterministic PAPER slippage model is applied. Missing bid/ask falls back to the prior decision reference price rather than inventing liquidity. The legacy one-trade-per-decision unique index is removed; PAPER idempotency remains enforced through the unique client order ID.

Market-data workers now enter venue-specific code through `app/services/market_data/adapter.py`. Kraken remains the only active primary market-data adapter, but Market Data, Quant and realtime PAPER execution consume the common adapter contract and canonical realtime ticker shape instead of importing Kraken directly. Adding another primary venue therefore requires a new adapter/factory registration rather than rewiring those core workers. This changes no exchange authority: Kraken remains active and LIVE remains locked.

Runtime order execution now has the matching thin boundary in `app/services/execution.py`. Colony entries/exits and protective PAPER exits call the common `ExecutionVenue` contract after deterministic Risk Guard approval. Only `PaperExecutionVenue` is registered; it delegates to the existing PAPER fill simulator and the existing canonical `execution_orders` / `execution_fills` persistence path. The venue contract now declares mechanical execution capabilities (supported order types/actions plus cancel/update/partial-fill support) and validates them immediately before execution; this is not a new strategy or Risk Guard veto. Since P1 of the multi-venue plan every SPOT PAPER fill also requires a venue execution context (`app/services/execution_context.py`): built from the same market reference the decision used, it must match the venue's market-data provider, the symbol, the market type, the price source's venue and the executable bid/ask, or the order is not executed (`NO_EXECUTION venue_integrity code=...`, no fallback to another exchange); colony and realtime execution refuse to start while an open SPOT position cannot be priced by the active venue. The stateless `POST /v1/paper/execute` calculator persists nothing and is unchanged. Since P2 (migration 109, additive, no backfill) decisions and risk evaluations carry venue, market type, instrument and protocol columns from that context, orders reference their approving risk evaluation, FX quotes are stored in `fx_observations`, observations record a receive time, and with the colony exposure cap on (`COLONY_MAX_TOTAL_EXPOSURE_PCT > 0`; 0 in production) the Risk Guard refuses entries (`colony_exposure_price_stale`) while an open SPOT position's price is older than `SPOT_VALUATION_MAX_PRICE_AGE_SECONDS` (default 120). Contract: `docs/multi-venue-inventory.md`, "ExecutionContext" and "Börsidentitet och proveniens (P2)". PostgreSQL order lifecycle is append-only through `execution_order_events`, with deterministic event sequencing and source-event identity for retry/reconnect deduplication. PAPER immediate fills persist `submitted -> filled` events atomically with the existing fill transaction. `execution_order_aggregates` derives filled quantity, remaining quantity, weighted average fill price and fill count directly from canonical fills instead of duplicating those values. Unimplemented execution providers and LIVE mode still fail closed. No Kraken private-order adapter, LIVE submission authority or second PAPER engine was added. Decision Provenance read model v4 reuses those same canonical order tables and exposes append-only lifecycle events plus the derived order aggregate in the existing provenance API/UI; no duplicate execution-state store is introduced.

`backend/scripts/report_execution_impact_calibration.py` provides descriptive execution-impact calibration without changing PAPER behavior. It replays actual PAPER fill quantity against the nearest eligible persisted primary-venue order-book snapshot and, when available, the existing OKX `books5` observer sample. The report compares depth-derived VWAP impact with configured/actual PAPER slippage and reports captured-depth partial-fill evidence. Stale/missing books are omitted by explicit age windows. The calibration has `execution_authority=false`, cannot mutate Risk Guard or `PAPER_SLIPPAGE_BPS`, and is evidence for a later separately approved model change.

Historical research replay now also has a liquidity-aware fill cap. `historical_liquidity.py` limits non-protective historical fills to a configurable share of the base candle's `volume_base` (`RESEARCH_MAX_VOLUME_PARTICIPATION_PCT`, default `0.10`). The existing PAPER fill simulator remains the accounting engine; the research layer caps executable quantity, carries an approved remainder across later replay candles, and records constrained/no-fill/carry evidence. A pending research remainder is cancelled if a protective exit overrides it or the replay ends. Protective exits remain uncapped in v1 so the research liquidity model cannot weaken deterministic risk exits. New walk-forward plans freeze this assumption in `walk-forward-execution-v2`; legacy persisted v1 protocols retain their old full-fill behavior for resumability.

Strategy parameter bounds are centralized in `strategy_parameter_registry.py`. Lifecycle mutation and post-trade parameter sweeps now read the same canonical min/max definitions, while sweep-specific step metadata remains explicit in the same registry. This removes the prior duplicated threshold bounds without creating a second strategy, learning, or Risk Guard authority layer.

The historical-liquidity + Strategy Parameter Registry rollout from PR #252 is VPS-verified. An isolated focused backend run passed **91 tests** with **14 skipped**; `RESEARCH_MAX_VOLUME_PARTICIPATION_PCT=0.10` is present in the VPS runtime configuration; `tradingcenter-api`, `tradingcenter-colony`, `tradingcenter-research` and `tradingcenter-research-runner` all restarted `active`; and the post-restart five-minute log check returned `NO_RECENT_ERRORS`. This verification changes no PAPER/LIVE authority boundary.

VPS migration/backfill is complete: 106 historical PAPER trades were backfilled into 106 canonical execution orders and 106 execution fills, all compatibility trades are linked, and integrity checks report zero broken order/fill/position-episode links and zero duplicate venue IDs. Execution lifecycle migration `072` is also deployed: the 106 existing orders were backfilled into 106 immutable lifecycle events, `execution_order_aggregates` returns 106 rows, all current orders have `remaining_quantity = 0`, and the latest aggregates show `filled_quantity == requested_quantity` with one fill per historical PAPER order. Historical backfilled orders correctly expose only `filled [migration_072_backfill]` because no earlier submitted event was actually observed; provenance does not fabricate history. Bid/ask-aware PAPER execution remains deployed against Kraken WebSocket v2, `tradingcenter-api`, `tradingcenter-colony` and `tradingcenter-realtime-execution` are active, and the immediate post-deploy journal check reported `NO_RECENT_EXECUTION_ERRORS`. After PR #230, 28 focused VPS tests passed, including Colony runtime-recall persistence, Protective Exit routing through `ExecutionVenue`, Decision Provenance v4, execution-order state and execution-venue coverage. A read-only real-database smoke test also confirmed Provenance v4 can read canonical order lifecycle events and aggregates. Fresh `submitted -> filled` events will be recorded on the next natural approved PAPER execution rather than forcing a synthetic trade.

### Learning, evidence and promotion

- `backend/app/services/learning.py` — forward outcome labels and PAPER episode reconstruction.
- `backend/app/services/learning_repository.py` — learning data persistence and query layer.
- `backend/app/services/learning_decision_layer.py` — explicit learning decision boundary.
- `backend/app/services/evidence_policy.py` — evidence classification.
- `backend/app/services/strategy_proposal.py` — evidence-to-strategy proposal bridge (validated research candidates and fully gated autonomous evolution SUCCESS).
- `backend/app/services/autonomous_strategy_evolution.py` — PAPER evidence → bounded parameter/normalization hypothesis policy.
- `backend/app/services/autonomous_parameter_evolution.py` — parameter-genome track (discovery sweep, holdout confirmation, Evidence Policy connection).
- `backend/app/services/autonomous_challenger_bridge.py` — locked-order readiness gate for SUCCESS → Strategy Version → Challenger.
- `backend/app/services/challenger_repository.py` — Challenger registry.
- `backend/app/services/paper_shadow.py` — non-executing forward Shadow comparison.
- `backend/app/services/promotion_gate.py` — Promotion Gate v2.
- `backend/app/services/paper_activation.py` — Champion-to-PAPER activation boundary.
- `backend/app/services/decision_provenance.py` / `decision_provenance_repository.py` — read-only evidence/provenance chain from research identity through PAPER outcome.

Runtime Experience Recall v1 is wired into Colony as an observational pre-decision context layer. For each agent and symbol it reads only already-closed `trade_learning_outcomes` from the same lineage with `closed_at < decision_as_of`, then ranks them deterministically by exact Strategy Version, exact genome fingerprint, current point-in-time primary regime, adverse outcome within otherwise equal context, and recency. The exact recalled outcome IDs and matching context are persisted inside the decision `strategy_snapshot` and surfaced by Decision Provenance. v1 has `decision_effect=none_observational_v1`: recall does not alter BUY/SELL/HOLD, confidence, Risk Guard, sizing, PAPER execution, promotion or LIVE. It reuses existing outcome storage and creates no memory/vector database or parallel learning system. A focused Colony integration test now proves the runtime path from eligible closed outcome rows through recall construction into the persisted `agent_decisions.strategy_snapshot` without granting recall execution authority. This integration path is VPS-verified as part of the 28-test PR #230 focused verification set.

Learning Analyzer v1.3 adds Feature Effectiveness v1 to the existing `learning_analysis_findings.result_json` path. Existing registered decision features now receive descriptive rank IC versus realized `net_return_pct`, partition IC mean/std and ICIR when enough partitions exist, partition/regime/cross-symbol sign consistency, coverage and a median-split positive-return rate. Finding status remains `unscored`/`no_data`; these metrics do not automatically select a feature, create a candidate, start validation, mutate a strategy, alter Risk Guard or grant PAPER/LIVE authority. Decay half-life is deliberately not estimated in v1 because Learning Analyzer currently consumes trade-level observations rather than fixed forward-horizon factor samples. Champion Health v1 therefore does not invent factor half-life: it evaluates exact post-promotion Champion trade outcomes with forward net/excess return, economic PnL, positive-return rate, prior-vs-recent deterioration and loss streaks. It is observational only and cannot halt execution or trigger rollback. The existing Learning Analysis Features UI shows IC/ICIR, while Provenance v5 shows runtime recall plus AI source-grounding explanations.

Automatic PAPER Learning Analysis v1 is wired into the existing `tradingcenter-learning.service` behind `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED=false` by default. When enabled, the worker groups closed `trade_learning_outcomes` by lineage + symbol, fingerprints the complete deterministic analyzer input and persists a new Learning Analyzer v1.3 run only when that dataset fingerprint changes. Migration `075_auto_paper_learning_analysis.sql` stores the fingerprint and enforces database-level uniqueness across analyzer/policy/registry + lineage + symbol + dataset identity, so restarts or overlapping cycles cannot duplicate the same analysis. With `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED=false` (default) this automatic path stays descriptive only: it does not create post-trade candidates, start historical validation, mutate strategies or Risk Guard, change PAPER execution, promote a Champion or grant LIVE authority. Manual analyzer scripts remain available for explicit candidate/research workflows.

### Autonomous Strategy Evolution v1

**Root cause of the previous stop.** PAPER evidence already reached Learning Analysis and Knowledge, but (1) the learning worker projected PAPER Knowledge with `queue_evolution=False`, (2) Automatic PAPER Learning Analysis hard-coded `candidate_creation_allowed=False` / `historical_validation_allowed=False` and bypassed the post-trade candidate path, (3) post-trade parameter sweeps existed only as a manual CLI, (4) Closed Learning E4 `SUCCESS` returned `challenger_creation=false` with no bridge, and (5) the Strategy Proposal bridge only accepted `research_source` candidates. In addition, `research_experiments.experiment_type` rejected `closed_learning_evolution`, so a real E3 run could not persist its experiments; migration `076` widens that check.

**Canonical autonomous chain (all steps reuse existing modules):**

```text
PAPER trade -> trade_learning_outcomes
 -> Automatic PAPER Learning Analysis (dataset-fingerprinted, once per dataset)
 -> Knowledge projection -> C4 re-evaluation -> F4 synthesis        [rule track]
 |      -> closed_learning_evolution_runs (rule_knowledge) -> D4 -> E1 -> E2 -> E3 -> E4
 -> evidence-gated post_trade Strategy Candidate                     [parameter track]
        -> closed_learning_evolution_runs (parameter_genome)
        -> P1 plan -> P2 discovery sweep -> P3 selection -> P4 holdout -> P5 comparison
        -> P6 Historical Validation Adapter + Evidence Policy v1
 -> Autonomous Challenger Bridge readiness gate (locked order):
      historical SUCCESS -> runtime-faithful replay -> purged walk-forward
      -> regime analysis -> regime safety -> consistency -> Evidence Policy (exact child)
 -> PostgresStrategyProposalService: immutable Strategy Version + Challenger
      (created -> validation_passed -> marked_eligible)
 -> existing PAPER Shadow -> Promotion Gate v2 -> Champion registry
 -> immutable PENDING PAPER activation
 -> ACTIVE only with operator_approved=true + no_lookahead_approved=true (manual)
```

**Feature flags (all repository defaults are `false`; explicitly enabled VPS overrides are documented above):**

| Flag | Service | Effect |
| --- | --- | --- |
| `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED` | `tradingcenter-learning` | Requires `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED=true`. New PAPER Knowledge projections queue C4/F4 rule evolution (`queue_evolution=true`); each newly created PAPER analysis run is offered once to the parameter policy, which may create at most one candidate and queue one `parameter_genome` run. |
| `LEARNING_AUTO_LOSS_RESEARCH_ENABLED` | `tradingcenter-learning` | Separate opt-in for loss-only research; requires faithful entry-parent evidence, at least 15 qualifying observations, bounded historical plans, 1m/5m preflight and persisted 24-hour quota. Enabled on VPS 2026-10-10 but latest inspected cycle queued zero jobs because evidence gates blocked every strategy. |
| `ADVISOR_VALIDATION_QUEUE_ENABLED` | `tradingcenter-api` | Lets an operator hand one Strategy Advisor recommendation to the `parameter_genome` queue (`POST /v1/advisor/recommendations/{id}/queue-validation`). Persists a candidate and a queued run only; nothing executes. |
| `ADVISOR_REPORT_CACHE_SECONDS` | `tradingcenter-api` | Default `120`, `0` disables. Keeps the last built `GET /v1/advisor/report` per window in process memory and lets concurrent requests share one build, so dashboard polling does not recompute the evidence queries every time. `?refresh=true` (the dashboard refresh button) rebuilds; queueing a recommendation invalidates it. Read-only, no authority effect. |
| `ADVISOR_ISSUE_APPROVER_EMAILS` | `tradingcenter-api` | Comma-separated e-mails that may approve, reject, link a pull request to or reopen a Strategy Advisor issue. Empty (default) allows no one; checked on the backend. The issue ledger itself (migration 101) and "Generate Prompt" work without it. See `docs/architecture.md`, "Strategy Advisor issue lifecycle". |
| `ADVISOR_ISSUE_AI_MAX_CALLS_PER_ISSUE_PER_DAY` | `tradingcenter-api` | Default `3`. "Analysera med AI" on an issue uses the `advisor_issue` role (DeepSeek Flash) behind `ADVISOR_AI_ENABLED`; a stored analysis of the same evidence is reused; invalid answers count. |
| `ADVISOR_ISSUE_SYNC_ENABLED` | `tradingcenter-learning` | Default `false`, requires `LEARNING_ENABLED=true`. Observes the advisor issue ledger once per `ADVISOR_ISSUE_SYNC_INTERVAL_MINUTES` (60) so resolutions are verified while nobody has the dashboard open, and follows linked fix pull requests read-only with `CAPABILITY_REPAIR_GITHUB_TOKEN`. No AI call, no execution, no GitHub Actions run. The API observes on every fresh default-window report regardless. |
| `ADVISOR_AUTO_HYPOTHESIS_ENABLED` | `tradingcenter-learning` | Requires `LEARNING_ENABLED=true`, `ADVISOR_VALIDATION_QUEUE_ENABLED=true` and `ADVISOR_FOLLOWUP_ENABLED=true`; activation order in `docs/advisor-autonomous-activation.md`. At most once per `ADVISOR_AUTO_HYPOTHESIS_INTERVAL_HOURS` (24) the worker runs the multi-period inactivity analysis and queues at most `ADVISOR_AUTO_HYPOTHESIS_DAILY_LIMIT` (1) eligible parameter hypotheses per UTC day, counted from persisted advisor runs even across restarts through the same queue path. No AI calls, no genome/threshold/Risk Guard change. |
| `ADVISOR_FOLLOWUP_ENABLED` | `tradingcenter-learning` | Requires `LEARNING_ENABLED=true`. Derives `agent_advisor_hypothesis_outcomes` (stage, outcome, lesson) from persisted run/candidate/bridge/challenger/shadow/promotion/champion state so rejected hypotheses are not requeued and the dashboard shows blockers. Read-only derivation. |
| `ADVISOR_AI_AUTO_SYNTHESIS_ENABLED` | `tradingcenter-learning` | Requires `LEARNING_ENABLED=true` and `ADVISOR_AI_ENABLED=true`. Every `ADVISOR_AI_AUTO_SYNTHESIS_INTERVAL_HOURS` (24) the worker builds the advisor report and, only if its semantic fingerprint has no stored synthesis and no synthesis was created within the interval, makes one `advisor`-role call (Claude Opus) and stores it in the same cache the dashboard reads. Unchanged diagnosis, INCOMPLETE report or budget block means no call. No authority of any kind. |
| `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED` | `tradingcenter-research-runner` | Requires `RESEARCH_ISOLATED_RUNNER_ENABLED=true`. Lets the isolated runner claim `parameter_genome` runs. Without it they stay `queued`. |
| `RESEARCH_AUTO_CHALLENGER_ENABLED` | `tradingcenter-research-runner` | Requires the isolated runner. When validation/evolution are idle, turns fully gated SUCCESS into one Strategy Version + `marked_eligible` Challenger. |
| `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` | `tradingcenter-paper-shadow` | Owner decision 2026-10-27 (self-running chain). Each cycle promotes at most `AUTONOMOUS_CHALLENGER_MAX_PER_CYCLE` (1) `validated` manual `research_rule_spec_v1` candidates to Challenger with a `system_decision`: the operator path's refusals, rows and Promotion Gate substitute, no `promotion_evidence_override`; a strategy with a `failed_in_paper` verdict is never promoted again. The research-only autopilot (`STRATEGY_LAB_AUTOPILOT_ENABLED`, Test-Robot) queues the full validation that feeds it (`docs/architecture.md`, "The chain without clicks"). |
| `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED` | `tradingcenter-colony` | Owner decision 2026-10-27 (self-running chain), migration 119. At the start of each cycle an agent the risk classes paused (its strategy `failed_in_paper`) gets the next validated strategy through the operator assignment path with the unchanged refusals (`operator = system:autonomous-chain`, ranked PROMOTED > Shadow completed > Challenger > validated, never a strategy another active agent trades), is resumed and starts in LOW; with none available it stays paused with a `waiting` row in `agent_strategy_replacements`. The agent trades only with `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED` (`docs/architecture.md`, "Autonomous replacement"). |

| `PAPER_SHADOW_LEDGER_ENABLED` | `tradingcenter-paper-shadow` | Default `false`, migration 120 (S4 step A). Each active Shadow run also keeps a virtual paper account per side: the side's decisions trade through Risk Guard (risk classes included) and `execute_paper_order` with PAPER's fee and slippage, with stop, ATR trail, take-profit and time exits as PAPER; every step and fill is append-only. Measurement only: no gate reads it yet, no agent table is written, no order is sent (`docs/architecture.md`, "PAPER Shadow ledger"). |
| `PAPER_SHADOW_LEDGER_GATE_ENABLED` | `tradingcenter-paper-shadow` | Default `false`, migration 121 (S4 step B, owner decision 2026-10-28). Requires `PAPER_SHADOW_LEDGER_ENABLED` and `PAPER_PROMOTION_GATE_ENABLED`. A Shadow run completes only once its ledger has 90 days and at least 70 % of the trades the strategy's contract expects (never fewer than 10; a failed risk class at once; rejected at 180 days if still short), and the Promotion Gate requires a positive net return and a 95 % block bootstrap of the daily excess return above buy-and-hold and a validated Champion (`docs/architecture.md`, "Strategy contract and the Shadow ledger gate"). |
| `PAPER_STRATEGY_PROBATION_ENABLED` | `tradingcenter-colony` | Default `false`, requires `PAPER_RISK_CLASSES_ENABLED` (S4 step C, owner decision 2026-10-28). After 90 days on a validated strategy version, an agent whose trailing 90 days lost more than the worst window its validation had, or closed under 70 % of the contract's trades (when the contract expects at least 5), has its positions closed, its version gets a `failed_in_paper` verdict and it is paused for the autonomous replacement. Agent #1's autonomous genome, the Champion and versions without a contract are untouched (`docs/architecture.md`, "PAPER probation against the strategy contract"). |

PAPER Shadow (`PAPER_SHADOW_ENABLED`), Promotion Gate (`PAPER_PROMOTION_GATE_ENABLED`) and activation registration (`PAPER_CHAMPION_ACTIVATION_ENABLED`) keep their own existing flags. `PAPER_CHAMPION_EXECUTION_ENABLED` and the operator approval on PENDING → ACTIVE remain the manual boundary. LIVE is not touched.

**What is autonomous:** learning, analysis, hypothesis formation, research candidate creation, deterministic bounded historical testing, Evidence Policy evaluation, Strategy Version + Challenger creation, PAPER Shadow and Promotion Gate evaluation. **What still requires an operator:** PENDING → ACTIVE PAPER activation (`operator_approved=true`, `no_lookahead_approved=true`, global `PAPER_CHAMPION_EXECUTION_ENABLED=true`), enabling the flags, and explicit recovery of an orphaned in-progress experiment after a restart.

**Rule evolution vs parameter evolution.** The rule track handles knowledge/rule evidence (`knowledge_reevaluation_triggers` → D4 single-rule test plan → immutable child with a fingerprinted `research_entry_gate_spec` → paired RESEARCH-mode walk-forward → E4). The parameter track handles numeric/categorical genome parameters from persisted PAPER Learning Analyzer findings. Both share one queue (`closed_learning_evolution_runs.evolution_track`), one bridge and one Challenger Registry. Rule-track children currently stop at the bridge's replay gate (`runtime_unsupported_research_entry_gate`): PAPER runtime/Shadow cannot evaluate a research entry gate, so promoting it would test the parent instead of the child. Their E4 result still becomes Knowledge.

**Parameter evolution details.** Evidence floors (`autonomous-parameter-evidence-v1`, provisional research-trigger floors that never promote anything): ≥30 PAPER outcomes, ≥10 winners and ≥10 losers, ≥80 % feature coverage, |effect size| ≥ 0.30, partition direction consistency ≥ 0.60, Feature Effectiveness rank-IC sign agreeing with the win/loss direction, ≥2 IC partitions with ≥0.60 sign consistency, and every PAPER observation's entry genome equal to the frozen seed parent. The parent is the canonical seed genome (runtime-faithful FAITHFUL replay); research-strategy parents fail closed. The runner sweeps registry-bounded values (≤4 children, evidence direction first plus one opposite control), each child changing exactly one existing key. Selection uses only the first half of the validation period; the selected child is then confirmed against the parent on the untouched second half, on every configured symbol, with identical costs, data, purge, embargo and protocol. Experiment fingerprints contain only execution semantics (genome, protocol, costs, mode, trial count), so the parent baseline and any identical child are reused instead of re-running BTC/ETH history. Selection trial count is recorded and passed to the walk-forward selection-bias evidence.

| Autonomously researchable (v1) | Evidence source |
| --- | --- |
| `entry_threshold` | `entry_strategy_score` |
| `min_confidence` | `entry_confidence` |
| `weights.quant` | `quant_component` |
| `timeframe_weights.<existing key>` | `timeframe_score_1m/5m/15m/60m` |
| `score_normalization_policy`: `legacy-retained-v1` → `active-contributors-v2` | persisted runtime snapshots showing the legacy denominator retaining unavailable component weight (≥20 snapshots, ≥80 %) |

Registry-bounded sweeps also exist for `exit_threshold`, `stop_loss_pct`, `take_profit_rr` and `cooldown_minutes`, but no persisted PAPER evidence currently produces a robust direction for them, so they fail closed. `weights.news`, `weights.macro` and `weights.chief` fail closed because FAITHFUL replay has no point-in-time News/Macro/Chief history. Max-hold has no canonical genome key and is not researched.

**Never autonomously optimized:** `risk_per_trade_pct`, `entry_cash_pct`, `max_position_pct`, `max_drawdown_pct`, Risk Guard policy, daily-loss/exposure limits, position caps, venue permissions and LIVE state.

**Score normalization candidate.** Only `momentum-day` qualifies today: under `active-contributors-v2` the required-component gate is always enforced, and historical replay has no News/Macro, so `balanced-day` (Macro), `conservative-day` (Macro + News), `news-reactive-day` (News) and `macro-swing` (Macro) fail closed before any compute. FAITHFUL replay now honours `active-contributors-v2` (denominator = historically available Quant weight, BUY-only required-component veto, exits preserved); `legacy-retained-v1` replay is byte-for-byte unchanged, so seed checkpoints and results stay reproducible. Under `replay-decision-semantics-v2` the required-component gate is enforced for every seed contract in replay, so the same fail-closed outcome now also applies to `legacy-retained-v1` seeds; v1-frozen experiments are unchanged.

**Idempotency and dedupe.** Analysis runs are unique per dataset fingerprint; one candidate per analysis run; a `parameter_genome` hypothesis (lineage + frozen parent genome + parameter + direction + policy versions) can be queued at most once (unique index), so later PAPER datasets repeating the same finding are no-ops; one run per candidate; experiments are reused by semantic fingerprint under an advisory lease; one Strategy Version / Challenger per autonomous evolution fingerprint (unique indexes) and per `(lineage, version)`; a different run producing an identical child genome returns `DUPLICATE_CHILD_GENOME`; PAPER Shadow starts at most one run per eligible Challenger. Bridge decisions are recorded on the run; WAITING runs are rechecked at most hourly.

**Migration:** `076_autonomous_strategy_evolution.sql` (additive only): `closed_learning_evolution_runs.evolution_track` + `source_candidate_id` + nullable `trigger_id` with a track check, unique candidate/hypothesis indexes, `challengers.source_kind='autonomous_evolution'`, unique autonomous-fingerprint indexes on `strategy_versions` and `challengers`, and the widened `research_experiments.experiment_type` check. No PAPER history is deleted and no seed is migrated.

### Research Candidate Failure Diagnosis

`research-candidate-failure-diagnosis-v1.1` is implemented for rejected strategy candidates and persisted through `research_candidate_diagnoses` plus `research_counterfactual_recommendations`.

Implemented backend output:

- overall trade/window/symbol diagnosis;
- entry rule behavior with winner/loser comparison and threshold margins;
- MFE/MAE and Entry Failure Analyzer v1.1 integration;
- feature-loss association with effect size, correlation, coverage, window stability and cross-symbol consistency;
- regime and symbol analysis;
- exit analysis by reason, holding time, path metrics and post-exit 60m/240m movement;
- exact point-in-time exit-rule attribution from `exit_strategy_snapshot`, with timestamp-alignment checks;
- conservative `avoidable_loss` classification: observational/path evidence can require a counterfactual test, but never proves avoidability by itself;
- diagnosis confidence;
- ranked single-rule counterfactual recommendations with no PAPER/LIVE authority.

The historical `trade_audit` now persists a point-in-time `exit_strategy_snapshot`. Signal/max-hold/end-of-backtest exits reuse the exact strategy evaluation at exit; intrabar protective exits reconstruct strategy state from candles closed by the actual exit timestamp so later evaluation candles cannot leak into the audit.

Failure Diagnosis v1.1 consumes the frozen `exit_strategy_snapshot`. Exact exit-rule values are accepted only when the snapshot is explicitly point-in-time and its audit timestamp matches the realized exit timestamp. Missing or misaligned snapshots fail closed.

`avoidable_loss` remains deliberately conservative: a losing trade that had favorable excursion beyond total costs is marked `counterfactual_required`, never `proven`, until a frozen alternative-exit replay demonstrates improvement.

The dedicated rejected-candidate diagnostic API/dashboard is **not implemented yet**.

Manual Research Candidate Design v1 is implemented for the frozen global `resistance_room_gate` evidence path. It accepts only a rejected source candidate whose persisted Counterfactual Rule Decision is `ELIGIBLE_FOR_RESEARCH_CANDIDATE`, replicated beneficial on BTC/USD + ETH/USD and `ALL_EVALUABLE_WINDOWS_BENEFICIAL`. The design freezes the source genome, counterfactual decision fingerprint and the exact 0.10% gate semantics across 5m/15m/60m.

The candidate uses research-only `research_entry_gate_overlay_v1`, which preserves the frozen base strategy and its exits while applying the evidence-backed entry gate. The overlay mirrors the counterfactual resistance selection policy: closest resistance above the decision price across 5m/15m/60m, rebased from absolute levels, with persisted-distance fallback only when absolute level data is unavailable. Recorded market-structure context with no resistance is treated as pass; missing market-structure context fails closed and cannot masquerade as "no resistance".

Candidate creation is deliberately two-step. Running `backend/scripts/run_manual_research_candidate_design.py --candidate-id <id>` only persists a proposal. A new `origin_type=manual`, `status=draft` candidate can be created only by rerunning with the exact displayed `--approve-design-fingerprint <fingerprint>`. Creation is idempotent, the one-shot creation authority is consumed after the write, and no validation, PAPER mutation, promotion or LIVE action starts automatically.

VPS verification for this boundary is green: the focused strategy/design/decision suite passed 37 tests, and the strategy-candidate repository suite passed 2 tests.

Current persisted counterfactual state:

- source candidate `5fcc47bf-e505-5b6b-be39-49e151f67853` (`15m MACD/RSI Long with 60m Uptrend Filter`) remains `rejected`;
- the frozen global 0.10% `resistance_room_gate` result is `RULE_TESTED_NOT_BENEFICIAL`;
- disposition is `REJECT_GLOBAL_RULE`;
- next stage is `close_global_hypothesis`;
- cross-symbol evidence is `CROSS_SYMBOL_NOT_REPLICATED`;
- window evidence is `WINDOW_RESULTS_MIXED`;
- therefore **no Manual Research Candidate is created from this hypothesis**.

The global 0.10% resistance-room hypothesis is closed. It must not be reopened automatically, weakened post-hoc, converted into an ETH-only candidate, or passed to walk-forward merely because some subsets looked better.

Remaining order for this diagnostic track:

1. Inspect the persisted Failure Diagnosis / Entry Failure Hypothesis Ranking for the rejected source candidate and select the next strongest still-open failure family. Do not invent a new rule or reuse the closed resistance-room hypothesis.
2. Freeze exactly one new hypothesis and its evaluation policy. If the selected family needs additional point-in-time reconstruction (for example signal timing), build that evidence boundary first.
3. Run one deterministic counterfactual test, then cross-symbol and window robustness review. Rejected/deferred evidence stops here.
4. Only when the decision is `ELIGIBLE_FOR_RESEARCH_CANDIDATE`, explicitly approve the exact Manual Candidate Design fingerprint and create one `draft` candidate.
5. Run that approved draft candidate through BTC + ETH historical validation / walk-forward.
6. Expose persisted diagnosis/design data through a protected read-only API.
7. Build the diagnostic dashboard last.

## Feature-history / no-lookahead boundary

The runtime contract is documented in `docs/paper-feature-history-runtime-contract-v1.md`.

Implemented:

- versioned history requirement manifests;
- `history_requirement_fingerprint`;
- `feature_history_schema_version`;
- shared Feature History Builder;
- exact-window and gap validation;
- no-lookahead cutoff semantics;
- `feature_history_fingerprint`;
- PAPER runtime compatibility checks.

Completed for history/stateful Champions:

- canonical immutable provenance through `public.finalized_candle_versions`;
- PAPER Feature History Provider wiring;
- exact ACTIVE `strategy_version_id` binding;
- append-only per-decision provenance audit;
- focused Stateful Champion PAPER E2E.

Legacy `finalized_feature_history_candles` data is retained for historical reproducibility and bridged forward without rewriting old audits.

## Execution modes

- **BACKTEST** — historical data and simulated execution.
- **PAPER** — live market/intelligence inputs with simulated capital and fills.
- **LIVE** — reserved for real exchange execution; not implemented.

PAPER is the operational execution mode. Research, Shadow and promotion components have no direct exchange authority.

## OKX: the old global cutover versus the multi-venue architecture

Two different OKX designs exist in this repository. Do not confuse them.

**1. The old global OKX cutover: implemented, not active, must not be activated.**
`MARKET_DATA_PROVIDER=okx` together with `OKX_PAPER_CUTOVER_ENABLED=true`
(`backend/app/config.py`, `market_data/paper_usdc_fx.py`) switches the
**whole colony's** price feed to OKX `BTC/USDC` and `ETH/USDC` and normalizes
the OKX USDC prices with Kraken's USDC/USD rate *inside the order price*.
It also requires `PAPER_FEE_BPS` and `PAPER_SLIPPAGE_BPS` to equal the frozen
OKX shadow taker fee and slippage (20 / 5 bps by default). In the current USD
PAPER ledger `MARKET_DATA_PROVIDER=okx` without the cutover flag fails closed
by design. Both settings are unset on the VPS (Kraken is the active venue).
The masterplan (sections 2, 17 and 18) records this path as a known deviation
from the venue-integrity rule and from the owner's decision 2 of 2026-10-22:
it must not be activated, and it will be replaced by the FX model of
section 17 before OKX Spot PAPER is built. Details and the AI-cost separation
that came with it: [`docs/okx-cutover-and-ai-trading-pnl.md`](docs/okx-cutover-and-ai-trading-pnl.md).

**2. The new multi-venue architecture: the governing plan, being built step by step.**
Per [`docs/multi-venue-masterplan.md`](docs/multi-venue-masterplan.md) and
[`docs/multi-venue-inventory.md`](docs/multi-venue-inventory.md):

- every executable decision carries its own venue identity (venue, market
  type, instrument, protocol version, source and receive time): P1
  `ExecutionContext` (PR #429) and P2 (PR #438, migration 109), deployed for
  SPOT;
- a Kraken price never prices an OKX order and spot never prices futures;
  a missing venue price refuses the order (fail closed, no cross-venue
  fallback);
- FX (e.g. USDC/USD, stored in `fx_observations`) is used only for aggregated
  capital valuation, risk and reporting (masterplan section 17), never as an
  order price; the final FX source and fallback await the owner's decision;
- OKX Spot PAPER is to be built as its **own per-agent order chain**
  (masterplan section 18; depends on P11 venue per agent and the FX source).
  It does not exist yet;
- OKX futures go through the phase C futures PAPER engine (with P3–P5),
  which is deployed **without a caller**: the colony creates no futures
  orders, the futures worker is not started, and no agent has a futures or
  SHORT permission (see the futures section below).

## OKX public venue observer

The alternative-venue cost shadow is complemented by a separate public OKX EEA market-quality observer. It subscribes to `bbo-tbt` and `books5`, defaults to `BTC-USDT,ETH-USDT`, and persists at most one observation per instrument every 10 seconds.

The first instrument choice is evidence-driven from a VPS-side 5-minute sample (300 observations per instrument): BTC-USDT and ETH-USDT had materially tighter spreads than EUR pairs, while using one common USDT quote avoids mixing quote currencies across BTC and ETH. This is an observer decision, not an execution-venue promotion.

Persisted observations retain best bid/ask, spread bps, top-level size, five-level quote depth and the raw captured depth levels so later reports can calculate deterministic market-impact/slippage for actual PAPER notional sizes.

`OKX_VENUE_OBSERVER_ENABLED` defaults to false. The observer has no exchange credentials, no order endpoint, no Risk Guard or Champion authority, and does not replace Kraken WebSocket realtime PAPER protection.

## OKX X-Perps FUTURES LONG/SHORT (phases B and C merged, not activated, default off)

TradingCenter is being extended from long-only spot to `SPOT | FUTURES` with `LONG | SHORT` positions on OKX EEA X-Perps, in four reviewed phases. Phase B adds the domain model (`app/domain/trading.py`: market type, position side, order side derived from position effect), migration `107_futures_market_type_and_trading_permissions.sql` (additive: legacy rows stay SPOT/LONG; futures symbols such as `BTC/USD:XPERP` are kept apart from spot symbols; `paper_accounts.reserved_margin_usd`), operator-owned agent trading permissions outside the genome (`agent_trading_permissions`, audited, no row = SPOT/LONG only, leverage ceiling 3), the OKX futures read-only adapter (`app/services/market_data/okx_futures.py`: instrument metadata from OKX, mark/index/funding/order book/position tiers, signed GET-only account reads, configurable `OKX_HTTP_USER_AGENT`), and a standalone read-only VPS verification script for the X-Perps contract terms.

Phase B is merged (PR #421); migration 107 is applied on the VPS (verified by the read-only inventory run 39838169618, 2026-10-22; `docs/multi-venue-inventory.md`). Historical checkpoint (2026-10-24, morning): after migrations 108 and 109 the API and every worker ran `a154e01d`. **Status 2026-10-25:** migrations 106–113 are applied (latest 113, 2026-10-25 12:47Z via Deploy VPS `migrate`); since 2026-10-25 ca 11:13–11:22Z (P10, after inventory #90) since ~13:01–13:13Z the API, all workers and the Test-Robot units and (since 13:20Z) the watchdog run `f75a2cc7`; the futures worker's unit is installed but not enabled or started; all futures execution flags are off (`PAPER_FUTURES_EXECUTION_ENABLED`, `OKX_FUTURES_*` unset) and no agent has a futures or SHORT permission; this was confirmed by the read-only inventory run 40142603807 (#90, 2026-10-24 23:24Z). The futures fee rates are set (maker 0.0002, taker 0.0005, owner-approved, present in inventory #90). Step order and per-step status: masterplan section 23 and `docs/multi-venue-inventory.md`, section 6.

Phase C (merged in PR #424, `0f0ec8b7`; deployed 2026-10-24 without a caller) adds the futures PAPER execution engine: a pure model (book-walk fills with slippage and tick rounding against the trader, IOC partial fills, taker fees, average entry, realized/unrealized PnL, isolated margin, maintenance-margin tiers, informational liquidation price), a futures Risk Guard (caps on notional, never margin; leverage `min(3, permission, instrument, tier)`; combined SPOT + FUTURES exposure cap), a transactional PostgreSQL repository with idempotent orders, funding accrual and liquidation, and SPOT isolation (SPOT readers filter `market_type = 'SPOT'`; SPOT entries, protective exits and reproduction use free cash = cash − reserved margin; equity adds futures unrealized PnL at mark and subtracts any insolvency deficit). Since P3 one free-capital function (`app/services/paper_capital.py`) serves SPOT and FUTURES and also subtracts an unrealized futures loss; SPOT entries see futures on the same underlying asset and the agent's combined cap; futures adds pass the SPOT entry protections (daily loss, drawdown, cooldown incl. futures fills, lifecycle/PROBATION, colony exposure) and Agent #1's are refused (`docs/multi-venue-inventory.md`, "Gemensamt kapital och skydd (P3)"). Since P4 a futures add also needs spread <= 10 bps, planned slippage <= 20 bps against the mid, a paying funding rate <= 0.1 % per period and a liquidation price at least 15 % from mark (`PAPER_FUTURES_MAX_SPREAD_BPS`, `PAPER_FUTURES_MAX_SLIPPAGE_BPS`, `PAPER_FUTURES_MAX_PAYING_FUNDING_RATE`, `PAPER_FUTURES_MIN_LIQUIDATION_DISTANCE_PCT`, each only tightenable) and a fresh order book (the top-of-book fallback is for reduces only); the approved Risk Guard decision is stored on the order (`docs/multi-venue-inventory.md`, "Marknadsrisk på futures-ökningar (P4)"). Since P5 (migration `110_futures_protective_exits.sql`, applied 2026-10-24) a futures OPEN must carry a stop-loss between its liquidation price and mark (take-profit optional), the levels are stored on the position, and the worker's stop-loss/take-profit monitor closes on mark before the liquidation check (`origin = 'protective_exit'`, no flag, permission or decision needed); each futures fill records the `futures_market_snapshots.id` it was priced from (`docs/multi-venue-inventory.md`, "Stop-loss och take-profit för futures (P5)"). Since P6 SPOT learning, replay, dashboards and reports read only `market_type = 'SPOT'` rows of `trades`, `position_episodes` and `execution_fills`; a test keeps every new reader explicit (`docs/multi-venue-inventory.md`, "Marknadstypsfilter för läsare (P6)"). Since P7 OKX history (SPOT trade candles; FUTURES trade, mark and index candles; funding) can be imported into the new tables `venue_historical_candles` and `venue_funding_history` (migration 111) with `backend/scripts/import_okx_history.py`, dry-run by default and limited to 31 days without the owner's `--long-range-approved`; Kraken's `historical_candles` and research checkpoints are unchanged (`docs/multi-venue-inventory.md`, "OKX-historik (P7)"). Since P8a (migration 112) strategy versions carry a venue and market type (NULL = an existing Kraken SPOT version), and the Promotion Gate plus a `champion_history` trigger refuse a futures Champion and any Champion change across venues or market types (`docs/multi-venue-inventory.md`, "Börs och marknadstyp på strategier (P8a)"). Since P8b research backtests take their fee from one owner per venue and market type (`app/services/backtest_fees.py`): Kraken SPOT keeps `PAPER_FEE_BPS` unless `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES` (owner's decision 2026-10-25: OKX futures costs on Kraken history, LONG and SHORT; checkpoints from before are not reused), OKX SPOT needs `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` and OKX FUTURES `PAPER_FUTURES_TAKER_FEE_RATE` (both unset by default), and an unset rate refuses the backtest (`docs/multi-venue-inventory.md`, "Avgifter per börs i backtest (P8b)"). Since P8c1 a pure futures LONG/SHORT backtest engine (`app/services/futures_backtest.py`) replays signals on closed OKX FUTURES candles with the futures PAPER contract math: SHORT only for an explicit `direction = short` strategy, leverage 1x by default and at most 3, fills at the signal close with adverse slippage, stop-loss/take-profit/liquidation on mark candles, and a refusal for any missing mark candle or published funding rate; since P8c2 (PR #451, merged 2026-10-25 as `24c9a47c`; a manual script, run twice on 2026-10-25 without passing the gate) `backend/scripts/validate_futures_candidate.py` (dry-run by default; `--apply` runs and checkpoints; more than 90 days only with `--long-range-approved`; `--test-days`, only shorter, and `--anchor test_start` shorten the walk-forward test windows for one run while purge, embargo and the challenger gate stay unchanged, the owner's decision of 2026-10-25 because OKX publishes funding only ~3 months back) validates a `research_rule_spec_v1` candidate on stored OKX FUTURES history through the existing walk-forward windows, checkpoints and unchanged challenger gate, with contract terms read live from OKX; the result is labelled `okx:FUTURES`, is stored (migration 113, applied 2026-10-25) only in its own table `futures_research_validations` and shown by Strategy Lab as `futures_validations` (never in `research_experiments`, which Kraken SPOT readers use), and never writes a candidate, Challenger or Champion; since B1, `backend/scripts/derive_futures_short_candidates.py` lists the research ideas parked for short-side execution and, with `--apply --operator-approved`, stores a frozen `manual` copy of an explicit SHORT idea with complete rules that only adds an ATR stop-loss (`docs/multi-venue-inventory.md`, "SHORT-kandidater ur parkerade idéer (B1)"); since B2, `backend/scripts/create_futures_short_strategies.py` freezes the owner's two hand-written SHORT strategies (Bearish Trend Short v1, 4h; Overbought Fade Short, 1h) as `v2-full` candidates (on the futures engine v2: swing stop, partial scale-out, locked stop, ATR trail, two-bar exit, risk-% sizing; `futures_risk` in the genome) or `v1-approx`, with the remaining interpretations listed (`docs/multi-venue-inventory.md`, "Handskrivna SHORT-strategier (B2)" and "Futures-motorn v2"); `validate_futures_candidate.py --strategy <key>` tests one of them straight from the code before anything is stored (nothing checkpointed or recorded); since 2026-10-25 the Research Hub also tests them as SHORT profiles on Kraken price history with OKX futures costs (funding not modelled, labelled, never OKX evidence; `backend/scripts/run_futures_short_candidates.py`, "SHORT i Research Hub på Kraken-historik") (`docs/multi-venue-inventory.md`, "Futures- och SHORT-backtest (P8c1)" and "Futures-validering (P8c2)"). Migrations 108 (`108_futures_paper_execution.sql`), 110, 111 and 112 were applied on 2026-10-24 after the owner's approval, each only with `--apply-explicit <file> --acknowledge-legacy-ledger`. The OKX history tables of P7 were filled on 2026-10-25 after the owner's approval (BTC and ETH X-Perps trade and mark candles from 2026-04-01, funding from 2026-07-20; `docs/multi-venue-inventory.md`, "OKX-historik (P7)"). The maintenance worker `python -m app.workers.futures_paper` (snapshots, funding, liquidation and stop-loss/take-profit monitor) is not started; its unit was installed on the VPS on 2026-10-25 (disabled, inactive). Since P10 it has a unit (`deploy/systemd/tradingcenter-futures-paper.service`), a setup script that installs and pins it without enabling or starting it (`deploy/setup-futures-paper-worker.sh <sha>`), its own flag `PAPER_FUTURES_WORKER_ENABLED` (off; the worker refuses to start without it, the watchdog watches it and its OKX snapshot freshness only while it is set, and `PAPER_FUTURES_EXECUTION_ENABLED` requires it) and a place on the worker release switch's allow-list (`docs/okx-futures-long-short.md`, "Worker service (P10)"); `scripts/futures_paper_reconcile.py [--agent-id ID]` is a read-only reconciliation that exits 1 on discrepancies.

`PAPER_FUTURES_EXECUTION_ENABLED` (default `false`) is now accepted only with `EXECUTION_MODE=paper`, `EXCHANGE_PROVIDER=paper`, `LIVE_TRADING_ENABLED=false` and `OKX_FUTURES_MARKET_DATA_ENABLED=true`, and gates OPEN/INCREASE only; reduces, closes, funding and liquidation of existing positions never depend on it. Fee rates (`PAPER_FUTURES_MAKER_FEE_RATE`, `PAPER_FUTURES_TAKER_FEE_RATE`) are unset by default, which blocks every futures fill; production sets them (inventory #90, 2026-10-24 23:24Z: maker 0.0002, taker 0.0005, verified from the OKX account, owner-approved). Even with the flag on nothing trades futures: agent decisions cannot produce a futures order, no agent has a futures permission, nothing is activated automatically, the SPOT PAPER venue still refuses FUTURES orders, and LIVE stays locked. Contract: `docs/okx-futures-long-short.md`.

## Alternative venue PAPER shadow

TradingCenter can compare the economics of the same closed PAPER episodes against a frozen alternative-venue profile without changing the actual PAPER execution path.

Shadow fee profiles are **research/observation evidence frozen by
`OKX_SHADOW_PROFILE_VERSION`, not execution prices**. No PAPER fill, Risk
Guard decision or backtest uses them (only the inactive global cutover above
compares `PAPER_FEE_BPS` with the shadow taker fee).

The first and current default profile is `okx-eea-spot-regular-2026-09-25-v1`
(frozen values from OKX's EEA fee schedule effective 2026-09-25; historical
inputs, not re-verified against the account since):

- regular EEA spot-only maker fee: 10 bps (`OKX_SHADOW_MAKER_FEE_BPS`, default 10);
- regular EEA spot-only taker fee: 20 bps (`OKX_SHADOW_TAKER_FEE_BPS`, default 20);
- provisional shadow slippage: 5 bps per side until OKX BBO/depth evidence is collected (`OKX_SHADOW_SLIPPAGE_BPS`, default 5);
- OKX Spot default `feeType=0` semantics are modeled: buy fees reduce the received base asset and sell fees reduce sale proceeds;
- the source market path is reconstructed from persisted PAPER fills and their recorded slippage, so this is a **same-signal / same-market-path cost shadow**, not a claim that OKX historical prices or order-book depth were replayed;
- every persisted row is descriptive only and has no execution, Risk Guard, promotion or LIVE authority.

Runtime is opt-in with `PAPER_VENUE_SHADOW_ENABLED=true`. Changing any frozen fee/slippage assumption requires a new `OKX_SHADOW_PROFILE_VERSION`; old shadow evidence remains immutable and comparable.

The default EEA REST/WebSocket configuration uses `https://eea.okx.com` and portless `wss://wseea.okx.com/ws/v5/public` / `wss://wseeapap.okx.com/ws/v5/public`, avoiding the OKX port-8443 shutdown scheduled for 2026-10-31. No private OKX credentials or order submission are implemented by this shadow layer.

Official fee source: OKX Europe, “Important Notice — Upcoming Spot Fee Adjustment EEA”, effective 2026-09-25. API fee semantics: OKX API v5 / Trading Fee Rules FAQ.

### Fee settings: current values versus historical profiles (2026-10-25)

| Setting | Code default (`backend/app/config.py`) | Production | Used for |
| --- | --- | --- | --- |
| `PAPER_FEE_BPS` | 40 | Whatever `/etc/tradingcenter/.env` sets; **10** (inventory #90, 2026-10-24 23:24Z; also 10 in the 2026-10-22 inventory) | Kraken Spot PAPER fills, and Kraken Spot research backtests through `app/services/backtest_fees.py` unless `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES` |
| `RESEARCH_BACKTEST_FEE_MARKET` | `kraken:SPOT` | `okx:FUTURES` since 2026-10-25 15:44:48Z (owner's decision; research, research-runner, research-review and API restarted and verified at 5 bps) | Fee of research on Kraken history: `kraken:SPOT` = `PAPER_FEE_BPS`, `okx:FUTURES` = `PAPER_FUTURES_TAKER_FEE_RATE` (refuses while unset), LONG and SHORT; part of the checkpoint identity |
| `PAPER_SLIPPAGE_BPS` | 5 | 5 (inventories 2026-10-22 and #90, 2026-10-24) | PAPER fill slippage |
| `OKX_SHADOW_MAKER_FEE_BPS` / `OKX_SHADOW_TAKER_FEE_BPS` / `OKX_SHADOW_SLIPPAGE_BPS` | 10 / 20 / 5 | not separately recorded | Frozen shadow profile `okx-eea-spot-regular-2026-09-25-v1` (`OKX_SHADOW_PROFILE_VERSION`); observation evidence only |
| `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` (P8b) | unset | unset (inventory #90) | OKX SPOT research backtests; unset means an OKX SPOT backtest is refused |
| `PAPER_FUTURES_TAKER_FEE_RATE` / `PAPER_FUTURES_MAKER_FEE_RATE` | unset | Current (2026-10-25): **0.0005 / 0.0002** (taker 0.05 %, maker 0.02 %, OKX account Lv1, verified from the account and set with the owner's approval; confirmed by inventory #90). Historical: unset (2026-10-22 inventory and earlier checkpoints) | OKX FUTURES PAPER fills, futures backtests and, with `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES`, research on Kraken history; unset blocks every futures fill and refuses those backtests |

The three values are therefore not interchangeable: 10 bps is the current
production Kraken PAPER fee, 20 bps is the frozen OKX shadow taker fee (and
what the inactive global cutover would require `PAPER_FEE_BPS` to equal), and
40 bps is only the code default when `.env` sets nothing. An OKX fee for
research or futures needs a verified value set by the owner; it is never
guessed or borrowed from Kraken (the futures rates above were verified from
the OKX account; the OKX SPOT research rate is still unset).

## Safety boundaries

Already enforced in code:

- frontend and AI providers do not receive exchange secrets;
- protected backend routes require authenticated access;
- colony execution requires PAPER mode;
- LIVE is hard-gated and not implemented;
- Promotion Gate does not directly grant order authority;
- Champion activation is explicit and append-only;
- stateful/history Champions fail closed when runtime history is unavailable;
- Risk Guard remains between strategy intent and PAPER execution;
- Autonomous Strategy Evolution never mutates seed genomes, Risk Guard or capital-risk parameters, and every new artifact carries `execution_authority=false` / `live_authority=false`; research SUCCESS only reaches the existing Challenger → Shadow → Promotion Gate → PENDING chain;
- risk-reducing exits are not trapped by entry-only restrictions;
- futures trading permissions are operator-owned rows outside the genome (no row = SPOT/LONG only), written only by `backend/scripts/agent_trading_permissions.py --operator-approved`; the SPOT PAPER venue refuses FUTURES orders, and the futures PAPER engine (phase C) has no caller: the colony produces no futures orders;
- venue integrity: a Kraken price never prices an OKX order and spot never prices futures; a missing venue price refuses the order (`docs/multi-venue-masterplan.md`, section 2);
- the Agent #1 autonomous trader (default off) can change only her own bounded genome; her capital limits are a fixed code policy outside it, she is PAPER-only, and generation activation/rollback require an operator command.

Detailed lifecycle and Risk Guard policy: `docs/agent-lifecycle-policy-v1.md`.

## Repository structure

```text
app/                         Next.js application and dashboard
components/                  Shared UI components
lib/                         Supabase and frontend utilities
src-tauri/                   Windows desktop shell
backend/app/                 FastAPI backend
backend/app/ai/              AI providers, catalog and budgets
backend/app/services/        Trading, research, learning and persistence services
backend/app/workers/         Long-running VPS workers
backend/scripts/             Research/import/diagnostic runners
backend/tests/               Backend test suite
backend/postgres/migrations/ Local PostgreSQL schema history
deploy/                      VPS setup helpers
supabase/migrations/         Supabase schema history
docs/                        Architecture and policy documents
```

The repository contains **408 backend test modules** (`backend/tests/test_*.py`, counted 2026-10-25) plus CI configuration in `.github/workflows/backend-tests.yml`. Their presence documents coverage breadth; this README does not claim a test run unless one has actually been executed.

## Authentication and data backend

The public home page is the sign-in screen. Supabase Auth protects the dashboard and backend API.

Public backend routes:

- `/health`
- `/v1/auth/login`

Other `/v1/*` routes require a valid Supabase access token.

Application data can use either:

```env
DATABASE_BACKEND=supabase
DATABASE_URL=
```

`DATABASE_BACKEND=supabase` remains the repository default. VPS deployments may use PostgreSQL only after schema/data verification. Supabase Auth remains separate from the application-data backend.

## AI roles

Current architecture:

- **DeepSeek** — quantitative interpretation over deterministic market metrics.
- **Claude Macro** — macro/cross-asset interpretation, optionally grounded by deterministic point-in-time FRED observations.
- **Claude Critic** — independent risk review; may reduce risk or block entry, never create a trade.
- **DeepSeek Research vision** — the `vision` role on `deepseek-flash` (default `RESEARCH_VISION_PROVIDER=deepseek`); see `docs/architecture.md`, "Research Vision provider".
- **Gemini** — optional news/event classification, and Research vision only when `RESEARCH_VISION_PROVIDER=gemini` (never as an automatic fallback).
- **OpenAI Research Critic** — Research Learning evidence review through the `research_rules_critic` role; provider selection comes from the model catalog and no legacy Kimi API key is required.
- **OpenAI** — optional synthesis/explanation, excluded from the deterministic trading score.
- **DeepSeek Research proposal** — the `research_proposal` role: after a finished validation batch (Research Validation v2), one DeepSeek Flash call (JSON mode) over the development blocks for up to `RESEARCH_AI_PROPOSAL_MAX_PER_ANALYSIS` separate allow-listed changes, at most `RESEARCH_AI_PROPOSAL_MAX_ANALYSES_PER_DAY` per 24 hours (legacy step entries: after a rejected or no-trade entry, one change), recorded in `ai_usage` as `research:proposal`, stored in `research_ai_proposals`, applied only after approval in the Research Hub; kill switch `RESEARCH_AI_PROPOSAL_ENABLED`.
- **DeepSeek Strategy Lab discovery** — the `strategy_discovery` role (DeepSeek Flash, JSON mode): at most `STRATEGY_LAB_MAX_AI_CALLS_PER_RUN` calls per Test-Robot discovery run, at most once per `STRATEGY_LAB_DISCOVERY_INTERVAL_HOURS`, inside `STRATEGY_LAB_DAILY_COST_LIMIT_USD` and the global AI budget, skipped when the knowledge has not changed or no research item exists; recorded in `ai_usage` as `strategy_lab:discovery` (research cost, not trading PnL). Kill switch `STRATEGY_LAB_DISCOVERY_ENABLED` (default off). With `STRATEGY_LAB_PANEL_ENABLED` (owner's decision 2026-10-28, default off) a run is instead an AI panel: Claude Opus designs, DeepSeek and then Kimi (`KIMI_API_KEY`) review, Claude revises after each review and writes the final proposals, which pass the same checks; every call reserves its maximum cost and is booked as `strategy_lab:panel:<step>`. See `docs/strategy-lab-ai-discovery.md`, "AI panel". Discovery follows the owner's research brief (`STRATEGY_LAB_RESEARCH_BRIEF`, default `slow-trend-v2`: slow 4h/1d trend following with few trades; its timeframes are enforced in code), "Research brief".
- **DeepSeek Research explain** — the `research_explain` role behind the Research Hub's "Förklara med AI" (`POST /v1/research/explain`): one budget-guarded DeepSeek Flash call per click, recorded in `ai_usage` as `research:explain`, stored per experiment version in `research_experiment_explanations` (migration 092), kill switch `RESEARCH_EXPLAIN_AI_ENABLED`. See `docs/architecture.md`, "Research Hub (dashboard)".
- **DeepSeek Capability diagnosis** — the `capability_diagnosis` role behind the Capability Center's "Analysera med AI" (`POST /v1/research/capability-notices/{issue_id}/analyze`): one budget-guarded DeepSeek Flash call per click, validated against the deterministic evidence, stored per evidence fingerprint in `research_capability_analyses` (migration 094), at most `CAPABILITY_DIAGNOSIS_MAX_CALLS_PER_ISSUE_PER_DAY` per issue, recorded in `ai_usage` as `capability:diagnosis`, kill switch `CAPABILITY_DIAGNOSIS_AI_ENABLED`; the automatic variant (`CAPABILITY_AUTO_DIAGNOSIS_ENABLED`) is off. The optional AI code repair runs Claude Code in GitHub Actions, not on the VPS (`CAPABILITY_REPAIR_AGENT_ENABLED`, off). See `docs/capability-center.md`.
- **Python** — final deterministic Chief Trader and execution-policy authority.

Provider use is budget-controlled and shared across the colony rather than repeated independently for every agent.

FRED macro grounding is opt-in with `FRED_MACRO_ENABLED=true` and `FRED_API_KEY`. The default series cover U.S. policy rates, Treasury yields/curve, inflation, GDP, labor, M2, VIX and the trade-weighted dollar. Every FRED request pins both `realtime_start` and `realtime_end` to the analysis date (clamped to FRED's current U.S. Central date for live runs), so historical analysis uses the vintage that was available at that time rather than today's revised series. The resulting snapshot is persisted inside the Macro output as deterministic provenance.

## Dashboard and desktop

The authenticated dashboard exposes:

- colony/agent state (agents carry human names — the last name is the family, inherited from the parent — with lineage and generation as the sub-line);
- Quant and market structure;
- decisions and Risk Guard records;
- PAPER monitoring and exposure;
- AI provider/budget telemetry;
- learning analyses;
- Research Learning jobs/candidates;
- Capability Center: capability gaps as plain-language issues with the evidence-backed status, owner, cost and next step, a prompt generator and the operator-approved AI fix (`docs/capability-center.md`);
- backtests, walk-forward and PAPER experiments;
- Smart Money Concepts in the rule catalog (owner decision 2026-10-27, add never switch): break of structure / change of character, fair value gap zones, order blocks and the dealing range (premium/discount) as deterministic closed-candle features in `price_action.py`, next to the older swings, liquidity sweeps and structure shifts; tested by the same chain as every other idea (`docs/architecture.md`, "Smart Money Concepts features"); since the owner's decision 2026-10-28 only as a filter or confirmation on the ordinary indicators, never a strategy's engine (Strategy Lab refuses `smc_not_a_filter`; three Research Hub profiles test the strategies we use with one SMC filter each, "SMC only as a filter").
- Strategy Lab AI strategy research: DeepSeek proposes new long-only research strategies from uploaded research sources (books, videos, images, text of the owners in `STRATEGY_LAB_KNOWLEDGE_OWNER_IDS`), earlier results and their Research Learning records, the Knowledge Bank and market data, each with a mandatory trading thesis and only real, resolved references (shown under "Visa forskningsunderlag"), told which rules PAPER runs today (computed from PAPER's own activation check, so a rule PAPER learns reaches the AI and relabels every proposal "PAPER-klar" or "Behöver i PAPER") and asked to spread its proposals over fast, medium and slow tempos; the operator approves ("Godkänn och bygg") or rejects, or with `STRATEGY_LAB_AUTOPILOT_ENABLED` the research-only autopilot builds validated proposals and queues their historical tests without clicks (code work, PAPER and LIVE stay manual; migration 100); an approved proposal is built into frozen research candidates (or stops at the Capability Center with a copyable Claude Code prompt) and becomes a Research Hub profile the operator tests; results come back with a comparability and multiple-testing note, an automatic Strategy Comparison under identical conditions and a holdout evidence status (never "independent"; `HOLDOUT_INDEPENDENCE_UNVERIFIED` without proof); 1m runs on a bounded short-period profile only where 1m candles exist; each DeepSeek call reserves its maximum cost atomically first (migration 097, not a provider-guaranteed cap) (`/v1/strategy-lab/proposals*`; see `docs/strategy-lab-ai-discovery.md`, migrations 095 and 097);
- Strategy Lab: one entry per strategy with its origin (who or what created it, from which source and hypothesis, which runner), every saved test run, a reusability status derived from the backend's Challenger/Promotion Gate rules (never from returns) and links to its Research Hub tests (`GET /v1/research/strategies`, read-only; see `docs/architecture.md`, "Strategy Lab: origin, test history and reusability");
- Deleting from the dashboard: research sources, Research Hub tests and Strategy Lab library strategies carry a `deletion` decision and can be deleted when nothing protected depends on them (`POST …/delete`, 409 with a reason otherwise, one `operator_deletions` audit row each); AI proposals are not deletable yet (see `docs/deletion.md`);
- market intelligence snapshots;
- Challenger/Champion history;
- live/replay trading chart; the Portfolio market chart shows the strategies' indicators (EMA 20/50, SMA 200, RSI 14, ADX 14, ATR 14) computed by Quant's own code (`docs/architecture.md`, "Market chart indicators (dashboard)").

Below the `md` breakpoint (768 px) every popup covers the full screen with square edges: the agent and Research Hub popup (`AgentModal`), the agent dialog in `overview-content.tsx`, the Portfolio calendar range picker and the two mobile menu drawers. From `md` up they keep their centered, rounded look. Tooltips and the Research Hub select list stay small by design.

The dashboard and sign-in page are available in Swedish (default) and English; see `docs/dashboard-i18n.md` for where the texts live and the translation rules.

The Tauri 2 Windows shell wraps the same Next.js application. It has no direct trading authority. The current packaged runtime still expects a local `node.exe`.

## Development

### Web

```bash
npm install
npm run dev
```

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8100
pytest                                  # or, in parallel as CI: pytest -q -n auto --dist loadgroup
```

With `TEST_DATABASE_URL` set, the parallel run clones the migrated test
database once per worker (`<db>_gw0`, `<db>_gw1`, …; needs CREATEDB rights).
CI runs the suite as 4 parallel shards (`PYTEST_SHARD=1/4` … `4/4`, split in
`backend/tests/conftest.py`); the `pytest` check passes only when all shards pass.
Rules for new or heavy tests: `docs/backend-tests.md`.

### Windows desktop

```bash
npm install
npm run tauri:dev
npm run tauri:build
```

## VPS bootstrap and migrations

Fresh PostgreSQL/VPS deployments use the repository-owned bootstrap path rather than per-feature setup scripts:

```bash
cd /opt/tradingcenter/app
bash deploy/bootstrap-vps.sh --install --apply-migrations
```

The bootstrap requires the repository at `/opt/tradingcenter/app`, an existing `/etc/tradingcenter/.env` with secrets/config, Python 3.12, PostgreSQL client tools, and `ffmpeg` when Research Learning is enabled. It installs the backend, every versioned systemd unit, starts the core runtime, conditionally starts optional workers from the existing env flags, and verifies the API health endpoint.

PostgreSQL migration identity is the **full filename**, not only the numeric prefix. Historical duplicate prefixes `040`, `045`, `068` and `069` are intentionally frozen and are all represented independently in `backend/postgres/migrations/manifest.txt`. Do not rename historical migrations to make the numbers unique. The canonical runner persists filename + SHA-256 in `tradingcenter_schema_migrations` and fails closed on checksum drift or an interrupted migration.

Existing legacy VPS databases created before the migration ledger must **not** be silently baselined. Use the read-only deployment check instead:

```bash
bash deploy/bootstrap-vps.sh --verify-only
```

The CI PostgreSQL job uses the same canonical migration runner on a fresh PostgreSQL 17 database, so every backend/deploy PR continuously proves the fresh-schema path. The older `deploy/setup-*.sh` scripts remain incremental maintenance helpers, not the canonical fresh-server bootstrap.

## Detailed documentation

Use the root README for system orientation and current boundaries. Detailed contracts belong in dedicated documents (hierarchy: [Documentation map](#documentation-map-where-to-start)):

- `AGENTS.md` — mandatory working and safety rules for every code agent, plus the "Where to look before touching these areas" table.
- `docs/multi-venue-masterplan.md` — the governing development plan (Kraken + OKX, Spot, Futures, LONG/SHORT); verified current state in sections 16, 17, 18, 21 and 23.
- `docs/multi-venue-inventory.md` — verified inventory, owner decisions, file ownership, the actual P-step/PR order and per-PR, migration and service status.
- `docs/architecture.md` — system architecture and broader roadmap.
- `docs/okx-cutover-and-ai-trading-pnl.md` — the old global OKX cutover (implemented, not active) and the separation of AI cost from trading PnL.
- `docs/migration-ledger-legacy.md` / `docs/migration-evidence-audit.md` / `docs/manual-vps-deploy.md` — migrations on the legacy ledger and the "Deploy VPS" workflow.
- `docs/backend-tests.md` — parallel/sharded backend test runs and rules for heavy tests.
- `docs/agent-lifecycle-policy-v1.md` — lifecycle and Risk Guard policy.
- `docs/staged-backend-release.md` — how every service runs from a pinned release directory.
- `docs/worker-release-operations.md` — per-service worker release switch and rollback (`deploy/worker_release_switch.py`, manual fallback).
- `docs/api-release-operations.md` — API-only release manager (activate, rollback, recover, and `adopt` to re-pin `api-verified` to a running release after a switch outside the manager).
- `docs/paper-feature-history-runtime-contract-v1.md` — stateful/history PAPER runtime contract.
- `docs/ai-contamination-probe.md` — contamination probe design and interpretation.
- `docs/research-robustness.md` — Volatility Intelligence v1 and Monte Carlo Stress Testing v1 of stored research results.
- `docs/agent1-autonomous-trader.md` — Agent #1 Autonomous Trader v1: flags, independence from shared AI, fixed risk policy, memory, generations, activation and rollback.
- `docs/okx-futures-long-short.md` — OKX X-Perps FUTURES LONG/SHORT: phases, domain model, migrations 107, 108 and 110, agent trading permissions, OKX futures adapter, futures PAPER execution, flags and VPS verification.

## Current plans and research order

These sections describe the remaining research and learning work. Completed infrastructure should not remain listed as future work. The multi-venue work (OKX Spot, Futures, LONG/SHORT, FX, venue per agent) follows its own order: P-steps P1–P11 and the not yet numbered items in `docs/multi-venue-masterplan.md`, section 23, with status in `docs/multi-venue-inventory.md`, section 6. One PR at a time, each approved by the owner before the next.

#### Remaining work and deferred backlog

Completed capabilities are intentionally excluded from this list. The verified Video/YouTube research path, Failure Diagnosis, no-lookahead coverage, Feature Builder aliases/stateful rules, Entry Failure Research, Learning Decision Layer, PAPER Shadow, Promotion Gate v2, Champion PAPER Activation, final Risk Guard/PAPER execution E2E, PAPER `feature_history` runtime support for `research_rule_spec_v1` Champions and the focused Stateful Champion PAPER E2E are implemented and tested.

**Current research execution order (updated 2026-10-19; retained as the research backlog)**

Historical note (2026-10-19): the API's pinned release manager had then been exercised in the verified cutover, and a worker release manager was still outstanding. **Status 2026-10-25:** the per-service `deploy/worker_release_switch.py` exists since `a154e01d` and has been used in production for the worker switches since 2026-10-24 (the Test-Robot units go through `deploy/setup-research-orchestrator.sh`; `docs/worker-release-operations.md`); the futures-worker unit, setup script and watchdog came with P10 (unit installed on the VPS 2026-10-25, not started). End-to-end Advisor research validation and independent profitability evidence are still outstanding.

The frozen Profit Protection Historical Adapter comparison is complete. The `+1.0% activation / 0.5% trail` hypothesis is `RULE_TESTED_NOT_BENEFICIAL`, remains research-only and is closed for this research cycle. Finish the existing self-learning loop before adding more subsystems:

1. **Verify trustworthy PAPER parent research.** Preserve all historical missing-parent audit evidence; never invent entry genomes, move a prospective epoch boundary or selectively exclude losing outcomes. The 2026-10-19 Learning logs reported potentially recoverable prospective momentum-day cohorts of **22 BTC/USD** and **16 ETH/USD** closed episodes, but counts alone do not prove admissible identity, independent evidence or profitability. Confirm source-decision/genome/fill/epoch integrity and check candidate persistence before advancing research.
2. **Prove one automatic end-to-end loss-research handoff.** Follow a genuinely eligible Learning finding through hypothesis, candidate, bounded historical research queue, stored discovery/holdout experiment and result; respect the one-new-run-per-24-hour budget and avoid repeating the full 2019–2026 history without new evidence.
3. **Require independent, after-cost performance evidence.** Preserve purged walk-forward, frozen holdout, no-lookahead, multi-symbol/regime checks, drawdown, fees, slippage and AI costs. Doing less badly than the parent alone is insufficient. Leave Evidence Policy at `NOT_ENOUGH_EVIDENCE` until independent replication and cross-symbol confirmation exist.
4. **Diagnose actual trading across the five PAPER agent types.** Distinguish legitimate HOLD from missing components, unreachable entry conditions, late/poor entries and exit failures; do not optimize for trade count alone.
5. **Operationalize self-diagnosis and provenance prevention.** Surface skip reasons, sample accumulation, missing immutable entry identity, queue state and health in monitoring/UI. Ensure new PAPER decisions/outcomes retain verifiable strategy identity at creation. Only permit safe, deterministic recovery.
6. **Build sufficient forward PAPER/PAPER-Shadow evidence before canary Champion execution.** Keep Shadow floors (192 observations / 24 actionable signals per side) provisional, activation operator-gated, and LIVE locked pending separately tested order reconciliation, emergency stop, idempotency and operational alerting.

**Production hardening required before LIVE**

- stronger login/rate-limit protection;
- database/RLS review;
- emergency stop;
- duplicate-order protection and idempotent execution;
- LIVE exchange order/fill/balance reconciliation and startup recovery; canonical internal order/fill IDs plus unique venue-ID slots are implemented, but no private exchange adapter uses them yet;
- operational alerts;
- LIVE-side enforcement equivalent to the existing PAPER colony daily-loss and total-exposure guards.

**Deferred research (not current execution order)**

- Add a separate point-in-time signal replay for `LATE_ENTRY`, reconstructing only information available before each historical entry from closed candles and frozen historical strategy/genome inputs.
- Only if explicitly selected in a later research cycle, rerank the remaining entry-failure families and design one new frozen single-rule counterfactual. Do not reopen the rejected global `resistance_room_gate` hypothesis automatically.
- Keep Replay Take-Profit Historical Adapter v1 parked unless it is explicitly selected as the next frozen research hypothesis.
- Keep further staged-entry/scale-in behavior changes research-only and version them separately from the current bounded `entry_cash_pct` PAPER sizing policy.
- Keep regime-controlled Champion activation as a later separately versioned policy; Champion PAPER Activation v1 must not invent regime thresholds.
- Delay local ML/meta-labeling until materially more forward labeled data exists.

No backlog item grants PAPER, Challenger, Champion, promotion or LIVE authority automatically.

### Learning order

The controlled loop and the post-review research order are now:

1. **Exit failure diagnosis:** complete.
2. **Fixed-entry exit counterfactual replay:** complete.
3. **Entry Failure Analyzer v1.1:** complete.
4. **Entry Counterfactual Research v1:** complete; current eligible PAPER evidence has no winner cohort and is therefore insufficient for rule promotion.
5. **Entry Baseline Exclusion Audit v1:** complete; exclusions are explained by historical persistence gaps.
6. **Learning Decision Layer v1:** implemented and the loop has reached its explicit STOP/review boundary.
7. **Sizing research:** blocked scale-in, staged-only attribution and whole-population staged-entry tooling are implemented as read-only diagnostics.
8. **Profit-protection research + historical validation:** complete. The frozen `+1.0% activation / 0.5% trail` BTC/USD + ETH/USD comparison is `RULE_TESTED_NOT_BENEFICIAL`; no PAPER exit-policy change follows and the same frozen hypothesis is closed rather than retuned.
9. **Production staged-entry sizing is explicit PAPER policy:** new seed genomes use bounded `entry_cash_pct` values while legacy genomes without the field keep prior sizing semantics. This production policy is separate from research promotion authority.

No learning or research stage may silently create trading authority.

### Promotion hardening roadmap

The non-executing promotion chain is now hardened through Promotion Gate v2: historical validation/walk-forward provides cost-aware economics and consistency evidence, Strategy Proposal requires `EVIDENCE_SUPPORTED`, PAPER Shadow compares the Challenger with a frozen Champion baseline, and Promotion Gate persists an immutable evidence snapshot plus a lifecycle decision. None of those steps grants order authority.

Before a promoted Champion may control PAPER, harden the boundary in this order:

1. **Finish evidence calibration:** collect genuinely independent same-symbol and cross-symbol evidence, then set defensible numeric sample/window/effect/coverage thresholds instead of tuning them to one historical run.
2. **Calibrate regime/window evidence:** v2 already freezes retrospective regime coverage and rejects non-positive median OOS window performance; add stricter regime/window thresholds only after enough independent evidence exists.
3. **Extend risk-adjusted economics where justified:** v2 already consumes cost-aware net PnL, drawdown and explicit exchange fee/slippage totals from Historical Validation. Add further risk-adjusted or AI/API-cost thresholds only when their measurement basis is stable.
4. **Calibrate Promotion Gate v2 thresholds:** keep the evidence contracts fixed, then version defensible numeric consistency/regime thresholds from accumulated real evidence rather than one sample.
5. **Build a versioned Champion-to-PAPER activation layer:** implemented as Champion PAPER Activation v1 — explicit, auditable, append-only, with immutable PENDING activation and exact promotion provenance.
6. **Automatic rollback v1 + Champion Health halt source:** rollback remains behind `PAPER_AUTOMATIC_ROLLBACK_ENABLED=false` by default and still triggers only from `execution_halted=true` on the exact ACTIVE promoted Champion agent. The separate `PAPER_CHAMPION_HEALTH_HALT_ENABLED=false` source can set that halt only after at least 20 reliable post-activation outcomes and sustained multi-metric degradation (4/5 severe checks, including mandatory negative recent return and economic PnL). Health evidence is fingerprint-bound into rollback provenance. Rollback restores the immutable previous Champion registry version and creates at most a PENDING activation; operator approval remains mandatory for ACTIVE authority and Risk Guard is unchanged.
7. **Canary the activated Champion in PAPER:** start with constrained allocation/exposure and compare realized behavior against the frozen promotion evidence before broader PAPER use.
8. **Add regime-controlled routing only later:** keep Market Regime Engine v2 deterministic, add confirmation/hysteresis against whipsaw, and require regime-specific evidence before switching strategies by regime.
9. **Keep LIVE last:** real exchange authority is blocked until PAPER activation/rollback, reconciliation, emergency controls and operational monitoring are proven.

Target flow:

~~~text
research source
    -> deterministic validation / purged walk-forward
    -> immutable Strategy Version + Challenger
    -> PAPER Shadow
    -> Promotion Gate v2
    -> non-executing Champion registry transition
    -> hardened activation gate
    -> constrained PAPER canary
    -> automatic rollback if required
    -> broader PAPER
    -> later: regime routing
    -> LIVE only after exchange-safety work
~~~

### Future local-ML preparation

TradingCenter should prepare for a later transition from selected external AI roles to VPS-hosted local ML models, but it should **not** train or deploy those models before enough clean labeled data exists and the current deterministic strategy foundation is measurable.

Build this in the following order:

1. **Preserve point-in-time features:** every decision used for future ML must retain the exact deterministic feature state available at decision time, including Quant values, market structure, regime metadata and relevant strategy context. Never reconstruct training features from future-adjusted data when an immutable decision-time snapshot is available.
2. **Version feature semantics:** persist a feature/schema version for ML-relevant snapshots so future training can distinguish changes in indicator formulas, market-structure logic, regime classification or feature normalization.
3. **Use market outcomes as ground truth:** continue labeling decisions with real forward outcomes, MFE/MAE, barrier-first-hit results, trade outcomes and costs. External AI outputs may be used as comparison signals or optional teacher features, but they are not the training truth.
4. **Measure whether an AI role has edge first:** use `ai_shadow_outcomes` to determine whether DeepSeek Quant, Claude Macro or Claude Critic contributes measurable value after cost. If a role shows no durable edge, prefer removing it instead of training a local model to imitate it.
5. **Create an ML dataset builder later:** construct reproducible training rows from immutable point-in-time features joined to forward outcome labels, with symbol, timestamp, horizon, regime, feature version and strategy/genome context preserved.
6. **Keep chronological validation:** ML training/evaluation must use time-ordered train/validation/test or walk-forward splits with purge/embargo where labels or feature windows can overlap. Random train/test shuffling is not acceptable for market evaluation.
7. **Add a Model Registry before deployment:** store model family, model version, feature-schema version, training range, symbols, horizons, hyperparameters, dataset hash/reference, validation metrics and artifact location.
8. **Run every local model in shadow mode first:** local models must generate predictions without trade authority and be compared against deterministic Python, the external AI role being considered for replacement, and realized market outcomes.
9. **Promote only after evidence:** replace an external AI role only if the VPS-hosted local model matches or improves its out-of-sample value while also improving cost, latency, stability or operational independence.
10. **Keep external AI for roles where it remains useful:** structured numeric trading inference is the most natural early candidate for local ML. Unstructured research, novel news and unusual macro/geopolitical interpretation may remain external longer.

Target migration flow:

~~~text
collect immutable decision-time features
    -> version feature semantics
    -> accumulate real forward outcomes
    -> measure external AI shadow edge
    -> remove role if no useful edge
       OR
    -> build reproducible ML dataset
    -> train VPS-hosted local model
    -> chronological/purged validation
    -> local-model shadow evaluation
    -> compare edge + cost + latency + stability
    -> replace external AI role only if evidence supports it
~~~

The long-term target is **deterministic Python + VPS-hosted local ML for repeatable numeric trading tasks**, with external LLM APIs reserved for research or genuinely unstructured information where they still demonstrate value.

## Planned strategy and signal expansion

This is a later research phase, not part of the current Q1/Q2 validation block. The goal is to let different agents use genuinely different deterministic trading signals and strategy families instead of only weighting the same Quant inputs differently.

Planned signal families:

- **Candlestick patterns:** bullish/bearish engulfing, hammer, shooting star, doji, morning/evening star, inside bar and pin-bar style rejection.
- **Fibonacci context:** 23.6%, 38.2%, 50%, 61.8% and 78.6% retracement zones plus extensions. Fibonacci levels must be anchored to deterministic swing-high/swing-low or pivot logic, never drawn subjectively after the fact.
- **Market structure:** higher highs/lows, lower highs/lows, breakouts, retests, support/resistance reactions and trend/pullback state.
- **Trend signals:** EMA relationships/crosses, price-vs-EMA state and trend-strength measurements.
- **Volume signals:** relative-volume spikes, volume-confirmed breakouts and volume confirmation/rejection.
- **Divergence:** deterministic price-vs-RSI or similar momentum divergence where the definition can be reproduced exactly in backtests.

Signals should be stored as measurable values where possible, for example distance to a Fibonacci level, distance to resistance, candle-body/wick ratios, relative volume and breakout strength, instead of reducing everything to a vague boolean.

Planned agent strategy families include:

- momentum;
- mean reversion;
- breakout;
- trend pullback;
- support/resistance reaction;
- volatility breakout.

A strategy registry is now implemented in `backend/app/services/strategy_registry.py`. Genomes can identify a `strategy_type`, and each registered strategy declares its required timeframes plus whether it is research-only. The existing PAPER lineages continue to fall back to `weighted_signal_v1`; `trend_pullback_v1` is the first separate registered research strategy. Evolution may later mutate bounded parameters or combine compatible filters, but new strategy logic must still be deterministic, backtestable and validated out-of-sample before reaching PAPER.