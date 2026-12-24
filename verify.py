"""Checks the data of every screener page before it is published (the user's standing rule, 2026-12-07: "everything
that gets put onto the screener needs a double check, a triple check and a verification that all the checks were
correct before anything is updated").

Three layers, for the Stocks / OVTLYR pages (screener.py) and the Crypto page (crypto/screener.py):

  1. The prices themselves (before anything is scored):
       - every bar is for the right day: the newest bar of SPY and the sector ETFs (or BTC and ETH) is the session the
         page is built on, and it is not a copy of the day before (Yahoo did that at the open on Dec 7, 2026);
       - most stocks / coins have a real bar for that day; the few that don't are left out of the page;
       - a second, independent source agrees: closing prices from Nasdaq.com (stocks and ETFs) or Coinbase / Binance
         (coins) for the benchmarks, every stock or coin with a buy setup, every big one-day jump and a random sample;
         a ticker whose price disagrees is downloaded again, and left out of the page if it still disagrees;
       - a third look at the benchmarks: Yahoo's 5-minute prices (a different Yahoo feed) agree with its daily bar.
  2. The numbers worked out from them (after scoring): the S&P 500 (or crypto market) breadth is worked out a second
     time with separate code and must agree; the table's prices match the checked prices; the sector ETF / benchmark
     prices the charts use match the checked ones.
  3. The published files (after the page is written, and again after it is live): every page carries this run's check
     stamp and the right date, and the live site serves the new files.

If a check fails the run waits and downloads again; if it still fails, nothing is published and the last good page
stays up. A passed check shows as a green "Data checked" line under each page's header, with every check listed.

    python verify.py site  --site site --manifest output/verify.json [--pages index.html ovtlyr/index.html]
    python verify.py live  --url https://.../ --manifest output/verify.json [--pages ...]
"""
import argparse
import datetime as dt
import html as H
import json
import random
import re
import sys
import time
import zoneinfo
from pathlib import Path

CT = zoneinfo.ZoneInfo("America/Chicago")
NY = zoneinfo.ZoneInfo("America/New_York")
TOL = dict(etf=0.3, stock=0.5, coin_big=1.0, coin=2.0, fivemin=0.3, live=0.6)   # % allowed between two sources
# Dec 8 2026, user: "no failure allowed": a few bad tickers are left out and named, never the whole page. Only a
# feed-wide problem makes a run wait and download again (and the Clock workflow re-runs it if it still fails).
MIN_FRESH = 0.50          # fewer stocks / coins than this with a real bar for the day = the feed is behind: try again
MAX_BAD = 0.30            # more than this share of checked prices disagreeing = something is wrong with the feed: try again
MAX_UNCHECKED = 0.50      # more than this share the second source can't answer = it's down: try again
SAMPLE = 40               # random stocks / coins checked on top of the benchmarks, setups and big jumps
JUMP = 40.0               # a one-day move this big (%) is checked against the second source on its own
TRIES, WAIT = 4, 300      # a failed check: download again, up to TRIES times, WAIT seconds apart


def md(d):
    return f"{d:%a %b} {d.day}"


def stamp_time(t=None):
    t = (t or dt.datetime.now(dt.timezone.utc)).astimezone(CT)
    return f"{md(t)}, {t.year} {t:%-I:%M %p} CT"


def pct(a, b):
    return abs(float(a) / float(b) - 1) * 100


def num(s):
    try:
        return float(str(s).replace("$", "").replace(",", "").strip())
    except ValueError:
        return None


# ------------------------------------------------------------------ second sources
NQ = {"fails": 0, "down": False}   # Nasdaq.com in this run: after 4 failures in a row, stop asking (see _get)
USED = set()                      # which second sources answered for stocks, for the page's check lines
YAHOO5 = "Yahoo's separate 5-minute prices"


def http_get(url, params=None, headers=None, timeout=12):
    """A plain GET with a short timeout. Since Dec 17 2026 Nasdaq.com lets requests from GitHub's runners hang until
    they time out (it is blocking automated clients there), so callers stop asking it after a few failures."""
    import requests
    hd = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", **(headers or {})}
    return requests.get(url, params=params, headers=hd, timeout=timeout)


def _get(url, params=None, nasdaq=False, tries=3):
    hd = {"Accept": "application/json, text/plain, */*"}
    if nasdaq:
        if NQ["down"]:                    # it stopped answering earlier in this run: don't spend hours on timeouts
            return None
        hd.update({"Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"})
        tries = min(tries, 2)
    for i in range(tries):
        try:
            r = http_get(url, params=params, headers=hd, timeout=12)
            if r.status_code == 200:
                if nasdaq:
                    NQ["fails"] = 0
                return r.json()
        except Exception:
            pass
        time.sleep(1.5 * (i + 1))
    if nasdaq:
        NQ["fails"] += 1
        if NQ["fails"] >= 4 and not NQ["down"]:
            NQ["down"] = True
            print("  Nasdaq.com stopped answering (4 failures in a row); not asking it again in this run", flush=True)
    return None


def src2():
    """How the page names the second source(s) that answered for stocks in this run."""
    return " and ".join(x for x in ("Nasdaq.com", YAHOO5) if x in USED) or "Nasdaq.com"


def nq_sym(t):
    return t.replace("-", ".")            # Yahoo BRK-B = Nasdaq BRK.B


def nq_syms(t):
    """Nasdaq.com's spellings of a Yahoo ticker: BRK-B can be BRK.B or BRK/B there (BF-B went unanswered as BF.B)."""
    return [t] if "-" not in t else [t.replace("-", "."), t.replace("-", "/")]


def nasdaq_daily(t, kind="stocks"):
    """{date: close} for the last ~2 weeks from Nasdaq.com's historical prices (official closes, not adjusted)."""
    for sym, ac in ((sy, a) for sy in nq_syms(t) for a in ((kind, "etf") if kind == "stocks" else (kind, "stocks"))):
        j = _get(f"https://api.nasdaq.com/api/quote/{sym}/historical", dict(
            assetclass=ac, fromdate=(dt.date.today() - dt.timedelta(days=15)).isoformat(), limit=15), nasdaq=True)
        rows = (((j or {}).get("data") or {}).get("tradesTable") or {}).get("rows") or []
        out = {}
        for r in rows:
            try:
                d = dt.datetime.strptime(r["date"], "%m/%d/%Y").date()
            except (KeyError, ValueError):
                continue
            c = num(r.get("close"))
            if c:
                out[d] = c
        if out:
            return out
        time.sleep(0.3)
    return {}


def nasdaq_last(t, kind="stocks", day=None):
    """(price, 'closed' or 'live', time text) from Nasdaq.com's quote: the regular-session close once the market has
    closed, else the latest trade."""
    for sym, ac in ((sy, a) for sy in nq_syms(t) for a in ((kind, "etf") if kind == "stocks" else (kind, "stocks"))):
        j = _get(f"https://api.nasdaq.com/api/quote/{sym}/info", dict(assetclass=ac), nasdaq=True)
        d = (j or {}).get("data") or {}
        if not d:
            continue
        for blk in (d.get("secondaryData"), d.get("primaryData")):     # after hours: secondaryData holds the close
            if not blk:
                continue
            p, ts = num(blk.get("lastSalePrice")), str(blk.get("lastTradeTimestamp") or "")
            if p and ("Closed" in ts or "4:00 PM" in ts) and (day is None or f"{day:%b} {day.day}, {day.year}" in ts):
                return p, "closed", ts
        p = num((d.get("primaryData") or {}).get("lastSalePrice"))
        if p:
            return p, "live", str((d.get("primaryData") or {}).get("lastTradeTimestamp") or "")
    return None, "", ""


def coin_daily(t):
    """({UTC date: close}, source) from Coinbase, else Binance (USDT), for the last ~2 weeks."""
    j = _get(f"https://api.exchange.coinbase.com/products/{t}-USD/candles", dict(granularity=86400))
    if isinstance(j, list) and j:
        return {dt.datetime.fromtimestamp(r[0], dt.timezone.utc).date(): float(r[4]) for r in j[:20]}, "Coinbase"
    j = _get("https://data-api.binance.vision/api/v3/klines", dict(symbol=f"{t}USDT", interval="1d", limit=20))
    if isinstance(j, list) and j:
        return {dt.datetime.fromtimestamp(r[0] / 1000, dt.timezone.utc).date(): float(r[4]) for r in j}, "Binance"
    return {}, ""


# ------------------------------------------------------------------ helpers on the bars
def last_day(d):
    return d.index[-1].date()


def stale(d):
    """The newest bar is a copy of the one before (same open, high, low and close)."""
    if len(d) < 2:
        return False
    a, b = d.iloc[-1], d.iloc[-2]
    return all(abs(float(a[k]) - float(b[k])) <= 1e-7 * abs(float(b[k])) for k in ("Open", "High", "Low", "Close"))   # relative: coins can cost 0.00001


def ema_last(vals, n):
    """The last value of an n-day EMA, worked out with a plain loop (not pandas), as a second way of doing it."""
    k, e = 2 / (n + 1), None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
    return e


def rising_pct(frames, members, day):
    """% of members with EMA10 > EMA20 and price > EMA50 on `day` (the user's Rising rule), from scratch."""
    n = up = 0
    for t in members:
        d = frames.get(t)
        if d is None or not len(d) or last_day(d) != day:
            continue
        c = [float(x) for x in d["Close"].tolist()]
        n += 1
        up += ema_last(c, 10) > ema_last(c, 20) and c[-1] > ema_last(c, 50)
    return 100.0 * up / n if n else None


class Report:
    """What was checked, what failed, and what was left out."""

    def __init__(self, page, day):
        self.page, self.day, self.ok, self.bad, self.dropped = page, day, [], [], {}
        self.at = None

    def good(self, text):
        self.ok.append(text)
        print("  ✓", text, flush=True)

    def fail(self, text):
        self.bad.append(text)
        print("  ✗", text, flush=True)

    def drop(self, t, why):
        self.dropped[t] = why

    def manifest(self, **extra):
        self.at = self.at or dt.datetime.now(dt.timezone.utc)
        return dict(page=self.page, day=self.day.isoformat(), checked_at=self.at.isoformat(timespec="seconds"),
                    stamp=stamp_time(self.at), token=f"{self.day.isoformat()}@{self.at:%Y%m%dT%H%M%SZ}",
                    checks=self.ok, left_out=self.dropped, **extra)


# ------------------------------------------------------------------ stocks (screener.py)
def yahoo5_closes(S, tickers, day):
    """{ticker: last regular-session 5-minute close on `day`} from a separate Yahoo download (same company as the daily
    bars, so a weaker check than Nasdaq.com: used only for tickers Nasdaq.com doesn't answer for)."""
    out = {}
    h = S.yf_batch(list(tickers), period="5d", interval="5m", prepost=False)
    for t, b in h.items():
        b = b.tz_convert(NY) if b.index.tz is not None else b.tz_localize(NY)
        b = b[(b.index.date == day) & (b.index.hour * 60 + b.index.minute >= 570) & (b.index.hour < 16)]
        if len(b) >= (38 if str(day) in getattr(S, "EARLY_CLOSE", ()) else 70):   # 1 PM closes have 42 bars, not 78
            out[t] = float(b["Close"].iloc[-1])
    return out


def _cross(rep, frames, tickers, day, kind, tol, live, label, redownload=None, alt=None):
    """Compare each ticker's close on `day` with Nasdaq.com; for those it doesn't answer, with alt(tickers) (Yahoo's
    separate 5-minute prices) if given. -> (checked, matched, unchecked, mismatched list)."""
    bad, unchecked, matched = [], [], 0
    alt_px, tol0 = None, tol
    for t in tickers:
        tol = tol0
        d = frames.get(t)
        if d is None or not len(d):
            continue
        mine = float(d["Close"].iloc[-1])
        if live:
            theirs, _, _ = nasdaq_last(t, kind)
        else:
            theirs = nasdaq_daily(t, kind).get(day)
            if theirs is None:                      # their history can post late: the closing quote has it too
                p, state, _ = nasdaq_last(t, kind, day)
                theirs = p if state == "closed" else None
            if theirs is not None:
                USED.add("Nasdaq.com")
            elif alt is not None:                   # Nasdaq.com didn't answer: Yahoo's separate 5-minute prices
                if alt_px is None:
                    alt_px = alt([x for x in tickers if x in frames])
                theirs = alt_px.get(t)
                if theirs is not None:
                    USED.add(YAHOO5)
                    tol = max(tol, TOL["fivemin"] * 2)   # the last 5-minute trade vs the closing auction
        time.sleep(0.15)
        if theirs is None:
            unchecked.append(t)
            continue
        if pct(mine, theirs) <= tol:
            matched += 1
            continue
        if redownload:                              # one more try from Yahoo before calling it wrong
            nd = redownload(t)
            if nd is not None and len(nd) and last_day(nd) == day and pct(nd["Close"].iloc[-1], theirs) <= tol:
                frames[t] = nd
                matched += 1
                continue
        bad.append((t, mine, theirs))
    return matched, unchecked, bad


def check_stocks(S, frames, sp500):
    """The price checks for the Stocks / OVTLYR pages, before anything is scored. Retries, then exits on a failure.
    Leaves out (deletes from frames) stocks without a real bar for the day or whose price doesn't verify.
    -> Report."""
    etf_t = list(S.SECTOR_ETF.values())
    for attempt in range(1, TRIES + 1):
        print(f"Checking the prices (try {attempt} of {TRIES})...", flush=True)
        etfs = S.yf_batch(etf_t, period="3mo", interval="1d")
        spy = etfs.get("SPY")
        day = last_day(spy) if spy is not None and len(spy) else None
        rep = Report("stocks", day or dt.date.today())
        now = dt.datetime.now(NY)
        live = day == now.date() and now.time() < dt.time(16, 15)     # a hand run during the session: latest prices
        rep.live = live
        if day is None:
            rep.fail("no SPY prices from Yahoo")
        else:
            _check_stocks_once(S, rep, frames, etfs, sp500, day, live)
        if not rep.bad:
            return rep
        if attempt < TRIES:
            print(f"  waiting {WAIT // 60} minutes and downloading again", flush=True)
            time.sleep(WAIT)
            redo = [t for t, d in frames.items() if last_day(d) != day or stale(d)]
            if redo:
                frames.update(S.download(redo[:400], size=50))
    sys.exit("The prices still don't check out:\n  " + "\n  ".join(rep.bad) + "\nNot publishing; the last good page stays up.")


def _check_stocks_once(S, rep, frames, etfs, sp500, day, live):
    D = md(day)
    # 1. the right day, not a copy of the day before
    wrong = [t for t, d in etfs.items() if last_day(d) != day or stale(d)]
    missing = [t for t in S.SECTOR_ETF.values() if t not in etfs]
    if wrong or missing:
        rep.fail(f"sector ETFs without a real {D} bar: {', '.join(wrong + missing)}")
    else:
        rep.good(f"SPY and the {len(etfs) - 1} sector ETFs each have a real {D} bar (not a copy of the day before)")
    old = [t for t, d in frames.items() if last_day(d) < day]
    copy = [t for t, d in frames.items() if last_day(d) == day and stale(d)]
    n = len(frames)
    fresh = n - len(old) - len(copy)
    if fresh < MIN_FRESH * n:
        rep.fail(f"only {fresh:,} of {n:,} stocks have a real {D} bar so far (the feed is behind)")
        return
    # 2. Yahoo's 5-minute prices (a second Yahoo feed) agree with the daily bars for SPY and the sector ETFs
    five = S.yf_batch(list(etfs), period="5d", interval="5m", prepost=False)
    off, no5 = [], []                               # no 5-minute prices: fine if Nasdaq.com confirms it (step 3)
    for t, d in etfs.items():
        h = five.get(t)
        if h is None or not len(h):
            no5.append(t)
            continue
        h = h.tz_convert(NY) if h.index.tz is not None else h.tz_localize(NY)
        h = h[(h.index.hour * 60 + h.index.minute >= 570) & (h.index.hour < 16)]
        h = h[h.index.date == day]
        if not len(h):
            no5.append(t)
        elif pct(d["Close"].iloc[-1], h["Close"].iloc[-1]) > (TOL["live"] if live else TOL["fivemin"]):
            off.append(f"{t} ({d['Close'].iloc[-1]:.2f} vs 5-minute {h['Close'].iloc[-1]:.2f})")
    if off:
        rep.fail("daily and 5-minute prices disagree: " + ", ".join(off))
    else:
        rep.good(f"SPY and the sector ETFs' {D} {'latest prices' if live else 'closes'} match Yahoo's 5-minute prices "
                 f"(within {TOL['live' if live else 'fivemin']}%)" + (f"; Yahoo had no 5-minute prices for {', '.join(no5)}" if no5 else ""))
    # 3. Nasdaq.com, an independent source, for SPY and the sector ETFs
    m, unc, bad = _cross(rep, etfs, list(etfs), day, "etf", TOL["live"] if live else TOL["etf"], live, "ETF")
    both = [t for t in unc if t in no5]             # checked by neither: can't go on the page unchecked
    if bad or both:
        rep.fail("SPY / sector ETF prices not confirmed: "
                 + ", ".join([f"{t} {a:.2f} vs {src2()} {b:.2f}" for t, a, b in bad] + [f"{t} (no second price at all)" for t in both]))
    else:
        rep.good(f"SPY and the sector ETFs' {D} {'latest prices' if live else 'closes'} match {src2()} "
                 f"(within {TOL['live' if live else 'etf']}%)" + (f", except {', '.join(unc)}, which {src2()} didn't answer for "
                                                                   "and Yahoo's 5-minute prices confirm" if unc else ""))
        rep.spy = float(etfs["SPY"]["Close"].iloc[-1])
    if rep.bad:
        return
    # 4. leave out what isn't current, then check setups, big jumps and a random sample against Nasdaq.com
    for t in old:
        rep.drop(t, f"no {D} price"); frames.pop(t, None)
    for t in copy:
        rep.drop(t, f"{D} bar is a copy of the day before"); frames.pop(t, None)
    if old or copy:
        rep.good(f"{fresh:,} of {n:,} stocks have a real {D} bar; {len(old) + len(copy)} without one are left out of the page")
    else:
        rep.good(f"all {n:,} stocks have a real {D} bar")
    setups = [t for t, d in frames.items() if (r := S.analyze(t, d)) and r.get("setup")]
    jumps = [t for t, d in frames.items() if len(d) > 1 and pct(d["Close"].iloc[-1], d["Close"].iloc[-2]) >= JUMP]
    rest = sorted(set(frames) - set(setups) - set(jumps))
    rnd = random.Random(day.toordinal()).sample(rest, min(SAMPLE, len(rest)))
    todo = list(dict.fromkeys(setups + jumps[:60] + rnd))
    print(f"  Nasdaq.com check: {len(setups)} setups, {len(jumps)} big moves, {len(rnd)} random stocks", flush=True)
    redl = lambda t: S.yf_batch([t], period="2y", interval="1d").get(t)
    m, unc, bad = _cross(rep, frames, todo, day, "stocks", TOL["live"] if live else TOL["stock"], live, "stock", redl,
                         alt=None if live else (lambda ts: yahoo5_closes(S, ts, day)))
    k = m + len(bad)
    if len(unc) > MAX_UNCHECKED * len(todo):
        rep.fail(f"{src2()} couldn't confirm {len(unc)} of {len(todo)} stock prices (it may be down)")
        return
    if k and len(bad) > MAX_BAD * k:
        rep.fail(f"{len(bad)} of {k} stock prices disagree with {src2()}: "
                 + ", ".join(f"{t} {a:.2f} vs {b:.2f}" for t, a, b in bad[:15]))
        return
    for t, a, b in bad:
        rep.drop(t, f"Yahoo {a:.2f} vs {src2()} {b:.2f}"); frames.pop(t, None)
    unc_set = [t for t in unc if t in setups]
    for t in unc_set:                               # a setup the user might buy has to be confirmed
        rep.drop(t, f"{src2()} has no price for it, so it couldn't be confirmed"); frames.pop(t, None)
    parts = [f"all {len(setups)} buy setups" if setups else "", f"{min(len(jumps), 60)} big one-day moves" if jumps else "", f"{len(rnd)} at random"]
    rep.good(f"{m} of {k} stock prices checked against {src2()} match ({', '.join(x for x in parts if x)})"
             + (f"; left out because they didn't match: {', '.join(t for t, _, _ in bad)}" if bad else "")
             + (f"; {len(unc_set)} setups {src2()} has no price for are left out ({', '.join(unc_set)})" if unc_set else ""))
    if NQ["down"]:
        rep.good("Nasdaq.com didn't answer GitHub's servers in this run, so prices it couldn't confirm were checked against "
                 "Yahoo's separate 5-minute prices: the same company's data, a weaker check than an independent source")
    filled = sorted(t for t, d0 in getattr(S, "FILLED_CLOSE", {}).items() if d0 == day and t in frames)
    if filled:
        rep.good(f"Yahoo's daily {D} row had no close for {len(filled)} tickers, so their {D} prices were built from "
                 f"Yahoo's 5-minute prices ({', '.join(filled[:12])}{' and more' if len(filled) > 12 else ''})")


def check_charts(rep, out, frames, tickers):
    """The pop-up chart files come from a separate download: their newest daily bar must be the checked day and price.
    -> the tickers whose file disagrees."""
    bad = []
    for t in tickers:
        f = Path(out) / "data" / f"{t}.json"
        d = frames.get(t)
        if d is None or not f.exists():
            continue
        D = json.loads(f.read_text(encoding="utf-8")).get("D") or {}
        px = float(d["Close"].iloc[-1])
        # a run during the session: prices move between downloads. After the close Yahoo can still be settling the last
        # print in the first hour (Dec 7, 2026: 14 of ~230 moved a little between two downloads 20 minutes apart), so
        # the same 0.5% the Nasdaq.com check allows
        tol = 2.0 if getattr(rep, "live", False) else 0.5
        if not D.get("t") or D["t"][-1] != rep.day.isoformat() or not D["c"][-1] or (
                abs(D["c"][-1] - px) > 0.011 and pct(D["c"][-1], px) > tol):     # 2-decimal rounding, or a % for coins
            print(f"    {t}: chart file {D.get('t', ['?'])[-1]} {D.get('c', ['?'])[-1]} vs checked {rep.day} {px:.4g}")
            bad.append(t)
    return bad


def settle_charts(rep, out, bad, must_exact, n):
    """Chart files that still disagree after a second download: SPY / the benchmark / sector ETFs must agree (else
    stop); a stock's pop-up chart that disagrees is removed (its row stays, since its price was confirmed) and listed.
    More than 30% of them disagreeing means the feed is off: stop (the Clock workflow runs it again)."""
    hard = [t for t in bad if t in must_exact]
    if hard or len(bad) > max(3, MAX_BAD * n):
        sys.exit(f"Chart pop-ups for {', '.join(bad)} don't show the checked prices; not publishing, the last good page stays up.")
    for t in bad:
        (Path(out) / "data" / f"{t}.json").unlink(missing_ok=True)
        rep.drop(t, "its pop-up chart's price didn't match the checked price, so the chart is left out (its table row was checked)")


def check_results(S, rep, frames, sp500, bh, df, etf_frames, group="S&P 500"):
    """The numbers worked out from the checked prices: breadth worked out again with separate code, table prices,
    chart prices. Exits on a failure."""
    day, D = rep.day, md(rep.day)
    mine = rising_pct(frames, [t for t in frames if t in sp500], day)
    page = float(bh[group].rise.iloc[-1]) if group in bh else None
    if mine is None or page is None or abs(mine - page) > 0.5 or bh[group].index[-1].date() != day:
        rep.fail(f"{group} breadth: page {page}, worked out again {mine}")
    else:
        rep.good(f"{group} breadth ({page:.1f}% Rising on {D}) worked out a second time with separate code: {mine:.1f}%")
    wrong = [r.ticker for r in df.itertuples() if r.ticker in frames and pct(r.close, frames[r.ticker]["Close"].iloc[-1]) > 0.001]
    if wrong:
        rep.fail(f"table prices don't match the checked prices: {', '.join(wrong[:10])}")
    else:
        rep.good(f"all {len(df):,} table prices are the checked {D} prices")
    bench = getattr(S, "BENCH", "SPY")
    b = etf_frames.get(bench)
    ref = frames.get(bench) if bench in frames else None
    want = getattr(rep, "spy", None) or (float(ref["Close"].iloc[-1]) if ref is not None else None)
    tol = TOL["live"] if getattr(rep, "live", False) else 0.01      # a run during the session: prices move between downloads
    if b is None or last_day(b) != day or (want and pct(b["Close"].iloc[-1], want) > tol):
        rep.fail(f"the {bench} chart's price isn't the checked {D} price")
    else:
        rep.good(f"the {bench} price on the charts and Market tab ({float(b['Close'].iloc[-1]):,.2f}) is the checked {D} price")
    if rep.bad:
        sys.exit("The worked-out numbers don't check out:\n  " + "\n  ".join(rep.bad) + "\nNot publishing; the last good page stays up.")


# ------------------------------------------------------------------ crypto (crypto/screener.py)
def check_coins(S, frames, day):
    """The price checks for the Crypto page: `day` is the last complete UTC day. Leaves out coins without a real bar
    or whose price doesn't verify. Retries, then exits. -> Report."""
    for attempt in range(1, TRIES + 1):
        print(f"Checking the prices (try {attempt} of {TRIES})...", flush=True)
        rep = Report("crypto", day)
        _check_coins_once(S, rep, frames, day)
        if not rep.bad:
            return rep
        if attempt < TRIES:
            print(f"  waiting {WAIT // 60} minutes and downloading again", flush=True)
            time.sleep(WAIT)
            frames.update(S.download(list(frames)))
    sys.exit("The prices still don't check out:\n  " + "\n  ".join(rep.bad) + "\nNot publishing; the last good page stays up.")


def _check_coins_once(S, rep, frames, day):
    D = f"{md(day)} (UTC)"
    n = len(frames)
    old = [t for t, d in frames.items() if last_day(d) < day]
    copy = [t for t, d in frames.items() if last_day(d) == day and stale(d)]
    for big in ("BTC", "ETH"):
        d = frames.get(big)
        if d is None or last_day(d) != day or stale(d):
            rep.fail(f"{big} has no real bar for {D}")
    fresh = n - len(old) - len(copy)
    if fresh < MIN_FRESH * n:
        rep.fail(f"only {fresh} of {n} coins have a real bar for {D} so far (the feed is behind)")
    if rep.bad:
        return
    setups = [t for t, d in frames.items() if t not in old + copy and (r := S.analyze(t, d)) and r.get("setup")]
    rest = sorted(set(frames) - set(setups) - {"BTC", "ETH"} - set(old) - set(copy))
    jumps = [t for t in rest if len(frames[t]) > 1 and pct(frames[t]["Close"].iloc[-1], frames[t]["Close"].iloc[-2]) >= JUMP]
    rnd = random.Random(day.toordinal()).sample(sorted(set(rest) - set(jumps)), min(SAMPLE, len(rest) - len(jumps)))
    todo = list(dict.fromkeys(["BTC", "ETH"] + setups + jumps + rnd))
    bad, unc, m, srcs = [], [], 0, set()
    for t in todo:
        theirs, src = coin_daily(t)
        c = theirs.get(day)
        time.sleep(0.15)
        if c is None:
            unc.append(t)
            continue
        srcs.add(src)
        mine = float(frames[t]["Close"].iloc[-1])
        if pct(mine, c) <= (TOL["coin_big"] if t in ("BTC", "ETH") else TOL["coin"]):
            m += 1
        else:
            bad.append((t, mine, c, src))
    big_bad = [b for b in bad if b[0] in ("BTC", "ETH")] + [(t, 0, 0, "no answer") for t in unc if t in ("BTC", "ETH")]
    if big_bad:
        rep.fail("BTC / ETH not confirmed: " + ", ".join(f"{t} {a:,.2f} vs {s} {b:,.2f}" for t, a, b, s in big_bad))
        return
    k = m + len(bad)
    if len(unc) > 0.5 * len(todo):        # many smaller coins aren't on Coinbase or Binance
        rep.fail(f"Coinbase and Binance couldn't confirm {len(unc)} of {len(todo)} coin prices (they may be down)")
        return
    if k and len(bad) > MAX_BAD * k:
        rep.fail(f"{len(bad)} of {k} coin prices disagree with {'/'.join(sorted(srcs))}: "
                 + ", ".join(f"{t} {a:.4g} vs {b:.4g}" for t, a, b, _ in bad[:15]))
        return
    rep.good(f"BTC and ETH have a real bar for {D}, and their closes match {'/'.join(sorted(srcs))} (within {TOL['coin_big']}%)")
    for t in old:
        rep.drop(t, f"no bar for {D}"); frames.pop(t, None)
    for t in copy:
        rep.drop(t, f"bar for {D} is a copy of the day before"); frames.pop(t, None)
    rep.good(f"{fresh} of {n} coins have a real bar for {D}" + (f"; {len(old) + len(copy)} without one are left out" if old or copy else ""))
    for t, a, b, s in bad:
        rep.drop(t, f"Yahoo {a:.4g} vs {s} {b:.4g}"); frames.pop(t, None)
    unc_set = [t for t in unc if t in setups]
    ns = len(setups) - len([t for t in unc if t in setups])
    parts = [f"all {ns} buy setups that trade there" if ns else "", f"{len(jumps)} big one-day moves" if jumps else "", f"{len(rnd)} at random"]
    rep.good(f"{m} of {k} coin closes checked against {' and '.join(sorted(srcs))} match within {TOL['coin']}% "
             f"({', '.join(x for x in parts if x)})"
             + (f"; left out because they didn't match: {', '.join(t for t, *_ in bad)}" if bad else "")
             + (f"; {len(unc_set)} setups only trade elsewhere and were checked on Yahoo alone ({', '.join(unc_set)})" if unc_set else ""))


# ------------------------------------------------------------------ the check line on the pages
CSS = (".vchk{max-width:1200px;margin:6px auto 0;padding:0 14px;font-size:12.5px}.vchk summary{color:#14804a;font-weight:700;cursor:pointer}"
       ".vchk ul{margin:4px 0 6px;padding-left:20px;color:#444}.vchk li{margin:2px 0}.vchk .lo{color:#666}")


def page_line(man):
    """The green "Data checked" line (with every check listed) for the top of a page."""
    lo = man.get("left_out") or {}
    items = "".join(f"<li>{H.escape(c)}</li>" for c in man["checks"])
    if lo:
        items += (f'<li class="lo">Left out of this page ({len(lo)}): '
                  + "; ".join(f"{H.escape(t)}: {H.escape(w)}" for t, w in list(lo.items())[:40])
                  + (f"; and {len(lo) - 40} more" if len(lo) > 40 else "") + "</li>")
    items += "<li>Then the finished page was checked against these numbers before it went live.</li>"
    return (f'<div class="vchk" id="data-check"><details><summary>✓ Data checked {H.escape(man["stamp"])} for '
            f'{md(dt.date.fromisoformat(man["day"]))}, {man["day"][:4]}: {len(man["checks"])} checks passed</summary><ul>{items}</ul></details></div>')


# The health line (Dec 8 2026, user: a stale page must never look current). The reader's browser compares the page's
# data day with the clock: green "Up to date" while it holds the newest close, red "OUT OF DATE" once a newer close
# should be on it (stocks: 6:30 PM New York on market days; coins: 4:00 UTC). It re-checks every minute, so a tab left
# open turns red too. Market holidays come from health.py.
# own class names: the pages already use .ok / .bad for their small round check marks (22px wide), which squeezed it
HCSS = ("#health{display:block;box-sizing:border-box;width:auto;height:auto;max-width:1200px;margin:8px auto 0;padding:6px 14px;"
        "border-radius:0;font-size:12.5px;font-weight:600;line-height:1.4;text-align:left}"
        "#health.vh-ok{background:none;color:#14804a}#health.vh-bad{background:#c62828;color:#fff;font-size:14px;border-radius:8px;margin:8px 10px 0}")
HJS = r"""<script>(function(){var K=%s,D=%s,P=%s,HOL=%s;
function z(d,tz){var o={};new Intl.DateTimeFormat('en-US',{timeZone:tz,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(d).forEach(function(p){o[p.type]=p.value});return o}
function iso(o){return o.year+'-'+o.month+'-'+o.day}
function add(s,n){var d=new Date(s+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10)}
function trd(s){var w=new Date(s+'T12:00:00Z').getUTCDay();return w>0&&w<6&&HOL.indexOf(s)<0}
function md(s){return new Date(s+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:'short',month:'short',day:'numeric',year:'numeric'})}
function ct(d){return d.toLocaleString('en-US',{timeZone:'America/Chicago',weekday:'short',month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'})+' CT'}
function run(){var now=new Date(),want,due,el=document.getElementById('health');if(!el)return;
if(K=='crypto'){var u=z(now,'UTC'),t=iso(u),h=+u.hour;want=add(t,h<4?-2:-1);due=ct(new Date(add(want,2)+'T04:00:00Z'))}
else{var n=z(now,'America/New_York'),t=iso(n),m=+n.hour*60+ +n.minute;want=(trd(t)&&m>=18*60+30)?t:add(t,-1);while(!trd(want))want=add(want,-1);
var nx=add(want,1);while(!trd(nx))nx=add(nx,1);due=md(nx)+', 5:30 PM CT'}
var ok=D>=want;el.className=ok?'vh-ok':'vh-bad';
el.textContent=ok?('✓ Up to date: '+md(D)+' close. Next by '+due+'.')
:('⚠ OUT OF DATE: this is the '+md(D)+' close; the '+md(want)+' close is missing. Don’t trade off it.')}
run();setInterval(run,60000)})();</script>"""


def health_line(man):
    import health
    return ('<div class="vh-ok" id="health">Built from the '
            f'{md(dt.date.fromisoformat(man["day"]))}, {man["day"][:4]} close.</div>'
            + HJS % (json.dumps(man.get("page", "stocks")), json.dumps(man["day"]), json.dumps(man["stamp"]),
                     json.dumps(sorted(d.isoformat() for d in health.HOLIDAYS))))


def add_line(html, man):
    """Put the health line and the check line under the page's header and the check token in its <head>."""
    html = html.replace("<head>", f'<head><meta name="data-check" content="{man["token"]}">', 1)
    html = html.replace("</style>", CSS + HCSS + "</style>", 1)
    return html.replace("</header>", "</header>" + health_line(man) + page_line(man), 1)


# ------------------------------------------------------------------ checking the finished pages
def page_problems(text, man, name):
    day = dt.date.fromisoformat(man["day"])
    out = []
    if f'name="data-check" content="{man["token"]}"' not in text:
        out.append(f"{name}: doesn't carry this run's check stamp")
    body = re.sub(r'<div class="vchk" id="data-check">.*?</details></div>', "", text, flags=re.S)
    body = re.sub(r'<div class="vh-[a-z]+" id="health">.*?</script>', "", body, flags=re.S)
    if f"{day:%b} {day.day}" not in body:
        out.append(f"{name}: doesn't show the date {day:%b} {day.day}")
    for k, v in (man.get("expect") or {}).get(name, {}).items():
        if v not in text:
            out.append(f"{name}: missing {k} ({v})")
    return out


def check_site(site, man, pages):
    probs = []
    for p in pages:
        f = Path(site) / p
        if not f.exists():
            probs.append(f"{p}: missing")
            continue
        probs += page_problems(f.read_text(encoding="utf-8", errors="replace"), man, p)
    sj = Path(site) / "data" / "signals.json"
    if "index.html" in pages and sj.exists():
        if json.loads(sj.read_text(encoding="utf-8")).get("asof") != man["day"]:
            probs.append("data/signals.json (the search bar) is for another day")
    for t, c in (man.get("charts") or {}).items():   # the pop-up chart files carry the checked prices
        f = Path(site) / "data" / f"{t}.json"
        if not f.exists():
            probs.append(f"data/{t}.json missing")
            continue
        s = f.read_text(encoding="utf-8")
        if man["day"] not in s or not re.search(rf"\b{re.escape(c)}\b", s):
            probs.append(f"data/{t}.json doesn't hold the checked {man['day']} close {c}")
    return probs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["site", "live"])
    ap.add_argument("--site", default="site")
    ap.add_argument("--url")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--pages", nargs="+", default=["index.html"])
    ap.add_argument("--wait", type=int, default=900, help="live: seconds to wait for the new files to show up")
    a = ap.parse_args()
    man = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
    if a.mode == "site":
        probs = check_site(a.site, man, a.pages)
        if probs:
            sys.exit("The finished page doesn't match the checked data, not publishing:\n  " + "\n  ".join(probs))
        print(f"Finished pages match the checked data ({man['token']}): {', '.join(a.pages)}")
        return
    import requests
    t0, probs = time.time(), ["not tried"]
    while time.time() - t0 < a.wait:
        probs = []
        for p in a.pages:
            try:
                r = requests.get(a.url.rstrip("/") + "/" + p.replace("index.html", ""), params={"v": int(time.time())},
                                 headers={"Cache-Control": "no-cache"}, timeout=30)
                probs += page_problems(r.text, man, p) if r.status_code == 200 else [f"{p}: HTTP {r.status_code}"]
            except Exception as e:
                probs.append(f"{p}: {e}")
        if not probs:
            print(f"The live site serves the checked pages ({man['token']}): {', '.join(a.pages)}")
            return
        time.sleep(30)
    sys.exit("The live site doesn't show the checked pages:\n  " + "\n  ".join(probs))


if __name__ == "__main__":
    main()
