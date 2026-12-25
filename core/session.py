"""Daily Kite Connect login.

Access tokens expire at 6 AM the next day, so run this once each trading morning:

    python -m core.session

The token is saved to .kite_session.json (readable only by you, and git-ignored) and
reused by BrokerageClient for the rest of the day.
"""

import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from kiteconnect import KiteConnect  # type: ignore

from config.settings import API_KEY, API_SECRET, SESSION_FILE, validate_credentials


def parse_request_token(value: str) -> str:
    """Accept either the full redirect URL or just the request_token value."""
    return parse_qs(urlparse(value).query).get("request_token", [value])[0]


def save_session(data: dict, path: Path = SESSION_FILE) -> None:
    session = {
        "api_key": data["api_key"],
        "access_token": data["access_token"],
        "user_id": data.get("user_id"),
        "login_time": str(data.get("login_time")),
    }
    path.write_text(json.dumps(session, indent=2))
    os.chmod(path, 0o600)


def load_access_token(path: Path = SESSION_FILE, api_key: str = API_KEY) -> str:
    if not path.exists():
        raise RuntimeError("No Kite session found. Run `python -m core.session` to log in.")
    session = json.loads(path.read_text())
    if session.get("api_key") != api_key:
        raise RuntimeError("Saved session is for a different API key. Run `python -m core.session` again.")
    return session["access_token"]


def login() -> dict:
    validate_credentials()
    kite = KiteConnect(api_key=API_KEY)
    print("1. Open this URL and log in with your Zerodha ID, password and 2FA:\n")
    print("   " + kite.login_url())
    print("\n2. Kite then redirects to your app's redirect URL.")
    print("   Paste that full URL (or just the request_token value) below.\n")
    request_token = parse_request_token(input("> ").strip())
    data = kite.generate_session(request_token, api_secret=API_SECRET)
    save_session({**data, "api_key": API_KEY})
    print(f"\nLogged in as {data.get('user_id')}. Session saved to {SESSION_FILE.name} (valid until 6 AM).")
    return data


if __name__ == "__main__":
    login()
