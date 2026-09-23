# Training and execution modes

## BACKTEST

Backtest replays historical market data. It is used to reject weak strategies quickly and to measure behavior across different market regimes.

Backtest results are not proof of future profitability.

## PAPER

Paper mode is the default operational mode.

Agents receive real market data, real news, real macro information and real AI responses. Orders are simulated using the current market price plus configurable fees and slippage.

AI API usage remains a real cost and must be charged to the agent's lifecycle accounting.

## LIVE

Live mode will eventually use the same decision pipeline as paper mode, but send approved orders to an exchange adapter.

Live mode:

- cannot be enabled from the Next.js dashboard;
- requires backend environment configuration;
- requires a non-paper exchange provider;
- requires the explicit confirmation string `ENABLE_REAL_MONEY`;
- is not implemented in the current phase.

## Position duration

The system is designed for day and short swing trading.

Default limits:

- day: 1,080 minutes / 18 hours;
- swing: 4,320 minutes / 72 hours.

A time-exit check is independent of the AI's opinion. Once the maximum holding time is reached, the position becomes eligible for forced closure by the risk/execution layer.

## Initial paper limitations

The first paper broker models long spot positions only:

- BUY opens or increases a long position;
- SELL reduces an existing long position;
- CLOSE closes the full long position;
- HOLD performs no trade.

Short-selling and leveraged products must be implemented as explicit exchange capabilities later rather than being faked into the spot model.
