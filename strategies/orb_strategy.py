"""Opening Range Breakout signal and per-trade fill simulation on 1-minute bars.

Fill rules are deliberately conservative:
- Entry is a limit order one tick beyond the signal candle's close, placed for the next
  candle only. If that candle never trades at the limit, the order is cancelled.
- On the entry candle only the stop is checked, never the target.
- If a candle touches both the stop and the target, the trade is counted as stopped.
- The target is a limit order and fills only if price trades a tick through it.
- Stop, time and square-off exits pay slippage.
"""

import math
from dataclasses import dataclass

import pandas as pd

from config.market import minutes_after_open


@dataclass
class Trade:
    side: int  # +1 long, -1 short
    signal_ts: pd.Timestamp
    entry_ts: pd.Timestamp
    entry: float
    stop: float
    target: float
    exit_ts: pd.Timestamp
    exit: float
    reason: str

    @property
    def stop_distance(self) -> float:
        return abs(self.entry - self.stop)


def round_to_tick(price: float, tick: float) -> float:
    return round(round(price / tick) * tick, 2)


def find_trade(day: pd.DataFrame, params: dict, execution: dict, tick: float) -> Trade | None:
    """Return the first filled ORB trade for one symbol on one day, or None."""
    or_minutes = params["opening_range_minutes"]
    minute = day["minute"].to_numpy()
    opening = minute < or_minutes
    if opening.sum() < or_minutes:
        return None

    high = day["high"].to_numpy(dtype=float)
    low = day["low"].to_numpy(dtype=float)
    open_ = day["open"].to_numpy(dtype=float)
    close = day["close"].to_numpy(dtype=float)
    vwap = day["vwap"].to_numpy(dtype=float)
    rel_volume = day["rel_volume"].to_numpy(dtype=float)
    ts = day["ts"].tolist()

    range_high = high[opening].max()
    range_low = low[opening].min()
    midpoint = (range_high + range_low) / 2
    range_pct = (range_high - range_low) / midpoint * 100
    if not params["min_range_pct"] <= range_pct <= params["max_range_pct"]:
        return None

    last_entry = minutes_after_open(params["last_entry_time"])
    square_off = minutes_after_open(params["square_off_time"])
    stop = round_to_tick(midpoint, tick)
    offset = execution["entry_offset_ticks"] * tick

    for i in range(len(day) - 1):
        if minute[i] < or_minutes:
            continue
        if minute[i] + 1 > last_entry:
            break

        volume_ok = params["rel_volume_min"] <= 0 or (
            not math.isnan(rel_volume[i]) and rel_volume[i] >= params["rel_volume_min"]
        )
        if not volume_ok:
            continue

        side = 0
        if close[i] > range_high and (not params["require_vwap"] or close[i] > vwap[i]):
            side = 1
        elif params["allow_short"] and close[i] < range_low and (
            not params["require_vwap"] or close[i] < vwap[i]
        ):
            side = -1
        if side == 0:
            continue

        stop_pct = (close[i] - stop) * side / close[i] * 100
        if not params["min_stop_pct"] <= stop_pct <= params["max_stop_pct"]:
            continue

        j = i + 1
        limit = round_to_tick(close[i] + side * offset, tick)
        fill = _limit_fill(side, limit, open_[j], high[j], low[j])
        if fill is None:
            continue

        stop_distance = (fill - stop) * side
        if stop_distance <= 0:
            continue
        target = round_to_tick(fill + side * params["reward_risk"] * stop_distance, tick)
        exit_ts, exit_price, reason = _simulate_exit(
            side, j, fill, stop, target, minute, open_, high, low, close, ts,
            tick, execution["slippage_ticks"] * tick,
            params["time_exit_minutes"], square_off,
        )
        return Trade(side, ts[i], ts[j], fill, stop, target, exit_ts, exit_price, reason)
    return None


def _limit_fill(side: int, limit: float, open_: float, high: float, low: float) -> float | None:
    if side == 1:
        if open_ <= limit:
            return open_
        return limit if low <= limit else None
    if open_ >= limit:
        return open_
    return limit if high >= limit else None


def _simulate_exit(side, j, entry, stop, target, minute, open_, high, low, close, ts,
                   tick, slippage, time_exit_minutes, square_off):
    entry_minute = minute[j]
    for k in range(j, len(minute)):
        if k > j and _crossed(side, open_[k], stop):
            return ts[k], open_[k] - side * slippage, "stop"
        if _crossed(side, low[k] if side == 1 else high[k], stop):
            return ts[k], stop - side * slippage, "stop"
        if k > j:
            if _beyond(side, open_[k], target):
                return ts[k], open_[k], "target"
            if _beyond(side, high[k] if side == 1 else low[k], target + side * tick):
                return ts[k], target, "target"
        elapsed = minute[k] + 1 - entry_minute
        if minute[k] + 1 >= square_off:
            return ts[k], close[k] - side * slippage, "square_off"
        if elapsed >= time_exit_minutes:
            return ts[k], close[k] - side * slippage, "time"
    last = len(minute) - 1
    return ts[last], close[last] - side * slippage, "square_off"


def _crossed(side: int, price: float, stop: float) -> bool:
    return price <= stop if side == 1 else price >= stop


def _beyond(side: int, price: float, level: float) -> bool:
    return price >= level if side == 1 else price <= level


def trades_for_symbol(df: pd.DataFrame, params: dict, execution: dict, tick: float) -> list[tuple]:
    results = []
    for date, day in df.groupby("date", sort=True):
        trade = find_trade(day.reset_index(drop=True), params, execution, tick)
        if trade is not None:
            results.append((date, trade))
    return results
