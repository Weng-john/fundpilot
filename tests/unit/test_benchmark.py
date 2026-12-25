from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from fundpilot import cli
from fundpilot.yields.benchmark import Benchmarks, Deposit, evaluate, load, markdown
from fundpilot.yields.compare import VenueSeries
from tests.conftest import FIXED_NOW

NOW = FIXED_NOW
TODAY = NOW.date()
RULE = replace(
    load().rule, conversion_cost=0.004, holding_days=365, margin=0.01, clear_margin=0.005
)
BENCH = Benchmarks((Deposit("twd", "TWD", "TWD", 0.02, 0.0, TODAY, "https://example.com"),), RULE)
SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "yield-alert.sh"


def _venue(rate: float, *, key: str = "okx_flexible_USDT", hours: int = 24 * 8) -> VenueSeries:
    points = [(NOW - timedelta(hours=h), rate) for h in range(hours, -1, -1)]
    return VenueSeries(key, "okx", "USDT", "", True, None, points)


@pytest.mark.parametrize(
    ("rate", "status", "alert"),
    # required: 2 % deposit + 0.4 % cost + 1 % margin = 3.4 %; closes below 2.9 %
    [(0.035, "beats", "open"), (0.031, "near", "keep"), (0.028, "below", "close")],
)
def test_thresholds_and_hysteresis(rate: float, status: str, alert: str) -> None:
    r = evaluate([_venue(rate)], {}, BENCH, NOW)
    assert r["required_rate"] == pytest.approx(0.034)
    assert (r["venues"][0]["status"], r["alert"]) == (status, alert)
    assert r["venues"][0]["excess"] == pytest.approx(rate - 0.004 - 0.02)


def test_short_spike_does_not_open_an_alert() -> None:
    v = _venue(0.02)
    v.points[-6:] = [(t, 0.20) for t, _ in v.points[-6:]]
    assert evaluate([v], {}, BENCH, NOW)["alert"] == "close"


def test_mean_is_time_weighted_for_sparse_snapshots() -> None:
    v = _venue(0.0)
    v.points = [(NOW - timedelta(days=9), 0.02), (NOW - timedelta(days=1), 0.09)]
    rule = replace(RULE, max_age_hours=48)
    r = evaluate([v], {}, Benchmarks(BENCH.deposits, rule), NOW)
    assert r["venues"][0]["mean"] == pytest.approx((6 * 0.02 + 0.09) / 7)


def test_illiquid_or_missing_data_never_opens_or_closes() -> None:
    key = "aave_arbitrum_USDC"
    illiquid = evaluate([_venue(0.12, key=key)], {key: 0.99}, BENCH, NOW)
    assert (illiquid["venues"][0]["status"], illiquid["alert"]) == ("illiquid", "keep")
    short = evaluate([_venue(0.12, hours=24)], {}, BENCH, NOW)
    assert (short["venues"][0]["status"], short["alert"]) == ("insufficient_data", "keep")
    old = evaluate([_venue(0.12)], {}, BENCH, NOW + timedelta(days=3))
    assert old["venues"][0]["status"] == "insufficient_data"
    assert evaluate([], {}, BENCH, NOW)["alert"] == "keep"


def test_expired_promotion_is_ignored_and_reported() -> None:
    promo = Deposit(
        "promo", "Promo", "USD", 0.05, 0.003, TODAY, "https://example.com", valid_until=TODAY
    )
    bench = Benchmarks((*BENCH.deposits, promo), RULE)
    during = evaluate([_venue(0.03)], {}, bench, NOW)
    assert during["best_deposit"] == "promo" and during["outdated_deposits"] == []
    later = NOW + timedelta(days=1)
    after = evaluate([_venue(0.03)], {}, bench, later)
    assert after["best_deposit"] == "twd" and after["outdated_deposits"] == ["promo"]
    assert "benchmarks.toml" in markdown(after) and "benchmarks.toml" not in markdown(during)


def test_shipped_benchmarks_have_sources() -> None:
    bench = load()
    assert all(d.source.startswith("https://") and 0 < d.rate < 0.2 for d in bench.deposits)
    assert bench.best(date(2099, 1, 1)).valid_until is None


def test_cli_reads_csv_and_writes_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("fundpilot.yields.cli.utc_now", lambda: NOW)
    rows = [f"{(NOW - timedelta(hours=h)).isoformat()},USDT,0.3,0.25" for h in range(200, -1, -1)]
    (tmp_path / "okx_flexible_USDT.csv").write_text(
        "observed_at,ccy,borrow_rate,lending_rate\n" + "\n".join(rows) + "\n"
    )
    out = tmp_path / "alert"
    argv = ["check-yields", "--csv-dir", str(tmp_path), "--output-dir", str(out)]
    assert cli.main(argv) == 0
    assert (out / "alert.txt").read_text() == "open\n"
    assert "25.00%" in (out / "alert.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("state", "existing", "expected"),
    [
        ("open", "", ["issue list", "label create", "issue create"]),
        ("open", "7", ["issue list"]),
        ("close", "7", ["issue list", "issue comment", "issue close"]),
        ("close", "", ["issue list"]),
        ("keep", "7", ["issue list"]),
    ],
)
def test_alert_script_keeps_one_issue(
    tmp_path: Path, state: str, existing: str, expected: list[str]
) -> None:
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(
        f'#!/bin/sh\necho "$1 $2" >> {tmp_path}/calls\n'
        f'[ "$1 $2" = "issue list" ] && echo "{existing}"\nexit 0\n'
    )
    gh.chmod(0o755)
    (tmp_path / "alert.txt").write_text(state + "\n")
    (tmp_path / "alert.md").write_text("table\n")
    env = os.environ | {"PATH": f"{gh.parent}:{os.environ['PATH']}", "OWNER": "someone"}
    subprocess.run(  # noqa: S603 - our own script with a fake gh
        ["/bin/bash", str(SCRIPT), str(tmp_path)], check=True, env=env, capture_output=True
    )
    assert (tmp_path / "calls").read_text().splitlines() == expected
