# Cross-venue yield comparison and automatic collection

Focus venues (2026-11-04):
- **OKX Simple Earn Flexible** (USDT, USDC).
- **Aave V3 on Polygon and Arbitrum**.
- **Bitfinex** is kept as a *reference only*, because it currently does not accept new Taiwan users. Its code and data are unchanged and can be re-enabled later.

## Automatic collection (no Claude tokens)

`.github/workflows/collect-yields.yml` runs **hourly on GitHub's servers** and appends public data to CSV files on the **`collected-data`** branch. It uses no exchange credentials and no Claude session. Each run:

- fetches OKX Flexible `lending-rate-history` for the last 48 h (overlaps are deduplicated);
- reads one Aave V3 snapshot per reserve on Polygon and Arbitrum via public publicnode RPCs.

Notes:
- Scheduled workflows run only from the **default branch**, so collection starts after this branch is merged into `main`. It can also be started manually: Actions → *Collect yields* → *Run workflow*.
- GitHub Actions minutes: about 1 minute per run. At the observed ~90 runs/month that is ~90 minutes (720 if GitHub started every hourly run). That fits the free tier of private repositories (2,000 min/month, per GitHub's published plan, which may change).
- If OKX blocks GitHub's runner IPs, the job fails visibly in the Actions tab. In that case run the collector on your own machine instead (below).

Load the collected data into a database for the dashboard:

```bash
git fetch origin collected-data
git worktree add ../fundpilot-data origin/collected-data
uv run fundpilot import-yields --csv-dir ../fundpilot-data/yields
```

Or collect locally, for example from cron:

```bash
FUNDPILOT_AAVE_RPC_URLS='{"polygon": "https://polygon-bor-rpc.publicnode.com", "arbitrum": "https://arbitrum-one-rpc.publicnode.com"}' \
  uv run fundpilot collect-yields --csv-dir data/yields
```

## Comparison

- `uv run fundpilot compare-yields --days 30` prints a table.
- The dashboard has a **Yields** tab (`/api/yields`) with a daily chart and statistics.
- Only venues with at least 24 observations are eligible for "best".
- Bitfinex is grey and marked *reference*.

All figures are recorded market rates, not realised account returns.

## Cross-venue allocation (OKX Flexible + Aave)

`fundpilot allocate backtest <toml>` simulates policies; `fundpilot allocate plan <toml> --symbol USDC` prints a dry-run recommendation. Neither sends anything. Module: `yields/allocator.py`.

- OKX Flexible is treated as one more venue without own impact and with instant redemption. At most `max_share_per_pool` goes into one Aave pool; OKX is exempt.
- States are hourly: the OKX rate of that hour plus the latest Aave snapshot, carried forward up to 26 h.

**SIMULATED, TWD 100,000 (3,027 USD at 33.032), 2026-11-04 → 12-22, 47 days** (`experiments/allocate_twd100k.toml`, transfer 0.1 USD, gas 0.1–0.3 USD):

| policy | USDT net APR | USDT profit (USD) | USDC net APR | USDC profit (USD) | USDC minimum withdrawable |
|---|---|---|---|---|---|
| OKX 100 % | 2.63 % | 10.34 | 1.99 % | 7.79 | 100 % |
| OKX 50 % / Arbitrum 50 % | 3.08 % | 12.09 | 2.93 % | 11.52 | 56 % |
| Polygon 50 % / Arbitrum 50 % | 3.24 % | 12.70 | 3.35 % | 13.16 | 56 % |
| allocator (50 % cap) | 2.63 % | 10.34 | 2.40 % | 9.43 | 100 % |
| chaser (no cap) | 2.89 % | 11.35 | 3.76 % | 14.76 | 6 % |

- The differences are a few USD. Buying and selling USDT/USDC against TWD, and moves of USD/TWD, are not included and can outweigh them: 0.4 % of the capital is 12 USD, the whole profit.
- The allocator again trails fixed splits (see `docs/aave.md` for the reason). It has not been tuned on this window on purpose.
- One seven-week window; fixed splits were evaluated on the same data that shows Arbitrum paying more, so this does not prove they will win later.

## Break-even of the conversion cost

`fundpilot allocate break-even --symbol USDT --cost-pct 0.4 --capital 100000` shows how long capital must stay in OKX Flexible to repay a one-off round trip (TWD → stablecoin → TWD). Load the history first with `fundpilot okx backfill --days 1095` (a few minutes; OKX rate limits apply).

Three years of recorded hourly rates (2023-12-26 → 2026-12-25, 26,280 hours per symbol, no gaps), TWD 100,000, simple interest. The cost levels are **examples**, not measured fees:

| round-trip cost | USDT, days at the last 30 days' rate (2.21 %) | USDC (1.52 %) | loss when held 90 days (share of start dates, USDT / USDC) | loss when held 180 days |
|---|---|---|---|---|
| 0.2 % (200) | 33 | 48 | 0 % / 0 % | 0 % / 0 % |
| 0.4 % (400) | 66 | 96 | 15 % / 7 % | 0 % / 0 % |
| 1.0 % (1,000) | 165 | 241 | 57 % / 51 % | 22 % / 19 % |

- Rates have fallen a lot: the USDT mean was 11.2 % in 2024 H1, 3.8 % in 2025 H1, 1.4 % in 2026 H1 and 2.7 % in 2026 H2. Start dates from 2024 make the long-run shares look better than today's conditions; use the last-30-days column for a decision now.
- Start dates overlap, so these shares are not independent trials.
- USD/TWD moves are not modelled.

## USDT or USDC in OKX Flexible?

Three years of recorded hourly rates; `experiments/okx_usdt_vs_usdc.py`.

| period | USDT mean | USDC mean |
|---|---|---|
| 2024-01-23 → 2025-06-25 | 7.39 % | 7.58 % |
| 2025-06-25 → 2026-12-25 | 2.91 % | 2.77 % |
| last 365 days | 2.03 % | 2.12 % |

- **No lasting difference.** The gap in these periods is at most 0.2 pp and changes sign. Single half-years differed by up to 0.7 pp (2024 H2 in favour of USDC, 2025 H2 by 0.6 pp in favour of USDT).
- **Switching does not pay.** The rule chosen on the first half never triggered in the second half. Over all 20 settings, the second-half median was 2.88 % at a 0.02 % switching cost and 2.47 % at 0.1 %, against 2.91 % for holding USDT.
- So the choice can follow practical points (conversion spread to TWD, withdrawal fees, issuer risk), not the lending rate. This covers OKX only; on Aave the two coins behaved differently in the seven recorded weeks.

## Compared with insured bank deposits, and alerts

`src/fundpilot/yields/benchmarks.toml` holds the deposit rates (by hand, each with date and source) and the rule. A venue **beats** the deposits when

    7-day mean rate - 0.4 % conversion cost  >=  best deposit rate net of its own conversion cost + 1 pp

- The 1 pp pays for risks a deposit covered by deposit insurance does not have. USD/TWD moves are not included.
- **Assumptions, not measured:** 0.4 % stablecoin round trip, 0.3 % bank USD round trip, one year held.
- An alert opens at +1 pp and closes when every venue is below +0.5 pp, so it does not flap. Missing data, or an Aave pool above 92 % utilisation, neither opens nor closes one.
- Promotions have `valid_until` and are ignored afterwards. **Update the file when a promotion ends or is renewed**: the Bank of Taiwan USD promotion (4.578 %, from USD 3,000) ends on 2026-12-31. Without it the bar falls from 5.68 % to 3.40 %, so alerts become much more likely.

Where it appears: the **Yields** tab, `fundpilot check-yields --csv-dir <dir>`, and a GitHub issue labelled `yield-alert`. The `alert` job in `collect-yields.yml` opens at most one issue, assigns the repository owner (GitHub then notifies them), and closes it when the rates fall back. It uses only the workflow's own token. To test delivery: Actions → *Collect yields* → *Run workflow* → tick `test_alert`.

On 2026-12-25 every venue was below the deposits: the best was Aave Arbitrum USDC, 3.03 % (2.63 % after conversion) against 4.28 % for the promotion.

Replaying today's deposit rates over recorded history (not a forecast; the real deposit rates of those dates were different):

| data | with the promotion | without it |
|---|---|---|
| OKX, 2024-01 → 2026-12 | 16 alerts, open 34 % of the time | 13 alerts, 55 % |
| OKX + Aave, 2026-11-12 → 12-25 | 1 alert, 17 % | 1 alert, 100 % |
