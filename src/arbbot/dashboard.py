
from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse, Response, JSONResponse
from pathlib import Path
import os
import io
import pandas as pd
import matplotlib.pyplot as plt

DEFAULT_LEDGER = Path(os.getenv("ARB_LEDGER_PATH", "ledger/trades.csv"))

app = FastAPI(title="USDT Arbitrage Dashboard")

def _load_df(ledger: Path) -> pd.DataFrame:
    if not ledger.exists():
        return pd.DataFrame()
    df = pd.read_csv(ledger)
    if "ts" in df.columns:
        df["ts_dt"] = pd.to_datetime(df["ts"], utc=True, errors="coerce")
        df = df.sort_values("ts_dt", kind="mergesort")
    else:
        df["ts_dt"] = pd.NaT
    for col in [
        "net_bps", "est_profit_quote", "est_gross_profit_quote", "est_total_fees_quote",
        "real_profit_quote", "real_total_fees_quote", "real_filled_base"
    ]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = 0.0
    return df

def _pick_profit(row) -> float:
    rp = row.get("real_profit_quote", 0.0)
    if pd.notna(rp) and rp != 0.0 and row.get("mode", "") == "live":
        return float(rp)
    ep = row.get("est_profit_quote", 0.0)
    return float(ep if pd.notna(ep) else 0.0)

@app.get("/", response_class=HTMLResponse)
def index(ledger: str = Query(default=str(DEFAULT_LEDGER))):
    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8"/>
      <title>USDT Arbitrage Dashboard</title>
      <meta name="viewport" content="width=device-width, initial-scale=1"/>
      <style>
        body {{ font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial; margin: 20px; }}
        .row {{ display: flex; flex-wrap: wrap; gap: 16px; }}
        .card {{ border: 1px solid #ddd; border-radius: 8px; padding: 12px; flex: 1; min-width: 320px; }}
        img {{ max-width: 100%; height: auto; }}
        h1 {{ margin-top: 0; }}
        table {{ border-collapse: collapse; width: 100%; }}
        th, td {{ border-bottom: 1px solid #eee; padding: 6px 8px; text-align: left; }}
        .muted {{ color: #666; font-size: 12px; }}
      </style>
      <script>
        async function refreshSummary() {{
          const resp = await fetch("/api/summary?ledger={ledger}");
          const data = await resp.json();
          const el = document.getElementById("summary");
          el.innerHTML = `
            <table>
              <tr><th>Total Trades</th><td>${{data.total}}</td></tr>
              <tr><th>Est Gross</th><td>${{data.est_gross.toFixed(2)}}</td></tr>
              <tr><th>Est Fees</th><td>${{data.est_fees.toFixed(2)}}</td></tr>
              <tr><th>Est Net</th><td>${{data.est_net.toFixed(2)}}</td></tr>
              <tr><th>Realized Net</th><td>${{data.real_net.toFixed(2)}}</td></tr>
              <tr><th>Win Rate</th><td>${{(data.win_rate*100).toFixed(2)}}%</td></tr>
              <tr><th>Updated</th><td>${{new Date().toLocaleString()}}</td></tr>
            </table>`;
        }}
        function refreshCharts() {{
          const ts = Date.now();
          for (const id of ["cum","sym","pair","hist"]) {{
            const img = document.getElementById(id);
            const base = img.getAttribute("data-src");
            img.src = base + "&_ts=" + ts;
          }}
        }}
        function tick() {{ refreshSummary(); refreshCharts(); }}
        window.onload = () => {{ tick(); setInterval(tick, 5000); }};
      </script>
    </head>
    <body>
      <h1>USDT Arbitrage Dashboard</h1>
      <div class="muted">Ledger: {ledger}</div>

      <div class="row">
        <div class="card">
          <h3>Summary</h3>
          <div id="summary">Loading…</div>
        </div>
      </div>

      <div class="row">
        <div class="card">
          <h3>Cumulative Net Profit (quote)</h3>
          <img id="cum" data-src="/chart/cumulative.png?ledger={ledger}" src=""/>
        </div>
        <div class="card">
          <h3>Net Profit by Symbol</h3>
          <img id="sym" data-src="/chart/by_symbol.png?ledger={ledger}" src=""/>
        </div>
      </div>

      <div class="row">
        <div class="card">
          <h3>Net Profit by Venue Pair</h3>
          <img id="pair" data-src="/chart/by_pair.png?ledger={ledger}" src=""/>
        </div>
        <div class="card">
          <h3>Net Edge (bps) Histogram</h3>
          <img id="hist" data-src="/chart/netbps_hist.png?ledger={ledger}" src=""/>
        </div>
      </div>

      <p class="muted">Charts auto-refresh every 5s. Realized PnL is preferred for live trades; otherwise estimated net is used.</p>
    </body></html>
    """
    return HTMLResponse(content=html)

@app.get("/api/summary")
def api_summary(ledger: str = Query(default=str(DEFAULT_LEDGER))):
    import numpy as np
    df = _load_df(Path(ledger))
    if df.empty:
        return JSONResponse({
            "total": 0, "est_gross": 0.0, "est_fees": 0.0, "est_net": 0.0, "real_net": 0.0, "win_rate": 0.0
        })
    total = len(df)
    est_gross = float(np.nansum(df.get("est_gross_profit_quote", 0)))
    est_fees = float(np.nansum(df.get("est_total_fees_quote", 0)))
    est_net = float(np.nansum(df.get("est_profit_quote", 0)))
    real_net = float(np.nansum(df.get("real_profit_quote", 0)))
    win_rate = float(((df["net_bps"].fillna(0) > 0).sum()) / max(total,1))
    return JSONResponse({
        "total": total,
        "est_gross": est_gross,
        "est_fees": est_fees,
        "est_net": est_net,
        "real_net": real_net,
        "win_rate": win_rate,
    })

def _render_png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return Response(content=buf.getvalue(), media_type="image/png")

@app.get("/chart/cumulative.png")
def chart_cumulative(ledger: str = Query(default=str(DEFAULT_LEDGER))):
    df = _load_df(Path(ledger))
    fig = plt.figure()
    if df.empty:
        plt.title("No data")
        return _render_png(fig)
    profits = df.apply(_pick_profit, axis=1).astype(float)
    cum = profits.cumsum()
    plt.plot(df["ts_dt"], cum)
    plt.xlabel("Time")
    plt.ylabel("Cumulative Net (quote)")
    return _render_png(fig)

@app.get("/chart/by_symbol.png")
def chart_by_symbol(ledger: str = Query(default=str(DEFAULT_LEDGER))):
    df = _load_df(Path(ledger))
    fig = plt.figure()
    if df.empty or "symbol" not in df.columns:
        plt.title("No data")
        return _render_png(fig)
    prof = df.assign(_p=df.apply(_pick_profit, axis=1)).groupby("symbol")["_p"].sum().sort_values(ascending=False)
    prof.plot(kind="bar")
    plt.xlabel("Symbol")
    plt.ylabel("Net (quote)")
    return _render_png(fig)

@app.get("/chart/by_pair.png")
def chart_by_pair(ledger: str = Query(default=str(DEFAULT_LEDGER))):
    df = _load_df(Path(ledger))
    fig = plt.figure()
    if df.empty or "buy_exchange" not in df.columns:
        plt.title("No data")
        return _render_png(fig)
    pair = (df["buy_exchange"] + "→" + df["sell_exchange"])
    prof = df.assign(pair=pair, _p=df.apply(_pick_profit, axis=1)).groupby("pair")["_p"].sum().sort_values(ascending=False)
    prof.plot(kind="bar")
    plt.xlabel("Venue Pair")
    plt.ylabel("Net (quote)")
    return _render_png(fig)

@app.get("/chart/netbps_hist.png")
def chart_netbps_hist(ledger: str = Query(default=str(DEFAULT_LEDGER))):
    df = _load_df(Path(ledger))
    fig = plt.figure()
    if df.empty or "net_bps" not in df.columns:
        plt.title("No data")
        return _render_png(fig)
    series = df["net_bps"].astype(float).fillna(0.0)
    plt.hist(series, bins=30)
    plt.xlabel("Net edge (bps)")
    plt.ylabel("Frequency")
    return _render_png(fig)

def run(host: str="127.0.0.1", port: int=8000, ledger: str=str(DEFAULT_LEDGER)):
    import uvicorn
    os.environ["ARB_LEDGER_PATH"] = ledger
    uvicorn.run(app, host=host, port=port)
