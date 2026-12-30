#!/usr/bin/env python3
"""IPTV-сканер официальных бесплатных каналов: Молдова, Румыния,
Беларусь, Россия и другие страны, вещающие на русском и румынском.
Сортировка по странам.
Ищет .m3u8 только в коде официальных сайтов каналов из sources.json:
страницы эфира, скрипты сайта, официальные iframe-плееры, относительные
адреса и адреса на CDN, которые сам канал вставил в свой сайт.
Пиратские пакеты и чужие сайты не сканируются. Дубликатов адресов нет.
Временные токены и подписи в адресах потоков не сохраняются: адрес
проверяется без токена, не отвечает без него — поток удаляется как
мёртвый, канал смотреть на официальном сайте (случай Jurnal TV:
сохранённый token в плейлисте дал ERROR_SOURCE в плеере).
Работает на GitHub без Muse и без токенов."""
import base64, json, os, re, subprocess, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urljoin, parse_qsl, urlencode, unquote

HERE = Path(__file__).parent
UA = {"User-Agent": "Mozilla/5.0 (compatible; official-channel-check/1.0)"}
# абсолютные, протокол-относительные (//host/...) и относительные (/path/...) адреса
M3U8 = re.compile(r"""(?:https?:)?//[^\s"'<>\\]+?\.m3u8(?:\?[^\s"'<>\\]*)?|(?<=["'(=])/[^\s"'<>\\]+?\.m3u8(?:\?[^\s"'<>\\]*)?|(?<=["'])[\w.-]+(?:/[\w.-]+)+\.m3u8(?:\?[^\s"'<>\\]*)?""", re.I)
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
    # известные CDN/плеерные инфраструктуры, которые официальные каналы
    # вставляют в свой сайт (случай TV8: поток мог лежать не на tv8.md,
    # а на таком CDN, и старый белый список его отрезал)
    "b-cdn.net", "bunnycdn.com", "cdn77.org", "keycdn.com", "mux.com",
    "live-video.net", "jwpcdn.com", "jwplayer.com", "brightcove.com",
    "brightcove.net", "kaltura.com", "akamaihd.net", "edgekey.net",
    "edgesuite.net", "llnwd.net", "streamlock.net", "wowza.com",
    "cloudflarestream.com", "videodelivery.net", "dmcdn.net",
    "vimeocdn.com", "ttvnw.net", "mncdn.com",
)
PLAYER_SUFFIXES = CDN_SUFFIXES + ("youtube.com", "youtube-nocookie.com", "dailymotion.com", "vimeo.com", "twitch.tv")
# чужие вставки, которые плеером эфира не являются
EMBED_SKIP = ("googletagmanager", "doubleclick", "google-analytics", "facebook.", "instagram.", "twitter.", "//x.com/", "tiktok.", "recaptcha", "disqus", "yandex.metrika", "mc.yandex", "hotjar")
PLAYER_WORDS = re.compile(r"player|live|embed|stream|hls|video|watch|efir|direct", re.I)
VOD_MARKERS = (".mp4/", "/vod/", "/archive/", "/clips/", "/img/", "/uploads/", "/wp-content/uploads/")

def host_ok(url, domains):
    h = (urlparse(url).hostname or "").lower()
    return any(h == d or h.endswith("." + d) for d in domains)

def cdn_ok(url):
    return host_ok(url, CDN_SUFFIXES)

# Временные токены и подписи в адресе потока: такой адрес быстро протухает
# или привязан к сессии/IP, в плеере потом ERROR_SOURCE (Jurnal TV).
# Токены не сохраняем никогда: вырезаем до проверки и до записи в данные.
TOKEN_PARAMS = {
    "token", "access_token", "auth", "auth_token", "authorization",
    "signature", "sig", "sign", "hash", "key", "secret", "session",
    "sessionid", "sid", "expires", "expire", "exp", "expiry",
    "hdnea", "hdntl", "wmsauthsign", "acl",
    # подписанные адреса вида ?e=<срок>&s=<подпись> (Москва 24)
    "e", "s",
}
def is_token_param(name):
    n = (name or "").lower()
    return n in TOKEN_PARAMS or "token" in n or "signature" in n or "secret" in n

def strip_token_params(url):
    """Адрес потока без токенов и подписей; обычные параметры сохраняются."""
    p = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(p.query) if not is_token_param(k)]
    out = f"{p.scheme or 'https'}://{p.netloc}{p.path}"
    return out + (("?" + urlencode(q)) if q else "")

def normalize_stream(url):
    """Ключ для дедупликации: один адрес потока — один раз, без utm-мусора
    и без токенов (ротация токена не делает поток новым или вторым)."""
    p = urlparse(strip_token_params(url))
    q = [(k, v) for k, v in parse_qsl(p.query) if not k.startswith("utm_")]
    return f"https://{(p.hostname or '').lower()}{p.path}" + (("?" + urlencode(sorted(q))) if q else "")

def fetch(url, timeout=12):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(1_500_000).decode("utf-8", "ignore")

def clean_text(html):
    text = (html or "").replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/")
    text = text.replace("\\u0026", "&").replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    # прочие unicode-экраны в конфигах плееров: \u003a\u002f\u002f и т.п.
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    # адреса потоков в коде плееров часто закодированы: https%3A%2F%2F...m3u8
    if "%2f" in text.lower() and "m3u8" in text.lower():
        text += "\n" + unquote(text)
    # и спрятаны в base64-строках конфига плеера
    for blob in re.findall(r"[A-Za-z0-9+/=]{40,}", text):
        try:
            decoded = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=False).decode("utf-8", "ignore")
        except Exception:
            continue
        if ".m3u8" in decoded:
            text += "\n" + decoded
    return text

def extract_streams(html, base, domains):
    text = clean_text(html)
    out, seen = [], set()
    for m in M3U8.findall(text):
        u = urljoin(base, m.rstrip(").,;"))
        # плеерная ссылка вида player.html?...&source=//cdn/.../playlist.m3u8:
        # берём сам поток из source=/file=/url=/src=/stream=/hls=, а не страницу плеера
        if ".html" in u.lower():
            m_inner = re.search(r"[?&](?:source|file|url|src|stream|hls)=([^&]+)", u, re.I)
            if m_inner:
                u = urljoin(base, unquote(m_inner.group(1)))
        if ".html" in urlparse(u).path.lower():
            continue
        if re.search(r"/(?:token|auth|signature)/", urlparse(u).path, re.I):
            continue  # токен зашит в путь: без него адрес не сохранить, с ним нельзя
        u = strip_token_params(u)  # токены не сохраняем: проверяем адрес без токена
        if any(v in u.lower() for v in VOD_MARKERS):  # видео по запросу, не прямой эфир
            continue
        if re.search(r"/b/c/\d+\.m3u8", u):  # клипы по запросу, не эфир
            continue
        if re.search(r"/20\d\d/\d{1,2}/\d{1,2}/", u):  # запись из новостной статьи по дате, не эфир
            continue
        # поток либо на домене канала, либо на CDN из кода официального сайта
        if not (host_ok(u, domains) or cdn_ok(u)):
            continue
        key = normalize_stream(u)
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out[:3]

SCRIPT = re.compile(r"""<script[^>]+(?:src|data-src)=["']([^"']+)["']""", re.I)
SCRIPT_SKIP = ("googletagmanager", "google-analytics", "doubleclick", "yandex.metrika", "mc.yandex", "facebook.net", "hotjar", "jquery", "bootstrap")
def script_urls(html, base, domains, limit=20):
    """Скрипты официального сайта и официальных плееров; плеерные первыми."""
    out = []
    for src in SCRIPT.findall(clean_text(html)):
        u = urljoin(base, src)
        if any(s in u.lower() for s in SCRIPT_SKIP):
            continue
        # скрипт плеера на незнакомом CDN тоже читаем, если по адресу видно,
        # что это плеер/эфир, а не аналитика или реклама
        if (host_ok(u, domains) or host_ok(u, PLAYER_SUFFIXES)
                or (PLAYER_WORDS.search(urlparse(u).path) and not any(x in u.lower() for x in EMBED_SKIP))) and u not in out:
            out.append(u)
    out.sort(key=lambda u: 0 if re.search(r"player|live|stream|config|hls|video|tv", u, re.I) else 1)
    return out[:limit]

IFRAME = re.compile(r"""<iframe[^>]+(?:src|data-src)=["']([^"']+)["']""", re.I)
def iframe_urls(html, base, domains, limit=6):
    """Официальные плееры, встроенные каналом: свой домен или известный плеер."""
    out = []
    for src in IFRAME.findall(clean_text(html)):
        u = urljoin(base, src)
        if any(x in u.lower() for x in EMBED_SKIP):
            continue
        # iframe-плеер на незнакомом хосте: берём, если адрес похож на
        # плеер/эфир (player/live/embed/stream...), поток внутри всё равно
        # пройдёт проверку домена канала или известного CDN и проверку без токена
        if (host_ok(u, domains) or host_ok(u, PLAYER_SUFFIXES)
                or PLAYER_WORDS.search(urlparse(u).path + "?" + urlparse(u).query)) and u not in out:
            out.append(u)
    return out[:limit]

LINK = re.compile(r"""<a[^>]+href=["']([^"']+)["']""", re.I)
LIVE_WORDS = re.compile(r"live|online|direct|efir|эфир|прям|stream|watch|tv/", re.I)
def live_link_urls(html, base, domains, limit=4):
    """Ссылки с главной на страницу эфира того же официального сайта."""
    out = []
    for href in LINK.findall(clean_text(html)):
        u = urljoin(base, href)
        if host_ok(u, domains) and LIVE_WORDS.search(urlparse(u).path) and u not in out and u != base:
            if re.search(r"\.(jpg|png|gif|css|js|pdf)$", urlparse(u).path, re.I):
                continue
            out.append(u)
    return out[:limit]

JSON_URL = re.compile(r"""(?:https?:)?//[^\s"'<>\\]+?\.json(?:\?[^\s"'<>\\]*)?|(?<=["'(=])/[^\s"'<>\\]+?\.json(?:\?[^\s"'<>\\]*)?|(?:https?:)?//[^\s"'<>\\]+?/api/[^\s"'<>\\]*|(?<=["'(=])/api/[^\s"'<>\\]*""", re.I)
def json_urls(html, base, domains, limit=6):
    """JSON-конфиги и API-адреса плеера из кода официального сайта
    (в т.ч. /api/live без .json): в них часто адрес потока."""
    out = []
    for src in JSON_URL.findall(clean_text(html)):
        u = urljoin(base, src.rstrip(").,;"))
        if (host_ok(u, domains) or host_ok(u, PLAYER_SUFFIXES)) and u not in out:
            if re.search(r"player|live|stream|config|channel|tv|video", u, re.I):
                out.append(u)
    return out[:limit]

def check_stream(url, timeout=10, referer=None):
    # часть CDN отдаёт поток только с Referer официального сайта, часть — без
    for ref in ([referer, None] if referer else [None]):
        try:
            headers = dict(UA)
            if ref:
                headers["Referer"] = ref
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                head = r.read(4096).decode("utf-8", "ignore")
                if r.status == 200 and "#EXTM3U" in head:
                    return True
        except Exception:
            continue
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

    visited = set()
    def scan_code(url):
        """Код скрипта или JSON-конфига официального сайта/плеера."""
        if url in visited:
            return
        visited.add(url)
        try:
            st, code = fetch_fn(url)
            if st == 200:
                add(extract_streams(code, url, ch["domains"]))
                for ju in json_urls(code, url, ch["domains"]):
                    scan_code(ju)
        except Exception:
            pass

    def scan_page(page, depth=0):
        if page in visited:
            return
        visited.add(page)
        try:
            status, html = fetch_fn(page)
        except Exception as e:
            if depth == 0:
                errors.append(f"{page}: {type(e).__name__}")
            return
        if status != 200:
            return
        add(extract_streams(html, page, ch["domains"]))
        # адреса потоков часто лежат в коде скриптов официального сайта и плеера
        for js in script_urls(html, page, ch["domains"]):
            scan_code(js)
        # и в JSON-конфигах плеера, на которые ссылается код страницы
        for ju in json_urls(html, page, ch["domains"]):
            scan_code(ju)
        # официальные iframe-плееры, встроенные каналом (два уровня вложенности)
        if depth < 2:
            for frame in iframe_urls(html, page, ch["domains"]):
                scan_page(frame, depth=depth + 1)
        # с главной — на страницу эфира того же официального сайта
        if depth == 0:
            for link in live_link_urls(html, page, ch["domains"]):
                scan_page(link, depth=1)

    pages = list(dict.fromkeys([ch.get("watch"), ch.get("site")] + list(ch.get("pages") or [])))
    for page in pages[:5]:
        if page:
            scan_page(page)
    def alive(s):
        try:
            return bool(check_fn(s, referer=ch.get("watch")))
        except TypeError:
            return bool(check_fn(s))
    # мёртвые потоки сканер удаляет сам: остаются только ответившие.
    # Адреса уже без токенов, поэтому поток, живой только с временным
    # токеном (Jurnal TV), сюда не попадёт и канал уйдёт на официальный сайт.
    item["streams"] = [{"url": strip_token_params(s), "alive": True} for s in streams[:3] if alive(strip_token_params(s))]
    item["status"] = "поток найден на официальном сайте" if item["streams"] else "смотреть на официальном сайте"
    item["errors"] = errors
    return item

def dedup_global(items):
    """Один адрес потока во всём списке только один раз, без дубликатов.
    Заодно вырезает токены из адресов, чтобы в данные они не попали никак."""
    seen = set()
    for i in items:
        uniq = []
        for s in i["streams"]:
            s = dict(s, url=strip_token_params(s["url"]))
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
            lines.append(strip_token_params(s["url"]))  # в плейлист токены не попадают
            n += 1
    return "\n".join(lines) + "\n", n


OUTPUT_FILES = ("data.json", "playlist.m3u", "playlist.m3u8")

def stage_outputs(env=None, runner=subprocess.run):
    """На GitHub робот сам ставит все свои файлы в коммит.

    Workflow добавляет только data.json и playlist.m3u; переписанный
    playlist.m3u8 оставался незакоммиченным, и следующий шаг workflow
    `git pull --rebase` падал с кодом 128 (unstaged changes).
    Локально ничего не трогаем."""
    env = os.environ if env is None else env
    if env.get("GITHUB_ACTIONS") != "true":
        return False
    runner(["git", "-C", str(HERE), "add", "--", *OUTPUT_FILES], check=True)
    return True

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
    COUNTRY_ORDER = {"Молдова": 0, "Румыния": 1, "Беларусь": 2, "Россия": 3,
                     "Украина": 4, "Казахстан": 5, "Кыргызстан": 6, "Узбекистан": 7,
                     "Таджикистан": 8, "Армения": 9, "Азербайджан": 10,
                     "Эстония": 11, "Латвия": 12, "Литва": 13, "Израиль": 14,
                     "Германия": 15, "США": 16}
    items.sort(key=lambda x: (COUNTRY_ORDER.get(x["country"], 99), x["country"],
                              ADS_ORDER.get(x["ads"], 9), CAT_ORDER.get(x["category"], 9), x["name"]))
    items = mark_new(dedup_global(items), previous_stream_keys())
    data = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "note": "Только официальные бесплатные каналы. Потоки ищутся в коде официальных сайтов каналов: страницы эфира, скрипты, официальные iframe-плееры и CDN, которые канал сам вставил в свой сайт. Пиратские адреса не собираются, дубликатов адресов нет. Временные токены и подписи в адресах не сохраняются: поток проверяется без токена, не отвечает без него — удаляется как мёртвый и канал смотреть на официальном сайте. Часть каналов может быть недоступна из Германии по правам (геоблок) — тогда честно смотреть на официальном сайте.",
            "count": len(items),
            "with_stream": sum(1 for i in items if i["streams"]),
            "channels": items}
    (HERE / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    text, n = build_playlist(items, data["updated"])
    (HERE / "playlist.m3u").write_text(text, encoding="utf-8")
    (HERE / "playlist.m3u8").write_text(text, encoding="utf-8")
    stage_outputs()
    print(f"channels={len(items)} with_stream={data['with_stream']} playlist={n}")

if __name__ == "__main__":
    main()
