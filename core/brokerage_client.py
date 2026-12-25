import datetime as dt
import pandas as pd  # type: ignore
import csv
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any
from pathlib import Path

import requests  # type: ignore

from data_handlers.order_logger import OrderLogger
from kiteconnect import KiteConnect, KiteTicker  # type: ignore
from kiteconnect import exceptions as kite_exceptions  # type: ignore
from config.settings import API_KEY, validate_credentials
from core.session import load_access_token

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Kite returns a limited date range per historical request (Zerodha staff quote 30 days
# for minute candles), so longer ranges are fetched in chunks of this many days.
CHUNK_DAYS = {
    "minute": 30, "3minute": 90, "5minute": 90, "10minute": 90,
    "15minute": 180, "30minute": 180, "60minute": 365, "day": 2000,
}
HISTORICAL_MIN_INTERVAL_S = 0.35  # Kite allows 3 historical requests per second


def date_chunks(first_day: dt.date, last_day: dt.date, interval: str) -> List[Tuple[datetime, datetime]]:
    """Split first_day..last_day (inclusive) into request-sized (from, to) pairs."""
    size = CHUNK_DAYS.get(interval, 30)
    chunks = []
    day = first_day
    while day <= last_day:
        last = min(day + dt.timedelta(days=size - 1), last_day)
        chunks.append((datetime.combine(day, dt.time.min), datetime.combine(last, dt.time(23, 59, 59))))
        day = last + dt.timedelta(days=1)
    return chunks

class BrokerageClient:
    """
    Handles KiteConnect brokerage operations including session management, 
    instrument data, ticker streaming, and order placement.
    """
    
    # Constants
    DATA_DUMP_DIR = Path("data_dump")
    TICKER_CSV_HEADERS = [
        "tradable", "mode", "instrument_token", "last_price", "last_traded_quantity",
        "average_traded_price", "volume_traded", "total_buy_quantity", "total_sell_quantity",
        "ohlc_open", "ohlc_high", "ohlc_low", "ohlc_close", "change",
        "last_trade_time", "oi", "oi_day_high", "oi_day_low", "exchange_timestamp"
    ]
    
    def __init__(self, data_dir: Optional[str] = None):
        """
        Initialize the BrokerageClient.
        
        Args:
            data_dir: Optional custom data directory path
        """
        self.data_dir = Path(data_dir) if data_dir else self.DATA_DUMP_DIR
        self.data_dir.mkdir(exist_ok=True)

        validate_credentials()
        
        self.kitesession: Optional[KiteConnect] = None
        self._last_logged_tick: Dict[Tuple[str, str], Tuple[pd.Timestamp, float]] = {}
        self.instrument_dfs: Dict[str, pd.DataFrame] = {}
        self.order_logger = OrderLogger(str(self.data_dir / "order_log.jsonl"))
        self._active_websockets: List[KiteTicker] = []
        self._tick_files: Dict[Path, Tuple[Any, Any]] = {}
        self._last_historical_request = 0.0
        
        self._initialize_session()

    # Public methods (alphabetically ordered)
    
    def cleanup(self) -> None:
        """Clean up resources and close connections."""
        logger.info("Cleaning up BrokerageClient resources")
        
        # Close all active websockets
        for kws in self._active_websockets:
            try:
                kws.close()
            except Exception as e:
                logger.warning("Error closing websocket: %s", e)
        
        self._active_websockets.clear()

        for handle, _ in self._tick_files.values():
            handle.close()
        self._tick_files.clear()
        logger.info("Cleanup completed")

    def fetch_and_cache_instruments(self, exchange: str) -> bool:
        """
        Fetch and cache instrument data for the given exchange.
        
        Args:
            exchange: Exchange name (e.g., 'NSE', 'BSE')
            
        Returns:
            bool: True if successful, False otherwise
        """
        if not self.is_session_active():
            logger.error("Cannot fetch instruments - session not active")
            return False
            
        try:
            logger.info("Fetching instruments for exchange: %s", exchange)
            instrument_dump = self.kitesession.instruments(exchange)
            instrument_df = pd.DataFrame(instrument_dump)
            
            if instrument_df.empty:
                logger.warning("No instruments found for exchange: %s", exchange)
                return False
                
            self.instrument_dfs[exchange] = instrument_df

            filename = self.data_dir / f"{exchange}_Instruments.csv"
            instrument_df.to_csv(filename, index=False, mode='w')

            logger.info("Cached %d instruments for %s to %s", len(instrument_df), exchange, filename)
            return True
            
        except Exception as e:
            logger.error("Failed to fetch instruments for %s: %s", exchange, e)
            return False

    def fetch_candles(self, instrument_token: int, interval: str, first_day: dt.date,
                      last_day: dt.date, retries: int = 5) -> List[Dict[str, Any]]:
        """
        Fetch candles for any date range, in request-sized chunks.

        Stays under Kite's 3 requests per second and retries rate-limit, server and
        network errors. Raises if a chunk still fails, so a gap in the data is never silent.

        Args:
            instrument_token: Instrument token
            interval: Candle interval, e.g. 'minute', '5minute', 'day'
            first_day: First calendar day to fetch
            last_day: Last calendar day to fetch (inclusive)
            retries: Attempts per chunk

        Returns:
            List of candle dicts with date, open, high, low, close, volume
        """
        if not self.is_session_active():
            raise ConnectionError("Active session required to fetch candles")

        candles: List[Dict[str, Any]] = []
        for start, end in date_chunks(first_day, last_day, interval):
            candles.extend(self._historical_with_retry(instrument_token, start, end, interval, retries))
        return candles

    def fetch_ohlc(self, symbol: str, exchange: str, interval: str, duration: int) -> pd.DataFrame:
        """
        Fetch OHLC data for the given symbol and interval.

        Args:
            symbol: Trading symbol
            exchange: Exchange name (e.g., 'NSE', 'BSE')
            interval: Data interval, e.g. '5minute', 'day'
            duration: Number of past days to fetch

        Returns:
            pd.DataFrame: OHLC data indexed by date, empty if failed
            
        Raises:
            ValueError: If instrument token not found or invalid parameters
        """
        if not self.is_session_active():
            raise ConnectionError("Active session required to fetch OHLC data")
            
        if duration <= 0:
            raise ValueError(f"Duration must be positive, got: {duration}")
            
        instrument_token = self.get_instrument_token(symbol, exchange)
        if instrument_token == -1:
            raise ValueError(f"Instrument token for '{symbol}' not found in exchange '{exchange}'")

        from_date = dt.date.today() - dt.timedelta(days=duration)
        to_date = dt.date.today()

        try:
            logger.info("Fetching OHLC data for %s:%s from %s to %s (%s interval)", 
                       exchange, symbol, from_date, to_date, interval)
            
            raw_data = self.fetch_candles(instrument_token, interval, from_date, to_date)
            
            if not raw_data:
                logger.warning("No OHLC data returned for %s:%s", exchange, symbol)
                return pd.DataFrame()
                
            df = pd.DataFrame(raw_data)
            df.set_index("date", inplace=True)
            
            logger.info("Retrieved %d OHLC records for %s:%s", len(df), exchange, symbol)
            return df
            
        except Exception as e:
            logger.error("Failed to fetch OHLC for %s:%s - %s", exchange, symbol, e)
            return pd.DataFrame()

    def get_instrument_token(self, symbol: str, exchange: str) -> int:
        """
        Get the instrument token for a symbol from cached instrument data.
        
        Args:
            symbol: Trading symbol
            exchange: Exchange name
            
        Returns:
            int: Instrument token, or -1 if not found
            
        Raises:
            ValueError: If instrument data not loaded for exchange
        """
        if exchange not in self.instrument_dfs:
            raise ValueError(f"Instrument data for exchange '{exchange}' not loaded. "
                           f"Call fetch_and_cache_instruments() first.")

        instrument_df = self.instrument_dfs[exchange]
        try:
            matching_instruments = instrument_df[instrument_df.tradingsymbol == symbol]
            if matching_instruments.empty:
                logger.warning("No instrument found for symbol %s on %s", symbol, exchange)
                return -1
                
            token = matching_instruments.instrument_token.iloc[0]
            logger.debug("Found token %d for %s:%s", token, exchange, symbol)
            return int(token)
            
        except Exception as e:
            logger.error("Error fetching token for %s:%s - %s", exchange, symbol, e)
            return -1

    def is_session_active(self) -> bool:
        """
        Check that a session with an access token exists.

        This makes no API call. The token is verified once at startup, lasts until 6 AM,
        and an expired token raises a TokenException on the next request.
        """
        return bool(self.kitesession and self.kitesession.access_token)

    def place_intraday_order(self, tradingsymbol: str, exchange: str, transaction_type: str, quantity: int,
                             market_protection: float = -1) -> Optional[str]:
        """
        Places a market intraday order (MIS product) on the specified exchange.

        Kite rejects API market orders without market protection, and turns protected
        market orders into limit orders at the protection price. Zerodha has disabled
        bracket orders since March 2020, so stops and targets are separate orders.

        Args:
            tradingsymbol: Trading symbol of the instrument, e.g., "RELIANCE"
            exchange: Exchange name, e.g., "NSE"
            transaction_type: Either "BUY" or "SELL"
            quantity: Number of shares or lots to trade
            market_protection: -1 for Kite's automatic protection, or a percentage above 0 and up to 100

        Returns:
            Order ID if placed successfully, None otherwise
            
        Raises:
            ConnectionError: If session is not active
            ValueError: If invalid parameters provided
        """
        if not self.is_session_active():
            raise ConnectionError("Active session required to place orders")
            
        # Validate inputs
        if transaction_type.upper() not in ["BUY", "SELL"]:
            raise ValueError(f"Invalid transaction type: {transaction_type}. Must be 'BUY' or 'SELL'")
            
        if quantity <= 0:
            raise ValueError(f"Quantity must be positive, got: {quantity}")
            
        if market_protection != -1 and not 0 < market_protection <= 100:
            raise ValueError(f"market_protection must be -1 or above 0 and up to 100, got: {market_protection}")

        try:
            logger.info("Placing intraday market order: %s %d %s on %s", 
                       transaction_type, quantity, tradingsymbol, exchange)
            
            # Place a market order with intraday margin product (MIS)
            order_id = self.kitesession.place_order(
                variety=self.kitesession.VARIETY_REGULAR,
                tradingsymbol=tradingsymbol,
                exchange=exchange,
                transaction_type=getattr(self.kitesession, f"TRANSACTION_TYPE_{transaction_type.upper()}"),
                quantity=quantity,
                order_type=self.kitesession.ORDER_TYPE_MARKET,
                product=self.kitesession.PRODUCT_MIS,
                validity=self.kitesession.VALIDITY_DAY,
                market_protection=market_protection
            )
            
            logger.info("Order placed successfully. Order ID: %s", order_id)

            # Log order details
            self.order_logger.log_order({
                "order_type": "intraday_market",
                "order_id": order_id,
                "tradingsymbol": tradingsymbol,
                "exchange": exchange,
                "transaction_type": transaction_type,
                "quantity": quantity,
                "market_protection": market_protection
            })
            return order_id
            
        except Exception as e:
            logger.error("Failed to place intraday order for %s:%s - %s", exchange, tradingsymbol, e)
            return None

    def start_live_data_stream(self, instrument_token: int, exchange: str, symbol: str, price_logger) -> KiteTicker:
        """
        Start live data streaming for a given instrument.
        
        Args:
            instrument_token: Instrument token for the symbol
            exchange: Exchange name (e.g., 'NSE', 'BSE')
            symbol: Trading symbol
            price_logger: Price logger instance
            
        Returns:
            KiteTicker instance
            
        Raises:
            ConnectionError: If session is not active
            ValueError: If invalid parameters provided
        """
        if not self.is_session_active():
            raise ConnectionError("Active session required before starting data stream")
        
        if not instrument_token or instrument_token <= 0:
            raise ValueError(f"Invalid instrument token: {instrument_token}")
            
        file_path = self.data_dir / f"ticker_data_{datetime.now().strftime('%Y%m%d')}.csv"
        
        try:
            kws = KiteTicker(API_KEY, self.kitesession.access_token)
            self._active_websockets.append(kws)

            # The file stays open for as long as ticks arrive; cleanup() closes it.
            handle, writer = self._open_tick_file(file_path)

            def on_ticks(ws, ticks):
                logger.debug("Received %d ticks", len(ticks))
                for tick in ticks:
                    if self._validate_tick_data(tick):
                        self._write_full_tick_to_csv(writer, tick)
                        self._update_price_logger(tick, exchange, symbol, price_logger)
                    else:
                        logger.warning("Invalid tick data received: %s", tick)
                handle.flush()

            def on_connect(ws, response):
                logger.info("WebSocket connected for %s:%s", exchange, symbol)
                ws.subscribe([instrument_token])
                ws.set_mode(ws.MODE_FULL, [instrument_token])

            def on_close(ws, code, reason):
                logger.info("WebSocket closed for %s:%s - Code: %s, Reason: %s", 
                          exchange, symbol, code, reason)
                if kws in self._active_websockets:
                    self._active_websockets.remove(kws)

            def on_error(ws, code, reason):
                logger.error("WebSocket error for %s:%s - Code: %s, Reason: %s", 
                           exchange, symbol, code, reason)

            kws.on_ticks = on_ticks
            kws.on_connect = on_connect
            kws.on_close = on_close
            kws.on_error = on_error

            kws.connect(threaded=True)
            return kws
                
        except Exception as e:
            logger.error("Failed to start live data stream for %s:%s - %s", exchange, symbol, e)
            raise

    # Private methods (alphabetically ordered)
    
    def _historical_with_retry(self, instrument_token: int, start: datetime, end: datetime,
                               interval: str, retries: int) -> List[Dict[str, Any]]:
        """One throttled historical request, retried with backoff on rate-limit and network errors."""
        for attempt in range(retries):
            wait = HISTORICAL_MIN_INTERVAL_S - (time.monotonic() - self._last_historical_request)
            if wait > 0:
                time.sleep(wait)
            self._last_historical_request = time.monotonic()
            try:
                return self.kitesession.historical_data(instrument_token, start, end, interval)
            except (kite_exceptions.NetworkException, requests.exceptions.RequestException) as e:
                if attempt == retries - 1:
                    raise
                logger.warning("Historical request failed (%s), retrying in %ds", e, 2 ** attempt)
                time.sleep(2 ** attempt)
        return []

    def _initialize_session(self) -> None:
        """Attach the access token saved by `python -m core.session` and check it once."""
        try:
            self.kitesession = KiteConnect(api_key=API_KEY)
            self.kitesession.set_access_token(load_access_token())
            profile = self.kitesession.profile()
            logger.info("KiteConnect session active for %s.", profile.get("user_id"))
            
        except Exception as e:
            logger.error("Failed to create KiteConnect session: %s", e)
            raise ConnectionError(
                f"Failed to initialize brokerage session: {e}. "
                "Run `python -m core.session` to log in for today."
            ) from e

    def _open_tick_file(self, file_path: Path) -> Tuple[Any, Any]:
        """Open (or reuse) the day's tick CSV in append mode, so a restart keeps earlier ticks."""
        if file_path in self._tick_files:
            return self._tick_files[file_path]
        new_file = not file_path.exists() or file_path.stat().st_size == 0
        handle = open(file_path, mode="a", newline="", encoding="utf-8")
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(self.TICKER_CSV_HEADERS)
        self._tick_files[file_path] = (handle, writer)
        return handle, writer

    def _update_price_logger(self, tick: Dict[str, Any], exchange: str, symbol: str, price_logger) -> None:
        """Update price logger with tick data, aggregating by minute."""
        last_price = tick.get("last_price")
        timestamp = tick.get("exchange_timestamp")
        
        if last_price is None or timestamp is None:
            logger.debug("Skipping price logger update - missing price or timestamp")
            return
            
        try:
            dt_obj = pd.to_datetime(timestamp)
            dt_minute = dt_obj.replace(second=0, microsecond=0)
            key = (exchange, symbol)
            
            if key not in self._last_logged_tick:
                self._last_logged_tick[key] = (dt_minute, last_price)
                return
                
            last_logged_minute, last_logged_price = self._last_logged_tick[key]
            
            if dt_minute == last_logged_minute:
                # Update price for the same minute
                self._last_logged_tick[key] = (dt_minute, last_price)
            else:
                # New minute - log the previous minute's data
                price_logger.append_live_price(
                    exchange=exchange,
                    symbol=symbol,
                    last_price=last_logged_price,
                    timestamp=last_logged_minute
                )
                self._last_logged_tick[key] = (dt_minute, last_price)
                
        except Exception as e:
            logger.error("Failed to update price logger for %s:%s - %s", exchange, symbol, e)

    def _validate_tick_data(self, tick: Dict[str, Any]) -> bool:
        """Validate tick data before processing."""
        required_fields = ['instrument_token', 'last_price', 'exchange_timestamp']
        return all(field in tick and tick[field] is not None for field in required_fields)

    def _write_full_tick_to_csv(self, writer: csv.writer, tick: Dict[str, Any]) -> None:
        """Write tick data to CSV file."""
        try:
            ohlc = tick.get("ohlc", {})
            writer.writerow([
                tick.get("tradable"),
                tick.get("mode"),
                tick.get("instrument_token"),
                tick.get("last_price"),
                tick.get("last_traded_quantity"),
                tick.get("average_traded_price"),
                tick.get("volume_traded"),
                tick.get("total_buy_quantity"),
                tick.get("total_sell_quantity"),
                ohlc.get("open"),
                ohlc.get("high"),
                ohlc.get("low"),
                ohlc.get("close"),
                tick.get("change"),
                tick.get("last_trade_time"),
                tick.get("oi"),
                tick.get("oi_day_high"),
                tick.get("oi_day_low"),
                tick.get("exchange_timestamp")
            ])
        except Exception as e:
            logger.error("Failed to write tick to CSV: %s", e)

    # Special methods
    
    def __del__(self):
        """Destructor to ensure cleanup."""
        try:
            self.cleanup()
        except Exception:
            pass  # Ignore errors during cleanup in destructor