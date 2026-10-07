// Shared representative data for the 5 dashboard design demos.
// Values are illustrative (crypto + equities trader context), not live.
// Every metric here maps to something the backend already computes — including
// the "gaps" that are currently not surfaced in the real dashboard
// (open-position risk, realized-PnL blotter, profit factor, expectancy R,
// MFE/MAE, Brier/ECE calibration, cost-drag attribution, benchmark deltas).

export const demoData = {
  portfolio: {
    totalEquityUsd: 104_820,
    dayPnlUsd: 1_240,
    dayPnlPct: 1.2,
    openPositions: 3,
    exposureUsd: 38_400,
    exposurePct: 36.6,
    exposureLimitUsd: 52_000,
    dailyLossUsd: -310,
    dailyLossLimitUsd: -2_000,
    activeAgents: 7,
    deadAgents: 12,
    generations: 9,
    aiCostDayUsd: 2.14,
  },

  // Open-position risk — currently dropped by the frontend Overview type.
  openPositions: [
    { agent: "balanced-day-7", symbol: "BTC/USD", side: "long",  qty: 0.21, entryPrice: 94_210, markPrice: 95_060, unrealizedPnlUsd: 178, unrealizedPnlPct: 0.90, stopLoss: 92_600, takeProfit: 97_900, rr: 2.3, holdMinutes: 142, regime: "trend_up", requestedNotionalUsd: 24_900, approvedNotionalUsd: 19_962, bindingCap: "exposure 0.80×", spreadBps: 1.4, maxHoldRemainingMin: 218, mfePct: 1.34, maePct: -0.42 },
    { agent: "macro-swing-3",  symbol: "ETH/USD", side: "long",  qty: 3.4,  entryPrice: 3_356,  markPrice: 3_402,  unrealizedPnlUsd: 156, unrealizedPnlPct: 1.37, stopLoss: 3_280,  takeProfit: 3_520,  rr: 2.1, holdMinutes: 410, regime: "trend_up", requestedNotionalUsd: 11_566, approvedNotionalUsd: 11_566, bindingCap: "none", spreadBps: 2.1, maxHoldRemainingMin: 1_030, mfePct: 1.71, maePct: -0.58 },
    { agent: "conservative-day-5", symbol: "BTC/USD", side: "short", qty: 0.08, entryPrice: 95_400, markPrice: 95_060, unrealizedPnlUsd: 27, unrealizedPnlPct: 0.36, stopLoss: 96_300, takeProfit: 93_200, rr: 2.4, holdMinutes: 38, regime: "range", requestedNotionalUsd: 9_540, approvedNotionalUsd: 7_605, bindingCap: "drawdown 0.50×", spreadBps: 1.6, maxHoldRemainingMin: 82, mfePct: 0.61, maePct: -0.24 },
  ],

  // Realized trade blotter — recent_trades is returned by the backend but
  // dropped by the frontend. fees/slippage/R-multiple/exit reason included.
  trades: [
    { agent: "balanced-day-7",     symbol: "BTC/USD", side: "long",  entryPrice: 93_100, exitPrice: 94_480, realizedPnlUsd: 289, feeUsd: 1.9, slippageUsd: 2.4, returnPct: 1.48, rMultiple: 1.9, holdMinutes: 96,  exitReason: "take_profit", closedAt: "2026-10-07T08:42:00Z", refPrice: 93_088, refSide: "ask", slippageBps: 1.3, mfePct: 1.62, maePct: -0.31, plannedRiskR: 1.0, rReliable: true,  triggerPrice: 94_480, entryScore: 0.64, entryConfidence: 0.71, exitScore: 0.58, exitConfidence: 0.69 },
    { agent: "macro-swing-3",      symbol: "ETH/USD", side: "long",  entryPrice: 3_298,  exitPrice: 3_262,  realizedPnlUsd: -122, feeUsd: 2.1, slippageUsd: 3.0, returnPct: -1.09, rMultiple: -1.0, holdMinutes: 512, exitReason: "stop_loss",  closedAt: "2026-10-07T06:10:00Z", refPrice: 3_296,  refSide: "ask", slippageBps: 2.2, mfePct: 0.44, maePct: -1.18, plannedRiskR: 1.0, rReliable: true,  triggerPrice: 3_262,  entryScore: 0.31, entryConfidence: 0.52, exitScore: -0.40, exitConfidence: 0.60 },
    { agent: "conservative-day-5", symbol: "BTC/USD", side: "long",  entryPrice: 92_040, exitPrice: 92_910, realizedPnlUsd: 174, feeUsd: 1.5, slippageUsd: 1.8, returnPct: 0.95, rMultiple: 1.2, holdMinutes: 73,  exitReason: "signal_exit", closedAt: "2026-10-07T05:03:00Z", refPrice: 92_030, refSide: "ask", slippageBps: 1.1, mfePct: 1.05, maePct: -0.28, plannedRiskR: 1.0, rReliable: true,  triggerPrice: null,   entryScore: 0.47, entryConfidence: 0.63, exitScore: 0.21, exitConfidence: 0.55 },
    { agent: "balanced-day-7",     symbol: "ETH/USD", side: "short", entryPrice: 3_410,  exitPrice: 3_388,  realizedPnlUsd: 61,  feeUsd: 1.7, slippageUsd: 2.2, returnPct: 0.64, rMultiple: 0.7, holdMinutes: 51,  exitReason: "max_hold",    closedAt: "2026-10-07T03:55:00Z", refPrice: 3_412,  refSide: "bid", slippageBps: 1.9, mfePct: 0.88, maePct: -0.35, plannedRiskR: 1.0, rReliable: false, triggerPrice: null,   entryScore: 0.33, entryConfidence: 0.49, exitScore: 0.12, exitConfidence: 0.44 },
    { agent: "macro-swing-3",      symbol: "BTC/USD", side: "long",  entryPrice: 90_880, exitPrice: 93_020, realizedPnlUsd: 402, feeUsd: 2.4, slippageUsd: 3.1, returnPct: 2.35, rMultiple: 2.8, holdMinutes: 680, exitReason: "take_profit", closedAt: "2026-10-06T22:18:00Z", refPrice: 90_866, refSide: "ask", slippageBps: 1.5, mfePct: 2.71, maePct: -0.52, plannedRiskR: 1.0, rReliable: true,  triggerPrice: 93_020, entryScore: 0.72, entryConfidence: 0.78, exitScore: 0.66, exitConfidence: 0.74 },
  ],

  // Multi-timeframe quant per symbol.
  quant: [
    { symbol: "BTC/USD", timeframe: "1m",  close: 95_060, rsi: 57, score: 0.42,  bias: "up",         atrPct: 0.18, trend: "up",   macdHist: 18.4,  ema200DistPct: 1.9, bbBandwidthPct: 0.9, bbBreakout: "none", vwap: 94_980, momentumPct: 0.21, volumeRatio: 1.14, structureDirection: "uptrend" },
    { symbol: "BTC/USD", timeframe: "5m",  close: 95_060, rsi: 61, score: 0.55,  bias: "up",         atrPct: 0.31, trend: "up",   macdHist: 42.1,  ema200DistPct: 2.4, bbBandwidthPct: 1.6, bbBreakout: "up",   vwap: 94_820, momentumPct: 0.48, volumeRatio: 1.31, structureDirection: "uptrend" },
    { symbol: "BTC/USD", timeframe: "15m", close: 95_060, rsi: 64, score: 0.68,  bias: "strong_up",  atrPct: 0.47, trend: "up",   macdHist: 88.6,  ema200DistPct: 3.1, bbBandwidthPct: 2.7, bbBreakout: "up",   vwap: 94_410, momentumPct: 0.92, volumeRatio: 1.42, structureDirection: "uptrend" },
    { symbol: "BTC/USD", timeframe: "60m", close: 95_060, rsi: 58, score: 0.33,  bias: "up",         atrPct: 0.82, trend: "up",   macdHist: 61.3,  ema200DistPct: 4.8, bbBandwidthPct: 4.1, bbBreakout: "none", vwap: 93_700, momentumPct: 1.44, volumeRatio: 1.08, structureDirection: "uptrend" },
    { symbol: "ETH/USD", timeframe: "1m",  close: 3_402,  rsi: 52, score: 0.12,  bias: "neutral",    atrPct: 0.22, trend: "flat", macdHist: 0.6,   ema200DistPct: 0.4, bbBandwidthPct: 1.1, bbBreakout: "none", vwap: 3_399,  momentumPct: 0.05, volumeRatio: 0.97, structureDirection: "range" },
    { symbol: "ETH/USD", timeframe: "5m",  close: 3_402,  rsi: 55, score: 0.28,  bias: "up",         atrPct: 0.36, trend: "up",   macdHist: 2.3,   ema200DistPct: 0.9, bbBandwidthPct: 1.5, bbBreakout: "none", vwap: 3_392,  momentumPct: 0.18, volumeRatio: 1.06, structureDirection: "range" },
    { symbol: "ETH/USD", timeframe: "15m", close: 3_402,  rsi: 49, score: -0.08, bias: "neutral",    atrPct: 0.52, trend: "flat", macdHist: -1.1,  ema200DistPct: 0.2, bbBandwidthPct: 2.2, bbBreakout: "none", vwap: 3_406,  momentumPct: -0.12, volumeRatio: 0.91, structureDirection: "range" },
    { symbol: "ETH/USD", timeframe: "60m", close: 3_402,  rsi: 46, score: -0.21, bias: "down",       atrPct: 0.91, trend: "down", macdHist: -6.4,  ema200DistPct: -1.3, bbBandwidthPct: 3.8, bbBreakout: "down", vwap: 3_441,  momentumPct: -0.67, volumeRatio: 1.03, structureDirection: "downtrend" },
  ],

  // Nearest support/resistance per symbol with distance + strength.
  structureLevels: [
    { symbol: "BTC/USD", nearestSupport: 93_800, nearestResistance: 95_900, distToSupportPct: 1.33, distToResistancePct: 0.88, supportStrength: "strong",   resistanceStrength: "moderate" },
    { symbol: "ETH/USD", nearestSupport: 3_356,  nearestResistance: 3_470,  distToSupportPct: 1.35, distToResistancePct: 2.00, supportStrength: "moderate", resistanceStrength: "weak" },
  ],

  regime: {
    primary: "trend_up",
    directional: "bullish",
    volatility: "normal",
    trendAgreement: 0.72,
    directionalState: "bullish",
    volatilityState: "normal",
    volatilityRatio: 1.08,
    localBias: "up",
    macroBias: "neutral",
    trendAgreementBool: true,
  },

  // Market intelligence — news regime, event risk and macro vintage.
  marketIntel: {
    newsRegime: "risk_on",
    eventRisk: 0.34,
    eventRiskLevel: "medium",
    events: [
      { headline: "US CPI prints cooler than expected", category: "macro",  severity: 0.72, impact: "bullish", surprise: -0.3, source: "bls.gov" },
      { headline: "Spot BTC ETF net inflows extend streak", category: "flows", severity: 0.55, impact: "bullish", surprise: 0.4, source: "farside" },
      { headline: "FOMC member hints at slower cuts", category: "macro", severity: 0.48, impact: "bearish", surprise: 0.2, source: "reuters" },
    ],
    macro: { seriesCount: 42, vintageDate: "2026-10-06", pointInTime: true },
    freshnessSeconds: 54,
    isFresh: true,
    fingerprint: "a3f19c",
  },

  // Agent decisions (recent).
  decisions: [
    { agent: "balanced-day-7",     provider: "deepseek", model: "quant",  symbol: "BTC/USD", action: "buy",  score: 0.68, confidence: 0.74, rationale: "15m breakout + 60m uptrend filter", at: "2026-10-07T09:02:00Z" },
    { agent: "macro-swing-3",      provider: "claude",   model: "macro",  symbol: "ETH/USD", action: "hold", score: 0.09, confidence: 0.41, rationale: "Mixed regime, macro risk event pending", at: "2026-10-07T09:01:00Z" },
    { agent: "conservative-day-5", provider: "deepseek", model: "quant",  symbol: "BTC/USD", action: "sell", score: -0.44, confidence: 0.63, rationale: "Range rejection at resistance", at: "2026-10-07T08:58:00Z" },
    { agent: "balanced-day-7",     provider: "claude",   model: "critic", symbol: "ETH/USD", action: "hold", score: 0.02, confidence: 0.38, rationale: "Critic blocked entry: drawdown cap", at: "2026-10-07T08:55:00Z" },
  ],

  // Accuracy vs naive baseline + calibration (Brier/ECE are backend gaps).
  accuracy: [
    { agent: "deepseek-quant", horizon: "15m",  samples: 412, coveragePct: 88, accuracyPct: 57.2, baselinePct: 50.4, edgePp: 6.8, brier: 0.228, ecePct: 4.1, evidenceStatus: "OBSERVATIONAL", confidenceGapPp: 2.3, successCount: 236, failureCount: 176, classSupportOk: true,  reliabilityBins: [ { meanConfidence: 0.55, observedRate: 0.52, sampleSize: 118 }, { meanConfidence: 0.65, observedRate: 0.61, sampleSize: 142 }, { meanConfidence: 0.75, observedRate: 0.71, sampleSize: 96 }, { meanConfidence: 0.85, observedRate: 0.80, sampleSize: 56 } ] },
    { agent: "deepseek-quant", horizon: "60m",  samples: 388, coveragePct: 85, accuracyPct: 59.9, baselinePct: 51.1, edgePp: 8.8, brier: 0.214, ecePct: 3.3, evidenceStatus: "OBSERVATIONAL", confidenceGapPp: 1.4, successCount: 232, failureCount: 156, classSupportOk: true,  reliabilityBins: [ { meanConfidence: 0.55, observedRate: 0.54, sampleSize: 102 }, { meanConfidence: 0.65, observedRate: 0.63, sampleSize: 131 }, { meanConfidence: 0.75, observedRate: 0.73, sampleSize: 101 }, { meanConfidence: 0.85, observedRate: 0.82, sampleSize: 54 } ] },
    { agent: "claude-macro",   horizon: "1440m", samples: 96, coveragePct: 71, accuracyPct: 61.4, baselinePct: 52.0, edgePp: 9.4, brier: 0.205, ecePct: 5.0, evidenceStatus: "INSUFFICIENT_CLASS_SUPPORT", confidenceGapPp: -3.1, successCount: 59, failureCount: 37, classSupportOk: false, reliabilityBins: [ { meanConfidence: 0.55, observedRate: 0.49, sampleSize: 28 }, { meanConfidence: 0.65, observedRate: 0.60, sampleSize: 31 }, { meanConfidence: 0.75, observedRate: 0.74, sampleSize: 24 }, { meanConfidence: 0.85, observedRate: 0.77, sampleSize: 13 } ] },
    { agent: "claude-critic",  horizon: "15m",  samples: 402, coveragePct: 90, accuracyPct: 54.1, baselinePct: 50.4, edgePp: 3.7, brier: 0.241, ecePct: 6.2, evidenceStatus: "OBSERVATIONAL", confidenceGapPp: 5.4, successCount: 217, failureCount: 185, classSupportOk: true,  reliabilityBins: [ { meanConfidence: 0.55, observedRate: 0.50, sampleSize: 140 }, { meanConfidence: 0.65, observedRate: 0.58, sampleSize: 138 }, { meanConfidence: 0.75, observedRate: 0.66, sampleSize: 84 }, { meanConfidence: 0.85, observedRate: 0.72, sampleSize: 40 } ] },
  ],

  // AI shadow eval — model forecasts graded vs naive baselines.
  aiShadow: [
    { role: "quant",  provider: "deepseek", model: "quant",  horizon: "15m",  accuracyPct: 57.2, bestNaivePct: 50.4, bestNaiveStrategy: "persistence", edgePp: 6.8, freshAccuracyPct: 58.1, reusedAccuracyPct: 55.9, coveragePct: 88, evalCostUsd: 0.42, meanForwardReturnPct: 0.21 },
    { role: "macro",  provider: "claude",   model: "macro",  horizon: "1440m", accuracyPct: 61.4, bestNaivePct: 52.0, bestNaiveStrategy: "drift",       edgePp: 9.4, freshAccuracyPct: 62.0, reusedAccuracyPct: 60.1, coveragePct: 71, evalCostUsd: 0.18, meanForwardReturnPct: 0.44 },
    { role: "critic", provider: "claude",   model: "critic", horizon: "15m",  accuracyPct: 54.1, bestNaivePct: 50.4, bestNaiveStrategy: "persistence", edgePp: 3.7, freshAccuracyPct: 54.6, reusedAccuracyPct: 53.2, coveragePct: 90, evalCostUsd: 0.37, meanForwardReturnPct: 0.09 },
    { role: "ensemble", provider: "gemini", model: "flash",  horizon: "60m",  accuracyPct: 58.6, bestNaivePct: 51.1, bestNaiveStrategy: "momentum",    edgePp: 7.5, freshAccuracyPct: 59.3, reusedAccuracyPct: 57.4, coveragePct: 82, evalCostUsd: 0.06, meanForwardReturnPct: 0.27 },
  ],

  // Decision provenance — one end-to-end integrity trace for a single decision.
  decisionProvenance: {
    decisionId: "dec_7c3f91",
    agent: "balanced-day-7",
    symbol: "BTC/USD",
    action: "buy",
    strategyScore: 0.68,
    confidence: 0.74,
    rationale: "15m breakout confirmed by 60m uptrend filter; event risk medium but news regime risk_on",
    integrity: {
      runtimeIntelligenceLinked: true,
      marketSnapshotLinked: true,
      riskEvaluationLinked: true,
      executionOrderLinked: true,
      executionFillLinked: true,
      tradeLinked: true,
      outcomeLinked: true,
    },
    risk: {
      requestedAction: "buy",
      approvedAction: "buy",
      requestedNotionalUsd: 24_900,
      approvedNotionalUsd: 19_962,
      reason: "exposure cap 0.80× applied",
    },
    intelligence: [
      { role: "quant",  provider: "deepseek", model: "quant",  costUsd: 0.012, reusedCache: false },
      { role: "macro",  provider: "claude",   model: "macro",  costUsd: 0.008, reusedCache: true },
      { role: "critic", provider: "claude",   model: "critic", costUsd: 0.009, reusedCache: false },
      { role: "ensemble", provider: "gemini", model: "flash",  costUsd: 0.002, reusedCache: true },
    ],
    outcome: {
      netReturnPct: 1.48,
      excessReturnPct: 0.61,
      mfePct: 1.62,
      maePct: -0.31,
      economicPnlUsd: 284.7,
    },
    knowledgeProvenance: { sourceTitle: "Smart Money Concepts — liquidity sweeps", sourceKind: "youtube", consumptionProven: false },
    strategyVersion: { id: "strat_balanced-day_v7", lineage: "balanced-day", promotedAt: "2026-09-28T00:00:00Z" },
    chain: [
      { step: "Knowledge",        proven: false, detail: "Source influence inferred, not cryptographically linked to this version" },
      { step: "Strategy version", proven: true,  detail: "balanced-day v7 — promoted 2026-09-28" },
      { step: "AI runtime",       proven: true,  detail: "quant+macro+critic+ensemble consensus logged" },
      { step: "Decision",         proven: true,  detail: "dec_7c3f91 — buy BTC/USD score 0.68" },
      { step: "Risk Guard",       proven: true,  detail: "Approved buy, notional cut 24.9k → 19.96k (exposure cap)" },
      { step: "Fill",             proven: true,  detail: "Filled at 93.1k, 1.3 bps slippage" },
      { step: "Outcome",          proven: true,  detail: "Closed +1.48% net, +0.61% excess" },
    ],
  },

  // A/B experiments on strategy parameters.
  experiments: [
    {
      name: "Entry confidence gate 0.60 vs 0.70",
      hypothesis: "Raising the entry confidence floor improves win rate without starving coverage",
      status: "RUNNING",
      fingerprint: "e1b7d0",
      readiness: "ready",
      variants: [
        { key: "control",   params: "conf_gate=0.60", assignments: 220, exposures: 198, outcomes: 182, winRatePct: 55.5, meanNetReturnPct: 0.31, economicPnlUsd: 612.4, netTradePnlUsd: 648.9, feeUsd: 21.3, slippageUsd: 15.2, mfePct: 1.12, maePct: -0.74 },
        { key: "treatment", params: "conf_gate=0.70", assignments: 214, exposures: 171, outcomes: 160, winRatePct: 59.4, meanNetReturnPct: 0.46, economicPnlUsd: 731.8, netTradePnlUsd: 760.1, feeUsd: 17.9, slippageUsd: 10.4, mfePct: 1.28, maePct: -0.61 },
      ],
    },
    {
      name: "Max hold 240m vs 480m",
      hypothesis: "Longer max hold captures more trend continuation in risk_on regimes",
      status: "COMPLETED",
      fingerprint: "c9a204",
      readiness: "ready",
      variants: [
        { key: "control",   params: "max_hold=240", assignments: 180, exposures: 180, outcomes: 174, winRatePct: 56.9, meanNetReturnPct: 0.38, economicPnlUsd: 503.2, netTradePnlUsd: 528.6, feeUsd: 18.1, slippageUsd: 12.7, mfePct: 1.05, maePct: -0.69 },
        { key: "treatment", params: "max_hold=480", assignments: 178, exposures: 178, outcomes: 170, winRatePct: 55.3, meanNetReturnPct: 0.29, economicPnlUsd: 441.0, netTradePnlUsd: 470.5, feeUsd: 19.8, slippageUsd: 14.1, mfePct: 1.33, maePct: -0.98 },
      ],
    },
  ],

  // Strategy Lab — unifies walk-forward runs, backtests/experiments and
  // challengers. Adds profit factor, expectancy R, benchmark delta, equity curve.
  strategies: [
    { name: "15m MACD/RSI + 60m filter", lineage: "balanced-day", symbol: "BTC/USD", kind: "walk_forward", status: "completed", compoundReturnPct: 14.2, winRatePct: 58.0, profitFactor: 1.62, expectancyR: 0.34, maxDrawdownPct: -8.1, tradeCount: 146, benchmarkDeltaPct: 5.7, windows: 12, challengerStatus: "shadow", equityCurve: [100, 101.2, 100.6, 103.1, 104.8, 103.9, 106.7, 108.2, 107.1, 110.4, 112.9, 114.2],
      walkForwardWindows: [
        { index: 1, dateRange: "2026-07-01 → 2026-07-21", returnPct: 2.8,  trades: 26, wins: 15, losses: 11 },
        { index: 2, dateRange: "2026-07-22 → 2026-08-11", returnPct: 3.4,  trades: 24, wins: 15, losses: 9 },
        { index: 3, dateRange: "2026-08-12 → 2026-09-01", returnPct: -1.1, trades: 22, wins: 10, losses: 12 },
        { index: 4, dateRange: "2026-09-02 → 2026-09-22", returnPct: 4.9,  trades: 28, wins: 18, losses: 10 },
        { index: 5, dateRange: "2026-09-23 → 2026-10-07", returnPct: 3.6,  trades: 46, wins: 27, losses: 19 },
      ],
      benchmark: {
        strategy: { compoundReturnPct: 14.2, winRatePct: 58.0, maxDrawdownPct: -8.1 },
        buyHold:  { compoundReturnPct: 8.5,  winRatePct: 100.0, maxDrawdownPct: -17.4, advantagePct: 5.7 },
        sma:      { compoundReturnPct: 6.1,  winRatePct: 52.3,  maxDrawdownPct: -12.0, advantagePct: 8.1 },
      },
      diagnostics: null },
    { name: "Directional swing v2",      lineage: "macro-swing",  symbol: "ETH/USD", kind: "experiment",   status: "completed", compoundReturnPct: 9.8,  winRatePct: 54.5, profitFactor: 1.38, expectancyR: 0.22, maxDrawdownPct: -11.3, tradeCount: 88, benchmarkDeltaPct: 2.1, windows: 0, challengerStatus: "eligible", equityCurve: [100, 99.4, 101.0, 100.2, 102.6, 104.1, 103.0, 105.5, 107.2, 109.8],
      walkForwardWindows: [],
      benchmark: null,
      diagnostics: {
        entryDirections: { long: 61, short: 27 },
        exitReasons: { take_profit: 34, stop_loss: 29, signal_exit: 18, max_hold: 7 },
        setupRejections: [
          { reason: "confidence below gate", count: 42 },
          { reason: "spread too wide", count: 11 },
          { reason: "exposure cap", count: 6 },
        ],
      } },
    { name: "Trend pullback v1",         lineage: "conservative-day", symbol: "BTC/USD", kind: "backtest", status: "completed", compoundReturnPct: 6.1,  winRatePct: 61.2, profitFactor: 1.29, expectancyR: 0.18, maxDrawdownPct: -5.4, tradeCount: 203, benchmarkDeltaPct: -1.2, windows: 0, challengerStatus: null, equityCurve: [100, 100.8, 101.3, 100.9, 102.0, 103.4, 104.1, 105.0, 105.8, 106.1],
      walkForwardWindows: [],
      benchmark: null,
      diagnostics: null },
    { name: "Volatility breakout (R&D)", lineage: "balanced-day", symbol: "ETH/USD", kind: "walk_forward", status: "running",   compoundReturnPct: -2.3, winRatePct: 47.1, profitFactor: 0.91, expectancyR: -0.07, maxDrawdownPct: -14.0, tradeCount: 61, benchmarkDeltaPct: -6.8, windows: 6, challengerStatus: null, equityCurve: [100, 98.9, 99.6, 97.8, 98.4, 97.7],
      walkForwardWindows: [
        { index: 1, dateRange: "2026-09-08 → 2026-09-18", returnPct: -1.1, trades: 12, wins: 6,  losses: 6 },
        { index: 2, dateRange: "2026-09-19 → 2026-09-29", returnPct: 0.7,  trades: 14, wins: 7,  losses: 7 },
        { index: 3, dateRange: "2026-09-30 → 2026-10-07", returnPct: -1.9, trades: 35, wins: 16, losses: 19 },
      ],
      benchmark: {
        strategy: { compoundReturnPct: -2.3, winRatePct: 47.1, maxDrawdownPct: -14.0 },
        buyHold:  { compoundReturnPct: 4.5,  winRatePct: 100.0, maxDrawdownPct: -19.8, advantagePct: -6.8 },
        sma:      { compoundReturnPct: 1.2,  winRatePct: 49.0,  maxDrawdownPct: -13.1, advantagePct: -3.5 },
      },
      diagnostics: null },
  ],

  // Challenger / champion lifecycle snapshot.
  champions: {
    active: { lineage: "balanced-day", version: "v7", activatedAt: "2026-09-28T00:00:00Z", pendingActivation: false },
    shadowRuns: [
      { challenger: "15m MACD/RSI + 60m filter", championQualityPct: 54.0, challengerQualityPct: 58.0, actionableSignals: 146, decision: "deferred" },
      { challenger: "Directional swing v2",       championQualityPct: 54.0, challengerQualityPct: 51.2, actionableSignals: 88,  decision: "rejected" },
    ],
  },

  // Challenger detail — shadow runs + promotion gate per candidate.
  challengers: [
    {
      name: "15m MACD/RSI + 60m filter",
      lineage: "balanced-day",
      status: "shadow",
      sourceKind: "walk_forward",
      lifecycle: [
        { event: "spawned",     reason: "Walk-forward beat champion quality by 4.0pp", at: "2026-10-01T00:00:00Z" },
        { event: "shadow_start", reason: "Promoted to shadow execution against champion", at: "2026-10-02T00:00:00Z" },
        { event: "gate_deferred", reason: "Sample size below minimum actionable signals", at: "2026-10-07T00:00:00Z" },
      ],
      shadowRun: { championQualityPct: 54.0, challengerQualityPct: 58.0, positiveRatePct: 59.1, actionableSignals: 146, progressPct: 73 },
      promotionGate: {
        decision: "DEFERRED",
        reasonCodes: ["INSUFFICIENT_SAMPLE"],
        checks: [
          { name: "quality_delta_positive", pass: true },
          { name: "min_actionable_signals", pass: false },
          { name: "max_drawdown_within_limit", pass: true },
          { name: "benchmark_advantage_positive", pass: true },
          { name: "no_regime_overfit", pass: true },
        ],
      },
    },
    {
      name: "Directional swing v2",
      lineage: "macro-swing",
      status: "rejected",
      sourceKind: "experiment",
      lifecycle: [
        { event: "spawned",      reason: "Experiment treatment arm showed +2.1% edge", at: "2026-09-25T00:00:00Z" },
        { event: "shadow_start", reason: "Promoted to shadow execution", at: "2026-09-27T00:00:00Z" },
        { event: "gate_rejected", reason: "Challenger quality below champion in live shadow", at: "2026-10-05T00:00:00Z" },
      ],
      shadowRun: { championQualityPct: 54.0, challengerQualityPct: 51.2, positiveRatePct: 48.9, actionableSignals: 88, progressPct: 100 },
      promotionGate: {
        decision: "REJECTED",
        reasonCodes: ["QUALITY_REGRESSION", "DRAWDOWN_BREACH"],
        checks: [
          { name: "quality_delta_positive", pass: false },
          { name: "min_actionable_signals", pass: true },
          { name: "max_drawdown_within_limit", pass: false },
          { name: "benchmark_advantage_positive", pass: true },
          { name: "no_regime_overfit", pass: false },
        ],
      },
    },
  ],

  // Champion version history — activations and rollbacks.
  championHistory: [
    { version: "v5", activatedAt: "2026-09-02T00:00:00Z", event: "activation", reason: "Initial champion for balanced-day lineage" },
    { version: "v6", activatedAt: "2026-09-15T00:00:00Z", event: "rollback",   reason: "Live drawdown regression — rolled back to v5" },
    { version: "v7", activatedAt: "2026-09-28T00:00:00Z", event: "activation", reason: "Walk-forward + shadow promotion passed all gates" },
  ],

  // Capability center — feature readiness / notices surfaced to operators.
  capabilityNotices: [
    { feature: "Liquidity pool density feature", featureKey: "liquidity_pool_density", state: "needs_definition", message: "Feature referenced by candidate strategy but has no builder definition", sources: ["Smart Money Concepts — liquidity sweeps"], occurrences: 3 },
    { feature: "Funding z-score 30d",            featureKey: "funding_zscore_30d",     state: "needs_decision",   message: "Lookback window ambiguous — requires operator decision", sources: ["Funding-rate mean reversion notes"], occurrences: 1 },
    { feature: "Spot BTC ETF flows ingest",      featureKey: "etf_flows_ingest",       state: "working",          message: "Ingestion pipeline online, backfilling history", sources: ["farside"], occurrences: 2 },
    { feature: "Macro series point-in-time",     featureKey: "macro_pit",              state: "done",             message: "Point-in-time vintage alignment verified", sources: ["bls.gov", "reuters"], occurrences: 5 },
    { feature: "News regime classifier",         featureKey: "news_regime",            state: "internal_error",   message: "Classifier worker crashed — fallback to neutral regime", sources: ["news_feed"], occurrences: 4 },
  ],

  // Learning: feature findings + cost-drag attribution (both backend gaps).
  learning: {
    features: [
      { feature: "distance_to_resistance_60m", status: "signal",    effectSize: 0.41, direction: "positive", consistencyPct: 78, winnerMean: 1.9, loserMean: 0.4, samples: 146, coveragePct: 86, sameSymbolReplicated: true,  crossSymbolConfirmed: true },
      { feature: "rsi_14_15m",                 status: "signal",    effectSize: 0.28, direction: "positive", consistencyPct: 66, winnerMean: 61, loserMean: 48, samples: 146, coveragePct: 92, sameSymbolReplicated: true,  crossSymbolConfirmed: false },
      { feature: "volume_ratio_20",            status: "no_signal", effectSize: 0.06, direction: "neutral",  consistencyPct: 41, winnerMean: 1.2, loserMean: 1.1, samples: 146, coveragePct: 74, sameSymbolReplicated: false, crossSymbolConfirmed: false },
      { feature: "atr_14_60m",                 status: "signal",    effectSize: -0.33, direction: "negative", consistencyPct: 71, winnerMean: 0.6, loserMean: 1.3, samples: 146, coveragePct: 81, sameSymbolReplicated: true,  crossSymbolConfirmed: true },
    ],
    costDrag: { marketReferenceReturnPct: 1.92, slippageDragPct: -0.11, feeDragPct: -0.08, aiDragPct: -0.03, economicReturnPct: 1.70 },
    sources: [
      { title: "Smart Money Concepts — liquidity sweeps", type: "youtube", status: "completed", progress: 100 },
      { title: "Order-block entry model", type: "video", status: "validating", progress: 62 },
      { title: "Funding-rate mean reversion notes", type: "text", status: "queued", progress: 0 },
    ],
    regimePerformance: [
      { regime: "trend_up",   volatility: "normal",     winRatePct: 61.2, meanReturnPct: 0.52, mfePct: 1.44, maePct: -0.48, wins: 68, losses: 43, samples: 111 },
      { regime: "trend_up",   volatility: "expanded",   winRatePct: 57.0, meanReturnPct: 0.61, mfePct: 1.92, maePct: -0.81, wins: 41, losses: 31, samples: 72 },
      { regime: "range",      volatility: "compressed", winRatePct: 49.4, meanReturnPct: 0.08, mfePct: 0.74, maePct: -0.52, wins: 40, losses: 41, samples: 81 },
      { regime: "trend_down", volatility: "expanded",   winRatePct: 44.1, meanReturnPct: -0.19, mfePct: 0.88, maePct: -1.12, wins: 26, losses: 33, samples: 59 },
    ],
    failureModes: [
      { regime: "trend_down", volatility: "expanded",   meanReturnPct: -0.41, wins: 11, losses: 24 },
      { regime: "range",      volatility: "compressed", meanReturnPct: -0.14, wins: 15, losses: 21 },
    ],
    attribution: { rawReturnPct: 1.92, netReturnPct: 1.70, benchmarkReturnPct: 1.09, excessReturnPct: 0.61, positiveExcessRatePct: 58.3, coveragePct: 84 },
    evidence: { status: "EVIDENCE_SUPPORTED", sameSymbolReplications: 3, crossSymbolConfirmations: 2, supportedFeatureCount: 3 },
    ingestion: {
      jobs: [
        {
          title: "Smart Money Concepts — liquidity sweeps",
          type: "youtube",
          status: "validating",
          progressPct: 72,
          stages: [
            { name: "fetch_transcript", status: "done" },
            { name: "segment",          status: "done" },
            { name: "extract_claims",   status: "done" },
            { name: "map_to_features",  status: "done" },
            { name: "build_candidate",  status: "active" },
            { name: "backtest",         status: "pending" },
            { name: "promote",          status: "pending" },
          ],
          candidate: {
            strategyType: "liquidity_sweep_reversal",
            direction: "both",
            status: "blocked",
            featureBuilderStatus: "partial",
            requiredFeatures: ["swing_high_low_15m", "liquidity_pool_density", "displacement_candle", "fvg_gap_60m"],
            featureGaps: ["liquidity_pool_density", "fvg_gap_60m"],
            failedChecks: ["feature_coverage_below_threshold"],
          },
        },
        {
          title: "Funding-rate mean reversion notes",
          type: "text",
          status: "queued",
          progressPct: 0,
          stages: [
            { name: "parse_document",  status: "pending" },
            { name: "segment",         status: "pending" },
            { name: "extract_claims",  status: "pending" },
            { name: "map_to_features", status: "pending" },
            { name: "build_candidate", status: "pending" },
            { name: "backtest",        status: "pending" },
            { name: "promote",         status: "pending" },
          ],
          candidate: {
            strategyType: "funding_mean_reversion",
            direction: "short",
            status: "pending",
            featureBuilderStatus: "not_started",
            requiredFeatures: ["funding_rate_8h", "funding_zscore_30d", "open_interest_delta"],
            featureGaps: ["funding_zscore_30d"],
            failedChecks: [],
          },
        },
      ],
    },
  },

  // System health / needs.
  system: {
    riskUtilPct: 15.5,
    exposureUtilPct: 73.8,
    dailyLossUtilPct: 15.5,
    killSwitches: { paperChampionExecution: true, liveExecution: false },
    workers: [
      { name: "market_data", status: "ok" },
      { name: "quant", status: "ok" },
      { name: "intelligence", status: "ok" },
      { name: "colony", status: "ok" },
      { name: "research_runner", status: "idle" },
      { name: "market_intelligence", status: "disabled" },
    ],
    budgets: [
      { provider: "deepseek", daySpendUsd: 1.21, dayStopUsd: 6.0, status: "ok",   hourSpendUsd: 0.18, hourWarnUsd: 0.40, hourStopUsd: 0.60, dayWarnUsd: 4.8 },
      { provider: "claude",   daySpendUsd: 0.83, dayStopUsd: 5.0, status: "soft", hourSpendUsd: 0.36, hourWarnUsd: 0.35, hourStopUsd: 0.55, dayWarnUsd: 4.0 },
      { provider: "gemini",   daySpendUsd: 0.10, dayStopUsd: 2.0, status: "ok",   hourSpendUsd: 0.02, hourWarnUsd: 0.15, hourStopUsd: 0.25, dayWarnUsd: 1.6 },
    ],
    capabilities: { needsDecision: 2, needsDefinition: 1, working: 4, internalError: 1, done: 38 },
    dataFreshnessSeconds: 3,
    dailyLossHeadroomUsd: 1_690,
    exposureHeadroomUsd: 13_600,
    projectedExposurePct: 41.2,
    quotesFresh: true,
    executionPath: "realtime_ws",
    rejectReasons: [
      { code: "drawdown_cap", count: 4 },
      { code: "exposure_cap", count: 7 },
      { code: "stale_quote",  count: 1 },
    ],
    agentsRoster: [
      { agent: "balanced-day-7",     lifecycleState: "active",       drawdownPct: -3.1, riskMultiplier: 1.0,  cooldownMin: 0,  reactivationStage: null,
        lifecyclePolicyVersion: "lc-v4", riskPolicyVersion: "risk-v3", episodes: 146, reliableEpisodes: 132, expectancyR10: 0.41, expectancyR20: 0.37, expectancyR40: 0.34, peakEquityUsd: 61_420, birthCapitalUsd: 50_000, haltReason: null, deathReason: null, probationStartedAt: null, reactivatedAt: null, capabilityReadiness: "READY", capabilityReason: null,
        lifecycleHistory: [
          { from: null,     to: "ACTIVE", reason: "Birth — allocated 50k paper capital", at: "2026-08-30T00:00:00Z" },
          { from: "ACTIVE", to: "PROBATION", reason: "Drawdown breach -6.1%", at: "2026-09-14T11:20:00Z" },
          { from: "PROBATION", to: "ACTIVE", reason: "Recovered — 20 reliable episodes at expectancy 0.33R", at: "2026-09-21T08:00:00Z" },
        ] },
      { agent: "macro-swing-3",      lifecycleState: "probation",    drawdownPct: -7.8, riskMultiplier: 0.5,  cooldownMin: 45, reactivationStage: null,
        lifecyclePolicyVersion: "lc-v4", riskPolicyVersion: "risk-v3", episodes: 88, reliableEpisodes: 71, expectancyR10: 0.11, expectancyR20: 0.18, expectancyR40: 0.22, peakEquityUsd: 54_900, birthCapitalUsd: 50_000, haltReason: "Daily loss soft cap tripped", deathReason: null, probationStartedAt: "2026-10-05T14:00:00Z", reactivatedAt: null, capabilityReadiness: "READY", capabilityReason: null,
        lifecycleHistory: [
          { from: null,        to: "ACTIVE",    reason: "Birth — allocated 50k paper capital", at: "2026-09-02T00:00:00Z" },
          { from: "ACTIVE",    to: "PROBATION", reason: "Drawdown breach -7.8% + daily loss soft cap", at: "2026-10-05T14:00:00Z" },
        ] },
      { agent: "conservative-day-5", lifecycleState: "reactivating", drawdownPct: -5.2, riskMultiplier: 0.75, cooldownMin: 12, reactivationStage: "stage_2_half_size",
        lifecyclePolicyVersion: "lc-v4", riskPolicyVersion: "risk-v2", episodes: 203, reliableEpisodes: 188, expectancyR10: 0.21, expectancyR20: 0.19, expectancyR40: 0.18, peakEquityUsd: 58_300, birthCapitalUsd: 50_000, haltReason: null, deathReason: null, probationStartedAt: "2026-09-26T09:30:00Z", reactivatedAt: "2026-10-06T09:30:00Z", capabilityReadiness: "READY", capabilityReason: null,
        lifecycleHistory: [
          { from: null,          to: "ACTIVE",       reason: "Birth — allocated 50k paper capital", at: "2026-08-25T00:00:00Z" },
          { from: "ACTIVE",      to: "PROBATION",    reason: "Drawdown breach -5.9%", at: "2026-09-26T09:30:00Z" },
          { from: "PROBATION",   to: "REACTIVATING", reason: "Staged re-entry — half size", at: "2026-10-06T09:30:00Z" },
        ] },
    ],
    aiAgents: [
      { role: "quant",    provider: "deepseek", model: "quant",  status: "fresh",    costUsd: 0.012 },
      { role: "macro",    provider: "claude",   model: "macro",  status: "cached",   costUsd: 0.008 },
      { role: "critic",   provider: "claude",   model: "critic", status: "fresh",    costUsd: 0.009 },
      { role: "ensemble", provider: "gemini",   model: "flash",  status: "fresh",    costUsd: 0.002 },
      { role: "news",     provider: "gemini",   model: "flash",  status: "disabled", costUsd: 0.0 },
    ],
    dataSources: [
      { name: "market_data_ws",      status: "healthy", ageSeconds: 3 },
      { name: "news_feed",           status: "observed", ageSeconds: 54 },
      { name: "macro_series",        status: "delayed", ageSeconds: 86_400 },
      { name: "funding_rates",       status: "stale",   ageSeconds: 3_600 },
    ],
  },

  // Trading chart — OHLC candles for one symbol/interval plus decision markers,
  // the live position overlay (entry/stop/take-profit) and the last closed episode.
  chart: {
    symbol: "BTC/USD",
    interval: "15m",
    // 36 x 15m candles, gentle uptrend ~92.0k -> ~95.1k with noise.
    candles: [
      { t: "06:00", o: 92_040, h: 92_380, l: 91_860, c: 92_280 },
      { t: "06:15", o: 92_280, h: 92_520, l: 92_110, c: 92_180 },
      { t: "06:30", o: 92_180, h: 92_300, l: 91_640, c: 91_720 },
      { t: "06:45", o: 91_720, h: 91_980, l: 91_500, c: 91_910 },
      { t: "07:00", o: 91_910, h: 92_460, l: 91_880, c: 92_400 },
      { t: "07:15", o: 92_400, h: 92_900, l: 92_360, c: 92_840 },
      { t: "07:30", o: 92_840, h: 93_120, l: 92_700, c: 92_760 },
      { t: "07:45", o: 92_760, h: 92_980, l: 92_420, c: 92_520 },
      { t: "08:00", o: 92_520, h: 92_700, l: 92_100, c: 92_200 },
      { t: "08:15", o: 92_200, h: 92_640, l: 92_160, c: 92_600 },
      { t: "08:30", o: 92_600, h: 93_240, l: 92_560, c: 93_180 },
      { t: "08:45", o: 93_180, h: 93_600, l: 93_080, c: 93_520 },
      { t: "09:00", o: 93_520, h: 93_720, l: 93_180, c: 93_240 },
      { t: "09:15", o: 93_240, h: 93_480, l: 92_900, c: 93_000 },
      { t: "09:30", o: 93_000, h: 93_300, l: 92_820, c: 93_260 },
      { t: "09:45", o: 93_260, h: 93_900, l: 93_220, c: 93_840 },
      { t: "10:00", o: 93_840, h: 94_200, l: 93_760, c: 94_120 },
      { t: "10:15", o: 94_120, h: 94_340, l: 93_880, c: 93_960 },
      { t: "10:30", o: 93_960, h: 94_120, l: 93_500, c: 93_600 },
      { t: "10:45", o: 93_600, h: 93_880, l: 93_420, c: 93_820 },
      { t: "11:00", o: 93_820, h: 94_460, l: 93_780, c: 94_400 },
      { t: "11:15", o: 94_400, h: 94_720, l: 94_280, c: 94_300 },
      { t: "11:30", o: 94_300, h: 94_520, l: 93_960, c: 94_040 },
      { t: "11:45", o: 94_040, h: 94_380, l: 93_980, c: 94_340 },
      { t: "12:00", o: 94_340, h: 94_900, l: 94_300, c: 94_860 },
      { t: "12:15", o: 94_860, h: 95_120, l: 94_700, c: 94_760 },
      { t: "12:30", o: 94_760, h: 94_980, l: 94_400, c: 94_480 },
      { t: "12:45", o: 94_480, h: 94_720, l: 94_200, c: 94_660 },
      { t: "13:00", o: 94_660, h: 95_060, l: 94_600, c: 95_000 },
      { t: "13:15", o: 95_000, h: 95_280, l: 94_860, c: 94_920 },
      { t: "13:30", o: 94_920, h: 95_140, l: 94_640, c: 94_720 },
      { t: "13:45", o: 94_720, h: 94_980, l: 94_540, c: 94_900 },
      { t: "14:00", o: 94_900, h: 95_320, l: 94_860, c: 95_260 },
      { t: "14:15", o: 95_260, h: 95_400, l: 95_000, c: 95_080 },
      { t: "14:30", o: 95_080, h: 95_240, l: 94_780, c: 94_980 },
      { t: "14:45", o: 94_980, h: 95_180, l: 94_820, c: 95_060 },
    ],
    // Decision markers aligned to candle times.
    // status reflects the Risk Guard / execution outcome:
    //   filled  = executed as requested
    //   reduced = executed but Risk Guard cut the size
    //   blocked = Risk Guard rejected the entry (no fill)
    //   halted  = execution halted for the agent (no fill)
    // For sell/close rows, entryPrice is the price the position was bought at,
    // and pnlUsd/pnlPct is the realized result of that round-trip.
    markers: [
      { t: "07:15", action: "buy",   price: 92_840, agent: "balanced-day-7",     status: "filled",  statusReason: null,                                   entryPrice: null,    pnlUsd: null, pnlPct: null },
      { t: "08:30", action: "buy",   price: 93_180, agent: "macro-swing-3",      status: "blocked", statusReason: "Risk Guard — drawdown cap reached",     entryPrice: null,    pnlUsd: null, pnlPct: null },
      { t: "09:00", action: "sell",  price: 93_240, agent: "conservative-day-5", status: "filled",  statusReason: null,                                   entryPrice: 92_040,  pnlUsd: 168,  pnlPct: 1.30 },
      { t: "10:00", action: "buy",   price: 94_120, agent: "balanced-day-7",     status: "reduced", statusReason: "Risk Guard — size halved (exposure)",   entryPrice: null,    pnlUsd: null, pnlPct: null },
      { t: "12:30", action: "close", price: 94_480, agent: "balanced-day-7",     status: "filled",  statusReason: null,                                   entryPrice: 94_120,  pnlUsd: 61,   pnlPct: 0.38 },
      { t: "13:30", action: "sell",  price: 94_720, agent: "macro-swing-3",      status: "halted",  statusReason: "Execution halted — agent flagged",      entryPrice: null,    pnlUsd: null, pnlPct: null },
      { t: "14:00", action: "buy",   price: 95_260, agent: "macro-swing-3",      status: "filled",  statusReason: null,                                   entryPrice: null,    pnlUsd: null, pnlPct: null },
    ],
    activePosition: { side: "long", entry: 94_210, stop: 92_600, takeProfit: 97_900, mark: 95_060 },
    lastEpisode: {
      entryAt: "10:00", exitAt: "12:30", entryPrice: 94_120, exitPrice: 94_480,
      outcome: "win", returnPct: 0.38, exitReason: "signal_exit", holdMinutes: 150,
    },
  },
} as const;

export type DemoData = typeof demoData;
