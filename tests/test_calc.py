#!/usr/bin/env python3
"""Проверки расчётов: баллы, риск, суммы бумажных портфелей. Файлы не меняет."""
import json, os, re, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SEC_CONTACT_EMAIL", "test@example.com")  # запросов в сеть нет
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
import scan
fails, passes = [], 0
def check(name, ok, detail=""):
    global passes
    if ok: passes += 1
    else:
        fails.append(name); print("FAIL", name, detail)

# 1. Баллы на примерах
def company(**kw):
    c = scan.blank_company({"ticker": "T", "name": "T", "sector": "Industrials"}, {})
    c.update(price=100, marketCap=1e10, pe=10, momentum6m=0.1, roe=0.2,
             currentRatio=2, netDebtEbitda=1.0, fiscalYearEnd="2025-12-31")
    c.update(kw)
    return scan.score_company(c)
c = company()
parts = [c["valueScore"], c["qualityScore"], c["momentumScore"]]
check("балл = среднее трёх оценок", abs(c["score"] - sum(parts) / 3) < 0.06, (c["score"], parts))
check("нет цены: нет балла", company(price=None)["score"] is None)
check("нет капитализации: нет балла", company(marketCap=None)["score"] is None)
u = company(netDebtEbitda=None, debtState="unknown")
check("долг не виден: качество не выше 50", u["qualityScore"] <= 50)
check("долг не виден: есть флаг", any("долг не виден" in f for f in u["flags"]))
check("большой долг снижает качество", company(netDebtEbitda=6)["qualityScore"] < c["qualityScore"])

# 2. Баллы в данных
d = json.load(open(os.path.join(ROOT, "data/data.json"), encoding="utf-8"))
for group in ("value", "growth"):
    bad = []
    for x in d[group]:
        s = x.get("score")
        if s is None: continue
        p = [x[k] for k in ("valueScore", "qualityScore", "momentumScore", "growthScore")
             if x.get(k) is not None]
        # штрафы модели: ловушка -8, разовый доход -10 и не выше 64
        oneoff = any("разовый доход" in f for f in x.get("flags") or [])
        if not (0 <= s <= 100 and x.get("marketCap") and p and (s <= 64 or not oneoff)
                and min(p) - (18.1 if oneoff else 8.1) <= s <= max(p) + 0.1):
            bad.append(x["ticker"])
    check(f"{group}: баллы в допустимых границах", not bad, bad[:8])

# 3. Суммы бумажных портфелей (старт 10 000 $, равные доли)
for key in ("paperCurrent", "paperGrowthCurrent", "paperV2Current", "paperGrowthV2Current"):
    p = d.get(key) or {}
    pos = [x for x in p.get("positions", []) if x.get("value") is not None]
    if not pos:
        check(f"{key}: есть позиции", False); continue
    total = p.get("total")
    if len(pos) == len(p["positions"]) and total is not None:
        check(f"{key}: сумма позиций = итогу", abs(sum(x["value"] for x in pos) - total) < 1, total)
        check(f"{key}: доходность совпадает с итогом",
              abs((total / 10000 - 1) * 100 - p["returnPct"]) < 0.06, p["returnPct"])
    share = 10000 / len(p["positions"])
    bad = [x["ticker"] for x in pos if x.get("buy") and x.get("now")
           and abs(x["value"] - share * x["now"] / x["buy"]) > 1]
    check(f"{key}: стоимость = доля × цена/старт", not bad, bad[:8])

# 4. Риск: та же функция, что на странице
html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
block = re.search(r"const flagLevel=.*?\nconst riskOf=c=>\{.*?🟢 низкий\"\]\};", html, re.S)
if not block:
    check("функция риска найдена на странице", False)
else:
    cases = [({"flags": [], "netDebtEbitda": 1, "drawdown1y": -0.1, "volatility": 0.2}, 1),
             ({"flags": [], "netDebtEbitda": 3.5, "drawdown1y": -0.1, "volatility": 0.2}, 2),
             ({"flags": [], "netDebtEbitda": 5, "drawdown1y": -0.1, "volatility": 0.2}, 3),
             ({"flags": [], "netDebtEbitda": 1, "drawdown1y": -0.45, "volatility": 0.2}, 3),
             ({"flags": [], "netDebtEbitda": 1, "drawdown1y": -0.1, "volatility": 0.4}, 2),
             ({"flags": ["долг есть, а операционной прибыли нет"]}, 3),
             ({"flags": []}, 0)]
    js = ("const pct=String,fmt=String,esc=String;\n" + block.group(0) + "\nconsole.log(JSON.stringify("
          + json.dumps([c for c, _ in cases], ensure_ascii=False) + ".map(c=>riskOf(c)[0])))")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True)
    got = json.loads(out.stdout) if out.returncode == 0 else out.stderr[:200]
    check("уровни риска на примерах", got == [w for _, w in cases], got)

print(f"ИТОГО расчёты: PASS {passes}, FAIL {len(fails)}")
sys.exit(1 if fails else 0)
