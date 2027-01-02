#!/usr/bin/env python3
"""IPTV-сканер официальных бесплатных каналов: Молдова, Румыния,
Беларусь, Россия и другие страны, вещающие на русском и румынском.
Сортировка по странам.
Ищет .m3u8 (HLS) и .mpd (DASH, VLC его тоже играет) только в коде
официальных сайтов каналов из sources.json: страницы эфира, скрипты
сайта, официальные iframe-плееры, относительные адреса и адреса на CDN,
которые сам канал вставил в свой сайт. Доверие — происхождению: адрес,
найденный прямо в коде официального сайта/его скриптов/iframe, принимается
и на незнакомом CDN (раньше белый список CDN такие потоки отрезал), кроме
рекламных и аналитических доменов. Чужие сайты по-прежнему не сканируются:
цепочка всегда начинается с официального сайта канала.
Пиратские пакеты и чужие сайты не сканируются. Дубликатов адресов нет.
Временные токены и подписи в адресах потоков не сохраняются: адрес
проверяется без токена, не отвечает без него — поток удаляется как
мёртвый, канал смотреть на официальном сайте (случай Jurnal TV:
сохранённый token в плейлисте дал ERROR_SOURCE в плеере).
Работает на GitHub без Muse и без токенов."""
import base64, json, os, re, subprocess, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urljoin, parse_qsl, urlencode, unquote

HERE = Path(__file__).parent
# Обычные браузерные заголовки: с UA бота часть официальных сайтов и CDN
# отвечает 403 или отдаёт урезанную страницу без плеера.
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
VLC_UA = "VLC/3.0.21 LibVLC/3.0.21"
UA = {"User-Agent": BROWSER_UA,
      "Accept": "text/html,application/xhtml+xml,application/json,*/*;q=0.8",
      "Accept-Language": "ru,ro;q=0.9,en;q=0.8",
      "Accept-Encoding": "identity"}
# абсолютные, протокол-относительные (//host/...) и относительные (/path/...) адреса;
# HLS .m3u8 и DASH .mpd — VLC играет оба формата
STREAM_RE = re.compile(r"""(?:https?:)?//[^\s"'<>\\]+?\.(?:m3u8|mpd)(?:\?[^\s"'<>\\]*)?|(?<=["'(=])/[^\s"'<>\\]+?\.(?:m3u8|mpd)(?:\?[^\s"'<>\\]*)?|(?<=["'])[\w.-]+(?:/[\w.-]+)+\.(?:m3u8|mpd)(?:\?[^\s"'<>\\]*)?""", re.I)
M3U8 = STREAM_RE

# ЗАПРЕТ ЕС (санкции, Annex XV Regulation (EU) 833/2014): вещание и
# распространение этих каналов в ЕС приостановлено по всем каналам —
# кабель, спутник, IPTV, сайты и приложения. Владелец живёт в Германии.
# Эти каналы НЕ добавляются никогда: ни в sources, ни в data, ни в
# плейлисты, даже если официальный сайт отдаёт живой поток.
# Список: НТВ/НТВ Мир, Россия 1, Россия 24, Россия РТР/РТР Планета,
# Первый канал (и его версии, включая «Евразию»), РЕН ТВ, Звезда,
# Спас, ТВ Центр, RT/Russia Today, Sputnik, Царьград.
EU_BANNED_NAMES = {
    "нтв", "нтв мир", "ntv", "ntv mir",
    "россия 1", "rossiya 1", "россия 24", "rossiya 24", "russia 24",
    "россия ртр", "ртр планета", "rossiya rtr", "rtr planeta",
    "первый канал", "pervyi kanal", "pervy kanal", "первый канал евразия",
    "рен тв", "ren tv",
    "звезда", "красная звезда", "zvezda", "krasnaya zvezda", "tvzvezda",
    "спас", "spas", "spas tv",
    "тв центр", "tv centre international", "tv center international",
    "russia today", "rt", "sputnik", "спутник",
    "царьград", "tsargrad",
}
EU_BANNED_DOMAINS = (
    "ntv.ru", "1tv.ru", "1tv.kz", "russia.tv", "vesti.ru", "ren.tv",
    "tvzvezda.ru", "spastv.ru", "tvc.ru", "rt.com", "tsargrad.tv",
)

def is_eu_banned(ch):
    """True, если канал в санкционном списке ЕС: по названию или домену сайта."""
    if not isinstance(ch, dict):
        return False
    name = re.sub(r"\s+", " ", (ch.get("name") or "").strip().lower())
    if name in EU_BANNED_NAMES:
        return True
    for field in ("site", "watch"):
        host = urlparse(ch.get(field) or "").hostname or ""
        host = host.lower()
        if any(host == d or host.endswith("." + d) for d in EU_BANNED_DOMAINS):
            return True
    return False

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
PLAYER_WORDS = re.compile(r"player|live|embed|stream|hls|dash|video|watch|efir|direct", re.I)
# Реклама и аналитика в коде официального сайта эфиром не являются: даже при
# доверии происхождению адреса с таких доменов в плейлист не попадают.
AD_STREAM_MARKERS = ("doubleclick", "googlesyndication", "google-analytics",
                     "googletagmanager", "googleadservices", "facebook.",
                     "instagram.", "tiktok.", "hotjar", "mc.yandex",
                     "yandex.metrika", "adservice", "adsystem", "amazon-adsystem")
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
        # читаем ответ целиком (до 8 МБ): адрес потока в большом скрипте
        # плеера часто лежит в хвосте, обрезка на 1.5 МБ его теряла
        return r.status, r.read(8_000_000).decode("utf-8", "ignore")

def clean_text(html):
    text = (html or "").replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/")
    text = text.replace("\\u0026", "&").replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    # прочие unicode-экраны в конфигах плееров: \u003a\u002f\u002f и т.п.
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    # адреса потоков в коде плееров часто закодированы: https%3A%2F%2F...m3u8
    if "%2f" in text.lower() and ("m3u8" in text.lower() or ".mpd" in text.lower()):
        text += "\n" + unquote(text)
    # и спрятаны в base64-строках конфига плеера
    for blob in re.findall(r"[A-Za-z0-9+/=]{40,}", text):
        try:
            decoded = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=False).decode("utf-8", "ignore")
        except Exception:
            continue
        if ".m3u8" in decoded or ".mpd" in decoded:
            text += "\n" + decoded
    return text

def extract_streams(html, base, domains, stats=None):
    """Потоки из кода, который уже получен по цепочке от официального сайта
    канала (страница, её скрипты, iframe-плеер, JSON-конфиг). Поэтому адрес
    принимается и на незнакомом CDN: канал сам вставил его в свой сайт.
    Отрезаются только реклама/аналитика, VOD и токены в пути. stats, если
    передан, собирает счётчики причин отказа для диагностики в data.json."""
    def bump(key):
        if stats is not None:
            stats[key] = stats.get(key, 0) + 1
    text = clean_text(html)
    out, seen = [], set()
    for m in STREAM_RE.findall(text):
        bump("candidates")
        u = urljoin(base, m.rstrip(").,;"))
        # плеерная ссылка вида player.html?...&source=//cdn/.../playlist.m3u8:
        # берём сам поток из source=/file=/url=/src=/stream=/hls=/dash=, а не страницу плеера
        if ".html" in u.lower():
            m_inner = re.search(r"[?&](?:source|file|url|src|stream|hls|dash)=([^&]+)", u, re.I)
            if m_inner:
                u = urljoin(base, unquote(m_inner.group(1)))
        if ".html" in urlparse(u).path.lower():
            bump("rejected_html")
            continue
        host = (urlparse(u).hostname or "").lower()
        if any(a in host for a in AD_STREAM_MARKERS):
            bump("rejected_ad")
            continue
        if re.search(r"/(?:token|auth|signature)/", urlparse(u).path, re.I):
            bump("rejected_token_path")
            continue  # токен зашит в путь: без него адрес не сохранить, с ним нельзя
        if any(is_token_param(k) for k, _ in parse_qsl(urlparse(u).query)):
            bump("token_stripped")
        u = strip_token_params(u)  # токены не сохраняем: проверяем адрес без токена
        if any(v in u.lower() for v in VOD_MARKERS):  # видео по запросу, не прямой эфир
            bump("rejected_vod")
            continue
        if re.search(r"/b/c/\d+\.(?:m3u8|mpd)", u):  # клипы по запросу, не эфир
            bump("rejected_vod")
            continue
        if re.search(r"/20\d\d/\d{1,2}/\d{1,2}/", u):  # запись из новостной статьи по дате, не эфир
            bump("rejected_vod")
            continue
        key = normalize_stream(u)
        if key not in seen:
            seen.add(key)
            out.append(u)
            bump("accepted")
    return out[:6]

SCRIPT = re.compile(r"""<script[^>]+(?:src|data-src)=["']([^"']+)["']""", re.I)
SCRIPT_SKIP = ("googletagmanager", "google-analytics", "doubleclick", "yandex.metrika", "mc.yandex", "facebook.net", "hotjar", "jquery", "bootstrap")
def script_urls(html, base, domains, limit=32):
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
def iframe_urls(html, base, domains, limit=8):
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
def live_link_urls(html, base, domains, limit=6):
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
def json_urls(html, base, domains, limit=10):
    """JSON-конфиги и API-адреса плеера из кода официального сайта
    (в т.ч. /api/live без .json): в них часто адрес потока."""
    out = []
    for src in JSON_URL.findall(clean_text(html)):
        u = urljoin(base, src.rstrip(").,;"))
        if any(x in u.lower() for x in EMBED_SKIP):
            continue
        # конфиг на незнакомом хосте тоже читаем, если и хост, и адрес похожи
        # на плеер/CDN: ссылка найдена в коде официального сайта, но ходить
        # по произвольным чужим адресам из кода робот не будет
        host = (urlparse(u).hostname or "").lower()
        if (u not in out and re.search(r"player|live|stream|config|channel|tv|video|dash|hls", u, re.I)
                and (host_ok(u, domains) or host_ok(u, PLAYER_SUFFIXES)
                     or re.search(r"player|cdn|stream|live|video", host))):
            out.append(u)
    return out[:limit]

def _get(url, headers, timeout, limit=65536, range_bytes=None):
    h = dict(headers)
    if range_bytes:
        h["Range"] = f"bytes=0-{range_bytes - 1}"
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(limit)

def _hls_first_segment(manifest, base):
    """Первый вариант/сегмент HLS: мастер-плейлист сам по себе ещё не значит,
    что VLC сыграет эфир, сегменты могут отвечать 403."""
    lines = [ln.strip() for ln in manifest.splitlines() if ln.strip()]
    uris = [ln for ln in lines if not ln.startswith("#")]
    return urljoin(base, uris[0]) if uris else None

def _dash_first_segment(manifest, base):
    m = re.search(r'<SegmentURL[^>]+media=["\']([^"\']+)["\']', manifest)
    if not m:
        m = re.search(r'<Initialization[^>]+sourceURL=["\']([^"\']+)["\']', manifest)
    if not m:
        m = re.search(r'<BaseURL>([^<]+)</BaseURL>', manifest)
    if not m:
        return None
    seg = m.group(1).strip()
    if "$" in seg:  # шаблон SegmentTemplate: подстановка номера ненадёжна
        return None
    return urljoin(base, seg)

def _check_once(url, headers, timeout):
    """Одна попытка: манифест + первый вариант/сегмент. Возвращает
    (ok, http_status_or_None, detail)."""
    try:
        status, body = _get(url, headers, timeout)
    except urllib.error.HTTPError as e:
        return False, e.code, f"http_{e.code}"
    except Exception as e:
        return False, None, type(e).__name__
    if status != 200:
        return False, status, f"http_{status}"
    text = body.decode("utf-8", "ignore")
    is_dash = urlparse(url).path.lower().endswith(".mpd")
    if is_dash:
        if "<MPD" not in text:
            return False, status, "not_dash_manifest"
        seg = _dash_first_segment(text, url)
    else:
        if "#EXTM3U" not in text:
            return False, status, "not_hls_manifest"
        seg = _hls_first_segment(text, url)
    if not seg:
        # манифест живой, но сегмент из него не достать (шаблон DASH):
        # поток не отбрасываем, честно помечаем проверку манифестом
        return True, status, "manifest_only"
    if seg == url:
        return True, status, "manifest_only"
    try:
        seg_status, seg_body = _get(seg, headers, timeout, limit=8192, range_bytes=8192)
    except urllib.error.HTTPError as e:
        return False, e.code, f"segment_http_{e.code}"
    except Exception as e:
        return False, None, f"segment_{type(e).__name__}"
    if seg_status in (200, 206) and seg_body:
        # сегмент мог оказаться вложенным плейлистом варианта: он тоже должен
        # содержать сегменты, но глубже одного уровня не идём
        if seg_body.decode("utf-8", "ignore").lstrip().startswith("#EXTM3U"):
            inner = _hls_first_segment(seg_body.decode("utf-8", "ignore"), seg)
            if inner and inner != seg:
                try:
                    st2, body2 = _get(inner, headers, timeout, limit=8192, range_bytes=8192)
                    if st2 in (200, 206) and body2:
                        return True, status, "segment_ok"
                    return False, st2, f"segment_http_{st2}"
                except urllib.error.HTTPError as e:
                    return False, e.code, f"segment_http_{e.code}"
                except Exception as e:
                    return False, None, f"segment_{type(e).__name__}"
        return True, status, "segment_ok"
    return False, seg_status, f"segment_http_{seg_status}"

def check_stream_detail(url, timeout=10, referer=None):
    """Проверка как в VLC и диагностика, какие заголовки нужны плейлисту.
    Порядок: VLC без Referer -> VLC с Referer официального сайта ->
    браузерный UA с Referer -> браузерный UA без Referer. Что сработало,
    то и запишется в плейлист #EXTVLCOPT, иначе поток, живой только с
    Referer, в VLC молчал бы. Токены сюда не попадают: адрес уже без них,
    обхода токенов/геоблока нет — 403 честно остаётся отказом."""
    attempts = [
        ({"User-Agent": VLC_UA, "Accept-Language": UA["Accept-Language"]}, False, False),
    ]
    if referer:
        attempts.append(({"User-Agent": VLC_UA, "Accept-Language": UA["Accept-Language"],
                          "Referer": referer}, True, False))
        attempts.append((dict(UA, Referer=referer), True, True))
    attempts.append((dict(UA), False, True))
    last_status, last_detail = None, "not_checked"
    for headers, need_ref, need_ua in attempts:
        ok, status, detail = _check_once(url, headers, timeout)
        if ok:
            return {"ok": True, "status": status, "detail": detail,
                    "referer": referer if need_ref else None,
                    "user_agent": BROWSER_UA if need_ua else None}
        last_status, last_detail = status, detail
        if status == 404:
            break  # адреса нет, заголовки не помогут
    return {"ok": False, "status": last_status, "detail": last_detail,
            "referer": None, "user_agent": None}

def check_stream(url, timeout=10, referer=None):
    return check_stream_detail(url, timeout=timeout, referer=referer)["ok"]

def extract_logo(html, base, domains):
    """Логотип канала с его официального сайта для tvg-logo в ТВ-плейлисте:
    og:image или иконка сайта, только с доменов канала."""
    text = html or ""
    candidates = []
    m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', text, re.I)
    if not m:
        m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', text, re.I)
    if m:
        candidates.append(m.group(1))
    for href in re.findall(r'<link[^>]+rel=["\'][^"\']*(?:apple-touch-icon|icon)[^"\']*["\'][^>]+href=["\']([^"\']+)["\']', text, re.I):
        candidates.append(href)
    for href in re.findall(r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\'][^"\']*(?:apple-touch-icon|icon)[^"\']*["\']', text, re.I):
        candidates.append(href)
    for c in candidates:
        u = urljoin(base, c)
        if host_ok(u, domains) and re.search(r"\.(png|jpe?g|webp|svg|ico)(\?|$)", u, re.I):
            return u
    return None

_TRANSLIT = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
             "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
             "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
             "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
             "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
             "ă": "a", "â": "a", "î": "i", "ș": "s", "ş": "s", "ț": "t", "ţ": "t"}
def tvg_id(country, name):
    """Стабильный tvg-id для OTTPlayer/Smart IPTV: страна-канал латиницей.
    Это идентификатор в плейлисте, а не обещание EPG: программы передач
    робот не собирает."""
    raw = f"{country}-{name}".lower()
    raw = "".join(_TRANSLIT.get(c, c) for c in raw)
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    return slug or "channel"

def scan_channel(ch, fetch_fn=fetch, check_fn=check_stream, deadline_s=90):
    item = dict(ch)
    item.pop("domains", None)
    item.pop("pages", None)
    streams, errors = [], []
    debug = {"pages_ok": 0, "pages_failed": 0, "scripts": 0, "iframes": 0,
             "json_configs": 0, "candidates": 0, "accepted": 0,
             "rejected_ad": 0, "rejected_vod": 0, "rejected_token_path": 0,
             "rejected_html": 0, "token_stripped": 0, "checked": 0,
             "alive": 0, "dead": {}}

    def add(found):
        keys = {normalize_stream(s) for s in streams}
        for s in found:
            if normalize_stream(s) not in keys:
                streams.append(s)
                keys.add(normalize_stream(s))

    visited = set()
    deadline = time.monotonic() + deadline_s
    def scan_code(url, depth=0):
        """Код скрипта или JSON-конфига официального сайта/плеера."""
        if url in visited or depth > 3 or len(visited) > 140 or time.monotonic() > deadline:
            return
        visited.add(url)
        try:
            st, code = fetch_fn(url)
            if st == 200:
                add(extract_streams(code, url, ch["domains"], stats=debug))
                for ju in json_urls(code, url, ch["domains"]):
                    debug["json_configs"] += 1
                    scan_code(ju, depth + 1)
        except Exception:
            pass

    def scan_page(page, depth=0):
        if page in visited or len(visited) > 140 or time.monotonic() > deadline:
            return
        visited.add(page)
        try:
            status, html = fetch_fn(page)
        except Exception as e:
            debug["pages_failed"] += 1
            if depth == 0:
                errors.append(f"{page}: {type(e).__name__}")
            return
        if status != 200:
            debug["pages_failed"] += 1
            return
        debug["pages_ok"] += 1
        if not item.get("logo") and host_ok(page, ch["domains"]):
            logo = extract_logo(html, page, ch["domains"])
            if logo:
                item["logo"] = logo
        add(extract_streams(html, page, ch["domains"], stats=debug))
        # адреса потоков часто лежат в коде скриптов официального сайта и плеера
        for js in script_urls(html, page, ch["domains"]):
            debug["scripts"] += 1
            scan_code(js)
        # и в JSON-конфигах плеера, на которые ссылается код страницы
        for ju in json_urls(html, page, ch["domains"]):
            debug["json_configs"] += 1
            scan_code(ju)
        # официальные iframe-плееры, встроенные каналом (два уровня вложенности)
        if depth < 2:
            for frame in iframe_urls(html, page, ch["domains"]):
                debug["iframes"] += 1
                scan_page(frame, depth=depth + 1)
        # с главной — на страницу эфира того же официального сайта
        if depth == 0:
            for link in live_link_urls(html, page, ch["domains"]):
                scan_page(link, depth=1)

    pages = list(dict.fromkeys([ch.get("watch"), ch.get("site")] + list(ch.get("pages") or [])))
    for page in pages[:6]:
        if page:
            scan_page(page)

    # Мёртвые потоки сканер удаляет сам: остаются только ответившие.
    # Адреса уже без токенов, поэтому поток, живой только с временным
    # токеном (Jurnal TV), сюда не попадёт и канал уйдёт на официальный сайт.
    alive_streams = []
    for s in streams[:6]:
        url = strip_token_params(s)
        debug["checked"] += 1
        if check_fn is check_stream:
            detail = check_stream_detail(url, referer=ch.get("watch"))
        else:
            try:
                ok = bool(check_fn(url, referer=ch.get("watch")))
            except TypeError:
                ok = bool(check_fn(url))
            detail = {"ok": ok, "status": 200 if ok else None,
                      "detail": "injected_check", "referer": None, "user_agent": None}
        if detail["ok"]:
            debug["alive"] += 1
            entry = {"url": url, "alive": True,
                     "format": "dash" if urlparse(url).path.lower().endswith(".mpd") else "hls"}
            if detail.get("referer"):
                entry["referer"] = detail["referer"]
            if detail.get("user_agent"):
                entry["user_agent"] = detail["user_agent"]
            alive_streams.append(entry)
        else:
            key = detail.get("detail") or "dead"
            debug["dead"][key] = debug["dead"].get(key, 0) + 1
    # лучший поток первым: HLS без специальных заголовков сыграет везде,
    # затем HLS с Referer/UA, затем DASH только для VLC
    alive_streams.sort(key=lambda e: (0 if e["format"] == "hls" and not e.get("referer") and not e.get("user_agent")
                                      else 1 if e["format"] == "hls" else 2))
    item["streams"] = alive_streams
    item["status"] = "поток найден на официальном сайте" if alive_streams else "смотреть на официальном сайте"
    # Честная причина, почему потока для VLC нет: по ней видно, что чинить
    # техникой, а что не чинится законно (токен, геоблок).
    if alive_streams:
        item["reason"] = "поток найден в коде официального сайта и отвечает плееру"
    elif debug["pages_ok"] == 0:
        item["reason"] = "официальный сайт не ответил роботу"
    elif debug["candidates"] == 0:
        item["reason"] = ("адрес потока не найден в коде официального сайта: "
                          "вероятно, плеер грузит его через JS/API после клика")
    elif debug["accepted"] == 0 and debug["rejected_token_path"]:
        item["reason"] = "поток только с токеном в адресе: токены не сохраняем"
    elif debug["accepted"] == 0:
        item["reason"] = "в коде только реклама или видео по запросу, прямого эфира нет"
    elif any("403" in k for k in debug["dead"]):
        item["reason"] = ("поток найден, но сервер отвечает 403 внешнему плееру: "
                          "геоблок по правам или защита от чужих плееров, не обходим")
    elif debug["token_stripped"]:
        item["reason"] = "поток живой только с временным токеном: токены не сохраняем"
    else:
        item["reason"] = "найденные адреса потока не отвечают плееру без токена"
    item["debug"] = debug
    item["errors"] = errors
    return item

def _name_match_score(item, url):
    """Насколько адрес потока похож на название канала: страница со списком
    каналов (например news.by) отдаёт потоки всех каналов каждому, и поток
    belarus24 должен достаться каналу «Беларусь 24», а не первому по списку."""
    tokens = [t for t in tvg_id(item.get("country", ""), item.get("name", "")).split("-")
              if len(t) >= 2]
    u = url.lower()
    score = 0
    for t in tokens:
        if t in u:
            score += 2 if t.isdigit() else 1
    joined = "".join(tokens)
    if joined and joined in re.sub(r"[^a-z0-9]", "", u):
        score += 3
    return score

def dedup_global(items):
    """Один адрес потока во всём списке только один раз, без дубликатов.
    Если один адрес нашёлся у нескольких каналов (страница-список), владелец —
    канал, чьё название лучше совпадает с адресом. Заодно вырезает токены
    из адресов, чтобы в данные они не попали никак."""
    owners = {}
    for idx, i in enumerate(items):
        for s in i["streams"]:
            key = normalize_stream(s["url"])
            score = _name_match_score(i, s["url"])
            if key not in owners or score > owners[key][0]:
                owners[key] = (score, idx)
    for idx, i in enumerate(items):
        uniq = []
        for s in i["streams"]:
            s = dict(s, url=strip_token_params(s["url"]))
            if owners[normalize_stream(s["url"])][1] == idx and \
                    normalize_stream(s["url"]) not in {normalize_stream(x["url"]) for x in uniq}:
                uniq.append(s)
        i["streams"] = uniq
        if not uniq and i["status"] == "поток найден на официальном сайте":
            i["status"] = "смотреть на официальном сайте"
            i["reason"] = "поток со страницы-списка отнесён к другому каналу"
    return items

def previous_streams():
    """Потоки из прошлого data.json: адрес -> дата первой находки.

    Дата None значит: поток уже был в прошлом скане, но дату тогда ещё
    не записывали. Такой поток честно считаем старым, а не новым."""
    try:
        prev = json.loads((HERE / "data.json").read_text(encoding="utf-8"))
        return {normalize_stream(s["url"]): s.get("first_seen")
                for c in prev.get("channels", []) for s in c.get("streams", [])}
    except Exception:
        return {}

def mark_new(items, prev, today=None):
    """Зелёный NEW: поток впервые найден за последние 5 дней.

    first_seen сохраняется между сканами и не сдвигается. Граница:
    находка 5 дней назад ещё NEW, 6 дней назад уже нет."""
    today = today or datetime.now(timezone.utc).date()
    for i in items:
        for s in i["streams"]:
            key = normalize_stream(s["url"])
            first = prev.get(key) if isinstance(prev, dict) else None
            try:
                first_day = date.fromisoformat(str(first)[:10])
            except ValueError:
                first_day = None
            if first_day is None:
                known_before = key in prev
                first_day = today - timedelta(days=6) if known_before else today
            s["first_seen"] = first_day.isoformat()
            s["new"] = 0 <= (today - first_day).days <= 5
    return items

def _stream_format(s):
    return s.get("format") or ("dash" if urlparse(s["url"]).path.lower().endswith(".mpd") else "hls")

def build_playlist(items, updated="", variant="vlc"):
    """Плейлист .m3u в двух версиях, только живые потоки официальных каналов.

    variant="tv" — универсальная для OTTPlayer / SS IPTV / Smart IPTV и
    других ТВ-приложений: прямая ссылка на файл вводится в приложение
    телевизора и сама обновляется роботом. Только HLS .m3u8 (DASH .mpd
    многие ТВ-приложения не играют), один поток на канал, без #EXTVLCOPT:
    потоки, которым нужны Referer/User-Agent, сюда не кладутся, потому что
    ТВ-приложения эти опции понимают не все. #EXTINF с tvg-id, tvg-name,
    tvg-logo (логотип с официального сайта, если нашёлся) и group-title
    по стране и категории, UTF-8.

    variant="vlc" — полная для VLC: все живые потоки, включая DASH и
    потоки с #EXTVLCOPT:http-referrer / http-user-agent.

    Каналы без потока в .m3u положить нельзя: плеер ждёт адрес потока,
    адрес сайта канала он не проиграет. Полный список всех каналов с
    пометкой «нет потока» даёт кнопка на странице."""
    total = len(items)
    with_stream = sum(1 for i in items if any(s.get("alive") for s in i["streams"]))
    if variant == "tv":
        lines = ["#EXTM3U",
                 f"# Универсальный плейлист для OTTPlayer, SS IPTV, Smart IPTV, VLC и других приложений: только HLS-потоки официальных каналов, играющие без специальных заголовков, один поток на канал. Каналов всего: {total}, в этом плейлисте: {{n}}.",
                 "# Потоки с Referer/User-Agent и DASH .mpd здесь не лежат: они в VLC-версии playlist-vlc.m3u.",
                 f"# Обновлено роботом: {updated}"]
    else:
        lines = ["#EXTM3U",
                 f"# Только живые потоки официальных каналов. Каналов всего: {total}, с потоком для плеера: {with_stream}.",
                 "# Остальные каналы поток наружу не отдают: их смотреть на официальном сайте, полный список кнопкой на странице сканера.",
                 f"# Обновлено роботом: {updated}"]
    seen_url, n = set(), 0
    for i in items:
        if is_eu_banned(i):
            continue  # запрет ЕС: в плейлист не попадает даже из старых данных
        alive = [s for s in i["streams"] if s.get("alive") and normalize_stream(s["url"]) not in seen_url]
        if variant == "tv":
            alive = [s for s in alive if _stream_format(s) == "hls"
                     and not s.get("referer") and not s.get("user_agent")][:1]
        for k, s in enumerate(alive, 1):
            seen_url.add(normalize_stream(s["url"]))
            name = i["name"] if len(alive) == 1 else f'{i["name"]} (поток {k})'
            logo = f' tvg-logo="{i["logo"]}"' if i.get("logo") else ""
            lines.append(f'#EXTINF:-1 tvg-id="{tvg_id(i["country"], i["name"])}" '
                         f'tvg-name="{i["name"].replace(chr(34), chr(39))}"{logo} '
                         f'group-title="{i["country"]} · {i["category"]}",{name}')
            if variant != "tv":
                # поток, живой только с Referer официального сайта или
                # браузерным UA, без этих строк в VLC молчал бы
                if s.get("referer"):
                    lines.append(f'#EXTVLCOPT:http-referrer={s["referer"]}')
                if s.get("user_agent"):
                    lines.append(f'#EXTVLCOPT:http-user-agent={s["user_agent"]}')
            lines.append(strip_token_params(s["url"]))  # в плейлист токены не попадают
            n += 1
    text = "\n".join(lines) + "\n"
    if variant == "tv":
        text = text.replace("{n}", str(n), 1)
    return text, n


OUTPUT_FILES = ("data.json", "deep-data.json", "playlist.m3u", "playlist.m3u8",
                "playlist-tv.m3u", "playlist-vlc.m3u")

def stage_outputs(env=None, runner=subprocess.run):
    """На GitHub робот сам ставит все свои файлы в коммит.

    Workflow добавляет только data.json и playlist.m3u; переписанный
    playlist.m3u8 оставался незакоммиченным, и следующий шаг workflow
    `git pull --rebase` падал с кодом 128 (unstaged changes).
    Локально ничего не трогаем."""
    env = os.environ if env is None else env
    if env.get("GITHUB_ACTIONS") != "true":
        return False
    existing = [f for f in OUTPUT_FILES if (HERE / f).exists()]
    runner(["git", "-C", str(HERE), "add", "--", *existing], check=True)
    return True

def main():
    src = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    # каналы без дубликатов: страна + название один раз
    channels, seen_ch = [], set()
    for ch in src["channels"]:
        if is_eu_banned(ch):
            continue  # запрет ЕС: канал не сканируется и никуда не попадает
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
    items = mark_new(dedup_global(items), previous_streams())
    data = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "note": "Только официальные бесплатные каналы. Каналы из санкционного списка ЕС (НТВ, Россия 1, Россия 24, Первый канал, РЕН ТВ, Звезда, Спас, ТВ Центр и др.) запрещены и не добавляются.  Потоки ищутся в коде официальных сайтов каналов: страницы эфира, скрипты, официальные iframe-плееры и CDN, которые канал сам вставил в свой сайт. Пиратские адреса не собираются, дубликатов адресов нет. Временные токены и подписи в адресах не сохраняются: поток проверяется без токена, не отвечает без него — удаляется как мёртвый и канал смотреть на официальном сайте. Часть каналов может быть недоступна из Германии по правам (геоблок) — тогда честно смотреть на официальном сайте.",
            "count": len(items),
            "with_stream": sum(1 for i in items if i["streams"]),
            "channels": items}
    # находки глубокого еженедельного скана браузером (deep_scan.py):
    # живые вливаются в данные и плейлисты, мёртвые при перепроверке
    # удаляются из deep-data.json; без deep-data.json лёгкий скан
    # работает как раньше
    try:
        from deep_scan import load_json, merge_deep_into_data
        deep = load_json(HERE / "deep-data.json", {"channels": {}})
        if deep.get("channels"):
            data, deep, _stats = merge_deep_into_data(
                data, deep, sources=src,
                checker=lambda url, referer=None: check_stream_detail(url, referer=referer))
            (HERE / "deep-data.json").write_text(
                json.dumps(deep, ensure_ascii=False, indent=1), encoding="utf-8")
            items = data["channels"]
    except Exception as e:
        print(f"deep merge skipped: {e}")
    text, n = build_playlist(items, data["updated"], variant="vlc")
    tv_text, tv_n = build_playlist(items, data["updated"], variant="tv")
    data["playlist_vlc"] = n
    data["playlist_tv"] = tv_n
    data["playlist_universal"] = tv_n
    (HERE / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    # главная ссылка одна универсальная: playlist.m3u для OTTPlayer,
    # SS IPTV, Smart IPTV, VLC и других приложений; playlist-tv.m3u —
    # тот же универсальный файл, playlist-vlc.m3u — дополнительная полная
    # версия с Referer/User-Agent и DASH только для VLC
    (HERE / "playlist.m3u").write_text(tv_text, encoding="utf-8")
    (HERE / "playlist.m3u8").write_text(tv_text, encoding="utf-8")
    (HERE / "playlist-vlc.m3u").write_text(text, encoding="utf-8")
    (HERE / "playlist-tv.m3u").write_text(tv_text, encoding="utf-8")
    stage_outputs()
    print(f"channels={len(items)} with_stream={data['with_stream']} playlist_vlc={n} playlist_tv={tv_n}")

if __name__ == "__main__":
    main()
