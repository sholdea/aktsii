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

html = 'x https://www.tvrplus.ro/live/cultural.m3u8 y https://googleads.g.doubleclick.net/ad.m3u8 z'
streams = scan.extract_streams(html, "https://www.tvrplus.ro/", ["tvrplus.ro"])
check("official stream kept, ad stream rejected", streams == ["https://www.tvrplus.ro/live/cultural.m3u8"])
check("unknown cdn trusted by provenance", scan.extract_streams(
    'src="https://stream.unknown-cdn.example/live/index.m3u8"',
    "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://stream.unknown-cdn.example/live/index.m3u8"])
check("dash mpd extracted", scan.extract_streams(
    'src="https://stream.unknown-cdn.example/live/manifest.mpd"',
    "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://stream.unknown-cdn.example/live/manifest.mpd"])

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
check("no workflow/repo link for visitors", "workflow" not in page and "github.com" not in page)
check("neutral title", "<title>Медиатека</title>" in page and "IPTV" not in page.split("</title>")[0])
check("escaped stream in code", scan.extract_streams(r'url:"https:\/\/www.tvrplus.ro\/live.m3u8"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/live.m3u8"])
check("vod mp4 excluded", scan.extract_streams("https://cdn.tvzvezda.ru/v.mp4/index.m3u8", "https://tvzvezda.ru/", ["tvzvezda.ru"]) == [])
check("script urls official only", scan.script_urls('<script src="/app.js"></script><script src="https://evil.example/x.js"></script>', "https://www.tvr.ro/", ["tvr.ro"]) == ["https://www.tvr.ro/app.js"])
check("grouped by country", "lastCountry" in page and "<h2>" in page)
check("filters", all(x in page for x in ["countrySel", "langSel", "catSel", "adsSel", "search"]))
check("channels>=110 expanded (118 after EU ban removed 9)", len(src["channels"]) >= 110)
keys = [(c["country"], c["name"].strip().lower()) for c in src["channels"]]
check("no duplicate channels", len(keys) == len(set(keys)))
check("relative stream", scan.extract_streams('src="/live/index.m3u8"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/live/index.m3u8"])
check("protocol-relative cdn in official code", scan.extract_streams('source=//live-otronline.cdnvideo.ru/otr/playlist.m3u8', "https://otr-online.ru/online/", ["otr-online.ru"]) == ["https://live-otronline.cdnvideo.ru/otr/playlist.m3u8"])
check("unknown cdn in official code accepted, analytics rejected", scan.extract_streams(
    'https://unknown-cdn.example/x.m3u8 https://www.google-analytics.com/collect.m3u8',
    "https://otr-online.ru/", ["otr-online.ru"]) == ["https://unknown-cdn.example/x.m3u8"])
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
check("new badge on page", "🆕 NEW" in page and "tag-new" in page and "за последние 5 дней" in page)
pl_items=[{"name":"A","country":"Россия","category":"Культура","streams":[{"url":"https://a.ru/1.m3u8","alive":True},{"url":"https://a.ru/2.m3u8","alive":True}]},
{"name":"B","country":"Молдова","category":"Кино и сериалы","streams":[]},
{"name":"C","country":"Румыния","category":"Культура","streams":[{"url":"https://c.ro/x.m3u8","alive":False}]}]
pl_text,pl_n=scan.build_playlist(pl_items,"2026-12-30")
check("playlist only alive streams", pl_n==2 and "https://a.ru/1.m3u8" in pl_text and "c.ro" not in pl_text)
check("playlist honest header counts", "Каналов всего: 3" in pl_text and "с потоком для плеера: 1" in pl_text)
check("playlist stream numbering", "A (поток 1)" in pl_text and "A (поток 2)" in pl_text)
check("universal playlist main link and robot file", "Универсальный плейлист для OTTPlayer, Smart TV и VLC" in page
      and "https://sholdea.github.io/aktsii/media-list/playlist.m3u" in page
      and "playlist.m3u8" in (Path(__file__).parent/"scan.py").read_text(encoding="utf-8"))
check("page playlist honest label", "только живые потоки" in page and 'id="btnAll"' in page and "нет потока для плеера" in page)
check("url-encoded stream in player code", scan.extract_streams('hls:"https%3A%2F%2Fwww.tvrplus.ro%2Flive.m3u8"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/live.m3u8"])
import base64 as _b64
_blob = _b64.b64encode(b'{"file":"https://www.tvrplus.ro/deep.m3u8"}').decode()
check("base64 stream in player config", scan.extract_streams(f'cfg="{_blob}"', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/deep.m3u8"])
check("player file param extracted", scan.extract_streams('https://www.tvrplus.ro/player.html?file=https://www.tvrplus.ro/x.m3u8', "https://www.tvrplus.ro/", ["tvrplus.ro"]) == ["https://www.tvrplus.ro/x.m3u8"])
check("data-src iframe player", scan.iframe_urls('<iframe data-src="https://player.mediavitrina.ru/x"></iframe>', "https://ren.tv/live", ["ren.tv"]) == ["https://player.mediavitrina.ru/x"])
check("live links same site only", scan.live_link_urls('<a href="/live">a</a><a href="https://evil.example/live">b</a><a href="/news">c</a>', "https://www.tvr.ro/", ["tvr.ro"]) == ["https://www.tvr.ro/live"])
check("json config urls by provenance, analytics skipped", scan.json_urls(
    'fetch("/player/config.json");fetch("https://cdn.unknown.example/player/config.json");fetch("https://www.googletagmanager.com/gtm.json")',
    "https://www.tvr.ro/", ["tvr.ro"]) == ["https://www.tvr.ro/player/config.json", "https://cdn.unknown.example/player/config.json"])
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
_existing_outputs = [f for f in scan.OUTPUT_FILES if (scan.HERE / f).exists()]
check("stage outputs on github actions", scan.stage_outputs(env={"GITHUB_ACTIONS": "true"}, runner=lambda *a, **k: _calls.append((a, k))) is True
      and _calls and _calls[0][0][0][-len(_existing_outputs):] == _existing_outputs and _calls[0][1].get("check") is True
      and "deep-data.json" in scan.OUTPUT_FILES)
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

# --- техника 30.12: доверие происхождению, DASH, Referer для VLC, диагностика ---
_stats = {}
scan.extract_streams('https://a.unknown.example/live.m3u8 https://googleads.g.doubleclick.net/ad.m3u8 https://www.tvr.ro/vod/x.m3u8',
                     "https://www.tvr.ro/live", ["tvr.ro"], stats=_stats)
check("extract stats reasons", _stats.get("candidates") == 3 and _stats.get("accepted") == 1
      and _stats.get("rejected_ad") == 1 and _stats.get("rejected_vod") == 1)
_pl_ref, _ = scan.build_playlist(
    [{"name": "R", "country": "Молдова", "category": "Культура",
      "streams": [{"url": "https://cdn.unknown.example/live.m3u8", "alive": True,
                   "referer": "https://tv8.md/live", "user_agent": scan.BROWSER_UA}]}], "2026-12-30")
check("playlist vlcopt referer and ua", "#EXTVLCOPT:http-referrer=https://tv8.md/live" in _pl_ref
      and "#EXTVLCOPT:http-user-agent=" in _pl_ref
      and _pl_ref.index("#EXTVLCOPT:http-referrer") < _pl_ref.index("https://cdn.unknown.example/live.m3u8"))
check("browser headers not bot ua", "Chrome" in scan.UA["User-Agent"] and "official-channel-check" not in scan.UA["User-Agent"]
      and "ro" in scan.UA["Accept-Language"])
check("page mentions referer vlc extra", "Referer" in page and "playlist-vlc.m3u" in page)
# проверка потока: VLC без Referer получает 403, с Referer официального сайта жив
_orig_get = scan._get
def _fake_get(url, headers, timeout, limit=65536, range_bytes=None):
    if url.endswith(".ts"):
        return 206, b"\x47" * 100
    if "Referer" not in headers:
        raise scan.urllib.error.HTTPError(url, 403, "forbidden", None, None)
    return 200, b"#EXTM3U\n#EXT-X-TARGETDURATION:6\nseg1.ts\n"
scan._get = _fake_get
try:
    _det = scan.check_stream_detail("https://cdn.unknown.example/live.m3u8", referer="https://tv8.md/live")
finally:
    scan._get = _orig_get
check("check detects referer needed", _det["ok"] and _det["referer"] == "https://tv8.md/live" and _det["user_agent"] is None)
# манифест жив, сегмент 403: поток мёртв для VLC, не кладём в плейлист
def _fake_get_seg403(url, headers, timeout, limit=65536, range_bytes=None):
    if url.endswith(".ts"):
        raise scan.urllib.error.HTTPError(url, 403, "forbidden", None, None)
    return 200, b"#EXTM3U\nseg1.ts\n"
scan._get = _fake_get_seg403
try:
    _det2 = scan.check_stream_detail("https://cdn.unknown.example/live.m3u8", referer="https://tv8.md/live")
finally:
    scan._get = _orig_get
check("segment 403 stream dead", not _det2["ok"] and "403" in _det2["detail"])
# DASH: манифест + первый сегмент
def _fake_get_dash(url, headers, timeout, limit=65536, range_bytes=None):
    if url.endswith(".mpd"):
        return 200, b'<?xml version="1.0"?><MPD><Period><AdaptationSet><SegmentList><SegmentURL media="seg1.m4s"/></SegmentList></AdaptationSet></Period></MPD>'
    return 206, b"\x00" * 50
scan._get = _fake_get_dash
try:
    _det3 = scan.check_stream_detail("https://cdn.unknown.example/live/manifest.mpd")
finally:
    scan._get = _orig_get
check("dash manifest and segment ok", _det3["ok"] and _det3["detail"] == "segment_ok")
# диагностика канала без потока: JS-плеер и геоблок 403 различаются
_nojs = scan.scan_channel(ch, fetch_fn=lambda u: (200, "<html>player</html>"), check_fn=lambda u: True)
check("reason js player", "JS/API" in _nojs["reason"] and _nojs["debug"]["candidates"] == 0)
_orig_detail = scan.check_stream_detail
scan.check_stream_detail = lambda url, timeout=10, referer=None: {"ok": False, "status": 403, "detail": "http_403", "referer": None, "user_agent": None}
try:
    _geo = scan.scan_channel(ch, fetch_fn=lambda u: (200, html))
finally:
    scan.check_stream_detail = _orig_detail
check("reason geoblock 403", "403" in _geo["reason"] and _geo["debug"]["dead"].get("http_403"))
# большой скрипт: адрес потока в хвосте после 1.5 МБ не теряется при fetch
import io as _io
_big = (b"x" * 2_000_000) + b' https://www.tvrplus.ro/live/tail.m3u8'
class _Resp:
    status = 200
    def read(self, n=-1): return _big[:n] if n and n > 0 else _big
    def __enter__(self): return self
    def __exit__(self, *a): return False
_orig_urlopen = scan.urllib.request.urlopen
scan.urllib.request.urlopen = lambda req, timeout=12: _Resp()
try:
    _st, _txt = scan.fetch("https://www.tvrplus.ro/big.js")
finally:
    scan.urllib.request.urlopen = _orig_urlopen
check("fetch keeps tail of big script", "tail.m3u8" in _txt)

# --- OTTPlayer / Smart TV: ТВ-версия без VLC-опций, только HLS, один поток ---
_tv_items = [
    {"name": "TV8", "country": "Молдова", "category": "Познавательные", "logo": "https://tv8.md/logo.png",
     "streams": [{"url": "https://cdn.example/live.m3u8", "alive": True, "format": "hls"},
                 {"url": "https://cdn.example/live2.m3u8", "alive": True, "format": "hls"}]},
    {"name": "RefChan", "country": "Россия", "category": "Культура",
     "streams": [{"url": "https://cdn.example/ref.m3u8", "alive": True, "format": "hls", "referer": "https://x.ru/live"}]},
    {"name": "DashChan", "country": "Румыния", "category": "Кино и сериалы",
     "streams": [{"url": "https://cdn.example/manifest.mpd", "alive": True, "format": "dash"}]},
]
_tv_text, _tv_n = scan.build_playlist(_tv_items, "2026-12-30", variant="tv")
check("tv playlist one hls per channel no vlcopt", _tv_n == 1 and "live.m3u8" in _tv_text
      and "live2.m3u8" not in _tv_text and "ref.m3u8" not in _tv_text
      and "manifest.mpd" not in _tv_text and "#EXTVLCOPT" not in _tv_text)
check("tv playlist tvg attrs and group", 'tvg-id="moldova-tv8"' in _tv_text and 'tvg-name="TV8"' in _tv_text
      and 'tvg-logo="https://tv8.md/logo.png"' in _tv_text and 'group-title="Молдова · Познавательные"' in _tv_text)
_vlc_text, _vlc_n = scan.build_playlist(_tv_items, "2026-12-30", variant="vlc")
check("vlc playlist keeps dash and referer streams", _vlc_n == 4 and ".mpd" in _vlc_text
      and "#EXTVLCOPT:http-referrer=https://x.ru/live" in _vlc_text)
check("logo from official site only", scan.extract_logo(
    '<meta property="og:image" content="/logo.png">', "https://tv8.md/live", ["tv8.md"]) == "https://tv8.md/logo.png"
    and scan.extract_logo('<meta property="og:image" content="https://evil.example/logo.png">',
                          "https://tv8.md/live", ["tv8.md"]) is None)
check("tvg id cyrillic transliterated", scan.tvg_id("Россия", "Звезда") == "rossiya-zvezda")
check("page universal button copy and vlc extra", "btnCopyTv" in page and "playlist-vlc.m3u" in page
      and "как URL плейлиста" in page and page.count("Универсальный плейлист") >= 1)
check("output files include tv and vlc playlists", "playlist-tv.m3u" in scan.OUTPUT_FILES
      and "playlist-vlc.m3u" in scan.OUTPUT_FILES)

_shared = [
    {"name": "Беларусь 1", "country": "Беларусь", "status": "поток найден на официальном сайте",
     "streams": [{"url": "https://ngtrk.example/belarus24/playlist.m3u8", "alive": True}]},
    {"name": "Беларусь 24", "country": "Беларусь", "status": "поток найден на официальном сайте",
     "streams": [{"url": "https://ngtrk.example/belarus24/playlist.m3u8", "alive": True}]},
]
_ded = scan.dedup_global(_shared)
check("shared stream goes to matching channel", _ded[0]["streams"] == [] and len(_ded[1]["streams"]) == 1)

# Запрет ЕС: санкционные каналы не добавляются никогда
_banned = ["НТВ", "Россия 1", "Россия 24", "Первый канал", "Первый канал Евразия",
           "РЕН ТВ", "Звезда", "Спас", "ТВ Центр"]
check("eu banned names absent in sources",
      not ({c["name"] for c in src["channels"]} & set(_banned)))
check("is_eu_banned by name", all(scan.is_eu_banned({"name": n}) for n in _banned))
check("is_eu_banned by domain", scan.is_eu_banned({"name": "X", "site": "https://www.ntv.ru/"}))
check("not banned: Россия К, МИР, ОТР",
      not any(scan.is_eu_banned({"name": n}) for n in ["Россия К (Культура)", "МИР", "ОТР"]))
_fake = [{"name": "НТВ", "country": "Россия", "category": "Кино и сериалы",
          "streams": [{"url": "https://example.com/ntv.m3u8", "alive": True}]}]
check("banned excluded from playlist", scan.build_playlist(_fake, variant="tv")[1] == 0
      and scan.build_playlist(_fake, variant="vlc")[1] == 0)
check("long stream links wrap on phone", "overflow-wrap:anywhere" in page)

# NEW: зелёный статус находок за последние 5 дней, граница 5/6
from datetime import date as _date
_today = _date(2027, 1, 10)
_prev = {scan.normalize_stream("https://a.ru/5d.m3u8"): "2027-01-05",
         scan.normalize_stream("https://a.ru/6d.m3u8"): "2027-01-04",
         scan.normalize_stream("https://a.ru/old.m3u8"): None}
_m = scan.mark_new([{"streams": [{"url": "https://a.ru/5d.m3u8"},
                                 {"url": "https://a.ru/6d.m3u8"},
                                 {"url": "https://a.ru/old.m3u8"},
                                 {"url": "https://a.ru/today.m3u8"}]}], _prev, today=_today)
_st = _m[0]["streams"]
check("NEW граница 5 дней ещё новый", _st[0]["new"] is True and _st[0]["first_seen"] == "2027-01-05")
check("NEW граница 6 дней уже не новый", _st[1]["new"] is False)
check("NEW старый поток без даты не становится новым", _st[2]["new"] is False)
check("NEW сегодняшняя находка новая с датой", _st[3]["new"] is True and _st[3]["first_seen"] == "2027-01-10")
check("no iptv-scanner links", "iptv-scanner" not in page)
check("external playlists explained without links",
      "Готовые чужие плейлисты" in page and "iptv-org.github.io" not in page
      and "Free-TV" not in page)
print(f"\n{'ALL PASS' if not fails else 'FAILURES: ' + str(fails)}")
sys.exit(1 if fails else 0)
