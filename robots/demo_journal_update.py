#!/usr/bin/env python3
"""Independent robot for the demo journal (repo aktsii, folder demo-journal/).

Replaces the Muse crons crypto-demo3-daily (daily), proryv1755-demo-weekdays
(Mon-Fri), ritm-demo-weekly (Wed) and the *valuation part* of
paper-trader valuation (daily since 30.12.2026). Frozen rules are NOT changed here; they are
copied from the journals:
  crypto_demo3_journal.md / proryv1755_demo_journal.md / ritm_demo_journal.md
  / paper_trader_1000_journal.md (incl. the open 29.12.2026 correction:
  cash 520 EUR, start value 4 995 EUR).
Paper-trader buy/sell DECISIONS (thesis/news) stay with Muse weekly; this
robot only revalues and flags stop -15% / position >40% in state text.

Data: Yahoo Finance chart endpoint, no keys. Writes demo-journal/data.json
+ embeds it into demo-journal/index.html (same as sync_data.py), and the
robot state robots/state/demo_state.json. Idempotent per date: a series
point for the same date is replaced, trades are deduped by state.

Usage:
  python3 robots/demo_journal_update.py [--data demo-journal/data.json]
      [--state robots/state/demo_state.json] [--today YYYY-MM-DD]
      [--fixture tests/fixture.json]   # offline self-test, no network
Exit code != 0 on any data failure: GitHub then emails the owner and the
page keeps its old honest date instead of a fake fresh one.
"""
import argparse, json, math, pathlib, re, statistics, sys
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from yahoo import fetch_ohlc, sma, atr  # noqa: E402

START_CRYPTO = date(2026, 12, 24)
RITM_SYMS = {"EURUSD": ("EURUSD=X", 0.0001), "XAUUSD": ("GC=F", 0.3),
             "XAGUSD": ("SI=F", 0.03), "WTI": ("CL=F", 0.04),
             "NASDAQ": ("^IXIC", 2.0), "DAX": ("^GDAXI", 2.0),
             "ETHUSD": ("ETH-USD", 3.0)}
PRORYV_SYMS = {"ETHUSD": "ETH-USD", "XAUUSD": "GC=F",
               "XAGUSD": "SI=F", "WTI": "CL=F"}


def d(s):
    return date.fromisoformat(s)


def upsert_point(strategy, when, capital):
    pts = [p for p in strategy.get("series", []) if p["date"] != when.isoformat()]
    pts.append({"date": when.isoformat(), "capital": round(capital, 2)})
    strategy["series"] = sorted(pts, key=lambda p: p["date"])
    strategy["currentCapital"] = round(capital, 2)


# ---------------------------------------------------------------- crypto
def crypto_weights(btc, eth, i):
    """Target weights from signal close at index i (position next day)."""
    def mom(rows):
        return rows[i]["close"] > rows[i - 30]["close"]
    closes = [r["close"] for r in btc]
    rets = [math.log(closes[k] / closes[k - 1]) for k in range(i - 29, i + 1)]
    vol = statistics.pstdev(rets) * math.sqrt(365)
    trend_w = 0.0
    s200 = sma(closes, i)
    if s200 and closes[i] > s200 and vol > 0:
        trend_w = min(1.0, 0.40 / vol)
    return {"momentum-basket": {"BTC": 0.125 if mom(btc) else 0.0,
                                 "ETH": 0.125 if mom(eth) else 0.0},
            "trend-volatility": {"BTC": trend_w},
            "momentum-25": {"BTC": 0.25 if mom(btc) else 0.0}}


def update_crypto(data, btc, eth, today):
    """Recompute the 3 strategies from the 24.12.2026 start, frozen rules:
    signal by daily close, position next day, commission 0.1% of turnover."""
    by_date_eth = {r["date"]: r for r in eth}
    btc = [r for r in btc if r["date"] in by_date_eth]
    eth = [by_date_eth[r["date"]] for r in btc]
    idx = {r["date"]: i for i, r in enumerate(btc)}
    if START_CRYPTO not in idx:
        raise RuntimeError("BTC history does not cover the 24.12.2026 start")
    cap = {k: 1000.0 for k in ("momentum-basket", "trend-volatility", "momentum-25")}
    prev_w = {k: {} for k in cap}
    # return day t is earned with the weight signalled at close t-1
    for t in range(idx[START_CRYPTO] + 1, len(btc)):
        if btc[t]["date"] >= today:      # only completed closes before today
            break
        w = crypto_weights(btc, eth, t - 1)
        for sid in cap:
            turnover = sum(abs(w[sid].get(a, 0) - prev_w[sid].get(a, 0))
                           for a in ("BTC", "ETH"))
            cap[sid] *= (1 - 0.001 * turnover)
            for asset, rows in (("BTC", btc), ("ETH", eth)):
                weight = w[sid].get(asset, 0.0)
                if weight:
                    cap[sid] *= 1 + weight * (rows[t]["close"] / rows[t - 1]["close"] - 1)
            prev_w[sid] = w[sid]
    last_i = max(i for i, r in enumerate(btc) if r["date"] < today)
    w_now = crypto_weights(btc, eth, last_i)
    for s in data["strategies"]:
        if s["id"] not in cap:
            continue
        invested = sum(w_now[s["id"]].values())
        upsert_point(s, today, cap[s["id"]])
        s["investedPct"] = round(invested * 100)
        s["state"] = (f"Проверка {today:%d.%m.%Y} по закрытиям "
                      f"{btc[last_i]['date']:%d.%m.%Y}: в рынке "
                      f"{invested*100:.1f}%, капитал {cap[s['id']]:,.2f} евро. "
                      "Робот GitHub, правила заморожены 24.12.2026.")
    for key, rows in (("btc", btc), ("eth", eth)):
        closes = [r["close"] for r in rows]
        pts = [{"date": r["date"].isoformat(), "price": round(r["close"], 2),
                "sma200": round(sma(closes, i), 2)}
               for i, r in enumerate(rows) if r["date"] < today and sma(closes, i)]
        data["prices"][key] = {"points": pts[-180:]}


# ------------------------------------------------- ritm / proryv (formula)
def monthly_pivots(rows):
    r1, s1 = [None] * len(rows), [None] * len(rows)
    cur, hi, lo, last, prev = None, None, None, None, None
    for i, r in enumerate(rows):
        key = (r["date"].year, r["date"].month)
        if key != cur:
            if cur is not None:
                piv = (hi + lo + last) / 3
                prev = (2 * piv - lo, 2 * piv - hi)
            cur, hi, lo = key, r["high"], r["low"]
        else:
            hi, lo = max(hi, r["high"]), min(lo, r["low"])
        last = r["close"]
        if prev:
            r1[i], s1[i] = prev
    return r1, s1


def scan_signals(kind, rows, since, today):
    """Yield (signal_date, direction, atr) for completed bars after `since`."""
    closes = [r["close"] for r in rows]
    r1, s1 = monthly_pivots(rows) if kind == "ritm" else (None, None)
    for i, r in enumerate(rows):
        if r["date"] <= since or r["date"] >= today or i < 200:
            continue
        s200 = sma(closes, i)
        if s200 is None:
            continue
        direction = 0
        if kind == "ritm":
            if r1[i] is None:
                continue
            if closes[i - 1] <= r1[i] < closes[i]:
                direction = 1
            elif closes[i - 1] >= s1[i] > closes[i]:
                direction = -1
        else:  # proryv1755: Donchian 20 breakout
            hi20 = max(x["high"] for x in rows[i - 20:i])
            lo20 = min(x["low"] for x in rows[i - 20:i])
            if closes[i] > hi20:
                direction = 1
            elif closes[i] < lo20:
                direction = -1
        if direction > 0 and closes[i] < s200:
            direction = 0
        if direction < 0 and closes[i] > s200:
            direction = 0
        if direction:
            yield i, direction, atr(rows, i)


def update_formula(data, state, kind, today, fetch):
    """Open/close paper trades for ritm (Wed) / proryv1755 (weekdays).
    Entry at next bar open after the signal close; stop/target checked on
    daily bars, stop first if both hit the same day (conservative)."""
    st = state[kind]
    syms = RITM_SYMS if kind == "ritm" else {k: (v, 0.0) for k, v in PRORYV_SYMS.items()}
    stop_mult, target_r, max_bars = (2.5, 2.0, 30) if kind == "ritm" else (1.0, 3.0, 15)
    max_open = 7 if kind == "ritm" else 4
    since = d(st["last_check"])
    for name, (sym, cost_pts) in syms.items():
        rows = fetch(sym)
        by_date = {r["date"]: i for i, r in enumerate(rows)}
        # exits / ageing of open trades on this instrument
        for tr in [t for t in st["open"] if t["instrument"] == name]:
            entry_i = by_date.get(d(tr["entry_date"]))
            if entry_i is None:
                continue
            for j in range(entry_i, len(rows)):
                if rows[j]["date"] >= today or rows[j]["date"] <= d(tr["checked_to"]):
                    continue
                r, risk = rows[j], abs(tr["entry"] - tr["stop"])
                hit_stop = r["low"] <= tr["stop"] if tr["dir"] > 0 else r["high"] >= tr["stop"]
                hit_tgt = r["high"] >= tr["target"] if tr["dir"] > 0 else r["low"] <= tr["target"]
                bars = j - entry_i + 1
                result_r = None
                if hit_stop:
                    result_r = -1.0
                elif hit_tgt:
                    result_r = target_r
                elif bars >= max_bars:
                    result_r = tr["dir"] * (r["close"] - tr["entry"]) / risk
                tr["checked_to"] = r["date"].isoformat()
                if result_r is not None:
                    if kind == "ritm" and risk:
                        result_r -= cost_pts / risk   # round-trip cost, as in StrategyLab check
                    tr.update(exit_date=r["date"].isoformat(),
                              result_r=round(result_r, 3),
                              result_eur=round(result_r * 5, 2))
                    st["closed"].append(tr)
                    st["open"].remove(tr)
                    break
        # new signals (skip instrument already open: non-overlapping)
        if any(t["instrument"] == name for t in st["open"]):
            continue
        for i, direction, a in scan_signals(kind, rows, since, today):
            if len(st["open"]) >= max_open or i + 1 >= len(rows):
                continue
            entry_bar = rows[i + 1]
            if entry_bar["date"] >= today:
                continue  # entry bar not completed yet; next run will take it
            entry = entry_bar["open"]
            stop = entry - direction * stop_mult * a
            target = entry + direction * target_r * abs(entry - stop)
            st["open"].append({
                "instrument": name, "dir": direction,
                "signal_date": rows[i]["date"].isoformat(),
                "entry_date": entry_bar["date"].isoformat(),
                "entry": entry, "stop": stop, "target": target,
                "checked_to": (entry_bar["date"] - timedelta(days=1)).isoformat()})
            break  # one new trade per instrument per run
    st["last_check"] = (today - timedelta(days=1)).isoformat()
    capital = 1000 + sum(t["result_eur"] for t in st["closed"])
    sid = "ritm" if kind == "ritm" else "proryv1755-4"
    for s in data["strategies"]:
        if s["id"] == sid:
            upsert_point(s, today, capital)
            s["investedPct"] = round(len(st["open"]) / max_open * 100) if st["open"] else 0
            s["state"] = (f"Проверка {today:%d.%m.%Y}: открытых позиций "
                          f"{len(st['open'])}, закрыто {len(st['closed'])}, "
                          f"капитал по закрытым {capital:,.2f} евро. "
                          "Робот GitHub, правила заморожены.")
            s["trades"] = [{"date": t["entry_date"], "side": "Покупка" if t["dir"] > 0 else "Продажа",
                            "instrument": t["instrument"], "price": f"{t['entry']:.5g}",
                            "amount": 5} for t in st["closed"] + st["open"]]


# ------------------------------------------------------- paper trader value
def last_completed(rows, today):
    done = [r for r in rows if r["date"] < today]
    if not done:
        raise RuntimeError("no completed price bar before today")
    return done[-1]


def update_paper(data, state, today, fetch):
    """Daily revaluation of the paper trader (decisions stay weekly/human).
    Value in EUR uses the current EUR/USD close, so profit vs invested_eur
    includes currency movement. Prices are last completed daily closes."""
    st = state["paper_trader"]
    fx_bar = last_completed(fetch("EURUSD=X"), today)
    eurusd = fx_bar["close"]
    total, notes, details, price_dates = st["cash_eur"], [], [], []
    for pos in st["positions"]:
        bar = last_completed(fetch(pos["symbol"]), today)
        price_usd, price_dates = bar["close"], price_dates + [bar["date"]]
        value = pos["units"] * price_usd / eurusd
        invested = pos.get("invested_eur")
        if invested is None:
            invested = pos["units"] * pos["entry_usd"] / eurusd
        profit = value - invested
        total += value
        change = price_usd / pos["entry_usd"] - 1
        if change <= -0.15:
            notes.append(f"{pos['name']}: стоп −15% достигнут ({change*100:.1f}%), "
                         "решение о продаже — по журналу, не робот")
        pos["last_value_eur"] = round(value, 2)
        details.append({
            "name": pos["name"], "symbol": pos["symbol"],
            "investedEur": round(invested, 2),
            "entryUsd": pos["entry_usd"], "priceUsd": round(price_usd, 4),
            "valueEur": round(value, 2), "profitEur": round(profit, 2),
            "profitPct": round(profit / invested * 100, 2) if invested else 0,
            "priceDate": bar["date"].isoformat()})
    for pos in st["positions"]:
        if pos["last_value_eur"] / total > 0.40:
            notes.append(f"{pos['name']}: больше 40% портфеля, частичная фиксация по правилам")
    price_date = max(price_dates)
    for s in data["strategies"]:
        if s["id"] == "paper-trader":
            upsert_point(s, today, total)
            invested = total - st["cash_eur"]
            s["investedPct"] = round(invested / total * 100)
            s["positions"] = details
            s["positionsPriceDate"] = price_date.isoformat()
            s["cashEur"] = st["cash_eur"]
            s["eurUsd"] = round(eurusd, 4)
            s["state"] = (f"Переоценка {today:%d.%m.%Y} по закрытиям {price_date:%d.%m.%Y}: "
                          f"позиции {invested:,.2f} евро, наличные {st['cash_eur']:,.0f} евро, "
                          f"капитал {total:,.2f} евро, курс EUR/USD {eurusd:.4f} "
                          f"({fx_bar['date']:%d.%m.%Y}). Прибыль по позициям в евро учитывает курс. "
                          + (" ".join(notes) if notes else
                             "Стопы и лимит 40% не сработали. Решения о сделках — еженедельно по журналу."))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="demo-journal/data.json")
    ap.add_argument("--state", default="robots/state/demo_state.json")
    ap.add_argument("--today", default=date.today().isoformat())
    ap.add_argument("--fixture", help="offline JSON {symbol: [bars]} for tests")
    args = ap.parse_args()
    today = d(args.today)
    data = json.loads(pathlib.Path(args.data).read_text())
    state = json.loads(pathlib.Path(args.state).read_text())
    if args.fixture:
        fx = json.loads(pathlib.Path(args.fixture).read_text())
        cache = {sym: [{**b, "date": d(b["date"])} for b in bars]
                 for sym, bars in fx.items()}
        fetch = lambda sym: cache[sym]  # noqa: E731
    else:
        cache = {}
        def fetch(sym):
            if sym not in cache:
                cache[sym] = fetch_ohlc(sym)
            return cache[sym]
    update_crypto(data, fetch("BTC-USD"), fetch("ETH-USD"), today)  # daily, incl. weekends
    if today.weekday() < 5:
        update_formula(data, state, "proryv", today, fetch)
    if today.weekday() == 2:
        update_formula(data, state, "ritm", today, fetch)
    update_paper(data, state, today, fetch)  # daily revaluation, incl. weekends
    data["updated"] = today.isoformat()
    pathlib.Path(args.data).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    pathlib.Path(args.state).write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    index = pathlib.Path(args.data).with_name("index.html")
    if index.exists():  # embed data so the page works from a file too
        html = index.read_text()
        block = json.dumps(data, ensure_ascii=False, indent=2)
        html, n = re.subn(r'(<script id="demo-data" type="application/json">).*?(</script>)',
                          lambda m: m.group(1) + "\n" + block + "\n" + m.group(2),
                          html, flags=re.S)
        if n != 1:
            raise SystemExit("demo-data block not found exactly once; page not touched")
        index.write_text(html)
    print("demo journal updated to", today)


if __name__ == "__main__":
    main()
