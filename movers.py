"""Opening movers: phone alerts in the first 30 minutes of the session (9:30-10:00 AM New York, 8:30-9:00 AM Central).

The user's ask (Dec 22 2026): during the first 30 minutes, catch stocks that jump 5% or more within any 10 minutes, big
gap ups and breadth turning up for a sector or an index, and send each to the phone with the stock's sector: is the
sector moving up, where it is in its upswing and how long ago it turned up. Only stocks in sectors that are moving up
are checked (user, same day).

Dec 23 2026 (user, after ANT climbed ~8% in the first 30 minutes without an alert): four watchers, each its own GitHub job
and its own alerts, so one failing doesn't stop the others:
    spx   S&P 500 watcher: S&P 500 stocks not listed on Nasdaq, S&P 500 + sector breadth turns
    ndx   Nasdaq watcher: every liquid Nasdaq-listed stock, Nasdaq 100 breadth turns
    dow   Dow watcher: the 30 Dow stocks, Dow breadth turns
    rest  Other stocks watcher: every other liquid US stock (NYSE and NYSE American outside the S&P 500)
Each stock belongs to exactly one watcher (Dow first, then Nasdaq-listed, then S&P 500, then the rest), so a move is
sent once. ANT's move was a steady climb (gap +1.9%, fastest 10 minutes +3.3%), so a "strong push" alert was added:
up 5%+ on the day and 3%+ since the open, sector moving up (Claude's addition).

    python movers.py --watcher ndx         wait for the next session's 9:12 AM New York, then prepare and scan
    python movers.py --watcher ndx --now   prepare right away if the session starts within 3 hours
    python movers.py --wait-only           just wait (exit 0 at 9:12 AM New York, exit 3 to hand over to a new run)
    python movers.py --test-push           send one test notification
    python movers.py --check               get everything ready and check prices once, without alerts
    python movers.py --replay 2026-12-23 [--watch ANT]   run every watcher on that morning's 1-minute bars (no alerts)
    python movers.py --demo                run the scan on made-up prices in about a minute, printing the alerts

Prices: Yahoo's quote feed polled every 30 seconds (faster than the 2 minutes asked); Nasdaq.com's list if Yahoo refuses.
The stock list comes from Yahoo's stock screener (Nasdaq.com turns GitHub's runners away since Dec 17 2026).
Alerts go to ntfy.sh (the free ntfy app on the phone). The topic is a secret (repo secret NTFY_TOPIC), never in the code
or the logs: anyone who knew it could read the alerts or send fake ones.
"""
import argparse
import collections
import datetime as dt
import json
import os
import random
import statistics
import sys
import time
import zoneinfo

import numpy as np
import pandas as pd

import screener as S
import health as H

NY = zoneinfo.ZoneInfo("America/New_York")
CT = zoneinfo.ZoneInfo("America/Chicago")
UTC = dt.timezone.utc

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()   # the ntfy topic the phone subscribes to: only in the repo secret NTFY_TOPIC
SITE = "https://txcoproducts-lang.github.io/Swing-Screener-/"
OPEN, END = dt.time(9, 30), dt.time(10, 0)      # New York: the first 30 minutes
PREP = dt.time(9, 12)                           # start getting ready (lists, daily bars, breadth) at 9:12 AM New York
JUMP = 5.0                                      # user: up 5% or more...
WINDOW = 10                                     # ...within any 10 minutes (user changed 6 -> 10, Dec 22 2026)
GAP_BIG = 4.0                                   # a "big" gap up: opened 4%+ over the last close (Claude's cutoff)
PUSH_DAY, PUSH_OPEN = 5.0, 3.0                  # a strong push: 5%+ on the day and 3%+ since the open (Claude's, Dec 23)
MIN_AVG_VOL = 500_000                           # stocks trading 500k+ shares a day (3-month average)...
MIN_PX = 5.0                                    # ...at $5 or more... (the Dec 23 replay alerted on dozens of $1-3 stocks
MIN_VOL_NOW = 100_000                           # ...with 100k+ shares traded since the open    that had traded a few thousand shares)
POLL = 30                                       # seconds between price checks
CONFIRM = 2                                     # a breadth turn must hold on 2 checks in a row before it alerts
DEMO = False
WATCHERS = {"spx": ("S&P 500 watcher", "S&P", "SPY", "S&P 500"), "ndx": ("Nasdaq watcher", "Nasdaq", "QQQ", "Nasdaq 100"),
            "dow": ("Dow watcher", "Dow", "DIA", "Dow 30"), "rest": ("Other stocks watcher", "Other", "", None),
            "all": ("Opening scanner", "", "SPY", None)}
INDEX_ETFS = ["SPY", "QQQ", "DIA"]
DOW_FALLBACK = ("AAPL AMGN AMZN AXP BA CAT CRM CSCO CVX DIS GS HD HON IBM JNJ JPM KO MCD MMM MRK MSFT NKE NVDA PG "
                "SHW TRV UNH V VZ WMT").split()   # the Dow 30 as of Nov 2025, used only if Wikipedia's table fails


def ct(t, secs=False):
    t = t.astimezone(CT)
    return f"{t:%a %b} {t.day}, {t:%-I:%M{':%S' if secs else ''} %p} CT"


def tct(t, secs=True):
    t = t.astimezone(CT)
    return f"{t:%-I:%M{':%S' if secs else ''} %p} CT"


def pc(v, d=1):
    return "n/a" if v is None or not np.isfinite(v) else f"{v:+.{d}f}%"


# ------------------------------------------------------------------ notifications
def push(title, body, prio=4, tags=(), click=None):
    print(f"\n=== PUSH [{prio}] {title}\n{body}\n", flush=True)
    if DEMO:
        return True
    if not TOPIC:
        print("::error::No NTFY_TOPIC secret set, so no alert can be sent (Settings -> Secrets and variables -> Actions)", flush=True)
        return False
    import requests
    msg = dict(topic=TOPIC, title=title, message=body, priority=prio, tags=list(tags))
    if click:
        msg["click"] = click
    for i in range(4):
        try:
            r = requests.post("https://ntfy.sh/", data=json.dumps(msg).encode(), timeout=15)
            if r.ok:
                return True
            print("  push refused:", r.status_code, r.text[:200], flush=True)
        except Exception as e:
            print("  push failed:", e, flush=True)
        time.sleep(2 * (i + 1))
    return False


# ------------------------------------------------------------------ prices
class Quotes:
    """Batch quotes: Yahoo's quote feed first, Nasdaq.com's stock list if Yahoo fails."""

    def __init__(self):
        self.yd = None
        self.fails = 0

    def yahoo(self, syms):
        if self.yd is None:
            from yfinance.data import YfData
            try:
                from curl_cffi import requests as cr
                self.yd = YfData(session=cr.Session(impersonate="chrome"))
            except Exception:
                self.yd = YfData()
        out = {}
        f = ("regularMarketPrice,regularMarketTime,regularMarketOpen,regularMarketPreviousClose,regularMarketVolume,"
             "averageDailyVolume3Month,regularMarketDayHigh,regularMarketDayLow,marketState")
        for i in range(0, len(syms), 150):
            chunk = syms[i:i + 150]
            r = self.yd.get("https://query1.finance.yahoo.com/v7/finance/quote",
                            params=dict(symbols=",".join(chunk), fields=f), timeout=20)
            res = ((r.json() or {}).get("quoteResponse") or {}).get("result") or []
            for q in res:
                p, t = q.get("regularMarketPrice"), q.get("regularMarketTime")
                if not p or not t:
                    continue
                out[q["symbol"]] = dict(p=float(p), t=dt.datetime.fromtimestamp(int(t), UTC),
                                        o=q.get("regularMarketOpen"), pc=q.get("regularMarketPreviousClose"),
                                        v=q.get("regularMarketVolume") or 0, av=q.get("averageDailyVolume3Month") or 0)
        return out

    def nasdaq(self, syms):
        want, out, now = set(syms), {}, dt.datetime.now(UTC)
        for x in S._nasdaq_rows("https://api.nasdaq.com/api/screener/stocks", tableonly="true", download="true"):
            t = str(x.get("symbol") or "").strip().upper().replace("/", "-").replace(".", "-")
            if t not in want:
                continue
            try:
                p = float(str(x.get("lastsale") or "").replace("$", "").replace(",", ""))
                chg = float(str(x.get("pctchange") or "0").replace("%", ""))
            except ValueError:
                continue
            out[t] = dict(p=p, t=now, o=None, pc=p / (1 + chg / 100) if chg > -100 else None,
                          v=float(x.get("volume") or 0), av=None, src="nasdaq")
        return out

    def get(self, syms):
        try:
            q = self.yahoo(syms)
            if len(q) >= 0.5 * len(syms):
                self.fails = 0
                return q, "Yahoo"
            print(f"  Yahoo gave only {len(q)} of {len(syms)} quotes", flush=True)
        except Exception as e:
            print("  Yahoo quotes failed:", e, flush=True)
        self.fails += 1
        if self.fails % 3 == 0:
            self.yd = None                      # a fresh Yahoo session next time
        try:
            return self.nasdaq(syms), "Nasdaq.com"
        except Exception as e:
            print("  Nasdaq.com quotes failed:", e, flush=True)
            return {}, ""




# ------------------------------------------------------------------ breadth (the page's rule, live)
def group_history(frames, members):
    """Rising breadth over time for any list of stocks, the same way the page does it (screener.breadth_history): % with
    EMA10 > EMA20 and price > EMA50, its 10-day EMA, and whether it's above it (a tie keeps the day before's state)."""
    per = lambda f: pd.DataFrame({t: f(frames[t]["Close"]) for t in members}).sort_index()
    C = per(lambda c: c)
    e10, e20, e50 = (per(lambda c, n=n: S.ema(c, n)) for n in (10, 20, 50))
    r = ((e10 > e20) & (C > e50)).astype(float).where(C.notna()).mean(axis=1) * 100
    b = pd.DataFrame(dict(rise=r, avg=r.ewm(span=10, adjust=False).mean()))
    r1, a1 = b.rise.round(1), b.avg.round(1)
    b["on"] = pd.Series(np.where(r1 > a1, 1.0, np.where(r1 < a1, 0.0, np.nan)), index=b.index).ffill().fillna(0.0)
    b.index = pd.DatetimeIndex([pd.Timestamp(i.strftime("%Y-%m-%d")) for i in b.index])
    b = b[~b.index.duplicated(keep="last")]
    return b.iloc[30:]


class Breadth:
    """The page's Rising breadth (S&P 500 stocks with EMA10 > EMA20 and price > EMA50, per sector, plus any extra index
    such as the Nasdaq 100 or the Dow) from last night's closes, updated live by treating each stock's latest price as
    today's close."""

    def __init__(self, frames, sectors, sp500, today, extra=None):
        cut = lambda d: d[(d.index.tz_convert(NY).tz_localize(None) if d.index.tz is not None else d.index).normalize()
                          < pd.Timestamp(today)]
        frames = {t: cut(d) for t, d in frames.items()}
        frames = {t: d for t, d in frames.items() if len(d) >= 60}
        self.bh = S.breadth_history(frames, sectors, sp500)
        st = lambda d: dict(c=float(d.Close.iloc[-1]), **{f"e{n}": float(S.ema(d.Close, n).iloc[-1]) for n in (10, 20, 50)})
        self.prev = {t: st(d) for t, d in frames.items() if t in sp500}
        self.groups = {"S&P 500": sorted(self.prev)}
        for t in list(self.prev):
            self.groups.setdefault(sectors.get(t) or "Other", []).append(t)
        self.groups = {g: m for g, m in self.groups.items() if g in self.bh}
        for name, mem in (extra or {}).items():
            mem = sorted(t for t in mem if t in frames)
            if len(mem) < 5:
                print(f"  {name}: only {len(mem)} stocks with daily bars, no breadth for it", flush=True)
                continue
            self.bh[name] = group_history(frames, mem)
            for t in mem:
                self.prev.setdefault(t, st(frames[t]))
            self.groups[name] = mem
        self.live = {}

    def last(self, g):
        b = self.bh[g]
        return dict(rise=float(b.rise.iloc[-1]), avg=float(b.avg.iloc[-1]), on=bool(b.on.iloc[-1]), day=b.index[-1])

    def update(self, px):
        a = 2 / 11
        for g, mem in self.groups.items():
            n = up = 0
            for t in mem:
                s = self.prev[t]
                p = px.get(t, s["c"])                 # no live price yet: last close
                e10, e20, e50 = (s[f"e{k}"] + (2 / (k + 1)) * (p - s[f"e{k}"]) for k in (10, 20, 50))
                n += 1
                up += (e10 > e20) and (p > e50)
            L = self.last(g)
            rise = up / n * 100 if n else float("nan")
            avg = L["avg"] + a * (rise - L["avg"])
            r1, a1 = round(rise, 1), round(avg, 1)
            on = True if r1 > a1 else False if r1 < a1 else L["on"]
            self.live[g] = dict(rise=rise, avg=avg, on=on)
        return self.live

    def turned_up(self, g):
        """(first day of the current upswing, trading days in it, Rising the day before it began) from the nightly
        history; None if last night it wasn't in an upswing."""
        b = self.bh[g]
        on = b.on.values
        if not on[-1]:
            return None
        i = len(on) - 1
        while i > 0 and on[i - 1]:
            i -= 1
        r0 = float(b.rise.iloc[i - 1]) if i > 0 else float("nan")
        return b.index[i], len(on) - i, r0


def zone(r):
    ob, os_, prime = S.CFG.get("OB_BREADTH", 85), S.CFG.get("OS_BREADTH", 30), 75
    if r > ob:
        return f"over {ob:g}, overbought (red)"
    if r < os_:
        return f"under {os_:g}, oversold (red)"
    if r <= prime:
        return f"{os_:g}-{prime:g}, the prime zone"
    return f"{prime:g}-{ob:g}, late in the move"


# ------------------------------------------------------------------ the stock lists
YH_SECTOR = {"Technology": "Information Technology", "Healthcare": "Health Care", "Financial Services": "Financials",
             "Consumer Cyclical": "Consumer Discretionary", "Consumer Defensive": "Consumer Staples",
             "Communication Services": "Communication Services", "Industrials": "Industrials", "Energy": "Energy",
             "Utilities": "Utilities", "Real Estate": "Real Estate", "Basic Materials": "Materials"}   # Yahoo -> the page's
VENUES = {"nasdaq": ["NMS", "NGM", "NCM"], "nyse": ["NYQ", "ASE"]}
CACHE = os.path.join(".movers-cache", "universe.json")    # kept between runs by the workflow's cache step


def yahoo_universe():
    """{ticker: [sector, listing ('nasdaq' / 'nyse'), market cap]} for every US-listed stock at LISTED_MIN or more
    trading MIN_AVG_VOL+ shares a day, from Yahoo's stock screener, one sector and listing at a time."""
    import yfinance as yf
    from yfinance import EquityQuery as Q
    out = {}
    for ysec, sec in YH_SECTOR.items():
        for venue, exch in VENUES.items():
            q = Q("and", [Q("eq", ["region", "us"]), Q("is-in", ["exchange", *exch]), Q("eq", ["sector", ysec]),
                          Q("gt", ["intradayprice", S.CFG.get("LISTED_MIN", 1)]), Q("gt", ["avgdailyvol3m", MIN_AVG_VOL])])
            for page in range(20):
                r = None
                for i in range(3):
                    try:
                        r = yf.screen(q, offset=page * 250, size=250, sortField="ticker", sortAsc=True)
                        break
                    except Exception as e:
                        print(f"  Yahoo screener ({ysec}, {venue}, page {page + 1}) failed: {e}", flush=True)
                        time.sleep(3 * (i + 1))
                rows = (r or {}).get("quotes") or []
                for x in rows:
                    t = str(x.get("symbol") or "").upper()
                    if t and "." not in t and "^" not in t:
                        out[t] = [sec, venue, float(x.get("marketCap") or 0)]
                if len(rows) < 250:
                    break
    n = collections.Counter(v[1] for v in out.values())
    print(f"  Yahoo's stock screener: {len(out)} liquid US stocks ({n['nasdaq']} Nasdaq-listed, {n['nyse']} NYSE)", flush=True)
    return out


def all_stocks():
    """Yahoo's stock screener; else the list saved by an earlier run; else the live Stocks page's (no listing known)."""
    try:
        u = yahoo_universe()
        if len(u) >= 1000:
            try:
                os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                with open(CACHE, "w") as f:
                    json.dump(dict(saved=dt.date.today().isoformat(), t=u), f)
            except Exception as e:
                print("  saving the stock list failed:", e, flush=True)
            return u
    except Exception as e:
        print("  Yahoo's stock screener failed:", e, flush=True)
    try:
        with open(CACHE) as f:
            j = json.load(f)
        print(f"  using the stock list saved {j.get('saved')}: {len(j['t'])} stocks", flush=True)
        return j["t"]
    except Exception as e:
        print("  no saved stock list:", e, flush=True)
    try:
        import requests
        sig = requests.get(f"{SITE}data/signals.json?v={int(time.time())}", timeout=60).json()
        u = {t: [e.get("g"), "", 0.0] for t, e in (sig.get("t") or {}).items()
             if e.get("g") in S.SECTOR_ETF and e.get("g") != "S&P 500"}
        print(f"  using the live Stocks page's stock list: {len(u)} stocks", flush=True)
        return u
    except Exception as e:
        print("  the live page's stock list failed too:", e, flush=True)
        return {}


def dow30():
    try:
        import io
        import requests
        html = requests.get("https://en.wikipedia.org/wiki/Dow_Jones_Industrial_Average",
                            headers={"User-Agent": "Mozilla/5.0"}, timeout=30).text
        for t in pd.read_html(io.StringIO(html)):
            col = next((c for c in t.columns if str(c).strip() in ("Symbol", "Ticker")), None)
            if col is not None and 25 <= len(t) <= 35:
                d = sorted(str(x).split(":")[-1].strip().replace(".", "-").upper() for x in t[col])
                print(f"  Dow 30 from Wikipedia: {len(d)} stocks", flush=True)
                return d
    except Exception as e:
        print("  Dow list from Wikipedia failed:", e, flush=True)
    print("  using the built-in Dow 30 list (Nov 2025)", flush=True)
    return list(DOW_FALLBACK)


def owner(t, venue, sp500, dow):
    """Which watcher a stock belongs to: each stock to exactly one, so a move is alerted once."""
    if t in dow:
        return "dow"
    if venue.get(t) == "nasdaq":
        return "ndx"
    if t in sp500:
        return "spx"
    return "rest"


def prepare(today, watcher="all"):
    print(f"{ct(now_utc())}: getting the stock lists and last night's daily bars", flush=True)
    if DEMO:
        return demo_prepare(today)
    S.CFG["UNIVERSE"] = "index"            # S&P 500 (GICS sectors) from Wikipedia; every other stock from Yahoo's screener
    _, sectors, subs, sp500 = S.get_universe()
    u = all_stocks()
    venue = {t: v[1] for t, v in u.items()}
    for t, v in u.items():
        sectors.setdefault(t, v[0])
    dow = dow30()
    ndx = [t for t, _ in sorted(((t, v[2]) for t, v in u.items() if v[1] == "nasdaq"), key=lambda x: -x[1])[:100]]
    if len(ndx) < 80:
        ndx = []
    extra = {}
    if watcher in ("ndx", "all") and ndx:
        extra["Nasdaq 100"] = ndx            # stand-in: the 100 largest Nasdaq-listed stocks by market cap
    if watcher in ("dow", "all"):
        extra["Dow 30"] = dow
    need = set(sp500) | {t for m in extra.values() for t in m}
    frames = S.download_with_retry(sorted(need))
    tickers = sorted(set(sp500) | set(u) | set(dow))
    return dict(tickers=tickers, sectors=sectors, subs=subs, sp500=set(sp500), frames=frames,
                etfs=list(S.SECTOR_ETF.values()) + ["QQQ", "DIA"], venue=venue, dow=set(dow), extra=extra)


def last_trading_day(today):
    d = today - dt.timedelta(days=1)
    while not H.trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def fill_last_close(frames, today, Q):
    """Yahoo's daily bars can lack the last session for hours after the close; add it from the quote feed (that day's
    regular-session close) so the breadth starts from the right close."""
    ld = last_trading_day(today)
    day = lambda d: (d.index[-1].tz_convert(NY) if d.index.tz is not None else d.index[-1]).date()
    miss = [t for t, d in frames.items() if day(d) < ld]
    if not miss or DEMO:
        return
    q, src = Q.get(miss)
    n = 0
    for t in miss:
        v = q.get(t)
        if not v:
            continue
        qd = v["t"].astimezone(NY).date()
        c = v["p"] if qd == ld else v.get("pc") if qd > ld else None
        if not c:
            continue
        d = frames[t]
        ix = pd.Timestamp(ld).tz_localize(d.index.tz) if d.index.tz is not None else pd.Timestamp(ld)
        frames[t] = pd.concat([d, pd.DataFrame(dict(Open=c, High=c, Low=c, Close=float(c), Volume=v.get("v") or 0), index=[ix])])
        n += 1
    print(f"  {len(miss)} daily bar sets ended before {ld:%b %d}; added that close for {n} from {src}", flush=True)


# ------------------------------------------------------------------ the scan
def now_utc():
    return dt.datetime.now(UTC)


def session_bounds(day):
    return dt.datetime.combine(day, OPEN, NY), dt.datetime.combine(day, END, NY)


def run(today, prep=None, watcher="all"):
    P = prep or prepare(today, watcher)
    tickers, sectors, subs, sp500, frames, etfs = (P[k] for k in ("tickers", "sectors", "subs", "sp500", "frames", "etfs"))
    venue, dow, extra = P.get("venue", {}), P.get("dow", set()), P.get("extra", {})
    name, short, etf_ix, ix_group = WATCHERS[watcher]
    tag = f"[{short}] " if short else ""
    fill_last_close(frames, today, Quotes() if not DEMO else None)
    B = Breadth(frames, sectors, sp500, today, extra)
    names = dict(S.NAMES) if hasattr(S, "NAMES") else {}
    mine = lambda t: watcher == "all" or owner(t, venue, sp500, dow) == watcher
    sector_groups = [g for g in B.groups if g in S.SECTOR_ETF and g != "S&P 500"]
    if watcher == "spx":
        turn_groups = ["S&P 500"] + sector_groups
    elif watcher in ("ndx", "dow"):
        turn_groups = [ix_group] if ix_group in B.groups else []
    elif watcher == "all":
        turn_groups = list(B.groups)
    else:
        turn_groups = []
    stocks = [t for t in tickers if sectors.get(t) in sector_groups and t not in etfs and mine(t)]
    print(f"  {name}: {len(stocks)} stocks of {len(tickers)} listed; breadth groups {', '.join(B.groups)}; "
          f"last close {B.last('S&P 500')['day']:%b %d}", flush=True)
    start, end = session_bounds(today)
    Q = Quotes()

    pool = sorted(set(stocks) | set(B.prev) | set(etfs))
    hist = collections.defaultdict(collections.deque)       # ticker -> (time, price) for the last WINDOW minutes
    alerted, pushed, gaps_sent = {}, set(), False
    turns = collections.Counter()                           # (group, kind) -> checks in a row
    sent_turn = set()
    turned_live = {}                                        # group -> time it turned up during this scan
    lags, n_alerts, checks, srcs = [], 0, 0, collections.Counter()
    liquid = None

    def wait_until(t):
        s = (t - now_utc()).total_seconds()
        if s > 0:
            time.sleep(s)

    if now_utc() >= end:
        print("The first 30 minutes are over; nothing to scan.")
        return
    wait_until(start - dt.timedelta(seconds=40))
    ups = [g for g in sector_groups if B.last(g)["on"]]
    ixl = ""
    if ix_group and ix_group in B.groups:
        L = B.last(ix_group)
        ixl = f"\n{ix_group} Rising {L['rise']:.0f}% ({'upswing' if L['on'] else 'falling'}) at the {L['day']:%b %d} close."
    push(f"{name} on for {today:%a %b} {today.day}",
         f"Watching {len(stocks):,} stocks, {ct(start)} to {tct(end, False)}: up {JUMP:g}%+ within {WINDOW} minutes, "
         f"gap ups {GAP_BIG:g}%+ and strong pushes ({PUSH_DAY:g}%+ on the day, {PUSH_OPEN:g}%+ since the open), "
         f"only in sectors moving up" + (f", and {', '.join(turn_groups[:1])} breadth turning up" if turn_groups else "") + "."
         f"\nSectors moving up at the {B.last('S&P 500')['day']:%b %d} close: {', '.join(ups) or 'none'}.{ixl}",
         prio=2, tags=["bell"])
    wait_until(start + dt.timedelta(seconds=20))            # the first prices of the day

    def sector_lines(sec, px, live):
        L, lv = B.last(sec), live.get(sec, {})
        etf = S.SECTOR_ETF.get(sec, "")
        e = px.get(etf)
        epc = (e["p"] / e["pc"] - 1) * 100 if e and e.get("pc") else None
        r = lv.get("rise", L["rise"])
        tu = B.turned_up(sec)
        if sec in turned_live:
            since = f"turned up today at {tct(turned_live[sec], False)} (was falling at the {L['day']:%b %d} close)"
        elif tu:
            d0, n, r0 = tu
            since = f"upswing day {n + 1}, turned up {d0:%a %b} {d0.day} (Rising was {r0:.0f}% then, {r - r0:+.0f} pts since)"
        else:
            since = "not in an upswing"
        return f"Sector: {sec} ({etf} {pc(epc)} today) - Rising {r:.0f}% now ({zone(r)}), {since}."

    def ok_stock(t, v, vol=True):
        return (t not in etfs and mine(t) and v["p"] >= MIN_PX and (v.get("av") is None or v["av"] >= MIN_AVG_VOL)
                and (not vol or v.get("src") == "nasdaq" or (v.get("v") or 0) >= MIN_VOL_NOW))

    def stock_body(t, v, first, live, src):
        day = (v["p"] / v["pc"] - 1) * 100 if v.get("pc") else None
        so = (v["p"] / v["o"] - 1) * 100 if v.get("o") else None
        rv = (v["v"] / (v["av"] * 30 / 390)) if v.get("av") else None   # vs a normal first 30 minutes, roughly
        nm = names.get(t, "")
        return (f"{t}{' - ' + nm if nm else ''}: {first}{pc(day)} on the day, {pc(so)} since the open. "
                f"Volume {v['v']:,.0f}" + (f" ({rv:.1f}x a normal half hour)" if rv else "") + ".\n"
                + sector_lines(sectors.get(t), q, live) + f"\nIndustry: {subs.get(t) or 'n/a'}. Price from {src}.")

    while now_utc() < end + dt.timedelta(seconds=30):
        t0 = now_utc()
        q, src = Q.get(pool if liquid is None else liquid)
        checks += 1
        srcs[src] += 1
        if not q:
            time.sleep(POLL)
            continue
        if liquid is None and src == "Yahoo":               # after the first full check: only the ones that can alert
            liquid = sorted({t for t in pool if t in B.prev or t in etfs or
                             (t in q and q[t]["p"] >= MIN_PX * 0.8 and (q[t]["av"] or 0) >= MIN_AVG_VOL)})
            print(f"  checking {len(liquid)} stocks from now on", flush=True)
        if src == "Yahoo":
            lags += [(t0 - v["t"]).total_seconds() for v in q.values() if v["t"] >= start - dt.timedelta(minutes=1)]
        px = {t: v["p"] for t, v in q.items() if v["t"] >= start or DEMO}
        live = B.update(px)

        # breadth turning up (this watcher's index, and for the S&P 500 watcher every sector), held for CONFIRM checks
        for g, lv in live.items():
            L = B.last(g)
            for kind, cond in (("up", not L["on"] and lv["on"]), ("30", L["rise"] < 30 <= lv["rise"])):
                turns[(g, kind)] = turns[(g, kind)] + 1 if cond else 0
                if turns[(g, kind)] >= CONFIRM and (g, kind) not in sent_turn:
                    sent_turn.add((g, kind))
                    if kind == "up":
                        turned_live[g] = t0
                    if g not in turn_groups:
                        continue
                    etf = S.SECTOR_ETF.get(g) or {"Nasdaq 100": "QQQ", "Dow 30": "DIA"}.get(g, "")
                    e = q.get(etf)
                    epc = (e["p"] / e["pc"] - 1) * 100 if e and e.get("pc") else None
                    what = (f"Rising breadth turned up: {lv['rise']:.0f}% now vs its 10-day average {lv['avg']:.0f}% "
                            f"(at the {L['day']:%b %d} close {L['rise']:.0f}% vs {L['avg']:.0f}%, falling)") if kind == "up" else \
                           (f"Rising breadth back over 30: {lv['rise']:.0f}% now, {L['rise']:.0f}% at the {L['day']:%b %d} close")
                    push(f"{tag}{g} breadth {'turning up' if kind == 'up' else 'back over 30'}",
                         f"{what}. {etf} {pc(epc)} today. Zone: {zone(lv['rise'])}.\nAs of {ct(t0, True)}.",
                         prio=4, tags=["chart_with_upwards_trend"], click=f"{SITE}?q={etf}")
                    n_alerts += 1

        # a sector is moving up if it was in an upswing at the last close and still is, or turned up during this scan
        up_secs = {g for g in sector_groups if live[g]["on"] and (B.last(g)["on"] or g in turned_live)}

        # big gap ups, once, after the opening prices are in
        if not gaps_sent and src == "Yahoo":
            # only quotes from this session: at 8:30 AM CT a stock that hasn't traded yet still carries the last
            # session's time, open and change (Dec 28: KXIN +25.5% and BIOA were Dec 24's moves, stamped 12:00 PM CT)
            have_open = [t for t, v in q.items() if v.get("o") and v.get("pc") and (v["t"] >= start or DEMO)]
            if len(have_open) > 0.5 * len(q) or t0 > start + dt.timedelta(minutes=3):
                gaps_sent = True
                rows = []
                for t in have_open:
                    v = q[t]
                    if not ok_stock(t, v, vol=False) or sectors.get(t) not in up_secs:
                        continue
                    g = (v["o"] / v["pc"] - 1) * 100
                    if g >= GAP_BIG and v["p"] >= v["pc"] * (1 + GAP_BIG / 200):   # the price still holds half the gap
                        rows.append((g, t, (v["p"] / v["pc"] - 1) * 100, (v["p"] / v["o"] - 1) * 100))
                rows.sort(reverse=True)
                if rows:
                    lines = [f"{t} gapped {pc(g)}, now {pc(d)} on the day ({pc(s)} since the open) - {sectors.get(t)}"
                             for g, t, d, s in rows[:12]]
                    secs = sorted({sectors.get(t) for _, t, _, _ in rows[:12]})
                    push(f"{tag}{len(rows)} big gap up{'s' if len(rows) > 1 else ''} ({GAP_BIG:g}%+) in sectors moving up",
                         "\n".join(lines) + ("\n..." if len(rows) > 12 else "") + "\n\n" +
                         "\n".join(sector_lines(s, q, live) for s in secs) + f"\nPrices as of {ct(t0)}.",
                         prio=4, tags=["rocket"], click=f"{SITE}open/")
                    n_alerts += 1
                else:
                    print(f"  no gap ups of {GAP_BIG:g}%+ in sectors moving up", flush=True)

        for t, v in q.items():
            if t in etfs or (v["t"] < start and not DEMO):      # last session's quote (not traded yet today)
                continue
            # sampled prices only, not the opening print: on Dec 24 Yahoo's open for BE, COHR and DELL was ~6% off
            # and made false 1-minute jumps
            h = hist[t]
            if not h or v["t"] > h[-1][0]:
                h.append((v["t"], v["p"]))
            while h and h[0][0] < v["t"] - dt.timedelta(minutes=WINDOW):
                h.popleft()
            if not ok_stock(t, v) or sectors.get(t) not in up_secs:
                continue
            # 5%+ within 10 minutes (user's rule)
            lo_t, lo = min(h, key=lambda x: x[1])
            jump = (v["p"] / lo - 1) * 100
            if jump >= JUMP and (t not in alerted or v["p"] >= alerted[t] * (1 + JUMP / 100)):
                again = t in alerted
                alerted[t] = v["p"]
                mins = (v["t"] - lo_t).total_seconds() / 60
                push(f"{tag}{t} {pc(jump)} in {max(mins, 1):.0f} min{' (again)' if again else ''}",
                     stock_body(t, v, f"${v['p']:.2f} at {tct(v['t'])} (up from ${lo:.2f} at {tct(lo_t)}), ", live, src),
                     prio=5, tags=["rotating_light"], click=f"{SITE}?q={t}")
                n_alerts += 1
            # a strong, steady push (Claude's addition after ANT, Dec 23): 5%+ on the day and 3%+ since the open
            if t not in pushed and v.get("pc") and v.get("o"):
                day, so = (v["p"] / v["pc"] - 1) * 100, (v["p"] / v["o"] - 1) * 100
                if day >= PUSH_DAY and so >= PUSH_OPEN:
                    pushed.add(t)
                    push(f"{tag}{t} strong push {pc(day)} on the day",
                         stock_body(t, v, f"${v['p']:.2f} at {tct(v['t'])}, ", live, src),
                         prio=4, tags=["muscle"], click=f"{SITE}?q={t}")
                    n_alerts += 1
        took = (now_utc() - t0).total_seconds()
        print(f"{tct(t0)}: {len(q)} prices from {src} in {took:.0f}s, sectors moving up: {', '.join(sorted(up_secs)) or 'none'}", flush=True)
        time.sleep(max(1.0, POLL - took))

    lag = f"Yahoo prices were about {statistics.median(lags):.0f} seconds old when checked (median)" if lags else "no Yahoo lag measured"
    push(f"{name} done for {today:%a %b} {today.day}",
         f"{ct(start)} to {tct(end, False)}: {n_alerts} alert{'s' if n_alerts != 1 else ''}, {checks} price checks "
         f"({', '.join(f'{n} from {s}' for s, n in srcs.items() if s)}). {lag}.", prio=2, tags=["white_check_mark"])


# ------------------------------------------------------------------ replay a past morning on real minute bars
class ReplayQuotes:
    """Quotes as the scan would have seen them, from Yahoo's 1-minute bars: at time T, each stock's last finished bar."""

    def __init__(self, bars, info, clock):
        self.bars, self.info, self.clock = bars, info, clock

    def get(self, syms):
        t = self.clock()
        out = {}
        for s in syms:
            b, inf = self.bars.get(s), self.info.get(s, {})
            if b is None or not len(b):
                continue
            done = b[b.index + pd.Timedelta(minutes=1) <= t]
            if not len(done):
                continue
            out[s] = dict(p=float(done.Close.iloc[-1]), t=(done.index[-1] + pd.Timedelta(minutes=1)).to_pydatetime(),
                          o=float(b.Open.iloc[0]), pc=inf.get("pc"), v=float(done.Volume.sum()), av=inf.get("av"))
        return out, "Yahoo"


def replay(day, watch=(), watchers=("spx", "ndx", "dow", "rest")):
    """Run the real scan of each watcher on a past morning (prints the alerts, sends nothing), plus a report on chosen
    tickers."""
    global DEMO, now_utc, Quotes
    P = prepare(day, "all")
    fill_last_close(P["frames"], day, Quotes())
    pool = sorted(set(t for t in P["tickers"] if P["sectors"].get(t) in S.SECTOR_ETF) | set(P["etfs"]) | set(watch))
    print(f"replay {day}: {len(pool)} tickers; getting their quotes and 1-minute bars", flush=True)
    q, _ = Quotes().get(pool)
    start, end = session_bounds(day)
    info = {t: dict(pc=v.get("pc"), av=v.get("av")) for t, v in q.items()}
    bars = {}
    for t, b in S.yf_batch(pool, period="5d", interval="1m", prepost=False).items():
        b = b.tz_convert(UTC) if b.index.tz is not None else b.tz_localize(UTC)
        b = b[(b.index >= start) & (b.index < end + dt.timedelta(minutes=5))]
        if len(b):
            bars[t] = b
    print(f"  1-minute bars for {len(bars)} of {len(pool)}", flush=True)
    for w in watch:
        v = q.get(w)
        print(f"\n----- {w}: watcher {owner(w, P['venue'], P['sp500'], P['dow'])}, listing {P['venue'].get(w)}, "
              f"sector {P['sectors'].get(w)}, quote {v}")
        b = bars.get(w)
        if b is not None and v and v.get("pc"):
            c = b.Close
            j = (c / c.rolling(WINDOW, min_periods=1).min() - 1) * 100
            print(f"  gap {(b.Open.iloc[0] / v['pc'] - 1) * 100:+.1f}%; fastest {WINDOW} minutes {j.max():+.1f}% ending "
                  f"{j.idxmax().astimezone(CT):%H:%M} CT; on the day at 9:00 CT {(c.iloc[min(29, len(c) - 1)] / v['pc'] - 1) * 100:+.1f}%")
    DEMO = True
    real_sleep, real_now, real_q = time.sleep, now_utc, Quotes
    for wt in watchers:
        print(f"\n===== replaying the {WATCHERS[wt][0]} =====", flush=True)
        real0, fake0, speed = time.time(), start - dt.timedelta(seconds=45), 120.0
        clock = lambda r0=real0, f0=fake0: f0 + dt.timedelta(seconds=(time.time() - r0) * speed)
        now_utc = clock
        time.sleep = lambda s: real_sleep(max(0.0, s) / speed)
        rq = ReplayQuotes(bars, info, clock)
        Quotes = lambda: rq
        try:
            run(day, P, wt)
        finally:
            time.sleep, now_utc, Quotes = real_sleep, real_now, real_q


# ------------------------------------------------------------------ demo (made-up prices, fast clock)
def demo_prepare(today):
    rng = np.random.default_rng(1)
    secs = [s for s in S.SECTOR_ETF if s != "S&P 500"]
    sp500 = {f"S{i:03d}" for i in range(220)}
    sectors = {t: secs[i % len(secs)] for i, t in enumerate(sorted(sp500))}
    others = [f"X{i:03d}" for i in range(200)]
    sectors.update({t: secs[i % len(secs)] for i, t in enumerate(others)})
    idx = pd.bdate_range(end=pd.Timestamp(today) - pd.Timedelta(days=1), periods=260)
    frames = {}
    for i, t in enumerate(sorted(sp500)):
        drift = 0.002 if sectors[t] in secs[:5] else -0.001
        c = 100 * np.exp(np.cumsum(rng.normal(drift, 0.015, len(idx))))
        frames[t] = pd.DataFrame(dict(Open=c, High=c * 1.01, Low=c * .99, Close=c, Volume=1e6), index=idx)
    venue = {t: ("nasdaq" if i % 2 else "nyse") for i, t in enumerate(sorted(sp500) + others)}
    dow = set(sorted(sp500)[:30])
    return dict(tickers=sorted(sp500) + others, sectors=sectors, subs={}, sp500=sp500, frames=frames,
                etfs=list(S.SECTOR_ETF.values()) + ["QQQ", "DIA"], venue=venue, dow=dow,
                extra={"Nasdaq 100": [t for t in sorted(sp500) if venue[t] == "nasdaq"][:100], "Dow 30": sorted(dow)})


class DemoQuotes:
    def __init__(self, P, start, clock):
        frames = P["frames"]
        self.base = {t: float(frames[t].Close.iloc[-1]) if t in frames else 50.0 for t in P["tickers"]}
        self.base.update({e: 100.0 for e in P["etfs"]})
        self.cur = dict(self.base)
        self.start, self.clock = start, clock
        self.rng = random.Random(2)
        up = list(S.SECTOR_ETF)[1:6]
        xs = [t for t in P["tickers"] if t.startswith("X") and P["sectors"][t] in up]
        self.jumper, self.gapper, self.pusher = xs[0], xs[1], xs[2]

    def get(self, syms):
        t = self.clock()
        mins = (t - self.start).total_seconds() / 60
        out = {}
        for s in syms:
            b = self.base[s]
            if s.startswith("S") and mins > 8:                 # the market firms up after 8 minutes
                self.cur[s] = b * (1.03 + self.rng.uniform(-0.01, 0.01))
            else:
                self.cur[s] *= 1 + self.rng.uniform(-0.002, 0.002)
            o = b * (1.06 if s == self.gapper else 1.02 if s == self.pusher else 1.0)
            if s == self.gapper:
                self.cur[s] = max(self.cur[s], o)
            if s == self.jumper and 12 <= mins <= 18:
                self.cur[s] = b * (1 + 0.012 * (mins - 11))
            if s == self.pusher:
                self.cur[s] = o * (1 + 0.002 * max(mins, 0))   # a steady climb: +2% gap, then +0.2% a minute
            out[s] = dict(p=self.cur[s], t=t - dt.timedelta(seconds=15), o=o, pc=b, v=400_000, av=2_000_000)
        return out, "Yahoo"


def demo(watcher="all"):
    global DEMO, POLL, now_utc, Quotes
    DEMO = True
    today = dt.date(2026, 12, 23)
    start, end = session_bounds(today)
    real0, fake0, speed = time.time(), start - dt.timedelta(seconds=45), 60.0     # 1 real second = 1 minute
    clock = lambda: fake0 + dt.timedelta(seconds=(time.time() - real0) * speed)
    now_utc = clock
    real_sleep = time.sleep
    time.sleep = lambda s: real_sleep(max(0.0, s) / speed)
    P = demo_prepare(today)
    dq = DemoQuotes(P, start, clock)
    Quotes = lambda: dq
    run(today, P, watcher)
    time.sleep = real_sleep


# ------------------------------------------------------------------ when to run
def next_session(now):
    """(day, seconds until PREP) for the session this run should cover: today's if its first 30 minutes aren't over."""
    t = now.astimezone(NY)
    d = t.date()
    while True:
        if H.trading_day(d) and now < dt.datetime.combine(d, END, NY):
            return d, max(0.0, (dt.datetime.combine(d, PREP, NY) - now).total_seconds())
        d += dt.timedelta(days=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watcher", default="all", choices=list(WATCHERS))
    ap.add_argument("--now", action="store_true")
    ap.add_argument("--wait-only", action="store_true")
    ap.add_argument("--test-push", action="store_true")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--replay", help="YYYY-MM-DD: replay that morning on 1-minute bars (within the last 5 days)")
    ap.add_argument("--watch", default="", help="with --replay: tickers to report on, comma-separated")
    ap.add_argument("--max-wait", type=float, default=19500, help="longest wait in seconds before exiting with code 3 "
                    "so the workflow starts the next run (a GitHub job lasts 6 hours at most)")
    a = ap.parse_args()
    if a.demo:
        return demo(a.watcher)
    if a.replay:
        return replay(dt.date.fromisoformat(a.replay), [w.strip().upper() for w in a.watch.split(",") if w.strip()])
    if a.check:                            # a dry run of the real data path: lists, daily bars, breadth, one price check
        n = now_utc()
        P = prepare(n.astimezone(NY).date(), "all")
        nxt = next_session(n + dt.timedelta(hours=12))[0]
        fill_last_close(P["frames"], nxt, Quotes())
        B = Breadth(P["frames"], P["sectors"], P["sp500"], nxt, P["extra"])
        for g in B.groups:
            L, tu = B.last(g), B.turned_up(g)
            print(f"  {g} ({len(B.groups[g])}): Rising {L['rise']:.1f}% vs avg {L['avg']:.1f}% ({'upswing' if L['on'] else 'falling'})"
                  + (f", upswing since {tu[0]:%b %d} ({tu[1]} days, from {tu[2]:.0f}%)" if tu else ""))
        own = collections.Counter(owner(t, P["venue"], P["sp500"], P["dow"]) for t in P["tickers"])
        print("  stocks per watcher:", dict(own))
        t0 = now_utc()
        q, src = Quotes().get(P["tickers"])
        lag = [(t0 - v["t"]).total_seconds() for v in q.values()]
        print(f"{len(q)} of {len(P['tickers'])} prices from {src} in {(now_utc() - t0).total_seconds():.0f}s; "
              f"alertable ($5+, 500k+ a day): {sum(1 for v in q.values() if (v['av'] or 0) >= MIN_AVG_VOL and v['p'] >= MIN_PX)}; "
              f"median price age {statistics.median(lag) if lag else float('nan'):.0f}s")
        return
    if a.test_push:
        n = now_utc()
        ok = push("Screener alerts are working", f"Test from the opening watchers, sent {ct(n, True)}. "
                  f"Real alerts come weekdays {tct(dt.datetime.combine(n.astimezone(NY).date(), OPEN, NY), False)} to "
                  f"{tct(dt.datetime.combine(n.astimezone(NY).date(), END, NY), False)}.", prio=3, tags=["bell"], click=SITE)
        sys.exit(0 if ok else 1)
    day, wait = next_session(now_utc())
    if a.now and wait < 3 * 3600:          # a hand or Clock start: skip the rest of the wait (the scan itself still
        wait = 0                           # starts at 9:30 AM New York)
    print(f"Next scan: {day:%a %b %d}; prep starts in {wait / 3600:.2f} hours", flush=True)
    if wait > a.max_wait:
        time.sleep(a.max_wait - 600)
        sys.exit(3)
    time.sleep(wait)
    if a.wait_only:
        return
    run(day, watcher=a.watcher)


if __name__ == "__main__":
    main()
