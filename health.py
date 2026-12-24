"""Is each page current? The market calendar, the live pages' data days, and the run plan the Clock workflow follows.

    python health.py need stocks|crypto      -> prints "run" or "skip: why" (exit 0 either way)
    python health.py live stocks|crypto      -> the data day the live page carries
    python health.py clock --start EPOCH --until EPOCH   (the Clock workflow: start runs on time, re-run what didn't publish)

GitHub's own schedules fire hours late on this repo (Nov 9 - Dec 8 2026: the 4:15 PM CT nightly ran 2 to 23 hours late,
the 30-minute paper runs fired about twice a day), so the Clock workflow keeps the time and starts the other workflows
itself. Their own schedules stay as backups and only run when the live page is behind (see `need`).
"""
import datetime as dt
import json
import re
import subprocess
import sys
import time
import urllib.request
import zoneinfo

NY = zoneinfo.ZoneInfo("America/New_York")
UTC = dt.timezone.utc
SITE = "https://txcoproducts-lang.github.io/Swing-Screener-/"
PAGE = {"stocks": SITE, "crypto": SITE + "crypto/"}

# NYSE full-day closures (nyse.com holidays page). Past 2027 only weekends are known: add the next year's here.
HOLIDAYS = {dt.date.fromisoformat(d) for d in (
    "2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 2026-11-26 2026-12-25 "
    "2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 2027-09-06 2027-11-25 2027-12-24").split()}

STOCK_RUN = dt.time(17, 0)       # the nightly starts 5:00 PM New York (4:00 PM CT), after the official closing prices are out
STOCK_DUE = dt.time(18, 30)      # the page counts as late from 6:30 PM New York (5:30 PM CT)
CRYPTO_RUN = dt.time(1, 30)      # 01:30 UTC: Yahoo had no Dec 8 coin bar yet at 00:47-01:02 UTC Dec 9, so not 00:30
CRYPTO_DUE = dt.time(4, 0)


def trading_day(d):
    return d.weekday() < 5 and d not in HOLIDAYS


def last_close(kind, now=None):
    """The newest day whose closing data the page can have: stocks = last trading day closed (4:15 PM New York) by
    `now`; crypto = the last complete UTC day."""
    now = now or dt.datetime.now(UTC)
    if kind == "crypto":
        return (now.astimezone(UTC) - dt.timedelta(minutes=15)).date() - dt.timedelta(days=1)
    t = now.astimezone(NY)
    d = t.date() if t.time() >= dt.time(16, 15) else t.date() - dt.timedelta(days=1)
    while not trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def in_session(now=None):
    t = (now or dt.datetime.now(UTC)).astimezone(NY)
    return trading_day(t.date()) and dt.time(9, 25) <= t.time() < dt.time(16, 15)


def live_day(kind):
    """The data day the live page carries (from its data-check stamp), or None if it can't be read."""
    for _ in range(3):
        try:
            req = urllib.request.Request(f"{PAGE[kind]}?v={int(time.time())}", headers={"Cache-Control": "no-cache"})
            html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
            m = re.search(r'name="data-check" content="(\d{4}-\d\d-\d\d)@', html)
            return dt.date.fromisoformat(m.group(1)) if m else None
        except Exception:
            time.sleep(10)
    return None


def need(kind, now=None):
    """'run' if the live page is behind the newest close; else 'skip: why'. A stock run never starts while the market
    is open: it would build the page from half a day's prices."""
    now = now or dt.datetime.now(UTC)
    want, have = last_close(kind, now), live_day(kind)
    if have and have >= want:
        return f"skip: the live {kind} page already has the {want} close"
    if kind == "stocks" and in_session(now):
        return f"skip: the market is open (the live page has {have}, the {want} close is next built after 4:15 PM New York)"
    return "run"


def open_day():
    """The trading day the live Open page is for, or None if it can't be read (a page with the red "Not updated" banner
    still carries its old day)."""
    for _ in range(3):
        try:
            html = urllib.request.urlopen(f"{SITE}open/?v={int(time.time())}", timeout=30).read().decode("utf-8", "replace")
            m = re.search(r'name="open-day" content="(\d{4}-\d\d-\d\d)"', html)
            return dt.date.fromisoformat(m.group(1)) if m else None
        except Exception:
            time.sleep(10)
    return None


# ------------------------------------------------------------------ the Clock workflow
def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True)


def busy(wf):
    r = gh("run", "list", "--workflow", wf, "--limit", "10", "--json", "status", "-q", "[.[].status]")
    try:
        return any(s in ("queued", "in_progress", "waiting", "pending", "requested") for s in json.loads(r.stdout or "[]"))
    except ValueError:
        return False


def open_building():
    """Is an Open rundown run building the page right now (and not just waiting for the next open)?"""
    ids = gh("run", "list", "--workflow", "open.yml", "--limit", "10", "--json", "databaseId,status",
             "-q", '.[] | select(.status != "completed") | .databaseId').stdout.split()
    return any(gh("run", "view", i, "--json", "jobs", "-q", '[.jobs[] | select(.name == "build" and .status == "in_progress")] | length')
               .stdout.strip() not in ("", "0") for i in ids)


def dispatch(wf, *fields):
    for i in range(6):
        r = gh("workflow", "run", wf, *sum((["-f", f] for f in fields), []))
        if r.returncode == 0:
            print(f"{dt.datetime.now(NY):%a %b %d %H:%M} New York: started {wf} {' '.join(fields)}", flush=True)
            return True
        print(f"starting {wf} failed (try {i + 1}): {r.stderr.strip()}", flush=True)
        time.sleep(20 * (i + 1))
    print(f"::error::Could not start {wf}", flush=True)
    return False


def plan(start, until):
    """Every (time, job) due in [start, until)."""
    ev = []
    d = start.astimezone(NY).date() - dt.timedelta(days=1)
    # one extra day: UTC-timed jobs (crypto 01:30 UTC) fall on the next date's list but the evening before in New York
    while dt.datetime.combine(d, dt.time(0), NY) - dt.timedelta(days=1) < until:
        at = lambda h, m, z=NY: dt.datetime.combine(d, dt.time(h, m), z)
        for h in range(10, 18):                       # paper accounts: 10:05 AM - 5:35 PM New York, every 30 minutes
            for m in (5, 35):
                if trading_day(d):
                    ev.append((at(h, m), "paper"))
                ev.append((at(h, m), "crypto-paper"))     # coins trade every day
        if trading_day(d):
            ev.append((at(9, 5), "movers"))               # opening movers alerts: start one if its own chain broke
            ev.append((at(9, 20), "open"))                # the Open page: restart its wait for 9:35 if its own chain broke
            for h, m in ((9, 55), (10, 20), (11, 0), (12, 0)):   # and build it if the live page still isn't the day's
                ev.append((at(h, m), "open-check"))
            ev.append((at(STOCK_RUN.hour, STOCK_RUN.minute), "stocks"))
            for h, m in ((18, 15), (19, 30), (21, 0), (23, 0)):  # backups: re-run if the page still isn't the day's close
                ev.append((at(h, m), "stocks-check"))
            n = d + dt.timedelta(days=1)                  # and before the next morning's open
            for h, m in ((6, 0), (8, 30)):
                ev.append((dt.datetime.combine(n, dt.time(h, m), NY), "stocks-check"))
        ev.append((at(CRYPTO_RUN.hour, CRYPTO_RUN.minute, UTC), "crypto"))
        for h, m in ((2, 30), (4, 0), (6, 0), (9, 0), (13, 0)):
            ev.append((at(h, m, UTC), "crypto-check"))
        d += dt.timedelta(days=1)
    return sorted((t, j) for t, j in ev if start <= t < until)


def fire(job):
    if job == "paper":
        dispatch("paper.yml", "dry_run=false")
    elif job == "crypto-paper":
        dispatch("crypto-paper.yml", "dry_run=false")
    elif job == "movers":
        if busy("movers.yml"):
            print("movers: the Opening movers run is already going", flush=True)
        else:
            dispatch("movers.yml", "mode=now")
    elif job == "open":
        if busy("open.yml"):
            print("open: the Open rundown is already waiting", flush=True)
        else:
            dispatch("open.yml", "wait=true")
    elif job == "open-check":
        day, today = open_day(), dt.datetime.now(NY).date()
        if day == today:
            print(f"open-check: the live Open page is already for {today}", flush=True)
        elif open_building():
            print(f"open-check: the live Open page is for {day}, a build is going", flush=True)
        else:
            dispatch("open.yml", "wait=false")
    else:
        kind = "stocks" if job.startswith("stocks") else "crypto"
        wf = "nightly.yml" if kind == "stocks" else "crypto-nightly.yml"
        why = need(kind)
        if why != "run":
            print(f"{job}: {why}", flush=True)
        elif busy(wf):
            print(f"{job}: a {wf} run is already going", flush=True)
        else:
            dispatch(wf)


def clock(start, until):
    start, until = (dt.datetime.fromtimestamp(x, UTC) for x in (start, until))
    todo = plan(start, until)
    print(f"This run covers {start.astimezone(NY):%a %b %d %H:%M} - {until.astimezone(NY):%a %b %d %H:%M} New York: "
          + (", ".join(f"{t.astimezone(NY):%H:%M} {j}" for t, j in todo) or "nothing due"), flush=True)
    for t, job in todo:
        wait = (t - dt.datetime.now(UTC)).total_seconds()
        if wait > 0:
            time.sleep(wait)
        fire(job)
    wait = (until - dt.datetime.now(UTC)).total_seconds()
    if wait > 0:
        time.sleep(wait)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "need":
        print(need(sys.argv[2]))
    elif cmd == "live":
        print(live_day(sys.argv[2]))
    elif cmd == "clock":
        a = dict(zip(sys.argv[2::2], sys.argv[3::2]))
        clock(int(a["--start"]), int(a["--until"]))
    else:
        sys.exit(__doc__)
