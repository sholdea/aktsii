#!/usr/bin/env python3
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from collect import score, parse_feed, translate_ru, translate_title, detect_lang, applies_de, MIN_SCORE

# Сильный признак проходит один, два средних проходят вместе.
assert score("ETF Sparplan für Anfänger") >= MIN_SCORE
assert score("Passive income with an index fund") >= MIN_SCORE
assert score("Investing in dividend stocks for retirement") >= MIN_SCORE
assert score("Altersvorsorgedepot ab 2027") >= MIN_SCORE
# Один слабый признак и мусор больше не проходят.
assert score("Aktien steigen heute") < MIN_SCORE
assert score("Angriffe auf Telefonanlagen in Deutschland") < MIN_SCORE
assert score("Günstiger Projektor im Test") < MIN_SCORE
assert score("Wetter morgen in Straubing") < MIN_SCORE
# Обман отсекается целиком.
assert score("Garantiert schnell reich mit Signalen") == -1
assert score("Secret trick: guaranteed passive income") == -1
xml = """<rss><channel>
<item><title>ETF Sparplan erklärt</title><link>https://example.org/1</link></item>
<item><title>Garantiert Millionär Webinar</title><link>https://example.org/2</link></item>
<item><title>Regen am Wochenende</title><link>https://example.org/3</link></item>
<item><title>Aktien im Plus</title><link>https://example.org/4</link></item>
</channel></rss>"""
items = parse_feed(xml, "test", "Europe")
assert len(items) == 1 and items[0]["link"].endswith("/1"), items
assert items[0]["region"] == "Europe"
# Источники: все четыре региона на месте, адреса не пустые и без дублей.
sources = json.loads((Path(__file__).resolve().parent / "sources.json").read_text(encoding="utf-8"))
assert {s["region"] for s in sources} == {"Europe", "USA", "Asia", "Australia", "Forums", "GitHub", "Russia", "Romania", "Moldova", "Belarus"}, sources
assert len(sources) >= 16
assert len({s.get("url") or s.get("query") for s in sources}) == len(sources)
assert all(s.get("url", "https://").startswith("https://") for s in sources)
assert any(s.get("type") == "github" for s in sources)
assert any("reddit.com" in s.get("url", "") for s in sources)
assert any(s.get("type") == "hn" for s in sources)
# Словарный перевод на русский без ИИ: фразы, слова, незнакомое не трогаем.
assert translate_ru("Passive income with an index fund") == "Пассивный доход с индексный фонд"
assert translate_ru("ETF Sparplan für Anfänger") == "ETF план накоплений для начинающих"
assert "инвесторы" in translate_ru("Investors turn selective").lower()
assert "Meta" in translate_ru("Verbraucherzentrale mahnt Meta wegen KI-Agent Muse ab")
assert items[0]["title_ru"] and "план накоплений" in items[0]["title_ru"]
# Бесплатный машинный переводчик: сервис, второй сервис, словарный запасной.
assert detect_lang("ETF Sparplan für Anfänger") == "de"
assert detect_lang("Investors turn selective") == "en"
out, src = translate_title("Investors turn selective",
    fetch=lambda url: '[[["Инвесторы стали осторожнее","Investors turn selective",null,null,3]]]')
assert (out, src) == ("Инвесторы стали осторожнее", "google"), (out, src)
def flaky(url):
    if "googleapis" in url:
        raise OSError("down")
    return '{"responseData":{"translatedText":"Инвесторы стали осторожнее"}}'
out, src = translate_title("Investors turn selective", fetch=flaky)
assert (out, src) == ("Инвесторы стали осторожнее", "mymemory"), (out, src)
def dead(url):
    raise OSError("down")
out, src = translate_title("ETF Sparplan für Anfänger", fetch=dead)
assert src == "dictionary" and "план накоплений" in out, (out, src)
# Чужие льготы отсекаются целиком: из Германии недоступны.
assert score("The Saver's Match starts in 2027, get $1,000 for retirement") == -1
assert score("Should I dip into my 401(k) to pay credit-card debt?") == -1
assert score("Roth IRA dividend stocks for retirement") == -1
assert score("Superannuation savings and pension income") == -1
# Применимость из Германии: немецкие программы и переносимые идеи — да,
# чужие рыночные новости — только идея, проверить.
assert applies_de("Altersvorsorgedepot ab 2027", "Europe")
assert applies_de("ETF Sparplan für Anfänger", "Europe")
assert applies_de("Passive income with an AI agent", "USA")
assert not applies_de("Hong Kong stocks deepen losses", "Asia")
assert not applies_de("Investors turn selective on Japan tech", "Asia")
assert items[0]["applies_de"] is True
# Страница: кнопка «мне интересно», localStorage, бейджи, noindex один раз.
html = (Path(__file__).resolve().parent / "index.html").read_text(encoding="utf-8")
assert html.count('name="robots"') == 1 and "noindex, nofollow, noarchive" in html
assert "Мне интересно" in html and "collector-interesting" in html
assert "Скопировать интересные" in html and "применимо из Германии" in html
assert "saver's match" in html.lower()
# Кнопки «Обновить список» нет: список сам читается при открытии страницы.
assert "Обновить список" not in html
assert "\nload();" in html
# Кнопки «Состояние приложений» нет: страница роботов в сборщике лишняя.
assert "Состояние приложений" not in html and "../status/" not in html
# Кнопки «Как устроено и workflow» в шапке нет: ссылка внизу, в свёрнутом описании после списка.
assert "Как устроено и workflow" not in html.split('id="list"')[0]
assert html.index('id="list"') < html.index("Описание: как устроен сборщик") < html.index('href="README.md">Как устроено и workflow')
print("PASS income-collector")

# Форумы и GitHub: лицензии-фильтр, только заголовки
from collect import parse_github, ALLOWED_LICENSES
gh = parse_github(json.dumps({"items": [
  {"full_name": "a/passive-income-tool", "description": "Passive income AI agent automation",
   "html_url": "https://github.com/a/passive-income-tool",
   "license": {"spdx_id": "MIT"}, "stargazers_count": 100},
  {"full_name": "b/gpl-thing", "description": "Passive income AI agent",
   "html_url": "https://github.com/b/gpl-thing",
   "license": {"spdx_id": "GPL-3.0"}, "stargazers_count": 999},
  {"full_name": "c/no-license", "description": "Passive income side hustle",
   "html_url": "https://github.com/c/no-license",
   "license": None, "stargazers_count": 50},
]}), "GitHub: passive-income")
assert len(gh) == 1 and gh[0]["license"] == "MIT" and gh[0]["region"] == "GitHub", gh
assert "GPL-3.0" not in ALLOWED_LICENSES and "MIT" in ALLOWED_LICENSES
assert "форумы" in html.lower() and "лицензи" in html.lower()
print("forums+github OK")

from collect import parse_hn
_hn = parse_hn(json.dumps({"hits": [
  {"title": "My passive income side hustle", "url": "https://example.com/a", "objectID": "1"},
  {"title": "Guaranteed casino signals", "url": "https://example.com/b", "objectID": "2"}]}),
  "Форум Hacker News")
assert len(_hn) == 1 and _hn[0]["region"] == "Forums", _hn
print("hn OK")

# Россия/Румыния: только применимые в ЕС идеи, льготы/санкции/переводы мимо
assert score("Пассивный доход: приложение для малого бизнеса") >= MIN_SCORE
assert score("Маткапитал и пособия: пассивный доход") == -1
assert score("Обход санкций и денежные переводы онлайн") == -1
assert score("Venit pasiv dintr-o aplicație pentru mică afacere") >= MIN_SCORE
assert score("Startup Nation 2027: subvenție pentru afacere online") == -1
assert score("Sancțiuni și transfer de bani online") == -1
_ru = parse_feed("<rss><channel><item><title>Пассивный доход: приложение для малого бизнеса</title><link>https://example.com/ru</link></item><item><title>Инвестиции и дивиденды в рублях</title><link>https://example.com/ru2</link></item></channel></rss>", "Россия тест", "Russia")
assert len(_ru) == 1 and _ru[0]["applies_de"], _ru
_ro = parse_feed("<rss><channel><item><title>Venit pasiv dintr-o aplicație pentru mică afacere</title><link>https://example.com/ro</link></item></channel></rss>", "Румыния тест", "Romania")
assert len(_ro) == 1 and _ro[0]["applies_de"], _ro
assert detect_lang("Пассивный доход онлайн") == "ru"
assert detect_lang("Venit pasiv pentru afaceri") == "ro"
assert translate_title("Пассивный доход онлайн") == ("Пассивный доход онлайн", "original")
print("RU/RO EU-applicable filter PASS")

# Молдова: только применимые в ЕС идеи; русский/румынский не переводим
assert any(s["region"] == "Moldova" and "bani.md" in s.get("url", "") for s in sources)
assert any(s["region"] == "Moldova" and "newsmaker.md" in s.get("url", "") for s in sources)
_md = parse_feed("<rss><channel><item><title>Venit pasiv dintr-o aplicație pentru mică afacere din Moldova</title><link>https://example.com/md</link></item><item><title>Granturi și ajutor social pentru afacere online</title><link>https://example.com/md2</link></item><item><title>Remitențe și transferuri bănești online</title><link>https://example.com/md3</link></item></channel></rss>", "Молдова тест", "Moldova")
assert len(_md) == 1 and _md[0]["applies_de"] and _md[0]["region"] == "Moldova", _md
assert _md[0]["title_ru"] == _md[0]["title"], _md
assert translate_title("Venit pasiv pentru afaceri în Moldova") == ("Venit pasiv pentru afaceri în Moldova", "original")
assert "Молдова" in html and "не переводит" in html
print("Moldova EU-applicable, RU/RO no-translate PASS")

# Topic.md форум: только заголовки тем заработок онлайн/ИИ/трейдинг/инвестиции
from collect import parse_topicmd
_topic_html = """
<a href="forum.php?action=viewtopic&topicid=1">Заработок онлайн и пассивный доход</a>
<a href="/forum.php?action=viewtopic&topicid=2">Inteligență artificială pentru afacere online</a>
<a href="forum.php?action=viewtopic&topicid=3">Трейдинг и инвестиции в акции</a>
<a href="forum.php?action=viewtopic&topicid=4">Investiții și trading: acțiuni online</a>
<a href="forum.php?action=viewtopic&topicid=5">FIFA World football game</a>
<a href="forum.php?action=viewtopic&topicid=6">Binary options trading signals</a>
<a href="forum.php?action=viewtopic&topicid=7">Granturi pentru venit online</a>
"""
_tm = parse_topicmd(_topic_html, "Молдова: Topic.md форум Economie", "Moldova")
assert len(_tm) == 4, _tm
assert all(i["region"] == "Moldova" and i["applies_de"] for i in _tm), _tm
assert all(i["title_ru"] == i["title"] for i in _tm), _tm
assert any(s.get("type") == "topicmd" for s in sources)
assert "https://www.topicmd.com/forum.php?redirected=true" in html
print("Topic.md forum themes PASS")

# Беларусь: только применимые в ЕС идеи и только на русском
assert any(s["region"] == "Belarus" and "dev.by" in s.get("url", "") for s in sources)
assert any(s["region"] == "Belarus" and "probusiness.io" in s.get("url", "") for s in sources)
assert any(s["region"] == "Belarus" and "onliner.by" in s.get("url", "") for s in sources)
_by = parse_feed("<rss><channel>"
 "<item><title>Пассивный доход: приложение для малого бизнеса и автоматизация</title><link>https://example.com/by</link></item>"
 "<item><title>Парк высоких технологий: льготы и пассивный доход</title><link>https://example.com/by2</link></item>"
 "<item><title>Обход санкций и денежные переводы: заработок онлайн</title><link>https://example.com/by3</link></item>"
 "<item><title>Пасіўны даход: прыкладанне для малога бізнесу</title><link>https://example.com/by4</link></item>"
 "<item><title>Passive income app automation</title><link>https://example.com/by5</link></item>"
 "<item><title>Инвестиции и дивиденды в белорусских рублях</title><link>https://example.com/by6</link></item>"
 "</channel></rss>", "Беларусь тест", "Belarus")
assert len(_by) == 1 and _by[0]["applies_de"] and _by[0]["region"] == "Belarus", _by
assert _by[0]["title_ru"] == _by[0]["title"], _by
assert "Беларусь" in html and "только идеи на русском" in html
print("Belarus EU-applicable Russian-only PASS")
