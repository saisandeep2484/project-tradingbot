# project-tradingbot

A personal algorithmic trading system for Indian stock markets, built on the Zerodha Kite Connect API.

This repo showcases the core platform I use for live and backtested trading: brokerage integration, market data pipelines, technical indicators, strategy scaffolding, and backtesting engines.

> Production configuration and operational logs (order logs, tick data, instrument dumps, and backtest outputs) are not committed here.

## What's here

- **Brokerage client** — Kite Connect session management, chunked historical data, live streaming, order placement
- **Data handlers** — Price and order logging, and a downloader for a year of 1-minute candles
- **Indicators** — Extensible technical indicator framework (MACD included)
- **Strategies** — Sample MACD strategy, and an intraday Opening Range Breakout (ORB) strategy
- **Backtesting** — Multi-timeframe MACD engine, and an ORB portfolio backtest that applies Zerodha's intraday charges

## Setup

Needs Python 3.11 or later and a Kite Connect subscription (₹500/month, which includes historical data).

1. Clone the repository
2. Copy `.env.example` to `.env` and add your Kite Connect API key and secret
3. Install dependencies:

```bash
pip install -r requirements.txt
```

4. Log in. Kite tokens expire at 6 AM, so do this once each trading day:

```bash
python -m core.session
```

5. Run the bot:

```bash
python main.py
```

6. Run the MACD backtests:

```bash
python -m backtesting.backtest_engine
```

Run everything from the repo root.

## ORB backtest

```bash
python -m data_handlers.history          # about a year of 1-minute candles for the symbols in config/orb.toml
python -m backtesting.orb_backtest       # or --start 2026-01-01 --end 2026-08-31
```

Results go to `backtesting/report_dump/orb/`: every trade with its charges, P&L per day, and P&L per month.

The rules, all set in `config/orb.toml`:

- The opening range is the high and low from 9:15 to 9:30. A stock is skipped for the day if the range is under 0.4% or over 1.0%.
- Go long when a 1-minute candle closes above the range, above VWAP, on at least 1.5x the usual volume for that minute. Shorts are the mirror image.
- Enter with a limit order one tick beyond the signal close. Stop at the range midpoint, target at 2x the risk, exit after 20 minutes otherwise.
- At most 3 trades a day, no new entries after 11:00 or after a 2% daily loss. Risk 1% of capital per trade, within 5x margin.

Fills lean pessimistic: a candle that touches both the stop and the target counts as a loss, targets fill only if price trades through them, and other exits pay a tick of slippage.

## Tests

```bash
python -m unittest discover -s tests
```

## Notes

- A registered static IP is only needed to place orders. Data and backtests work from any IP.
- Kite rejects API market orders without market protection, so `place_intraday_order` sends `market_protection=-1` (automatic).
- Zerodha has disabled bracket orders since March 2020, so stops and targets have to be placed as separate orders.

## Project structure

```
├── main.py                    # Live trading entry point
├── config/settings.py         # Environment-based configuration
├── config/orb.toml            # ORB strategy, risk and charge settings
├── core/session.py            # Daily Kite login
├── core/brokerage_client.py   # Kite Connect client
├── data_handlers/             # Price and order logging, candle downloads
├── strategies/                # MACD and ORB strategies
├── indicators/                # Technical indicators
├── backtesting/               # MACD engine, ORB backtest, charge model
├── tests/                     # Unit tests
└── examples/                  # Usage examples
```
