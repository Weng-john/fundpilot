# Roadmap

Each phase maps to a GitHub milestone. A phase is complete only when its code is tested,
documented, and CI is green.

| Phase | Milestone | Status |
|---|---|---|
| 1 | Foundation: tooling, CI, settings, Bitfinex public adapter, schema, collection pipeline | **Implemented** (A1–A11 and A16 verified; A12–A15 have no verified source yet) |
| 2 | Quantitative baselines: strategy interface, 5 baselines, event-driven backtester, metrics | **Implemented** (30-day Bitfinex baselines run on real history) |
| 3 | Paper trading: virtual execution, portfolio tracking, risk manager, alerts | **Implemented** (not yet run against live data: Bitfinex unreachable from dev env) |
| 4 | Machine learning: features, rate forecasting, fill probability, calibration | **Implemented** (evaluated only on synthetic demo data so far) |
| 5 | Reinforcement learning: Gymnasium env, PPO vs baselines | **Implemented** (evaluated only on synthetic demo data so far) |
| 6 | AI agent: summaries, explanations, reports (no execution access) | **Implemented** (LLM path tested with a mocked OpenAI-compatible endpoint only) |
| 7 | Live funding: authenticated adapter, execution gateway, approvals, security review | Not started — requires explicit human approval |

## Phase 1 follow-ups

* Verify the remaining assumptions A12–A15 in `docs/bitfinex-integration.md` (needs access to `support.bitfinex.com`).
* ~~WebSocket subscriptions with reconnection~~ — done (`fundpilot stream`).
* ~~BTC/ETH volatility indicators~~ — done (trading candles → `btc_rv_24h`, `eth_rv_24h`).
* ~~Dashboard API and UI~~ — done (`fundpilot serve`, `apps/web`).
* Optional `optimization/` module (SciPy / OR-Tools allocation) — not started.

## Venues available from Taiwan (focus since 2026-11-04)

Bitfinex does not currently accept Taiwan users, so its work is kept but paused.

| Item | Status |
|---|---|
| OKX Flexible and Aave (Polygon, Arbitrum) collection on GitHub Actions | Running |
| Yield comparison: CLI and dashboard | Done |
| Aave backtest on recorded snapshots | Done; seven weeks of data |
| OKX + Aave allocation: simulation and dry-run plan | Done; does not beat fixed splits yet |
| Conversion break-even, USDT vs USDC | Done; needs the user's real conversion cost |
| Comparison with insured deposits, alerts as GitHub issues | Done; deposit rates are updated by hand |
| Improve the allocator | Waiting for data outside 2026-11-04 → 12-22 (new snapshots or an archive RPC token) |
| Execution on any venue | Not started — requires explicit human approval |
