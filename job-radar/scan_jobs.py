#!/usr/bin/env python3
"""Job-Radar robot: scans Bundesagentur für Arbeit server-side (no browser CORS)
for popular cities x professions and writes jobs.json next to this script.
The web app reads its own jobs.json from the same site, so no CORS block.
Free, legal public API of the Federal Employment Agency, no paid keys.
"""
import json, pathlib, time, urllib.parse, urllib.request, datetime

BASE = pathlib.Path(__file__).parent
API = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
# Andrey 26.12.2026: only these two searches, radius 30 km, not older than 3 months.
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
    (BASE / "jobs.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    per = {c: sum(1 for j in jobs.values() if c in j["cities"]) for c in CITIES}
    print("TOTAL", len(jobs), "errors", errors)
    print(json.dumps(per, ensure_ascii=False))

if __name__ == "__main__":
    main()
