#!/usr/bin/env python3
"""Daily value scan: S&P 500 fundamentals from SEC EDGAR + prices from Stooq.
Writes data/data.json consumed by index.html. No API keys needed.
SEC fair-access: identify with a contact email, stay under 10 req/s.
"""
import json, math, os, re, statistics, sys, time, urllib.request, csv, io
from datetime import date, datetime, timezone

UA = {"User-Agent": "Andrey Stocks Research andrei.sholdea@gmail.com",
      "Accept-Encoding": "gzip"}
LIMIT = int(os.environ.get("SCAN_LIMIT", "0")) or None

def get(url, timeout=30, ua=None):
    headers = dict(UA)
    if ua: headers["User-Agent"] = ua
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            import gzip; raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")

def sp500():
    html = get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)
    out = []
    for row in rows:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 4:
            continue
        clean = lambda s: re.sub(r"<[^>]+>", "", s).strip()
        ticker, name, sector = clean(cells[0]), clean(cells[1]), clean(cells[2])
        if ticker and re.fullmatch(r"[A-Z.\-]{1,6}", ticker):
            out.append({"ticker": ticker.replace(".", "-"), "name": name, "sector": sector})
    return out

def cik_map():
    data = json.loads(get("https://www.sec.gov/files/company_tickers.json"))
    return {v["ticker"].replace(".", "-"): int(v["cik_str"]) for v in data.values()}

def prices(tickers):
    """Yahoo Finance spark endpoint, 20 symbols per request (no key).

    Batches of 50 started returning HTTP 400 in Dec 2026, which
    silently produced a scan without prices; 20 works.
    """
    out = {}
    for i in range(0, len(tickers), 20):
        batch = tickers[i:i+20]
        url = ("https://query1.finance.yahoo.com/v7/finance/spark?symbols="
               + ",".join(batch) + "&range=5d&interval=1d")
        for attempt in range(3):
            try:
                data = json.loads(get(url, ua="Mozilla/5.0"))
                got = 0
                for item in data["spark"]["result"]:
                    meta = item["response"][0]["meta"]
                    if meta.get("regularMarketPrice"):
                        got += 1
                    out[item["symbol"]] = {
                        "price": meta.get("regularMarketPrice"),
                        "changePct": meta.get("regularMarketChangePercent"),
                    }
                if got >= len(batch) * 0.9:
                    break
                print("price batch incomplete", got, "/", len(batch),
                      "attempt", attempt + 1)
            except Exception as e:
                print("price error", e, "attempt", attempt + 1)
            time.sleep(2 * (attempt + 1))
        time.sleep(0.5)
    return out

def latest(facts, tag, unit="USD"):
    try:
        items = facts["facts"]["us-gaap"][tag]["units"][unit]
    except (KeyError, TypeError):
        return None
    annual = [i for i in items if i.get("form") in ("10-K", "10-K/A") and i.get("fp") == "FY"]
    pool = annual or items
    if not pool:
        return None
    return max(pool, key=lambda i: i.get("end", ""))["val"]

def latest_any(facts, tags, unit="USD"):
    for t in tags:
        v = latest(facts, t, unit)
        if v is not None:
            return v
    return None

def clamp(x, lo=0, hi=100):
    return max(lo, min(hi, x))

def score_company(c):
    pe, pb, fcfy, roe, margin = c.get("pe"), c.get("pb"), c.get("fcfYield"), c.get("roe"), c.get("margin")
    value = []
    if pe and pe > 0: value.append(clamp(100 - (pe-8)*3))
    if pb and pb > 0: value.append(clamp(100 - (pb-1)*18))
    if fcfy is not None: value.append(clamp(30 + fcfy*500))
    if margin is not None: value.append(clamp(50 + margin*60))
    quality = []
    if roe is not None: quality.append(clamp(35 + roe*160))
    if c.get("netDebtEbitda") is not None: quality.append(clamp(80 - c["netDebtEbitda"]*14))
    if c.get("currentRatio") is not None: quality.append(clamp(30 + c["currentRatio"]*28))
    c["valueScore"] = round(statistics.mean(value), 1) if value else None
    c["qualityScore"] = round(statistics.mean(quality), 1) if quality else None
    c["momentumScore"] = None
    parts = [s for s in (c["valueScore"], c["qualityScore"]) if s is not None]
    # No score without a market price and at least two components:
    # a lone quality score must never look like a valuation verdict.
    if c.get("price") and len(parts) >= 2:
        c["score"] = round(statistics.mean(parts), 1)
    else:
        c["score"] = None
    c["verdict"] = ("недостаточно данных" if c["score"] is None else
                    "дешёвая по модели" if (margin or 0) > 0.25 and c["score"] >= 60
                    else "нейтрально по модели")
    return c

PORTFOLIO_SYMBOLS = ["VWCE.DE", "PPFB.DE", "XDWT.DE", "SXR8.DE"]

def portfolio_history():
    """Daily EUR price history for the owner's ETF portfolio vs S&P 500.

    Yahoo Finance chart endpoint, adjusted close where available. Writes
    data/portfolio_history.json consumed by the "Мой портфель" chart.
    Non-fatal: on any error the previous file is left untouched.
    """
    start = int(datetime(2019, 1, 1, tzinfo=timezone.utc).timestamp())
    end = int(datetime.now(timezone.utc).timestamp()) + 86400
    series = {}
    for sym in PORTFOLIO_SYMBOLS:
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
               f"?period1={start}&period2={end}&interval=1d&events=div%2Csplit")
        data = json.loads(get(url, ua="Mozilla/5.0"))
        result = data["chart"]["result"][0]
        stamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
        adj = (result["indicators"].get("adjclose") or [{}])[0].get("adjclose")
        closes = adj or quote.get("close") or []
        by_date = {}
        for ts, val in zip(stamps, closes):
            if val is None:
                continue
            d = datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
            by_date[d] = round(float(val), 4)
        if len(by_date) < 100:
            raise ValueError(f"{sym}: too few points {len(by_date)}")
        series[sym] = by_date
        print("portfolio history", sym, len(by_date),
              min(by_date), max(by_date))
        time.sleep(0.5)
    dates = sorted(set().union(*[set(v) for v in series.values()]))
    out = {
        "updated": date.today().isoformat(),
        "currency": "EUR",
        "source": "Yahoo Finance, Xetra, adjusted close",
        "dates": dates,
        "series": {sym: [series[sym].get(d) for d in dates]
                   for sym in PORTFOLIO_SYMBOLS},
    }
    path = os.path.join(os.path.dirname(__file__), "data",
                        "portfolio_history.json")
    with open(path, "w") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote", path, len(dates), "dates")
    return out

def main():
    companies = sp500()
    if LIMIT: companies = companies[:LIMIT]
    print("S&P 500 companies:", len(companies))
    ciks = cik_map()
    px = prices([c["ticker"] for c in companies])
    priced = sum(1 for c in companies if px.get(c["ticker"], {}).get("price"))
    print("prices:", priced, "/", len(companies))
    path = os.path.join(os.path.dirname(__file__), "data", "data.json")
    prev = {}
    if os.path.exists(path):
        try: prev = json.load(open(path))
        except Exception: prev = {}
    if companies and priced < len(companies) * 0.95:
        # Broken scan: never overwrite the previous good rating.
        # Keep old data, stamp a warning the app shows, still refresh
        # the ETF portfolio history if that source works.
        msg = (f"Скан {date.today().isoformat()} не опубликован: цены получены "
               f"только для {priced} из {len(companies)} компаний "
               f"(нужно не меньше 95%). Показан предыдущий хороший скан "
               f"от {prev.get('scanDate', 'неизвестной даты')}.")
        print("SCAN REJECTED:", msg)
        if prev.get("value"):
            prev["scanWarning"] = msg
            prev["scanAttemptDate"] = date.today().isoformat()
            try:
                prev["portfolioHistory"] = portfolio_history()
            except Exception as e:
                print("portfolio history error (kept previous):", e)
            with open(path, "w") as f:
                json.dump(prev, f, ensure_ascii=False)
            print("kept previous good scan in", path)
            return
        raise SystemExit("scan rejected and no previous good data: " + msg)
    out = []
    for i, comp in enumerate(companies):
        t = comp["ticker"]; cik = ciks.get(t)
        p = px.get(t, {})
        c = dict(comp, price=p.get("price"), changePct=p.get("changePct"),
                 pe=None, pb=None, ps=None, fcfYield=None, divYield=None, roe=None,
                 roic=None, eps=None, epsGrowth=None, revGrowth=None,
                 netDebtEbitda=None, currentRatio=None, equityRatio=None,
                 marketCap=None, fairValue=None, fairLow=None, fairHigh=None,
                 graham=None, margin=None, risks=[])
        if cik:
            try:
                facts = json.loads(get(
                    f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"))
                ni = latest_any(facts, ["NetIncomeLoss", "ProfitLoss"])
                rev = latest_any(facts, ["RevenueFromContractWithCustomerExcludingAssessedTax",
                                         "Revenues", "SalesRevenueNet"])
                equity = latest(facts, "StockholdersEquity")
                assets = latest(facts, "Assets")
                liab_cur = latest(facts, "LiabilitiesCurrent")
                assets_cur = latest(facts, "AssetsCurrent")
                debt = (latest_any(facts, ["LongTermDebtNoncurrent", "LongTermDebt"]) or 0) + \
                       (latest(facts, "DebtCurrent") or 0)
                cash = latest_any(facts, ["CashAndCashEquivalentsAtCarryingValue"]) or 0
                ocf = latest(facts, "NetCashProvidedByUsedInOperatingActivities")
                capex = latest_any(facts, ["PaymentsToAcquirePropertyPlantAndEquipment"]) or 0
                div = latest_any(facts, ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"])
                shares = latest_any(facts, ["EntityCommonStockSharesOutstanding",
                                            "WeightedAverageNumberOfDilutedSharesOutstanding"],
                                    unit="shares")
                eps = latest_any(facts, ["EarningsPerShareDiluted"], unit="USD/shares")
                opinc = latest(facts, "OperatingIncomeLoss")
                price = c["price"]
                if shares and price:
                    c["marketCap"] = shares * price
                if ni and c["marketCap"]:
                    c["pe"] = c["marketCap"] / ni if ni > 0 else None
                if equity and c["marketCap"] and equity > 0:
                    c["pb"] = c["marketCap"] / equity
                    c["roe"] = ni / equity if ni else None
                if rev and c["marketCap"]:
                    c["ps"] = c["marketCap"] / rev
                if ocf is not None and c["marketCap"]:
                    c["fcfYield"] = (ocf - capex) / c["marketCap"]
                if div and c["marketCap"]:
                    c["divYield"] = div / c["marketCap"]
                if assets_cur and liab_cur:
                    c["currentRatio"] = assets_cur / liab_cur
                if equity and assets:
                    c["equityRatio"] = equity / assets
                if opinc and opinc > 0:
                    c["netDebtEbitda"] = (debt - cash) / opinc
                c["eps"] = eps
                # Simple DCF on free cash flow: 5y growth fading, 9% discount, 2.5% terminal
                if ocf is not None and shares:
                    fcf = ocf - capex
                    if fcf > 0:
                        pv, g = 0.0, 0.06
                        for yr in range(1, 6):
                            pv += fcf * (1+g)**yr / 1.09**yr
                        pv += (fcf * (1+g)**5 * 1.025 / (0.09-0.025)) / 1.09**5
                        c["fairValue"] = (pv - (debt - cash)) / shares
                        c["fairLow"] = c["fairValue"] * 0.7
                        c["fairHigh"] = c["fairValue"] * 1.25
                        if price:
                            c["margin"] = c["fairValue"] / price - 1
                if eps and equity and shares and eps > 0 and equity > 0:
                    c["graham"] = math.sqrt(22.5 * eps * equity / shares)
            except Exception as e:
                print(t, "SEC error", e)
            time.sleep(0.12)  # stay well under SEC 10 req/s
        out.append(score_company(c))
        if (i+1) % 100 == 0:
            print(i+1, "done")
    out.sort(key=lambda c: c["score"] if c["score"] is not None else -1,
             reverse=True)
    pes = [c["pe"] for c in out if c.get("pe")]
    chart = prev.get("chart") or {}
    chart_dates = chart.get("dates") or []
    data = {
        "scanDate": date.today().isoformat(),
        "scanWarning": None,
        "scanAttemptDate": date.today().isoformat(),
        "pricedCount": priced,
        "totals": {"count": len(out),
                   "cheap": sum(1 for c in out
                                if c.get("score") is not None
                                and (c.get("margin") or 0) > 0.25),
                   "medianPe": round(statistics.median(pes), 1) if pes else None},
        "value": out,
        # Growth scan, portfolios chart and paper portfolio carry over
        # until their scanners are ported; their dates stay honest.
        "growth": prev.get("growth", []),
        "growthScanned": prev.get("growthScanned"),
        "growthDate": prev.get("growthDate") or "2026-12-15",
        "chart": prev.get("chart"),
        "portfoliosDate": prev.get("portfoliosDate")
                          or (chart_dates[-1] if chart_dates else "2026-12-15"),
        "paper": prev.get("paper", []),
        "paperDate": prev.get("paperDate") or "2026-12-15",
        "portfolioHistory": prev.get("portfolioHistory"),
    }
    try:
        data["portfolioHistory"] = portfolio_history()
    except Exception as e:
        print("portfolio history error (kept previous):", e)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    print("wrote", path, len(out), "companies")

if __name__ == "__main__":
    main()
