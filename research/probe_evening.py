"""Temporary probe: how CNBC's quote service answers batches."""
import time, requests, pandas as pd, json
print("START")
U = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
syms = [x.split()[0].replace("-", ".") for x in pd.read_csv("history/screener_2026-12-16.csv").ticker]
BR = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
def go(ss, ua):
    t0 = time.time()
    try:
        r = requests.get(U, params=dict(symbols="|".join(ss), requestMethod="itv", noform=1, partnerId=2, fund=1, exthrs=1, output="json"), headers={"User-Agent": ua} if ua else {}, timeout=20)
    except Exception as e: return "ERR " + str(e)[:100], []
    try: q = r.json()["FormattedQuoteResult"]["FormattedQuote"]
    except Exception: return f"{r.status_code} {time.time()-t0:.1f}s not json: {r.text[:150]!r}", []
    return f"{r.status_code} {time.time()-t0:.1f}s {len(q)} of {len(ss)}, with last {sum(1 for x in q if x.get('last'))}", q
for ua in (None, BR):
    for n in (4, 20, 50, 100): print("ua", bool(ua), n, go(syms[:n], ua)[0])
m, q = go(["SPY", "BRK.B", "BF.B", "XLRE", syms[0]], None)
if not q: m, q = go(["SPY", "BRK.B", "BF.B", "XLRE", syms[0]], BR)
print(m); print([(x.get("symbol"), x.get("last"), x.get("last_time"), x.get("curmktstatus"), x.get("realTime")) for x in q]); print(json.dumps(q[:1])[:1600])
t0 = time.time(); ok = 0
for i in range(0, len(syms), 50): ok += sum(1 for x in go(syms[i:i+50], BR)[1] if x.get("last"))
print("all", len(syms), "answered", ok, f"{time.time()-t0:.1f}s"); print("END")
