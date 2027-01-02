#!/usr/bin/env python3
"""Free Yahoo Finance chart endpoint (unofficial, no key). Same source the
Muse crons used. May rate-limit datacenter IPs: callers must fail loudly,
never write stale data as fresh."""
import json, time, urllib.parse, urllib.request
from datetime import date, datetime, timezone

UA = {"User-Agent": "Mozilla/5.0 (paper-demo robot)"}


def fetch_ohlc(symbol, years=3, retries=3):
    """Return list of dicts {date, open, high, low, close} sorted by date."""
    end = int(datetime.now(timezone.utc).timestamp()) + 86400
    start = end - years * 366 * 86400
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol)
           + f"?period1={start}&period2={end}&interval=1d&events=history")
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                j = json.load(r)
            res = j["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            rows = {}
            for i, t in enumerate(res["timestamp"]):
                o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                if None in (o, h, l, c):
                    continue
                d = datetime.fromtimestamp(t, timezone.utc).date()
                rows[d] = {"date": d, "open": float(o), "high": float(h),
                           "low": float(l), "close": float(c)}
            out = [rows[d] for d in sorted(rows)]
            if len(out) < 210:
                raise RuntimeError(f"{symbol}: only {len(out)} bars")
            return out
        except Exception as e:  # noqa: BLE001 - retry then fail loudly
            last = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"Yahoo fetch failed for {symbol}: {last}")


def sma(values, i, n=200):
    if i + 1 < n:
        return None
    return sum(values[i + 1 - n:i + 1]) / n


def atr(rows, i, n=14):
    """Wilder ATR as in ritm_demo_check.py."""
    v = None
    for k in range(i + 1):
        r = rows[k]
        tr = (r["high"] - r["low"]) if k == 0 else max(
            r["high"] - r["low"], abs(r["high"] - rows[k - 1]["close"]),
            abs(r["low"] - rows[k - 1]["close"]))
        v = tr if v is None else (v * (n - 1) + tr) / n
    return v


def split_factor(symbol, since):
    """Product of all share splits after `since` (ISO date). Fails loudly."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol) + "?range=5y&interval=1d&events=split")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        res = json.load(r)["chart"]["result"][0]
    factor = 1.0
    for ev in ((res.get("events") or {}).get("splits") or {}).values():
        day = datetime.fromtimestamp(ev["date"], timezone.utc).date()
        if day.isoformat() > since:
            factor *= ev["numerator"] / ev["denominator"]
    return factor
