# Research robustness reports: Volatility Intelligence v1 and Monte Carlo Stress Testing v1

**Status:** merged to `main` 2026-10-22 (#403, `f170246`). **On the VPS
2026-10-22:** migration 104 applied through Deploy VPS `migrate`
(`MIGRATE_OK 128d1da…`, only that file); the API runs release `128d1da`
(`DEPLOY_API_OK`, rollback `447c5db`) and serves
`GET /v1/research/experiments/{id}/robustness`. The Test-Robot, "Kör nu" and
discovery run release `128d1da` (`setup-research-orchestrator.sh`) and
`RESEARCH_ROBUSTNESS_REPORTS_ENABLED=true` is set in
`/etc/tradingcenter/.env`. **First reports on the VPS 2026-10-22**
(`run_research_robustness.py pending --limit 2 --apply` from the release):
`breakout-trend-v2-btc-usd-s0` (29 trades) and
`breakout-trend-v2-btc-usd-s1-ai` (15 trades) got a `READY` volatility
profile (s0 failed in `normal`) and a Monte Carlo report
`INSUFFICIENT_DATA` / `too_few_trades` (floor 30), as designed. Verified with
unit tests and with walk-forward windows produced by the real backtest engine
(fees 40 bps, slippage 5 bps, 100 USD per window) on synthetic candles; no
report has been computed from production data yet.
`RESEARCH_ROBUSTNESS_REPORTS_ENABLED` is `false` by default.

Both features analyse **stored** research results. They are research only:
they do not change the Quant score, an order decision, Risk Guard, a
Challenger, the Promotion Gate, a Champion, PAPER or LIVE, they register no
strategy feature and they optimize nothing. A Monte Carlo path is never a
trade, independent evidence or an extra out-of-sample window.

## Where the code lives

| Piece | File |
| --- | --- |
| Verified trade sample from stored windows | `backend/app/services/research_trade_sample.py` |
| Point-in-time realized-volatility series (Quant indicator code) | `backend/app/services/quant.py`, `quant_volatility_series` |
| Volatility Intelligence v1 | `backend/app/services/volatility_intelligence.py` |
| Monte Carlo Stress Testing v1 (and BTC/ETH together) | `backend/app/services/monte_carlo_stress.py` |
| Offline orchestration, Postgres repository, API view | `backend/app/services/research_robustness.py` |
| Operator CLI | `backend/scripts/run_research_robustness.py` |
| Test-Robot hook | `backend/scripts/run_research_orchestrator.py` (`research_robustness`, `research_robustness_after_test`) |
| Storage | `backend/postgres/migrations/104_research_robustness_reports.sql` |
| Read-only API | `GET /v1/research/experiments/{experiment_id}/robustness` (`backend/app/main.py`) |
| Dashboard | Research Hub popup, "Volatility & stress (research only)" (`app/dashboard/research-robustness.tsx`, `research-robustness-model.ts`); Strategy Lab learning lines |

## Input: the stored experiment

A report reads one `research_experiments` row (status `completed`) and its
`research_experiment_windows` rows. Each window's `result.strategy` is the
full backtest result the validation stored, including `trade_audit`,
`initial_capital_usd`, `return_pct`, `max_drawdown_pct`, fees and slippage.

`research_trade_sample.extract_trade_sample` turns the windows into one
verified sample and refuses, never repairs, what does not reconcile:

- every window keeps its own starting capital (100 USD in candidate
  validation, `RESEARCH_WINDOW_CAPITAL_USD`) and its own test period; the
  equity before a trade is that capital plus the realized net PnL of the
  window's earlier trades;
- net PnL is the backtest's own figure after fees and slippage (cash after
  the exit minus cash before the entry); AI platform cost is never part of it
  (`trading-excluding-ai-v2`);
- fatal issues (the sample is unusable, every report says
  `INSUFFICIENT_DATA` with the codes as `reasons`): `no_windows`,
  `missing_window_capital`, `missing_trade_audit`, `trade_count_mismatch`,
  `invalid_trade_fields`, `trade_outside_window`, `overlapping_trades`,
  `non_positive_equity`, `pnl_reconciliation_mismatch` (the trades' net PnL
  differs from the window's stored `return_pct` x capital by more than
  0.01 % of the capital);
- `mae_missing` is not fatal; it only removes the intra-trade drawdown
  estimate.

Candles come from `historical_candles` through
`research_timeframe_synthesis.load_research_timeframe_candles`, the loader
candidate validation uses (30m and 180m synthesized from 15m and 60m with the
same aggregation). The request starts `warmup_bars(timeframe)` candles before
the experiment's period. The exchange is `MARKET_DATA_PROVIDER`, as in the
runners. The timeframe is the strategy's signal timeframe (first entry rule
of the stored genome), else the replay's base interval.

## Volatility Intelligence v1

**Values** (per closed candle, `quant.quant_volatility_series`; the same
normalization and indicator code as the Quant snapshot, checked equal to the
snapshot value at every point by a test):

| Field | Meaning |
| --- | --- |
| `volatility_20_pct` | population standard deviation of the last 20 log returns, percent per bar of the timeframe |
| `volatility_daily_pct` | `volatility_20_pct x sqrt(1440 / timeframe)` |
| `volatility_annualized_pct` | `volatility_20_pct x sqrt(365 x 1440 / timeframe)` (crypto trades 24/7) |
| `atr_pct` | ATR(14) / close x 100 |
| `bollinger_bandwidth_pct` | (upper - lower) / middle x 100, Bollinger(20, 2) |
| `volatility_percentile` | rank of `volatility_20_pct` among the earlier candles only |
| `bandwidth_percentile` | the same for the bandwidth |
| `volatility_change_ratio` | `volatility_20_pct` now / 20 candles earlier |

Warm-up: 21 candles for the volatility, 20 for the bandwidth, 56 for ATR
(an EWM, so its start must weigh under 2 %). The percentile looks back
90 days of candles (`round(90 x 1440 / timeframe)`, at least 30, at most
10,000 candles: 1m therefore looks back about 7 days, which the report
states as `percentile_lookback_days_effective`) and needs at least half of
that window of earlier values; before that it is `null`.

Only realized volatility. Implied volatility needs a point-in-time options
data source TradingCenter does not have; every profile says
`implied_volatility.included = false`.

**States per candle:** `compressed` (percentile <= 20), `normal`,
`expanded` (>= 80), `unknown` (no percentile); trend `rising` (ratio >= 1.25),
`falling` (<= 0.8), `stable`; `squeeze` when the bandwidth percentile is
<= 20. These are research labels, not strategy features (the Strategy Lab
catalog, the Feature Engine and `QUANT_RESEARCH_FEATURE_WARMUPS` are
unchanged).

**Point in time:** a candle's value and percentile use that candle and the
candles before it only (a test checks that a prefix of the candles gives the
same rows). A trade is labelled from the last candle closed at or before its
entry time; a candle older than two bars counts as a data gap (`unknown`).
The retrospective walk-forward window regime
(`walk_forward.classify_test_window_regime`) is not used. The Market Regime
Engine label stored with each trade at the decision
(`entry_market_regime.volatility_state`, `market-regime-v2`) is reported
unchanged next to the new states.

**Profile** (`report_kind = volatility_profile`): per state, trend, squeeze
and Market Regime state the trades, wins, losses, net PnL after fees and
slippage, gross PnL and costs, the walk-forward windows with trades and how
many were positive (every test window is outside its training period), and
from 10 trades on (`MIN_GROUP_TRADES`) also win rate, profit factor, mean,
median and worst trade return (percent of the window equity before the
entry), expectancy, the realized-PnL drawdown of the group's trades in order,
cost share and positive-window share. A smaller group is `INSUFFICIENT_DATA`
and shows counts only. Also: the share of the test windows' candles in each
state (the market's own volatility), the observation at the end of the
period, the comparison of each state's mean trade return with all trades,
and `states_worked` (net PnL > 0 and at least half its windows positive) and
`states_failed` (net PnL <= 0). The profile as a whole is `READY` only with
at least 10 trades and 10 labelled trades.

`scripts/run_research_robustness.py current --symbol BTC/USD --timeframe 60`
prints the latest observation of the stored historical candles (read-only).

## Monte Carlo Stress Testing v1

**Method** (`circular_moving_block_bootstrap_of_trade_returns_per_walk_forward_window`):
the chronological trade returns (net PnL after costs / window equity before
the entry) are resampled in circular blocks of `max(1, round(n^(1/3)))`
consecutive trades, which keeps serial dependence (streaks, clustered
regimes). The resampled sequence is cut into the original windows: each
window keeps its trade count, its fresh capital and its period. Per path:
net PnL = sum of the windows (the Research Hub convention), return = the
windows compounded, drawdown = the worst window, and the longest losing
streak. A return cannot fall below -100 % (long-only spot, no leverage).

**Seed and size:** `seed` 20261022 by default (`--seed` in the CLI),
`RESEARCH_MONTE_CARLO_SIMULATIONS` (default 2000, 100-10,000). numpy
`PCG64(seed)`; the same seed, sample and settings reproduce the report
exactly. Every scenario uses the same random draws (common random numbers).
At least 30 trades (`MIN_TRADES`), at most 100,000 (`LIMIT_EXCEEDED`
beyond); resampled matrices are processed in chunks of at most 2,000,000
cells (tens of MB of RAM).

**Scenarios** (applied to every stored trade before resampling):
`baseline`; `cost_x2` (fees and slippage paid twice); `cost_plus_10bps`
(10 extra bps per side on entry and exit notional); `degraded_market`
(winning returns x 0.75, losing returns and MAE x 1.25); `combined`
(`cost_x2` and `degraded_market`).

**Output per scenario:** the observed (unshuffled) values, which reproduce
the stored result; `probability_negative_net_pnl`; the probability that the
worst window drawdown reaches 10, 20 and 30 %; distributions (mean, min, max,
p1/p5/p25/p50/p75/p95/p99, expected shortfall of the worst 5 %) of net PnL,
compound return, worst-window drawdown, the intra-trade drawdown estimate
and the losing streak.

**Business outcome versus mark-to-market.** The simulated drawdown is the
realized-equity drawdown between closed trades. The stored trades carry no
equity curve, so the mark-to-market (intra-trade) drawdown is only
*estimated*: from the realized equity peak to the equity before the entry
minus the entry costs and the stored adverse excursion of the full position
(`path_metrics.mae_pct`). A partial exit is ignored (overstates the move); a
peak inside a trade is not stored (can understate the drawdown). The
validation's own mark-to-market drawdown per window
(`strategy.max_drawdown_pct`) is reported as observed history and never
resampled. No equity curve was added to the stored results: the MAE estimate
plus the observed MTM figure was judged enough for v1 and the limitation is
stated in every report.

### BTC/USD and ETH/USD together (`report_kind = joint_stress`)

Only for a queue entry that tested both symbols, and only when both samples
are usable and their walk-forward windows are identical (`test_start`,
`test_end`); otherwise `INSUFFICIENT_DATA` with `missing_symbol:…`,
`<symbol>:<issue>` or `windows_not_synchronized`. Method
`synchronized_calendar_block_bootstrap_of_trade_pnl`: the common test time
is cut into 7-day blocks per window; each trade's net PnL (USD) goes to the
block of its exit; blocks are resampled jointly (the same calendar block for
both symbols), which keeps the real cross-symbol dependence. It needs at
least 30 trades together and 8 blocks with trades. Output: the probability
of a negative combined net PnL and of both symbols negative, distributions
of the combined net PnL and the combined realized drawdown (USD and percent
of the two symbols' window capital), the observed values and the correlation
of the block PnLs when both traded.

Real exposure comes from the trade audits: the time both positions were open
at once and the notional of the largest overlap. With an overlap and both
price series, `correlated_exposure.build_correlated_exposure_context` (the
same function as the colony's correlated-exposure context) measures the
correlation of the two symbols' closes during the concurrent exposure, and
the report adds deterministic mark-to-market shocks (5, 10, 20 % drop of both
held positions). Without an overlap the section says
`NO_CONCURRENT_EXPOSURE`; without prices `INSUFFICIENT_DATA`. No correlation
is assumed.

## Storage: `research_robustness_reports` (migration 104)

One row per report kind, report version and input fingerprint (`unique`):
the fingerprint covers the stored trades, the candles (count, first, last,
sha256 of OHLC), every parameter, the seed and the number of simulations.
Rows are append-only (an update is refused by a trigger); deleting an
experiment deletes its reports. Columns: `report_kind`
(`volatility_profile`, `monte_carlo_stress`, `joint_stress`),
`report_version` (`volatility-intelligence-v1`, `monte-carlo-stress-v1`),
`input_fingerprint`, `experiment_id` (null for joint), `experiment_ids`,
`queue_entry_id`, `symbol`, `timeframe_minutes`, `status` (`READY`,
`INSUFFICIENT_DATA`, `LIMIT_EXCEEDED`), `seed`, `simulations`,
`sample_size`, `report` (aggregates and percentiles only, at most 256 KB;
no per-trade rows). Every report also records `evidence_partition`: whether
the experiment's period reaches the holdout of its timeframe
(`research_evidence_status.touches_holdout`; the stored exclusive end counts
as the day before, so validation block 4 ending 2024-12-31 is not holdout).

With Research Validation v2 every block of a validation batch is its own
queue entry with its own experiments, so each block gets its own reports;
the holdout block's reports are marked holdout.

Apply before enabling the robot hook or using `--apply`:
`deploy/apply-postgres-migrations.sh --apply-explicit 104_research_robustness_reports.sql --acknowledge-legacy-ledger`
(see `docs/migration-ledger-legacy.md`).

## When reports are computed

Never in an API request. Two ways:

1. **Test-Robot** (`RESEARCH_ROBUSTNESS_REPORTS_ENABLED=true`): after every
   finished test (`completed` or `rejected`, fixed profile or Strategy Lab)
   and at the start of every nightly `run` and `discover`, before Strategy
   Lab learns from the test. Each time it handles at most
   `RESEARCH_ROBUSTNESS_MAX_ENTRIES_PER_RUN` (default 2, 1-10) finished
   entries whose experiments lack a report of the current versions, the
   just-finished entry first. It reads stored results and candles only (no
   backtest, no AI call), runs inside the robot's own process and lock, and
   never raises: a failure is reported in the robot's log and the test
   outcome stands. An entry that fails is retried on the next run.
2. **Operator CLI** (`backend/scripts/run_research_robustness.py`, from a
   research clone with the environment loaded): `experiment
   --experiment-id <uuid>`, `entry --entry-id <queue entry>`, `pending
   --limit N` (prints without `--apply`, stores with it); `--seed`,
   `--simulations`.

## Read-only API and dashboard

`GET /v1/research/experiments/{experiment_id}/robustness` (protected) returns
the newest report of each kind for the experiment, including the joint
report that covers it: `{experiment_id, reports: [{id, report_kind,
report_version, input_fingerprint, experiment_id, experiment_ids,
queue_entry_id, symbol, timeframe_minutes, status, seed, simulations,
sample_size, created_at, report}], authority}`. `409` without PostgreSQL,
`503` when the table cannot be read (for example before migration 104).

The Research Hub popup of a finished test has a collapsed section
"Volatility & stress (research only)". Opening it reads the endpoint for each
experiment of the job: the volatility state table (with market time per
state), the states worked/failed, the stress scenario table (observed net
PnL, P(net PnL < 0), net PnL p5/p50, window drawdown p95, intra-trade
estimate p95, losing streak p95), the observed MTM drawdown, the BTC/ETH
joint figures and each report's version and fingerprint. An insufficient
report shows its reasons and no risk figure. The texts are in Swedish and
English (`t.researchHub.robustness`, `docs/dashboard-i18n.md`); trading and
technical terms stay English in both.

## Strategy Lab Learning and its evidence flow

When the robot hook is enabled, Strategy Lab learns from a test after its
reports exist. `strategy_lab_learning.analyze_entry` then adds
`volatility_states_worked`, `volatility_states_failed` (`SYMBOL:state` when
the test had several symbols) and `volatility_profiles` (report id,
experiment, version, input fingerprint, status) to the learning's
`analysis`. Only `READY` profiles give states, and only a profile of the same
evidence partition (a holdout profile only on a holdout learning, decided by
`research_evidence_status.entry_is_holdout` like the learning's own
`holdout`). A batch's development result (`<batch_id>:development`) unites
the profiles of its development blocks' experiments; the holdout block is
never learned from. The
learning's result fingerprint and version are unchanged; a learning stored
before its profile existed keeps no volatility states (learnings are
append-only). Strategy Lab discovery reads the states through the learning's
T item (`strategy_lab_knowledge.learning_item`), never from the holdout
(holdout learnings are excluded there). Monte Carlo figures never enter a
learning, a verdict, discovery, the autopilot, the Promotion Gate or a
Challenger.

## Strategy Lab Discovery

**Status:** merged in #410; on the VPS on `e89d018` since 2026-10-22 (API, Test-Robot and discovery). The first discovery run with the profiles is not verified yet.

Discovery also reads the stored profiles directly
(`PostgresStrategyLabKnowledgeReader.volatility_profiles`), so ordinary
Research Hub tests and reports computed after a test reach it, not only
Strategy Lab learnings. A profile is attached as `derived_analysis` to the
evidence item that already stands for its experiment (the Knowledge Bank
historical test, else the research result; its own `V` reference only
without one), the original evidence quality is kept, a learning citing the
same report keeps only the report id, and reports of the holdout or with
missing or contradicting provenance are excluded. Monte Carlo reports are
never read. Contract: `docs/strategy-lab-ai-discovery.md`, "Knowledge
retrieval", "Volatility profiles".

## Not in v1

- Implied volatility (no point-in-time options data).
- A stored per-step equity curve; mark-to-market drawdown is estimated from
  MAE as above.
- Joint stress for other symbol pairs or more than two symbols.
- Any use of the states as entry filters. That would be a new strategy
  feature and needs its own validation and decision.

## Related: research risk analysis

Daily mark-to-market CVaR / Expected Shortfall, execution-side liquidity
stress (spread, slippage, fees, partial and skipped fills on candle volume)
and decision-time regime performance per validation batch are a separate,
complementary analysis computed by the Test-Robot's `diagnose` step: see
`docs/architecture.md`, "Research risk analysis: CVaR, liquidity stress and
regime performance".
