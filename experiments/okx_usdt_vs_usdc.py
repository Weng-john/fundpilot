"""USDT vs USDC in OKX Simple Earn Flexible, and whether switching between them pays.

Analysis of recorded hourly rates; not realised returns. Load the data first:
``fundpilot okx backfill --days 1095``. Then: ``python experiments/okx_usdt_vs_usdc.py <db.sqlite>``.

The switching rule (once a day, move to the coin whose trailing mean rate is higher by more than
a threshold) is chosen on the first half of the data and evaluated on the second half.
"""

import sqlite3
import statistics as st
import sys
from itertools import accumulate

WARMUP = 672  # hours; the longest trailing window
SETTINGS = [(w, t) for w in (24, 72, 168, 672) for t in (0, 0.005, 0.01, 0.02, 0.04)]


def main(path: str) -> None:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    sql = (
        "select observed_at, lending_rate from cex_earn_rates"
        " where venue = 'okx' and ccy = ? and lending_rate is not null"
    )
    usdt, usdc = (
        {str(t)[:19]: float(r) for t, r in db.execute(sql, (c,))} for c in ("USDT", "USDC")
    )
    times = sorted(usdt.keys() & usdc.keys())
    a, b = [usdt[t] for t in times], [usdc[t] for t in times]
    sum_a, sum_b = (list(accumulate(x, initial=0.0)) for x in (a, b))
    n, half = len(times), len(times) // 2

    def switching(
        lo: int, hi: int, window: int, threshold: float, cost: float
    ) -> tuple[float, int]:
        holds_usdc, total, switches = False, 0.0, 0
        for i in range(lo, hi):
            if (i - lo) % 24 == 0:  # only rates before hour i are used
                spread = (sum_b[i] - sum_b[i - window] - sum_a[i] + sum_a[i - window]) / window
                if (-spread if holds_usdc else spread) > threshold:
                    holds_usdc, switches, total = not holds_usdc, switches + 1, total - cost
            total += (b[i] if holds_usdc else a[i]) / 8760
        return total / ((hi - lo) / 8760) * 100, switches

    for name, lo, hi in (
        ("first half", WARMUP, half),
        ("second half", half, n),
        ("last 365 d", n - 8760, n),
    ):
        x, y = st.mean(a[lo:hi]) * 100, st.mean(b[lo:hi]) * 100
        print(f"{name:12} {times[lo][:10]} -> {times[hi - 1][:10]}  USDT {x:.2f}%  USDC {y:.2f}%")
    for cost in (0.0002, 0.001):
        window, threshold = max(SETTINGS, key=lambda s: switching(WARMUP, half, *s, cost)[0])
        apr, switches = switching(half, n, window, threshold, cost)
        every = sorted(switching(half, n, *s, cost)[0] for s in SETTINGS)
        print(
            f"switch cost {cost:.2%}: chosen {window} h / {threshold:.1%}; second half {apr:.2f}%"
            f" ({switches} switches); all settings {every[0]:.2f}..{every[-1]:.2f}%,"
            f" median {st.median(every):.2f}%"
        )


if __name__ == "__main__":
    main(sys.argv[1])
