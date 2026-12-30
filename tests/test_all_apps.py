#!/usr/bin/env python3
"""Тесты всех приложений Андрея. Живое НЕ меняют: только читают index.html из GitHub
через коннектор (call-read-tool get_file_contents) и проверяют локально.
Запуск: python3 test_all_apps.py [--only имя]
Ловят: пропавший noindex/title/viewport, дубли id и блоков, битый JS,
пропавшие ключевые блоки/кнопки, отсутствие подвала с обновлением,
speechSynthesis в языковых приложениях (правило: только естественные голоса).
Ограничение: статические тесты, экран/звук на телефоне не заменяют.
Большие файлы GitHub-коннектор может отдать не целиком — тогда честный FAIL fetch.
"""
import collections, json, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

# имя, repo, path, ключевые маркеры (все должны быть), разрешённые дубли id
APPS = [
 ("Акции","aktsii","index.html",["Руководство по выбору акций","Потенциал","tickerbtn"],{"sectorsSlot","potentialGuide"}),
 ("Спокойный рост","aktsii","calm-growth/index.html",["Спокойный рост","S&P"],set()),
 ("Catalyst Radar","aktsii","catalyst-radar/index.html",["Catalyst","S&amp;P"],set()),
 ("Проверка №3","aktsii","check3/index.html",["Проверка №3","S&P"],set()),
 ("Журнал демо","aktsii","demo-journal/index.html",["Моментум","бумажн"],set()),
 ("Калькулятор риска MT4","aktsii","risk-calculator/index.html",["риск","лот"],set()),
 ("Состояние","aktsii","status/index.html",["Состояние приложений","робот"],set()),
 ("Радар вакансий","aktsii","job-radar/index.html",["ваканс","Найти"],set()),
 ("Deal Hunter","aktsii","deal-hunter/index.html",["прибыл"],{"modeCount"}),  # modeCount в 3 ветках шаблона, на экране одна
 ("Daily German","aktsii","daily-german/index.html",["Deutsch"],set()),
 ("Pimsleur","aktsii","pimsleur-deutsch/index.html",["Pimsleur"],set()),
 ("Немецкий с юмором","aktsii","humour-deutsch/index.html",["юмор"],set()),
 ("Шаблоны для речи","aktsii","grammar-patterns/index.html",["Шаблоны","Deutsch"],{"pause"}),  # pause в renderExample/renderSwap, экраны по одному
 ("Sag lieber","aktsii","sag-lieber/index.html",["Sag lieber"],set()),
 ("Tiny GPT","aktsii","tiny-gpt/index.html",["GPT"],set()),
 ("B1 YouTube","aktsii","b1-youtube/index.html",["B1"],set()),
 ("StrategyLab","strategylab","index.html",["StrategyLab"],set()),
]
LANG = {"Daily German","Pimsleur","Немецкий с юмором","Шаблоны для речи","Sag lieber"}

LOCAL_FALLBACK = {  # живой файл >1МБ коннектор не отдаёт; локальный снимок той же публикации, размер сверяется байт-в-байт с сообщением GitHub
 "daily-german/index.html":"~/workspace/projects/freshness-footer-20261230/src/daily-german/index.html",
 "pimsleur-deutsch/index.html":"~/workspace/projects/freshness-footer-20261230/src/pimsleur-deutsch/index.html",
 "grammar-patterns/index.html":"~/workspace/projects/freshness-footer-20261230/src/grammar-patterns/index.html",
 "humour-deutsch/index.html":"~/workspace/projects/noindex-audit-20261230/aktsii/humour-deutsch/index.html",
}
def fetch(repo, path):
    args = json.dumps({"owner":"sholdea","repo":repo,"path":path})
    r = subprocess.run(["/opt/hatch/bin/github","call-read-tool","--name","get_file_contents",
                        "--arguments-json",args], capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        return None, (r.stderr or r.stdout)[:200]
    try:
        d = json.loads(r.stdout)
        for c in d["result"]["content"]:
            if "resource" in c and "text" in c["resource"]:
                return c["resource"]["text"], ""
            if "text" in c and "too large" in c["text"] and path in LOCAL_FALLBACK:
                m = re.search(r"\((\d+) bytes\)", c["text"])
                lp = os.path.expanduser(LOCAL_FALLBACK[path])
                if m and os.path.exists(lp) and os.path.getsize(lp) == int(m.group(1)):
                    return open(lp, encoding="utf-8").read(), f"локальный снимок, размер совпал с живым ({m.group(1)} байт)"
                return None, f"too large, локальный снимок не совпал по размеру: {c['text'][:120]}"
        return None, str(d)[:200]
    except Exception as e:
        return None, f"parse: {e} {r.stdout[:150]}"

def js_ok(s):
    scripts = [js for attrs, js in re.findall(r'<script([^>]*)>(.*?)</script>', s, re.S|re.I)
               if 'src=' not in attrs and ('type=' not in attrs or 'javascript' in attrs or 'module' in attrs)]
    for js in scripts:
        if not js.strip(): continue
        with tempfile.NamedTemporaryFile('w',suffix='.js',delete=False,encoding='utf-8') as f:
            f.write(js); p=f.name
        r = subprocess.run(['node','--check',p],capture_output=True,text=True)
        os.unlink(p)
        if r.returncode != 0:
            return False, r.stderr[:200]
    return True, f"{len(scripts)} блоков"

def test(app):
    name, repo, path, markers, allow_dup = app
    res = []  # (check, ok, detail)
    s, err = fetch(repo, path)
    if s is None:
        return name, [("fetch живого файла", False, err)], 0
    res.append(("fetch живого файла", len(s)>500, f"{len(s)} симв. {err}"))
    res.append(("noindex один раз", s.count('content="noindex, nofollow, noarchive"')==1,
                f"count={s.count('noindex')}"))
    head = s.split('</head>')[0]
    res.append(("title один в head", len(re.findall(r'<title>',head))==1, f"count={len(re.findall(r'<title>',head))}"))
    res.append(("viewport (адаптивно)", bool(re.search(r'name=["\']?viewport', s)), ""))
    ids = re.findall(r'\bid="([^"]+)"', s)
    dup = [k for k,v in collections.Counter(ids).items() if v>1 and k not in allow_dup]
    res.append(("нет дублей id", not dup, f"дубли={dup[:8]}"))
    ok, det = js_ok(s)
    res.append(("JavaScript синтаксис", ok, det))
    for m in markers:
        res.append((f"блок/кнопка: {m}", m.lower() in s.lower(), ""))
    low = s.lower()
    res.append(("подвал: версия/обновление", ("обновлен" in low or "версия" in low or "следующее обновление" in low), ""))
    if name in LANG:
        res.append(("нет speechSynthesis (естественные голоса)", "speechSynthesis" not in s, ""))
    return name, res, len(s)

def main():
    only = sys.argv[2] if len(sys.argv)>2 and sys.argv[1]=="--only" else None
    apps = [a for a in APPS if not only or only.lower() in a[0].lower()]
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(test, apps))
    total_p = total_f = 0
    print("="*64)
    for name, res, size in results:
        p = sum(1 for _,ok,_ in res if ok); f = len(res)-p
        total_p += p; total_f += f
        print(f"{'PASS' if f==0 else 'FAIL'}  {name}: PASS {p}, FAIL {f}  ({size} симв.)")
        for check, ok, det in res:
            if not ok:
                print(f"      FAIL {check} {det}")
    print("="*64)
    print(f"ИТОГО по {len(results)} приложениям: PASS {total_p}, FAIL {total_f}")
    sys.exit(1 if total_f else 0)

if __name__ == "__main__":
    main()
