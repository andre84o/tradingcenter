export type RuntimeStatus = {
  execution_mode: "backtest" | "paper" | "live";
  exchange_provider: string;
  live_trading_enabled: boolean;
  live_execution_implemented: boolean;
  day_max_hold_minutes: number;
  swing_max_hold_minutes: number;
};
