"""Temporary probe (Dec 22 2026, evening): CNBC batch quotes, and what Yahoo's daily bars show after 8 PM New York."""
import datetime as dt, json, time, zoneinfo, requests, yfinance as yf, pandas as pd
print("NY now", dt.datetime.now(zoneinfo.ZoneInfo("America/New_York")), "yfinance", yf.__version__)
df = yf.download(["SPY", "AAPL", "XLK", "F", "BRK-B"], period="10d", interval="1d", auto_adjust=True, group_by="ticker", progress=False)
for t in ("SPY", "AAPL", "F"): print(t, "daily\n", df[t].tail(4).to_string())
for t in ("SPY",):
    r = yf.Ticker(t).get_history_metadata() if hasattr(yf.Ticker(t), "get_history_metadata") else {}
    h = yf.Ticker(t).history(period="5d", interval="1d", auto_adjust=False, keepna=True); print("keepna\n", h.tail(4).to_string())
    m = yf.Ticker(t).history_metadata; print({k: m.get(k) for k in ("regularMarketTime", "regularMarketPrice", "currentTradingPeriod", "dataGranularity")})
    x = yf.Ticker(t).history(period="2d", interval="5m", prepost=True); print("5m prepost last\n", x.tail(3).to_string())
    x = yf.Ticker(t).history(period="2d", interval="5m"); print("5m last\n", x.tail(2).to_string())
f = yf.download(["SPY", "AAPL"], start="2026-12-14", end="2026-12-24", interval="1d", progress=False, group_by="ticker"); print("start/end\n", f["SPY"].tail(3).to_string())
U = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
syms = [x.split()[0] for x in pd.read_csv("history/screener_2026-12-16.csv").ticker]
for size in (50, 100):
    t0 = time.time(); got = {}
    for i in range(0, 200, size):
        r = requests.get(U, params=dict(symbols="|".join(s.replace("-", ".") for s in syms[i:i+size]), requestMethod="itv", noform=1, partnerId=2, fund=1, exthrs=1, output="json"), timeout=20)
        q = r.json()["FormattedQuoteResult"]["FormattedQuote"]
        for x in q: got[x["symbol"]] = x
    print("cnbc batch", size, r.status_code, len(got), "with last", sum(1 for x in got.values() if x.get("last")), f"{time.time()-t0:.1f}s")
print(json.dumps(got[syms[0]])[:1500])
r = requests.get(U, params=dict(symbols="SPY|BRK.B|BF.B|XLRE", requestMethod="itv", noform=1, partnerId=2, fund=1, exthrs=1, output="json"), timeout=20)
print([(x.get("symbol"), x.get("last"), x.get("last_time"), x.get("curmktstatus")) for x in r.json()["FormattedQuoteResult"]["FormattedQuote"]])
