# Handoff — current status and next steps

Last updated: 2026-12-25 (UTC). Newest notes are at the end. Keep this file current: any agent picking up the work starts here.

## Where things stand

- `main` contains Phases 1–6 plus the dashboard. These were merged in PR Weng-john/fundpilot#3.
- Branch `claude/friendly-cerf-nsdxqv` holds follow-up work on top of `main`. No PR is open for it yet. Its commits:
  1. `ea94b30` fix(exchanges): per-endpoint rate limits from the docs, plus detection of the `{"error":"ERR_RATE_LIMIT"}` body.
  2. Same commit, WebSocket: re-subscribe after maintenance code 20061, handle the platform status flag, wait at least 3 s before reconnecting.
  3. `3a3d609` fix: only funding *taken* (trade amount < 0) fills resting offers, except in the optimistic scenario.
  4. Same commit: the order-book-aware strategy only compares bids/asks with matching periods.
  5. `fca8418` feat: `reconstruct-tickers`, book-less backtests (`require_book = false`), backfill page size 10000, `experiments/real_baselines_30d.toml`, and the verification table in `docs/bitfinex-integration.md`.
- Local checks on that branch pass: ruff, format, mypy strict, 231 tests (+6 PostgreSQL tests, skipped without a DB URL). CI has not run on it yet.

## Verified facts (2026-11-03)

Sources: docs.bitfinex.com fetched as `.md` with `curl`, plus live API calls. Full table: `docs/bitfinex-integration.md`.

- **A1–A8, A10, A11, A16 and the WebSocket items are verified.** A1: `fUST` is Tether USDt. A2/A3: rates are daily fractions, and funding stats FRR × 365 = daily rate.
- **A12–A15 have no verified source yet:** 2–120 days, minimum offer 150, 15 % fee, per-second interest. `support.bitfinex.com` is not on the network allow-list.

## Environment notes (cloud session)

- Allowed hosts: `api-pub.bitfinex.com` and `docs.bitfinex.com`.
  - Use `curl` for both. The WebFetch tool cannot resolve docs.bitfinex.com.
  - Append `.md` to doc URLs to get Markdown.
- PostgreSQL 16 runs locally. If it is down: `service postgresql start`.
  - Dev DB: `postgresql+psycopg://fundpilot:fundpilot@localhost:5432/fundpilot_dev`, migrated to head.
  - Test DB: `.../fundpilot_test`.
  - **The local DB lives only in this container.** It is lost when the container is reclaimed; re-run the backfill to rebuild it.
- Run integration tests with:
  `FUNDPILOT_TEST_DATABASE_URL=postgresql+psycopg://fundpilot:fundpilot@localhost:5432/fundpilot_test uv run pytest`
- `uv sync --all-extras` installs ML/RL/API extras. The rl extra pulls PyTorch, several GB.
- Never use `pkill -f <pattern>` / `pgrep -f`. It matches the shell running it and kills the command. Use `ps -eo pid,args | grep "[p]attern"` instead.

## Real data collected so far (in `fundpilot_dev` only, not committed)

- `collect --once` succeeded for every job: ticker, P0/R0 book, stats, trades, BTC/ETH candles.
- Backfill from 2026-10-04 onward:
  - funding stats: 719 rows (hourly)
  - fUST 1h candles `a30:p2:p30`: 729 rows
  - tBTCUSD / tETHUSD 1h candles: 726 rows each
- `fUST` trades: **496,471 rows, 2026-10-04 00:01 → 2026-11-03 08:24 (complete, no warnings)**.
  - Roughly 16k trades/day; 93 % are funding taken.
  - About 90 % are 2-day loans, at roughly 6 % APR.
  - The FRR at the time was ~9.2 % APR, above most traded rates.
- Reconstructed FRR tickers: 729 rows (`origin=reconstructed`). **Next-step 2 is done.**
- **Step 3 is done.** The first real-data backtest ran on 2026-11-03 in about 1 minute.
  - Window: 2026-10-05 → 11-03, 483k trades, 698 reconstructed FRR tickers, no order books.
  - Output goes to `experiments/outputs/real_baselines_30d/`, which is git-ignored. Re-run step 3 to regenerate it.
  - Results are SIMULATED and RECONSTRUCTED. Net annualised yield, % (conservative / neutral / optimistic):

    | strategy | cons. | neutral | optim. |
    |---|---|---|---|
    | frr_2d (baseline) | 2.32 | 2.58 | 2.72 |
    | fixed 0.00015/d 2d | 4.27 | 4.42 | 4.29 |
    | fixed 0.00020/d 2d | 4.61 | 4.92 | 4.93 |
    | fixed 0.00025/d 120d | 4.44 | 5.95 | 6.02 |
    | adaptive ladder | 5.29 | 5.91 | 6.02 |

  - **Caveat — the FRR baseline is probably underestimated.** The simulator fills FRR offers only when trades print at or above the FRR. The FRR (~9 % APR) sat above most trade rates (~6 % APR), so FRR utilisation came out at only ~27–31 %. Real Bitfinex FRR offers are matched by FRR-based loans, which the model does not represent. So "excess vs FRR" is not trustworthy yet. Comparisons among the fixed-rate and ladder strategies are more meaningful.
  - **Other caveats:**
    - only one month of data, with no out-of-sample split;
    - no queue information;
    - early-repayment hazards are assumptions;
    - the ladder's fill ratio is low in the conservative scenario (37 %) because it reprices often.
  - Suggested follow-ups:
    - model FRR-offer matching better, or use a fixed-rate baseline that sits at the median traded rate;
    - extend the backfill to 6–12 months and evaluate walk-forward;
    - add an `optimization/` sweep over fixed rate × period.

## Next steps (in order)

1. **Rebuild data if the container was reset.**
   ```bash
   export FUNDPILOT_DATABASE_URL=postgresql+psycopg://fundpilot:fundpilot@localhost:5432/fundpilot_dev
   uv run fundpilot db upgrade
   for a in "stats --symbol fUST" "candles --symbol fUST --timeframe 1h" "volatility --symbol tBTCUSD" "volatility --symbol tETHUSD" "trades --symbol fUST"; do uv run fundpilot backfill $a --start 2026-10-04T00:00:00+00:00; done
   ```
2. **Reconstruct FRR tickers.**
   `uv run fundpilot reconstruct-tickers --symbol fUST --start 2026-10-04T00:00:00+00:00`
3. **Run the first real-data backtest.**
   `uv run fundpilot backtest experiments/real_baselines_30d.toml --output experiments/outputs/real_baselines_30d`
   - Check memory and runtime: 30 days × 5-minute steps, `trade_lookback_seconds = 3600`.
   - Results are SIMULATED. Label them RECONSTRUCTED: no historical order book, so no queue information.
   - Report per scenario. Conclusions must hold under the conservative scenario.
4. **Open a PR** for this branch into `main`; the user approves merges. Then run ML (`experiments/ml_*.toml`) and RL (`experiments/rl_comparison.toml`) on the real window with `allow_synthetic = false`. Those configs need `allow_reconstructed`/`require_book` support (only backtest has it today; ml/rl pipelines use `FeedConfig` defaults). Adding it is a small change in `ml/pipeline.py` and `cli.cmd_rl`.
5. **Long-running collection** (needs a persistent host, not this container): `fundpilot collect` + `fundpilot stream` (or `docker compose up`). This accumulates real order books and tickers for book-aware backtests and paper trading.
6. **Optional:** allow `support.bitfinex.com` to verify A12–A15; optional `optimization/` module (SciPy).

## Decisions and constraints from the user

- Phase 7 (live trading) is **not** to be started. The user has no Bitfinex API key yet, and live execution requires explicit approval.
- Merges into `main` need the user's OK. PR #3 was approved and merged.
- Reply to the user in Traditional Chinese.
- Separate verified facts from inference; cite sources for time-sensitive claims.
- Never present simulated results as real returns.

## Aave V3 USDT/USDC strategy (started 2026-11-04, in progress)

User request: develop an Aave DeFi strategy for **USDT and USDC**. Constraints are the same as for Bitfinex: no private keys, no live transactions, dry-run / simulation only.

**Verified sources:**
- Aave V3 contracts from `aave-dao/aave-v3-origin` (main), fetched via raw.githubusercontent.com:
  - Interest model `DefaultReserveInterestRateStrategyV2.calculateInterestRates`: borrow rate is base + slope1·U/Uopt below the optimal point, plus slope2 above it. Supply rate = borrow rate × supply usage × (1 − reserve factor).
  - Supply interest accrues linearly per index update (`MathUtils.calculateLinearInterest`); `SECONDS_PER_YEAR` = 365 days.
  - `AaveProtocolDataProvider.getReserveData` returns 12 fields: totalAToken idx 2, totalVariableDebt idx 4, liquidityRate idx 5, variableBorrowRate idx 6, indexes idx 9–10, lastUpdate idx 11.
  - `ReserveConfiguration` bit positions: reserve factor at 64, supply cap at 116, decimals at 48, active 56, frozen 57, paused 60.
- Addresses from `bgd-labs/aave-address-book` (main): Ethereum, Arbitrum, Base, Optimism, Polygon and Avalanche. Base has USDC only.

**Blocked network:** no Aave/DefiLlama/RPC host is reachable from this session. Needed hosts: any Ethereum/L2 JSON-RPC endpoint (e.g. ethereum-rpc.publicnode.com) and optionally yields.llama.fi for history. The user must allow them.

**Plan / module layout:** `src/fundpilot/defi/aave/`
- markets registry, ray/rate math, keccak + ABI helpers
- JSON-RPC reader of the reserve state
- table `defi_reserve_snapshots` (migration 0005)
- cost- and impact-aware allocator: water-filling across markets with the post-deposit rate from the model, a gas/bridge cost hurdle, and utilisation/supply-cap/depeg guards
- backtester with a withdrawal-liquidity constraint, compared against static and naive APY-chasing baselines
- CLI `fundpilot aave ...` and `docs/aave.md`

Check `git log` for which parts landed.

**Status 2026-11-04: implemented and tested.** Full suite: 257 tests pass, including PostgreSQL. Docs: `docs/aave.md`.
- Commands: `fundpilot aave markets | snapshot | plan | backtest`.
- Configs: `experiments/aave_usdt.toml` and `experiments/aave_usdc.toml`.
- Migration `0005`: `defi_reserve_snapshots`.

**Not done yet:**
1. Live reads. The user must allow at least one JSON-RPC host per chain. Then set `FUNDPILOT_AAVE_RPC_URLS` and run `fundpilot aave snapshot` hourly (cron or a loop) to build history.
2. Historical backfill. The DefiLlama yields API (`yields.llama.fi/chart/<pool>`) could seed history if allowed; its response shape is unverified, so verify it before writing a parser.
3. Real-data backtest of the allocator against the baselines, once snapshots exist.
4. USDT↔USDC rotation (swap cost + depeg guard), which is not implemented.
5. Optional: wire Aave snapshots into the dashboard and agent analytics.

**Synthetic-demo observation** (not evidence): the naive APY chaser loses heavily to gas/bridge costs on small capital. The 92 % utilisation guard costs yield on synthetic data, because withdrawal lock-ups rarely bind there. Do not tune on synthetic data.

**Update 2026-11-04 (user preference): low-gas chains only.**
- Ethereum mainnet is excluded by default: `LOW_GAS_CHAINS` = polygon, arbitrum, base, optimism, avalanche.
- Fixed in the same change:
  - same-chain wallet deposits were wrongly charged a bridge fee;
  - deploying idle capital no longer decays with the spread half-life;
  - the backtester now raises if a policy targets a market without data. Before, it silently earned 0 %.
- Synthetic demo (low-gas chains): static 4.9 %, chaser 9.5 % (66 moves), allocator 7.6 % (22 moves). This depends on the assumed bridge cost of 5; not evidence.
- RPC hosts still needed for the chosen chains, e.g. publicnode endpoints for Polygon/Arbitrum/Base/Optimism/Avalanche (names unverified).

**2026-11-04: first live Aave read succeeded.**
- The user allowed `polygon-bor-rpc.publicnode.com` and `arbitrum-one-rpc.publicnode.com`.
- Command: `FUNDPILOT_AAVE_RPC_URLS='{"polygon": "...", "arbitrum": "..."}' fundpilot aave snapshot`
- Supply APR at 18:03 UTC:

  | reserve | supply APR | utilisation |
  |---|---|---|
  | Polygon USDT | 3.56 % | 68.9 % |
  | Polygon USDC | 3.75 % | 68.5 % |
  | Arbitrum USDT | 3.43 % | 87.3 % |
  | Arbitrum USDC | 3.03 % | 84.9 % |

- **Model validation:** recomputing the rates from on-chain debt, liquidity and parameters reproduces the borrow APR exactly and the supply APR to within 0.002 pp. The transcribed rate model is correct.
- Rate parameters:
  - all four reserves: Uopt 90 %, base 0, slope2 10 %
  - slope1: Polygon 9 %, Arbitrum USDT 4.5 %, Arbitrum USDC 4.2 %
  - reserve factor: Polygon USDT 25 %, Polygon USDC 20 %, Arbitrum 10 %
- Compared with Bitfinex fUST trades at the same time (~5.9 % APR gross, ~5.0 % after the 15 % fee), Aave is lower. This supports the user's impression; it is one snapshot, not a time series.
- **Next focus (user, 2026-11-04):** research OKX Simple Earn, flexible and fixed. Keep the existing Bitfinex/Aave work unchanged.

## OKX Simple Earn research (2026-11-04)

- The findings are in `docs/research/okx-simple-earn.md`. No code yet.
- `www.okx.com` is not reachable; the user must allow it before an adapter can be built and verified.
- Comparison for 2026-11-01 → 11-04 (USDT):
  - Bitfinex 2-day trades: ~6.5 % gross, ~5.5 % net.
  - OKX Flexible: ~4.0 % gross median, ~3.4 % net; third-party data, unverified.
  - Aave L2s: 3.0–3.75 % net.
- Next steps once allowed: the implementation plan in section 5 of that doc.
- Housekeeping: removed the tracked build artefact `apps/web/tsconfig.tsbuildinfo` (now git-ignored). Nothing else was deleted.

**OKX update (2026-11-04, after `www.okx.com` was allowed):**
- Verified against the docs: `rate` is the borrowing rate and `lendingRate` is the lenders' rate. Simple Earn Fixed has had no API since 2025-03-03.
- Implemented `fundpilot okx summary|backfill`, `fundpilot compare-yields` and table `cex_earn_rates` (migration 0006).
- Backfilled 90 days for USDT and USDC (2,160 h each, no gaps).
- 30-day net yields:
  - Bitfinex 2-day taken trades: 5.66 % mean
  - OKX Flexible: 3.19 % (USDT), 3.62 % (USDC)
  - Aave L2: 3.0–3.75 %
- Details: `docs/research/okx-simple-earn.md`.
- Possible next steps:
  1. a venue allocator across Bitfinex, OKX Flexible and Aave, weighing lock-up/liquidity and transfer costs;
  2. hourly OKX collection in `fundpilot collect`;
  3. dashboard view.

## Focus change (user, 2026-11-04)

- **Bitfinex currently does not accept Taiwan users.** Keep all Bitfinex code and data as is, but treat it as *reference only*; it is shown as "reference" with `available = False`. Focus on OKX Simple Earn Flexible and Aave V3 Polygon/Arbitrum.
- **Automatic collection costs no Claude tokens.** `.github/workflows/collect-yields.yml` runs hourly on GitHub and appends CSV files to the `collected-data` branch.
  - It only runs from `main`, so it is active after PR #9 is merged; it can also be run manually.
  - Load the data with `fundpilot import-yields --csv-dir <dir>`.
- **Dashboard:** new **Yields** tab (`/api/yields`), checked in a headless browser against real data.
- Docs: `docs/yields.md`.
- **Open checks:** after the first scheduled run, confirm that OKX does not block GitHub runner IPs and that the publicnode RPCs work from GitHub.

**2026-11-04: PR #9 merged; automatic collection is live.**
- The first manual run of *Collect yields* succeeded (Actions run 41888169541). OKX is reachable from GitHub runners, and the publicnode RPCs work.
- Data lives on the `collected-data` branch (`yields/*.csv`). It is scheduled hourly at :23 UTC.
- To use the data: `git fetch origin collected-data && git worktree add ../fundpilot-data origin/collected-data && uv run fundpilot import-yields --csv-dir ../fundpilot-data/yields`.

**2026-12-22: collection status after seven weeks.**
- 137 runs, 136 succeeded. Run #68 (2026-11-24) failed at `git push` with a GitHub server error (`fatal error in commit_refs_rules`); the push now retries up to five times.
- GitHub starts the hourly schedule only about every 7.5 h (longest gap about 25 h). OKX data still has no hourly gaps, because each run fetches the last 48 h. Aave has one snapshot per run, so it is sparse (136 per reserve).
- The repository is public, and GitHub disables scheduled workflows in public repositories after 60 days without repository activity. Whether the collector's own pushes count as activity is not confirmed; check that the workflow is still `active`.

**2026-12-22: Aave backtest on real snapshots.**
- Added `step = "snapshots"` and `rebalance_hours` for irregular data; `chains` in the experiment TOMLs is now applied. New: `experiments/aave_{usdt,usdc}_real.toml`.
- Result (SIMULATED, seven weeks): the allocator did not beat holding Arbitrum; Arbitrum USDC was briefly almost impossible to withdraw. Table and limits: `docs/aave.md`.
- User decisions (2026-12-22): do the backtest, then a cross-venue allocator (OKX Flexible / Aave). **Ask the user for capital, transfer costs and risk limits before building it**; the user wants questions first, not independent decisions.

**2026-12-22 (later): cross-venue allocator, simulation and dry-run only.**
- User decisions: capital TWD 100,000 (split between USDT and USDC not given), at most 50 % per Aave pool, transfers via OKX, repository to become private (the user changes the setting).
- `fundpilot allocate backtest|plan`, `yields/allocator.py`, `experiments/allocate_twd100k.toml`; results in `docs/yields.md`.
- PRs #20–#26 are merged; the obsolete Dependabot PRs are closed. Everything up to the allocator is in `main`.
- Waiting for the user: OKX withdrawal fees (USDT/USDC on Polygon and Arbitrum), their real TWD/USDT spread, and making the repository private (they will do it later).
- Open question: the allocator assumes rate spreads vanish completely and therefore under-reacts. Changing that needs data outside 2026-11-04 → 12-22 to validate.

**2026-12-25: break-even of the conversion cost; Aave history.**
- `fundpilot allocate break-even` (module `yields/breakeven.py`), using three years of OKX rates. Results: `docs/yields.md`. Once the user gives their real spread and fees, run it with those numbers.
- Aave history could be read retroactively instead of waiting: the publicnode RPCs answer historical `eth_call`s only with a personal token ("Archive requests require a personal token", allnodes.com/publicnode). Its price and limits are not known. The user has to decide and register; no code for it yet.
- **USDT vs USDC on OKX:** no lasting rate difference in three years, and switching does not pay (`docs/yields.md`). `ROADMAP.md` now reflects the current status.

**2026-12-25 (later): deposit benchmark and yield alerts.**
- User request: compare with bank deposits first, then alert. `yields/benchmark.py`, `yields/benchmarks.toml`, `fundpilot check-yields`, a card on the Yields tab, and an `alert` job in `collect-yields.yml` with `.github/scripts/yield-alert.sh`. Details: `docs/yields.md`.
- Result: stablecoin lending is currently below insured deposits.
- **Maintenance:** the Bank of Taiwan USD promotion ends on 2026-12-31. Look up the new one and update `benchmarks.toml`; otherwise the bar drops to 3.40 %.
- `rate.bot.com.tw` is not on the network allow-list; the rates came from search results restricted to the bank's own site. The posted one-year USD rate (2.3 %) was read from a table without column headings, so check it.
- Issue creation and notification were checked with a real `test_alert` run after the merge.

**2026-12-25 (later): alerts live, platform research.**
- PR #28 merged. The `test_alert` run succeeded and the user confirmed that the GitHub notification arrived (issue #29).
- Research on platforms usable from Taiwan and the Virtual Asset Services Act (expected 2027 Q1): `docs/research/taiwan-platforms.md`. OKX is not registered in Taiwan, so its future availability is unknown; do not build execution on it before the rules are in force.
