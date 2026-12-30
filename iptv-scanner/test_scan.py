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
check("countries MD RO BY RU and Russian-speaking", {"Молдова", "Румыния", "Беларусь", "Россия", "Казахстан", "Эстония", "Израиль"} <= {c["country"] for c in src["channels"]})
check("belarus channels", sum(1 for c in src["channels"] if c["country"]=="Беларусь") >= 8)
check("russian and romanian languages", {c.get("lang") for c in src["channels"]} == {"русский", "румынский"})
check("romanian channels expanded", sum(1 for c in src["channels"] if c.get("lang")=="румынский") >= 55)
check("russian channels other countries", any(c["country"]=="Казахстан" and c["lang"]=="русский" for c in src["channels"]) and any(c["country"]=="Эстония" and c["lang"]=="русский" for c in src["channels"]))
check("country order in scan", "Беларусь" in Path(__file__).with_name("scan.py").read_text(encoding="utf-8").split("COUNTRY_ORDER")[1].split("items.sort")[0])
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
check("filters", all(x in page for x in ["countrySel", "langSel", "catSel", "adsSel", "search"]))
check("channels>=120 expanded", len(src["channels"]) >= 120)
keys = [(c["country"], c["name"].strip().lower()) for c in src["channels"]]
check("no duplicate channels", len(keys) == len(set(keys)))
check("relative stream", scan.extract_streams('src="/live/index.m3u8"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/live/index.m3u8"])
check("protocol-relative cdn in official code", scan.extract_streams('source=//live-otronline.cdnvideo.ru/otr/playlist.m3u8', "https://otr-online.ru/online/", ["otr-online.ru"]) == ["https://live-otronline.cdnvideo.ru/otr/playlist.m3u8"])
check("unknown external rejected", scan.extract_streams('https://pirate.example/free.m3u8 https://unknown-cdn.example/x.m3u8', "https://otr-online.ru/", ["otr-online.ru"]) == [])
check("iframe official player only", scan.iframe_urls('<iframe src="https://player.mediavitrina.ru/x/player.html"></iframe><iframe src="https://evil.example/x"></iframe><iframe src="https://www.googletagmanager.com/ns.html"></iframe>', "https://ren.tv/live", ["ren.tv"]) == ["https://player.mediavitrina.ru/x/player.html"])
dup = scan.dedup_global([
    {"name": "A", "status": "поток найден на официальном сайте", "streams": [{"url": "https://cdn.example.ru/a.m3u8?utm_source=x", "alive": True}]},
    {"name": "B", "status": "поток найден на официальном сайте", "streams": [{"url": "http://cdn.example.ru/a.m3u8", "alive": True}]},
])
check("global dedup no duplicate addresses", len(dup[0]["streams"]) == 1 and dup[1]["streams"] == [])
dead = scan.scan_channel(ch, fetch_fn=lambda u: (200, html), check_fn=lambda u: False)
check("dead streams removed by scanner", dead["streams"] == [] and dead["status"] == "смотреть на официальном сайте")
marked = scan.mark_new([{"streams": [{"url": "https://a.ru/old.m3u8"}, {"url": "https://a.ru/new.m3u8"}]}], {scan.normalize_stream("https://a.ru/old.m3u8")})
check("new badge marking", marked[0]["streams"][0]["new"] is False and marked[0]["streams"][1]["new"] is True)
check("player source extracted", scan.extract_streams('https://playercdn.cdnvideo.ru/player.html?account=x&source=//live.cdnvideo.ru/otr/playlist.m3u8', "https://otr-online.ru/", ["otr-online.ru"]) == ["https://live.cdnvideo.ru/otr/playlist.m3u8"])
check("vod clip excluded", scan.extract_streams("https://www.m24.ru/b/c/2470624.m3u8", "https://www.m24.ru/live", ["m24.ru"]) == [])
check("new badge on page", "🆕 new" in page)
pl_items=[{"name":"A","country":"Россия","category":"Культура","streams":[{"url":"https://a.ru/1.m3u8","alive":True},{"url":"https://a.ru/2.m3u8","alive":True}]},
{"name":"B","country":"Молдова","category":"Кино и сериалы","streams":[]},
{"name":"C","country":"Румыния","category":"Культура","streams":[{"url":"https://c.ro/x.m3u8","alive":False}]}]
pl_text,pl_n=scan.build_playlist(pl_items,"2026-12-30")
check("playlist only alive streams", pl_n==2 and "https://a.ru/1.m3u8" in pl_text and "c.ro" not in pl_text)
check("playlist honest header counts", "Каналов всего: 3" in pl_text and "с потоком для плеера: 1" in pl_text)
check("playlist stream numbering", "A (поток 1)" in pl_text and "A (поток 2)" in pl_text)
check("m3u8 playlist button and robot file", 'id="btnM3u8"' in page and "playlist.m3u8" in page and "playlist.m3u8" in (Path(__file__).parent/"scan.py").read_text(encoding="utf-8"))
check("page playlist honest label", "только живые потоки" in page and 'id="btnAll"' in page and "нет потока для плеера" in page)
check("url-encoded stream in player code", scan.extract_streams('hls:"https%3A%2F%2Fwww.tvrplus.ro%2Flive.m3u8"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/live.m3u8"])
import base64 as _b64
_blob = _b64.b64encode(b'{"file":"https://www.tvrplus.ro/deep.m3u8"}').decode()
check("base64 stream in player config", scan.extract_streams(f'cfg="{_blob}"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/deep.m3u8"])
check("player file param extracted", scan.extract_streams('https://www.tvrplus.ro/player.html?file=https://www.tvrplus.ro/x.m3u8', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/x.m3u8"])
check("data-src iframe player", scan.iframe_urls('<iframe data-src="https://player.mediavitrina.ru/x"></iframe>', "https://ren.tv/live", ["ren.tv"]) == ["https://player.mediavitrina.ru/x"])
check("live links same site only", scan.live_link_urls('<a href="/live">a</a><a href="https://evil.example/live">b</a><a href="/news">c</a>', "https://www.tvr.ro/", ["tvr.ro"]) == ["https://www.tvr.ro/live"])
check("json config urls official player only", scan.json_urls('fetch("/player/config.json");fetch("https://evil.example/config.json")', "https://www.tvr.ro/", ["tvr.ro"]) == ["https://www.tvr.ro/player/config.json"])
check("script player cdn kept analytics skipped", scan.script_urls('<script src="https://player.mediavitrina.ru/p.js"></script><script src="https://www.googletagmanager.com/gtm.js"></script>', "https://ren.tv/live", ["ren.tv"]) == ["https://player.mediavitrina.ru/p.js"])
_pages = {
    "https://www.tvr.ro/": (200, '<a href="/live">live</a>'),
    "https://www.tvr.ro/live": (200, '<iframe src="https://player.mediavitrina.ru/p.html"></iframe>'),
    "https://player.mediavitrina.ru/p.html": (200, '<script src="/player.js"></script>'),
    "https://player.mediavitrina.ru/player.js": (200, 'fetch("/live/config.json")'),
    "https://player.mediavitrina.ru/live/config.json": (200, '{"hls":"https://live.cdnvideo.ru/tvr/playlist.m3u8"}'),
}
_deep = scan.scan_channel({"name": "Deep", "country": "Румыния", "category": "Культура", "ads": "мало рекламы",
    "site": "https://www.tvr.ro/", "watch": "https://www.tvr.ro/", "domains": ["tvr.ro"]},
    fetch_fn=lambda u: _pages[u], check_fn=lambda u: True)
check("deep scan homepage-live-iframe-script-json", [s["url"] for s in _deep["streams"]] == ["https://live.cdnvideo.ru/tvr/playlist.m3u8"])
check("vod news hls excluded", scan.extract_streams("https://trm.md/img/pages/2022/8/22/news/hls/index.m3u8", "https://trm.md/", ["trm.md"]) == [])
# workflow добавляет только data.json и playlist.m3u: робот сам ставит
# playlist.m3u8 в коммит, иначе git pull --rebase падает с кодом 128
_calls = []
check("stage outputs on github actions", scan.stage_outputs(env={"GITHUB_ACTIONS": "true"}, runner=lambda *a, **k: _calls.append((a, k))) is True
      and _calls and _calls[0][0][0][-3:] == ["data.json", "playlist.m3u", "playlist.m3u8"] and _calls[0][1].get("check") is True)
_calls.clear()
check("no staging locally", scan.stage_outputs(env={}, runner=lambda *a, **k: _calls.append((a, k))) is False and _calls == [])
import subprocess as _sp, tempfile as _tf
with _tf.TemporaryDirectory() as _td:
    _repo = Path(_td); _sub = _repo / "iptv-scanner"; _sub.mkdir()
    for _f in scan.OUTPUT_FILES: (_sub / _f).write_text("old\n", encoding="utf-8")
    _sp.run(["git", "-C", str(_repo), "init", "-q"], check=True)
    _sp.run(["git", "-C", str(_repo), "add", "-A"], check=True)
    _sp.run(["git", "-C", str(_repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], check=True)
    for _f in scan.OUTPUT_FILES: (_sub / _f).write_text("new\n", encoding="utf-8")
    _old_here = scan.HERE; scan.HERE = _sub
    try: scan.stage_outputs(env={"GITHUB_ACTIONS": "true"})
    finally: scan.HERE = _old_here
    # шаг workflow как есть: add только двух файлов, commit, pull --rebase
    _sp.run(["git", "-C", str(_repo), "add", "iptv-scanner/data.json", "iptv-scanner/playlist.m3u"], check=True)
    _sp.run(["git", "-C", str(_repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "daily"], check=True)
    _porcelain = _sp.run(["git", "-C", str(_repo), "status", "--porcelain"], capture_output=True, text=True).stdout
    check("workflow git step clean after staging", _porcelain == "")
# Jurnal TV: сохранённый ?token=... в плейлисте дал ERROR_SOURCE в плеере.
# Токены и подписи не сохраняем: адрес проверяем без токена, мёртвый без
# токена удаляем, канал честно уходит на официальный сайт.
check("jurnal token stripped on extract", scan.extract_streams(
    'src="https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8?token=abc123"',
    "https://www.jurnaltv.md/live", ["jurnaltv.md"]) == ["https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8"])
check("signed e/s stripped, normal params kept",
      scan.strip_token_params("https://www.m24.ru/trans/air/pl.m3u8?e=1798668000&s=abc") == "https://www.m24.ru/trans/air/pl.m3u8"
      and scan.strip_token_params("https://cdn2.ntv.ru/vitrina/index.m3u8?filter.tracks=v1v2v3v4") == "https://cdn2.ntv.ru/vitrina/index.m3u8?filter.tracks=v1v2v3v4")
check("token rotation same dedup key",
      scan.normalize_stream("https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8?token=aaa")
      == scan.normalize_stream("https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8?token=bbb"))
check("token in path rejected", scan.extract_streams(
    "https://live.cdn.jurnaltv.md/token/abc/JurnalTV_HD/index.m3u8",
    "https://www.jurnaltv.md/live", ["jurnaltv.md"]) == [])
_checked = []
_jurnal = scan.scan_channel(
    {"name": "Jurnal TV", "country": "Молдова", "category": "Развлекательные", "ads": "средне",
     "site": "https://www.jurnaltv.md/", "watch": "https://www.jurnaltv.md/live", "domains": ["jurnaltv.md"]},
    fetch_fn=lambda u: (200, 'src="https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8?token=abc123"'),
    check_fn=lambda u: _checked.append(u) or False)  # без токена не отвечает = мёртвый
check("stream checked without token", _checked and all("token=" not in u for u in _checked))
check("token-only stream removed as dead", _jurnal["streams"] == [] and _jurnal["status"] == "смотреть на официальном сайте")
_pl_token, _ = scan.build_playlist(
    [{"name": "Jurnal TV", "country": "Молдова", "category": "Развлекательные",
      "streams": [{"url": "https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8?token=abc123", "alive": True}]}], "2026-12-30")
check("playlist never contains token", "token=" not in _pl_token and "abc123" not in _pl_token)
check("dedup strips stored token", scan.dedup_global(
    [{"name": "J", "status": "поток найден на официальном сайте",
      "streams": [{"url": "https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8?token=abc123", "alive": True}]}]
    )[0]["streams"][0]["url"] == "https://live.cdn.jurnaltv.md/JurnalTV_HD/index.m3u8")
check("page strips token in browser playlist", "cleanStreamUrl" in page and "токены" in page)
for _f in ("data.json", "playlist.m3u", "playlist.m3u8"):
    _txt = (Path(__file__).parent / _f).read_text(encoding="utf-8")
    check(f"no token saved in {_f}", "token=" not in _txt)

# TV8 (https://tv8.md/live): поток в коде страницы эфира мог лежать на
# незнакомом CDN/плеере, и старый белый список его отрезал. Теперь робот
# читает iframe-плеер и скрипт плеера на незнакомом хосте, API-конфиг без
# .json и поток на известном CDN; токен по-прежнему не сохраняется.
check("tv8 in sources with live page", any(c["name"] == "TV8" and c["watch"] == "https://tv8.md/live" and c["domains"] == ["tv8.md"] for c in src["channels"]))
check("stream on known cdn from official code", scan.extract_streams(
    'src="https://tv8.b-cdn.net/live/index.m3u8?token=abc123"',
    "https://tv8.md/live", ["tv8.md"]) == ["https://tv8.b-cdn.net/live/index.m3u8"])
check("relative stream without leading slash", scan.extract_streams(
    'data-hls="hls/live/index.m3u8"', "https://tv8.md/live", ["tv8.md"]) == ["https://tv8.md/hls/live/index.m3u8"])
check("unicode-escaped stream in player config", scan.extract_streams(
    r'cfg="https\u003a\u002f\u002flive.tv8.md\u002findex.m3u8"',
    "https://tv8.md/live", ["tv8.md"]) == ["https://live.tv8.md/index.m3u8"])
check("iframe player unknown host kept, social skipped",
      scan.iframe_urls('<iframe src="https://player.unknown-cdn.example/embed/live"></iframe><iframe src="https://www.facebook.com/plugins/video.php"></iframe><iframe src="https://evil.example/x"></iframe>',
                       "https://tv8.md/live", ["tv8.md"]) == ["https://player.unknown-cdn.example/embed/live"])
check("player script unknown cdn kept", scan.script_urls(
    '<script src="https://cdn.unknown.example/player.min.js"></script><script src="https://evil.example/x.js"></script>',
    "https://tv8.md/live", ["tv8.md"]) == ["https://cdn.unknown.example/player.min.js"])
check("api live config without json", scan.json_urls(
    'fetch("/api/live");fetch("https://evil.example/api/live")',
    "https://tv8.md/live", ["tv8.md"]) == ["https://tv8.md/api/live"])
_tv8_pages = {
    "https://tv8.md/live": (200, '<iframe src="https://player.unknown-cdn.example/embed/live"></iframe>'),
    "https://tv8.md/": (200, '<a href="/live">live</a>'),
    "https://player.unknown-cdn.example/embed/live": (200, '<script src="https://cdn.unknown.example/player.min.js"></script>'),
    "https://cdn.unknown.example/player.min.js": (200, 'fetch("https://tv8.md/api/live")'),
    "https://tv8.md/api/live": (200, '{"hls":"https://tv8.b-cdn.net/live/index.m3u8?token=abc123"}'),
}
_tv8_checked = []
_tv8 = scan.scan_channel({"name": "TV8", "country": "Молдова", "category": "Познавательные", "ads": "средне",
    "site": "https://tv8.md/", "watch": "https://tv8.md/live", "domains": ["tv8.md"]},
    fetch_fn=lambda u: _tv8_pages[u], check_fn=lambda u: _tv8_checked.append(u) or True)
check("tv8 chain live-iframe-script-api-cdn stream", [s["url"] for s in _tv8["streams"]] == ["https://tv8.b-cdn.net/live/index.m3u8"])
check("tv8 stream checked without token", _tv8_checked and all("token=" not in u for u in _tv8_checked))
print(f"\n{'ALL PASS' if not fails else 'FAILURES: ' + str(fails)}")
sys.exit(1 if fails else 0)
