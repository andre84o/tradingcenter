# TradingCenter architecture

## Design principle

AI decides what it wants to do. Deterministic code decides what is mathematically true and what is permitted.

## Data flow

```text
Official sources / trusted news
              |
              v
      Shared intelligence
 Gemini / Kimi / source checks
              |
Exchange -> Market data -> Python Quant Engine
              |                 |
              +--------+--------+
                       v
                 Market State
                       |
          +------------+------------+
          |            |            |
      OpenAI       Claude         Kimi
      lineage      lineage        lineage
          |            |            |
          +------------+------------+
                       |
                 Trade intent
                       |
                  Risk Guard
                       |
                Execution layer
                       |
                    Exchange
                       |
                Agent ledger
```

## Accounting

An agent's lifecycle is based on net equity, not gross trading performance.

```text
net_equity =
  gross_equity
  - AI costs
  - exchange fees
  - funding fees
  - slippage costs
  - direct data costs
```

Death occurs at 50% of birth capital. Reproduction occurs at 300% of birth capital.

## Security

- AI providers never receive exchange secrets.
- Frontend never receives exchange secrets.
- Exchange credentials live only in the VPS backend environment.
- Withdrawal permissions must be disabled.
- Live execution stays disabled until paper trading and validation pass.
