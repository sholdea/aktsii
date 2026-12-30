#!/usr/bin/env python3
"""IPTV-сканер официальных бесплатных каналов MD/RO/RU.
Ищет .m3u8 только в коде официальных сайтов каналов из sources.json:
страницы эфира, скрипты сайта, официальные iframe-плееры, относительные
адреса и адреса на CDN, которые сам канал вставил в свой сайт.
Пиратские пакеты и чужие сайты не сканируются. Дубликатов адресов нет.
Работает на GitHub без Muse и без токенов."""
import json, re, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urljoin, parse_qsl, urlencode

HERE = Path(__file__).parent
UA = {"User-Agent": "Mozilla/5.0 (compatible; official-channel-check/1.0)"}
# абсолютные, протокол-относительные (//host/...) и относительные (/path/...) адреса
M3U8 = re.compile(r"""(?:https?:)?//[^\s"'<>\\]+?\.m3u8(?:\?[^\s"'<>\\]*)?|(?<=["'(=])/[^\s"'<>\\]+?\.m3u8(?:\?[^\s"'<>\\]*)?""", re.I)
ADS_ORDER = {"мало рекламы": 0, "средне": 1, "много рекламы": 2}
CAT_ORDER = {"Культура": 0, "Познавательные": 1, "Кино и сериалы": 2, "Развлекательные": 3}
# CDN и плееры, которые официальные каналы сами вставляют в свой сайт.
# Адрес с такого домена принимается только если найден в коде официального
# сайта канала, а не на чужой странице.
CDN_SUFFIXES = (
    "mediacdn.ru", "cdnvideo.ru", "bonus-tv.ru", "webcaramba.com",
    "clients-cdnnow.ru", "cdnnow.ru", "akamaized.net", "cloudfront.net",
    "fastly.net", "gcdn.co", "mediavitrina.ru", "vgtrk.com", "smotrim.ru",
    "rutube.ru", "yandex.net", "cdn.yandex.net",
)
PLAYER_SUFFIXES = CDN_SUFFIXES + ("youtube.com", "youtube-nocookie.com")
VOD_MARKERS = (".mp4/", "/vod/", "/archive/", "/clips/")

def host_ok(url, domains):
    h = (urlparse(url).hostname or "").lower()
    return any(h == d or h.endswith("." + d) for d in domains)

def cdn_ok(url):
    return host_ok(url, CDN_SUFFIXES)

def normalize_stream(url):
    """Ключ для дедупликации: один адрес потока — один раз, без utm-мусора."""
    p = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(p.query) if not k.startswith("utm_")]
    return f"https://{(p.hostname or '').lower()}{p.path}" + (("?" + urlencode(sorted(q))) if q else "")

def fetch(url, timeout=10):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(600_000).decode("utf-8", "ignore")

def clean_text(html):
    return (html or "").replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/").replace("&amp;", "&")

def extract_streams(html, base, domains):
    text = clean_text(html)
    out, seen = [], set()
    for m in M3U8.findall(text):
        u = urljoin(base, m.rstrip(").,;"))
        # плеерная ссылка вида player.html?...&source=//cdn/.../playlist.m3u8:
        # берём сам поток из source=, а не страницу плеера
        if ".html" in u.lower() and "source=" in u:
            inner = u.split("source=", 1)[1]
            u = urljoin(base, inner)
        if ".html" in urlparse(u).path.lower():
            continue
        if any(v in u.lower() for v in VOD_MARKERS):  # видео по запросу, не прямой эфир
            continue
        if re.search(r"/b/c/\d+\.m3u8", u):  # клипы по запросу, не эфир
            continue
        # поток либо на домене канала, либо на CDN из кода официального сайта
        if not (host_ok(u, domains) or cdn_ok(u)):
            continue
        key = normalize_stream(u)
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out[:3]

SCRIPT = re.compile(r"""<script[^>]+src=["']([^"']+)["']""", re.I)
def script_urls(html, base, domains, limit=8):
    out = []
    for src in SCRIPT.findall(html or ""):
        u = urljoin(base, src)
        if host_ok(u, domains) and u not in out:
            out.append(u)
    return out[:limit]

IFRAME = re.compile(r"""<iframe[^>]+src=["']([^"']+)["']""", re.I)
def iframe_urls(html, base, domains, limit=4):
    """Официальные плееры, встроенные каналом: свой домен или известный плеер."""
    out = []
    for src in IFRAME.findall(clean_text(html)):
        u = urljoin(base, src)
        if (host_ok(u, domains) or host_ok(u, PLAYER_SUFFIXES)) and u not in out:
            if "googletagmanager" in u or "doubleclick" in u:
                continue
            out.append(u)
    return out[:limit]

def check_stream(url, timeout=10, referer=None):
    try:
        headers = dict(UA)
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            head = r.read(4096).decode("utf-8", "ignore")
            return r.status == 200 and "#EXTM3U" in head
    except Exception:
        return False

def scan_channel(ch, fetch_fn=fetch, check_fn=check_stream):
    item = dict(ch)
    item.pop("domains", None)
    item.pop("pages", None)
    streams, errors = [], []

    def add(found):
        keys = {normalize_stream(s) for s in streams}
        for s in found:
            if normalize_stream(s) not in keys:
                streams.append(s)
                keys.add(normalize_stream(s))

    def scan_page(page, depth=0):
        try:
            status, html = fetch_fn(page)
        except Exception as e:
            if depth == 0:
                errors.append(f"{page}: {type(e).__name__}")
            return
        if status != 200:
            return
        add(extract_streams(html, page, ch["domains"]))
        # адреса потоков часто лежат в коде скриптов официального сайта
        for js in script_urls(html, page, ch["domains"]):
            try:
                st2, code = fetch_fn(js)
                if st2 == 200:
                    add(extract_streams(code, js, ch["domains"]))
            except Exception:
                pass
        # и в официальных iframe-плеерах, встроенных каналом (один уровень)
        if depth == 0:
            for frame in iframe_urls(html, page, ch["domains"]):
                scan_page(frame, depth=1)

    pages = list(dict.fromkeys([ch.get("watch"), ch.get("site")] + list(ch.get("pages") or [])))
    for page in pages[:3]:
        if page:
            scan_page(page)
    def alive(s):
        try:
            return bool(check_fn(s, referer=ch.get("watch")))
        except TypeError:
            return bool(check_fn(s))
    # мёртвые потоки сканер удаляет сам: остаются только ответившие
    item["streams"] = [{"url": s, "alive": True} for s in streams[:3] if alive(s)]
    item["status"] = "поток найден на официальном сайте" if item["streams"] else "смотреть на официальном сайте"
    item["errors"] = errors
    return item

def dedup_global(items):
    """Один адрес потока во всём списке только один раз, без дубликатов."""
    seen = set()
    for i in items:
        uniq = []
        for s in i["streams"]:
            key = normalize_stream(s["url"])
            if key not in seen:
                seen.add(key)
                uniq.append(s)
        i["streams"] = uniq
        if not uniq and i["status"] == "поток найден на официальном сайте":
            i["status"] = "смотреть на официальном сайте"
    return items

def previous_stream_keys():
    """Адреса потоков из прошлого data.json, чтобы пометить новые."""
    try:
        prev = json.loads((HERE / "data.json").read_text(encoding="utf-8"))
        return {normalize_stream(s["url"]) for c in prev.get("channels", []) for s in c.get("streams", [])}
    except Exception:
        return set()

def mark_new(items, prev_keys):
    """Галочка new у потоков, которых не было в прошлом скане."""
    for i in items:
        for s in i["streams"]:
            s["new"] = normalize_stream(s["url"]) not in prev_keys
    return items

def build_playlist(items, updated=""):
    """Плейлист .m3u: только живые потоки. Каналы без потока в .m3u положить
    нельзя: плеер ждёт адрес потока, адрес сайта канала он не проиграет.
    Полный список всех каналов с пометкой «нет потока» даёт кнопка на странице."""
    total = len(items)
    with_stream = sum(1 for i in items if any(s.get("alive") for s in i["streams"]))
    lines = ["#EXTM3U",
             f"# Только живые потоки официальных каналов. Каналов всего: {total}, с потоком для плеера: {with_stream}.",
             "# Остальные каналы поток наружу не отдают: их смотреть на официальном сайте, полный список кнопкой на странице сканера.",
             f"# Обновлено роботом: {updated}"]
    seen_url, n = set(), 0
    for i in items:
        alive = [s for s in i["streams"] if s.get("alive") and normalize_stream(s["url"]) not in seen_url]
        for k, s in enumerate(alive, 1):
            seen_url.add(normalize_stream(s["url"]))
            name = i["name"] if len(alive) == 1 else f'{i["name"]} (поток {k})'
            lines.append(f'#EXTINF:-1 group-title="{i["country"]} · {i["category"]}",{name}')
            lines.append(s["url"])
            n += 1
    return "\n".join(lines) + "\n", n


def main():
    src = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    # каналы без дубликатов: страна + название один раз
    channels, seen_ch = [], set()
    for ch in src["channels"]:
        key = (ch["country"], ch["name"].strip().lower())
        if key not in seen_ch:
            seen_ch.add(key)
            channels.append(ch)
    with ThreadPoolExecutor(max_workers=8) as ex:
        items = list(ex.map(scan_channel, channels))
    COUNTRY_ORDER = {"Молдова": 0, "Румыния": 1, "Россия": 2}
    items.sort(key=lambda x: (COUNTRY_ORDER.get(x["country"], 9), ADS_ORDER.get(x["ads"], 9), CAT_ORDER.get(x["category"], 9), x["name"]))
    items = mark_new(dedup_global(items), previous_stream_keys())
    data = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "note": "Только официальные бесплатные каналы. Потоки ищутся в коде официальных сайтов каналов: страницы эфира, скрипты, официальные iframe-плееры и CDN, которые канал сам вставил в свой сайт. Пиратские адреса не собираются, дубликатов адресов нет. Часть каналов может быть недоступна из Германии по правам (геоблок) — тогда честно смотреть на официальном сайте.",
            "count": len(items),
            "with_stream": sum(1 for i in items if i["streams"]),
            "channels": items}
    (HERE / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    text, n = build_playlist(items, data["updated"])
    (HERE / "playlist.m3u").write_text(text, encoding="utf-8")
    (HERE / "playlist.m3u8").write_text(text, encoding="utf-8")
    print(f"channels={len(items)} with_stream={data['with_stream']} playlist={n}")

if __name__ == "__main__":
    main()
