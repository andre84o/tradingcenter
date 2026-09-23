# TradingCenter

TradingCenter is an autonomous crypto-trading research platform with two separate layers:

- **Next.js / Vercel**: dashboard, observability, agent genealogy, PnL and AI-cost reporting.
- **Python / VPS**: market ingestion, AI analysis, risk controls, colony lifecycle and exchange execution.

## Colony rules

Each agent starts with a defined birth capital.

- **Death:** net equity <= 50% of birth capital.
- **Reproduction:** net equity >= 300% of birth capital.
- **Net equity** includes AI/API costs, exchange fees, funding, slippage and direct data costs.
- Exchange withdrawals are never permitted for agent credentials.

Example with 100 USD birth capital:

```text
Gross equity      300 USD
AI costs           -5 USD
Trading fees       -2 USD
Net equity        293 USD
Result            NO CLONE

Clone threshold   300 USD NET
Death threshold    50 USD NET
```

## AI roles

- **Gemini**: news discovery, source verification and event classification.
- **DeepSeek**: quantitative reasoning over deterministic market metrics.
- **Kimi**: macroeconomic and long-context analysis.
- **Anthropic Claude**: independent critic, risk review and post-trade review.
- **OpenAI**: chief-trader orchestration / final decision lineage.
- **Python**: exact PnL, indicators, risk, position sizing and accounting.

## Structure

```text
app/                       Next.js control panel
backend/app/               FastAPI trading backend
backend/app/services/      Colony/accounting logic
backend/tests/             Python tests
supabase/migrations/       Database schema
docs/                      Architecture
```

## Web

```bash
npm install
npm run dev
```

## Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8100
pytest
```

## Current phase

Live exchange execution is intentionally disabled. The first phase is the deterministic foundation: agent lifecycle, net-equity accounting, AI-cost accounting and architecture.
