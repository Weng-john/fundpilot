"""``fundpilot allocate ...``: cross-venue simulation and dry-run plan (no execution)."""

from __future__ import annotations

import argparse
import json
import tomllib
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from fundpilot.core.time import ensure_utc, utc_now
from fundpilot.data.db import session_scope
from fundpilot.data.models import Base
from fundpilot.defi.aave.backtest import (
    AllocatorPolicy,
    BacktestConfig,
    ChaserPolicy,
    Policy,
    simulate,
)
from fundpilot.defi.aave.strategy import AllocatorConfig, plan
from fundpilot.yields import benchmark
from fundpilot.yields.allocator import OKX, WeightsPolicy, venue_series, withdrawable_shares
from fundpilot.yields.breakeven import analyse
from fundpilot.yields.compare import collect
from fundpilot.yields.csvstore import import_dir

WARNING = (
    "SIMULATED on recorded rates; not realised returns. Costs are assumptions. Exchange default,"
    " smart-contract, depeg and TWD exchange-rate risks are not modelled."
)


def add_parser(sub: Any, sessions_factory: Any) -> None:
    root = sub.add_parser("allocate", help="OKX Flexible + Aave allocation (simulation/dry-run)")
    a_sub = root.add_subparsers(dest="allocate_command", required=True)
    bt = a_sub.add_parser("backtest", help="simulate policies on recorded rates")
    bt.add_argument("config")
    bt.add_argument("--output", default=None, help="also write report.json to this directory")
    bt.set_defaults(func=lambda s, a: cmd_backtest(s, a, sessions_factory))
    pl = a_sub.add_parser("plan", help="dry-run recommendation from the latest stored rates")
    pl.add_argument("config")
    pl.add_argument("--symbol", choices=["USDT", "USDC"], required=True)
    pl.set_defaults(func=lambda s, a: cmd_plan(s, a, sessions_factory))
    be = a_sub.add_parser(
        "break-even", help="days in OKX Flexible needed to repay a one-off conversion cost"
    )
    be.add_argument("--symbol", choices=["USDT", "USDC"], required=True)
    be.add_argument("--cost-pct", type=float, required=True, help="round trip, e.g. 0.4 = 0.4 %%")
    be.add_argument("--fixed-cost", type=float, default=0.0, help="round-trip fees, same unit")
    be.add_argument("--capital", type=float, default=100_000, help="e.g. TWD")
    be.add_argument("--days", type=int, default=1095, help="history window")
    be.set_defaults(func=lambda s, a: cmd_break_even(s, a, sessions_factory))


def add_check_parser(sub: Any) -> None:
    ck = sub.add_parser(
        "check-yields", help="compare collected yields with insured deposits (for alerts)"
    )
    ck.add_argument("--csv-dir", required=True, help="directory written by collect-yields")
    ck.add_argument("--output-dir", default=None, help="write alert.txt and alert.md here")
    ck.set_defaults(func=cmd_check)


def cmd_check(settings: Any, args: argparse.Namespace) -> int:
    now = utc_now()
    bench = benchmark.load()
    start = now - timedelta(days=bench.rule.window_days + 2)
    engine = create_engine("sqlite://")  # in memory: the CSV files are the only input
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            import_dir(s, Path(args.csv_dir))
            result = benchmark.evaluate(
                collect(s, start, now, include_bitfinex=False),
                benchmark.latest_utilization(s, start),
                bench,
                now,
            )
    finally:
        engine.dispose()
    text = benchmark.markdown(result)
    print(f"alert: {result['alert']}")
    print(text)
    if args.output_dir:
        out = Path(args.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "alert.txt").write_text(result["alert"] + "\n")
        (out / "alert.md").write_text(text, encoding="utf-8")
    return 0


def _config(raw: dict[str, Any]) -> AllocatorConfig:
    costs = raw["costs"]
    return AllocatorConfig(
        horizon_days=Decimal(str(raw["horizon_days"])),
        chunk=Decimal(str(raw["chunk"])),
        max_utilization=Decimal(str(raw["max_utilization"])),
        tx_cost={OKX: Decimal(0)} | {k: Decimal(str(v)) for k, v in costs["tx"].items()},
        bridge_cost=Decimal(str(costs["transfer"])),
        min_gain=Decimal(str(raw["min_gain"])),
        max_share=Decimal(str(raw["max_share_per_pool"])),
        uncapped_chains=(OKX,),
        allowed_chains=(OKX, *raw["chains"]),
        spread_half_life_days=Decimal(str(raw["spread_half_life_days"])) or None,
    )


def _policies(raw: dict[str, Any], symbol: str, cfg: AllocatorConfig) -> list[Policy]:
    out: list[Policy] = []
    for p in raw["policies"]:
        if p["type"] == "allocator":
            out.append(AllocatorPolicy(symbol, cfg))
        elif p["type"] == "chaser":
            out.append(ChaserPolicy(symbol, cfg.allowed_chains))
        elif p["type"] == "weights":
            weights = {f"{k}:{symbol}": Decimal(str(v)) for k, v in p["weights"].items()}
            if sum(weights.values()) != 1:
                raise ValueError(f"weights must sum to 1: {p['weights']}")
            label = " / ".join(f"{k} {float(v) * 100:.0f}%" for k, v in p["weights"].items())
            out.append(WeightsPolicy(weights, label))
        else:
            raise ValueError(f"unknown policy {p['type']!r}")
    return out


def cmd_backtest(settings: Any, args: argparse.Namespace, sessions_factory: Any) -> int:
    raw = tomllib.loads(Path(args.config).read_text())
    cfg = _config(raw)
    start, end = (ensure_utc(datetime.fromisoformat(raw[k])) for k in ("start", "end"))
    results = []
    for symbol in raw["symbols"]:
        with sessions_factory(settings) as sessions, session_scope(sessions) as s:
            series = venue_series(s, symbol, start, end)
        if len(series) < 2:
            print(f"not enough stored data for {symbol}; run `fundpilot import-yields` first")
            return 1
        bt = BacktestConfig(
            symbol,
            Decimal(str(raw["capital"])),
            OKX,  # the capital starts idle on the exchange
            costs=cfg,
            rebalance_interval=timedelta(hours=float(raw["rebalance_hours"])),
        )
        for policy in _policies(raw, symbol, cfg):
            r = simulate(series, policy, bt)
            free = withdrawable_shares(series, r)
            results.append(
                {
                    "symbol": symbol,
                    "policy": r.policy,
                    "days": round(r.days, 2),
                    "hours_observed": len(series),
                    "net_profit": round(float(r.final - r.initial), 4),
                    "net_apr": r.net_apr,
                    "costs": float(r.costs),
                    "moves": r.moves,
                    "min_withdrawable_share": round(min(free), 4),
                    "hours_below_full_withdrawal": sum(x < 1 for x in free),
                    "final_allocation": {
                        k: round(float(v), 2) for k, v in r.allocation_history[-1][1].items()
                    },
                }
            )
    report = {"kind": "simulated", "warning": WARNING, "config": raw, "results": results}
    if args.output:
        out = Path(args.output)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(f"> {WARNING}")
    for x in results:
        print(
            f"{x['symbol']} {x['policy']:30} net APR {x['net_apr'] * 100:6.2f}%"
            f"  profit {x['net_profit']:8.2f}  costs {x['costs']:5.2f}  moves {x['moves']:3}"
            f"  min withdrawable {x['min_withdrawable_share'] * 100:5.1f}%"
            f" ({x['hours_below_full_withdrawal']} h below 100%)"
        )
    return 0


def cmd_plan(settings: Any, args: argparse.Namespace, sessions_factory: Any) -> int:
    raw = tomllib.loads(Path(args.config).read_text())
    now = utc_now()
    max_age = timedelta(hours=26)
    with sessions_factory(settings) as sessions, session_scope(sessions) as s:
        series = venue_series(s, args.symbol, now.replace(minute=0, second=0) - max_age, now)
    if not series:
        print("no recent rates; import or collect them first")
        return 1
    _, snaps = series[-1]
    capital = Decimal(str(raw["capital"]))
    p = plan(
        args.symbol,
        snaps,
        {},
        _config(raw),
        wallet=(OKX, capital),
        snapshots_include_positions=False,
    )
    print(
        json.dumps(
            {
                "mode": "DRY-RUN recommendation (nothing is sent)",
                "adopted": p.adopted,
                "target": {k: str(v) for k, v in p.target.items() if v > 0},
                "target_apr": str(p.target_apr),
                "cost": str(p.cost),
                "notes": list(p.notes),
                "observed_at": {k: v.observed_at for k, v in snaps.items()},
            },
            indent=2,
            default=str,
        )
    )
    return 0


def cmd_break_even(settings: Any, args: argparse.Namespace, sessions_factory: Any) -> int:
    end = utc_now()
    with sessions_factory(settings) as sessions, session_scope(sessions) as s:
        venues = collect(s, end - timedelta(days=args.days), end, include_bitfinex=False)
    points = next(v.points for v in venues if v.key == f"okx_flexible_{args.symbol}")
    if len(points) < 2:
        print("not enough stored rates; run `fundpilot okx backfill --days 1095` first")
        return 1
    r = analyse(points, args.cost_pct / 100 + args.fixed_cost / args.capital)
    print("> RECORDED rates, simple interest; exchange-rate moves are not modelled.")
    print(f"{args.symbol} {r['first']:%Y-%m-%d} -> {r['last']:%Y-%m-%d}, {r['hours']} hours")
    print(f"cost {r['cost'] * 100:.3f} % = {r['cost'] * args.capital:,.0f}")
    recent = r["break_even_days_at_last_30d_rate"]
    print(
        f"break-even at the last 30 days' mean rate ({r['last_30d_mean_rate'] * 100:.2f} %): "
        + (f"{recent:.0f} days" if recent is not None else "never")
    )
    if r["break_even_days_median"] is not None:
        print(
            f"break-even over all start dates: median {r['break_even_days_median']:.0f} days, "
            f"p90 {r['break_even_days_p90']:.0f} "
            f"({r['unfinished_starts']} of {r['starts']} starts not repaid yet)"
        )
    for d, h in r["net_return_by_holding_days"].items():
        print(
            f"hold {d:>3} days: net worst {h['worst'] * args.capital:8,.0f}"
            f"  median {h['median'] * args.capital:8,.0f}  best {h['best'] * args.capital:8,.0f}"
            f"  loss in {h['share_of_starts_with_loss'] * 100:.0f} % of starts"
        )
    return 0
