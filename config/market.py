"""NSE session times and the loader for the ORB strategy settings in config/orb.toml."""

import tomllib
from pathlib import Path

MARKET_OPEN_MINUTE = 9 * 60 + 15
MARKET_CLOSE_MINUTE = 15 * 60 + 30
SESSION_MINUTES = MARKET_CLOSE_MINUTE - MARKET_OPEN_MINUTE

ROOT = Path(__file__).resolve().parents[1]
ORB_CONFIG = ROOT / "config" / "orb.toml"
ORB_DATA_DIR = ROOT / "stock_data" / "minute"        # one candle CSV per symbol
ORB_REPORT_DIR = ROOT / "backtesting" / "report_dump" / "orb"


def load_config(path: str | Path = ORB_CONFIG) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def minutes_after_open(hhmm: str) -> int:
    """Convert an "HH:MM" clock time to minutes after the 9:15 AM open."""
    hours, minutes = (int(part) for part in hhmm.split(":"))
    return hours * 60 + minutes - MARKET_OPEN_MINUTE
