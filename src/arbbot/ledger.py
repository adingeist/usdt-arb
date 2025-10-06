
import csv
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_LEDGER = Path(os.getenv("ARB_LEDGER_PATH", "ledger/trades.csv"))

@dataclass
class TradeRecord:
    ts: str
    mode: str           # 'dry' or 'live'
    symbol: str
    buy_exchange: str
    sell_exchange: str
    buy_ask: float
    sell_bid: float
    gross_bps: float
    taker_bps_buy: float
    taker_bps_sell: float
    slip_bps: float
    net_bps: float
    notional_quote: float
    # Estimated execution details
    est_fill_buy: float
    est_fill_sell: float
    est_buy_fee_quote: float
    est_sell_fee_quote: float
    est_total_fees_quote: float
    est_gross_profit_quote: float
    est_profit_quote: float
    # Realized (live-only)
    real_filled_base: float = 0.0
    real_fill_buy: float = 0.0
    real_fill_sell: float = 0.0
    real_buy_fee_quote: float = 0.0
    real_sell_fee_quote: float = 0.0
    real_total_fees_quote: float = 0.0
    real_profit_quote: float = 0.0
    order_id_buy: Optional[str] = ""
    order_id_sell: Optional[str] = ""

def ensure_header(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.stat().st_size == 0:
        with path.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "ts","mode","symbol","buy_exchange","sell_exchange",
                "buy_ask","sell_bid","gross_bps","taker_bps_buy","taker_bps_sell","slip_bps","net_bps",
                "notional_quote","est_fill_buy","est_fill_sell",
                "est_buy_fee_quote","est_sell_fee_quote","est_total_fees_quote",
                "est_gross_profit_quote","est_profit_quote",
                "real_filled_base","real_fill_buy","real_fill_sell",
                "real_buy_fee_quote","real_sell_fee_quote","real_total_fees_quote","real_profit_quote",
                "order_id_buy","order_id_sell"
            ])

def write_record(rec: TradeRecord, path: Path = DEFAULT_LEDGER):
    ensure_header(path)
    with path.open("a", newline="") as f:
        import math
        def fmt(x, n):
            try:
                return f"{float(x):.{n}f}"
            except:
                return str(x)
        w = csv.writer(f)
        w.writerow([
            rec.ts, rec.mode, rec.symbol, rec.buy_exchange, rec.sell_exchange,
            fmt(rec.buy_ask,10), fmt(rec.sell_bid,10),
            fmt(rec.gross_bps,4), fmt(rec.taker_bps_buy,4), fmt(rec.taker_bps_sell,4), fmt(rec.slip_bps,4),
            fmt(rec.net_bps,4), fmt(rec.notional_quote,2),
            fmt(rec.est_fill_buy,10), fmt(rec.est_fill_sell,10),
            fmt(rec.est_buy_fee_quote,6), fmt(rec.est_sell_fee_quote,6), fmt(rec.est_total_fees_quote,6),
            fmt(rec.est_gross_profit_quote,6), fmt(rec.est_profit_quote,6),
            fmt(rec.real_filled_base,8), fmt(rec.real_fill_buy,10), fmt(rec.real_fill_sell,10),
            fmt(rec.real_buy_fee_quote,6), fmt(rec.real_sell_fee_quote,6), fmt(rec.real_total_fees_quote,6), fmt(rec.real_profit_quote,6),
            rec.order_id_buy or "", rec.order_id_sell or ""
        ])

def now_ts() -> str:
    return datetime.now(timezone.utc).isoformat()
