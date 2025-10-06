
import csv
from collections import defaultdict
from pathlib import Path
import click

from .ledger import DEFAULT_LEDGER

def read_records(path: Path):
    if not path.exists():
        return []
    out = []
    with path.open() as f:
        r = csv.DictReader(f)
        for row in r:
            out.append(row)
    return out

def f(x, d=0.0):
    try:
        return float(x)
    except:
        return d

@click.command()
@click.option("--ledger", type=click.Path(path_type=Path), default=DEFAULT_LEDGER, help="Path to trades CSV")
@click.option("--since", type=str, default=None, help="ISO timestamp lower bound (inclusive)")
@click.option("--symbol", type=str, default=None, help="Filter to one symbol (e.g., BTC/USDT)")
def main(ledger: Path, since: str, symbol: str):
    rows = read_records(ledger)
    if since:
        rows = [r for r in rows if r["ts"] >= since]
    if symbol:
        rows = [r for r in rows if r["symbol"] == symbol]

    total = len(rows)
    if total == 0:
        click.echo("No trades in ledger for given filters.")
        return

    tot_gross_est = tot_fees_est = tot_net_est = 0.0
    tot_net_real = 0.0
    wins = 0

    by_symbol = defaultdict(lambda: {"n":0, "net_est":0.0, "gross_est":0.0, "fees_est":0.0, "net_real":0.0, "avg_net_bps":0.0})
    by_pair = defaultdict(lambda: {"n":0, "net_est":0.0, "gross_est":0.0, "fees_est":0.0, "net_real":0.0})

    for r in rows:
        net_bps = f(r.get("net_bps"))
        gross_est = f(r.get("est_gross_profit_quote"))
        fees_est  = f(r.get("est_total_fees_quote"))
        net_est   = f(r.get("est_profit_quote"))
        net_real  = f(r.get("real_profit_quote"))

        tot_gross_est += gross_est
        tot_fees_est  += fees_est
        tot_net_est   += net_est
        tot_net_real  += net_real
        if net_bps > 0:
            wins += 1

        sym = r["symbol"]
        by_symbol[sym]["n"] += 1
        by_symbol[sym]["net_est"] += net_est
        by_symbol[sym]["gross_est"] += gross_est
        by_symbol[sym]["fees_est"] += fees_est
        by_symbol[sym]["net_real"] += net_real
        by_symbol[sym]["avg_net_bps"] += net_bps

        pair = (r["buy_exchange"], r["sell_exchange"])
        by_pair[pair]["n"] += 1
        by_pair[pair]["net_est"] += net_est
        by_pair[pair]["gross_est"] += gross_est
        by_pair[pair]["fees_est"] += fees_est
        by_pair[pair]["net_real"] += net_real

    click.echo(f"Rows: {total}")
    click.echo(f"Est Gross Profit (quote): {tot_gross_est:.2f}")
    click.echo(f"Est Fees (quote): {tot_fees_est:.2f}")
    click.echo(f"Est Net Profit (quote): {tot_net_est:.2f}")
    click.echo(f"Realized Net Profit (quote): {tot_net_real:.2f}")
    click.echo(f"Win rate (net_bps>0): {wins/total*100:.2f}%")

    click.echo("\nBy symbol:")
    for sym, agg in by_symbol.items():
        avg_bps = agg["avg_net_bps"]/max(agg["n"],1)
        click.echo(f"  {sym}: n={agg['n']} net_est={agg['net_est']:.2f} gross_est={agg['gross_est']:.2f} fees_est={agg['fees_est']:.2f} net_real={agg['net_real']:.2f} avg_net_bps={avg_bps:.2f}")

    click.echo("\nBy venue pair:")
    for pair, agg in by_pair.items():
        click.echo(f"  {pair[0]} -> {pair[1]}: n={agg['n']} net_est={agg['net_est']:.2f} gross_est={agg['gross_est']:.2f} fees_est={agg['fees_est']:.2f} net_real={agg['net_real']:.2f}")

if __name__ == "__main__":
    main()
