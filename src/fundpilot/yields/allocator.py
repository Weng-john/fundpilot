"""Cross-venue allocation of one stablecoin over OKX Simple Earn Flexible and Aave V3.

Read-only: produces simulations and dry-run recommendations, never orders or transfers.

OKX Flexible is represented as one more "reserve" on a pseudo chain ``okx``, so the Aave
allocator and backtester apply unchanged. Assumptions specific to it:

* the hourly ``lendingRate`` is what a lender earns (net of OKX's 15 % fee; inferred);
* no own impact and full matching every hour (small capital);
* redemption is instant, as OKX documents; exchange default or a halt is NOT modelled.

A transfer between any two venues is charged ``bridge_cost`` once (an OKX withdrawal fee, since
the exchange can serve as the bridge) plus the gas of each on-chain transaction.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fundpilot.core.models import DataOrigin
from fundpilot.core.time import ensure_utc
from fundpilot.data.models import CexEarnRateRow
from fundpilot.defi.aave import store
from fundpilot.defi.aave.backtest import BacktestResult, Snapshots
from fundpilot.defi.aave.models import ReserveSnapshot

ZERO = Decimal(0)
OKX = "okx"
_DEPTH = Decimal(10) ** 12  # stands for "no own impact, always redeemable"


def okx_reserve(symbol: str, observed_at: datetime, lending: Decimal) -> ReserveSnapshot:
    return ReserveSnapshot(
        protocol="okx-simple-earn-flexible",
        chain=OKX,
        symbol=symbol,
        underlying="",
        observed_at=observed_at,
        total_supplied=ZERO,
        total_debt=ZERO,
        available_liquidity=_DEPTH,
        supply_apr=lending,
        borrow_apr=ZERO,
        reserve_factor=ZERO,
        supply_cap=None,
    )


def venue_series(
    session: Session,
    symbol: str,
    start: datetime,
    end: datetime,
    *,
    aave_max_staleness: timedelta = timedelta(hours=26),
) -> list[tuple[datetime, Snapshots]]:
    """Hourly states: the OKX rate of that hour plus the latest Aave snapshot per reserve.

    Aave snapshots are sparse, so they are carried forward for up to ``aave_max_staleness``.
    Only hours with an OKX rate and every Aave reserve seen in the window are returned."""
    hour = timedelta(hours=1)
    aave = store.series(session, symbol, start, end, hour, max_staleness=aave_max_staleness)
    rows = session.execute(
        select(CexEarnRateRow.observed_at, CexEarnRateRow.lending_rate).where(
            CexEarnRateRow.venue == OKX,
            CexEarnRateRow.ccy == symbol,
            CexEarnRateRow.origin == DataOrigin.EXCHANGE_API.value,
            CexEarnRateRow.observed_at >= ensure_utc(start),
            CexEarnRateRow.observed_at <= ensure_utc(end),
            CexEarnRateRow.lending_rate.is_not(None),
        )
    ).all()
    lending = {t: r for t, r in rows if r is not None}
    keys = {k for _, snaps in aave for k in snaps}
    return [
        (t, {**snaps, f"{OKX}:{symbol}": okx_reserve(symbol, t, lending[t])})
        for t, snaps in aave
        if t in lending and set(snaps) == keys
    ]


@dataclass(slots=True)
class WeightsPolicy:
    """Split the capital once by fixed weights and never move."""

    weights: Mapping[str, Decimal]  # market key -> share, summing to 1
    label: str

    @property
    def name(self) -> str:
        return self.label

    def target(
        self, snaps: Snapshots, positions: Mapping[str, Decimal], wallet: tuple[str, Decimal] | None
    ) -> dict[str, Decimal] | None:
        if wallet is None or wallet[1] <= 0:
            return None
        total = sum(positions.values(), ZERO) + wallet[1]
        return {k: total * w for k, w in self.weights.items()}


def withdrawable_shares(
    series: Sequence[tuple[datetime, Snapshots]], result: BacktestResult
) -> list[float]:
    """Per step, the share of invested capital that could be withdrawn at once, using the
    liquidity observed in the reserves (ignoring the liquidity our own deposit added)."""
    out = []
    for (_, snaps), (_, alloc) in zip(series, result.allocation_history, strict=True):
        total = sum(alloc.values(), ZERO)
        if total > 0:
            free = sum((min(v, snaps[k].available_liquidity) for k, v in alloc.items()), ZERO)
            out.append(float(free / total))
    return out
