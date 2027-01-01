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
check("no manual robot button / repo link", "actions/workflows" not in html and "github.com/sholdea" not in html and "Run workflow" not in html and "Запустить скан робота вручную" not in html)
check("no stale manual text", "без расписания" not in html)
check("noindex once", html.count("noindex")==1)
check("robot scans employers", "def scan_employers" in scan and "employers_scan.json" in scan)
check("robot respects robots", "robots.txt" in scan)
check("robot stages outputs", "stage_outputs" in scan and "GITHUB_ACTIONS" in scan)
check("page loads scan", "employers_scan.json" in html)
import importlib.util
_spec=importlib.util.spec_from_file_location("scan_jobs", ROOT/"job-radar/scan_jobs.py")
_mod=importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_mod)
_bohrer=_mod.clean_job_url("https://www.bohrer-maschinenbau.de/karriere",
 "/karriere/detail?tx_jobapplications_detailview%5Baction%5D=show&amp;tx_jobapplications_detailview%5Bcontroller%5D=Posting&amp;tx_jobapplications_detailview%5Bposting%5D=11&amp;cHash=ca6e2174eaa3ed963a302493aae8655d")
check("bohrer link & not &amp;", _bohrer=="https://www.bohrer-maschinenbau.de/karriere/detail?tx_jobapplications_detailview%5Baction%5D=show&tx_jobapplications_detailview%5Bcontroller%5D=Posting&tx_jobapplications_detailview%5Bposting%5D=11&cHash=ca6e2174eaa3ed963a302493aae8655d")
check("clean_job_url blocks javascript", _mod.clean_job_url("https://example.com/","javascript:alert(1)")=="")
check("page safeUrl decodes amp entities", "&amp;/gi" in html and "x.protocol==='https:'" in html)
print("FAILURES",len(fails)); sys.exit(1 if fails else 0)
