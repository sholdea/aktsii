#!/usr/bin/env python3
"""Catalyst Radar paper test. Run after the US close: updates open paper trades,
scans for new spikes, looks up the cause in news headlines, writes radar.json."""
import json, pathlib, re, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

# Frozen rules of exam No. 2
MIN_RISE, MIN_VOLX, MIN_PRICE = 0.08, 3.0, 2.0
MIN_DOLLAR_VOL = 500_000          # average of 20 days before the spike
POSITION, COST, STOP = 208.33, 0.007, 0.12
MAX_OPEN, CAPITAL, DAYS, TRAIL = 5, 5000.0, 10, 0.15
PATH = pathlib.Path(__file__).with_name("radar.json")

CAUSES = [  # first match wins
    ("отчёт", r"earnings|quarter(ly)? results|results for|reports .*results|guidance|revenue (rose|jump|up)"),
    ("регулятор", r"\bFDA\b|approval|approves|clearance|phase [123]|clinical|trial (results|data)"),
    ("контракт", r"contract|agreement|partnership|partners with|collaboration|awarded|order\b|acquir|merger|to sell"),
    ("слух", r"reportedly|rumou?r|stake|in talks|considering"),
    ("тема", r"\bAI\b|crypto|bitcoin|quantum|drone|nuclear|rare earth"),
]
BUYOUT = (r"to be acquired|agrees to be acquired|to be bought|buyout|take[- ]private|"
          r"per share in cash|in cash per share|tender offer")

def get(url, tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code != 429 or n == tries - 1:
                raise
            time.sleep(10 * (n + 1))
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(2)

def universe():
    out = []
    for name in ("nasdaqlisted", "otherlisted"):
        lines = get(f"https://www.nasdaqtrader.com/dynamic/SymDir/{name}.txt").splitlines()
        head = lines[0].split("|")
        for line in lines[1:-1]:
            row = dict(zip(head, line.split("|")))
            sym = row.get("Symbol") or row.get("ACT Symbol") or ""
            title = row.get("Security Name", "")
            if (row.get("ETF") == "Y" or row.get("Test Issue") == "Y"
                    or not re.fullmatch(r"[A-Z]{1,5}", sym)
                    or re.search(r"warrant|\bright|\bunit|preferred|notes? due|fund", title, re.I)):
                continue
            out.append(sym)
    return sorted(set(out))

def bars(symbol, span="1y"):
    """Daily bars of finished sessions: [date, open, high, low, close, volume]."""
    res = json.loads(get("https://query1.finance.yahoo.com/v8/finance/chart/"
                         f"{symbol}?range={span}&interval=1d"))["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    now = datetime.now(timezone.utc)
    out = []
    for i, ts in enumerate(res.get("timestamp") or []):
        day = datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
        row = [q[k][i] for k in ("open", "high", "low", "close", "volume")]
        if None in row or day > now.date().isoformat():
            continue
        if day == now.date().isoformat() and now.hour < 22:
            continue
        out.append([day] + row)
    return out

def spike(series, day):
    i = next((n for n, b in enumerate(series) if b[0] == day), None)
    if i is None or i < 20:
        return None
    last, prev, past = series[i], series[i - 1], series[i - 20:i]
    avg_vol = sum(b[5] for b in past) / 20
    if not avg_vol or not prev[4]:
        return None
    rise, volx = last[4] / prev[4] - 1, last[5] / avg_vol
    dollars = sum(b[4] * b[5] for b in past) / 20
    if (rise < MIN_RISE or volx < MIN_VOLX or last[4] < MIN_PRICE
            or dollars < MIN_DOLLAR_VOL):
        return None
    return {"price": round(last[4], 4), "rise": round(rise * 100, 1),
            "volx": round(volx, 1), "dollars": round(dollars)}

def cause(symbol, day):
    """(type, headline, link, buyout) from headlines around the spike day."""
    res = json.loads(get("https://query1.finance.yahoo.com/v1/finance/search?"
                         + urllib.parse.urlencode({"q": symbol, "newsCount": 10,
                                                   "quotesCount": 0})))
    end = datetime.fromisoformat(day + "T23:59:00+00:00").timestamp()
    news = [n for n in res.get("news", [])
            if symbol in (n.get("relatedTickers") or [])
            and len(n["relatedTickers"]) <= 3
            and end - 3 * 86400 < n.get("providerPublishTime", 0) < end + 6 * 3600]
    buyout = any(re.search(BUYOUT, n["title"], re.I) for n in news)
    for kind, pattern in CAUSES:
        for n in news:
            if re.search(pattern, n["title"], re.I):
                return kind, n["title"], n.get("link"), buyout
    return "без причины", "", None, buyout

def trade(series, signal_day):
    """Apply the rules from the next day's open. Within one day the stop is
    assumed to come before a target; gaps fill at the open."""
    after = [b for b in series if b[0] > signal_day]
    if not after:
        return None
    entry = after[0][1]
    left, got, peak, stage = 1.0, 0.0, entry, 0
    path, reason = {}, None
    def sell(part, price):
        nonlocal left, got
        got += part * POSITION * (price / entry - 1) - part * POSITION * (price / entry) * COST
        left -= part
    for n, (day, o, high, low, close, _) in enumerate(after, 1):
        floor = peak * (1 - TRAIL) if stage == 2 else entry * (1 - STOP)
        if low <= floor:
            reason = "трейлинг" if stage == 2 else "стоп"
            sell(left, min(o, floor))
        else:
            if stage == 0 and high >= entry * 1.25:
                sell(.5, max(o, entry * 1.25)); stage = 1
            if stage == 1 and high >= entry * 1.5:
                sell(.25, max(o, entry * 1.5)); stage = 2
            peak = max(peak, high)
            if n >= DAYS and stage < 2:
                reason = "время"
                sell(left, close)
        value = got - POSITION * COST
        if left > 1e-9:
            value += left * POSITION * (close / entry - 1)
        path[day] = round(value, 2)
        if left <= 1e-9:
            break
    return {"entryDate": after[0][0], "entry": round(entry, 4), "closed": left <= 1e-9,
            "exit": reason, "result": path[max(path)], "path": path}

def fill_slots(signals):
    """Decide once which signals with a cause enter the portfolio (max 5 open)."""
    for s in sorted(signals, key=lambda x: (x["date"], -x["dollars"])):
        if "taken" in s or not s.get("trade"):
            continue
        day = s["trade"]["entryDate"]
        busy = sum(1 for o in signals if o.get("taken") and
                   (not o["trade"]["closed"] or max(o["trade"]["path"]) >= day))
        s["taken"] = s["type"] != "без причины" and not s["buyout"] and busy < MAX_OPEN

def equity(signals, spy, start):
    taken = [s["trade"]["path"] for s in signals if s.get("taken")]
    base = next(b[4] for b in spy if b[0] == start)
    out = []
    for b in spy:
        if b[0] < start:
            continue
        value = CAPITAL
        for path in taken:
            seen = [d for d in path if d <= b[0]]
            if seen:
                value += path[max(seen)]
        out.append({"d": b[0], "v": round(value, 2), "sp": round(CAPITAL * b[4] / base, 2)})
    return out

def safe_bars(symbol):
    try:
        return symbol, bars(symbol)
    except Exception:
        return symbol, None

def main():
    data = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {"signals": []}
    spy = bars("SPY", "2y")
    day = spy[-1][0]
    start = data.get("start") or day
    spy_days = [b for b in spy if b[0] >= start]
    if not spy_days or spy_days[0][0] != start:
        raise SystemExit("S&P 500 history no longer reaches the start date")
    symbols = universe()
    if len(symbols) < 4000:
        raise SystemExit(f"stock list too short: {len(symbols)}")
    with ThreadPoolExecutor(6) as pool:
        market = dict(pool.map(safe_bars, symbols))
    fresh = sum(1 for v in market.values() if v and v[-1][0] == day)
    print(f"{day}: {fresh} of {len(symbols)} stocks have today's prices")
    if fresh < 0.8 * len(symbols):
        raise SystemExit("too many prices missing, nothing saved")
    known = {(s["date"], s["ticker"]) for s in data["signals"]}
    for sym, series in market.items():
        found = series and (day, sym) not in known and spike(series, day)
        if not found:
            continue
        kind, title, link, buyout = cause(sym, day)   # an error aborts the run
        data["signals"].append({"date": day, "ticker": sym, "type": kind,
                                "headline": title, "link": link, "buyout": buyout, **found})
        time.sleep(0.3)
    for s in data["signals"]:
        if s.get("trade", {}).get("closed"):
            continue                       # closed results are never rewritten
        series = market.get(s["ticker"]) or safe_bars(s["ticker"])[1]
        result = series and trade(series, s["date"])
        if result:
            old = s.get("trade", {}).get("path", {})
            result["path"] = {**old, **result["path"]}
            s["trade"] = result
    fill_slots(data["signals"])
    data.update(start=start, updated=day, scanned=fresh,
                equity=equity(data["signals"], spy, start))
    PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print("signals total:", len(data["signals"]))

if __name__ == "__main__":
    main()
