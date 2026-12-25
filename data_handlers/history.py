"""Download candles for the ORB symbols in config/orb.toml, one CSV per symbol.

    python -m core.session            # once per day
    python -m data_handlers.history   # about a year of 1-minute candles

A year of minute candles for 10 symbols is about 130 requests and takes a minute or two.
"""

import argparse
import datetime as dt
import json
from pathlib import Path

import pandas as pd  # type: ignore

from config.market import ORB_CONFIG, ORB_DATA_DIR, load_config
from core.brokerage_client import CHUNK_DAYS, BrokerageClient

CANDLE_COLUMNS = ["ts", "open", "high", "low", "close", "volume"]


def nse_equities(instruments: pd.DataFrame, symbols: list[str]) -> dict[str, dict]:
    """Map each symbol to its NSE cash-market instrument token and tick size."""
    equities = instruments[(instruments["segment"] == "NSE") & (instruments["instrument_type"] == "EQ")]
    found = equities[equities["tradingsymbol"].isin(symbols)]
    return {
        row.tradingsymbol: {"instrument_token": int(row.instrument_token), "tick_size": float(row.tick_size)}
        for row in found.itertuples()
    }


def candles_frame(candles: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(candles).rename(columns={"date": "ts"})
    if df.empty:
        return pd.DataFrame(columns=CANDLE_COLUMNS)
    return df[CANDLE_COLUMNS].drop_duplicates("ts").sort_values("ts")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=ORB_CONFIG)
    parser.add_argument("--days", type=int, default=380, help="calendar days of history (default 380)")
    parser.add_argument("--interval", default="minute", choices=sorted(CHUNK_DAYS))
    parser.add_argument("--out", type=Path, default=ORB_DATA_DIR)
    args = parser.parse_args()

    symbols = load_config(args.config)["universe"]["symbols"]
    args.out.mkdir(parents=True, exist_ok=True)

    client = BrokerageClient()
    if not client.fetch_and_cache_instruments("NSE"):
        raise SystemExit("Could not download the NSE instrument list.")
    meta = nse_equities(client.instrument_dfs["NSE"], symbols)
    missing = sorted(set(symbols) - set(meta))
    if missing:
        print(f"Not found on NSE, skipping: {', '.join(missing)}")
    (args.out / "instruments.json").write_text(json.dumps(meta, indent=2))

    last_day = dt.date.today()
    first_day = last_day - dt.timedelta(days=args.days)
    for symbol, info in meta.items():
        candles = client.fetch_candles(info["instrument_token"], args.interval, first_day, last_day)
        df = candles_frame(candles)
        df.to_csv(args.out / f"{symbol}.csv", index=False)
        days = pd.to_datetime(df["ts"]).dt.date.nunique() if len(df) else 0
        print(f"{symbol:<12} {len(df):>7} candles, {days} trading days")


if __name__ == "__main__":
    main()
