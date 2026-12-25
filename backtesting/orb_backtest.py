"""Portfolio backtest: runs the ORB strategy over every symbol, applies account limits,
position sizing and Zerodha charges, and reports daily, monthly and overall results.

Usage (from the repo root):
    python -m backtesting.orb_backtest
    python -m backtesting.orb_backtest --start 2026-01-01 --end 2026-08-31   # in-sample part
    python -m backtesting.orb_backtest --start 2026-09-01                    # out-of-sample part
"""

import argparse
import json
import math
from datetime import date
from pathlib import Path

import pandas as pd

from backtesting.costs import intraday_charges
from config.market import ORB_CONFIG, ORB_DATA_DIR, ORB_REPORT_DIR, load_config
from data_handlers.candles import add_features, load_candles
from strategies.orb_strategy import trades_for_symbol

CHARGE_COLUMNS = ["brokerage", "stt", "exchange", "sebi", "stamp", "gst"]


def generate_candidates(cfg: dict, data_dir: Path, start: date | None, end: date | None):
    params, execution = cfg["strategy"], cfg["execution"]
    meta_path = data_dir / "instruments.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}

    candidates, trading_days = [], set()
    for symbol in cfg["universe"]["symbols"]:
        path = data_dir / f"{symbol}.csv"
        if not path.exists():
            print(f"No data for {symbol}, skipping.")
            continue
        df = add_features(load_candles(path), params["rel_volume_lookback_days"])
        # The first N days have no relative-volume history, so they cannot trade.
        dates = sorted(df["date"].unique())
        first_tradable = dates[min(params["rel_volume_lookback_days"], len(dates) - 1)]
        if start and start > first_tradable:
            first_tradable = start
        df = df[df["date"] >= first_tradable]
        if end:
            df = df[df["date"] <= end]
        trading_days.update(df["date"].unique())
        tick = meta.get(symbol, {}).get("tick_size") or execution["default_tick_size"]
        for day, trade in trades_for_symbol(df, params, execution, tick):
            candidates.append({"date": day, "symbol": symbol, "trade": trade})
    candidates.sort(key=lambda c: (c["date"], c["trade"].entry_ts, c["symbol"]))
    return candidates, sorted(trading_days)


def simulate(cfg: dict, candidates: list[dict]) -> pd.DataFrame:
    account, limits, costs = cfg["account"], cfg["limits"], cfg["costs"]
    equity = float(account["capital"])
    rows = []

    by_day: dict[date, list] = {}
    for c in candidates:
        by_day.setdefault(c["date"], []).append(c)

    for day in sorted(by_day):
        day_capital = equity if account["compound"] else float(account["capital"])
        risk_amount = day_capital * account["risk_per_trade_pct"] / 100
        loss_limit = day_capital * limits["daily_loss_limit_pct"] / 100
        accepted = []

        for c in by_day[day]:
            if len(accepted) >= limits["max_trades_per_day"]:
                break
            t = c["trade"]
            realised = sum(a["net_pnl"] for a in accepted if a["exit_ts"] <= t.entry_ts)
            if realised <= -loss_limit:
                break
            margin_in_use = sum(a["margin"] for a in accepted if a["exit_ts"] > t.entry_ts)
            free_margin = day_capital + min(realised, 0) - margin_in_use
            qty = min(
                math.floor(risk_amount / t.stop_distance),
                math.floor(max(free_margin, 0) * account["max_leverage"] / t.entry),
            )
            if qty < 1:
                continue

            entry_value, exit_value = t.entry * qty, t.exit * qty
            buy_value, sell_value = (entry_value, exit_value) if t.side == 1 else (exit_value, entry_value)
            charges = intraday_charges(buy_value, sell_value, costs)
            gross = (t.exit - t.entry) * t.side * qty
            risk = t.stop_distance * qty
            accepted.append({
                "date": day,
                "symbol": c["symbol"],
                "side": "long" if t.side == 1 else "short",
                "signal_time": t.signal_ts.strftime("%H:%M"),
                "entry_ts": t.entry_ts,
                "exit_ts": t.exit_ts,
                "entry_time": t.entry_ts.strftime("%H:%M"),
                "exit_time": t.exit_ts.strftime("%H:%M"),
                "qty": qty,
                "entry": round(t.entry, 2),
                "stop": t.stop,
                "target": t.target,
                "exit": round(t.exit, 2),
                "reason": t.reason,
                "position_value": round(entry_value, 2),
                "margin": entry_value / account["max_leverage"],
                "risk": round(risk, 2),
                "gross_pnl": round(gross, 2),
                **{k: round(getattr(charges, k), 2) for k in CHARGE_COLUMNS},
                "charges": round(charges.total, 2),
                "net_pnl": round(gross - charges.total, 2),
                "gross_r": round(gross / risk, 3),
                "net_r": round((gross - charges.total) / risk, 3),
            })

        equity += sum(a["net_pnl"] for a in accepted)
        rows.extend(accepted)

    trades = pd.DataFrame(rows)
    if not trades.empty:
        trades = trades.drop(columns=["entry_ts", "exit_ts", "margin"])
    return trades


def daily_table(trades: pd.DataFrame, trading_days: list, capital: float) -> pd.DataFrame:
    daily = pd.DataFrame({"date": trading_days})
    if not trades.empty:
        agg = trades.groupby("date").agg(
            trades=("net_pnl", "size"),
            gross_pnl=("gross_pnl", "sum"),
            charges=("charges", "sum"),
            net_pnl=("net_pnl", "sum"),
        ).reset_index()
        daily = daily.merge(agg, on="date", how="left")
    for col in ["trades", "gross_pnl", "charges", "net_pnl"]:
        if col not in daily:
            daily[col] = 0.0
    daily = daily.fillna(0)
    daily["trades"] = daily["trades"].astype(int)
    daily["equity"] = capital + daily["net_pnl"].cumsum()
    daily["drawdown"] = daily["equity"] - daily["equity"].cummax().clip(lower=capital)
    return daily.round(2)


TRADING_DAYS_PER_MONTH = 21


def monthly_table(daily: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    fixed = cfg["fixed_costs"]["kite_connect_monthly"] + cfg["fixed_costs"]["server_monthly"]
    month = pd.to_datetime(daily["date"]).dt.to_period("M").astype(str)
    monthly = daily.groupby(month).agg(
        trading_days=("date", "size"),
        trades=("trades", "sum"),
        gross_pnl=("gross_pnl", "sum"),
        charges=("charges", "sum"),
        net_pnl=("net_pnl", "sum"),
    )
    # Months only partly covered by the data get a prorated share of the fixed costs.
    coverage = (monthly["trading_days"] / TRADING_DAYS_PER_MONTH).clip(upper=1)
    monthly["fixed_costs"] = fixed * coverage
    monthly["net_after_fixed"] = monthly["net_pnl"] - monthly["fixed_costs"]
    monthly.index.name = "month"
    return monthly.reset_index().round(2)


def print_report(cfg: dict, trades: pd.DataFrame, daily: pd.DataFrame, monthly: pd.DataFrame) -> None:
    capital = cfg["account"]["capital"]
    line = "-" * 60
    print(line)
    print(f"Period            {daily['date'].min()} to {daily['date'].max()}  ({len(daily)} trading days)")
    print(f"Starting capital  ₹{capital:,.0f}")
    if trades.empty:
        print("No trades. Check the data, or loosen the filters in config/orb.toml.")
        print(line)
        return

    wins = trades[trades["net_pnl"] > 0]
    losses = trades[trades["net_pnl"] <= 0]
    gross_profit = wins["net_pnl"].sum()
    gross_loss = -losses["net_pnl"].sum()
    traded = daily[daily["trades"] > 0]
    net = trades["net_pnl"].sum()
    fixed = monthly["fixed_costs"].sum()
    after_fixed = net - fixed
    tax = max(after_fixed, 0) * cfg["tax"]["rate_pct"] / 100

    print(line)
    print(f"Trades            {len(trades)}  on {len(traded)} days  "
          f"({(trades['side'] == 'long').sum()} long, {(trades['side'] == 'short').sum()} short)")
    print(f"Win rate          {len(wins) / len(trades):.1%} (after charges)")
    print(f"Average win       ₹{wins['net_pnl'].mean() if len(wins) else 0:,.2f}")
    print(f"Average loss      ₹{losses['net_pnl'].mean() if len(losses) else 0:,.2f}")
    print(f"Per trade         ₹{trades['gross_pnl'].mean():,.2f} before charges, "
          f"₹{trades['net_pnl'].mean():,.2f} after")
    print(f"Per trade in R    {trades['gross_r'].mean():.3f} before charges, {trades['net_r'].mean():.3f} after")
    print(f"Profit factor     {gross_profit / gross_loss if gross_loss else float('inf'):.2f} (after charges)")
    print("Exit reasons      " + ", ".join(f"{k} {v}" for k, v in trades["reason"].value_counts().items()))
    print(line)
    print(f"Gross P&L         ₹{trades['gross_pnl'].sum():,.2f}")
    for col in CHARGE_COLUMNS:
        print(f"  {col:<15} -₹{trades[col].sum():,.2f}")
    print(f"Charges total     -₹{trades['charges'].sum():,.2f}")
    print(f"Net P&L           ₹{net:,.2f}")
    print(f"Fixed costs       -₹{fixed:,.2f} (Kite Connect + server, prorated by trading days)")
    print(f"Net after fixed   ₹{after_fixed:,.2f}")
    print(f"Income tax est.   -₹{tax:,.2f} ({cfg['tax']['rate_pct']}% of a positive result)")
    print(f"Kept after tax    ₹{after_fixed - tax:,.2f}  ({(after_fixed - tax) / capital:.1%} of capital)")
    print(line)
    print(f"Per trading day   avg ₹{daily['net_pnl'].mean():,.2f}, median ₹{daily['net_pnl'].median():,.2f}")
    print(f"Days with trades  {(traded['net_pnl'] > 0).mean():.1%} green, "
          f"best ₹{traded['net_pnl'].max():,.2f}, worst ₹{traded['net_pnl'].min():,.2f}")
    print(f"Max drawdown      ₹{daily['drawdown'].min():,.2f}")
    print(line)
    print(monthly.to_string(index=False))
    print(line)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=ORB_CONFIG)
    parser.add_argument("--data", default=ORB_DATA_DIR)
    parser.add_argument("--out", default=ORB_REPORT_DIR)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    args = parser.parse_args()

    cfg = load_config(args.config)
    candidates, trading_days = generate_candidates(cfg, Path(args.data), args.start, args.end)
    if not trading_days:
        raise SystemExit(f"No candle data found in {args.data}/. Run `python -m data_handlers.history` first.")

    trades = simulate(cfg, candidates)
    daily = daily_table(trades, trading_days, cfg["account"]["capital"])
    monthly = monthly_table(daily, cfg)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out / "trades.csv", index=False)
    daily.to_csv(out / "daily.csv", index=False)
    monthly.to_csv(out / "monthly.csv", index=False)

    print_report(cfg, trades, daily, monthly)
    print(f"Wrote {out}/trades.csv, daily.csv, monthly.csv")


if __name__ == "__main__":
    main()
