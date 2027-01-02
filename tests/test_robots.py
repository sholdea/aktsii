#!/usr/bin/env python3
"""Проверки роботов: сохраняют ли они результат и свежи ли данные."""
import json, os, sys
from datetime import date
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def read(path):
    return open(os.path.join(ROOT, path), encoding="utf-8").read()
fails, passes = [], 0
def check(name, ok, detail=""):
    global passes
    if ok: passes += 1
    else:
        fails.append(name); print("FAIL", name, detail)

# какие файлы робот обязан добавить в коммит
MUST_ADD = {
    "daily": ["data/data.json", "data/portfolio_history.json"],
    "calm-growth": ["calm-growth/live.json", "calm-growth/fx.json"],
    "catalyst-radar": ["catalyst-radar/radar.json"],
    "job-radar": ["job-radar/jobs.json"],
    "demo-journal": ["demo-journal/data.json", "robots/state/demo_state.json"],
}
# scan.py сам добавляет оба своих файла (stage_outputs)
if "def stage_outputs" in read("scan.py") and "portfolio_history.json" in read("scan.py"):
    MUST_ADD["daily"] = ["data/data.json"]
for name, files in MUST_ADD.items():
    text = read(f".github/workflows/{name}.yml")
    added = " ".join(l for l in text.splitlines() if "git add" in l)
    for f in files:
        check(f"{name}.yml сохраняет {f}", f in added)

# файл с датой, ключ, сколько дней он может не меняться (с учётом выходных)
FRESH = [("data/data.json", "scanDate", 4), ("calm-growth/live.json", "asOf", 5),
         ("catalyst-radar/radar.json", "updated", 5),
         ("demo-journal/data.json", "updated", 2), ("job-radar/jobs.json", "updated", 2)]
for path, key, limit in FRESH:
    value = str(json.loads(read(path)).get(key, ""))[:10]
    try:
        age = (date.today() - date.fromisoformat(value)).days
    except ValueError:
        age = None
    check(f"{path} свежий (не старше {limit} дн.)", age is not None and age <= limit,
          f"дата {value}")

# Catalyst: пропущенная сессия не теряется, досмотр — до 5 сессий
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "catalyst_robot", os.path.join(ROOT, "catalyst-radar/robot.py"))
_robot = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_robot)
_days = [[f"2027-01-{d:02d}"] for d in range(4, 14)]  # 10 сессий
check("catalyst досматривает пропущенный день",
      _robot.scan_days(_days, "2027-01-11", "2027-01-13") == (["2027-01-12", "2027-01-13"], 0))
check("catalyst уже сканированный день пересканирует без дублей",
      _robot.scan_days(_days, "2027-01-13", "2027-01-13") == (["2027-01-13"], 0))
check("catalyst досмотр ограничен 5 сессиями, старшие честно считаются",
      _robot.scan_days(_days, "2027-01-04", "2027-01-13")
      == (["2027-01-09", "2027-01-10", "2027-01-11", "2027-01-12", "2027-01-13"], 4))
check("catalyst без прошлой даты сканирует только сегодня",
      _robot.scan_days(_days, "", "2027-01-13") == (["2027-01-13"], 0))
check("catalyst граница: ровно 5 пропущенных сессий — ничего не потеряно",
      _robot.scan_days(_days, "2027-01-08", "2027-01-13")
      == (["2027-01-09", "2027-01-10", "2027-01-11", "2027-01-12", "2027-01-13"], 0))
check("catalyst граница: 6 пропущенных сессий — одна потеряна и посчитана",
      _robot.scan_days(_days, "2027-01-07", "2027-01-13")
      == (["2027-01-09", "2027-01-10", "2027-01-11", "2027-01-12", "2027-01-13"], 1))
check("catalyst счётчик потерянных дней накопительный и не сбрасывается",
      _robot.dropped_total(0, 2) == 2
      and _robot.dropped_total(2, 0) == 2
      and _robot.dropped_total(2, 1) == 3
      and _robot.dropped_total(None, 0) == 0
      and _robot.dropped_total("мусор", 1) == 1)
check("catalyst робот пишет droppedTotal в radar.json",
      "droppedTotal=lost_total" in read("catalyst-radar/robot.py"))
check("catalyst страница предупреждает о потерянных днях простым языком",
      "droppedTotal" in read("catalyst-radar/index.html")
      and "пропустил торговых дней навсегда" in read("catalyst-radar/index.html"))
# дубли при перескане: тот же набор (дата, тикер) второй раз не добавляется
_known, _added = set(), []
for _run in range(2):
    for _d in _robot.scan_days(_days, "2027-01-11", "2027-01-13")[0]:
        if (_d, "AAA") not in _known:
            _added.append((_d, "AAA")); _known.add((_d, "AAA"))
check("catalyst перескан не создаёт дублей сигналов", len(_added) == 2)
check("catalyst робот добавляет сигнал в known сразу после записи",
      "known.add((scan_day, sym))" in read("catalyst-radar/robot.py"))
_wf = read(".github/workflows/catalyst-radar.yml")
check("catalyst есть вечерний и утренний запасной запуск",
      _wf.count("cron:") >= 2)

print(f"ИТОГО роботы: PASS {passes}, FAIL {len(fails)}")
sys.exit(1 if fails else 0)
