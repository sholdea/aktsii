#!/usr/bin/env python3
"""Calm Growth paper test robot. Recomputes the test from its start with real
daily closes (Yahoo Finance) and writes live.json next to this file.
Rules: stocks, tech and gold are held while above their 200-day average,
otherwise the money sits in bonds; BTC and ETH are held while higher than 30
days ago, otherwise cash. Checked on the first trading day of each month.
Costs: 0.10% of turnover. Any missing or stale price aborts the run."""
import json, pathlib, time, urllib.request
from datetime import date, datetime, timedelta, timezone

START = "2026-12-24"
CAPITAL = 10000.0
COST = 0.001
BENCH = "SXR8.DE"      # S&P 500 in euro
BONDS = "AGGH.AS"
# key: (symbol, name, target weight, rule)
PARTS = {
    "world": ("VWCE.DE", "Мировые акции VWCE", .30, "sma"),
    "tech":  ("XDWT.DE", "Технологии XDWT", .30, "sma"),
    "gold":  ("PPFB.DE", "Золото PPFB", .15, "sma"),
    "bonds": (BONDS, "Облигации AGGH", .10, "always"),
    "btc":   ("BTC-EUR", "Bitcoin", .075, "mom"),
    "eth":   ("ETH-EUR", "Ethereum", .075, "mom"),
}
# Signals as published on the page on the start date.
START_SIGNALS = {"world": True, "tech": True, "gold": False,
                 "bonds": True, "btc": False, "eth": False}

def fetch(symbol):
    first = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1={first}&period2={int(time.time())}&interval=1d&events=div%2Csplit")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    ind = res["indicators"]
    closes = (ind.get("adjclose") or [{}])[0].get("adjclose") or ind["quote"][0]["close"]
    today = datetime.now(timezone.utc).date().isoformat()
    out = {}
    for ts, value in zip(res["timestamp"], closes):
        day = datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
        if value and day < today:      # today's bar is not final yet
            out[day] = float(value)
    return out

def upto(series, day):
    return [series[d] for d in sorted(series) if d <= day]

def signal(rule, series, day):
    if rule == "always":
        return True
    past = upto(series, day)
    if rule == "sma":
        if len(past) < 200:
            raise ValueError("fewer than 200 closes")
        return past[-1] > sum(past[-200:]) / 200
    before = upto(series, (date.fromisoformat(day) - timedelta(days=30)).isoformat())
    if not before:
        raise ValueError("no price 30 days ago")
    return past[-1] > before[-1]

def weights(signals):
    """Actual holdings by symbol; 'cash' for the parked crypto money."""
    out = {}
    for key, (symbol, _, weight, rule) in PARTS.items():
        where = symbol if signals[key] else ("cash" if rule == "mom" else BONDS)
        out[where] = out.get(where, 0) + weight
    return out

def simulate(data):
    price = lambda s, d: 1.0 if s == "cash" else upto(data[s], d)[-1]
    calendar = [d for d in sorted(data["VWCE.DE"]) if d > START]
    signals = dict(START_SIGNALS)
    units = {s: CAPITAL * w / price(s, START) for s, w in weights(signals).items()}
    bench = CAPITAL / price(BENCH, START)
    points = [{"d": START, "v": CAPITAL, "sp": CAPITAL}]
    month, checked, peak, worst = START[:7], START, CAPITAL, 0.0
    for day in calendar:
        value = sum(n * price(s, day) for s, n in units.items())
        if day[:7] != month:
            month, checked = day[:7], day
            signals = {k: signal(p[3], data[p[0]], day) for k, p in PARTS.items()}
            target = weights(signals)
            held = {s: n * price(s, day) for s, n in units.items()}
            turnover = sum(abs(value * target.get(s, 0) - held.get(s, 0))
                           for s in set(target) | set(held) if s != "cash")
            value -= turnover * COST
            units = {s: value * w / price(s, day) for s, w in target.items()}
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
        points.append({"d": day, "v": round(value, 2),
                       "sp": round(bench * price(BENCH, day), 2)})
    parts = [{"key": k, "name": p[1], "weight": p[2], "on": signals[k], "rule": p[3]}
             for k, p in PARTS.items()]
    return {"updated": datetime.now(timezone.utc).date().isoformat(),
            "asOf": points[-1]["d"], "checked": checked, "points": points,
            "drawdown": round(worst * 100, 2), "parts": parts}

def main():
    data = {}
    for symbol in [p[0] for p in PARTS.values()] + [BENCH]:
        data[symbol] = fetch(symbol)
        age = (datetime.now(timezone.utc).date()
               - date.fromisoformat(max(data[symbol]))).days
        if age > 7 or not upto(data[symbol], START):
            raise SystemExit(f"{symbol}: prices missing or stale ({age} days)")
        time.sleep(0.5)
    out = simulate(data)
    path = pathlib.Path(__file__).with_name("live.json")
    path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print("wrote", path, "as of", out["asOf"], out["points"][-1])

if __name__ == "__main__":
    main()
