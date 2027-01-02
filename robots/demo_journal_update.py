#!/usr/bin/env python3
"""Independent robot for the demo journal (repo aktsii, folder demo-journal/).

Replaces the Muse crons crypto-demo3-daily (daily), proryv1755-demo-weekdays
(Mon-Fri), ritm-demo-weekly (Wed) and the *valuation part* of
paper-trader valuation (daily since 30.12.2026) and the S&P 500 momentum
basket (from 30.12.2026, monthly rebalance, rules frozen in code). Frozen rules are NOT changed here; they are
copied from the journals:
  crypto_demo3_journal.md / proryv1755_demo_journal.md / ritm_demo_journal.md
  / paper_trader_1000_journal.md (incl. the open 29.12.2026 correction:
  cash 520 EUR, start value 4 995 EUR).
Paper-trader buy/sell DECISIONS (thesis/news) stay with Muse weekly; this
robot revalues, executes the -15% stop and flags a position >40%.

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
from yahoo import fetch_ohlc, sma, atr, split_factor  # noqa: E402

OFFLINE = False     # set by --fixture: no network, no splits

START_CRYPTO = date(2026, 12, 24)
RITM_SYMS = {"EURUSD": ("EURUSD=X", 0.0001), "XAUUSD": ("GC=F", 0.3),
             "XAGUSD": ("SI=F", 0.03), "WTI": ("CL=F", 0.04),
             "NASDAQ": ("^IXIC", 2.0), "DAX": ("^GDAXI", 2.0),
             "ETHUSD": ("ETH-USD", 3.0)}
PRORYV_SYMS = {"ETHUSD": "ETH-USD", "XAUUSD": "GC=F",
               "XAGUSD": "SI=F", "WTI": "CL=F"}


def d(s):
    return date.fromisoformat(s)


def splits(symbol, since):
    return 1.0 if OFFLINE else split_factor(symbol, since)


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


def update_crypto(data, btc, eth, today, fx=None):
    """Recompute the 3 strategies from the 24.12.2026 start, frozen rules:
    signal by daily close, position next day, commission 0.1% of turnover."""
    by_date_eth = {r["date"]: r for r in eth}
    btc = [r for r in btc if r["date"] in by_date_eth]
    eth = [by_date_eth[r["date"]] for r in btc]
    idx = {r["date"]: i for i, r in enumerate(btc)}
    if START_CRYPTO not in idx:
        raise RuntimeError("BTC history does not cover the 24.12.2026 start")
    cap = {k: 1000.0 for k in ("momentum-basket", "trend-volatility", "momentum-25")}
    cap_by_day = {}  # run-date -> capital, recomputed from closes every run
    prev_w = {k: {} for k in cap}
    # prices are in dollars, the account is in euro: convert the invested part
    rates = sorted((r["date"], r["close"]) for r in (fx or []) if r.get("close"))

    def usd_per_eur(day):
        past = [rate for when, rate in rates if when <= day]
        return past[-1] if past else (rates[0][1] if rates else 1.0)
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
                    change = (rows[t]["close"] / rows[t - 1]["close"]
                              * usd_per_eur(rows[t - 1]["date"])
                              / usd_per_eur(rows[t]["date"]))
                    cap[sid] *= 1 + weight * (change - 1)
            prev_w[sid] = w[sid]
        # point dated like a robot run that day: value at close t, shown t+1.
        # Backfills days the robot missed (GitHub schedule delays) from the
        # same frozen rules and closes; nothing is invented.
        cap_by_day[btc[t]["date"] + timedelta(days=1)] = dict(cap)
    last_i = max(i for i, r in enumerate(btc) if r["date"] < today)
    w_now = crypto_weights(btc, eth, last_i)
    for s in data["strategies"]:
        if s["id"] not in cap:
            continue
        invested = sum(w_now[s["id"]].values())
        have = {p["date"] for p in s.get("series", [])}
        for day in sorted(cap_by_day):  # only holes: published points stay
            if day <= today and day.isoformat() not in have:
                upsert_point(s, day, cap_by_day[day][s["id"]])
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
    syms = RITM_SYMS if kind == "ritm" else {k: (v, RITM_SYMS[k][1]) for k, v in PRORYV_SYMS.items()}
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
                    if risk:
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
        # a signal still waiting for its entry bar must be looked at again
        pending = st.setdefault("pending", {})
        waiting = pending.pop(name, None)
        from_day = min(since, d(waiting) - timedelta(days=1)) if waiting else since
        for i, direction, a in scan_signals(kind, rows, from_day, today):
            if len(st["open"]) >= max_open:
                continue
            signal_date = rows[i]["date"].isoformat()
            if any(t["instrument"] == name and t["signal_date"] == signal_date
                   for t in st["open"] + st["closed"]):
                continue
            if i + 1 >= len(rows) or rows[i + 1]["date"] >= today:
                pending[name] = signal_date  # entry bar not completed yet
                continue
            entry_bar = rows[i + 1]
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
    """Daily revaluation of the paper trader. The -15% stop is automatic;
    all other decisions stay weekly/human.
    Value in EUR uses the current EUR/USD close, so profit vs invested_eur
    includes currency movement. Prices are last completed daily closes."""
    st = state["paper_trader"]
    fx_bar = last_completed(fetch("EURUSD=X"), today)
    eurusd = fx_bar["close"]
    total, notes, details, price_dates = st["cash_eur"], [], [], []
    sold = []
    for pos in list(st["positions"]):
        bar = last_completed(fetch(pos["symbol"]), today)
        price_usd, price_dates = bar["close"], price_dates + [bar["date"]]
        factor = splits(pos["symbol"], pos.get("entry_date") or "2026-12-24")
        value = pos["units"] * factor * price_usd / eurusd
        invested = pos.get("invested_eur")
        if invested is None:
            invested = pos["units"] * pos["entry_usd"] / eurusd
        profit = value - invested
        total += value
        change = price_usd * factor / pos["entry_usd"] - 1
        if change <= -0.15:
            # the written rule, executed at the close that broke it (0.1% fee)
            proceeds = round(value * 0.999, 2)
            st["cash_eur"] = round(st["cash_eur"] + proceeds, 2)
            total += proceeds - value
            st["positions"].remove(pos)
            st.setdefault("stopped", []).append(
                {**pos, "sold_on": today.isoformat(), "proceeds_eur": proceeds})
            sold.append({"date": today.isoformat(), "side": "Продажа (стоп −15%)",
                         "instrument": f"{pos['name']} ({pos['symbol']})",
                         "price": f"{price_usd:.2f} $", "amount": proceeds})
            notes.append(f"{pos['name']}: продано по стопу −15% ({change*100:.1f}%).")
            continue
        pos["last_value_eur"] = round(value, 2)
        details.append({
            "name": pos["name"], "symbol": pos["symbol"],
            "investedEur": round(invested, 2),
            "entryUsd": round(pos["entry_usd"] / factor, 4), "priceUsd": round(price_usd, 4),
            "valueEur": round(value, 2), "profitEur": round(profit, 2),
            "profitPct": round(profit / invested * 100, 2) if invested else 0,
            "priceDate": bar["date"].isoformat()})
    for pos in st["positions"]:
        if pos["last_value_eur"] / total > 0.40:
            notes.append(f"{pos['name']}: больше 40% портфеля, частичная фиксация по правилам")
    # shadow account: what the capital would be if stopped positions were kept
    without_stop = total
    for old in st.get("stopped", []):
        bar = last_completed(fetch(old["symbol"]), today)
        factor = splits(old["symbol"], old.get("entry_date") or "2026-12-24")
        without_stop += old["units"] * factor * bar["close"] / eurusd - old["proceeds_eur"]
    if st.get("stopped"):
        notes.append(f"Без стопа капитал был бы {without_stop:,.2f} евро.")
    price_date = max(price_dates) if price_dates else fx_bar["date"]
    for s in data["strategies"]:
        if s["id"] == "paper-trader":
            s.setdefault("trades", []).extend(sold)
            auto = " С 02.01.2027 стоп −15% робот выполняет сам по цене закрытия."
            if auto not in s.get("rules", ""):
                s["rules"] = s.get("rules", "") + auto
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

# ------------------------------------------------- momentum basket (S&P 500)
# Frozen rules, fixed 30.12.2026 before the first composition (owner approved):
# top-20 S&P 500 by 12-month price growth (last completed close vs the close
# 252 trading days earlier), weights inverse to 60-day volatility, cap 10%
# per stock, monthly rebalance on the first robot run of a new month,
# costs 0.2% of turnover (buys+sells), paper only, no leverage.
# Criterion fixed in advance: after 12 months beat the S&P 500 after costs
# and drawdown no deeper than -20%, otherwise rejected without tweaking.
MOM_TOP_N = 20
MOM_COST = 0.002
MOM_CAP = 0.10


def _get_text(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (paper-demo robot)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def sp500_universe():
    """Same source as scan.py: Wikipedia list of S&P 500 companies."""
    html = _get_text("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 4:
            continue
        clean = lambda s: re.sub(r"<[^>]+>", "", s).strip()  # noqa: E731
        ticker, name, sector = clean(cells[0]), clean(cells[1]), clean(cells[2])
        if ticker and re.fullmatch(r"[A-Z.\-]{1,6}", ticker):
            out.append({"ticker": ticker.replace(".", "-"), "name": name, "sector": sector})
    if len(out) < 400:
        raise RuntimeError(f"S&P 500 universe too small: {len(out)}")
    return out


def spark_closes(symbols):
    """Daily closes for many symbols via Yahoo spark, 20 per request.
    Returns {symbol: [(date, close), ...]} sorted, completed bars only
    are filtered by the caller."""
    from datetime import datetime, timezone
    out = {}
    for i in range(0, len(symbols), 20):
        batch = symbols[i:i + 20]
        url = ("https://query1.finance.yahoo.com/v7/finance/spark?symbols="
               + ",".join(batch) + "&range=2y&interval=1d")
        j = json.loads(_get_text(url))
        for item in j["spark"]["result"]:
            resp = item["response"][0]
            stamps = resp.get("timestamp") or []
            closes = (resp.get("indicators", {}).get("quote", [{}])[0].get("close") or [])
            pts = []
            for t, c in zip(stamps, closes):
                if c:
                    pts.append((datetime.fromtimestamp(t, timezone.utc).date(), float(c)))
            if pts:
                out[item["symbol"]] = sorted(pts)
    return out


def momentum_ranking(today):
    """Rank the S&P 500 by 12-month growth using completed closes < today.
    Returns (ranked list with ret12/vol/price/price_date, universe size)."""
    universe = sp500_universe()
    closes = spark_closes([u["ticker"] for u in universe])
    ranked = []
    for u in universe:
        pts = [(dt, c) for dt, c in closes.get(u["ticker"], []) if dt < today]
        if len(pts) < 280:
            continue
        last_dt, last_c = pts[-1]
        if (today - last_dt).days > 7:
            continue  # stale price: do not rank on it
        base_c = pts[-253][1]  # 252 trading days before the last close
        rets = [math.log(pts[k][1] / pts[k - 1][1]) for k in range(len(pts) - 60, len(pts))]
        vol = statistics.pstdev(rets) * math.sqrt(252)
        if vol <= 0:
            continue
        ranked.append({**u, "price": last_c, "price_date": last_dt,
                       "ret12": last_c / base_c - 1, "vol": vol})
    if len(ranked) < 400:
        raise RuntimeError(f"momentum ranking too small: {len(ranked)} of {len(universe)}")
    ranked.sort(key=lambda x: x["ret12"], reverse=True)
    return ranked, len(universe)


def momentum_weights(picks):
    """Inverse-volatility weights, capped at MOM_CAP, renormalised."""
    w = {p["ticker"]: 1.0 / p["vol"] for p in picks}
    for _ in range(50):
        total = sum(w.values())
        w = {k: v / total for k, v in w.items()}
        over = [k for k, v in w.items() if v > MOM_CAP]
        if not over:
            break
        excess = sum(w[k] - MOM_CAP for k in over)
        for k in over:
            w[k] = MOM_CAP
        rest = [k for k in w if k not in over]
        rest_total = sum(w[k] for k in rest)
        for k in rest:
            w[k] += excess * (w[k] / rest_total if rest_total else 1 / len(rest))
    return w


def momentum_strategy(data):
    for s in data["strategies"]:
        if s["id"] == "sp500-momentum":
            return s
    s = {"id": "sp500-momentum",
         "name": "Моментум-корзина · акции S&P 500",
         "kind": "Бумажный экзамен · без плеча · ребалансировка раз в месяц",
         "rules": ("Правила зафиксированы 30.12.2026 до первого состава. Раз в месяц робот "
                   "берёт 20 акций S&P 500 с самым сильным ростом за 12 месяцев и держит их "
                   "долями обратно волатильности: спокойная акция получает долю больше, "
                   "нервная — меньше, одна акция не больше 10%. Издержки 0,2% от суммы сделок. "
                   "Старт 10 000 бумажных евро, настоящих покупок нет. Критерий заранее: "
                   "через 12 месяцев лучше S&P 500 после издержек и просадка не глубже −20%. "
                   "Не выполнится — стратегия отклоняется без подкручивания правил."),
         "start": "2026-12-30", "startCapital": 10000, "currentCapital": 10000,
         "investedPct": 0, "state": "", "series": [], "trades": []}
    idx = next((i for i, x in enumerate(data["strategies"])
                if x["id"] == "paper-trader"), len(data["strategies"]) - 1)
    data["strategies"].insert(idx + 1, s)
    return s


def update_momentum(data, state, today, fetch):
    """Daily revaluation + monthly rebalance of the momentum basket.
    Signal and paper trade use the same last completed close (disclosed
    simplification); costs are charged on turnover. A momentum failure
    must not kill the other strategies: the card then honestly shows
    the error and the old date instead of a fake fresh one."""
    s = momentum_strategy(data)
    st = state.get("momentum_stocks")
    try:
        fx_bar = last_completed(fetch("EURUSD=X"), today)
        eurusd = fx_bar["close"]
        spx_bar = last_completed(fetch("^GSPC"), today)
        need_rebalance = (
            st is None or not st.get("positions")
            or st["last_rebalance"][:7] != today.isoformat()[:7])
        if need_rebalance:
            ranked, universe_n = momentum_ranking(today)
            picks = ranked[:MOM_TOP_N]
            weights = momentum_weights(picks)
            if st is None or not st.get("positions"):
                capital, current = 10000.0, {}
                st = {"start": today.isoformat(), "cash_eur": 0.0, "positions": [],
                      "benchmark_start_spx": spx_bar["close"],
                      "benchmark_start_date": spx_bar["date"].isoformat(),
                      "peak_capital": 10000.0, "costs_eur_total": 0.0,
                      "rebalances": []}
                s["start"] = today.isoformat()
            else:
                current = {}
                for pos in st["positions"]:
                    bar = last_completed(fetch(pos["symbol"]), today)
                    current[pos["symbol"]] = (pos["units"] * bar["close"] / eurusd
                                               * splits(pos["symbol"], st["last_rebalance"]))
                capital = st["cash_eur"] + sum(current.values())
            target = {p["ticker"]: capital * weights[p["ticker"]] for p in picks}
            turnover = sum(abs(target.get(k, 0.0) - current.get(k, 0.0))
                           for k in set(target) | set(current))
            cost = MOM_COST * turnover
            scale = (capital - cost) / capital if capital else 0
            positions, trades = [], []
            for p in picks:
                value_eur = target[p["ticker"]] * scale
                positions.append({
                    "symbol": p["ticker"], "name": f"{p['name']} ({p['ticker']})",
                    "sector": p["sector"], "units": value_eur * eurusd / p["price"],
                    "entry_usd": p["price"], "invested_eur": round(value_eur, 2),
                    "weight": round(weights[p["ticker"]], 4),
                    "ret12": round(p["ret12"], 4), "vol": round(p["vol"], 4)})
                trades.append({"date": today.isoformat(), "side": "Покупка",
                               "instrument": f"{p['name']} ({p['ticker']})",
                               "price": f"{p['price']:.2f} $",
                               "amount": round(value_eur, 2)})
            st.update({"positions": positions, "cash_eur": 0.0,
                       "last_rebalance": today.isoformat(),
                       "price_date": max(p["price_date"] for p in picks).isoformat(),
                       "eurusd_at_rebalance": eurusd,
                       "universe_n": universe_n, "ranked_n": len(ranked)})
            st["costs_eur_total"] = round(st.get("costs_eur_total", 0.0) + cost, 2)
            st["rebalances"].append({
                "date": today.isoformat(), "turnover_eur": round(turnover, 2),
                "cost_eur": round(cost, 2),
                "picks": [p["ticker"] for p in picks]})
            s["trades"] = (s.get("trades") or []) + trades
            state["momentum_stocks"] = st
        # daily revaluation
        total, details, price_dates = st["cash_eur"], [], []
        for pos in st["positions"]:
            bar = last_completed(fetch(pos["symbol"]), today)
            price_dates.append(bar["date"])
            value = (pos["units"] * bar["close"] / eurusd
                     * splits(pos["symbol"], st["last_rebalance"]))
            total += value
            profit = value - pos["invested_eur"]
            details.append({
                "name": pos["name"], "symbol": pos["symbol"],
                "investedEur": pos["invested_eur"], "entryUsd": pos["entry_usd"],
                "priceUsd": round(bar["close"], 4), "valueEur": round(value, 2),
                "profitEur": round(profit, 2),
                "profitPct": round(profit / pos["invested_eur"] * 100, 2)
                if pos["invested_eur"] else 0,
                "weightPct": round(pos["weight"] * 100, 1),
                "ret12Pct": round(pos["ret12"] * 100, 1),
                "priceDate": bar["date"].isoformat()})
        details.sort(key=lambda x: x["valueEur"], reverse=True)
        price_date = max(price_dates)
        st["peak_capital"] = max(st.get("peak_capital", 10000.0), total)
        drawdown = total / st["peak_capital"] - 1
        fx_base = last_completed(
            [r for r in fetch("EURUSD=X")
             if r["date"] <= d(st["benchmark_start_date"])],
            d(st["benchmark_start_date"]) + timedelta(days=1))["close"]
        bench = (10000.0 * spx_bar["close"] / st["benchmark_start_spx"]
                 * fx_base / eurusd)  # in EUR, like the basket capital
        upsert_point(s, today, total)
        bench_pts = [p for p in s.get("benchmarkSeries", []) if p["date"] != today.isoformat()]
        bench_pts.append({"date": today.isoformat(), "capital": round(bench, 2)})
        s["benchmarkSeries"] = sorted(bench_pts, key=lambda p: p["date"])
        s["investedPct"] = round((total - st["cash_eur"]) / total * 100) if total else 0
        s["positions"] = details
        s["positionsPriceDate"] = price_date.isoformat()
        s["cashEur"] = st["cash_eur"]
        s["eurUsd"] = round(eurusd, 4)
        s["benchmark"] = (
            f"Сравнение: те же 10 000 евро в индексе S&P 500 с {d(st['benchmark_start_date']):%d.%m.%Y} "
            f"были бы сейчас {bench:,.2f} евро (серая линия на обоих графиках, "
            f"в евро с учётом курса, индекс без издержек и дивидендов). "
            f"Корзина: {total:,.2f} евро после издержек, просадка от максимума {drawdown*100:.1f}%. "
            f"Критерий: через 12 месяцев лучше S&P 500 после издержек и просадка не глубже −20%, "
            f"иначе отклоняется без подкручивания.")
        s["state"] = (
            f"Переоценка {today:%d.%m.%Y} по закрытиям {price_date:%d.%m.%Y}: "
            f"20 акций, капитал {total:,.2f} евро, наличные {st['cash_eur']:,.0f} евро, "
            f"курс EUR/USD {eurusd:.4f}. Последний состав зафиксирован "
            f"{d(st['last_rebalance']):%d.%m.%Y} по закрытиям {d(st['price_date']):%d.%m.%Y}, "
            f"следующая ребалансировка в начале следующего месяца. "
            f"Всего издержек уплачено бумажно {st['costs_eur_total']:,.2f} евро. "
            "Сигнал и бумажная сделка считаются по одному закрытию — честное упрощение, "
            "издержки 0,2% оборота вычтены.")
        st.pop("last_error", None)
    except Exception as e:  # noqa: BLE001 - card shows it, others still update
        if st is not None:
            st["last_error"] = f"{today.isoformat()}: {e}"
            state["momentum_stocks"] = st
        s["state"] = (f"Робот не смог обновить моментум-корзину {today:%d.%m.%Y}: {e}. "
                      "Цифры в карточке — от предыдущего успешного обновления, "
                      "свежими их не считай. Остальные стратегии обновлены.")
        print("momentum update failed:", e, file=sys.stderr)


def update_benchmarks(data, state, today, fetch):
    """Grey S&P 500 comparison line for EVERY strategy, both charts.

    Same start capital as the strategy, invested in the index at its start
    close, valued in EUR (index is USD, capital is EUR) at each completed
    close, point dated next day like the strategy series. Rebuilt from
    index history on every run, so a missed robot day leaves no hole and
    the paper trader finally gets the line its text always promised.
    Comparison only: no exam rule, composition or criterion changes."""
    spx = [r for r in fetch("^GSPC") if r["date"] < today]
    fx = [r for r in fetch("EURUSD=X") if r["date"] < today]
    if not spx or not fx:
        raise RuntimeError("no completed S&P 500 / EURUSD bars for benchmark")

    def last_on_or_before(rows, day):
        done = [r for r in rows if r["date"] <= day]
        return done[-1] if done else None

    mom = state.get("momentum_stocks") or {}
    for s in data["strategies"]:
        start = d(s["start"])
        base_day = start
        if s["id"] == "sp500-momentum" and mom.get("benchmark_start_date"):
            base_day = d(mom["benchmark_start_date"])
        # first close on/after the start: a Saturday start cannot buy at
        # Thursday's close, so the base is Monday's close, named in text
        after = [r for r in spx if r["date"] >= base_day]
        base_spx = after[0] if after and (after[0]["date"] - base_day).days <= 7 else None
        if s["id"] == "sp500-momentum" and mom.get("benchmark_start_date"):
            base_spx = last_on_or_before(spx, base_day)  # recorded start close
        base_fx = last_on_or_before(fx, base_spx["date"]) if base_spx else None
        # momentum basket: use the exact start close recorded at its start,
        # so the grey line and the benchmark text can never disagree
        base_spx_close = (mom.get("benchmark_start_spx")
                          if s["id"] == "sp500-momentum" else None) \
            or (base_spx["close"] if base_spx else None)
        if base_spx_close is None or base_fx is None:
            continue  # history does not cover the start: no invented line
        pts = {start.isoformat(): round(float(s["startCapital"]), 2)}
        for r in spx:
            if r["date"] <= base_spx["date"]:
                continue
            fx_bar = last_on_or_before(fx, r["date"])
            if fx_bar is None:
                continue
            day = r["date"] + timedelta(days=1)
            if day > today:
                continue
            pts[day.isoformat()] = round(
                float(s["startCapital"]) * r["close"] / base_spx_close
                * base_fx["close"] / fx_bar["close"], 2)
        # final point dated today: last index close + last EUR/USD close,
        # so the line end and the "были бы сейчас" text always agree,
        # including on weekends when FX moved after the index close
        pts[today.isoformat()] = round(
            float(s["startCapital"]) * spx[-1]["close"] / base_spx_close
            * base_fx["close"] / fx[-1]["close"], 2)
        s["benchmarkSeries"] = [{"date": k, "capital": pts[k]}
                                for k in sorted(pts)]
        last = s["benchmarkSeries"][-1]["capital"]
        if s["id"] != "sp500-momentum":  # momentum writes its own criterion text
            s["benchmark"] = (
                f"Сравнение: те же {float(s['startCapital']):,.0f} евро в индексе "
                f"S&P 500 с {start:%d.%m.%Y} (база — закрытие индекса "
                f"{base_spx['date']:%d.%m.%Y}) были бы сейчас {last:,.2f} евро "
                f"(серая линия на обоих графиках, в евро с учётом курса, без "
                f"дивидендов и издержек). Стратегия: "
                f"{float(s.get('currentCapital') or 0):,.2f} евро.")
    data["benchmarkUpdated"] = today.isoformat()
    data.pop("benchmarkError", None)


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
        global OFFLINE
        OFFLINE = True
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
    update_crypto(data, fetch("BTC-USD"), fetch("ETH-USD"), today,
                  fetch("EURUSD=X"))  # daily, incl. weekends
    if today.weekday() in (1, 2, 3, 4, 5):   # after Monday..Friday closes
        update_formula(data, state, "proryv", today, fetch)
    if today.weekday() == 2:
        update_formula(data, state, "ritm", today, fetch)
    update_paper(data, state, today, fetch)  # daily revaluation, incl. weekends
    update_momentum(data, state, today, fetch)  # daily value, monthly rebalance
    try:
        update_benchmarks(data, state, today, fetch)  # grey S&P 500, both charts
    except Exception as e:  # noqa: BLE001 - comparison line must not kill data
        print("benchmark update failed, old grey line kept:", e, file=sys.stderr)
        data["benchmarkError"] = f"{today.isoformat()}: {e}"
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
