import asyncio
import os
from pathlib import Path

import ccxt.async_support as ccxt_async
import click
from dotenv import load_dotenv
from loguru import logger

from .config import load_settings
from .ledger import DEFAULT_LEDGER, TradeRecord, now_ts, write_record
from .strategy import Quote


def build_exchanges(names):
    clients = {}
    for n in names:
        cls = getattr(ccxt_async, n)
        params = {}
        key = os.getenv(f"{n.upper()}_API_KEY")
        secret = os.getenv(f"{n.upper()}_API_SECRET")
        password = os.getenv(f"{n.upper()}_PASSWORD")
        if key and secret:
            params["apiKey"] = key
            params["secret"] = secret
        if password:
            params["password"] = password
        ex = cls(params)
        clients[n] = ex
    return clients


async def load_all_markets(exchanges):
    for ex in exchanges.values():
        try:
            await ex.load_markets()
        except Exception as e:
            logger.warning("load_markets failed for {}: {}", ex.id, e)


def resolve_symbol(ex, base, quote):
    for symbol, m in ex.markets.items():
        if m.get("quote") == quote and (
            m.get("base") in (base, "XBT") or base in (m.get("base"), "XBT")
        ):
            return symbol
    return None


def exchange_symbol(ex, unified):
    if unified in ex.markets:
        return unified
    base, quote = unified.split("/")
    alt = resolve_symbol(ex, base, quote)
    return alt or unified


async def fetch_best_quotes(exchanges, pairs):
    results = {}
    for sym in pairs:
        results[sym] = {}
    tasks = []
    for name, ex in exchanges.items():
        for sym in pairs:
            symbol = exchange_symbol(ex, sym)

            async def get(name=name, ex=ex, symbol=symbol, unified=sym):
                try:
                    logger.debug(
                        "Fetching order book: {} {} (symbol: {})", name, unified, symbol
                    )
                    ob = await ex.fetch_order_book(symbol, limit=5)
                    if ob.get("bids") and ob.get("asks"):
                        bid = ob["bids"][0][0]
                        ask = ob["asks"][0][0]
                        logger.debug(
                            "{} {}: bid={:.8f}, ask={:.8f}", name, unified, bid, ask
                        )
                        return (unified, name, Quote(bid=bid, ask=ask))
                    else:
                        logger.debug("{} {}: No bids/asks found", name, unified)
                    return None
                except Exception as e:
                    logger.debug("{} {}: API request failed: {}", name, unified, e)
                    return None

            tasks.append(get())
    done = await asyncio.gather(*tasks, return_exceptions=True)
    for item in done:
        if not item or isinstance(item, Exception):
            continue
        unified, name, q = item
        results.setdefault(unified, {})[name] = q
    return results


async def check_stablecoin_peg_deviations(exchanges, threshold_bps):
    """Check for stablecoin peg deviations (USDC, USDT, DAI) on individual exchanges"""
    results = {}
    threshold_ratio = threshold_bps / 10000.0

    # Define stablecoin pairs to hunt for
    stablecoin_pairs = [
        # USDC pairs
        ("USDC/USDT", "USDC"),
        ("USDCUSDT", "USDC"),
        ("USDC-USDT", "USDC"),
        # USDT pairs (against USD or other stablecoins)
        ("USDT/USD", "USDT"),
        ("USDTUSD", "USDT"),
        ("USDT-USD", "USDT"),
        # DAI pairs
        ("DAI/USDT", "DAI"),
        ("DAIUSDT", "DAI"),
        ("DAI-USDT", "DAI"),
        ("DAI/USDC", "DAI"),
        ("DAIUSDC", "DAI"),
        ("DAI-USDC", "DAI"),
        # Additional stablecoin pairs
        ("BUSD/USDT", "BUSD"),
        ("BUSDUSDT", "BUSD"),
        ("BUSD-USDT", "BUSD"),
        ("TUSD/USDT", "TUSD"),
        ("TUSDUSDT", "TUSD"),
        ("TUSD-USDT", "TUSD"),
    ]

    for name, ex in exchanges.items():
        try:
            for symbol, stablecoin in stablecoin_pairs:
                try:
                    ob = await ex.fetch_order_book(symbol, limit=5)
                    if ob.get("bids") and ob.get("asks"):
                        bid = ob["bids"][0][0]
                        ask = ob["asks"][0][0]
                        mid_price = (bid + ask) / 2

                        # Calculate deviation from expected peg (1.0 for most pairs)
                        expected_peg = 1.0
                        deviation_bps = abs(mid_price - expected_peg) * 10000.0

                        if deviation_bps >= threshold_bps:
                            results[f"{name}_{stablecoin}"] = {
                                "exchange": name,
                                "stablecoin": stablecoin,
                                "symbol": symbol,
                                "bid": bid,
                                "ask": ask,
                                "mid_price": mid_price,
                                "deviation_bps": deviation_bps,
                                "direction": "ABOVE_PEG"
                                if mid_price > expected_peg
                                else "BELOW_PEG",
                                "expected_peg": expected_peg,
                            }
                            logger.info(
                                "🚨 {} PEG DEVIATION on {}: {} | mid={:.6f} | deviation={:.2f} bps | {}",
                                stablecoin,
                                name,
                                symbol,
                                mid_price,
                                deviation_bps,
                                "ABOVE_PEG"
                                if mid_price > expected_peg
                                else "BELOW_PEG",
                            )
                        else:
                            logger.debug(
                                "{} {}: mid={:.6f} | deviation={:.2f} bps (below threshold)",
                                stablecoin,
                                name,
                                mid_price,
                                deviation_bps,
                            )
                        break  # Found a working symbol for this exchange
                except Exception as e:
                    logger.debug(
                        "{} check failed for {} {}: {}", stablecoin, name, symbol, e
                    )
                    continue

        except Exception as e:
            logger.debug("Stablecoin peg check failed for {}: {}", name, e)
            continue

    return results


async def simulate_stablecoin_trade(
    deviation, exchanges, taker_fees, ledger, slippage_bps, settings
):
    """Simulate a stablecoin trade and record it in the ledger"""
    try:
        ex_name = deviation["exchange"]
        stablecoin = deviation["stablecoin"]
        symbol = deviation["symbol"]
        mid_price = deviation["mid_price"]
        deviation_bps = deviation["deviation_bps"]
        direction = deviation["direction"]

        # Get exchange and calculate fees
        ex = exchanges[ex_name]
        fee_rate = taker_fees.get(ex_name, 0.001)
        fee_bps = fee_rate * 10000.0

        # Calculate slippage (use environment default if not specified)
        slip = slippage_bps if slippage_bps is not None else settings.slippage_bps

        # Simulate trade execution
        if direction == "BELOW_PEG":
            # USDC below $1.00: BUY USDC, wait for return to peg
            action = "BUY"
            buy_price = mid_price * (1.0 + (slip / 10000.0) / 2.0)  # Add half slippage
            sell_price = 1.0  # Target return to peg
            gross_profit_bps = (1.0 / buy_price - 1.0) * 10000.0
        else:  # ABOVE_PEG
            # USDC above $1.00: SELL USDC, wait for return to peg
            action = "SELL"
            sell_price = mid_price * (
                1.0 - (slip / 10000.0) / 2.0
            )  # Subtract half slippage
            buy_price = 1.0  # Target return to peg
            gross_profit_bps = (sell_price / 1.0 - 1.0) * 10000.0

        # Calculate net profit after fees and slippage
        net_profit_bps = gross_profit_bps - fee_bps - slip

        # Trade sizing (use same logic as cross-exchange)
        max_notional = float(os.getenv("MAX_QUOTE_USDT", "100"))
        notional = max_notional

        if action == "BUY":
            est_base_amount = notional / buy_price
            est_proceeds_quote = est_base_amount * sell_price
            est_gross_profit_quote = est_proceeds_quote - notional
            est_buy_fee_quote = notional * fee_rate
            est_sell_fee_quote = est_proceeds_quote * fee_rate
        else:  # SELL
            est_base_amount = notional / buy_price
            est_proceeds_quote = notional
            est_gross_profit_quote = est_proceeds_quote - (est_base_amount * buy_price)
            est_buy_fee_quote = (est_base_amount * buy_price) * fee_rate
            est_sell_fee_quote = notional * fee_rate

        est_total_fees_quote = est_buy_fee_quote + est_sell_fee_quote
        est_profit_quote = est_gross_profit_quote - est_total_fees_quote

        # Log the simulated trade
        logger.info(
            "💰 STABLECOIN TRADE SIMULATION: {} {} {} | entry={:.6f} | target={:.6f} | gross={:.2f}bps | net={:.2f}bps | est_profit=${:.4f}",
            action,
            stablecoin,
            ex_name,
            buy_price,
            sell_price,
            gross_profit_bps,
            net_profit_bps,
            est_profit_quote,
        )

        # Create trade record for ledger
        from pathlib import Path

        from .ledger import TradeRecord, now_ts, write_record

        rec = TradeRecord(
            ts=now_ts(),
            mode="dry",  # Always dry run for stablecoin simulation
            symbol=f"{stablecoin}_PEG_TRADE",
            buy_exchange=ex_name if action == "BUY" else "TARGET_PEG",
            sell_exchange=ex_name if action == "SELL" else "TARGET_PEG",
            buy_ask=buy_price,
            sell_bid=sell_price,
            gross_bps=gross_profit_bps,
            taker_bps_buy=fee_bps,
            taker_bps_sell=fee_bps,
            slip_bps=slip,
            net_bps=net_profit_bps,
            notional_quote=notional,
            est_fill_buy=buy_price,
            est_fill_sell=sell_price,
            est_buy_fee_quote=est_buy_fee_quote,
            est_sell_fee_quote=est_sell_fee_quote,
            est_total_fees_quote=est_total_fees_quote,
            est_gross_profit_quote=est_gross_profit_quote,
            est_profit_quote=est_profit_quote,
            real_filled_base=0.0,  # No actual fills in simulation
            real_fill_buy=0.0,
            real_fill_sell=0.0,
            real_buy_fee_quote=0.0,
            real_sell_fee_quote=0.0,
            real_total_fees_quote=0.0,
            real_profit_quote=0.0,
            order_id_buy="",
            order_id_sell="",
        )

        # Write to ledger
        write_record(rec, Path(ledger))
        logger.info(
            "📝 STABLECOIN TRADE RECORDED: {} {} {} | deviation={:.2f}bps | est_profit=${:.4f}",
            action,
            stablecoin,
            ex_name,
            deviation_bps,
            est_profit_quote,
        )

    except Exception as e:
        logger.error("Failed to simulate stablecoin trade: {}", e)


async def fetch_taker_fees(exchanges):
    fees = {}
    for name, ex in exchanges.items():
        try:
            if (
                hasattr(ex, "fees")
                and ex.fees
                and "trading" in ex.fees
                and "taker" in ex.fees["trading"]
            ):
                fees[name] = float(ex.fees["trading"]["taker"])
            else:
                fees[name] = 0.001
        except Exception:
            fees[name] = 0.001
    return fees


async def fetch_balances(exchanges):
    bals = {}
    for name, ex in exchanges.items():
        try:
            bal = await ex.fetch_balance()
            bals[name] = bal
        except Exception as e:
            logger.warning("fetch_balance failed for {}: {}", name, e)
            bals[name] = {}
    return bals


def fee_to_quote(fee, price, base, quote):
    if not fee:
        return 0.0
    cur = fee.get("currency")
    cost = float(fee.get("cost", 0.0))
    if cost == 0.0:
        return 0.0
    if cur == quote:
        return cost
    if cur == base:
        return cost * price
    return 0.0


def sum_fees_to_quote(order, price, base, quote):
    total = 0.0
    if order is None:
        return 0.0
    if "fees" in order and isinstance(order["fees"], list):
        for f in order["fees"]:
            total += fee_to_quote(f, price, base, quote)
    elif "fee" in order and isinstance(order["fee"], dict):
        total += fee_to_quote(order["fee"], price, base, quote)
    return total


async def place_market_orders(buy_ex, sell_ex, buy_symbol, sell_symbol, amount_base):
    buy_coro = buy_ex.create_order(
        symbol=buy_symbol, type="market", side="buy", amount=amount_base
    )
    sell_coro = sell_ex.create_order(
        symbol=sell_symbol, type="market", side="sell", amount=amount_base
    )
    buy_res, sell_res = await asyncio.gather(
        buy_coro, sell_coro, return_exceptions=True
    )
    return buy_res, sell_res


async def await_fills(ex, order, symbol, tries=10, sleep=0.5):
    if isinstance(order, dict) and "id" in order:
        oid = order["id"]
    else:
        return order
    out = order
    for _ in range(tries):
        try:
            fresh = await ex.fetch_order(oid, symbol)
            out = fresh
            if fresh and fresh.get("status") in ("closed", "canceled"):
                break
        except Exception:
            pass
        await asyncio.sleep(sleep)
    return out


@click.group()
def cli():
    """USDT Arbitrage CLI"""


@cli.command("scan")
@click.option(
    "--pairs", default="BTC/USDT,ETH/USDT,SOL/USDT", help="Comma list symbols"
)
@click.option(
    "--exchanges",
    default="kraken,okx",
    help="Comma list exchanges (US-available: kraken,okx,coinbase,gemini,kucoin,huobi,gate,mexc)",
)
@click.option(
    "--min-edge-bps", type=float, default=10.0, help="Minimum net edge to log/act"
)
@click.option(
    "--slippage-bps",
    type=float,
    default=None,
    help="Slippage cushion bps (default from env)",
)
@click.option(
    "--place-orders",
    is_flag=True,
    default=False,
    help="Place live orders when DRY_RUN=false",
)
@click.option(
    "--loop-seconds", type=float, default=2.0, help="Polling interval seconds"
)
@click.option(
    "--ledger",
    type=click.Path(dir_okay=False, path_type=str),
    default=str(DEFAULT_LEDGER),
    help="CSV path for trades",
)
@click.option(
    "--stablecoin-hunt",
    is_flag=True,
    default=False,
    help="Hunt for stablecoin peg deviations (USDC, USDT, DAI) on individual exchanges",
)
@click.option(
    "--stablecoin-threshold",
    type=float,
    default=50.0,
    help="Stablecoin peg deviation threshold in bps (default: 50 bps = 0.5%)",
)
def scan(
    pairs,
    exchanges,
    min_edge_bps,
    slippage_bps,
    place_orders,
    loop_seconds,
    ledger,
    stablecoin_hunt,
    stablecoin_threshold,
):
    """Run arbitrage scanner until cancelled (Ctrl+C).

    - Dry-run: simulates fills & fees, logs estimated PnL.
    - Live: places market orders, records realized fills, fees, and PnL.
    """
    load_dotenv()
    settings = load_settings()
    # Configure loguru level
    logger.remove()
    logger.add(lambda msg: print(msg, end=""), level=settings.log_level)

    names = [x.strip() for x in exchanges.split(",")]
    syms = [x.strip() for x in pairs.split(",")]

    async def run():
        exs = build_exchanges(names)
        try:
            await load_all_markets(exs)
            taker_fees = await fetch_taker_fees(exs)
            logger.info("Taker fees est: {}", taker_fees)

            # Log startup settings
            logger.info("=" * 60)
            logger.info("ARBITRAGE SCANNER STARTED")
            logger.info("=" * 60)
            logger.info("Log level: {}", settings.log_level)
            logger.info("Exchanges: {}", ", ".join(names))
            logger.info("Pairs: {}", ", ".join(syms))
            # Calculate and show price ratio example for min edge
            min_edge_ratio = min_edge_bps / 10000.0  # Convert bps to decimal
            price_ratio_min = 1.0 - min_edge_ratio
            price_ratio_max = 1.0 + min_edge_ratio

            logger.info(
                "Min edge: {} bps (price ratio: {:.4f} to {:.4f})",
                min_edge_bps,
                price_ratio_min,
                price_ratio_max,
            )
            logger.info("Loop interval: {} seconds", loop_seconds)
            logger.info(
                "Mode: {}",
                "LIVE" if (place_orders and not settings.dry_run) else "DRY RUN",
            )
            logger.info("Ledger: {}", ledger)
            if stablecoin_hunt:
                logger.info(
                    "Stablecoin hunting: ENABLED (threshold: {} bps)",
                    stablecoin_threshold,
                )
            logger.info("=" * 60)
            logger.info("Searching for opportunities...")
            logger.info("=" * 60)

            while True:
                logger.debug("Starting new scan iteration...")

                # Check for stablecoin peg deviations if enabled
                if stablecoin_hunt:
                    stablecoin_deviations = await check_stablecoin_peg_deviations(
                        exs, stablecoin_threshold
                    )
                    if stablecoin_deviations:
                        logger.info(
                            "Found {} stablecoin peg deviations",
                            len(stablecoin_deviations),
                        )
                        for ex_name, deviation in stablecoin_deviations.items():
                            logger.info(
                                "🚨 {}: {} | mid={:.6f} | deviation={:.2f} bps | {}",
                                ex_name,
                                deviation["symbol"],
                                deviation["mid_price"],
                                deviation["deviation_bps"],
                                deviation["direction"],
                            )

                            # Simulate stablecoin trade and record in ledger
                            await simulate_stablecoin_trade(
                                deviation,
                                exs,
                                taker_fees,
                                ledger,
                                slippage_bps,
                                settings,
                            )

                quotes_map = await fetch_best_quotes(exs, syms)
                for sym, qmap in quotes_map.items():
                    if len(qmap) < 2:
                        continue
                    best = None
                    for bname, bq in qmap.items():
                        for sname, sq in qmap.items():
                            if bname == sname:
                                continue
                            slip = (
                                slippage_bps
                                if slippage_bps is not None
                                else settings.slippage_bps
                            )
                            gross = (sq.bid / bq.ask - 1.0) * 10000.0
                            feebps_buy = taker_fees.get(bname, 0.001) * 10000.0
                            feebps_sell = taker_fees.get(sname, 0.001) * 10000.0
                            net = gross - (feebps_buy + feebps_sell) - slip

                            # DEBUG: Log all opportunity calculations
                            logger.debug(
                                "{}: {}->{} | buy_ask={:.8f} sell_bid={:.8f} | gross={:.2f}bps fees={:.2f}+{:.2f}bps slip={:.2f}bps net={:.2f}bps",
                                sym,
                                bname,
                                sname,
                                bq.ask,
                                sq.bid,
                                gross,
                                feebps_buy,
                                feebps_sell,
                                slip,
                                net,
                            )

                            if best is None or net > best[3]:
                                best = (
                                    sym,
                                    bname,
                                    sname,
                                    net,
                                    bq.ask,
                                    sq.bid,
                                    gross,
                                    feebps_buy,
                                    feebps_sell,
                                    slip,
                                )
                    if not best:
                        continue

                    (
                        sym,
                        buy_ex_name,
                        sell_ex_name,
                        netbps,
                        buy_ask,
                        sell_bid,
                        grossbps,
                        feebps_buy,
                        feebps_sell,
                        slip,
                    ) = best
                    if netbps < min_edge_bps:
                        logger.debug(
                            "Opportunity below threshold: {} bps < {} bps",
                            netbps,
                            min_edge_bps,
                        )
                        continue

                    buy_ex = exs[buy_ex_name]
                    sell_ex = exs[sell_ex_name]
                    buy_symbol = exchange_symbol(buy_ex, sym)
                    sell_symbol = exchange_symbol(sell_ex, sym)
                    base, quote = sym.split("/")

                    mode = "live" if (place_orders and not settings.dry_run) else "dry"
                    max_notional = float(os.getenv("MAX_QUOTE_USDT", "100"))
                    slip_frac_half = (slip / 10000.0) / 2.0
                    est_fill_buy = buy_ask * (1.0 + slip_frac_half)
                    est_fill_sell = sell_bid * (1.0 - slip_frac_half)

                    notional = max_notional
                    est_base_amount = notional / est_fill_buy
                    est_proceeds_quote = est_base_amount * est_fill_sell
                    buy_fee_rate = taker_fees.get(buy_ex_name, 0.001)
                    sell_fee_rate = taker_fees.get(sell_ex_name, 0.001)
                    est_buy_fee_quote = notional * buy_fee_rate
                    est_sell_fee_quote = est_proceeds_quote * sell_fee_rate
                    est_total_fees_quote = est_buy_fee_quote + est_sell_fee_quote
                    est_gross_profit_quote = est_proceeds_quote - notional
                    est_profit_quote = est_gross_profit_quote - est_total_fees_quote

                    real_filled_base = real_fill_buy = real_fill_sell = 0.0
                    real_buy_fee_q = real_sell_fee_q = real_total_fees_q = (
                        real_profit_q
                    ) = 0.0
                    order_id_buy = order_id_sell = ""

                    if mode == "live":
                        bals = await fetch_balances(exs)
                        buy_quote_bal = float(
                            (bals.get(buy_ex_name, {}).get("free", {}) or {}).get(
                                quote, 0.0
                            )
                        )
                        sell_base_bal = float(
                            (bals.get(sell_ex_name, {}).get("free", {}) or {}).get(
                                base, 0.0
                            )
                        )
                        if buy_quote_bal <= 0 or sell_base_bal <= 0:
                            logger.warning(
                                "Insufficient balances (buy {} {}=:.2f, sell {} {}=:.6f)",
                                buy_ex_name,
                                quote,
                                buy_quote_bal,
                                sell_ex_name,
                                base,
                                sell_base_bal,
                            )
                        else:
                            target_base = (
                                min(
                                    sell_base_bal,
                                    buy_quote_bal / est_fill_buy,
                                    max_notional / est_fill_buy,
                                )
                                * 0.98
                            )
                            prec = (
                                buy_ex.markets.get(buy_symbol, {})
                                .get("precision", {})
                                .get("amount", 6)
                                or 6
                            )
                            factor = 10 ** int(prec)
                            target_base = int(target_base * factor) / factor
                            if target_base > 0:
                                try:
                                    buy_res, sell_res = await place_market_orders(
                                        buy_ex,
                                        sell_ex,
                                        buy_symbol,
                                        sell_symbol,
                                        target_base,
                                    )
                                    if isinstance(buy_res, dict) and "id" in buy_res:
                                        order_id_buy = buy_res["id"]
                                    if isinstance(sell_res, dict) and "id" in sell_res:
                                        order_id_sell = sell_res["id"]

                                    buy_res = await await_fills(
                                        buy_ex, buy_res, buy_symbol
                                    )
                                    sell_res = await await_fills(
                                        sell_ex, sell_res, sell_symbol
                                    )

                                    buy_avg = float(buy_res.get("average") or 0.0)
                                    sell_avg = float(sell_res.get("average") or 0.0)
                                    buy_filled = float(buy_res.get("filled") or 0.0)
                                    sell_filled = float(sell_res.get("filled") or 0.0)
                                    filled = min(buy_filled, sell_filled)
                                    real_filled_base = filled
                                    real_fill_buy = buy_avg
                                    real_fill_sell = sell_avg
                                    real_buy_fee_q = sum_fees_to_quote(
                                        buy_res, buy_avg, base, quote
                                    )
                                    real_sell_fee_q = sum_fees_to_quote(
                                        sell_res, sell_avg, base, quote
                                    )
                                    real_total_fees_q = real_buy_fee_q + real_sell_fee_q
                                    if filled > 0 and buy_avg > 0 and sell_avg > 0:
                                        proceeds = filled * sell_avg
                                        cost = filled * buy_avg
                                        real_profit_q = (
                                            proceeds - cost - real_total_fees_q
                                        )
                                    logger.info(
                                        "LIVE filled {:.8f} {} | buy_avg={:.4f} sell_avg={:.4f} pnl={:.4f} (fees={:.4f})",
                                        filled,
                                        base,
                                        buy_avg,
                                        sell_avg,
                                        real_profit_q,
                                        real_total_fees_q,
                                    )
                                except Exception as e:
                                    logger.error("Order placement failed: {}", e)

                    rec = TradeRecord(
                        ts=now_ts(),
                        mode=mode,
                        symbol=sym,
                        buy_exchange=buy_ex_name,
                        sell_exchange=sell_ex_name,
                        buy_ask=buy_ask,
                        sell_bid=sell_bid,
                        gross_bps=grossbps,
                        taker_bps_buy=feebps_buy,
                        taker_bps_sell=feebps_sell,
                        slip_bps=slip,
                        net_bps=netbps,
                        notional_quote=notional,
                        est_fill_buy=est_fill_buy,
                        est_fill_sell=est_fill_sell,
                        est_buy_fee_quote=est_buy_fee_quote,
                        est_sell_fee_quote=est_sell_fee_quote,
                        est_total_fees_quote=est_total_fees_quote,
                        est_gross_profit_quote=est_gross_profit_quote,
                        est_profit_quote=est_profit_quote,
                        real_filled_base=real_filled_base,
                        real_fill_buy=real_fill_buy,
                        real_fill_sell=real_fill_sell,
                        real_buy_fee_quote=real_buy_fee_q,
                        real_sell_fee_quote=real_sell_fee_q,
                        real_total_fees_quote=real_total_fees_q,
                        real_profit_quote=real_profit_q,
                        order_id_buy=order_id_buy,
                        order_id_sell=order_id_sell,
                    )
                    write_record(rec, Path(ledger))
                    logger.info(
                        "RECORDED {} edge {:.2f} bps on {} ({}->{}) est_net={:.4f} real_net={:.4f}",
                        mode.upper(),
                        netbps,
                        sym,
                        buy_ex_name,
                        sell_ex_name,
                        est_profit_quote,
                        real_profit_q,
                    )

                await asyncio.sleep(loop_seconds)
        finally:
            for ex in exs.values():
                try:
                    await ex.close()
                except Exception:
                    pass

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        click.echo("\nStopped by user. Ledger saved.")


@cli.command("stats")
@click.option(
    "--ledger",
    type=click.Path(path_type=str),
    default=str(DEFAULT_LEDGER),
    help="Path to trades CSV",
)
@click.option("--since", type=str, default=None, help="ISO timestamp lower bound")
@click.option("--symbol", type=str, default=None, help="Filter to one symbol")
def stats(ledger, since, symbol):
    import sys

    from .stats import main as stats_main

    sys.argv = (
        ["stats", "--ledger", ledger]
        + (["--since", since] if since else [])
        + (["--symbol", symbol] if symbol else [])
    )
    stats_main()


@cli.command("dashboard")
@click.option(
    "--ledger",
    type=click.Path(path_type=str),
    default=str(DEFAULT_LEDGER),
    help="Path to trades CSV",
)
@click.option("--host", type=str, default="127.0.0.1", help="Bind host")
@click.option("--port", type=int, default=8000, help="Bind port")
def dashboard(ledger, host, port):
    """Run a local dashboard (FastAPI) with charts and a live summary."""
    from .dashboard import run as run_dash

    run_dash(host=host, port=port, ledger=ledger)


if __name__ == "__main__":
    cli()
