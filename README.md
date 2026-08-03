# project-tradingbot

A personal algorithmic trading system for Indian stock markets, built on the Zerodha Kite Connect API.

This repo showcases the core platform I use for live and backtested trading: brokerage integration, market data pipelines, technical indicators, strategy scaffolding, and a multi-timeframe backtesting engine.

> Proprietary strategies, tuned parameters, and production configuration are kept private. The same goes for operational logs—order logs, tick data, instrument dumps, and backtest outputs are part of my day-to-day workflow but are not committed here.

## What's here

- **Brokerage client** — Kite Connect session management, OHLC fetch, live streaming, order placement
- **Data handlers** — Price and order logging infrastructure
- **Indicators** — Extensible technical indicator framework (MACD included)
- **Strategies** — Sample MACD strategy for backtesting (production strategies withheld)
- **Backtesting** — Multi-timeframe engine with signal generation and trade reporting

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
