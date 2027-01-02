#!/usr/bin/env python3
"""Job-Radar robot: scans Bundesagentur für Arbeit server-side (no browser CORS)
for popular cities x professions and writes jobs.json next to this script.
The web app reads its own jobs.json from the same site, so no CORS block.
Free, legal public API of the Federal Employment Agency, no paid keys.
"""
import json, pathlib, time, urllib.parse, urllib.request, datetime

BASE = pathlib.Path(__file__).parent
API = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
# Only these two searches, radius 30 km, not older than 3 months.
SEARCHES = [("Straubing", "Produktionsmitarbeiter"), ("Regensburg", "SPS-Programmierer")]
# Related professions, shown in a separate labelled block, never mixed into the main list.
# Same radius / max age. Manually reported vacancies (e.g. older than 3 months) stay in the
# app's RELATED_JOBS list, because this scan only keeps the last 3 months.
RELATED_SEARCHES = [("Regensburg", "Elektrokonstrukteur", "SPS-Programmierer")]
KNOWN_SCORES = {"10000-1206284167-S": 23}  # Elektrokonstrukteur, Klömö, Regensburg: reported 2026-12-26
CITIES = [c for c, _ in SEARCHES]
PROFESSIONS = [p for _, p in SEARCHES]
RADIUS_KM = 30
MAX_AGE_DAYS = 90

def search(was, wo, umkreis=RADIUS_KM, size=100):
    p = urllib.parse.urlencode({"was": was, "wo": wo, "umkreis": umkreis, "size": size, "page": 1})
    req = urllib.request.Request(f"{API}?{p}", headers={"X-API-Key": "jobboerse-jobsuche",
                                                       "User-Agent": "job-radar-robot/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("ergebnisliste", [])

def main():
    jobs = {}
    errors = 0
    cutoff = (datetime.date.today() - datetime.timedelta(days=MAX_AGE_DAYS)).isoformat()
    for city, prof, *related_for in SEARCHES + RELATED_SEARCHES:
        if True:
            try:
                found = search(prof, city)
            except Exception as e:
                errors += 1
                print("ERR", city, prof, e)
                continue
            for j in found:
                ref = j.get("referenznummer")
                if not ref:
                    continue
                pub = j.get("datumErsteVeroeffentlichung") or ""
                if pub and pub[:10] < cutoff:
                    continue  # older than 3 months: skip
                loc = (j.get("stellenlokationen") or [{}])[0].get("adresse", {})
                item = jobs.get(ref)
                if item is None:
                    item = {"ref": ref, "title": j.get("stellenangebotsTitel"),
                            "firma": j.get("firma"), "ort": loc.get("ort"),
                            "plz": loc.get("plz"),
                            "published": j.get("datumErsteVeroeffentlichung"),
                            "gehalt": [j.get("gehaltsspanneVon"), j.get("gehaltsspanneBis")]
                                      if j.get("gehaltsspanneVon") else None,
                            "cities": {}, "professions": []}
                    jobs[ref] = item
                km = j.get("entfernung")
                if km is not None and (city not in item["cities"] or km < item["cities"][city]):
                    item["cities"][city] = km
                if prof not in item["professions"]:
                    item["professions"].append(prof)
                if related_for:
                    item["related"] = True
                    item["related_for"] = related_for[0]
                if ref in KNOWN_SCORES:
                    item["score"] = KNOWN_SCORES[ref]
            time.sleep(0.15)  # be polite to the public API
    out = {"updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "source": "Bundesagentur für Arbeit",
           "cities": CITIES, "professions": PROFESSIONS, "related_professions": [p for _, p, _ in RELATED_SEARCHES], "related_total": sum(1 for j in jobs.values() if j.get("related")), "radius_km": RADIUS_KM, "max_age_days": MAX_AGE_DAYS,
           "total": len(jobs), "errors": errors,
           "jobs": sorted(jobs.values(), key=lambda x: x.get("published") or "", reverse=True)}
    if errors:
        # A failed search must not look like "no vacancies today".
        print("jobs.json kept as it was:", errors, "search(es) failed")
        return
    (BASE / "jobs.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    per = {c: sum(1 for j in jobs.values() if c in j["cities"]) for c in CITIES}
    print("TOTAL", len(jobs), "errors", errors)
    print(json.dumps(per, ensure_ascii=False))


# --- Employer-site scan: factories within 20 km of
# Straubing and Regensburg, list in employers.json. The robot fetches each
# career page politely, respects robots.txt, and records keyword hits plus
# job-looking links. It never invents vacancies: no link found = no vacancy.
import html as _html
import os, re, subprocess
from urllib import robotparser
EMP_KEYWORDS = ["produktionsmitarbeiter", "sps-programmierer", "sps programmierer",
                "elektriker", "elektroniker", "mechatroniker", "industriemechaniker",
                "maschinenbediener", "anlagenfahrer", "schweißer", "cnc"]

def clean_job_url(base, href):
    """Ссылка из HTML работодателя: &amp; в разметке — это обычный & в адресе.
    Без раскодирования вакансия открывается с буквальным &amp; и не работает.
    Возвращаем только http/https, остальное — пустую строку."""
    href = _html.unescape(str(href or "")).strip()
    full = urllib.parse.urljoin(base, href)
    full = _html.unescape(full)
    return full if urllib.parse.urlparse(full).scheme in ("http", "https") else ""

def _fetch(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "job-radar-robot/1.0 (+https://sholdea.github.io/aktsii/job-radar/)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(600_000).decode("utf-8", "ignore")

def _robots_ok(url):
    try:
        p = urllib.parse.urlparse(url)
        rp = robotparser.RobotFileParser()
        rp.set_url(f"{p.scheme}://{p.netloc}/robots.txt")
        rp.read()
        return rp.can_fetch("job-radar-robot", url)
    except Exception:
        return True  # no robots.txt reachable: page itself decides

def scan_employers():
    try:
        catalog = json.loads((BASE / "employers.json").read_text(encoding="utf-8"))
    except Exception as e:
        print("EMPLOYERS catalog missing", e); return None
    employers = [e for e in catalog.get("employers", []) if e.get("km", 99) <= 20]
    results, ok, blocked, matched = [], 0, 0, 0
    for e in employers:
        url = e.get("karriere", "")
        item = {"name": e["name"], "ort": e.get("ort"), "base_city": e.get("base_city"),
                "km": e.get("km"), "url": url, "ok": False, "hits": [], "links": []}
        try:
            if not _robots_ok(url):
                item["error"] = "robots.txt"; blocked += 1; results.append(item); continue
            html = _fetch(url)
            item["ok"] = True; ok += 1
            low = html.lower()
            item["hits"] = [k for k in EMP_KEYWORDS if k in low]
            seen = set()
            for href, text in re.findall(r'href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
                title = _html.unescape(re.sub(r"<[^>]+>", " ", text)); title = " ".join(title.split())
                full = clean_job_url(url, href)
                if not full: continue
                if full in seen or len(title) < 8: continue
                if re.search(r"(job|stelle|karriere|vacanc|bewerb)", full, re.I) and \
                   any(k.split()[0] in title.lower() for k in EMP_KEYWORDS):
                    seen.add(full); item["links"].append({"title": title[:140], "url": full})
                if len(item["links"]) >= 10: break
            if item["links"]: matched += len(item["links"])
        except Exception as ex:
            item["error"] = type(ex).__name__; blocked += 1
        results.append(item)
        time.sleep(0.3)
    out = {"updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "radius_km": 20, "cities": ["Straubing", "Regensburg"],
           "checked": len(employers), "ok": ok, "blocked": blocked, "matched": matched,
           "results": results}
    (BASE / "employers_scan.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print("EMPLOYERS checked", len(employers), "ok", ok, "blocked", blocked, "matched links", matched)
    return out

def stage_outputs():
    # Workflow commits only jobs.json; stage our extra outputs ourselves
    # (same fix as IPTV scanner), only on GitHub Actions.
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        subprocess.run(["git", "add", "job-radar/jobs.json", "job-radar/employers_scan.json",
                        "job-radar/employers.json"], check=False,
                       cwd=str(BASE.parent))
    except Exception as e:
        print("stage_outputs failed", e)

if __name__ == "__main__":
    main()
    scan_employers()
    stage_outputs()
