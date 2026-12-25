# ruff: noqa: RUF001 - Chinese text uses full-width punctuation
"""Is a stablecoin yield worth it compared with an insured bank deposit?

The deposit rates are maintained by hand in ``benchmarks.toml`` (with date and source); there is
no scraping. A venue *beats* the deposits when

    recent mean rate - annualised conversion cost
        >= best (deposit rate - its own conversion cost) + margin

The margin pays for risks that a deposit insured by the CDIC does not have. The rule says nothing
about future rates or USD/TWD; it is a signal to look, not advice to invest.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fundpilot.data.models import DefiReserveSnapshotRow
from fundpilot.yields.compare import VenueSeries

DEFAULT_PATH = Path(__file__).with_name("benchmarks.toml")


@dataclass(frozen=True, slots=True)
class Deposit:
    key: str
    label: str
    currency: str
    rate: float  # annual fraction, one-year term
    conversion_cost: float  # one-off round trip, fraction of the capital
    as_of: date
    source: str
    valid_until: date | None = None  # promotions; ignored afterwards

    @property
    def net(self) -> float:
        return self.rate - self.conversion_cost

    def active(self, day: date) -> bool:
        return self.valid_until is None or day <= self.valid_until


@dataclass(frozen=True, slots=True)
class Rule:
    window_days: int  # mean of the last N days, so that a short spike does not trigger
    min_coverage: float  # observed share of that window
    max_age_hours: float  # newest observation must be at most this old
    conversion_cost: float  # one-off round trip, fraction of the capital
    holding_days: int
    margin: float  # extra annual return required to open an alert
    clear_margin: float  # an open alert closes below this (hysteresis)
    max_utilization: float  # Aave reserves above this may not be withdrawable
    deposit_max_age_days: int

    @property
    def annual_cost(self) -> float:
        return self.conversion_cost * 365 / self.holding_days


@dataclass(frozen=True, slots=True)
class Benchmarks:
    deposits: tuple[Deposit, ...]
    rule: Rule

    def best(self, day: date) -> Deposit:
        return max((d for d in self.deposits if d.active(day)), key=lambda d: d.net)


def load(path: Path = DEFAULT_PATH) -> Benchmarks:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    deposits = tuple(Deposit(**d) for d in raw["deposits"])
    rule = Rule(**raw["rule"])
    if all(d.valid_until is not None for d in deposits):
        raise ValueError("at least one deposit without an expiry date is required")
    if rule.clear_margin > rule.margin or rule.holding_days <= 0 or rule.window_days <= 0:
        raise ValueError("invalid rule")
    return Benchmarks(deposits, rule)


def _window(
    points: Sequence[tuple[datetime, float]], now: datetime, days: int
) -> tuple[float, float]:
    """Time-weighted mean over the last ``days`` (each rate holds until the next observation),
    and the share of the window that is covered."""
    start = now - timedelta(days=days)
    total = weighted = 0.0
    past = [p for p in points if p[0] <= now]
    for (t, rate), (nxt, _) in pairwise([*past, (now, 0.0)]):
        seconds = (nxt - max(t, start)).total_seconds()
        if seconds > 0:
            total += seconds
            weighted += rate * seconds
    return (weighted / total if total else 0.0), total / timedelta(days=days).total_seconds()


def latest_utilization(session: Session, since: datetime) -> dict[str, float]:
    """Newest utilisation per Aave venue key."""
    rows = session.scalars(
        select(DefiReserveSnapshotRow)
        .where(
            DefiReserveSnapshotRow.observed_at >= since,
            DefiReserveSnapshotRow.origin == "exchange_api",
        )
        .order_by(DefiReserveSnapshotRow.observed_at)
    )
    out = {}
    for r in rows:
        pool = r.available_liquidity + r.total_debt
        out[f"aave_{r.chain}_{r.symbol}"] = float(r.total_debt / pool) if pool else 1.0
    return out


def evaluate(
    series: Sequence[VenueSeries],
    utilization: Mapping[str, float],
    benchmarks: Benchmarks,
    now: datetime,
) -> dict[str, Any]:
    rule, best = benchmarks.rule, benchmarks.best(now.date())
    venues: list[dict[str, Any]] = []
    for s in series:
        if not s.available or not s.points:
            continue
        mean, coverage = _window(s.points, now, rule.window_days)
        net = mean - rule.annual_cost
        excess = net - best.net
        used = utilization.get(s.key)
        age_hours = (now - s.points[-1][0]).total_seconds() / 3600
        if age_hours > rule.max_age_hours or coverage < rule.min_coverage:
            status = "insufficient_data"
        elif excess < rule.clear_margin:
            status = "below"
        elif used is not None and used > rule.max_utilization:
            status = "illiquid"
        else:
            status = "beats" if excess >= rule.margin else "near"
        venues.append(
            {
                "key": s.key,
                "venue": s.venue,
                "asset": s.asset,
                "mean": mean,
                "net": net,
                "excess": excess,
                "utilization": used,
                "last_at": s.points[-1][0],
                "status": status,
            }
        )
    venues.sort(key=lambda v: v["excess"], reverse=True)
    statuses = {v["status"] for v in venues}
    if "beats" in statuses:
        alert = "open"
    elif venues and statuses <= {"below"}:
        alert = "close"
    else:  # near the threshold, illiquid or missing data: leave an existing alert as it is
        alert = "keep"
    outdated = [
        d.key
        for d in benchmarks.deposits
        if not d.active(now.date()) or (now.date() - d.as_of).days > rule.deposit_max_age_days
    ]
    return {
        "alert": alert,
        "evaluated_at": now,
        "deposits": [
            {
                "key": d.key,
                "label": d.label,
                "currency": d.currency,
                "rate": d.rate,
                "net": d.net,
                "as_of": d.as_of,
                "valid_until": d.valid_until,
                "active": d.active(now.date()),
                "source": d.source,
            }
            for d in benchmarks.deposits
        ],
        "best_deposit": best.key,
        "outdated_deposits": outdated,
        "window_days": rule.window_days,
        "conversion_cost": rule.conversion_cost,
        "holding_days": rule.holding_days,
        "margin": rule.margin,
        "required_rate": best.net + rule.margin + rule.annual_cost,
        "venues": venues,
    }


_STATUS = {
    "beats": "✅ 高於門檻",
    "near": "接近門檻",
    "below": "不如定存",
    "illiquid": "⚠️ 利率高，但可能領不出來",
    "insufficient_data": "資料不足",
}


def markdown(result: Mapping[str, Any]) -> str:
    """Issue text in Traditional Chinese for the repository owner."""
    best = next(d for d in result["deposits"] if d["key"] == result["best_deposit"])
    lines = [
        f"比較基準：{best['label']} **{best['rate'] * 100:.3f}%**，扣換匯成本後 "
        f"{best['net'] * 100:.3f}%（{best['as_of']}，[來源]({best['source']})）",
        "",
        f"| 平台 | 最近 {result['window_days']} 天平均 | 扣換匯成本後 | 比定存多 | 狀態 |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {v['venue']} {v['asset']} | {v['mean'] * 100:.2f}% | {v['net'] * 100:.2f}% "
        f"| {v['excess'] * 100:+.2f} 百分點 | {_STATUS[v['status']]} |"
        for v in result["venues"]
    ]
    lines += [
        "",
        f"門檻：平均利率要達到 **{result['required_rate'] * 100:.2f}%**，也就是定存淨利率，"
        f"加上穩定幣換匯成本（假設來回 {result['conversion_cost'] * 100:.1f}%，放 "
        f"{result['holding_days']} 天），再加 {result['margin'] * 100:.1f} 個百分點的風險補償。",
        "",
        "這是市場利率的紀錄，不是投資建議。過去的利率不保證之後也有；"
        "未計入美元匯率漲跌、交易所倒閉和智慧合約風險。",
    ]
    if result["outdated_deposits"]:
        lines += [
            "",
            "⚠️ 有定存利率已到期或久未更新，門檻可能偏低。請先核對 "
            "`src/fundpilot/yields/benchmarks.toml`。",
        ]
    lines += ["", f"計算時間：{result['evaluated_at']:%Y-%m-%d %H:%M} UTC"]
    return "\n".join(lines) + "\n"
