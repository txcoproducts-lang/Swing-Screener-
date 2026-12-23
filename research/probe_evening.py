import sys, time, datetime as dt, pandas as pd
sys.path.insert(0, ".")
import screener as S, open_page as O
print("START", flush=True); t0 = time.time()
tk = pd.read_csv("history/screener_2026-12-16.csv").ticker.tolist()[:150]
fr = S.download_with_retry(tk); print(f"stocks {len(fr)} {time.time()-t0:.0f}s", flush=True)
et = S.yf_batch(list(S.SECTOR_ETF.values()), period="2y", interval="1d")
now = pd.Timestamp.now(tz=O.NY); today = now.date()
print(et["SPY"].tail(4).to_string()); print(fr["TKO"].tail(4).to_string()); print({len(d) - d.Close.count() for d in fr.values()}, S.recent_trading_days())
O.fix_today(et, today, "ETFs"); O.fix_today(fr, today, "Stocks"); print(f"{time.time()-t0:.0f}s", flush=True)
pr, su = O.check_data(fr, et, today, pd.Timestamp.now(tz=O.NY)); print("PROBLEMS", pr); print(su); print(f"{time.time()-t0:.0f}s")
h = S.yf_batch(["SPY"], period="5d", interval="5m", prepost=False)["SPY"]; print(h.tail(2).to_string(), h.index.tz)
print("END")
