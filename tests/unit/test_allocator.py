from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from fundpilot import cli
from fundpilot.config import get_settings
from fundpilot.data.db import create_db_engine, make_session_factory, session_scope
from fundpilot.data.models import CexEarnRateRow
from fundpilot.data.repository import insert_ignore
from fundpilot.defi.aave import store
from fundpilot.defi.aave.backtest import AllocatorPolicy, BacktestConfig, simulate
from fundpilot.defi.aave.math import RateModel, rates
from fundpilot.defi.aave.models import ReserveSnapshot
from fundpilot.defi.aave.strategy import AllocatorConfig
from fundpilot.yields.allocator import WeightsPolicy, venue_series, withdrawable_shares
from tests.conftest import FIXED_NOW

D = Decimal
MODEL = RateModel.from_bps(9000, 0, 550, 3500)
T0 = FIXED_NOW.replace(minute=0, second=0, microsecond=0)


def _aave(chain: str, hour: int, debt: str) -> ReserveSnapshot:
    supply, borrow = rates(MODEL, D(debt), D(1_000_000) - D(debt), D("0.1"))
    return ReserveSnapshot(
        chain=chain,
        symbol="USDC",
        underlying="0x" + "1" * 40,
        observed_at=T0 + timedelta(hours=hour),
        total_supplied=D(1_000_000),
        total_debt=D(debt),
        available_liquidity=D(1_000_000) - D(debt),
        supply_apr=supply,
        borrow_apr=borrow,
        reserve_factor=D("0.1"),
        supply_cap=None,
        optimal_usage=MODEL.optimal_usage,
        base_rate=MODEL.base_rate,
        slope1=MODEL.slope1,
        slope2=MODEL.slope2,
    )


def _fill(s: Session, *, okx_rate: str = "0.02", hours: int = 48) -> None:
    insert_ignore(
        s,
        CexEarnRateRow,
        [
            {
                "venue": "okx",
                "product": "simple_earn_flexible",
                "ccy": "USDC",
                "observed_at": T0 + timedelta(hours=h),
                "borrow_rate": D("0.03"),
                "lending_rate": D(okx_rate),
                "origin": "exchange_api",
            }
            for h in range(hours + 1)
        ],
    )
    for h in range(0, hours + 1, 8):
        store.save(s, [_aave("polygon", h, "700000"), _aave("arbitrum", h, "880000")])


def _cfg(**kw: object) -> AllocatorConfig:
    base: dict[str, object] = {
        "chunk": D(50),
        "tx_cost": {"okx": D(0), "polygon": D("0.1"), "arbitrum": D("0.3")},
        "bridge_cost": D("0.1"),
        "min_gain": D(0),
        "max_share": D("0.5"),
        "uncapped_chains": ("okx",),
        "allowed_chains": ("okx", "polygon", "arbitrum"),
    }
    return AllocatorConfig(**(base | kw))  # type: ignore[arg-type]


def test_series_merges_hourly_okx_with_carried_forward_aave(
    sessions: sessionmaker[Session],
) -> None:
    with session_scope(sessions) as s:
        _fill(s)
    with session_scope(sessions) as s:
        series = venue_series(s, "USDC", T0, T0 + timedelta(hours=48))
    assert len(series) == 49
    assert all(set(x) == {"okx:USDC", "polygon:USDC", "arbitrum:USDC"} for _, x in series)
    assert all(s.observed_at <= t for t, x in series for s in x.values())  # no look-ahead


def test_okx_only_earns_the_recorded_rate_without_cost(sessions: sessionmaker[Session]) -> None:
    with session_scope(sessions) as s:
        _fill(s, okx_rate="0.0365")
    with session_scope(sessions) as s:
        series = venue_series(s, "USDC", T0, T0 + timedelta(hours=48))
    cfg = BacktestConfig("USDC", D(1000), "okx", costs=_cfg())
    r = simulate(series, WeightsPolicy({"okx:USDC": D(1)}, "okx"), cfg)
    assert r.costs == 0
    assert float(r.interest) == pytest.approx(0.2, rel=1e-3)  # 2 days at 0.1 per day


@pytest.mark.parametrize(
    ("okx_rate", "expected"),
    [("0.001", {"arbitrum:USDC": 500, "polygon:USDC": 500}), ("0.2", {"okx:USDC": 1000})],
)
def test_pool_cap_applies_to_aave_but_not_okx(
    sessions: sessionmaker[Session], okx_rate: str, expected: dict[str, int]
) -> None:
    with session_scope(sessions) as s:
        _fill(s, okx_rate=okx_rate)
    with session_scope(sessions) as s:
        series = venue_series(s, "USDC", T0, T0 + timedelta(hours=48))
    cfg = BacktestConfig(
        "USDC", D(1000), "okx", costs=_cfg(), rebalance_interval=timedelta(days=30)
    )
    r = simulate(series, AllocatorPolicy("USDC", _cfg()), cfg)
    first = {k: float(v) for k, v in r.allocation_history[0][1].items()}
    assert first == pytest.approx(expected, abs=1)


def test_withdrawable_share_uses_observed_liquidity() -> None:
    dry = _aave("arbitrum", 0, "999900")  # 100 left in the pool
    series = [(T0 + timedelta(hours=h), {"arbitrum:USDC": dry}) for h in range(2)]
    cfg = BacktestConfig("USDC", D(1000), "arbitrum", costs=_cfg(tx_cost={"arbitrum": D(0)}))
    r = simulate(series, WeightsPolicy({"arbitrum:USDC": D(1)}, "arb"), cfg)
    assert withdrawable_shares(series, r)[0] == pytest.approx(0.1)


def test_cli_backtest_and_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = f"sqlite:///{tmp_path / 'a.sqlite'}"
    monkeypatch.setenv("FUNDPILOT_DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        assert cli.main(["db", "upgrade"]) == 0
        engine = create_db_engine(url)
        with session_scope(make_session_factory(engine)) as s:
            _fill(s)
        engine.dispose()
        root = Path(__file__).resolve().parents[2]
        text = (root / "experiments" / "allocate_twd100k.toml").read_text()
        text = text.replace('symbols = ["USDT", "USDC"]', 'symbols = ["USDC"]')
        text = text.replace("2026-11-04T19:00:00+00:00", T0.isoformat())
        text = text.replace("2026-12-22T03:00:00+00:00", (T0 + timedelta(hours=48)).isoformat())
        path = tmp_path / "x.toml"
        path.write_text(text)
        monkeypatch.setattr("fundpilot.yields.cli.utc_now", lambda: T0 + timedelta(hours=48))
        out = tmp_path / "out"
        assert cli.main(["allocate", "backtest", str(path), "--output", str(out)]) == 0
        report = json.loads((out / "report.json").read_text())
        assert report["kind"] == "simulated" and len(report["results"]) == 5
        capsys.readouterr()
        assert cli.main(["allocate", "plan", str(path), "--symbol", "USDC"]) == 0
        assert json.loads(capsys.readouterr().out)["mode"].startswith("DRY-RUN")
        argv = ["allocate", "break-even", "--symbol", "USDC", "--cost-pct", "0.001"]
        assert cli.main(argv) == 0
        assert "break-even at the last 30 days' mean rate (2.00 %)" in capsys.readouterr().out
    finally:
        get_settings.cache_clear()
