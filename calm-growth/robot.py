#!/usr/bin/env python3
"""Calm Growth paper test robot. Recomputes the test from its start with real
daily closes (Yahoo Finance) and writes live.json next to this file.
Rules: stocks, tech and gold are held while above their 200-day average,
otherwise the money sits in bonds; BTC and ETH are held while higher than 30
days ago, otherwise cash. Checked on the first trading day of each month.
Costs: 0.10% of turnover. Any missing or stale price aborts the run.
The blue "core" line is the same target weights always invested, with no
momentum parking: monthly rebalanced to target, same 0.10% turnover cost.
It is a comparison line only; the exam rules above do not change."""
import json, math, os, pathlib, time, urllib.request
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

def fetch(symbol, since=2025):
    first = int(datetime(since, 1, 1, tzinfo=timezone.utc).timestamp())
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

def core_weights():
    """Core: every part at its target weight, never parked."""
    return {p[0]: p[2] for p in PARTS.values()}

def rebalance(hold, target):
    """Rebalance holdings to target weights; returns holdings after cost."""
    value = sum(hold.values())
    turnover = sum(abs(value * target.get(sym, 0) - hold.get(sym, 0))
                   for sym in set(target) | set(hold) if sym != "cash")
    value -= turnover * COST
    return {sym: value * w for sym, w in target.items()}

def simulate(data, prev=None):
    """Continue from the saved state: published points are never recalculated."""
    price = lambda s, d: 1.0 if s == "cash" else upto(data[s], d)[-1]
    state = (prev or {}).get("state")
    if state:
        points, hold = list(prev["points"]), dict(state["hold"])
        signals, peak, worst = dict(state["signals"]), state["peak"], state["worst"]
        month, checked, bench = state["month"], prev["checked"], state["bench"]
        saved_core = state.get("core_hold")
        core_hold = (dict(saved_core) if isinstance(saved_core, dict)
                     and set(saved_core) == set(core_weights())
                     and all(isinstance(v, (int, float)) and math.isfinite(v)
                             and v >= 0 for v in saved_core.values())
                     and sum(saved_core.values()) > 0 else None)
    else:
        points = [{"d": START, "v": CAPITAL, "sp": CAPITAL, "core": CAPITAL}]
        signals = dict(START_SIGNALS)
        hold = {s: CAPITAL * w for s, w in weights(signals).items()}
        core_hold = {s: CAPITAL * w for s, w in core_weights().items()}
        month, checked, bench, peak, worst = START[:7], START, CAPITAL, CAPITAL, 0.0
    last = points[-1]["d"]
    # Only days with a price for every part and the benchmark are published.
    days = set.intersection(*(set(data[p[0]]) for p in PARTS.values()),
                            set(data[BENCH]))
    if core_hold is None or any("core" not in pt for pt in points):
        # Migration: the core line was added after the test started. Replay it
        # from START over the already published days with real closes and fill
        # only the new "core" field; published v/sp values never change.
        core_hold = {s: CAPITAL * w for s, w in core_weights().items()}
        prev_day, prev_month = START, START[:7]
        by_day = {pt["d"]: pt for pt in points}
        if START in by_day:
            by_day[START]["core"] = CAPITAL
        # Replay over trading days, not only published points, so the monthly
        # rebalance lands on the first trading day even if points are sparse.
        for day in sorted(d for d in days if START < d <= last):
            core_hold = {s: v * price(s, day) / price(s, prev_day)
                         for s, v in core_hold.items()}
            if day[:7] != prev_month:
                prev_month = day[:7]
                core_hold = rebalance(core_hold, core_weights())
            if day in by_day:
                by_day[day]["core"] = round(sum(core_hold.values()), 2)
            prev_day = day
    for day in sorted(d for d in days if d > last):
        # Daily price ratios from one download: later adjustments cancel out.
        hold = {s: v * price(s, day) / price(s, last) for s, v in hold.items()}
        core_hold = {s: v * price(s, day) / price(s, last)
                     for s, v in core_hold.items()}
        bench *= price(BENCH, day) / price(BENCH, last)
        value = sum(hold.values())
        if day[:7] != month:
            month, checked = day[:7], day
            signals = {k: signal(p[3], data[p[0]], day) for k, p in PARTS.items()}
            target = weights(signals)
            turnover = sum(abs(value * target.get(s, 0) - hold.get(s, 0))
                           for s in set(target) | set(hold) if s != "cash")
            value -= turnover * COST
            hold = {s: value * w for s, w in target.items()}
            core_hold = rebalance(core_hold, core_weights())
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
        points.append({"d": day, "v": round(value, 2), "sp": round(bench, 2),
                       "core": round(sum(core_hold.values()), 2)})
        last = day
    parts = [{"key": k, "name": p[1], "weight": p[2], "on": signals[k], "rule": p[3]}
             for k, p in PARTS.items()]
    return {"updated": datetime.now(timezone.utc).date().isoformat(),
            "asOf": last, "checked": checked, "points": points,
            "drawdown": round(worst * 100, 2), "parts": parts,
            "state": {"hold": hold, "core_hold": core_hold,
                      "signals": signals, "peak": peak,
                      "worst": worst, "month": month, "bench": bench}}

def alert(prev, out):
    """Text for a GitHub issue when a signal flips or the fall passes -10%."""
    if not prev:
        return ""
    before = {p["key"]: p["on"] for p in prev["parts"]}
    lines = [f"{p['name']}: {'снова держим' if p['on'] else 'выходим'}"
             for p in out["parts"] if before.get(p["key"]) != p["on"]]
    if out["drawdown"] <= -10 < prev["drawdown"]:
        lines.append(f"Просадка глубже −10%: {out['drawdown']}%")
    return "\n".join(lines)

def main():
    data = {}
    for symbol in [p[0] for p in PARTS.values()] + [BENCH]:
        data[symbol] = fetch(symbol)
        age = (datetime.now(timezone.utc).date()
               - date.fromisoformat(max(data[symbol]))).days
        if age > 7 or not upto(data[symbol], START):
            raise SystemExit(f"{symbol}: prices missing or stale ({age} days)")
        time.sleep(0.5)
    old = pathlib.Path(__file__).with_name("live.json")
    prev = json.loads(old.read_text(encoding="utf-8")) if old.exists() else None
    out = simulate(data, prev)
    if prev and out["asOf"] < prev["asOf"]:
        raise SystemExit("download is older than the published data, nothing saved")
    message = alert(prev, out)
    if message and os.environ.get("ALERT_FILE"):
        pathlib.Path(os.environ["ALERT_FILE"]).write_text(message, encoding="utf-8")
    path = pathlib.Path(__file__).with_name("live.json")
    fx = fetch("EURUSD=X", 2017)     # dollars per euro, for the history in EUR
    fx = {d: round(v, 4) for d, v in fx.items() if 0.8 < v < 1.6}
    if min(fx) > "2018-01-02" or len(fx) < 2000:
        raise SystemExit("exchange rate history is incomplete")
    path.with_name("fx.json").write_text(json.dumps(fx), encoding="utf-8")
    path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print("wrote", path, "as of", out["asOf"], out["points"][-1])

if __name__ == "__main__":
    main()
