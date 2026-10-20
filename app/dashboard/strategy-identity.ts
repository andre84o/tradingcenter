// Human strategy names are presentation only, as for agents
// (agent-identity.ts). `lineage` stays the technical identity and the
// experiment `name` stays available as a tooltip.
export type StrategyIdentity = {
  name: string;
  lineage: string;
  symbol: string;
  strategy_full_name?: string | null;
  strategy_number?: number | null;
  experiment_number?: number | null;
};

/** Strategy number shown beside the name: "#12" (migration 091). */
export function strategyNumberLabel(strategy: StrategyIdentity): string | null {
  return strategy.strategy_number ? `#${strategy.strategy_number}` : null;
}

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
