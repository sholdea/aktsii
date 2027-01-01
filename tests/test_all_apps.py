#!/usr/bin/env python3
"""Тесты всех приложений Андрея в репозитории aktsii. Ничего не меняют:
читают index.html прямо из файлов репозитория рядом со скриптом (tests/..).
Запуск: python3 tests/test_all_apps.py [--only имя]
Работает везде: на компьютере Андрея, у Tinka и на GitHub (tests.yml).
StrategyLab живёт в отдельном репозитории и здесь не проверяется.
Ловят: пропавший noindex/title/viewport, дубли id и блоков, битый JS,
пропавшие ключевые блоки/кнопки, отсутствие подвала с обновлением,
speechSynthesis в языковых приложениях (правило: только естественные голоса).
Ограничение: статические тесты, экран/звук на телефоне не заменяют.
"""
import collections, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

# имя, repo, path, ключевые маркеры (все должны быть), разрешённые дубли id
APPS = [
 ("Акции","aktsii","index.html",["Руководство по выбору акций","Потенциал","tickerbtn","howBtn"],{"sectorsSlot","potentialGuide"}),
 ("Спокойный рост","aktsii","calm-growth/index.html",["Спокойный рост","S&P","Что такое ядро простыми словами","Синяя — ядро без моментума"],set()),
 ("Catalyst Radar","aktsii","catalyst-radar/index.html",["Catalyst","S&amp;P"],set()),
 ("Проверка №3","aktsii","check3/index.html",["Проверка №3","S&P"],set()),
 ("Журнал демо","aktsii","demo-journal/index.html",["Моментум","бумажн","SP500_COLOR","benchmarkSeries","Журнал сделок (история покупок и продаж)","Позиции: что держим и когда купили","Сверка в евро"],set()),
 ("Калькулятор риска MT4","aktsii","risk-calculator/index.html",["риск","лот"],set()),
 ("Состояние","aktsii","status/index.html",["Состояние приложений","робот"],set()),
 ("Радар вакансий","aktsii","job-radar/index.html",["ваканс","Найти"],set()),
 ("Deal Hunter","aktsii","deal-hunter/index.html",["прибыл"],{"modeCount"}),  # modeCount в 3 ветках шаблона, на экране одна
 ("Daily German","aktsii","daily-german/index.html",["Deutsch"],set()),
 ("Слушай и повторяй","aktsii","slushay-i-povtoryay/index.html",["Слушай и повторяй"],set()),
 ("Немецкий с юмором","aktsii","humour-deutsch/index.html",["юмор"],set()),
 ("Шаблоны для речи","aktsii","grammar-patterns/index.html",["Шаблоны","Deutsch"],{"pause"}),  # pause в renderExample/renderSwap, экраны по одному
 ("Sag lieber","aktsii","sag-lieber/index.html",["Sag lieber"],set()),
 ("Tiny GPT","aktsii","tiny-gpt/index.html",["GPT"],set()),
 ("B1 YouTube","aktsii","b1-youtube/index.html",["B1"],set()),
 ("Сборщик дохода","aktsii","income-collector/index.html",["Сборщик","заработ"],set()),
 ("IdeaLab","aktsii","idea-lab/index.html",["IdeaLab","идей","Сохранённые / не удалять","idealab-saved-v1"],set()),
 ("Медиатека","aktsii","media-list/index.html",["Медиатека","канал","safeUrl"],set()),
]
LANG = {"Daily German","Pimsleur","Немецкий с юмором","Шаблоны для речи","Sag lieber"}

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень репозитория (tests/..)

def fetch(repo, path):
    """Читает файл приложения прямо из репозитория. repo оставлен для совместимости списка."""
    p = os.path.join(ROOT, path)
    if not os.path.exists(p):
        return None, f"файла нет в репозитории: {path}"
    try:
        return open(p, encoding="utf-8").read(), ""
    except Exception as e:
        return None, f"не читается {path}: {e}"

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
        return name, [("файл в репозитории", False, err)], 0
    res.append(("файл в репозитории", len(s)>500, f"{len(s)} симв. {err}"))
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
    # Безопасность (аудит 31.12.2026): esc() внутри onclick не защищает — браузер
    # расшифровывает &#39; обратно в команде. Строковые аргументы только через jsArg.
    bad_onclick=[o for o in re.findall(r'onclick="[^"]*"',s) if "('${" in o and "decodeURIComponent" not in o]
    res.append(("нет сырого строкового аргумента в onclick", not bad_onclick, f"{bad_onclick[:3]}"))
    if name in {"Catalyst Radar","Сборщик дохода","IdeaLab","Медиатека","Радар вакансий"}:
        bad_href=[h for h in re.findall(r'href=[^>]*esc\([^>]*',s) if "safeUrl" not in h]
        res.append(("внешние ссылки только http/https (safeUrl)", not bad_href and "function safeUrl" in s and "&amp;/gi" in s, f"{bad_href[:3]}"))
    res.append(("нет ссылки на репозиторий/исходный код посетителю",
                "github.com/sholdea" not in s and "actions/workflows" not in s and "Run workflow" not in s, ""))
    if name=="Состояние":
        res.append(("fmt не возвращает сырую дату", "isNaN(d)?'дата неизвестна'" in s and "isNaN(d)?v:" not in s, ""))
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
