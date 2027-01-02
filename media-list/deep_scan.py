#!/usr/bin/env python3
"""Глубокий еженедельный IPTV-скан настоящим браузером (Playwright/Chromium).

Лёгкий ежедневный scan.py читает только код официальных сайтов и не видит
потоки, которые JS-плеер запрашивает после загрузки страницы или клика Play.
Этот скрипт открывает официальные страницы эфира только каналов без потока,
нажимает Play, перехватывает сетевые запросы .m3u8/.mpd и применяет те же
правила, что scan.py:

* только официальные бесплатные каналы из sources.json, цепочка всегда
  начинается с официального сайта канала (доверие происхождению);
* рекламные/аналитические домены и VOD отрезаются;
* временные токены и подписи вырезаются и никогда не сохраняются;
* поток проверяется без токена: манифест + первый вариант/сегмент;
* DRM (Widevine/FairPlay/PlayReady, SAMPLE-AES, ContentProtection) и 403
  честно отбрасываются — обхода DRM, геоблока и платного доступа нет;
* один лучший поток на канал, дубликатов адресов нет.

Результат — deep-data.json (кандидаты глубокого скана). Он переживает
ежедневный лёгкий скан: merge_deep_into_data() вливает живые кандидаты в
data.json и плейлисты, а мёртвые при перепроверке удаляет и из deep-data.
Ежедневный scan.py должен вызывать это слияние (см. README, раздел
«Порядок публикации»), иначе на следующее утро лёгкий скан затёр бы находки.

Работает на бесплатном GitHub Actions публичного репозитория раз в неделю:
4 параллельных контекста Chromium, общий бюджет времени по умолчанию
50 минут. Локально настоящий браузер не проверялся: первая проверка —
ручной Run workflow на GitHub.
"""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

HERE = Path(__file__).parent

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
VLC_UA = "VLC/3.0.21 LibVLC/3.0.21"
ACCEPT_LANGUAGE = "ru,ro;q=0.9,en;q=0.8"

# Те же правила, что в scan.py: реклама/аналитика эфиром не являются даже
# при доверии происхождению с официального сайта.
AD_STREAM_MARKERS = ("doubleclick", "googlesyndication", "google-analytics",
                     "googletagmanager", "googleadservices", "facebook.",
                     "instagram.", "tiktok.", "hotjar", "mc.yandex",
                     "yandex.metrika", "adservice", "adsystem",
                     "amazon-adsystem", "adnxs", "criteo", "taboola",
                     "outbrain")
VOD_MARKERS = (".mp4/", "/vod/", "/archive/", "/clips/", "/img/",
               "/uploads/", "/wp-content/uploads/")
TOKEN_PARAMS = {
    "token", "access_token", "auth", "auth_token", "authorization",
    "signature", "sig", "sign", "hash", "key", "secret", "session",
    "sessionid", "sid", "expires", "expire", "exp", "expiry",
    "hdnea", "hdntl", "wmsauthsign", "acl", "e", "s",
}
STREAM_CONTENT_TYPES = ("application/vnd.apple.mpegurl",
                        "application/x-mpegurl",
                        "application/dash+xml")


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
    """Ключ дедупликации: один адрес — один раз, без токенов и utm-мусора."""
    p = urlparse(strip_token_params(url))
    q = [(k, v) for k, v in parse_qsl(p.query) if not k.startswith("utm_")]
    return (f"https://{(p.hostname or '').lower()}{p.path}"
            + (("?" + urlencode(sorted(q))) if q else ""))


def stream_format(url):
    return "dash" if urlparse(url).path.lower().endswith(".mpd") else "hls"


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


def channel_key(country, name):
    return f"{(country or '').strip()}|{(name or '').strip().lower()}"


def reject_reason(url, content_type=""):
    """Почему сетевой адрес не кандидат в поток, или None, если кандидат.

    Кандидат — .m3u8/.mpd (или манифест по Content-Type без расширения),
    найденный браузером на официальной странице канала. Реклама, VOD и
    токен, зашитый в путь, отрезаются сразу: такой адрес без токена не
    сохранить, а с токеном нельзя."""
    if not url or not url.lower().startswith(("http://", "https://")):
        return "not_http"
    low = url.lower()
    path = urlparse(url).path.lower()
    is_manifest = path.endswith((".m3u8", ".mpd")) or any(
        ct in (content_type or "").lower() for ct in STREAM_CONTENT_TYPES)
    if not is_manifest:
        return "not_stream"
    if any(m in low for m in AD_STREAM_MARKERS):
        return "ad_or_analytics"
    if re.search(r"/(?:token|auth|signature)/", path):
        return "token_in_path"
    if any(v in low for v in VOD_MARKERS):
        return "vod"
    if re.search(r"/b/c/\d+\.(?:m3u8|mpd)", low):
        return "vod_clip"
    if re.search(r"/20\d\d/\d{1,2}/\d{1,2}/", path):
        return "vod_dated"
    return None


class CandidateCollector:
    """Собирает кандидатов из сетевых событий браузера одной страницы.

    Отдельный класс без Playwright, чтобы логику можно было тестировать
    моками сетевых событий без настоящего браузера."""

    def __init__(self):
        self.candidates = {}          # normalize_stream -> чистый адрес
        self.stats = {"requests_seen": 0, "accepted": 0, "rejected": {}}

    def _bump_reject(self, reason):
        self.stats["rejected"][reason] = self.stats["rejected"].get(reason, 0) + 1

    def handle(self, url, content_type=""):
        """Одно сетевое событие. Возвращает чистый адрес кандидата или None."""
        self.stats["requests_seen"] += 1
        reason = reject_reason(url, content_type)
        if reason:
            if reason != "not_stream":
                self._bump_reject(reason)
            return None
        clean = strip_token_params(url)
        key = normalize_stream(clean)
        if key not in self.candidates:
            self.candidates[key] = clean
            self.stats["accepted"] += 1
        return clean

    def urls(self):
        return list(self.candidates.values())


def manifest_drm_reason(text, fmt):
    """DRM в манифесте: такой поток внешний плеер без лицензии не сыграет,
    обхода нет. Обычный HLS AES-128 с открытым ключом DRM не считается."""
    low = (text or "").lower()
    if fmt == "dash":
        if "<contentprotection" in low or "widevine" in low or "playready" in low:
            return "drm_dash"
    else:
        if "sample-aes" in low or "fairplay" in low or "skd://" in low:
            return "drm_hls"
    return None


def _get(url, headers, timeout, limit=65536, range_bytes=None):
    h = dict(headers)
    if range_bytes:
        h["Range"] = f"bytes=0-{range_bytes - 1}"
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(limit)


def _first_segment(manifest, base, fmt):
    if fmt == "dash":
        m = (re.search(r'<SegmentURL[^>]+media=["\']([^"\']+)["\']', manifest)
             or re.search(r'<Initialization[^>]+sourceURL=["\']([^"\']+)["\']', manifest)
             or re.search(r'<BaseURL>([^<]+)</BaseURL>', manifest))
        if not m or "$" in m.group(1):
            return None
        return urljoin(base, m.group(1).strip())
    uris = [ln.strip() for ln in manifest.splitlines()
            if ln.strip() and not ln.strip().startswith("#")]
    return urljoin(base, uris[0]) if uris else None


def _check_once(url, headers, timeout):
    """Манифест + первый вариант/сегмент. (ok, status, detail)."""
    try:
        status, body = _get(url, headers, timeout)
    except urllib.error.HTTPError as e:
        return False, e.code, f"http_{e.code}"
    except Exception as e:  # noqa: BLE001 - диагностика, а не падение скана
        return False, None, type(e).__name__
    if status != 200:
        return False, status, f"http_{status}"
    text = body.decode("utf-8", "ignore")
    fmt = stream_format(url)
    if fmt == "dash" and "<MPD" not in text:
        return False, status, "not_dash_manifest"
    if fmt == "hls" and "#EXTM3U" not in text:
        return False, status, "not_hls_manifest"
    drm = manifest_drm_reason(text, fmt)
    if drm:
        return False, status, drm
    seg = _first_segment(text, url, fmt)
    if not seg or seg == url:
        return True, status, "manifest_only"
    try:
        seg_status, seg_body = _get(seg, headers, timeout,
                                    limit=8192, range_bytes=8192)
    except urllib.error.HTTPError as e:
        return False, e.code, f"segment_http_{e.code}"
    except Exception as e:  # noqa: BLE001
        return False, None, f"segment_{type(e).__name__}"
    if seg_status in (200, 206) and seg_body:
        inner_text = seg_body.decode("utf-8", "ignore")
        if inner_text.lstrip().startswith("#EXTM3U"):
            inner = _first_segment(inner_text, seg, "hls")
            if inner and inner != seg:
                try:
                    st2, body2 = _get(inner, headers, timeout,
                                      limit=8192, range_bytes=8192)
                    if st2 in (200, 206) and body2:
                        return True, status, "segment_ok"
                    return False, st2, f"segment_http_{st2}"
                except urllib.error.HTTPError as e:
                    return False, e.code, f"segment_http_{e.code}"
                except Exception as e:  # noqa: BLE001
                    return False, None, f"segment_{type(e).__name__}"
        return True, status, "segment_ok"
    return False, seg_status, f"segment_http_{seg_status}"


def check_stream_detail(url, timeout=10, referer=None):
    """Проверка как в scan.py/VLC: без Referer -> с Referer официального
    сайта -> браузерный UA. Токенов в адресе уже нет; 403/DRM — отказ."""
    attempts = [({"User-Agent": VLC_UA,
                  "Accept-Language": ACCEPT_LANGUAGE}, False, False)]
    if referer:
        attempts.append(({"User-Agent": VLC_UA,
                          "Accept-Language": ACCEPT_LANGUAGE,
                          "Referer": referer}, True, False))
        attempts.append(({"User-Agent": BROWSER_UA,
                          "Accept-Language": ACCEPT_LANGUAGE,
                          "Referer": referer}, True, True))
    attempts.append(({"User-Agent": BROWSER_UA,
                      "Accept-Language": ACCEPT_LANGUAGE}, False, True))
    last_status, last_detail = None, "not_checked"
    for headers, need_ref, need_ua in attempts:
        ok, status, detail = _check_once(url, headers, timeout)
        if ok:
            return {"ok": True, "status": status, "detail": detail,
                    "referer": referer if need_ref else None,
                    "user_agent": BROWSER_UA if need_ua else None}
        last_status, last_detail = status, detail
        if status == 404 or detail.startswith("drm"):
            break
    return {"ok": False, "status": last_status, "detail": last_detail,
            "referer": None, "user_agent": None}


def score_stream(entry):
    """Лучший поток канала: HLS без заголовков (играет и на телевизоре)
    выше HLS с Referer/UA, DASH последним."""
    fmt = entry.get("format") or stream_format(entry["url"])
    score = 0
    if fmt == "hls":
        score += 40
    if not entry.get("referer"):
        score += 20
    if not entry.get("user_agent"):
        score += 10
    path = urlparse(entry["url"]).path.lower()
    if any(w in path for w in ("master", "playlist", "index", "live")):
        score += 5
    if any(w in path for w in ("chunklist", "media_", "variant")):
        score -= 5
    return score


def best_stream(entries):
    alive = [e for e in entries if e.get("alive", True)]
    return max(alive, key=score_stream) if alive else None


def select_channels(sources, data, deep=None):
    """Каналы для глубокого скана: без живого потока в data.json плюс те,
    у кого есть кандидат в deep-data (их надо перепроверить/переискать,
    если кандидат умер). Каналы с потоком лёгкого скана не трогаем."""
    with_stream = set()
    for item in (data or {}).get("channels", []):
        if any(s.get("alive", True) for s in item.get("streams", [])):
            with_stream.add(channel_key(item.get("country"), item.get("name")))
    deep_keys = set((deep or {}).get("channels", {}).keys())
    out = []
    for ch in (sources or {}).get("channels", []):
        if is_eu_banned(ch):
            continue  # запрет ЕС
        key = channel_key(ch.get("country"), ch.get("name"))
        if key not in with_stream or key in deep_keys:
            out.append(ch)
    return out


def dedup_global(found):
    """found: список (channel, entry). Один адрес — одному каналу: тому,
    чьё название лучше совпадает с адресом (страница-список каналов может
    раздать одинаковые потоки всем). Возвращает dict key -> entry."""
    by_url = {}
    for ch, entry in found:
        by_url.setdefault(normalize_stream(entry["url"]), []).append((ch, entry))

    def name_score(ch, url):
        name = re.sub(r"[^a-z0-9]+", "", (ch.get("name") or "").lower())
        host_path = re.sub(r"[^a-z0-9]+", "", url.lower())
        return 1 if name and name in host_path else 0

    out = {}
    for group in by_url.values():
        group.sort(key=lambda pair: name_score(pair[0], pair[1]["url"]),
                   reverse=True)
        ch, entry = group[0]
        key = channel_key(ch.get("country"), ch.get("name"))
        current = out.get(key)
        if current is None or score_stream(entry) > score_stream(current):
            out[key] = entry
    return out


def apply_scan_results(previous_deep, results, now_iso):
    """Собирает новый deep-data из результатов глубокого скана.

    results: dict key -> {channel, stream|None, reason, debug, scanned}.
    Канал, который не сканировали (бюджет времени), сохраняет старого
    кандидата. Сканировали и ничего живого не нашли — старый кандидат
    остаётся только если его перепроверка в results помечена alive
    (это решает вызывающий код проверкой check_stream_detail)."""
    prev = (previous_deep or {}).get("channels", {})
    channels = {}
    for key, old in prev.items():
        if key not in results:
            channels[key] = old
    for key, res in results.items():
        stream = res.get("stream")
        if stream:
            old = prev.get(key, {})
            channels[key] = {
                "name": res["channel"].get("name"),
                "country": res["channel"].get("country"),
                "stream": stream,
                "source_page": res.get("source_page"),
                "found_at": old.get("found_at") or now_iso,
                "last_checked": now_iso,
                "reason": res.get("reason", "поток найден глубоким сканом браузера"),
                "debug": res.get("debug", {}),
            }
    return {"updated": now_iso,
            "note": ("Кандидаты глубокого еженедельного скана браузером: "
                     "только официальные бесплатные каналы, токены не "
                     "сохраняются, DRM/403 отбрасываются. Живые кандидаты "
                     "вливаются в data.json и плейлисты, мёртвые при "
                     "перепроверке удаляются."),
            "count": len(channels),
            "channels": channels}


def merge_deep_into_data(data, deep, sources=None, checker=None, now_iso=None):
    """Вливает deep-кандидаты в data лёгкого скана.

    * каждый кандидат перепроверяется checker(url, referer) без токена;
      мёртвый удаляется из deep и в data не попадает;
    * канал с потоком лёгкого скана не перезаписывается;
    * канал без потока получает лучший живой deep-поток с пометкой
      source="deep";
    * канал из sources, отсутствующий в data (старый data.json), добавляется.
    Возвращает (data, deep, stats). checker по умолчанию —
    check_stream_detail этого модуля; scan.py может передать свой."""
    checker = checker or (lambda url, referer=None: check_stream_detail(url, referer=referer))
    now_iso = now_iso or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    data = json.loads(json.dumps(data or {"channels": []}))
    deep = json.loads(json.dumps(deep or {"channels": {}}))
    items = data.setdefault("channels", [])
    items[:] = [i for i in items if not is_eu_banned(i)]  # запрет ЕС
    if isinstance(deep.get("channels"), dict):
        deep["channels"] = {k: v for k, v in deep["channels"].items()
                            if not is_eu_banned(v)}
    by_key = {channel_key(i.get("country"), i.get("name")): i for i in items}
    if sources:
        for ch in sources.get("channels", []):
            if is_eu_banned(ch):
                continue  # запрет ЕС
            key = channel_key(ch.get("country"), ch.get("name"))
            if key not in by_key:
                item = {k: ch.get(k) for k in
                        ("name", "country", "category", "ads", "lang",
                         "site", "watch") if ch.get(k) is not None}
                item.update({"streams": [], "status": "смотреть на официальном сайте",
                             "errors": []})
                items.append(item)
                by_key[key] = item
    stats = {"deep_checked": 0, "deep_alive": 0, "deep_dead_removed": 0,
             "merged": 0, "kept_light": 0}
    for key in list(deep.get("channels", {}).keys()):
        cand = deep["channels"][key]
        stream = cand.get("stream") or {}
        url = strip_token_params(stream.get("url") or "")
        if not url:
            del deep["channels"][key]
            stats["deep_dead_removed"] += 1
            continue
        stats["deep_checked"] += 1
        detail = checker(url, referer=cand.get("source_page"))
        if not detail.get("ok"):
            del deep["channels"][key]
            stats["deep_dead_removed"] += 1
            continue
        stats["deep_alive"] += 1
        found = str(cand.get("found_at") or now_iso)[:10]
        try:
            age = (datetime.strptime(now_iso[:10], "%Y-%m-%d").date()
                   - datetime.strptime(found, "%Y-%m-%d").date()).days
        except ValueError:
            found, age = now_iso[:10], 0
        entry = {"url": url, "alive": True,
                 "format": stream.get("format") or stream_format(url),
                 "source": "deep", "first_seen": found,
                 "new": 0 <= age <= 5}
        if detail.get("referer"):
            entry["referer"] = detail["referer"]
        if detail.get("user_agent"):
            entry["user_agent"] = detail["user_agent"]
        cand["stream"] = entry
        cand["last_checked"] = now_iso
        item = by_key.get(key)
        if item is None:
            continue
        if any(s.get("alive", True) for s in item.get("streams", [])):
            stats["kept_light"] += 1
            continue
        item["streams"] = [entry]
        item["status"] = "поток найден глубоким сканом браузера"
        item["reason"] = "поток найден глубоким сканом браузера и отвечает плееру без токена"
        stats["merged"] += 1
    deep["count"] = len(deep.get("channels", {}))
    deep["updated"] = now_iso
    data["count"] = len(items)
    data["with_stream"] = sum(1 for i in items if i.get("streams"))
    return data, deep, stats


# --------------------------------------------------------------------------
# Браузерная часть (Playwright). Импорт внутри функции: тесты логики и
# --merge-only работают без установленного Playwright.
# --------------------------------------------------------------------------

PLAY_SELECTORS = [
    "button[aria-label*='play' i]", "[aria-label*='play' i]",
    "button[title*='play' i]", ".vjs-big-play-button",
    ".plyr__control--overlaid", ".jw-icon-playback", ".fp-play",
    "[class*='play-button' i]", "[class*='play_button' i]",
    "[class*='btn-play' i]", "[id*='play' i]",
    "button:has-text('Play')", "button:has-text('Смотреть')",
    "button:has-text('Прямой эфир')", "button:has-text('Эфир')",
    "button:has-text('Live')", "button:has-text('Direct')",
    "a:has-text('Прямой эфир')", "a:has-text('Смотреть онлайн')",
]
CONSENT_SELECTORS = [
    "button:has-text('Reject')", "button:has-text('Decline')",
    "button:has-text('Отклонить')", "button:has-text('Respinge')",
    "button[aria-label*='close' i]", "[class*='cookie' i] button",
]


async def _try_click(page, selectors, timeout_ms=1200):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if await loc.count() and await loc.is_visible():
                await loc.click(timeout=timeout_ms)
                return sel
        except Exception:  # noqa: BLE001 - селектор не подошёл, идём дальше
            continue
    return None


async def _play_videos(page):
    """Mute + play всем <video> страницы и iframe: автоплей со звуком
    браузер режет, без звука плеер обычно стартует и запрашивает поток."""
    for frame in page.frames:
        try:
            await frame.evaluate(
                """() => { for (const v of document.querySelectorAll('video')) {
                       v.muted = true; v.volume = 0;
                       const p = v.play(); if (p) p.catch(() => {});
                   } }""")
        except Exception:  # noqa: BLE001 - чужой iframe мог запретить доступ
            continue


async def scan_channel_browser(browser, ch, deadline, checker=None):
    """Один канал настоящим браузером. Возвращает результат для
    apply_scan_results: лучший живой поток или честная причина отказа."""
    checker = checker or check_stream_detail
    collector = CandidateCollector()
    pages = [p for p in dict.fromkeys([ch.get("watch"), ch.get("site")]) if p]
    source_page = pages[0] if pages else None
    context = await browser.new_context(
        user_agent=BROWSER_UA, locale="ru-RU", timezone_id="Europe/Berlin",
        viewport={"width": 1366, "height": 768},
        extra_http_headers={"Accept-Language": ACCEPT_LANGUAGE})
    page = await context.new_page()
    page.on("request", lambda req: collector.handle(req.url))
    page.on("response", lambda resp: collector.handle(
        resp.url, (resp.headers or {}).get("content-type", "")))
    error = None
    try:
        for url in pages:
            if time.monotonic() > deadline:
                break
            source_page = url
            try:
                await page.goto(url, wait_until="domcontentloaded",
                                timeout=25000)
            except Exception as e:  # noqa: BLE001
                error = type(e).__name__
                continue
            await page.wait_for_timeout(2500)
            await _try_click(page, CONSENT_SELECTORS, timeout_ms=800)
            await _play_videos(page)
            await _try_click(page, PLAY_SELECTORS)
            await _play_videos(page)
            # ждём сетевые запросы плеера, но не дольше дедлайна канала
            wait_until = min(deadline, time.monotonic() + 14)
            while time.monotonic() < wait_until:
                if collector.urls():
                    await page.wait_for_timeout(2500)  # добрать варианты
                    break
                await page.wait_for_timeout(700)
            if collector.urls():
                break
    finally:
        await context.close()

    alive, dead = [], {}
    for url in collector.urls():
        detail = await asyncio.to_thread(checker, url, referer=source_page)
        if detail.get("ok"):
            entry = {"url": url, "alive": True, "format": stream_format(url),
                     "source": "deep"}
            if detail.get("referer"):
                entry["referer"] = detail["referer"]
            if detail.get("user_agent"):
                entry["user_agent"] = detail["user_agent"]
            alive.append(entry)
        else:
            key = detail.get("detail") or "dead"
            dead[key] = dead.get(key, 0) + 1
    best = best_stream(alive)
    if best:
        reason = "поток найден глубоким сканом браузера и отвечает плееру без токена"
    elif dead and any("403" in k for k in dead):
        reason = ("поток найден браузером, но сервер отвечает 403 внешнему "
                  "плееру: геоблок или защита, не обходим")
    elif dead and any(k.startswith("drm") for k in dead):
        reason = "поток защищён DRM: внешний плеер без лицензии его не сыграет"
    elif collector.urls():
        reason = "найденные браузером адреса не отвечают плееру без токена"
    elif error:
        reason = f"официальный сайт не открылся в браузере робота ({error})"
    else:
        reason = ("браузер не увидел запроса потока: плеер мог не стартовать "
                  "без согласия, входа или из-за геоблока")
    debug = dict(collector.stats)
    debug["dead"] = dead
    return {"channel": ch, "stream": best, "source_page": source_page,
            "reason": reason, "debug": debug, "scanned": True}


async def run_deep_scan(channels, concurrency=4, budget_s=50 * 60,
                        checker=None):
    """Параллельный глубокий скан с общим бюджетом времени."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("Playwright не установлен: pip install playwright && "
              "playwright install chromium --with-deps", file=sys.stderr)
        raise SystemExit(2)
    deadline = time.monotonic() + budget_s
    semaphore = asyncio.Semaphore(concurrency)
    results = {}

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=[
            "--mute-audio", "--autoplay-policy=no-user-gesture-required",
            "--disable-dev-shm-usage", "--no-sandbox"])

        async def worker(ch):
            async with semaphore:
                if time.monotonic() > deadline:
                    return  # не сканировали: старый кандидат сохранится
                channel_deadline = min(deadline, time.monotonic() + 75)
                try:
                    res = await asyncio.wait_for(
                        scan_channel_browser(browser, ch, channel_deadline,
                                             checker=checker),
                        timeout=max(5, channel_deadline - time.monotonic()))
                except Exception as e:  # noqa: BLE001
                    res = {"channel": ch, "stream": None,
                           "source_page": ch.get("watch"),
                           "reason": f"глубокий скан не удался ({type(e).__name__})",
                           "debug": {}, "scanned": True}
                results[channel_key(ch.get("country"), ch.get("name"))] = res

        await asyncio.gather(*(worker(ch) for ch in channels))
        await browser.close()
    return results


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - отсутствующий файл = пустые данные
        return default


def write_outputs(base, data, deep):
    """Пишет deep-data.json, data.json и плейлисты. Плейлисты строит
    scan.py рядом (тот же build_playlist, что у ежедневного робота);
    если scan.py рядом нет, честно пишем только JSON."""
    base = Path(base)
    (base / "deep-data.json").write_text(
        json.dumps(deep, ensure_ascii=False, indent=1), encoding="utf-8")
    (base / "data.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    written = ["deep-data.json", "data.json"]
    try:
        sys.path.insert(0, str(base))
        import scan as light_scan  # noqa: PLC0415 - рядом в репозитории
        updated = data.get("updated", "")
        vlc_text, vlc_n = light_scan.build_playlist(
            data["channels"], updated, variant="vlc")
        tv_text, tv_n = light_scan.build_playlist(
            data["channels"], updated, variant="tv")
        data["playlist_vlc"] = vlc_n
        data["playlist_tv"] = tv_n
        data["playlist_universal"] = tv_n
        (base / "data.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        (base / "playlist.m3u").write_text(tv_text, encoding="utf-8")
        (base / "playlist.m3u8").write_text(tv_text, encoding="utf-8")
        (base / "playlist-tv.m3u").write_text(tv_text, encoding="utf-8")
        (base / "playlist-vlc.m3u").write_text(vlc_text, encoding="utf-8")
        written += ["playlist.m3u", "playlist.m3u8",
                    "playlist-tv.m3u", "playlist-vlc.m3u"]
    except Exception as e:  # noqa: BLE001
        print(f"scan.py рядом не найден, плейлисты не переписаны: {e}",
              file=sys.stderr)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        subprocess.run(["git", "-C", str(base), "add", "--", *written],
                       check=False)
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description="Глубокий IPTV-скан браузером")
    ap.add_argument("--dir", default=str(HERE),
                    help="папка сканера (sources.json/data.json/deep-data.json)")
    ap.add_argument("--limit", type=int, default=0,
                    help="ограничить число каналов (0 = все без потока)")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--budget-minutes", type=int, default=50)
    ap.add_argument("--merge-only", action="store_true",
                    help="без браузера: только влить deep-data в data/плейлисты")
    ap.add_argument("--dry-run", action="store_true",
                    help="ничего не писать, только показать план/результат")
    args = ap.parse_args(argv)

    base = Path(args.dir)
    sources = load_json(base / "sources.json", {"channels": []})
    data = load_json(base / "data.json", {"channels": []})
    deep = load_json(base / "deep-data.json", {"channels": {}})
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    if not args.merge_only:
        channels = select_channels(sources, data, deep)
        if args.limit:
            channels = channels[:args.limit]
        print(f"глубокий скан: каналов без потока {len(channels)}, "
              f"параллельно {args.concurrency}, бюджет {args.budget_minutes} мин")
        if args.dry_run:
            for ch in channels:
                print(f"  {ch.get('country')} · {ch.get('name')}: "
                      f"{ch.get('watch') or ch.get('site')}")
            return 0
        results = asyncio.run(run_deep_scan(
            channels, concurrency=args.concurrency,
            budget_s=args.budget_minutes * 60))
        # глобальная дедупликация: один адрес — одному каналу
        found = [(res["channel"], res["stream"]) for res in results.values()
                 if res.get("stream")]
        owners = dedup_global(found)
        for key, res in results.items():
            if res.get("stream") and owners.get(key) is not res["stream"]:
                if key in owners:
                    res["stream"] = owners[key]
                else:
                    res["stream"] = None
                    res["reason"] = ("тот же адрес потока отнесён к другому "
                                     "каналу при дедупликации")
        deep = apply_scan_results(deep, results, now_iso)
        found_n = sum(1 for r in results.values() if r.get("stream"))
        print(f"просканировано {len(results)}, с живым потоком {found_n}")

    data, deep, stats = merge_deep_into_data(
        data, deep, sources=sources, now_iso=now_iso)
    print(f"слияние: {stats}, каналов в deep-data {deep['count']}, "
          f"с потоком всего {data['with_stream']}/{data['count']}")
    if args.dry_run:
        return 0
    written = write_outputs(base, data, deep)
    print("записано:", ", ".join(written))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
