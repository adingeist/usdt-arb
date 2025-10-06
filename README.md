
# USDT Arbitrage Starter

A practical, production-minded **USDT cross-exchange arbitrage** starter with:

- **Click CLI** (`scan`, `stats`, `dashboard`)
- **Dry-run with fee + slippage simulation**
- **Live execution** with **realized fills/fees** capture
- **FastAPI dashboard** with auto-refreshing matplotlib charts
- CSV **ledger** suitable for record-keeping & taxes

> ⚠️ **Risk & Compliance**: Crypto trading is risky. Use `DRY_RUN=true` until you fully test.
> Ensure your activity is allowed on chosen venues for your jurisdiction.
>
> **US Users**: This starter uses exchanges available in the US: Kraken, OKX, Coinbase, Gemini, KuCoin, Huobi, Gate, MEXC.
> Binance and Bybit are not available in the US due to regulatory restrictions.

---

## Quick Start (using `uv`)

Install [

```bash
# Install uv if needed: https://docs.astral.sh/uv/getting-started/installation/
# macOS/Linux: curl -LsSf https://astral.sh/uv/install.sh | sh
# Windows (PowerShell): iwr https://astral.sh/uv/install.ps1 -UseBasicParsing | iex

uv venv
uv pip install -r requirements.txt
cp .env.example .env
# put your API keys in .env; keep DRY_RUN=true to paper-trade
```

### Paper-trade scanner (runs until Ctrl+C)

**Default (balanced):**

```bash
uv run python -m arbbot.cli scan   --pairs BTC/USDT,ETH/USDT   --exchanges kraken,okx   --min-edge-bps 12   --loop-seconds 2   --ledger ledger/trades.csv
```

**High-frequency (many opportunities):**

```bash
uv run python -m arbbot.cli scan   --pairs BTC/USDT,ETH/USDT   --exchanges kraken,okx   --min-edge-bps 5    --loop-seconds 1   --ledger ledger/trades.csv
```

**Conservative (fewer, higher-profit opportunities):**

```bash
uv run python -m arbbot.cli scan   --pairs BTC/USDT,ETH/USDT   --exchanges kraken,okx   --min-edge-bps 25   --loop-seconds 5   --ledger ledger/trades.csv
```

**Stablecoin Peg Hunting (single-exchange opportunities):**

```bash
uv run python -m arbbot.cli scan   --pairs BTC/USDT,ETH/USDT   --exchanges kraken,okx   --min-edge-bps 25   --stablecoin-hunt   --stablecoin-threshold 50   --ledger ledger/trades.csv
```

### Dashboard

```bash
uv run python -m arbbot.cli dashboard --ledger ledger/trades.csv --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000/
```

### Stats

```bash
uv run python -m arbbot.cli stats --ledger ledger/trades.csv --since 2025-08-01T00:00:00Z
# or
uv run python -m arbbot.stats --ledger ledger/trades.csv
```

---

## Environment

**Note**: For US users, exchanges available include: Kraken, OKX, Coinbase, Gemini, KuCoin, Huobi, Gate, MEXC.
Binance and Bybit are restricted in the US due to regulatory compliance.

`.env` example:

```
# General
DRY_RUN=true
LOG_LEVEL=INFO
SLIPPAGE_BPS=5         # safety cushion for fills (bps)
MAX_QUOTE_USDT=100     # notional per trade for dry-run & initial sizing

# Kraken
KRAKEN_API_KEY=
KRAKEN_API_SECRET=

# OKX
OKX_API_KEY=
OKX_API_SECRET=
OKX_PASSWORD=


```

---

## Threshold Guidelines

Based on historical market data, here's how different minimum edge thresholds affect opportunity frequency:

| **Min Edge** | **Price Ratio Range** | **Occurrence** | **Typical Use Case** |
|--------------|----------------------|----------------|---------------------|
| **1 bps**    | 0.9999 to 1.0001    | Very High      | High-frequency, tight spreads |
| **5 bps**    | 0.9995 to 1.0005    | High           | Frequent opportunities, low profit |
| **12 bps**   | 0.9988 to 1.0012    | Moderate       | Balanced frequency/profit (default) |
| **25 bps**   | 0.9975 to 1.0025    | Low            | Less frequent, better profit margins |
| **50 bps**   | 0.9950 to 1.0050    | Very Low       | Rare, high-profit opportunities |
| **100 bps**  | 0.9900 to 1.0100    | Extremely Low  | Market inefficiencies/disruptions |

**Key Considerations:**

- **Lower thresholds (1-12 bps)**: More opportunities but smaller profits, higher transaction cost impact
- **Higher thresholds (25-100 bps)**: Fewer opportunities but larger profits, better risk/reward ratio
- **Market efficiency**: Highly liquid pairs (BTC/USDT, ETH/USDT) typically have tighter spreads
- **Volatility periods**: Higher thresholds may trigger more during market stress

---

## What the CLI does

### `scan`

**Cross-Exchange Arbitrage:**

- Loads markets and estimates **taker fees** per venue.
- Polls best bid/ask concurrently and computes **net edge** = gross bps − fees bps − slippage bps.
- If edge ≥ threshold:
  - **Dry-run**: simulates fills & per-leg taker fees; logs **estimated** PnL.
  - **Live** (`--place-orders` with `DRY_RUN=false`): places **simultaneous market orders** on both venues; then records **realized** fills, fees, and PnL.

**Stablecoin Peg Hunting (NEW!):**

- Monitors **USDC, USDT, DAI, BUSD, TUSD** pairs on individual exchanges
- Detects when stablecoins trade above/below their $1.00 USD peg
- Configurable threshold (default: 50 bps = 0.5%)
- Perfect for single-exchange mean reversion strategies
- Lower fees than cross-exchange arbitrage
- **USDT hunting**: Most valuable since you're already trading USDT pairs!

Sizing: uses a cap (`MAX_QUOTE_USDT`) and checks balances on both venues; conservative haircut; respects precision.

### `stats`

- Summarizes **estimated** and **realized** PnL, fees, win-rate.
- Breakdowns by *symbol* and *venue pair*.

### `dashboard`

- Live **summary** (totals, win rate).
- Charts (PNG):
  - Cumulative net
  - Net by symbol
  - Net by venue pair
  - Net edge histogram
- Prefers **realized PnL** for live trades; falls back to estimated for dry-runs.

---

## Ledger Columns

`ledger/trades.csv` is append-only and includes:

- Common: `ts, mode, symbol, buy_exchange, sell_exchange, buy_ask, sell_bid, gross_bps, taker_bps_buy, taker_bps_sell, slip_bps, net_bps, notional_quote`
- **Estimated** (dry-run or precheck): `est_fill_buy, est_fill_sell, est_buy_fee_quote, est_sell_fee_quote, est_total_fees_quote, est_gross_profit_quote, est_profit_quote`
- **Realized** (live): `real_filled_base, real_fill_buy, real_fill_sell, real_buy_fee_quote, real_sell_fee_quote, real_total_fees_quote, real_profit_quote`
- IDs: `order_id_buy, order_id_sell`

> Fees in non-base/quote assets are ignored in conversion for now.

---

## Notes & Roadmap

- Use **pre-funded** balances on both venues. Avoid transfers during trades.
- Consider cheap networks (e.g., TRON USDT) for manual rebalancing; always test small first.
- Possible next features: native WS data, auto-rebalancer, export pack.

---

## Using poethepoet (script runner)

Install dependencies once:

```bash
uv pip install -r requirements.txt
```

Available tasks:

```bash
poe setup      # create venv + install deps via uv
poe scan       # run paper-trading scanner (Ctrl+C to stop)
poe dashboard  # launch FastAPI dashboard at http://127.0.0.1:8000/
poe stats      # compute performance from ledger
poe lint       # ruff check
poe fmt        # black format
poe test       # pytest
```
