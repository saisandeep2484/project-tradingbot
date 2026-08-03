"""Load configuration from environment variables."""

import os

API_KEY = os.environ.get("KITE_API_KEY", "")
API_SECRET = os.environ.get("KITE_API_SECRET", "")
REQUEST_TOKEN = os.environ.get("KITE_REQUEST_TOKEN", "")
EXCHANGES = os.environ.get("KITE_EXCHANGES", "NSE,BSE").split(",")
INTRADAY_TARGET_STOCK = os.environ.get("KITE_INTRADAY_TARGET_STOCK", "NSE:ITI")


def validate_credentials() -> None:
    missing = [
        name
        for name, value in [
            ("KITE_API_KEY", API_KEY),
            ("KITE_API_SECRET", API_SECRET),
            ("KITE_REQUEST_TOKEN", REQUEST_TOKEN),
        ]
        if not value
    ]
    if missing:
        raise RuntimeError(
            "Missing required environment variables: "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in your Kite Connect credentials."
        )
