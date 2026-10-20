// Human strategy names are presentation only, as for agents
// (agent-identity.ts). `lineage` stays the technical identity and the
// experiment `name` stays available as a tooltip.
export type StrategyIdentity = {
  name: string;
  lineage: string;
  symbol: string;
  strategy_full_name?: string | null;
};

/** Headline: the strategy's human name, falling back to the experiment name. */
export function strategyDisplayName(strategy: StrategyIdentity): string {
  return strategy.strategy_full_name?.trim() || strategy.name;
}

/** Sub-line prefix: "trend-following-1d · ETH/USD" when named, else the symbol. */
export function strategyLineageLabel(strategy: StrategyIdentity): string {
  return strategy.strategy_full_name?.trim()
    ? `${strategy.lineage} · ${strategy.symbol}`
    : strategy.symbol;
}
