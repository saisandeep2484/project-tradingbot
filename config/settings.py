"""Load configuration from environment variables, and from a .env file in the repo root if present."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSION_FILE = ROOT / ".kite_session.json"


def load_dotenv(path: Path) -> None:
    """Read KEY=VALUE lines into os.environ. Variables that are already set win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):]
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


load_dotenv(ROOT / ".env")

API_KEY = os.environ.get("KITE_API_KEY", "")
API_SECRET = os.environ.get("KITE_API_SECRET", "")
EXCHANGES = os.environ.get("KITE_EXCHANGES", "NSE,BSE").split(",")
INTRADAY_TARGET_STOCK = os.environ.get("KITE_INTRADAY_TARGET_STOCK", "NSE:ITI")


def validate_credentials() -> None:
    missing = [
        name
        for name, value in [
            ("KITE_API_KEY", API_KEY),
            ("KITE_API_SECRET", API_SECRET),
        ]
        if not value
    ]
    if missing:
        raise RuntimeError(
            "Missing required environment variables: "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in your Kite Connect credentials."
        )
