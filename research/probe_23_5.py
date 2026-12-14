"""Temporary probe (Dec 14 2026): does Yahoo data change under 23/5 trading (started Sun Dec 6 2026)?"""
import sys, warnings, pandas as pd, numpy as np, yfinance as yf
warnings.filterwarnings("ignore")
pd.set_option("display.width", 220); pd.set_option("display.max_columns", 20); pd.set_option("display.max_rows", 200)
sys.path.insert(0, "."); import screener as SC
NY = "America/New_York"; CUT = pd.Timestamp("2026-12-07")
print("yfinance", yf.__version__)

def ny(df):
    i = df.index
    if i.tz is None: i = i.tz_localize("UTC")
    df = df.copy(); df.index = i.tz_convert(NY); return df

def hours(df, label):
    df = ny(df); m = df.index.hour * 60 + df.index.minute
    reg = (m >= 570) & (m < 960)
    for per, sel in (("before Dec 7", df.index.tz_localize(None) < CUT), ("Dec 7 on", df.index.tz_localize(None) >= CUT)):
        d = df[sel]; mm = m[sel]
        if not len(d): print(f"  {label} {per}: no bars"); continue
        out = d[~reg[sel]]
        night = d[(mm >= 20*60) | (mm < 4*60)]
        print(f"  {label} {per}: {len(d)} bars, {len(out)} outside 9:30-16:00 NY, {len(night)} between 8 PM and 4 AM NY;"
              f" first time {d.index.min().time() if len(d) else ''}; times seen: {sorted(set(d.index.strftime('%H:%M')))[:6]} ... {sorted(set(d.index.strftime('%H:%M')))[-6:]}")
        if len(night): print("   overnight sample:\n", night.tail(6).to_string())

for t in ["SPY", "QQQ", "AAPL", "NVDA"]:
    print("\n==================", t)
    d0 = yf.download(t, period="1mo", interval="1d", auto_adjust=True, progress=False, prepost=False, multi_level_index=False)
    d1 = yf.download(t, period="1mo", interval="1d", auto_adjust=True, progress=False, prepost=True, multi_level_index=False)
    print("daily prepost=False, last 8:\n", d0.tail(8).round(3).to_string())
    j = d0.join(d1, rsuffix="_pp", how="outer")
    diff = j[[c for c in ["Open", "High", "Low", "Close", "Volume"] if not np.allclose(j[c].fillna(0), j[c + "_pp"].fillna(0))]]
    print("daily prepost=True differs in columns:", list(diff.columns) or "none")
    w = yf.download(t, period="3mo", interval="1wk", auto_adjust=True, progress=False, multi_level_index=False)
    print("weekly bar dates (weekday):", [f"{x.date()} {x.strftime('%a')}" for x in w.index[-6:]])
    print("weekly last 3:\n", w.tail(3).round(3).to_string())
    for pp in (False, True):
        h = yf.download(t, period="1mo", interval="60m", auto_adjust=True, progress=False, prepost=pp, multi_level_index=False)
        hours(h, f"60m prepost={pp}")
        if not pp:
            print("  to_4h (as paper.py/charts use it), last 6:\n", SC.to_4h(h).tail(6).round(3).to_string())
        else:
            print("  to_4h on prepost=True bars (what would happen if overnight bars leaked in), last 4:\n", SC.to_4h(h).tail(4).round(3).to_string())
    for pp in (False, True):
        f = yf.download(t, period="5d", interval="5m", auto_adjust=True, progress=False, prepost=pp, multi_level_index=False)
        hours(f, f"5m prepost={pp}")
        f = ny(f); m = f.index.hour * 60 + f.index.minute; r = f[(m >= 570) & (m < 960)]
        g = r.groupby(r.index.date)
        cmp = pd.DataFrame({"first5mOpen": g.Open.first(), "reg5mVol": g.Volume.sum(), "all5mVol": f.groupby(f.index.date).Volume.sum()})
        cmp = cmp.join(d0[["Open", "Volume"]].set_axis(d0.index.date), how="left")
        if pp: print("  daily Open/Volume vs regular-hours 5m bars:\n", cmp.round(3).to_string())
    for iv in ("1m",):
        x = yf.Ticker(t).history(period="5d", interval=iv, prepost=True)
        hours(x, f"Ticker.history {iv} prepost=True")

print("\n================== daily gaps, liquid stocks from history/screener_2026-12-11.csv")
tk = pd.read_csv("history/screener_2026-12-11.csv").ticker.dropna().tolist()
fr = SC.yf_batch(tk, period="4mo", interval="1d")
rows = {}
for t, d in fr.items():
    g = (d.Open / d.Close.shift(1) - 1) * 100
    rows[t] = g
G = pd.DataFrame(rows).iloc[1:]
s = pd.DataFrame({"n": G.notna().sum(1), "up1": (G >= 1).sum(1), "dn1": (G <= -1).sum(1), "up2": (G >= 2).sum(1),
                  "medAbs": G.abs().median(1).round(2), "flat": (G.abs() < 0.02).sum(1)})
s["wk"] = ["23/5" if x >= CUT else "before" for x in s.index]
print(s.tail(45).to_string())
print("\nweekly averages:"); print(s.groupby(s.index.to_period("W")).mean(numeric_only=True).round(2).tail(10).to_string())
print("\nbefore vs 23/5 week:"); print(s.groupby("wk").mean(numeric_only=True).round(2).to_string())
