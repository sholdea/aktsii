#!/usr/bin/env python3
"""Сборщик заголовков о заработке/инвестициях без Muse.

Читает публичные RSS, фильтрует мусор по словам, пишет короткий список
income-collector/data.json и headlines.md. Анализ и выбор — человек/Muse
по короткому списку, поэтому токенов мало. Доход не обещается.
"""
import json, re, sys, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
POSITIVE = ["etf", "sparplan", "investieren", "anlage", "dividende", "index",
            "künstliche intelligenz", "automatisierung", "passives einkommen",
            "nebenverdienst", "geld verdienen", "trading", "aktien",
            "investment", "passive income", "automation", "ai agent"]
NEGATIVE = ["garantiert", "schnell reich", "signal", "webinar", "coaching",
            "kurs kaufen", "millionär", "geheim", "risiko los", "risikolos",
            "guaranteed", "get rich", "signals", "course", "masterclass"]
MAX_ITEMS = 20

def score(title):
    t = title.lower()
    if any(n in t for n in NEGATIVE):
        return -1
    return sum(1 for p in POSITIVE if p in t)

def parse_feed(xml_text, source):
    items = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        for title, link in re.findall(r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>\s*<link>(.*?)</link>', xml_text, re.S):
            title = re.sub(r'<[^>]+>', '', title).strip()
            s = score(title)
            if title and s > 0:
                items.append({"title": title, "link": link.strip(), "source": source, "score": s})
        return items
    for node in root.iter():
        if node.tag.rsplit('}', 1)[-1] not in ('item', 'entry'):
            continue
        title = link = ''
        for child in node:
            tag = child.tag.rsplit('}', 1)[-1]
            if tag == 'title' and child.text:
                title = child.text.strip()
            elif tag == 'link':
                link = (child.text or child.get('href') or '').strip()
        s = score(title)
        if title and s > 0:
            items.append({"title": title, "link": link, "source": source, "score": s})
    return items

def main():
    sources = json.loads((HERE / 'sources.json').read_text(encoding='utf-8'))
    all_items, errors = [], []
    for src in sources:
        try:
            req = urllib.request.Request(src['url'], headers={'User-Agent': 'income-collector/1.0'})
            with urllib.request.urlopen(req, timeout=20) as r:
                xml_text = r.read().decode('utf-8', 'replace')
            all_items += parse_feed(xml_text, src['name'])
        except Exception as e:  # источник упал — честно в отчёт, не падаем
            errors.append(f"{src['name']}: {e}")
    seen, uniq = set(), []
    for it in sorted(all_items, key=lambda x: -x['score']):
        key = re.sub(r'\W+', '', it['title'].lower())
        if key not in seen:
            seen.add(key); uniq.append(it)
    uniq = uniq[:MAX_ITEMS]
    now = datetime.now(timezone.utc).isoformat()
    (HERE / 'data.json').write_text(json.dumps(
        {"updated": now, "items": uniq, "errors": errors}, ensure_ascii=False, indent=1), encoding='utf-8')
    lines = [f"# Заголовки после фильтра · {now}", ""]
    lines += [f"- [{it['title']}]({it['link']}) · {it['source']} · балл {it['score']}" for it in uniq]
    if errors:
        lines += ["", "Ошибки источников:"] + [f"- {e}" for e in errors]
    (HERE / 'headlines.md').write_text("\n".join(lines) + "\n", encoding='utf-8')
    print(f"items={len(uniq)} errors={len(errors)}")
    return 0

if __name__ == '__main__':
    sys.exit(main())
