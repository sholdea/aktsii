#!/usr/bin/env python3
"""Static and generator tests for IdeaLab. Run: python3 test_idea_lab.py"""
import importlib.util
import itertools
import os
import random
import re

HERE = os.path.dirname(os.path.abspath(__file__))
HTML = open(os.path.join(HERE, "index.html"), encoding="utf-8").read()
spec = importlib.util.spec_from_file_location("idea_generate", os.path.join(HERE, "generate.py"))
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

checks = []
def check(name, ok):
    checks.append((name, bool(ok)))

check("noindex once", HTML.count('content="noindex, nofollow, noarchive"') == 1)
check("generate button is a real button", 'id="btnGen" type="button"' in HTML)
check("generate click listener", 'addEventListener("click",genNow)' in HTML)
check("how button not in header", 'id="btnHow"' not in HTML)
check("how details at bottom", HTML.index('<div id="list">') < HTML.index('<details id="how">'))
check("two tabs signals first default", HTML.index('id="tabSignals"') < HTML.index('id="tabIdeas"') and 'aria-selected="true">Сигналы с форумов и GitHub' in HTML and 'id="panelIdeas" hidden' in HTML and 'showTab("signals")' in HTML)
check("signals newest first label", "новые наверху" in HTML and "signalDate(b)" in HTML and "дата: " in HTML)
check("full description builder", all(x in HTML for x in ["Что это:","Чья боль","Кто платит и за что","Как зарабатывать","Стартовые расходы","Участие:","Риски и почему может не сработать","Первый тест:","Доход не обещается"]))
check("no personal name in idealab page", "эти языки знает" not in HTML)
check("no workflow code for visitors", "actions/checkout" not in HTML and ".github/workflows" not in HTML)
check("how phrase only at bottom", HTML.index("Как устроено") > HTML.index('id="signals"'))
check("how details collapsed", '<details id="how" open' not in HTML)
check("new batch counter and time", "Новая партия №" in HTML and "toLocaleTimeString" in HTML)
check("previous batch excluded", "PREV_KEYS" in HTML and "новых против прошлой партии" in HTML)
check("market selector", 'id="marketSel"' in HTML and "Все развитые страны" in HTML)
check("language selector", 'id="langSel"' in HTML and "Любой язык" in HTML)
for market in ["Германия", "Европа", "США", "Великобритания", "Канада", "Австралия",
               "Япония", "Сингапур", "Швейцария", "Нидерланды", "Скандинавия"]:
    check("market " + market, market in HTML and any(m[0] == market for m in gen.MARKETS))
for lang in ["русский", "немецкий", "английский", "украинский", "арабский", "китайский"]:
    check("language " + lang, lang in HTML)
check("not Germany only in pains", sum(1 for p in gen.PAINS if p[3] == "global") >= 12)
check("card shows market and language", "Рынок:" in HTML and "язык продукта:" in HTML)

rng = random.Random(20261230)
combos = [c for c in itertools.product(gen.PAINS, gen.FORMATS, gen.CHANNELS, gen.TWISTS, gen.MARKETS)
          if c[0][3] in c[4][1]]
rng.shuffle(combos)
ideas = [i for i in (gen.make_idea(rng, c) for c in combos[:500]) if i]
check("generator makes ideas", len(ideas) == 500)
check("ideas have market", all(i.get("market") for i in ideas))
check("ideas have language", all(i.get("language") for i in ideas))
check("multiple markets generated", len({i["market"] for i in ideas}) >= 8)
check("multiple languages generated", len({i["language"] for i in ideas}) >= 4)
best = gen.select_best(ideas, 30)
check("best keeps 30", len(best) == 30)
from collections import Counter
check("pain diversity cap", max(Counter(i["who"] for i in best).values()) <= 3)
check("market diversity cap", max(Counter(i["market"] for i in best).values()) <= 6)
check("best has several markets", len({i["market"] for i in best}) >= 5)
check("best not all Germany", sum(1 for i in best if i["market"] == "Германия") < len(best) // 2)
ids = [i["id"] for i in best]
check("ids unique", len(ids) == len(set(ids)))
check("no banned promise", not any("гарантированный доход" in i["title"].lower() for i in best))

# JavaScript syntax via node when available; otherwise balanced braces sanity.
script = re.search(r"<script>(.*)</script>", HTML, re.S).group(1)
check("script braces balanced", script.count("{") == script.count("}"))


# Форумы и GitHub сигналы: лицензии, фильтр мусора, блок на странице
import json as _json
_gh = gen.parse_github_signals(_json.dumps({"items": [
  {"full_name": "a/tool", "description": "Passive income helper", "html_url": "https://github.com/a/tool",
   "license": {"spdx_id": "Apache-2.0"}, "stargazers_count": 10},
  {"full_name": "b/gpl", "description": "Passive income helper", "html_url": "https://github.com/b/gpl",
   "license": {"spdx_id": "AGPL-3.0"}, "stargazers_count": 10},
  {"full_name": "c/none", "description": "Side hustle helper", "html_url": "https://github.com/c/none",
   "license": None, "stargazers_count": 10}]}))
check("github signals license filter", len(_gh) == 1 and _gh[0]["license"] == "Apache-2.0")
_forum = gen.parse_forum_feed(
  "<rss><channel><item><title>My side hustle story</title><link>https://example.com/1</link></item>"
  "<item><title>Guaranteed casino signal</title><link>https://example.com/2</link></item></channel></rss>",
  "Форум Hacker News")
check("forum signals junk filter", len(_forum) == 1 and "side hustle" in _forum[0]["title"])
check("signals block on page", "Сигналы с форумов и GitHub" in HTML and "renderSignals" in HTML)
check("license note on page", "разрешительной лицензией" in HTML)
check("signal translation on page", "title_ru" in HTML and "машинный перевод" in HTML)
check("junk signals filtered", not gen._signal_ok("Complaint about Namecheap side hustle")
      and not gen._signal_ok("Bing Rewards passive income")
      and not gen._signal_ok("Random unrelated story")
      and gen._signal_ok("My side hustle app story"))
_tr = gen.add_translations([{"title": "Passive income app"}],
    fetch=lambda url: '[[["Приложение пассивного дохода","Passive income app"]]]')
check("signal machine translation", _tr[0]["title_ru"] == "Приложение пассивного дохода" and _tr[0]["translation"] == "google")
_down = lambda url: (_ for _ in ()).throw(Exception("down"))
_tr2 = gen.add_translations([{"title": "Passive income app"}], fetch=_down)
check("signal translation dictionary fallback", _tr2[0]["translation"] == "dictionary"
      and "пассивный доход" in _tr2[0]["title_ru"].lower())
_tr3 = gen.add_translations([{"title": "Zqxwv kjhg plokm"}], fetch=_down)
check("signal translation failed honest", _tr3[0]["title_ru"] == "Zqxwv kjhg plokm"
      and _tr3[0]["translation"] == "перевод не удался")
_tr4 = gen.add_translations([{"title": "Open template tool"}], fetch=_down,
                            argos=lambda s: "Открытый шаблон инструмента")
check("signal translation argos fallback", _tr4[0]["translation"] == "argos"
      and _tr4[0]["title_ru"] == "Открытый шаблон инструмента")
check("translation labels on page", "перевод не удался" in HTML and "словарный" in HTML)

check("ru ro sources", any("vc.ru" in u for _, u in gen.FORUM_FEEDS) and any("startupcafe.ro" in u for _, u in gen.FORUM_FEEDS))
check("ru eu idea ok", gen._signal_ok("Пассивный доход: приложение для малого бизнеса"))
check("ru benefits blocked", not gen._signal_ok("Маткапитал и пособия для пассивного дохода"))
check("ru sanctions blocked", not gen._signal_ok("Обход санкций: денежные переводы онлайн"))
check("ro eu idea ok", gen._signal_ok("Venit pasiv dintr-o aplicație pentru mică afacere"))
check("ro benefits blocked", not gen._signal_ok("Startup Nation: subvenție pentru afacere online"))
check("ro sanctions blocked", not gen._signal_ok("Sancțiuni și transfer de bani online"))
check("ru signal no translate", gen.translate_signal("Пассивный доход онлайн") == ("Пассивный доход онлайн", "original"))
check("ru ro text on page", "применимые в Евросоюзе" in HTML)
check("moldova sources", any("bani.md" in u for _, u in gen.FORUM_FEEDS) and any("newsmaker.md" in u for _, u in gen.FORUM_FEEDS))
check("md eu idea ok", gen._signal_ok("Venit pasiv dintr-o aplicație pentru mică afacere din Moldova"))
check("md grants blocked", not gen._signal_ok("Granturi și ajutor social pentru afacere online"))
check("md remittances blocked", not gen._signal_ok("Remitențe și transferuri bănești online"))
check("ro signal no translate", gen.translate_signal("Venit pasiv pentru afaceri în Moldova") == ("Venit pasiv pentru afaceri în Moldova", "original"))
check("moldova text on page", "Молдовы (Bani.md, NewsMaker" in HTML and "не переводятся" in HTML)
check("topicmd pages", len(gen.TOPICMD_PAGES) == 3 and all("topicmd.com" in u for _, u in gen.TOPICMD_PAGES))
_tm = gen.parse_topicmd_signals(
  '<a href="forum.php?action=viewtopic&topicid=1">Заработок онлайн и пассивный доход</a>'
  '<a href="/forum.php?action=viewtopic&topicid=2">Inteligență artificială pentru afacere online</a>'
  '<a href="forum.php?action=viewtopic&topicid=3">Трейдинг и инвестиции в акции</a>'
  '<a href="forum.php?action=viewtopic&topicid=4">FIFA World football</a>'
  '<a href="forum.php?action=viewtopic&topicid=5">Binary options trading</a>',
  "Молдова: Topic.md форум Economie")
check("topicmd signals themes", len(_tm) == 3)
check("topicmd text on page", "https://www.topicmd.com/forum.php?redirected=true" in HTML and "трейдинг" in HTML)

check("belarus sources", any("dev.by" in u for _, u in gen.FORUM_FEEDS) and any("probusiness.io" in u for _, u in gen.FORUM_FEEDS) and any("onliner.by" in u for _, u in gen.FORUM_FEEDS))
check("by eu idea ok", gen._belarus_signal_ok("Пассивный доход: приложение для малого бизнеса"))
check("by local regime blocked", not gen._belarus_signal_ok("Парк высоких технологий: льготы и пассивный доход"))
check("by sanctions blocked", not gen._belarus_signal_ok("Обход санкций и денежные переводы: заработок онлайн"))
check("by belarusian lang blocked", not gen._belarus_signal_ok("Пасіўны даход: прыкладанне для малога бізнесу"))
check("by english blocked", not gen._belarus_signal_ok("Passive income app automation"))
_byfeed = gen.parse_forum_feed("<rss><channel><item><title>Пассивный доход: приложение для малого бизнеса</title><link>https://example.com/by</link></item><item><title>Passive income app</title><link>https://example.com/by2</link></item></channel></rss>", "Беларусь: dev.by ИТ и бизнес")
check("by feed russian only", len(_byfeed) == 1)
check("belarus text on page", "Беларуси (dev.by" in HTML and "только идеи на русском" in HTML)

_desc_idea = best[0]
check("generator full description", all((_desc_idea.get("description") or {}).get(k) for k in ["what","pain","payer","monetization","start_costs","participation","risks","first_test"]))
check("description no income promise", "Доход не обещается" in _desc_idea["description"]["risks"] and "Gewerbe" in _desc_idea["description"]["monetization"])
_dated = gen.parse_forum_feed("<rss><channel><item><title>Old side hustle</title><link>https://example.com/old</link><pubDate>Mon, 01 Dec 2025 10:00:00 GMT</pubDate></item><item><title>New side hustle</title><link>https://example.com/new</link><pubDate>Thu, 01 Jan 2026 10:00:00 GMT</pubDate></item></channel></rss>", "Форум Hacker News")
check("forum feed dates parsed", [x["date"] for x in _dated] == ["2025-12-01", "2026-01-01"])
_hn = gen.parse_hn_signals(_json.dumps({"hits":[{"title":"Ask HN: How do you handle invoices? Is there a tool?","url":"https://example.com/hn","created_at":"2026-01-01T08:00:00.000Z","objectID":"1"}]}))
check("hn date parsed", _hn and _hn[0]["date"] == "2026-01-01" and "Ask HN" in _hn[0]["source"])
_show = gen.parse_hn_signals(_json.dumps({"hits":[{"title":"Show HN: Invoice template tool","url":"https://example.com/s","created_at":"2026-01-01T08:00:00.000Z","objectID":"2","points":80},{"title":"Show HN: Forex trading bot signals","url":"https://example.com/f","created_at":"2026-01-01T08:00:00.000Z","objectID":"3","points":200}]}), kind="show")
check("show hn competitor only, forex junk blocked", len(_show)==1 and "уже существует" in _show[0]["source"])
check("no reddit/forexfactory robot feeds", not any("reddit" in u or "forexfactory" in u for _,u in gen.FORUM_FEEDS))
check("github queries permissive licenses", all("license:" in q and "archived:false" in q for q in gen.GITHUB_QUERIES))
check("forexfactory refusal explained on page", "ForexFactory" in HTML and "мусор по нашим правилам" in HTML)
_gh2 = gen.parse_github_signals(_json.dumps({"items":[{"full_name":"a/tool","description":"Passive income helper","html_url":"https://github.com/a/tool","license":{"spdx_id":"MIT"},"stargazers_count":5,"pushed_at":"2026-01-02T00:00:00Z"}]}))
check("github date parsed", _gh2 and _gh2[0]["date"] == "2026-01-02")

failed = [n for n, ok in checks if not ok]
for name, ok in checks:
    print(("PASS " if ok else "FAIL ") + name)
print(f"TOTAL PASS {len(checks)-len(failed)} FAIL {len(failed)}")
raise SystemExit(1 if failed else 0)
