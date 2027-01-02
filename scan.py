#!/usr/bin/env python3
"""Daily value scan: S&P 500 fundamentals from SEC EDGAR + prices from Stooq.
Writes data/data.json consumed by index.html. No API keys needed.
SEC fair-access: identify with a contact email, stay under 10 req/s.
"""
import json, math, os, re, statistics, subprocess, sys, time, urllib.request, csv, io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

# SEC fair access requires a declared User-Agent with a contact email.
# The address is NOT in the public code: it comes from the environment
# (GitHub Actions secret SEC_CONTACT_EMAIL). No secret -> clear stop,
# never a silent fallback to a personal address written in the code.
SEC_CONTACT_EMAIL = os.environ.get("SEC_CONTACT_EMAIL", "").strip()
if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", SEC_CONTACT_EMAIL):
    raise SystemExit(
        "SEC_CONTACT_EMAIL не задан или не похож на email. Скан остановлен: "
        "SEC требует контактный адрес в User-Agent, а в публичный код адрес "
        "не пишется. Задай секрет в GitHub: Settings -> Secrets and "
        "variables -> Actions -> New repository secret, имя "
        "SEC_CONTACT_EMAIL, значение - твой контактный email (в чат и на "
        "скриншотах его не показывай).")
SEC_UA = f"Stocks Research {SEC_CONTACT_EMAIL}"
UA = {"User-Agent": "Stocks Research (personal research bot)",
      "Accept-Encoding": "gzip"}
LIMIT = int(os.environ.get("SCAN_LIMIT", "0")) or None

def get(url, timeout=30, ua=None):
    headers = dict(UA)
    # The contact email goes only to SEC, not to every other source.
    if ua: headers["User-Agent"] = ua
    elif "sec.gov" in url: headers["User-Agent"] = SEC_UA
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
               + ",".join(batch) + "&range=1y&interval=1mo")
        for attempt in range(3):
            try:
                data = json.loads(get(url, ua="Mozilla/5.0"))
                got = 0
                for item in data["spark"]["result"]:
                    meta = item["response"][0]["meta"]
                    if meta.get("regularMarketPrice"):
                        got += 1
                    closes = [v for v in (item["response"][0]
                              .get("indicators", {}).get("quote", [{}])[0]
                              .get("close") or []) if v]
                    mom6 = (closes[-1] / closes[-7] - 1
                            if len(closes) >= 7 and closes[-7] else None)
                    out[item["symbol"]] = {
                        "price": meta.get("regularMarketPrice"),
                        "changePct": meta.get("regularMarketChangePercent"),
                        "momentum6m": mom6,
                        "instrumentType": meta.get("instrumentType"),
                        "exchange": (meta.get("exchangeName")
                                     or meta.get("fullExchangeName")),
                        "volume": meta.get("regularMarketVolume"),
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

# --- only ordinary shares in "Потенциал" and future paper picks ---
# RANGR lesson (28.12.2026): Range Capital Acquisition Corp. Rights at
# $0.16 entered paper v2 because (a) the wide-scan name filter did not
# list "Rights", (b) the known growth list was never re-filtered, and
# (c) there was no price/type/liquidity check. A rights/warrant/unit
# price multiplied by the issuer's share count makes a fake tiny
# market cap and a fake "cheap" score. Frozen paper compositions are
# NOT touched by this filter; it only guards future lists/picks.
MIN_PRICE = 1.0            # below $1: rights/warrants/distress, not Potential
MIN_DOLLAR_VOLUME = 50000  # $/day when Yahoo volume is available
_EXPLICIT_COMMON = re.compile(
    r"\b(common stock|common shares|ordinary shares|common units)\b", re.I)
_NON_COMMON = re.compile(
    r"\b(rights?|warrants?|units?|preferred|preference|debentures?|"
    r"notes?|bonds?|contingent value rights?|cvr|etf|"
    r"exchange[- ]traded fund|closed[- ]end fund|blank check)\b", re.I)

def non_common_reason(ticker, name):
    """Reason this is not an ordinary share, or None. Name/ticker only."""
    name = name or ""
    if _EXPLICIT_COMMON.search(name):
        return None  # e.g. "Preferred Bank - Common Stock" is ordinary
    m = _NON_COMMON.search(name)
    if m:
        return f"в названии бумаги «{m.group(0)}», не обычная акция"
    # Nasdaq 5th-letter convention: R=rights, W=warrants, U=units,
    # P=preferred (RANGR, RANGU). Only when the name does not already
    # say common/ordinary (checked above).
    t = (ticker or "").upper()
    if len(t) == 5 and t[-1] in "RWUP" and "-" not in t:
        return f"тикер {t}: 5-я буква {t[-1]} у Nasdaq - не обычная акция"
    return None

def ordinary_stock_reason(c, check_liquidity=False):
    """None if c may enter Potential/future picks, else the reason."""
    reason = non_common_reason(c.get("ticker"), c.get("name"))
    if reason:
        return reason
    itype = c.get("instrumentType")
    if itype and str(itype).upper() != "EQUITY":
        return f"тип бумаги у источника {itype}, не EQUITY"
    price = c.get("price")
    if price is not None and price < MIN_PRICE:
        return f"цена ${price} ниже ${MIN_PRICE:.0f}"
    if check_liquidity:
        vol = c.get("volume")
        if price and vol and price * vol < MIN_DOLLAR_VOLUME:
            return (f"оборот около ${price * vol:,.0f}/день, ниже "
                    f"${MIN_DOLLAR_VOLUME:,}")
    return None

def annual_items(facts, tag, unit="USD"):
    try:
        items = facts["facts"]["us-gaap"][tag]["units"][unit]
    except (KeyError, TypeError):
        return []
    return [i for i in items
            if i.get("form") in ("10-K", "10-K/A") and i.get("fp") == "FY"
            and i.get("end")]

def _days(item):
    try:
        return (date.fromisoformat(item["end"])
                - date.fromisoformat(item["start"])).days
    except Exception:
        return None

def fiscal_anchor(facts):
    """Latest fiscal year end shared by the main flow statements.

    All flow metrics (income, revenue, cash flow, EPS, dividends) and
    balance metrics are then taken at this same period end instead of
    mixing whatever happens to be newest for each tag.
    """
    ends = []
    for tag in ("NetIncomeLoss", "ProfitLoss",
                "RevenueFromContractWithCustomerExcludingAssessedTax",
                "Revenues", "SalesRevenueNet",
                "NetCashProvidedByUsedInOperatingActivities"):
        for i in annual_items(facts, tag):
            d = _days(i)
            if d is not None and 300 <= d <= 400:
                ends.append(i["end"])
    return max(ends) if ends else None

def at_anchor(facts, tags, anchor, unit="USD", flow=True):
    """Value of the first tag reported for the anchor fiscal year."""
    if not anchor:
        return None
    for tag in tags:
        cands = [i for i in annual_items(facts, tag, unit)
                 if i["end"] == anchor]
        if flow:
            cands = [i for i in cands
                     if _days(i) is not None and 300 <= _days(i) <= 400]
        if cands:
            return cands[-1]["val"]
    return None

def prior_flow(facts, tags, anchor):
    """Same flow metric one fiscal year before the anchor (for growth)."""
    if not anchor:
        return None
    for tag in tags:
        cands = sorted(
            (i for i in annual_items(facts, tag)
             if i["end"] < anchor
             and _days(i) is not None and 300 <= _days(i) <= 400),
            key=lambda i: i["end"])
        if cands:
            return cands[-1]["val"]
    return None

MIN_MARKET_CAP = 50e6   # below this the share count is almost surely wrong
MIN_PE = 1.0

def _fresh_share_value(items):
    items = [i for i in items if i.get("end") and i.get("val")]
    if not items:
        return None, None
    best = max(items, key=lambda i: (i["end"], i.get("filed", "")))
    # A stale value (e.g. before share classes were split) is unsafe.
    if (date.today() - date.fromisoformat(best["end"])).days <= 500:
        return best["val"], best["end"]
    return None, None

def cover_shares(facts):
    try:
        items = facts["facts"]["dei"][
            "EntityCommonStockSharesOutstanding"]["units"]["shares"]
    except (KeyError, TypeError):
        return None, None
    return _fresh_share_value([i for i in items if i.get("form") in
                               ("10-K", "10-K/A", "10-Q", "10-Q/A")])

def diluted_shares(facts):
    return _fresh_share_value(annual_items(
        facts, "WeightedAverageNumberOfDilutedSharesOutstanding", "shares"))

def resolve_shares(facts, ni=None, eps=None):
    """(shares, corrected). Cover page counts only the public class at
    multi-class companies (IBKR/HON): market cap, P/E, P/B and fair value
    were understated several-fold. If cover and diluted average (or
    profit/EPS) disagree by more than ~30%, trust the diluted/implied
    count and mark the correction so the page can warn the novice."""
    cover, cover_date = cover_shares(facts)
    diluted, diluted_date = diluted_shares(facts)
    implied = (ni / eps) if (ni and eps and ni / eps > 0) else None
    # Diluted filed in thousands/millions: units error, not a correction.
    if cover and diluted and diluted < cover * 0.01:
        diluted = None
    if cover and diluted and not 0.7 <= cover / diluted <= 1.43:
        # Profit/EPS agrees with the cover: cover is right (split/issuance
        # after the fiscal year, diluted average is simply old).
        if implied and 0.7 <= cover / implied <= 1.43:
            return cover, False
        # Fresh cover many times the old diluted average, near a split
        # ratio: trust the cover, do not understate cap several-fold.
        ratio = cover / diluted
        if (cover_date and diluted_date and cover_date > diluted_date
                and any(abs(ratio / k - 1) < 0.15 for k in (2, 3, 4, 5, 10))):
            return cover, False
        return diluted, True
    if cover and implied and not diluted and not 0.7 <= cover / implied <= 1.43:
        return implied, True
    if cover:
        return cover, False
    return diluted or implied, False

def latest_shares(facts):
    return resolve_shares(facts)[0]

def check_shares(shares, price, ni, eps):
    """Return (shares, problem). Catches counts filed in thousands/millions."""
    if not shares or not price:
        return shares, None
    if ni and eps and ni / eps > 0:
        implied = ni / eps
        if not 0.02 < shares / implied < 50:
            return None, "число акций не сходится с прибылью на акцию"
    mc = shares * price
    if mc < MIN_MARKET_CAP:
        return None, "неправдоподобно малая капитализация"
    if ni and ni > 0 and mc / ni < MIN_PE:
        return None, "неправдоподобно низкий P/E"
    return shares, None


def annual_series(facts, tags, unit="USD"):
    """{fiscal_year_end: value} for annual flow items, latest filing wins.

    SEC companyfacts already contains the full history (10+ years) and
    quarters; the scan used to read only the latest fiscal year. No
    extra requests are needed for history, quarters, ROIC or dilution.
    """
    out = {}
    for tag in tags:
        for i in annual_items(facts, tag, unit):
            d = _days(i)
            if d is None or not (300 <= d <= 400):
                continue
            end = i["end"]
            if end not in out or i.get("filed", "") >= out[end][0]:
                out[end] = (i.get("filed", ""), i["val"])
        if out:
            break
    return {k: v[1] for k, v in sorted(out.items())}

def cagr(series, years=5):
    """Compound yearly growth over up to `years` fiscal years."""
    ends = sorted(series)
    if len(ends) < 3:
        return None
    last = ends[-1]
    target = str(int(last[:4]) - years) + last[4:]
    past = [e for e in ends if e <= target]
    if not past:
        past = [ends[0]]
    first = past[-1]
    span = (date.fromisoformat(last) - date.fromisoformat(first)).days / 365.25
    a, b = series[first], series[last]
    if span < 2 or a <= 0 or b <= 0:
        return None
    return (b / a) ** (1 / span) - 1

def quarterly_yoy(facts, tags):
    """Latest reported quarter (~90 days) vs the same quarter a year ago."""
    by_end = {}
    for tag in tags:
        try:
            items = facts["facts"]["us-gaap"][tag]["units"]["USD"]
        except (KeyError, TypeError):
            continue
        for i in items:
            if i.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A"):
                continue
            d = _days(i)
            if d is None or not (60 <= d <= 120) or not i.get("end"):
                continue
            end = i["end"]
            if end not in by_end or i.get("filed", "") >= by_end[end][0]:
                by_end[end] = (i.get("filed", ""), i["val"])
        if by_end:
            break
    if len(by_end) < 2:
        return None
    ends = sorted(by_end)
    last = ends[-1]
    target = date.fromisoformat(last).toordinal() - 365
    cand = [e for e in ends[:-1]
            if abs(date.fromisoformat(e).toordinal() - target) <= 45]
    if not cand:
        return None
    prev = by_end[cand[-1]][1]
    cur = by_end[last][1]
    if prev <= 0:
        return None
    return cur / prev - 1

def pe_mismatch_of(c):
    """P/E disagrees with price/EPS: share count or profit is not what
    it seems (multi-class shares, minority interest, split)."""
    pe = c.get("pe")
    if pe and pe > 0 and c.get("eps") and c.get("price") and c["eps"] > 0:
        implied_pe = c["price"] / c["eps"]
        return implied_pe > 1.8 * pe or implied_pe < 0.55 * pe
    return False

def sector_medians(companies):
    """Median P/E per sector; peVsSector = pe / sector median - 1.
    Mismatched P/E values are excluded: one wrong IBKR/HON must not
    move the sector median for everyone else."""
    by = {}
    for c in companies:
        pe = c.get("pe")
        if pe and 0 < pe < 200 and c.get("sector") and not pe_mismatch_of(c):
            by.setdefault(c["sector"], []).append(pe)
    med = {k: statistics.median(v) for k, v in by.items() if len(v) >= 5}
    for c in companies:
        m = med.get(c.get("sector"))
        c["sectorMedianPe"] = round(m, 1) if m else None
        c["peVsSector"] = (c["pe"] / m - 1) if (m and c.get("pe")
                                                and not pe_mismatch_of(c)) else None
    return med

def clamp(x, lo=0, hi=100):
    return max(lo, min(hi, x))


def oneoff_suspected(c):
    return bool(c.get("oneOffNote")
                or (c.get("fcfYield") is not None and c["fcfYield"] > 0.25)
                or (c.get("pe") is not None and 0 < c["pe"] < 4))

def apply_oneoff_penalty(c):
    """Suspected one-off income: score down, never 'high potential'."""
    if oneoff_suspected(c) and c.get("score") is not None:
        c["score"] = round(min(c["score"] - 10, 64), 1)
    return c

def score_company(c):
    pe, pb, fcfy, roe, margin = c.get("pe"), c.get("pb"), c.get("fcfYield"), c.get("roe"), c.get("margin")
    debt = c.get("netDebtEbitda")
    # P/E that disagrees with price/EPS (minority interest, split):
    # numbers are not trustworthy for cheapness points.
    pe_mismatch = pe_mismatch_of(c)
    c["peMismatch"] = pe_mismatch
    _fields = ["pe","pb","fcfYield","roe","roic","margin","netDebtEbitda",
               "revGrowth","epsGrowth","momentum6m","eps"]
    c["dataCompleteness"] = sum(1 for f in _fields if c.get(f) is not None)
    c["dataFields"] = len(_fields)
    value = []
    if pe and pe > 0 and not pe_mismatch: value.append(clamp(100 - (pe-8)*3))
    if c.get("peVsSector") is not None and not pe_mismatch:
        value.append(clamp(50 - c["peVsSector"] * 70))
    if pb and pb > 0 and not pe_mismatch: value.append(clamp(100 - (pb-1)*18))
    if fcfy is not None and not pe_mismatch: value.append(clamp(30 + fcfy*500))
    if margin is not None and not pe_mismatch:
        # Margin points are capped: +137% (ADM) is a model warning,
        # not extra cheapness points.
        value.append(clamp(50 + min(margin, 0.5)*60))
    quality = []
    if roe is not None:
        roe_score = clamp(35 + roe*160)
        # Trap: high ROE from large debt is not a good business.
        # The more debt, the less ROE is allowed to lift quality.
        if debt is not None and debt > 5:
            roe_score = min(roe_score, 35)
        elif debt is not None and debt > 3:
            roe_score = min(roe_score, 50)
        quality.append(roe_score)
    if c.get("roic") is not None:
        quality.append(clamp(30 + c["roic"] * 320))
    if debt is not None: quality.append(clamp(80 - debt*14))
    if c.get("currentRatio") is not None: quality.append(clamp(30 + c["currentRatio"]*28))
    if c.get("niCagr5") is not None:
        quality.append(clamp(45 + c["niCagr5"] * 160))
    if c.get("fcfPositiveYears") is not None:
        quality.append(clamp(15 + c["fcfPositiveYears"] * 17))
    if c.get("shareChange5y") is not None:
        # Dilution: new shares eat the owner's slice.
        quality.append(clamp(70 - c["shareChange5y"] * 160))
    c["valueScore"] = round(statistics.mean(value), 1) if value else None
    c["qualityScore"] = round(statistics.mean(quality), 1) if quality else None
    # Unknown debt must never look like low debt.
    debt_unseen = (debt is None and c.get("fiscalYearEnd")
                   and c.get("debtState") != "ok"
                   and c.get("sector") not in ("Financials", "Real Estate"))
    if debt_unseen and c["qualityScore"] is not None:
        c["qualityScore"] = min(c["qualityScore"], 50.0)
    mom = c.get("momentum6m")
    c["momentumScore"] = (round(clamp(50 + mom * 120), 1)
                          if mom is not None else None)
    parts = [s for s in (c["valueScore"], c["qualityScore"],
                         c["momentumScore"]) if s is not None]
    # No score without a market price and at least two components:
    # a lone quality score must never look like a valuation verdict.
    if c.get("price") and len(parts) >= 2:
        c["score"] = round(statistics.mean(parts), 1)
    else:
        c["score"] = None
    apply_oneoff_penalty(c)
    # --- trap flags, shown in the table and priced into the score ---
    flags = []
    if c.get("dataIssue"):
        flags.append("ошибка в данных: " + c["dataIssue"])
    if debt_unseen:
        flags.append(
            "долг есть, а операционной прибыли нет"
            if c.get("debtState") == "noprofit" else
            "долг не виден: проверь в отчёте"
            if c.get("debtState") == "unknown" else
            "долг к прибыли не посчитан")
    if c["valueScore"] is None or not c.get("marketCap"):
        c["score"] = None
    if roe is not None and roe > 0.2 and debt is not None and debt > 3:
        flags.append("ROE высокий при большом долге")
    margin_base = c.get("marginBase")
    weak_signs = sum([
        debt is not None and debt > 4,
        fcfy is not None and fcfy < 0,
        c.get("revGrowth") is not None and c["revGrowth"] < 0,
        c.get("epsGrowth") is not None and c["epsGrowth"] < -0.2,
        c.get("niCagr5") is not None and c["niCagr5"] < 0,
        c.get("fcfToNi") is not None and c["fcfToNi"] > 2.5,
        c["qualityScore"] is not None and c["qualityScore"] < 40])
    # ADM lesson: trap must also fire at margin 25-60% when several
    # weaknesses coincide; one weak sign alone is not a trap.
    if margin_base is not None and ((margin_base > 0.6 and weak_signs >= 1)
                                    or (margin_base > 0.25 and weak_signs >= 3)):
        flags.append("ловушка стоимости? дёшево при слабом бизнесе")
        if c["score"] is not None:
            c["score"] = round(max(0, c["score"] - 8), 1)
    if c.get("shareChange5y") is not None and c["shareChange5y"] > 0.2:
        flags.append("сильное размытие акций за 5 лет")
    if c.get("niPositiveYears") is not None and c["niPositiveYears"] <= 2:
        flags.append("прибыль нестабильна: плюс только "
                     f"{c['niPositiveYears']} из 5 лет")
    if c.get("qNiGrowth") is not None and c["qNiGrowth"] < -0.3:
        flags.append("прибыль последнего квартала резко вниз")
    if fcfy is not None and fcfy > 0.25:
        flags.append(f"FCF доходность необычно высокая ({fcfy*100:.0f}%): "
                     "проверь отчёт, возможен разовый доход")
    if pe is not None and 0 < pe < 4:
        flags.append(f"P/E необычно низкий ({pe:.1f}): "
                     "проверь отчёт, возможна разовая прибыль")
    if pe and pe > 0 and c.get("eps") and c.get("price") and c["eps"] > 0:
        implied_pe = c["price"] / c["eps"]
        if implied_pe > 1.8 * pe or implied_pe < 0.55 * pe:
            flags.append(f"P/E не сходится с прибылью на акцию "
                         f"({pe:.1f} против {implied_pe:.1f}): проверь отчёт")
    if margin is not None and margin > 0.8:
        flags.append("⚠ запас нереально большой, модель может ошибаться")
    if c.get("sharesCorrected"):
        flags.append("число акций с обложки отчёта не сходилось с разбавленным: "
                     "капитализация и справедливая цена пересчитаны по разбавленному, "
                     "цифры менее надёжны")
    if c.get("netIncome") is not None and c["netIncome"] < 0:
        flags.append("компания убыточна за год: чистая прибыль отрицательная")
    if c.get("oneOffNote"):
        flags.append("похоже на разовый доход: " + c["oneOffNote"])
    c["flags"] = flags
    _trap = any("ловушка стоимости" in f for f in flags)
    c["verdict"] = ("недостаточно данных" if c["score"] is None else
                    "дешёвая по модели" if 0.25 < (margin or 0) <= 0.8 and c["score"] >= 60
                    and (c.get("netIncome") or 0) > 0 and not c.get("peMismatch")
                    and not _trap and not oneoff_suspected(c)
                    else "нейтрально по модели")
    return c

# DCF assumptions by sector: (5y FCF growth, discount, terminal growth).
# Financials and real estate: FCF-based DCF is not meaningful there
# (debt is raw material / depreciation dominates), so no fair value.
DCF_SECTORS = {
    "Financials": None,
    "Real Estate": None,
    "Utilities": (0.03, 0.07, 0.02),
    "Energy": (0.02, 0.10, 0.01),
    "Materials": (0.03, 0.10, 0.015),
    "Consumer Staples": (0.04, 0.08, 0.025),
    "Health Care": (0.06, 0.09, 0.025),
    "Information Technology": (0.08, 0.10, 0.03),
    "Technology": (0.08, 0.10, 0.03),
    "Communication Services": (0.06, 0.09, 0.025),
    "Consumer Discretionary": (0.05, 0.09, 0.025),
    "Industrials": (0.05, 0.09, 0.02),
}
DCF_DEFAULT = (0.05, 0.09, 0.025)


def one_off_note(ni, opinc, prev_ni, rev, prev_rev, fcf, fcf_hist, pretax):
    """Признаки разового дохода по числам отчёта SEC. Не доказательство:
    робот показывает причину, человек сверяет с отчётом."""
    notes = []
    if ni and opinc is not None and opinc > 0 and ni > 1.5 * opinc:
        notes.append(f"чистая прибыль в {ni/opinc:.1f} раза выше операционной")
    if ni and pretax is not None and pretax > 0 and ni > pretax:
        notes.append("чистая прибыль выше прибыли до налога (налоговая льгота?)")
    if (ni and prev_ni and prev_ni > 0 and ni > 2 * prev_ni
            and rev and prev_rev and prev_rev > 0 and rev / prev_rev - 1 < 0.2):
        notes.append(f"прибыль выросла в {ni/prev_ni:.1f} раза при росте выручки "
                     f"{(rev/prev_rev-1)*100:.0f}%")
    prior_fcf = sorted(v for v in (fcf_hist or []) if v and v > 0)
    if fcf and len(prior_fcf) >= 3:
        med = prior_fcf[len(prior_fcf)//2]
        if med > 0 and fcf > 2.5 * med:
            notes.append(f"свободный денежный поток в {fcf/med:.1f} раза выше "
                         "обычного за прошлые годы")
    return "; ".join(notes) or None

def fill_metrics(c, facts):
    """Fill valuation metrics from one fiscal year (the anchor period)."""
    anchor = fiscal_anchor(facts)
    c["fiscalYearEnd"] = anchor
    if not anchor:
        c["dcfNote"] = "нет годового отчёта SEC за один период"
        return c
    A = lambda tags, **kw: at_anchor(facts, tags, anchor, **kw)
    ni = A(["NetIncomeLoss", "ProfitLoss"])
    rev = A(["RevenueFromContractWithCustomerExcludingAssessedTax",
             "Revenues", "SalesRevenueNet"])
    equity = A(["StockholdersEquity"], flow=False)
    assets = A(["Assets"], flow=False)
    liab_cur = A(["LiabilitiesCurrent"], flow=False)
    assets_cur = A(["AssetsCurrent"], flow=False)
    debt_long = A(["LongTermDebtNoncurrent",
                   "LongTermDebtAndCapitalLeaseObligations",
                   "LongTermDebt",
                   "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
                   "DebtLongtermAndShorttermCombinedAmount",
                   "LongTermNotesPayable", "SeniorNotes",
                   "ConvertibleDebtNoncurrent", "ConvertibleNotesPayable",
                   "LongTermLineOfCredit", "NotesPayable"], flow=False)
    debt_short = A(["DebtCurrent", "LongTermDebtCurrent",
                    "LongTermDebtAndCapitalLeaseObligationsCurrent",
                    "ShortTermBorrowings", "NotesPayableCurrent",
                    "ConvertibleDebtCurrent"], flow=False)
    debt_known = debt_long is not None or debt_short is not None
    debt = (debt_long or 0) + (debt_short or 0)
    cash = A(["CashAndCashEquivalentsAtCarryingValue"], flow=False) or 0
    ocf = A(["NetCashProvidedByUsedInOperatingActivities"])
    capex = A(["PaymentsToAcquirePropertyPlantAndEquipment",
                      "PaymentsToAcquireProductiveAssets",
                      "PaymentsToAcquireOtherPropertyPlantAndEquipment"])
    oilgas = A(["PaymentsToAcquireOilAndGasPropertyAndEquipment"])
    if oilgas is not None:
        capex = (capex or 0) + oilgas
    div = A(["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"])
    eps = A(["EarningsPerShareDiluted"], unit="USD/shares")
    opinc = A(["OperatingIncomeLoss"])
    if opinc is None:
        # Some companies report no operating line: pretax income + interest.
        pretax = A(["IncomeLossFromContinuingOperationsBeforeIncomeTaxes"
                    "ExtraordinaryItemsNoncontrollingInterest",
                    "IncomeLossFromContinuingOperationsBeforeIncomeTaxes"
                    "MinorityInterestAndIncomeLossFromEquityMethodInvestments"])
        interest = A(["InterestExpense", "InterestExpenseNonoperating",
                      "InterestAndDebtExpense"])
        if pretax is not None and interest is not None:
            opinc = pretax + interest
    price = c.get("price")
    shares_raw, shares_corrected = resolve_shares(facts, ni, eps)
    c["sharesCorrected"] = shares_corrected
    shares, issue = check_shares(shares_raw, price, ni, eps)
    if issue:
        c["dataIssue"] = issue
    if shares and price:
        c["marketCap"] = shares * price
    mc = c.get("marketCap")
    if ni and mc and ni > 0:
        c["pe"] = mc / ni
    if equity and mc and equity > 0:
        c["pb"] = mc / equity
        if ni:
            c["roe"] = ni / equity
    if rev and mc:
        c["ps"] = mc / rev
    if ocf is not None and capex is not None and mc:
        c["fcfYield"] = (ocf - capex) / mc
    if div and mc:
        c["divYield"] = div / mc
    if assets_cur and liab_cur:
        c["currentRatio"] = assets_cur / liab_cur
    if equity and assets:
        c["equityRatio"] = equity / assets
    c["debtState"] = ("unknown" if not debt_known else
                      "noprofit" if debt > cash and not (opinc and opinc > 0)
                      else "ok")
    if opinc and opinc > 0:
        if debt_known:
            c["netDebtEbitda"] = (debt - cash) / opinc
    c["eps"] = eps
    c["netIncome"] = ni
    _fcf_now = (ocf - capex) if ocf is not None and capex is not None else None
    c["fcfToNi"] = (_fcf_now / ni) if (_fcf_now is not None and ni and ni > 0) else None
    prev_rev = prior_flow(
        facts, ["RevenueFromContractWithCustomerExcludingAssessedTax",
                "Revenues", "SalesRevenueNet"], anchor)
    if rev and prev_rev and prev_rev > 0:
        c["revGrowth"] = rev / prev_rev - 1
    prev_ni = prior_flow(facts, ["NetIncomeLoss", "ProfitLoss"], anchor)
    if ni and prev_ni and prev_ni > 0:
        c["epsGrowth"] = ni / prev_ni - 1
    # --- history 5 years, quarters, ROIC, dilution (same SEC file) ---
    ni_hist = annual_series(facts, ["NetIncomeLoss", "ProfitLoss"])
    rev_hist = annual_series(
        facts, ["RevenueFromContractWithCustomerExcludingAssessedTax",
                "Revenues", "SalesRevenueNet"])
    ocf_hist = annual_series(
        facts, ["NetCashProvidedByUsedInOperatingActivities"])
    capex_hist = annual_series(
        facts, ["PaymentsToAcquirePropertyPlantAndEquipment",
                "PaymentsToAcquireProductiveAssets",
                "PaymentsToAcquireOtherPropertyPlantAndEquipment"])
    oilgas_hist = annual_series(
        facts, ["PaymentsToAcquireOilAndGasPropertyAndEquipment"])
    fcf_hist = {e: ocf_hist[e] - capex_hist.get(e, 0) - oilgas_hist.get(e, 0)
                for e in ocf_hist if e in capex_hist or e in oilgas_hist}
    c["niCagr5"] = cagr(ni_hist)
    c["revCagr5"] = cagr(rev_hist)
    c["fcfCagr5"] = cagr(fcf_hist)
    last5_ni = [ni_hist[e] for e in sorted(ni_hist)[-5:]]
    c["niPositiveYears"] = (sum(1 for v in last5_ni if v > 0)
                            if len(last5_ni) >= 3 else None)
    last5_fcf = [fcf_hist[e] for e in sorted(fcf_hist)[-5:]]
    c["fcfPositiveYears"] = (sum(1 for v in last5_fcf if v > 0)
                             if len(last5_fcf) >= 3 else None)
    c["historyYears"] = len(ni_hist)
    c["qRevGrowth"] = quarterly_yoy(
        facts, ["RevenueFromContractWithCustomerExcludingAssessedTax",
                "Revenues", "SalesRevenueNet"])
    c["qNiGrowth"] = quarterly_yoy(facts, ["NetIncomeLoss", "ProfitLoss"])
    pretax_all = A(["IncomeLossFromContinuingOperationsBeforeIncomeTaxes"
                    "ExtraordinaryItemsNoncontrollingInterest",
                    "IncomeLossFromContinuingOperationsBeforeIncomeTaxes"
                    "MinorityInterestAndIncomeLossFromEquityMethodInvestments"])
    fcf_now = (ocf - capex) if ocf is not None and capex is not None else None
    prior_fcf_vals = [fcf_hist[e] for e in sorted(fcf_hist)[:-1]]
    c["oneOffNote"] = one_off_note(ni, opinc, prev_ni, rev, prev_rev,
                                   fcf_now, prior_fcf_vals, pretax_all)
    # ROIC approx: operating profit after 21% tax / invested capital
    # (equity + debt - cash). Unlike ROE it cannot be inflated by debt.
    invested = (equity or 0) + debt - cash
    if opinc and opinc > 0 and invested > 0:
        c["roic"] = opinc * 0.79 / invested
    sh_hist = annual_series(
        facts, ["WeightedAverageNumberOfDilutedSharesOutstanding"],
        unit="shares")
    if len(sh_hist) >= 3:
        ends = sorted(sh_hist)
        target = str(int(ends[-1][:4]) - 5) + ends[-1][4:]
        past = [e for e in ends if e <= target] or [ends[0]]
        if sh_hist[past[-1]] > 0:
            ratio = sh_hist[ends[-1]] / sh_hist[past[-1]]
            # Old filings are not split-adjusted: a 3:1 split looks
            # like +200% dilution. Undo near-integer split ratios.
            for split in (2, 3, 4, 5, 10, 20):
                if abs(ratio / split - 1) < 0.25:
                    ratio = ratio / split
                    break
                if abs(ratio * split - 1) < 0.25:
                    ratio = ratio * split
                    break
            c["shareChange5y"] = ratio - 1
    # --- DCF with sector assumptions and honesty guards ---
    sector = c.get("sector") or ""
    assumptions = DCF_SECTORS.get(sector, DCF_DEFAULT)
    fcf_year = (ocf - capex) if ocf is not None and capex is not None else None
    hist_vals = sorted(fcf_hist[e] for e in sorted(fcf_hist)[-5:])
    fcf = (hist_vals[len(hist_vals)//2] if len(hist_vals) >= 3 else fcf_year)
    c["fcfMedianYears"] = len(hist_vals) if len(hist_vals) >= 3 else None
    if assumptions is None:
        c["dcfNote"] = ("DCF по FCF неприменим для сектора «" + sector +
                        "»: справедливая цена не считается")
    elif fcf is None or not shares:
        c["dcfNote"] = "нет данных FCF или числа акций для DCF"
    elif fcf <= 0:
        c["dcfNote"] = "отрицательный свободный денежный поток: DCF неприменим"
    elif mc and fcf / mc > 0.35:
        c["dcfNote"] = ("FCF аномально велик против капитализации "
                        "(разовый доход?): DCF недостоверен, не показан")
    else:
        g, disc, term = assumptions
        def dcf(growth):
            pv = 0.0
            for yr in range(1, 6):
                pv += fcf * (1 + growth) ** yr / (1 + disc) ** yr
            pv += (fcf * (1 + growth) ** 5 * (1 + term)
                   / (disc - term)) / (1 + disc) ** 5
            return (pv - (debt - cash)) / shares
        fair = dcf(g)
        # Honest range, not false precision: growth assumption -2pp/+2pp.
        fair_low = dcf(max(g - 0.02, -0.02))
        fair_high = dcf(g + 0.02)
        if fair > 0 and price and fair / price > 4:
            c["dcfNote"] = ("модельная цена в разы выше рыночной: "
                            "допущения DCF, скорее всего, не подходят, "
                            "цифра не показана")
        elif fair > 0:
            c["fairValue"] = fair
            c["fairLow"] = fair_low if fair_low > 0 else None
            c["fairHigh"] = fair_high if fair_high > 0 else None
            if price:
                c["marginBase"] = fair / price - 1
                # Margin of safety from the cautious border of the range.
                c["margin"] = fair_low / price - 1
            c["dcfNote"] = (f"DCF диапазон: рост FCF {max(g-0.02,-0.02):.0%}"
                            f"..{g+0.02:.0%}/год 5 лет, дисконт {disc:.0%}, "
                            f"терминальный {term:.1%} (допущения сектора); "
                            f"запас прочности от осторожной границы; поток — медиана за {c.get('fcfMedianYears') or 1} лет")
        else:
            c["dcfNote"] = "DCF даёт неположительную цену: не показан"
    # EPS from the report can predate a stock split; profit per current
    # share (ni/shares) is split-proof, reported EPS is only a fallback.
    # min() guards both ways: split makes reported EPS too high,
    # minority interest makes ni/shares too high. Loss -> no Graham.
    eps_adj = None
    if ni and ni > 0 and shares:
        eps_adj = ni / shares
        if eps and eps > 0:
            eps_adj = min(eps_adj, eps)
    if eps_adj and equity and shares and eps_adj > 0 and equity > 0:
        c["graham"] = math.sqrt(22.5 * eps_adj * equity / shares)
    return c

def fetch_facts(cik):
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    for attempt in range(4):
        try:
            time.sleep(0.5)  # 4 workers: stay well under SEC's limit
            return json.loads(get(url))
        except Exception as e:
            if getattr(e, "code", None) == 404 or attempt == 3:
                raise
            time.sleep(15 * (attempt + 1))

def fill_in_chunks(pairs):
    """Fill metrics for (company, cik) pairs in small chunks.

    SEC companyfacts JSON is huge; holding 900 of them at once runs
    out of memory. Fetch 40 at a time with 4 workers (SEC fair access
    is under 10 req/s), fill, then drop the raw facts.
    """
    todo = [(c, cik) for c, cik in pairs if cik]
    done = 0
    for i in range(0, len(todo), 40):
        chunk = todo[i:i+40]
        def one(pair):
            c, cik = pair
            try:
                return c, fetch_facts(cik)
            except Exception as e:
                print(c.get("ticker"), "SEC error", e)
                return c, None
        with ThreadPoolExecutor(max_workers=4) as ex:
            for c, facts in ex.map(one, chunk):
                if facts:
                    try:
                        fill_metrics(c, facts)
                    except Exception as e:
                        print(c.get("ticker"), "metrics error", e)
                    done += 1
        print("SEC filled", min(i+40, len(todo)), "/", len(todo))
    return done

def blank_company(comp, p):
    return dict(comp, price=p.get("price"), changePct=p.get("changePct"),
                momentum6m=p.get("momentum6m"),
                instrumentType=p.get("instrumentType"),
                exchange=p.get("exchange"), volume=p.get("volume"),
                pe=None, pb=None, ps=None, fcfYield=None, divYield=None,
                roe=None, roic=None, eps=None, epsGrowth=None,
                revGrowth=None, netDebtEbitda=None, currentRatio=None,
                equityRatio=None, marketCap=None, fairValue=None,
                fairLow=None, fairHigh=None, graham=None, margin=None,
                marginBase=None, niCagr5=None, revCagr5=None,
                fcfCagr5=None, niPositiveYears=None,
                fcfPositiveYears=None, historyYears=None,
                qRevGrowth=None, qNiGrowth=None, shareChange5y=None,
                sectorMedianPe=None, peVsSector=None,
                insiderNet6m=None, insiderBuys6m=None, insiderBuyers6m=None, insiderDate=None,
                addedDate=None, flags=[],
                dcfNote=None, fiscalYearEnd=None, dataIssue=None, risks=[])

def growth_scan(prev_growth, ciks):
    """Refresh the known growth universe with fresh prices and SEC data.

    The original universe (1164 scanned, 380 shown) came from a wider
    screen that is not ported; this refreshes those 380 names honestly
    and reports how many were actually refreshed.
    """
    tickers = [g["ticker"] for g in prev_growth if g.get("ticker")]
    if not tickers:
        return [], 0
    px = prices(tickers)
    kept = []
    for g in prev_growth:
        probe = dict(g, **{k: px.get(g["ticker"], {}).get(k)
                           for k in ("price", "instrumentType")})
        reason = ordinary_stock_reason(probe)
        if reason:
            print("growth dropped non-ordinary:", g["ticker"], "-", reason)
        else:
            kept.append(g)
    out = [blank_company({"ticker": g["ticker"],
                          "name": g.get("name", g["ticker"]),
                          "sector": g.get("sector", "")},
                         px.get(g["ticker"], {}))
           for g in kept]
    for c, g in zip(out, kept):
        c["addedDate"] = g.get("addedDate") or g.get("discovered")
    fill_in_chunks([(c, ciks.get(c["ticker"])) for c in out])
    sector_medians(out)
    for c in out:
        score_company(c)
        growth_parts = []
        if c.get("revGrowth") is not None:
            growth_parts.append(clamp(45 + c["revGrowth"] * 90))
        if c.get("epsGrowth") is not None:
            growth_parts.append(clamp(45 + c["epsGrowth"] * 45))
        c["growthScore"] = (round(statistics.mean(growth_parts), 1)
                            if growth_parts else None)
        parts = [x for x in (c["growthScore"], c["qualityScore"],
                             c["valueScore"], c["momentumScore"])
                 if x is not None]
        c["score"] = (round(statistics.mean(parts), 1)
                      if c.get("price") and c.get("marketCap")
                      and c["valueScore"] is not None
                      and len(parts) >= 2 else None)
        if c["score"] is not None and any(
                "ловушка стоимости" in f for f in (c.get("flags") or [])):
            c["score"] = round(max(0, c["score"] - 8), 1)
        apply_oneoff_penalty(c)
        c["strengthScore"] = c["qualityScore"]
        c["verdict"] = ("недостаточно данных" if c["score"] is None else
                        "высокий балл роста по модели"
                        if c["score"] >= 65 and not oneoff_suspected(c)
                        else "нейтрально по модели")
        if (c.get("revGrowth") or 0) > 0.8:
            c["risks"] = ["Выручка выросла очень резко: возможен разовый "
                          "доход или низкая база прошлого года"]
    out.sort(key=lambda c: c["score"] if c["score"] is not None else -1,
             reverse=True)
    refreshed = sum(1 for c in out if c.get("price"))
    print("growth refreshed:", refreshed, "/", len(out))
    return out, refreshed


def listed_universe():
    """Ordinary shares from Nasdaq Trader symbol-directory files.

    Columns (Nasdaq Trader definitions): nasdaqlisted =
    Symbol|Security Name|Market Category|Test Issue|Financial Status|
    Round Lot Size|ETF|NextShares; otherlisted = ACT Symbol|Security
    Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ
    Symbol. The files list EVERYTHING (rights, warrants, units,
    preferreds, notes, ETFs), so type columns and the security name
    are both checked. Exchange codes: N=NYSE, A=NYSE American,
    Z=Cboe BZX, V=IEX; P=NYSE Arca is mostly ETFs/ETPs, skipped.
    """
    out = {}
    for url, is_nasdaq in (
            ("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt", True),
            ("https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt", False)):
        try:
            text = get(url)
        except Exception as e:
            print("listed universe error", e); continue
        lines = text.strip().splitlines()
        if not lines:
            continue
        head = [h.strip() for h in lines[0].split("|")]
        idx = {h: i for i, h in enumerate(head)}
        sym_key = "Symbol" if is_nasdaq else "ACT Symbol"
        for line in lines[1:]:
            if line.startswith("File Creation Time"):
                continue
            cells = line.split("|")
            def cell(key):
                i = idx.get(key)
                return cells[i].strip() if i is not None and i < len(cells) else ""
            sym = cell(sym_key).replace(".", "-")
            name = cell("Security Name")
            if not re.fullmatch(r"[A-Z][A-Z\-]{0,5}", sym):
                continue
            if cell("ETF") == "Y" or cell("Test Issue") == "Y":
                continue
            if is_nasdaq and cell("Financial Status") not in ("N", ""):
                continue  # deficient/delinquent/bankrupt issuer
            if not is_nasdaq and cell("Exchange") not in ("N", "A", "Z", "V"):
                continue
            if non_common_reason(sym, name):
                continue
            # Legacy discovery exclusion, but an explicit common-stock
            # REIT ("... Trust - Common Stock") is an ordinary share.
            if not _EXPLICIT_COMMON.search(name) and re.search(
                    r"(fund|trust)", name, re.I):
                continue
            out[sym] = name
    return out

def growth_discovery(prev_growth, ciks, exclude):
    """Weekly rotating wide scan outside S&P 500 and known growth list.

    Each run checks the next 800 listed symbols (rotation by ISO week),
    scores them like the growth tab, and merges any with score>=60.
    Over about three months the whole listed universe is covered.
    """
    universe=listed_universe()
    known={g["ticker"] for g in prev_growth}
    candidates=sorted(s for s in universe if s not in known and s not in exclude)
    if not candidates:
        return prev_growth,0,[]
    week=date.today().isocalendar()[1]
    start=(week*800)%len(candidates)
    batch=[candidates[(start+i)%len(candidates)] for i in range(min(800,len(candidates)))]
    print("wide discovery batch:",len(batch),"of",len(candidates),"offset",start)
    px=prices(batch)
    out=[]
    for s in batch:
        p=px.get(s,{})
        if not p.get("price"):
            continue
        probe={"ticker":s,"name":universe.get(s,s),"price":p.get("price"),
               "instrumentType":p.get("instrumentType"),
               "volume":p.get("volume")}
        reason=ordinary_stock_reason(probe,check_liquidity=True)
        if reason:
            print("discovery skipped non-ordinary:",s,"-",reason)
            continue
        out.append(blank_company({"ticker":s,"name":universe.get(s,s),
                                  "sector":""},p))
    fill_in_chunks([(c,ciks.get(c["ticker"])) for c in out])
    found=[]
    for c in out:
        score_company(c)
        parts=[]
        if c.get("revGrowth") is not None: parts.append(clamp(45+c["revGrowth"]*90))
        if c.get("epsGrowth") is not None: parts.append(clamp(45+c["epsGrowth"]*45))
        c["growthScore"]=round(statistics.mean(parts),1) if parts else None
        allparts=[x for x in (c["growthScore"],c["qualityScore"],c["valueScore"],c["momentumScore"]) if x is not None]
        c["score"]=round(statistics.mean(allparts),1) if c.get("price") and c.get("marketCap") and c["valueScore"] is not None and len(allparts)>=2 else None
        apply_oneoff_penalty(c)
        c["strengthScore"]=c["qualityScore"]
        c["verdict"]=("высокий балл роста по модели" if (c["score"] or 0)>=65 and not oneoff_suspected(c) else "нейтрально по модели")
        c["discovered"]=date.today().isoformat()
        c["addedDate"]=date.today().isoformat()
        if (c["score"] or 0)>=60:
            found.append(c)
    print("wide discovery found:",len(found))
    merged=list(prev_growth)+found
    merged.sort(key=lambda c:c["score"] if c.get("score") is not None else -1,reverse=True)
    dropped=[{"ticker":c["ticker"],"name":c.get("name",c["ticker"]),
              "removedDate":date.today().isoformat(),
              "reason":"выпала из списка при широком переотборе (балл ниже остальных, список ограничен 500)"}
             for c in merged[500:]]
    return merged[:500],len(found),dropped

PAPER_START = "2026-12-15"
PAPER_SPY_START = 693.97
PAPER_TOTAL = 10000.0
# Raise to freeze new v2 check portfolios once (rev 2: share count fix).
PAPER_V2_REV = 2

def split_factor(symbol, since):
    """How many shares one share bought on `since` has become through splits.
    None if Yahoo cannot be asked: then the position counts as unpriced."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?range=5y&interval=1d&events=split")
    try:
        res = json.loads(get(url, ua="Mozilla/5.0"))["chart"]["result"][0]
        factor = 1.0
        for ev in ((res.get("events") or {}).get("splits") or {}).values():
            day = datetime.fromtimestamp(ev["date"], timezone.utc).date()
            if day.isoformat() > since:
                factor *= ev["numerator"] / ev["denominator"]
        return factor
    except Exception as e:
        print("split check failed", symbol, e)
        return None


def paper_update(prev_paper, start=None, spy_start=None, prev_history=None):
    """Revalue the paper portfolio at fresh prices vs SPY from start."""
    tickers = [p[0] for p in prev_paper] + ["SPY"]
    px = prices(tickers)
    per = PAPER_TOTAL / len(prev_paper) if prev_paper else 0
    rows, total, missing = [], 0.0, []
    for ticker, name, buy in prev_paper:
        now = px.get(ticker, {}).get("price")
        factor = split_factor(ticker, start or PAPER_START) if now else None
        if not now or not buy or not factor:
            missing.append(ticker)
            rows.append({"ticker": ticker, "name": name, "buy": buy,
                         "now": now, "value": None, "returnPct": None})
            continue
        buy = buy / factor      # frozen price, expressed in today's shares
        value = per * now / buy
        total += value
        rows.append({"ticker": ticker, "name": name, "buy": buy,
                     "now": now, "value": round(value, 2),
                     "returnPct": round((now / buy - 1) * 100, 2)})
    spy_now = px.get("SPY", {}).get("price")
    # First run of a check (no spy_start yet): today is the start, so the
    # S&P 500 line starts at the same $10,000, not at the December price.
    eff_spy_start = spy_start or (spy_now if start else PAPER_SPY_START)
    today = date.today().isoformat()
    point = {"date": today,
             "total": round(total, 2) if not missing else None,
             "spy": (round(PAPER_TOTAL * spy_now / eff_spy_start, 2)
                     if spy_now and eff_spy_start else None)}
    history = [h for h in (prev_history or []) if h.get("date") != today]
    if not history:
        history = [{"date": start or PAPER_START, "total": PAPER_TOTAL,
                    "spy": PAPER_TOTAL}]
    if history[-1].get("date") != today:
        history.append(point)
    return {
        "start": start or PAPER_START, "updated": today,
        "startTotal": PAPER_TOTAL,
        "total": round(total, 2) if not missing else None,
        "returnPct": (round((total / PAPER_TOTAL - 1) * 100, 2)
                      if not missing else None),
        "spyStart": eff_spy_start, "spyNow": spy_now,
        "spyReturnPct": (round((spy_now / eff_spy_start - 1) * 100, 2)
                         if spy_now and eff_spy_start else None),
        "missing": missing, "positions": rows, "history": history[-400:],
    }


def insider_activity(companies, ciks, top_n=50):
    """Form 4 insider buys/sells, last 180 days, top candidates only.

    For all 503 daily this would be 503 submissions files plus
    thousands of Form 4 XMLs, and most sales are pre-planned
    (10b5-1), so the signal is weak. Weekly for the top-50 by score
    is the honest compromise. Codes: P = open-market buy,
    S = open-market sale. Guarded: any failure leaves None.
    """
    import xml.etree.ElementTree as ET
    ranked = sorted([c for c in companies if c.get("score") is not None],
                    key=lambda c: -c["score"])[:top_n]
    cutoff = (date.today() - __import__("datetime").timedelta(days=180)).isoformat()
    done = 0
    for c in ranked:
        cik = ciks.get(c["ticker"])
        if not cik:
            continue
        try:
            sub = json.loads(get(
                f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
            r = sub["filings"]["recent"]
            net, buys, checked = 0.0, 0, 0
            buyers = set()
            for i, form in enumerate(r["form"]):
                if form != "4" or r["filingDate"][i] < cutoff or checked >= 25:
                    continue
                acc = r["accessionNumber"][i].replace("-", "")
                doc = r["primaryDocument"][i].split("/")[-1]
                xml = get(f"https://www.sec.gov/Archives/edgar/data/"
                          f"{cik}/{acc}/{doc}")
                checked += 1
                root = ET.fromstring(xml)
                for tx in root.iter("nonDerivativeTransaction"):
                    code = tx.findtext(".//transactionCode")
                    sh = tx.findtext(".//transactionShares/value")
                    pr = tx.findtext(".//transactionPricePerShare/value")
                    if code not in ("P", "S") or not sh or not pr:
                        continue
                    amount = float(sh) * float(pr)
                    if code == "P":
                        net += amount; buys += 1
                        buyers.add(root.findtext(".//rptOwnerCik") or acc)
                    else:
                        net -= amount
                time.sleep(0.12)
            c["insiderNet6m"] = round(net)
            c["insiderBuys6m"] = buys
            c["insiderBuyers6m"] = len(buyers)
            c["insiderDate"] = date.today().isoformat()
            done += 1
        except Exception as e:
            print("insider error", c.get("ticker"), e)
        time.sleep(0.12)
    print("insider checked:", done, "of", len(ranked))
    return done

def risk_numbers(symbol):
    """One year of daily prices: yearly swing, worst fall, daily turnover."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?range=1y&interval=1d")
    res = json.loads(get(url, ua="Mozilla/5.0"))["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q["close"]
    closes = [v for v in adj if v]
    if len(closes) < 120:      # too young for a fair one-year picture
        return {}
    moves = [b / a - 1 for a, b in zip(closes, closes[1:])]
    peak, worst = closes[0], 0.0
    for v in closes:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    money = [c * n for c, n in zip(q["close"], q["volume"]) if c and n][-20:]
    return {"volatility": round(statistics.stdev(moves) * math.sqrt(252), 3),
            "drawdown1y": round(worst, 3),
            "turnover": round(sum(money) / len(money)) if money else None}

def add_risk(companies):
    def one(c):
        try:
            c.update(risk_numbers(c["ticker"]))
        except Exception as e:
            print("risk error", c.get("ticker"), e)
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(one, companies))
    print("risk numbers:", sum(1 for c in companies if c.get("volatility")),
          "of", len(companies))

SIC_SECTORS = [   # first matching range wins
    (6798, 6798, "Real Estate"), (6500, 6599, "Real Estate"),
    (6000, 6799, "Financials"), (2833, 2836, "Health Care"),
    (3826, 3826, "Health Care"), (3841, 3851, "Health Care"),
    (8000, 8099, "Health Care"), (8731, 8731, "Health Care"),
    (3570, 3579, "Technology"), (3660, 3699, "Technology"),
    (7370, 7379, "Technology"), (1200, 1399, "Energy"),
    (2900, 2999, "Energy"), (4900, 4999, "Utilities"),
    (4800, 4899, "Telecommunications"), (1000, 1499, "Basic Materials"),
    (2600, 2899, "Basic Materials"), (3300, 3399, "Basic Materials"),
    (2000, 2199, "Consumer Staples"), (5400, 5499, "Consumer Staples"),
    (5912, 5912, "Consumer Staples"), (3711, 3716, "Consumer Discretionary"),
    (5200, 5999, "Consumer Discretionary"),
    (7000, 7299, "Consumer Discretionary"),
    (2200, 2599, "Consumer Discretionary"),
    (7800, 8299, "Consumer Discretionary"),
    (1500, 1799, "Industrials"), (3000, 4799, "Industrials"),
    (7300, 7399, "Industrials"), (8700, 8799, "Industrials")]

def fill_sectors(companies, ciks):
    """Sector from the company's SEC industry code, only where it is empty."""
    for c in companies:
        cik = ciks.get(c.get("ticker"))
        if c.get("sector") or not cik:
            continue
        try:
            sic = int(json.loads(get(
                f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))["sic"])
            c["sector"] = next((name for a, b, name in SIC_SECTORS
                                if a <= sic <= b), "")
        except Exception as e:
            print("sector error", c.get("ticker"), e)
        time.sleep(0.15)

def select_paper(companies, n=15, sector_cap=3):
    """Top-n by score with a sector cap: diversification by construction."""
    ranked = sorted([c for c in companies
                     if c.get("score") is not None and c.get("price")
                     and (c.get("netIncome") or 0) > 0
                     and (c.get("margin") or 0) <= 0.8
                     and not oneoff_suspected(c)
                     and not any("ловушка стоимости" in f
                                 for f in (c.get("flags") or []))
                     and ordinary_stock_reason(c, check_liquidity=True)
                     is None],
                    key=lambda c: -c["score"])
    picked, per_sector = [], {}
    for c in ranked:
        sec = c.get("sector") or "?"
        if per_sector.get(sec, 0) >= sector_cap:
            continue
        picked.append(c)
        per_sector[sec] = per_sector.get(sec, 0) + 1
        if len(picked) >= n:
            break
    if len(picked) < n:
        for c in ranked:
            if c not in picked:
                picked.append(c)
            if len(picked) >= n:
                break
    return [[c["ticker"], c.get("name", c["ticker"]), c["price"]]
            for c in picked]

# --- «Проверка №3 с заменами» (правила зафиксированы 30.12.2026,
# до первой сделки; v2 не трогается) ---
# Покупка: верхние по баллу среди дешёвых (запас прочности >25%)
# с риском зелёный/жёлтый и без красных флагов, макс. 3 одного
# сектора, 15 позиций поровну, старт 10 000 бумажных евро.
# Буквальные «верхние 20 всей таблицы» портфель не дают: на скане
# 29.12.2026 условиям запаса и риска из них отвечали только 2
# компании, поэтому рейтинг кандидатов — среди дешёвых.
# Продажа только на ежемесячной проверке (первый скан месяца):
# балл <55, или риск красный 2 проверки подряд, или запас исчез
# (margin <= 0). Макс. 3 замены в месяц, мин. держание 3 месяца,
# кроме аварии (красный флаг или ошибка данных). Издержки 0,2%
# оборота. Критерий: 12 месяцев, лучше S&P 500 после издержек,
# просадка не глубже -20%, оборот не больше 120% за год.
CHECK3_RULES = {
    "fixed": "2026-12-30", "startTotal": 10000.0, "positions": 15,
    "sectorCap": 3, "marginMin": 0.25, "sellScoreBelow": 55,
    "maxReplacementsPerMonth": 3, "minHoldMonths": 3,
    "costRate": 0.002, "criterionMonths": 12,
    "maxDrawdown": -0.20, "maxTurnoverYear": 1.20,
}
_RED_FLAG = re.compile(
    r"ловушка стоимости|нереально большой|долг есть, а операционной прибыли нет|"
    r"ошибка в данных|компания убыточна")

def check3_risk(c):
    """Same formula as the «Риск» column in index.html."""
    flags = c.get("flags") or []
    debt, dd, vol = (c.get("netDebtEbitda"), c.get("drawdown1y"),
                     c.get("volatility"))
    if (any(_RED_FLAG.search(f) for f in flags)
            or (debt is not None and debt > 4)
            or (dd is not None and dd <= -0.4)):
        return "red"
    if (flags or (debt is not None and debt > 3)
            or (dd is not None and dd <= -0.25)
            or (vol is not None and vol >= 0.35)):
        return "yellow"
    if debt is None and dd is None and vol is None:
        return "nodata"
    return "green"

def check3_candidates(companies, held, sector_counts):
    ranked = sorted(
        [c for c in companies
         if c.get("score") is not None and c["score"] >= 60 and c.get("price")
         and CHECK3_RULES["marginMin"] < (c.get("margin") or 0) <= 0.8
         and (c.get("netIncome") or 0) > 0 and not c.get("peMismatch")
         and not oneoff_suspected(c)
         and check3_risk(c) in ("green", "yellow")
         and c["ticker"] not in held
         and ordinary_stock_reason(c, check_liquidity=True) is None],
        key=lambda c: -c["score"])
    picked, counts = [], dict(sector_counts)
    for c in ranked:
        sec = c.get("sector") or "?"
        if counts.get(sec, 0) >= CHECK3_RULES["sectorCap"]:
            continue
        picked.append(c)
        counts[sec] = counts.get(sec, 0) + 1
    return picked

def _months_between(a, b):
    return (b.year - a.year) * 12 + (b.month - a.month) + (
        1 if b.day >= a.day else 0) - 1 if (b.year, b.month) != (
        a.year, a.month) else 0

def _check3_why_buy(c, prefix):
    risk = {"green": "🟢 низкий", "yellow": "🟡 средний"}.get(
        check3_risk(c), check3_risk(c))
    margin = c.get("margin")
    margin_txt = f"{margin*100:.0f}%" if margin is not None else "—"
    return (f"{prefix}: балл {c.get('score')}, запас прочности "
            f"{margin_txt} (нужно больше 25%), риск {risk}, "
            f"красных флагов нет")

def _check3_why_sell(c, p, kind):
    score, margin = c.get("score"), c.get("margin")
    margin_txt = f"{margin*100:.0f}%" if margin is not None else "—"
    risk = {"green": "🟢 низкий", "yellow": "🟡 средний",
            "red": "🔴 высокий", "nodata": "⚪ нет данных"}.get(
        check3_risk(c), check3_risk(c))
    base = f"балл сейчас {score}, запас {margin_txt}, риск {risk}"
    if kind == "emergency":
        flags = "; ".join(c.get("flags") or []) or "ошибка в данных"
        return f"продали срочно, не дожидаясь 3 месяцев: {flags}; {base}"
    if kind == "score":
        return (f"продали на ежемесячной проверке: балл {score} ниже "
                f"порога 55 (при покупке был {p.get('scoreAtBuy')}); "
                f"запас {margin_txt}, риск {risk}")
    if kind == "red":
        return (f"продали на ежемесячной проверке: риск 🔴 красный "
                f"2 проверки подряд; {base}")
    return (f"продали на ежемесячной проверке: запас прочности исчез, "
            f"сейчас {margin_txt} (при покупке был "
            f"{(p.get('marginAtBuy') or 0)*100:.0f}%); балл {score}, "
            f"риск {risk}")

def check3_update(companies, prev):
    today = date.today()
    by_ticker = {c["ticker"]: c for c in companies}
    if not prev or not prev.get("positions"):
        picked = check3_candidates(companies, set(), {})[
            :CHECK3_RULES["positions"]]
        if len(picked) < CHECK3_RULES["positions"]:
            return {"rules": CHECK3_RULES, "start": None,
                    "updated": today.isoformat(), "positions": [],
                    "waiting": (f"кандидатов по правилам только "
                                f"{len(picked)}, нужно 15; первый "
                                f"состав не создан")}
        per = CHECK3_RULES["startTotal"] / len(picked)
        cost = per * CHECK3_RULES["costRate"]
        positions = [{
            "ticker": c["ticker"], "name": c.get("name", c["ticker"]),
            "sector": c.get("sector") or "", "buyDate": today.isoformat(),
            "buyPrice": c["price"], "shares": (per - cost) / c["price"],
            "scoreAtBuy": c["score"], "marginAtBuy": c.get("margin"),
            "riskAtBuy": check3_risk(c), "redStreak": 0,
        } for c in picked]
        spy = prices(["SPY"]).get("SPY", {}).get("price")
        total = sum(p["shares"] * p["buyPrice"] for p in positions)
        return {
            "rules": CHECK3_RULES, "start": today.isoformat(),
            "updated": today.isoformat(),
            "startTotal": CHECK3_RULES["startTotal"], "cash": 0.0,
            "total": round(total, 2),
            "returnPct": round((total / 10000 - 1) * 100, 2),
            "spyStart": spy, "spyNow": spy, "spyReturnPct": 0.0,
            "drawdown": round(total / 10000 - 1, 4),
            "turnover": round(len(picked) * per / 10000, 4),
            "turnoverReplacements": 0.0,
            "costsPaid": round(cost * len(picked), 2),
            "positions": positions, "trades": [{
                "date": today.isoformat(), "action": "buy",
                "ticker": p["ticker"], "price": p["buyPrice"],
                "amount": round(per,2), "cost": round(cost,2),
                "reason": _check3_why_buy(
                    c, "купили в первый состав по правилам от "
                       "30.12.2026")}
                for p, c in zip(positions, picked)],
            "lastMonthlyCheck": today.strftime("%Y-%m"),
            "history": [{"date": today.isoformat(),
                         "total": round(total, 2), "spy": 10000.0}],
        }
    state = dict(prev)
    positions = [dict(p) for p in state["positions"]]
    cash = state.get("cash") or 0.0
    trades = list(state.get("trades") or [])
    turnover = state.get("turnover") or 0.0
    turnover_rep = state.get("turnoverReplacements")
    if turnover_rep is None:
        turnover_rep = max(0.0, turnover - 1.0)
    costs = state.get("costsPaid") or 0.0
    # Monthly replacement check: first scan of a new month.
    if state.get("lastMonthlyCheck") != today.strftime("%Y-%m"):
        state["lastMonthlyCheck"] = today.strftime("%Y-%m")
        sells = []
        for p in positions:
            c = by_ticker.get(p["ticker"])
            if not c:
                continue
            risk = check3_risk(c)
            p["redStreak"] = (p.get("redStreak") or 0) + 1 \
                if risk == "red" else 0
            p["scoreNow"], p["marginNow"], p["riskNow"] = (
                c.get("score"), c.get("margin"), risk)
            emergency = bool(c.get("dataIssue")) or any(
                _RED_FLAG.search(f) for f in (c.get("flags") or []))
            held_months = _months_between(
                date.fromisoformat(p["buyDate"]), today)
            reason = None
            if emergency:
                reason = _check3_why_sell(c, p, "emergency")
            elif held_months >= CHECK3_RULES["minHoldMonths"]:
                if c.get("score") is not None and \
                        c["score"] < CHECK3_RULES["sellScoreBelow"]:
                    reason = _check3_why_sell(c, p, "score")
                elif p["redStreak"] >= 2:
                    reason = _check3_why_sell(c, p, "red")
                elif c.get("margin") is not None and c["margin"] <= 0:
                    reason = _check3_why_sell(c, p, "margin")
            factor = split_factor(p["ticker"], p["buyDate"]) if reason else 1
            if reason and c.get("price") and factor:
                p["split"] = factor
                sells.append((p, c, reason))
        sells.sort(key=lambda x: 0 if "срочно" in x[2] else 1)
        sells = sells[:CHECK3_RULES["maxReplacementsPerMonth"]]
        for p, c, reason in sells:
            proceeds = p["shares"] * p.get("split", 1) * c["price"]
            fee = proceeds * CHECK3_RULES["costRate"]
            cash += proceeds - fee
            costs += fee
            turnover += proceeds / CHECK3_RULES["startTotal"]
            turnover_rep += proceeds / CHECK3_RULES["startTotal"]
            trades.append({"date": today.isoformat(), "action": "sell",
                           "ticker": p["ticker"], "price": c["price"],
                           "amount": round(proceeds,2),
                           "cost": round(fee,2), "reason": reason})
            positions.remove(p)
        if sells:
            held = {p["ticker"] for p in positions}
            counts = {}
            for p in positions:
                counts[p["sector"] or "?"] = \
                    counts.get(p["sector"] or "?", 0) + 1
            buys = check3_candidates(companies, held, counts)[:len(sells)]
            if buys:
                per = cash / len(buys)
                for c in buys:
                    fee = per * CHECK3_RULES["costRate"]
                    positions.append({
                        "ticker": c["ticker"],
                        "name": c.get("name", c["ticker"]),
                        "sector": c.get("sector") or "",
                        "buyDate": today.isoformat(),
                        "buyPrice": c["price"],
                        "shares": (per - fee) / c["price"],
                        "scoreAtBuy": c["score"],
                        "marginAtBuy": c.get("margin"),
                        "riskAtBuy": check3_risk(c), "redStreak": 0})
                    cash -= per
                    costs += fee
                    turnover += per / CHECK3_RULES["startTotal"]
                    turnover_rep += per / CHECK3_RULES["startTotal"]
                    trades.append({
                        "date": today.isoformat(), "action": "buy",
                        "ticker": c["ticker"], "price": c["price"],
                        "amount": round(per,2), "cost": round(fee,2),
                        "reason": _check3_why_buy(
                            c, "купили на замену по ежемесячной "
                               "проверке")})
    # Daily revaluation at fresh prices.
    px = prices([p["ticker"] for p in positions] + ["SPY"])
    total, missing = cash, []
    for p in positions:
        now = px.get(p["ticker"], {}).get("price")
        c = by_ticker.get(p["ticker"]) or {}
        p["now"] = now
        p["scoreNow"] = c.get("score", p.get("scoreNow"))
        p["marginNow"] = c.get("margin", p.get("marginNow"))
        p["riskNow"] = check3_risk(c) if c else p.get("riskNow")
        factor = split_factor(p["ticker"], p["buyDate"]) if now else None
        if now and factor:
            p["split"] = factor
            p["value"] = round(p["shares"] * factor * now, 2)
            p["returnPct"] = round((now * factor / p["buyPrice"] - 1) * 100, 2)
            total += p["value"]
        else:
            missing.append(p["ticker"])
    spy_now = px.get("SPY", {}).get("price")
    spy_start = state.get("spyStart") or spy_now
    history = [h for h in (state.get("history") or [])
               if h.get("date") != today.isoformat()]
    spy_value = (round(10000 * spy_now / spy_start, 2)
                 if spy_now and spy_start else None)
    if not missing:
        history.append({"date": today.isoformat(),
                        "total": round(total, 2), "spy": spy_value})
    peak = max([10000.0] + [h["total"] for h in history
                            if h.get("total")])
    state.update({
        "rules": CHECK3_RULES, "updated": today.isoformat(),
        "cash": round(cash, 2), "positions": positions,
        "trades": trades[-200:], "turnover": round(turnover, 4),
        "turnoverReplacements": round(turnover_rep, 4),
        "costsPaid": round(costs, 2), "missing": missing,
        "total": round(total, 2) if not missing else None,
        "returnPct": (round((total / 10000 - 1) * 100, 2)
                      if not missing else None),
        "spyStart": spy_start, "spyNow": spy_now,
        "spyReturnPct": (round((spy_now / spy_start - 1) * 100, 2)
                         if spy_now and spy_start else None),
        "drawdown": (round(total / peak - 1, 4)
                     if not missing and peak else None),
        "history": history[-400:],
    })
    return state


def validate(data, prev):
    """Automatic data checks; returns list of fatal problems."""
    problems = []
    value = data.get("value") or []
    growth = data.get("growth") or []
    if not LIMIT and len(value) < 450:
        problems.append(f"компаний в скане {len(value)}, нужно не меньше 450")
    priced = sum(1 for c in value if c.get("price"))
    if value and priced < len(value) * 0.95:
        problems.append(f"цены только у {priced} из {len(value)} компаний")
    for c in value:
        for key in ("score", "valueScore", "qualityScore", "momentumScore"):
            v = c.get(key)
            if v is not None and not (0 <= v <= 100):
                problems.append(f"{c.get('ticker')}: {key}={v} вне 0..100")
                break
        if c.get("score") is not None and not c.get("price"):
            problems.append(f"{c.get('ticker')}: балл без цены")
        if len(problems) > 5:
            break
    scored = sum(1 for c in value if c.get("score") is not None)
    if value and scored < len(value) * 0.5:
        problems.append(f"балл только у {scored} из {len(value)} компаний")
    for c in growth:
        reason = ordinary_stock_reason(c)
        if reason:
            problems.append(f"в «Потенциале» не обычная акция "
                            f"{c.get('ticker')}: {reason}")
            break
    if growth:
        gpriced = sum(1 for c in growth if c.get("price"))
        if gpriced < len(growth) * 0.9:
            problems.append(f"в «Потенциале» цены у {gpriced} из "
                            f"{len(growth)}")
    for c in value + growth:
        mc, pe = c.get("marketCap"), c.get("pe")
        if c.get("score") is not None and (
                not mc or mc < MIN_MARKET_CAP or (pe and pe < MIN_PE)):
            problems.append(f"{c.get('ticker')}: балл при неверных данных "
                            f"(капитализация {mc}, P/E {pe})")
            if len(problems) > 5:
                break
    empty = sum(1 for c in value if not c.get("fiscalYearEnd"))
    if value and empty > 0.1 * len(value):
        problems.append(f"нет отчётов SEC у {empty} из {len(value)} компаний")
    paper = data.get("paperCurrent") or {}
    if paper.get("missing"):
        problems.append("в «Проверке» нет цен: "
                        + ", ".join(paper["missing"]))
    if data.get("scanDate") != date.today().isoformat():
        problems.append("дата скана не сегодняшняя")
    return problems

PORTFOLIO_SYMBOLS = ["VWCE.DE","PPFB.DE","XDWT.DE","SXR8.DE","SXRV.DE","ZPRR.DE","SXRU.DE","AGGH.AS","VHYL.L","QQQ","MTUM","SCHD","USMV","GLD","TLT","BRK-B","MSFT","AAPL","GOOGL","COST","WM","HD","V","MA","PG","MCD","LLY"]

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

BASE_ETF_WEIGHTS = {"QQQ": .40, "MTUM": .15, "SCHD": .15,
                    "USMV": .10, "GLD": .10, "TLT": .10}
COMPANY_TICKERS = ["BRK-B", "MSFT", "AAPL", "GOOGL", "COST", "WM",
                   "HD", "V", "MA", "PG", "MCD", "LLY"]

def _daily_closes(sym, start):
    start_ts = int(datetime.fromisoformat(start).replace(
        tzinfo=timezone.utc).timestamp()) - 7 * 86400
    end_ts = int(datetime.now(timezone.utc).timestamp()) + 86400
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
           f"?period1={start_ts}&period2={end_ts}&interval=1d"
           "&events=div%2Csplit")
    data = json.loads(get(url, ua="Mozilla/5.0"))
    result = data["chart"]["result"][0]
    adj = (result["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    closes = adj or result["indicators"]["quote"][0].get("close") or []
    out = {}
    for ts, val in zip(result["timestamp"], closes):
        if val:
            out[datetime.fromtimestamp(ts, timezone.utc).date().isoformat()] = float(val)
    return out

def portfolios_chart(prev_chart, prev_date):
    """Extend the «Портфели» chart to today with fresh component prices.

    Historical monthly points stay as originally calculated; the new
    point scales the last values by each portfolio's weighted price
    change since the previous portfolios date. Light: 19 symbols.
    """
    chart = {k: list(v) for k, v in (prev_chart or {}).items()}
    if not chart.get("dates"):
        raise ValueError("no previous portfolios chart")
    base_date = prev_date or chart["dates"][-1]
    today = date.today().isoformat()
    if chart["dates"][-1] >= today:
        return chart, base_date
    symbols = list(BASE_ETF_WEIGHTS) + COMPANY_TICKERS + ["SPY"]
    series = {}
    for sym in symbols:
        series[sym] = _daily_closes(sym, base_date)
        time.sleep(0.2)
    def factor(weights):
        total = 0.0
        for sym, w in weights.items():
            pts = series[sym]
            base = [v for d, v in sorted(pts.items()) if d <= base_date]
            last = [v for d, v in sorted(pts.items())]
            if not base or not last:
                raise ValueError(f"{sym}: no prices around {base_date}")
            total += w * last[-1] / base[-1]
        return total
    etf_f = factor(BASE_ETF_WEIGHTS)
    comp_f = factor({t: 1 / len(COMPANY_TICKERS) for t in COMPANY_TICKERS})
    spy_f = factor({"SPY": 1.0})
    chart["dates"].append(today)
    chart["etf"].append(round(chart["etf"][-1] * etf_f))
    chart["comp"].append(round(chart["comp"][-1] * comp_f))
    chart["spy"].append(round(chart["spy"][-1] * spy_f))
    print("portfolios chart extended to", today, etf_f, comp_f, spy_f)
    return chart, today


def portfolios_daily(days=400):
    """Daily normalized series for short chart periods (day to year)."""
    symbols = list(BASE_ETF_WEIGHTS) + COMPANY_TICKERS + ["SPY"]
    start = (date.today() - __import__("datetime").timedelta(days=days + 30)).isoformat()
    series = {}
    for sym in symbols:
        series[sym] = _daily_closes(sym, start)
        time.sleep(0.2)
    # Union of dates with forward fill: Yahoo sometimes lags one symbol by
    # a day, and a strict intersection would cut the whole chart short.
    all_dates = sorted(set().union(*[set(v) for v in series.values()]))
    filled = {}
    for sym, pts in series.items():
        last, row = None, {}
        for d in all_dates:
            if pts.get(d):
                last = pts[d]
            if last:
                row[d] = last
        filled[sym] = row
    dates = [d for d in all_dates
             if all(d in filled[sym] for sym in symbols)][-days:]
    if len(dates) < 30:
        raise ValueError("too few daily portfolio points")
    def build(weights):
        return [round(10000 * sum(w * filled[sym][d] / filled[sym][dates[0]]
                                   for sym, w in weights.items()))
                for d in dates]
    out = {"dates": dates,
           "etf": build(BASE_ETF_WEIGHTS),
           "comp": build({t: 1 / len(COMPANY_TICKERS)
                          for t in COMPANY_TICKERS}),
           "spy": build({"SPY": 1.0})}
    print("portfolios daily", dates[0], dates[-1], len(dates))
    return out


def business_descriptions(companies, prev, ciks, batch=120):
    """Short business facts from SEC submissions, cached in data.json.

    SEC submissions has no prose business description for most filers
    (the description field is usually empty); it does carry the official
    industry (sicDescription) and the latest 10-K filing. We store only
    those facts, never invented text. Cache: previous scan values are
    carried over; at most `batch` missing/stale (>180 days) companies
    are fetched per scan, sequentially with a pause, far under the SEC
    fair-access ceiling of 10 requests/second. Any error keeps cache.
    Returns (with_industry, fetched_this_scan).
    """
    keys = ("bizIndustry", "bizDescription", "bizSource", "bizDate",
            "biz10kDate", "biz10kUrl")
    cache = {}
    for c in (prev.get("value") or []) + (prev.get("growth") or []):
        if c.get("ticker") and c.get("bizDate"):
            cache[c["ticker"]] = {k: c.get(k) for k in keys}
    today = date.today()
    todo = []
    for c in companies:
        old = cache.get(c.get("ticker"))
        if old:
            c.update(old)
        stale = True
        if old and old.get("bizDate"):
            try:
                stale = (today - date.fromisoformat(old["bizDate"])).days > 180
            except Exception:
                stale = True
        if stale and ciks.get(c.get("ticker")):
            todo.append(c)
    todo.sort(key=lambda c: -(c.get("score") or 0))
    fetched = 0
    for c in todo[:batch]:
        cik = ciks[c["ticker"]]
        try:
            sub = json.loads(get(
                f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
            desc = re.sub(r"\s+", " ", str(sub.get("description") or "")).strip()
            c["bizIndustry"] = (sub.get("sicDescription") or "").strip() or None
            c["bizDescription"] = desc[:600] or None
            c["bizSource"] = "SEC submissions"
            c["bizDate"] = today.isoformat()
            c["biz10kDate"] = None
            c["biz10kUrl"] = None
            recent = (sub.get("filings") or {}).get("recent") or {}
            for i, form in enumerate(recent.get("form") or []):
                if form not in ("10-K", "10-K/A"):
                    continue
                acc = str(recent["accessionNumber"][i]).replace("-", "")
                doc = str(recent["primaryDocument"][i]).split("/")[-1]
                if re.fullmatch(r"\d+", acc) and re.fullmatch(
                        r"[A-Za-z0-9._-]+", doc):
                    c["biz10kDate"] = recent["filingDate"][i]
                    c["biz10kUrl"] = (
                        "https://www.sec.gov/Archives/edgar/data/"
                        f"{cik}/{acc}/{doc}")
                break
            fetched += 1
        except Exception as e:
            print("business description error", c.get("ticker"), e)
        time.sleep(0.15)
    return sum(1 for c in companies if c.get("bizIndustry")), fetched



_ONE_OFF_PHRASES = [
    ("gain on sale", "прибыль от продажи актива"),
    ("gain on disposal", "прибыль от выбытия актива"),
    ("one-time gain", "разовая прибыль"),
    ("one-off gain", "разовая прибыль"),
    ("non-recurring gain", "неповторяющаяся прибыль"),
    ("nonrecurring gain", "неповторяющаяся прибыль"),
    ("income tax benefit", "налоговая льгота"),
    ("valuation allowance release", "освобождение налогового резерва"),
    ("discontinued operations", "прекращённая деятельность"),
    ("insurance recovery", "страховое возмещение"),
    ("litigation settlement", "судебное урегулирование"),
    ("bargain purchase gain", "прибыль от выгодной покупки"),
]

def one_off_text_check(companies, prev, batch=20):
    """Read the 10-K text only for companies flagged by numbers.

    Keyword evidence, not AI judgement: find phrases that usually mark
    one-off income and store a short quote. Cache by 10-K URL so the
    same report is never downloaded twice. At most `batch` reports
    per scan, SEC fair access respected with pauses."""
    cache = {}
    for c in (prev.get("value") or []) + (prev.get("growth") or []):
        if c.get("ticker") and c.get("oneOffCheckedUrl"):
            cache[c["ticker"]] = (c.get("oneOffCheckedUrl"),
                                  c.get("oneOffEvidence"))
    todo = []
    for c in companies:
        suspicious = (c.get("oneOffNote")
                      or (c.get("fcfYield") is not None and c["fcfYield"] > 0.25)
                      or (c.get("pe") is not None and 0 < c["pe"] < 4))
        if not suspicious or not c.get("biz10kUrl"):
            continue
        old = cache.get(c.get("ticker"))
        if old and old[0] == c["biz10kUrl"]:
            c["oneOffCheckedUrl"], c["oneOffEvidence"] = old
        else:
            todo.append(c)
    fetched = 0
    for c in todo[:batch]:
        try:
            html = get(c["biz10kUrl"], timeout=60)
            text = re.sub(r"<[^>]+>", " ", html)
            text = re.sub(r"\s+", " ", text)
            low = text.lower()
            found = []
            for phrase, label in _ONE_OFF_PHRASES:
                start = 0
                while True:
                    i = low.find(phrase, start)
                    if i < 0:
                        break
                    quote = text[max(0, i - 110):i + 160].strip()
                    qlow = quote.lower()
                    before = low[max(0, i - 80):i]
                    negated = bool(re.search(
                        r"\b(no|not|never|none|without|did not|does not|"
                        r"has not|have not|were no|was no|no such)\b[^.]{0,60}$",
                        before))
                    toc = "...." in quote or "table of contents" in qlow
                    if not negated and not toc:
                        found.append(f"{label}: «…{quote}…»")
                        break
                    start = i + len(phrase)
                if len(found) >= 3:
                    break
            c["oneOffEvidence"] = found or None
            c["oneOffCheckedUrl"] = c["biz10kUrl"]
            fetched += 1
        except Exception as e:
            print("one-off text error", c.get("ticker"), e)
        time.sleep(0.2)
    return fetched

def earnings_calendar(companies, prev):
    """Next earnings report date per company from Alpha Vantage.

    One request per scan (EARNINGS_CALENDAR, 3 months, whole market).
    The key comes only from the environment (GitHub Actions secret
    ALPHA_VANTAGE_API_KEY); it is never written into public code or
    data.json. No key or any error -> keep previous dates, never break
    the scan. Returns (checked_date_iso_or_None, filled_count).
    """
    prev_dates = {}
    for c in (prev.get("value") or []) + (prev.get("growth") or []):
        if c.get("ticker") and c.get("earningsDate"):
            prev_dates[c["ticker"]] = c["earningsDate"]
    prev_meta = prev.get("earningsCalendar") or {}
    key = os.environ.get("ALPHA_VANTAGE_API_KEY", "").strip()
    dates, checked = {}, None
    if key:
        try:
            url = ("https://www.alphavantage.co/query?"
                   "function=EARNINGS_CALENDAR&horizon=3month&apikey=" + key)
            text = get(url, timeout=60)
            rows = list(csv.DictReader(io.StringIO(text)))
            for r in rows:
                sym = (r.get("symbol") or "").strip().upper()
                rep = (r.get("reportDate") or "").strip()
                if not sym or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", rep):
                    continue
                # Alpha Vantage uses BRK.B style; our tickers use BRK-B.
                for variant in (sym, sym.replace(".", "-")):
                    old = dates.get(variant)
                    if old is None or rep < old:
                        dates[variant] = rep
            if dates:
                checked = date.today().isoformat()
            else:
                print("earnings calendar: empty/invalid response, kept previous")
        except Exception as e:
            print("earnings calendar error (kept previous):", type(e).__name__)
    else:
        print("earnings calendar: ALPHA_VANTAGE_API_KEY not set, kept previous")
    filled = 0
    today = date.today().isoformat()
    for c in companies:
        d = dates.get(c.get("ticker")) or prev_dates.get(c.get("ticker"))
        # A past report date is stale news, not a warning: drop it.
        c["earningsDate"] = d if d and d >= today else None
        if c["earningsDate"]:
            filled += 1
    return (checked or prev_meta.get("checked")), filled


def stage_outputs():
    """На GitHub скан сам ставит ВСЕ свои файлы в коммит.

    Скан пишет не только data/data.json, но и data/portfolio_history.json.
    Workflow добавлял только data.json, второй файл оставался грязным,
    и git pull --rebase падал с exit 128 (скан 30.12.2026 не опубликовался).
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    here = os.path.dirname(os.path.abspath(__file__))
    files = [f for f in ("data/data.json", "data/portfolio_history.json")
             if os.path.exists(os.path.join(here, f))]
    subprocess.run(["git", "-C", here, "add", "--", *files], check=True)
    print("staged for commit:", ", ".join(files))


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
    out = [blank_company(comp, px.get(comp["ticker"], {}))
           for comp in companies]
    fill_in_chunks([(c, ciks.get(c["ticker"])) for c in out])
    sector_medians(out)
    out = [score_company(c) for c in out]
    # Insiders: weekly (Mondays) for top-50, carried over other days.
    try:
        prev_insider = {c["ticker"]: c for c in prev.get("value", [])
                        if c.get("insiderDate")}
        if date.today().weekday() == 0 or not any(
                "insiderBuyers6m" in c for c in prev_insider.values()):
            insider_activity(out, ciks)
        else:
            for c in out:
                old = prev_insider.get(c["ticker"])
                if old:
                    c["insiderNet6m"] = old.get("insiderNet6m")
                    c["insiderBuys6m"] = old.get("insiderBuys6m")
                    c["insiderDate"] = old.get("insiderDate")
                    c["insiderBuyers6m"] = old.get("insiderBuyers6m")
    except Exception as e:
        print("insider step error (kept None):", e)
    out.sort(key=lambda c: c["score"] if c["score"] is not None else -1,
             reverse=True)
    pes = [c["pe"] for c in out if c.get("pe") and not pe_mismatch_of(c)]
    chart = prev.get("chart") or {}
    chart_dates = chart.get("dates") or []
    # «Потенциал» and «Проверка» are refreshed by this same scan.
    growth, growth_refreshed = [], 0
    growth_archive = prev.get("growthArchive", [])
    growth_new = 0
    try:
        fill_sectors(prev.get("growth", []), ciks)
        growth, growth_refreshed = growth_scan(prev.get("growth", []), ciks)
        if os.environ.get("WIDE_SCAN")=="1" or date.today().weekday()==0:
            growth, found, dropped = growth_discovery(
                growth, ciks, {c["ticker"] for c in companies})
            growth_new = found
            if dropped:
                growth_archive = (growth_archive + dropped)[-200:]
            print("wide scan merged, new candidates:", found,
                  "archived:", len(dropped))
    except Exception as e:
        print("growth scan error (kept previous):", e)
        growth = prev.get("growth", [])
    # Extras shown in both tables; they do not change any score.
    try:
        fill_sectors(growth, ciks)
        add_risk(out + growth)
        old_g = {c["ticker"]: c for c in prev.get("growth", [])
                 if c.get("insiderDate")}
        if date.today().weekday() == 0 or not old_g:
            insider_activity(growth, ciks)
        else:
            for c in growth:
                for k in ("insiderNet6m", "insiderBuys6m",
                          "insiderBuyers6m", "insiderDate"):
                    if c["ticker"] in old_g:
                        c[k] = old_g[c["ticker"]].get(k)
    except Exception as e:
        print("extras error:", e)
    earnings_checked, earnings_filled = None, 0
    try:
        earnings_checked, earnings_filled = earnings_calendar(out + growth, prev)
        print("earnings dates:", earnings_filled, "checked:", earnings_checked)
    except Exception as e:
        print("earnings step error (kept None):", e)
    biz_filled, biz_fetched = 0, 0
    try:
        biz_filled, biz_fetched = business_descriptions(out + growth, prev, ciks)
        print("business industry:", biz_filled, "fetched:", biz_fetched)
        print("one-off text checked:", one_off_text_check(out + growth, prev))
    except Exception as e:
        print("business description step error (kept cache):", e)
    paper_current = prev.get("paperCurrent")
    try:
        paper_current = paper_update(
            prev.get("paper", []),
            prev_history=(paper_current or {}).get("history"))
    except Exception as e:
        print("paper update error (kept previous):", e)
    paper_growth = prev.get("paperGrowth") or [["TASK","TaskUs Inc.",9.94],["SEI","Solaris Energy Infrastructure Inc.",72.065],["RIGL","Rigel Pharmaceuticals Inc.",37.635],["CLMB","Climb Global Solutions Inc.",45.892],["PTCT","PTC Therapeutics Inc.",61.57],["QNST","QuinStreet Inc.",21.33],["EVER","EverQuote Inc.",28.645],["EE","Excelerate Energy Inc.",42.88],["CRMD","CorMedix Inc.",5.929],["PSIX","Power Solutions International Inc.",35.87],["DUOL","Duolingo Inc.",179.32],["ACTG","Acacia Research Corporation (Acacia Tech)",4.1],["IRWD","Ironwood Pharmaceuticals Inc.",6.505],["GRDN","Guardian Pharmacy Services Inc.",52.82],["NUTX","Nutex Health Inc.",165.0]]
    paper_growth_current = prev.get("paperGrowthCurrent")
    try:
        paper_growth_current = paper_update(
            paper_growth, start="2026-12-23",
            spy_start=(paper_growth_current.get("spyStart")
                       if paper_growth_current else None),
            prev_history=(paper_growth_current or {}).get("history"))
    except Exception as e:
        print("paper growth update error (kept previous):", e)
    # Paper checks v2: new score (history/ROIC/dilution/traps) gets a
    # NEW frozen portfolio from the first scan with the new score.
    # The old checks are never rewritten backwards.
    paper_v2 = prev.get("paperV2")
    paper_v2_current = prev.get("paperV2Current")
    paper_growth_v2 = prev.get("paperGrowthV2")
    paper_growth_v2_current = prev.get("paperGrowthV2Current")
    if prev.get("paperV2Rev") != PAPER_V2_REV:
        # Old v2 portfolios were picked from wrong data: start again.
        paper_v2 = paper_v2_current = None
        paper_growth_v2 = paper_growth_v2_current = None
    try:
        if not paper_v2:
            paper_v2 = select_paper(out)
            print("paper v2 created:", [p[0] for p in paper_v2])
        paper_v2_current = paper_update(
            paper_v2,
            start=(paper_v2_current or {}).get("start")
                  or date.today().isoformat(),
            spy_start=(paper_v2_current or {}).get("spyStart"),
            prev_history=(paper_v2_current or {}).get("history"))
    except Exception as e:
        print("paper v2 error (kept previous):", e)
    try:
        if not paper_growth_v2 and growth:
            paper_growth_v2 = select_paper(growth)
            print("paper growth v2 created:",
                  [p[0] for p in paper_growth_v2])
        if paper_growth_v2:
            paper_growth_v2_current = paper_update(
                paper_growth_v2,
                start=(paper_growth_v2_current or {}).get("start")
                      or date.today().isoformat(),
                spy_start=(paper_growth_v2_current or {}).get("spyStart"),
                prev_history=(paper_growth_v2_current or {}).get("history"))
    except Exception as e:
        print("paper growth v2 error (kept previous):", e)
    check3 = prev.get("check3")
    try:
        check3 = check3_update(out, check3)
        print("check3:", check3.get("start"), check3.get("total"),
              len(check3.get("positions") or []))
    except Exception as e:
        print("check3 error (kept previous):", e)
    data = {
        "scanDate": date.today().isoformat(),
        "scanWarning": None,
        "scanAttemptDate": date.today().isoformat(),
        "pricedCount": priced,
        "totals": {"count": len(out),
                   "cheap": sum(1 for c in out
                                if c.get("verdict") == "дешёвая по модели"),
                   "medianPe": round(statistics.median(pes), 1) if pes else None},
        "value": out,
        "growth": growth,
        "growthScanned": growth_refreshed or prev.get("growthScanned"),
        "growthUniverse": len(growth) or len(prev.get("growth", [])),
        "growthArchive": growth_archive,
        "growthNewLastScan": growth_new,
        "growthDate": (date.today().isoformat() if growth_refreshed
                       else prev.get("growthDate") or "2026-12-15"),
        "chart": prev.get("chart"),
        "portfoliosDate": prev.get("portfoliosDate")
                          or (chart_dates[-1] if chart_dates else "2026-12-15"),
        "paper": prev.get("paper", []),
        "paperCurrent": paper_current,
        "paperGrowth": paper_growth,
        "paperGrowthCurrent": paper_growth_current,
        "paperV2Rev": PAPER_V2_REV,
        "paperV2": paper_v2,
        "paperV2Current": paper_v2_current,
        "paperGrowthV2": paper_growth_v2,
        "paperGrowthV2Current": paper_growth_v2_current,
        "check3": check3,
        "earningsCalendar": {"source": "Alpha Vantage",
                             "checked": earnings_checked,
                             "filled": earnings_filled},
        "businessDescriptions": {"source": "SEC submissions",
                                 "filled": biz_filled,
                                 "fetchedLastScan": biz_fetched},
        "paperDate": (paper_current.get("updated")
                      if paper_current else "2026-12-15"),
        "portfolioHistory": prev.get("portfolioHistory"),
    }
    try:
        data["chart"], data["portfoliosDate"] = portfolios_chart(
            prev.get("chart"), prev.get("portfoliosDate"))
    except Exception as e:
        print("portfolios chart error (kept previous):", e)
    try:
        data["portfoliosDaily"] = portfolios_daily()
    except Exception as e:
        print("portfolios daily error (kept previous):", e)
        data["portfoliosDaily"] = prev.get("portfoliosDaily")
    try:
        data["portfolioHistory"] = portfolio_history()
    except Exception as e:
        print("portfolio history error (kept previous):", e)
    problems = validate(data, prev)
    data["validation"] = {"checked": date.today().isoformat(),
                          "problems": problems}
    if problems and prev.get("value") and not LIMIT:
        msg = ("Скан " + date.today().isoformat()
               + " не опубликован, автоматические проверки не пройдены: "
               + "; ".join(problems[:5])
               + ". Показан предыдущий хороший скан от "
               + str(prev.get("scanDate", "неизвестной даты")) + ".")
        print("SCAN REJECTED:", msg)
        prev["scanWarning"] = msg
        prev["scanAttemptDate"] = date.today().isoformat()
        prev["portfolioHistory"] = data["portfolioHistory"]
        with open(path, "w") as f:
            json.dump(prev, f, ensure_ascii=False)
        print("kept previous good scan in", path)
        stage_outputs()
        return
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    print("wrote", path, len(out), "companies, growth", len(growth),
          "paper total", (paper_current or {}).get("total"))
    stage_outputs()

if __name__ == "__main__":
    main()
