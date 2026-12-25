"""How long must capital stay in OKX Simple Earn Flexible to repay a one-off round-trip cost?

Uses recorded hourly lending rates only. The one-off cost (buying and selling the stablecoin,
withdrawal fees) is an input; exchange-rate moves are not modelled.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from datetime import datetime, timedelta
from itertools import accumulate, pairwise
from typing import Any

HOURS_PER_YEAR = 8760


def analyse(
    points: Sequence[tuple[datetime, float]],
    cost: float,
    *,
    hold_days: Sequence[int] = (30, 90, 180, 365),
    start_every_hours: int = 24,
) -> dict[str, Any]:
    """``points`` are consecutive hourly (time, annual rate) pairs; ``cost`` is a fraction of the
    capital. Interest is simple, i.e. not reinvested. Raises on gaps, which would shift durations.

    Start dates whose cost is not repaid before the data ends are counted in ``unfinished``.
    They are recent, low-rate starts, so the reported quantiles are optimistic when it is large.
    """
    if cost <= 0:
        raise ValueError("cost must be positive")
    if len(points) < 2:
        raise ValueError("need at least two hourly rates")
    if any(b[0] - a[0] != timedelta(hours=1) for a, b in pairwise(points)):
        raise ValueError("rates must be hourly without gaps")
    earned = list(accumulate((r / HOURS_PER_YEAR for _, r in points), initial=0.0))
    n = len(points)
    days: list[float] = []
    unfinished = 0
    for i in range(0, n, start_every_hours):
        j = next((k for k in range(i + 1, n + 1) if earned[k] - earned[i] >= cost), None)
        if j is None:
            unfinished += 1
        else:
            days.append((j - i) / 24)
    days.sort()
    holds = {}
    for d in hold_days:
        h = d * 24
        net = sorted(earned[i + h] - earned[i] - cost for i in range(0, n - h + 1, 24))
        if net:
            holds[d] = {
                "worst": net[0],
                "median": statistics.median(net),
                "best": net[-1],
                "share_of_starts_with_loss": sum(x < 0 for x in net) / len(net),
            }
    recent = statistics.mean(r for _, r in points[-30 * 24 :])
    return {
        "first": points[0][0],
        "last": points[-1][0],
        "hours": n,
        "cost": cost,
        "break_even_days_median": statistics.median(days) if days else None,
        "break_even_days_p90": days[int(0.9 * (len(days) - 1))] if days else None,
        "unfinished_starts": unfinished,
        "starts": len(days) + unfinished,
        "last_30d_mean_rate": recent,
        "break_even_days_at_last_30d_rate": cost / recent * 365 if recent > 0 else None,
        "net_return_by_holding_days": holds,
    }
