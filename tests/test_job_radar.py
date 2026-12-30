import json, pathlib, re, sys
ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT/"job-radar/index.html").read_text(encoding="utf-8")
cat = json.loads((ROOT/"job-radar/employers.json").read_text(encoding="utf-8"))
scan = (ROOT/"job-radar/scan_jobs.py").read_text(encoding="utf-8")
fails=[]
def check(name,cond):
    print(("PASS " if cond else "FAIL ")+name)
    if not cond: fails.append(name)
emps=cat["employers"]
check("catalog >=40", len(emps)>=40)
check("straubing 20km >=15", sum(1 for e in emps if e["base_city"]=="Straubing" and e["km"]<=20)>=15)
check("regensburg 20km >=18", sum(1 for e in emps if e["base_city"]=="Regensburg" and e["km"]<=20)>=18)
check("no dup names+ort", len({(e["name"],e["ort"]) for e in emps})==len(emps))
check("all have career url", all(e["karriere"].startswith("http") for e in emps))
check("buttons city", "empCity('Straubing')" in html and "empCity('Regensburg')" in html)
check("manual robot button", "actions/workflows/job-radar.yml" in html)
check("no stale manual text", "без расписания" not in html)
check("noindex once", html.count("noindex")==1)
check("robot scans employers", "def scan_employers" in scan and "employers_scan.json" in scan)
check("robot respects robots", "robots.txt" in scan)
check("robot stages outputs", "stage_outputs" in scan and "GITHUB_ACTIONS" in scan)
check("page loads scan", "employers_scan.json" in html)
print("FAILURES",len(fails)); sys.exit(1 if fails else 0)
