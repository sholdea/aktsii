#!/usr/bin/env python3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from collect import score, parse_feed

assert score("ETF Sparplan für Anfänger") >= 2
assert score("Garantiert schnell reich mit Signalen") == -1
assert score("Wetter morgen in Straubing") == 0
xml = """<rss><channel>
<item><title>ETF Sparplan erklärt</title><link>https://example.org/1</link></item>
<item><title>Garantiert Millionär Webinar</title><link>https://example.org/2</link></item>
<item><title>Regen am Wochenende</title><link>https://example.org/3</link></item>
</channel></rss>"""
items = parse_feed(xml, "test")
assert len(items) == 1 and items[0]["link"].endswith("/1"), items
print("PASS income-collector")
