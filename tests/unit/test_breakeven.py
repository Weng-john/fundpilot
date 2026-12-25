from __future__ import annotations

from datetime import timedelta

import pytest

from fundpilot.yields.breakeven import analyse
from tests.conftest import FIXED_NOW


def _points(*rates: tuple[float, int]) -> list:  # type: ignore[type-arg]
    flat = [r for r, days in rates for _ in range(days * 24)]
    return [(FIXED_NOW + timedelta(hours=i), r) for i, r in enumerate(flat)]


def test_constant_rate_matches_closed_form() -> None:
    r = analyse(_points((0.0365, 100)), 0.00295, hold_days=(30, 365))  # 0.01 % per day
    assert r["break_even_days_median"] == pytest.approx(29.5, abs=1 / 24 + 1e-9)
    assert r["break_even_days_at_last_30d_rate"] == pytest.approx(29.5)
    assert r["net_return_by_holding_days"][30]["median"] == pytest.approx(0.00005)
    assert 365 not in r["net_return_by_holding_days"]  # window longer than the data
    assert r["unfinished_starts"] == 29 and r["starts"] == 100


def test_loss_share_counts_low_rate_starts() -> None:
    r = analyse(_points((0.10, 50), (0.0, 50)), 0.001, hold_days=(30,))
    hold = r["net_return_by_holding_days"][30]
    assert hold["worst"] == pytest.approx(-0.001)
    assert 0 < hold["share_of_starts_with_loss"] < 1
    assert r["break_even_days_at_last_30d_rate"] is None


def test_rejects_gaps_and_nonpositive_cost() -> None:
    points = _points((0.05, 2))
    with pytest.raises(ValueError, match="gaps"):
        analyse(points[:5] + points[6:], 0.001)
    with pytest.raises(ValueError, match="positive"):
        analyse(points, 0)
