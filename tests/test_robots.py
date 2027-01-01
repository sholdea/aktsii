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

print(f"ИТОГО роботы: PASS {passes}, FAIL {len(fails)}")
sys.exit(1 if fails else 0)
