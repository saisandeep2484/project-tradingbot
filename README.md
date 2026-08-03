# project-tradingbot

A personal algorithmic trading project for Indian stock markets using the Zerodha Kite Connect API.

> **Note:** This is a personal project. Proprietary trading strategies and production configuration are intentionally kept private and are not included in this repository.

## What's public

This repo includes the core infrastructure: brokerage client, market data logging, technical indicators, a sample MACD strategy for backtesting, and a multi-timeframe backtesting engine. Live strategy logic and tuned parameters used in production are withheld.

## Setup

1. Clone the repository
2. Copy `.env.example` to `.env` and add your Kite Connect credentials
3. Install dependencies:

```bash
pip install -r requirements.txt
```

4. Run the bot:

```bash
python main.py
```

5. Run backtests:

```bash
python backtesting/backtest_engine.py
```

## Environment variables

| Variable | Description |
|----------|-------------|
| `KITE_API_KEY` | Kite Connect API key |
| `KITE_API_SECRET` | Kite Connect API secret |
| `KITE_REQUEST_TOKEN` | Session request token |
| `KITE_EXCHANGES` | Comma-separated exchanges (default: `NSE,BSE`) |
| `KITE_INTRADAY_TARGET_STOCK` | Target stock as `EXCHANGE:SYMBOL` (default: `NSE:ITI`) |

Never commit `.env` or real credentials to git.

## Project structure

```
├── main.py                  # Live trading entry point
├── config/settings.py       # Environment-based configuration
├── core/brokerage_client.py # Kite Connect client
├── data_handlers/           # Price and order logging
├── strategies/              # Strategy implementations (sample only)
├── indicators/              # Technical indicators
├── backtesting/             # Backtesting engine
└── examples/                # Usage examples
```

## Disclaimer

For educational and personal use only. Not financial advice. Trading involves risk of loss. Past backtest performance does not guarantee future results.
