#!/usr/bin/env python3
"""IPTV-сканер официальных бесплатных каналов MD/RO/RU.
Ищет .m3u8 только на официальных доменах каналов из sources.json.
Пиратские пакеты и чужие сайты не сканируются. Работает на GitHub без Muse."""
import json, re, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urljoin

HERE = Path(__file__).parent
UA = {"User-Agent": "Mozilla/5.0 (compatible; official-channel-check/1.0)"}
M3U8 = re.compile(r"""https?://[^\s"'<>\\]+?\.m3u8(?:\?[^\s"'<>\\]*)?""", re.I)
ADS_ORDER = {"мало рекламы": 0, "средне": 1, "много рекламы": 2}
CAT_ORDER = {"Культура": 0, "Познавательные": 1, "Кино и сериалы": 2, "Развлекательные": 3}

def host_ok(url, domains):
    h = (urlparse(url).hostname or "").lower()
    return any(h == d or h.endswith("." + d) for d in domains)

def fetch(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(600_000).decode("utf-8", "ignore")

def extract_streams(html, base, domains):
    text = (html or "").replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/")
    out = []
    for m in M3U8.findall(text):
        u = urljoin(base, m)
        if ".mp4/" in u:  # видео-файл по запросу, не прямой эфир
            continue
        if host_ok(u, domains) and u not in out:
            out.append(u)
    return out[:3]

SCRIPT = re.compile(r"""<script[^>]+src=["']([^"']+)["']""", re.I)
def script_urls(html, base, domains, limit=6):
    out=[]
    for src in SCRIPT.findall(html or ""):
        u=urljoin(base, src)
        if host_ok(u, domains) and u not in out:
            out.append(u)
    return out[:limit]

def check_stream(url, timeout=10):
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            head = r.read(4096).decode("utf-8", "ignore")
            return r.status == 200 and "#EXTM3U" in head
    except Exception:
        return False

def scan_channel(ch, fetch_fn=fetch, check_fn=check_stream):
    item = dict(ch)
    item.pop("domains", None)
    streams, errors = [], []
    for page in dict.fromkeys([ch.get("watch"), ch.get("site")]):
        if not page:
            continue
        try:
            status, html = fetch_fn(page)
            if status == 200:
                streams += [s for s in extract_streams(html, page, ch["domains"]) if s not in streams]
                # адреса потоков часто лежат в коде скриптов официального сайта
                for js in script_urls(html, page, ch["domains"]):
                    try:
                        st2, code = fetch_fn(js)
                        if st2 == 200:
                            streams += [s for s in extract_streams(code, js, ch["domains"]) if s not in streams]
                    except Exception:
                        pass
        except Exception as e:
            errors.append(f"{page}: {type(e).__name__}")
    item["streams"] = [{"url": s, "alive": bool(check_fn(s))} for s in streams[:3]]
    item["status"] = "поток найден на официальном сайте" if streams else "смотреть на официальном сайте"
    item["errors"] = errors
    return item

def main():
    src = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    items = [scan_channel(ch) for ch in src["channels"]]
    COUNTRY_ORDER = {"Молдова": 0, "Румыния": 1, "Россия": 2}
    items.sort(key=lambda x: (COUNTRY_ORDER.get(x["country"], 9), ADS_ORDER.get(x["ads"], 9), CAT_ORDER.get(x["category"], 9), x["name"]))
    data = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "note": "Только официальные бесплатные каналы. Потоки ищутся только на официальных сайтах каналов; пиратские адреса не собираются. Часть каналов может быть недоступна из Германии по правам (геоблок) — тогда честно смотреть на официальном сайте.",
            "count": len(items),
            "with_stream": sum(1 for i in items if i["streams"]),
            "channels": items}
    (HERE / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["#EXTM3U"]
    for i in items:
        for s in i["streams"]:
            if s["alive"]:
                lines.append(f'#EXTINF:-1 group-title="{i["country"]} · {i["category"]}",{i["name"]}')
                lines.append(s["url"])
    (HERE / "playlist.m3u").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"channels={len(items)} with_stream={data['with_stream']}")

if __name__ == "__main__":
    main()
