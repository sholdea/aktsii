#!/usr/bin/env python3
"""Catalyst Radar paper test. Run after the US close: updates open paper trades,
scans for new spikes, looks up the cause in news headlines, writes radar.json."""
import json, pathlib, re, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

# Frozen rules of exam No. 2. Cause rules tightened 2026-12-29, before any
# entry (0 taken, 0 closed): only a STRONG confirmed cause may enter.
MIN_RISE, MIN_VOLX, MIN_PRICE = 0.08, 3.0, 2.0
MIN_DOLLAR_VOL = 500_000          # average of 20 days before the spike
MAX_RISE_5D = 0.60                # no chasing: +60% in 5 trading days = no entry
POSITION, COST, STOP = 208.33, 0.007, 0.12
MAX_OPEN, CAPITAL, DAYS, TRAIL = 5, 5000.0, 10, 0.15
PATH = pathlib.Path(__file__).with_name("radar.json")
# Exam criterion, fixed 2026-12-29 before the first entries: 30 closed trades
# or 6 months, whichever the exam reaches; pass = better than the S&P 500
# after costs and drawdown no deeper than -15%, otherwise reject the strategy.
EXAM = {"fixed": "2026-12-29", "closedTrades": 30, "months": 6,
        "benchmark": "S&P 500 after costs", "maxDrawdownPct": -15}

# Doubt = no entry: rumour/hedging words or a question headline veto any cause.
WEAK_VETO = (r"reportedly|rumou?r|speculat|in talks|considering|exploring|"
             r"\bmay\b|\bcould\b|\bmight\b|weighs|mulls|eyes\b|potential(ly)?\b")
# Strong causes require concrete event wording, not one theme word.
STRONG = [  # first match wins; (type, pattern)
    ("отчёт", r"\b(beats?|tops?|exceeds?|surpass\w*)\b.{0,40}\b(estimates?|expectations?|forecasts?|consensus)\b"
              r"|\b(raises?|raised|boosts?|lifts?)\b.{0,30}\b(guidance|outlook|forecast)\b"
              r"|\b(earnings|eps|revenue|profit)\b.{0,30}\b(beat|beats|above|tops?)\b"
              r"|\breports?\b.{0,30}\b(record|strong)\b.{0,20}\b(revenue|earnings|profit|sales)\b"),
    ("регулятор", r"\bFDA\b.{0,40}\b(approv\w+|clearance|grants?)\b"
                  r"|\b(approv\w+|clearance)\b.{0,30}\bFDA\b"
                  r"|\bphase [123]\b.{0,60}\b(met|meets|positive|success\w*)\b.{0,30}\b(endpoint|results?|data)\b"
                  r"|\b(wins?|receives?|gets?)\b.{0,30}\b(FDA|regulatory)\b.{0,20}\b(approval|clearance)\b"),
    ("продажа актива", r"\b(sells?|sold|agrees to sell|to sell)\b.{0,50}\b(unit|division|business|assets?|stake|subsidiary)\b.{0,40}(\$|for\b)"
                       r"|\bsale of\b.{0,40}\b(unit|division|business|assets?)\b.{0,40}\$"),
    ("контракт", r"\b(wins?|secures?|awarded|receives?|lands?|signs?|gets?)\b.{0,50}\b(contract|order|deal|agreement)\b"
                 r"|\b(contract|order)\b.{0,30}\b(worth|valued at)\b.{0,20}\$"
                 r"|\$[\d.,]+\s*(million|billion|m|bn)?\b.{0,30}\b(contract|order|deal)\b"
                 r"|\bpartners? with [A-Z][\w&.-]+|\bpartnership with [A-Z][\w&.-]+"),
    ("выкуп/дивиденд", r"\b(announces?|authori[sz]es?|approves?)\b.{0,40}\$[\d.,]+\s*(million|billion|m|bn)?\b.{0,30}\b(buyback|share repurchase)\b"
                       r"|\b(raises?|increases?|boosts?)\b.{0,20}\bdividend\b.{0,30}(\$|%|percent)"
                       r"|\bdeclares?\b.{0,30}\$[\d.]+\b.{0,20}\bdividend\b"),
    ("инсайдер", r"\b(insider|director|ceo|cfo|executive)\b.{0,30}\b(buys?|bought|purchases?|buying)\b.{0,40}(shares?|stock|\$)"
                 r"|\b13D\b.{0,50}\b(stake|%)\b|\breports?\b.{0,30}[\d.]+%\s*stake\b"
                 r"|\bactivist\b.{0,40}\b(stake|13D)\b"),
]
# Observation only, never an entry: theme/sector, rumour, analyst opinion.
WEAK = [
    ("слух", r"reportedly|rumou?r|speculat|in talks|considering|exploring|\bmay\b|\bcould\b|weighs|mulls"),
    ("мнение", r"analyst|price target|upgrade|downgrade|rating|fully priced|overvalued|undervalued|durability test|looks? (cheap|expensive)"),
    ("тема", r"\bAI\b|crypto|bitcoin|quantum|drone|nuclear|rare earth|stocks (jump|rise|surge|soar)|sector|investors? (notice|attention)"),
]
BUYOUT = (r"to be acquired|agrees to be acquired|to be bought|buyout|take[- ]private|"
          r"per share in cash|in cash per share|tender offer")

def classify(title):
    """(type, strong) for one headline. Doubt = weak, observation only."""
    if not title:
        return "без причины", False
    if title.strip().endswith("?") or re.search(WEAK_VETO, title, re.I):
        for kind, pattern in WEAK:
            if re.search(pattern, title, re.I):
                return kind, False
        return "слух", False
    for kind, pattern in STRONG:
        if re.search(pattern, title, re.I):
            return kind, True
    for kind, pattern in WEAK:
        if re.search(pattern, title, re.I):
            return kind, False
    return "без причины", False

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
    rise5 = last[4] / series[i - 5][4] - 1 if series[i - 5][4] else 0
    return {"price": round(last[4], 4), "rise": round(rise * 100, 1),
            "rise5": round(rise5 * 100, 1), "chase": rise5 >= MAX_RISE_5D,
            "volx": round(volx, 1), "dollars": round(dollars)}

def cause(symbol, day):
    """(type, strong, headline, link, buyout) from headlines around the spike.
    A strong cause in any headline wins; otherwise the first weak label."""
    res = json.loads(get("https://query1.finance.yahoo.com/v1/finance/search?"
                         + urllib.parse.urlencode({"q": symbol, "newsCount": 10,
                                                   "quotesCount": 0})))
    end = datetime.fromisoformat(day + "T23:59:00+00:00").timestamp()
    news = [n for n in res.get("news", [])
            if symbol in (n.get("relatedTickers") or [])
            and len(n["relatedTickers"]) <= 3
            and end - 3 * 86400 < n.get("providerPublishTime", 0) < end + 6 * 3600]
    buyout = any(re.search(BUYOUT, n["title"], re.I) for n in news)
    weak = None
    for n in news:
        kind, strong = classify(n["title"])
        if strong:
            return kind, True, n["title"], n.get("link"), buyout
        if weak is None and kind != "без причины":
            weak = (kind, False, n["title"], n.get("link"), buyout)
    return weak or ("без причины", False, "", None, buyout)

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
    """Decide once which signals enter: strong cause only, no buyout,
    no chasing (+60% in 5 days), max 5 open. Weak causes stay shadow."""
    for s in sorted(signals, key=lambda x: (x["date"], -x["dollars"])):
        if "taken" in s or not s.get("trade"):
            continue
        day = s["trade"]["entryDate"]
        busy = sum(1 for o in signals if o.get("taken") and
                   (not o["trade"]["closed"] or max(o["trade"]["path"]) >= day))
        chase = s.get("chase", s.get("rise", 0) >= MAX_RISE_5D * 100)
        s["taken"] = bool(s.get("strong")) and not s["buyout"] and not chase and busy < MAX_OPEN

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

def scan_days(spy_days, last, day, limit=5):
    """Sessions to scan: every session after the last saved update, at
    most `limit` of them, so a failed or skipped run does not lose its
    day forever. Already scanned day is rescanned (duplicates are
    filtered by the known set). Returns (days, dropped_count): sessions
    older than the limit are counted, never silently forgotten."""
    missed = [b[0] for b in spy_days if last and b[0] > last]
    if not missed:
        return [day], 0
    return missed[-limit:], max(0, len(missed) - limit)

def dropped_total(previous, dropped):
    """Cumulative count of sessions never scanned. It only grows: a
    later clean run must not erase the record of lost days."""
    try:
        prev = max(0, int(previous or 0))
    except (TypeError, ValueError):
        prev = 0
    return prev + max(0, int(dropped or 0))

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
    # catch up on sessions a failed or skipped run never scanned (5 at most)
    missed, dropped = scan_days(spy_days, data.get("updated") or "", day)
    lost_total = dropped_total(data.get("droppedTotal"), dropped)
    if dropped:
        print(f"WARNING: {dropped} older sessions were never scanned "
              f"and are outside the 5-session catch-up window; "
              f"{lost_total} lost in total")
    for scan_day in missed:
        for sym, series in market.items():
            found = (series and (scan_day, sym) not in known
                     and spike(series, scan_day))
            if not found:
                continue
            kind, strong, title, link, buyout = cause(sym, scan_day)  # error aborts
            signal = {"date": scan_day, "ticker": sym, "type": kind,
                      "strong": strong, "headline": title,
                      "link": link, "buyout": buyout, **found}
            if scan_day != day:
                signal["late"] = True   # recorded after the fact
            data["signals"].append(signal)
            known.add((scan_day, sym))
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
    for s in data["signals"]:   # undecided signals get the tightened rules
        if "taken" not in s:
            s["type"], s["strong"] = classify(s.get("headline", ""))
    fill_slots(data["signals"])
    data.update(start=start, updated=day, scanned=fresh, exam=EXAM,
                scannedDays=missed, droppedDays=dropped, droppedTotal=lost_total,
                equity=equity(data["signals"], spy, start))
    PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print("signals total:", len(data["signals"]))

if __name__ == "__main__":
    main()
