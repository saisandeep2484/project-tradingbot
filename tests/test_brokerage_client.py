"""Tests for BrokerageClient's order, history and tick-logging code, with Kite calls faked.

Run from the repo root: python -m unittest discover -s tests
"""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kiteconnect import KiteConnect  # type: ignore
from kiteconnect import exceptions as kite_exceptions  # type: ignore

from core import brokerage_client
from core.brokerage_client import BrokerageClient, date_chunks
from core.session import load_access_token, parse_request_token, save_session
from data_handlers.order_logger import OrderLogger
from data_handlers.history import candles_frame


def make_client(tmp: Path) -> BrokerageClient:
    """A BrokerageClient with a fake Kite session, skipping the login in __init__."""
    client = BrokerageClient.__new__(BrokerageClient)
    client.data_dir = tmp
    client.kitesession = mock.Mock(spec=KiteConnect)
    client.kitesession.access_token = "token"
    for name in ["VARIETY_REGULAR", "ORDER_TYPE_MARKET", "PRODUCT_MIS", "VALIDITY_DAY",
                 "TRANSACTION_TYPE_BUY", "TRANSACTION_TYPE_SELL"]:
        setattr(client.kitesession, name, getattr(KiteConnect, name))
    client._last_logged_tick = {}
    client.instrument_dfs = {}
    client.order_logger = OrderLogger(str(tmp / "order_log.jsonl"))
    client._active_websockets = []
    client._tick_files = {}
    client._last_historical_request = 0.0
    return client


class DateChunkTests(unittest.TestCase):
    def test_a_year_of_minute_data_is_split_into_30_day_requests(self):
        chunks = date_chunks(dt.date(2025, 12, 10), dt.date(2026, 12, 24), "minute")
        self.assertEqual(len(chunks), 13)
        self.assertEqual(chunks[0], (dt.datetime(2025, 12, 10), dt.datetime(2026, 1, 8, 23, 59, 59)))
        self.assertEqual(chunks[-1][1], dt.datetime(2026, 12, 24, 23, 59, 59))
        for (_, end), (start, _) in zip(chunks, chunks[1:]):
            self.assertEqual(start, end + dt.timedelta(seconds=1))  # no gaps, no overlap
        self.assertTrue(all((end - start).days < 30 for start, end in chunks))


class HistoryTests(unittest.TestCase):
    def test_fetch_candles_retries_rate_limits_and_joins_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp))
            client.kitesession.historical_data.side_effect = [
                [{"date": 1}],
                kite_exceptions.NetworkException("Too many requests", code=429),
                [{"date": 2}],
            ]
            with mock.patch.object(brokerage_client.time, "sleep"):
                candles = client.fetch_candles(123, "minute", dt.date(2026, 1, 1), dt.date(2026, 2, 15))
            self.assertEqual(candles, [{"date": 1}, {"date": 2}])
            self.assertEqual(client.kitesession.historical_data.call_count, 3)

    def test_fetch_candles_raises_when_retries_run_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp))
            client.kitesession.historical_data.side_effect = kite_exceptions.NetworkException("down", code=502)
            with mock.patch.object(brokerage_client.time, "sleep"), self.assertRaises(kite_exceptions.NetworkException):
                client.fetch_candles(123, "minute", dt.date(2026, 1, 1), dt.date(2026, 1, 5), retries=3)

    def test_candles_frame_uses_backtest_columns(self):
        df = candles_frame([
            {"date": "2026-01-02 09:16:00+05:30", "open": 2, "high": 2, "low": 2, "close": 2, "volume": 5},
            {"date": "2026-01-02 09:15:00+05:30", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 5},
            {"date": "2026-01-02 09:15:00+05:30", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 5},
        ])
        self.assertEqual(list(df.columns), ["ts", "open", "high", "low", "close", "volume"])
        self.assertEqual(df["open"].tolist(), [1, 2])


class OrderTests(unittest.TestCase):
    def test_market_order_sends_variety_and_market_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp))
            client.kitesession.place_order.return_value = "151220000000000"
            order_id = client.place_intraday_order("SBIN", "NSE", "BUY", 10)
            self.assertEqual(order_id, "151220000000000")
            kwargs = client.kitesession.place_order.call_args.kwargs
            self.assertEqual(kwargs["variety"], "regular")
            self.assertEqual(kwargs["order_type"], "MARKET")
            self.assertEqual(kwargs["product"], "MIS")
            self.assertEqual(kwargs["market_protection"], -1)

    def test_invalid_market_protection_is_rejected_before_sending(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp))
            with self.assertRaises(ValueError):
                client.place_intraday_order("SBIN", "NSE", "BUY", 10, market_protection=0)
            client.kitesession.place_order.assert_not_called()

    def test_bracket_orders_are_gone(self):
        self.assertFalse(hasattr(BrokerageClient, "place_intraday_bracket_order"))


class TickStreamTests(unittest.TestCase):
    def test_ticks_are_written_after_the_stream_starts(self):
        class FakeTicker:
            def __init__(self, api_key, access_token):
                pass

            def connect(self, threaded=False):
                pass

            def close(self):
                pass

        tick = {"instrument_token": 1, "last_price": 100.5,
                "exchange_timestamp": dt.datetime(2026, 12, 24, 9, 15, 3), "ohlc": {}}
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp))
            with mock.patch.object(brokerage_client, "KiteTicker", FakeTicker):
                kws = client.start_live_data_stream(1, "NSE", "SBIN", mock.Mock())
            kws.on_ticks(kws, [tick])
            kws.on_ticks(kws, [tick])
            client.cleanup()
            lines = next(Path(tmp).glob("ticker_data_*.csv")).read_text().splitlines()
            self.assertEqual(len(lines), 3)  # header + 2 ticks
            self.assertIn("100.5", lines[1])


class SessionTests(unittest.TestCase):
    def test_request_token_from_redirect_url_or_raw_value(self):
        url = "http://127.0.0.1:8000/?action=login&type=login&status=success&request_token=abc123"
        self.assertEqual(parse_request_token(url), "abc123")
        self.assertEqual(parse_request_token("abc123"), "abc123")

    def test_saved_session_round_trip_and_key_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".kite_session.json"
            save_session({"api_key": "key1", "access_token": "tok", "user_id": "AB1234",
                          "login_time": dt.datetime(2026, 12, 24, 8, 30)}, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(path.read_text())["login_time"], "2026-12-24 08:30:00")
            self.assertEqual(load_access_token(path, api_key="key1"), "tok")
            with self.assertRaises(RuntimeError):
                load_access_token(path, api_key="other")


if __name__ == "__main__":
    unittest.main()
