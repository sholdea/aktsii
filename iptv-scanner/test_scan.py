#!/usr/bin/env python3
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scan

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

src = json.loads((Path(__file__).parent / "sources.json").read_text(encoding="utf-8"))
check("channels>=20", len(src["channels"]) >= 20)
check("countries MD RO RU", {c["country"] for c in src["channels"]} == {"Молдова", "Румыния", "Россия"})
check("categories priority", {"Культура", "Кино и сериалы", "Развлекательные", "Познавательные"} <= {c["category"] for c in src["channels"]})
check("official domains match watch", all(scan.host_ok(c["watch"], c["domains"]) for c in src["channels"]))

html = 'x https://www.tvrplus.ro/live/cultural.m3u8 y https://pirate.example/free.m3u8 z'
streams = scan.extract_streams(html, "https://www.tvrplus.ro/", ["tvrplus.ro"])
check("only official stream kept", streams == ["https://www.tvrplus.ro/live/cultural.m3u8"])
check("pirate rejected", not scan.host_ok("https://pirate.example/free.m3u8", ["tvrplus.ro"]))

ch = {"name": "Test", "country": "Румыния", "category": "Культура", "ads": "мало рекламы",
      "site": "https://www.tvr.ro/", "watch": "https://www.tvrplus.ro/", "domains": ["tvr.ro", "tvrplus.ro"]}
item = scan.scan_channel(ch, fetch_fn=lambda u: (200, html), check_fn=lambda u: True)
check("scan finds alive official", item["streams"] and item["streams"][0]["alive"])
item2 = scan.scan_channel(ch, fetch_fn=lambda u: (_ for _ in ()).throw(OSError("down")), check_fn=lambda u: False)
check("scan survives errors", item2["status"] == "смотреть на официальном сайте" and item2["errors"])

page = (Path(__file__).parent / "index.html").read_text(encoding="utf-8")
check("noindex once", page.count('name="robots"') == 1 and "noindex, nofollow, noarchive" in page)
check("viewport", 'name="viewport"' in page)
check("dark", "color-scheme:dark" in page)
check("description bottom collapsed", page.index("Описание") > page.index('id="list"') and "<details" in page)
check("no workflow button header", page.index("workflow") > page.index('id="list"'))
check("escaped stream in code", scan.extract_streams(r'url:"https:\/\/www.tvrplus.ro\/live.m3u8"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/live.m3u8"])
check("vod mp4 excluded", scan.extract_streams("https://cdn.tvzvezda.ru/v.mp4/index.m3u8", "https://tvzvezda.ru/", ["tvzvezda.ru"]) == [])
check("script urls official only", scan.script_urls('<script src="/app.js"></script><script src="https://evil.example/x.js"></script>', "https://www.tvr.ro/", ["tvr.ro"]) == ["https://www.tvr.ro/app.js"])
check("grouped by country", "lastCountry" in page and "<h2>" in page)
check("filters", all(x in page for x in ["countrySel", "catSel", "adsSel", "search"]))
print(f"\n{'ALL PASS' if not fails else 'FAILURES: ' + str(fails)}")
sys.exit(1 if fails else 0)
