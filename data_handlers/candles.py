"""Load saved 1-minute candles and add the intraday features the ORB strategy uses."""

import numpy as np
import pandas as pd

from config.market import MARKET_OPEN_MINUTE, SESSION_MINUTES

IST = "Asia/Kolkata"


def load_candles(path) -> pd.DataFrame:
    """Load a candle CSV (ts, open, high, low, close, volume) and keep regular-session bars."""
    df = pd.read_csv(path)
    ts = pd.to_datetime(df["ts"], utc=True).dt.tz_convert(IST)
    df = df.assign(ts=ts).sort_values("ts").drop_duplicates("ts")
    minute = df["ts"].dt.hour * 60 + df["ts"].dt.minute - MARKET_OPEN_MINUTE
    df = df.assign(minute=minute, date=df["ts"].dt.date)
    df = df[(df["minute"] >= 0) & (df["minute"] < SESSION_MINUTES)]
    return df.reset_index(drop=True)


def add_features(df: pd.DataFrame, rel_volume_lookback_days: int) -> pd.DataFrame:
    """Add intraday VWAP and relative volume.

    Relative volume compares each bar with the average volume of the same minute
    over the previous N trading days, so the busy opening minutes are not compared
    with quiet mid-morning ones.
    """
    typical = (df["high"] + df["low"] + df["close"]) / 3
    cum_pv = (typical * df["volume"]).groupby(df["date"]).cumsum()
    cum_vol = df["volume"].groupby(df["date"]).cumsum()
    vwap = (cum_pv / cum_vol.replace(0, np.nan)).fillna(df["close"])

    by_minute = df.pivot_table(index="date", columns="minute", values="volume", aggfunc="sum")
    min_periods = max(3, rel_volume_lookback_days // 2)
    avg = by_minute.rolling(rel_volume_lookback_days, min_periods=min_periods).mean().shift(1)
    avg_long = avg.reset_index().melt(id_vars="date", var_name="minute", value_name="avg_volume")
    avg_long["minute"] = avg_long["minute"].astype(int)

    out = df.assign(vwap=vwap).merge(avg_long, on=["date", "minute"], how="left")
    rel = out["volume"] / out["avg_volume"].replace(0, np.nan)
    return out.assign(rel_volume=rel)
