# OKX EEA X-Perps: FUTURES LONG/SHORT

Status: **Phase B in progress (not deployed).** Nothing in this document
enables futures trading. PAPER futures execution does not exist yet, LIVE
stays locked, and no agent has futures permission.

This document is the contract for extending TradingCenter from long-only spot
to `SPOT | FUTURES` with `LONG | SHORT` positions on OKX EEA X-Perps. It is an
extension of the existing colony, Risk Guard, research and learning stack,
not a separate trading system.

## Phases

| Phase | Scope | Status |
| --- | --- | --- |
| A | Architecture review and plan | Done (approved 2026-10-22) |
| B | Domain model, migration, agent trading permissions, OKX futures read-only adapter, VPS verification script | In progress |
| C | Futures PAPER execution, margin/PnL, futures Risk Guard, portfolio risk | Not started |
| D | Research/backtest/walk-forward and learning for LONG/SHORT | Not started |
| E | UI, regression tests, deployment plan | Not started |

Decisions approved with phase A (2026-10-22):

1. The X-Perps contract terms are verified read-only from the VPS before the
   PAPER contract model is built (see "VPS verification").
2. Funding: an instrument verified to have no funding runs without a funding
   cost. When the funding model or another mandatory cost is unknown, PAPER
   futures execution is blocked. No invented cost is ever treated as fact.
3. Capital: futures margin is reserved from the agent's existing PAPER cash
   (`paper_accounts`), with no double counting between spot and futures.
4. Four separate PRs (B, C, D, E). Nothing is merged without the owner's
   approval.
5. Futures strategies may reach PAPER Shadow but never become Champion
   automatically; a future activation is a separate decision.

## VPS verification

`backend/scripts/verify_okx_xperp_contracts.py` is a standalone, standard
library-only script. It sends GET requests only, to a fixed allow-list of
public endpoints and (with credentials) of read-only account endpoints:

- public: server time, FUTURES instruments, ticker, mark price, index ticker,
  funding rate, price limit, open interest, 5-level order book, position tiers
  (isolated and cross);
- account (signed): account config (`acctLv`, `posMode`, `perm` and a few
  other mode fields only; no uid, label or IP), account instruments, trade
  fee, leverage info, and the **count** of open FUTURES positions.

It never places orders, changes leverage or prints credential values: it
prints the credential variable *names* it used, and every string in the
output is scrubbed for the credential values. It sends the explicit
`User-Agent: TradingCenter-ConnectivityCheck/1.0` (OKX EEA answered 403 to
the default `Python-urllib` agent).

The deploy checkout `/opt/tradingcenter/app` stays on `main`. The script is
read from the branch with `git show` into a private temporary directory; the
working tree is not touched:

```bash
cd /opt/tradingcenter/app
git fetch origin claude/adoring-pascal-q3ukwk
install -d -m 700 /tmp/okx-xperp-verify
git show FETCH_HEAD:backend/scripts/verify_okx_xperp_contracts.py \
  > /tmp/okx-xperp-verify/verify.py
git status --short   # must print nothing
sudo python3 -I /tmp/okx-xperp-verify/verify.py \
  --env-file /etc/tradingcenter/okx-readonly.env \
  --output /tmp/okx-xperp-verify/report.json
```

The report answers the facts the PAPER contract model depends on: `ctType`
(linear or inverse), `ctVal`/`ctValCcy`/`ctMult`, `settleCcy`, `tickSz`,
`lotSz`, `minSz`, maximum leverage, expiry, maintenance-margin tiers, whether
a funding rate is published, the account's trade fee for the instrument
family, and `acctLv`/`posMode`. A missing funding-rate response is reported
as `no_funding_data`, which is **not** proof that the contract has no
funding; that must be confirmed against OKX's contract terms.
