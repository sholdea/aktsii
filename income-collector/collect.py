#!/usr/bin/env python3
"""Сборщик заголовков о заработке/инвестициях без Muse.

Читает публичные RSS Европы, США, Азии, Австралии, России, Румынии, Молдовы и Беларуси, форумы (Hacker News, Reddit)
и GitHub (только заголовки и лицензия, код не копируется), строго фильтрует
мусор по словам, пишет короткий список income-collector/data.json и
headlines.md. Анализ и выбор — человек/Muse по короткому списку,
поэтому токенов мало. Доход не обещается, заголовок не доказательство.
"""
import json, re, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Сильные признаки: одного хватает (2 балла).
STRONG = ["etf", "sparplan", "index fund", "indexfonds", "passive income",
          "passives einkommen", "nebenverdienst", "altersvorsorgedepot",
          "side hustle", "make money", "geld verdienen", "ai agent", "etfs",
          "index investing", "dividend stocks",
          "ki-agent", "dividend etf", "пассивный доход", "подработка", "заработать онлайн",
          "онлайн-бизнес", "малый бизнес", "цифровой продукт", "приложение для",
          "venit pasiv", "afacere online", "mică afacere", "produs digital",
          "aplicație pentru", "venit suplimentar", "automatizare",
          "заработок онлайн", "venit online", "bani online",
          "искусственный интеллект", "inteligență artificială"]
# Чужие льготы и пенсионные программы: Андрею из Германии недоступны,
# заголовок отсекается целиком (Saver's Match, 401(k) и т.п. — не его цели).
FOREIGN_BENEFITS = ["401(k)", "roth ira", "traditional ira", "saver's match",
          "savers match", "saver’s match", "superannuation", "kiwisaver",
          "rrsp", "tfsa", "hsa", "529 plan", "social security", "medicare",
          "medicaid", "child tax credit", "earned income tax credit",
          "pension credit", "age pension", "centrelink", "cpf",
          "first home super saver", "help to buy", "lifetime isa",
          "stocks and shares isa", "cash isa"]
# Применимо из Германии: немецкие программы и переносимые идеи продукта.
DE_APPLICABLE = ["altersvorsorgedepot", "sparplan", "nebenverdienst",
          "deutschland", "germany", "bundesregierung", "finanzamt",
          "freistellungsauftrag", "vorabpauschale", "etf", "etfs",
          "index fund", "indexfonds", "dividend etf", "passive income",
          "passives einkommen", "side hustle", "make money",
          "geld verdienen", "ai agent", "ki-agent", "online business",
          "small business", "freelance", "remote work",
          "пассивный доход", "подработка", "заработать онлайн", "онлайн-бизнес",
          "малый бизнес", "цифровой продукт", "приложение для", "автоматизация",
          "фриланс", "удалённая работа", "продажи онлайн",
          "venit pasiv", "afacere online", "mică afacere", "produs digital",
          "aplicație pentru", "venit suplimentar", "automatizare", "freelance",
          "muncă la distanță", "vânzări online", "заработок онлайн",
          "venit online", "bani online", "искусственный интеллект",
          "inteligență artificială"]
# Средние признаки: нужно минимум два разных (по 1 баллу).
MEDIUM = ["investieren", "investing", "investment", "dividende", "dividend",
          "aktien", "stocks", "trading", "automation", "automatisierung",
          "künstliche intelligenz", "artificial intelligence", "retirement",
          "rente", "pension", "savings", "sparen", "zinsen", "interest rate",
          "index", "portfolio", "wealth", "income", "stock", "investor",
          "investors", "fund", "funds", "bond", "bonds", "yield", "saver",
          "savers", "tax", "small business", "freelance", "remote work",
          "online business", "startup", "startups", "entrepreneur", "ai", "ki",
          "стартап", "приложение", "автоматизация", "инвестиции", "дивиденды",
          "фриланс", "удалённая работа", "продажи онлайн", "маркетплейс",
          "startup", "aplicație", "investiții", "dividende", "freelance", "трейдинг", "акции", "acțiuni",
          "muncă la distanță", "vânzări online", "antreprenor", "afaceri"]
# Мусор и обман: один минус отсекает заголовок целиком.
NEGATIVE = ["garantiert", "schnell reich", "get rich", "signal", "signals",
            "webinar", "coaching", "masterclass", "kurs kaufen", "millionär",
            "millionaire", "geheim", "secret trick", "risikolos", "risk-free",
            "guaranteed", "casino", "lotto", "wetten", "betting", "gambling",
            "horoskop", "projektor", "projector", "telefonanlage",
            "smartphone", "iphone", "fußball", "football", "wetter", "weather",
            "insider trading", "fraud", "scam", "betrug", "steal",
            "binary options", "бинарные опционы", "opțiuni binare", "forex signals",
            # Россия/Румыния/Молдова/Беларусь: только идеи, применимые в ЕС/Германии.
            # Местные льготы, санкции и переводы отсекаются целиком.
            "маткапитал", "материнский капитал", "пособие", "пособия", "льгота",
            "льготы", "льготная ипотека", "санкции", "санкций", "санкционная",
            "денежные переводы", "перевод денег", "переводы за границу", "сбп",
            "система быстрых платежей", "обход санкций", "параллельный импорт",
            "startup nation", "anaf", "titluri de stat tezaur", "tezaur",
            "bonificații fiscale", "ajutor de stat", "subvenție", "subvenții",
            "sancțiuni", "transfer de bani", "transferuri de bani",
            "alocație", "pensie", "impozit", "taxe și impozite",
            # Молдова: местные гранты/льготы/переводы — мимо, только EU-идеи.
            "granturi", "grant de stat", "ajutor social", "compensații",
            "remitențe", "transferuri bănești", "program de stat", "oda",
            # Беларусь: местные режимы/льготы/переводы — мимо, только EU-идеи на русском.
            "парк высоких технологий", "пвт", "единый налог",
            "налог на профессиональный доход", "самозанятость в беларуси",
            "льготы для бизнеса в беларуси", "поддержка бизнеса в беларуси",
            "белорусские рубли", "белорусских рублей", "базовая величина",
            "нацбанк беларуси", "национальный банк беларуси"]
MIN_SCORE = 2
MAX_ITEMS = 30

# Словарный перевод заголовков на русский без ИИ и без токенов.
# Честное ограничение: это словарь фраз и слов, а не полный перевод.
# Имена фирм, людей и незнакомые слова остаются как в оригинале,
# порядок слов может быть корявым. Оригинал всегда рядом на странице.
PHRASES_RU = {
 "passive income": "пассивный доход", "passives einkommen": "пассивный доход",
 "index fund": "индексный фонд", "index funds": "индексные фонды",
 "index investing": "индексное инвестирование",
 "make money": "заработать", "geld verdienen": "заработать",
 "side hustle": "подработка", "retirement savings": "пенсионные накопления",
 "dividend stocks": "дивидендные акции", "stock market": "фондовый рынок",
 "stock markets": "фондовые рынки", "interest rate": "процентная ставка",
 "interest rates": "процентные ставки", "credit card": "кредитная карта",
 "credit-card": "кредитной карты", "small business": "малый бизнес",
 "online business": "онлайн-бизнес", "remote work": "удалённая работа",
 "artificial intelligence": "искусственный интеллект",
 "künstliche intelligenz": "искусственный интеллект",
 "ai agent": "ИИ-агент", "ki-agent": "ИИ-агент", "ai start-up": "ИИ-стартап",
 "ai startup": "ИИ-стартап", "tax-loss selling": "продажа для налогового убытка",
 "around-the-clock": "круглосуточной", "supply chain": "цепочка поставок",
 "unwanted christmas presents": "ненужные рождественские подарки",
 "christmas presents": "рождественские подарки",
 "how to": "как", "here's who": "вот кто", "what happens": "что будет",
 "should i": "стоит ли мне", "dip into": "лезть в", "pay my": "оплатить мой",
 "lose my job": "потеряю работу", "look attractive": "выглядят привлекательно",
 "beaten down": "сильно упали", "starts in": "начинается в",
 "can get up to": "может получить до", "for retirement": "на пенсию",
 "keep the labels": "сохраните бирки", "sell it straight away": "продайте сразу",
 "turn selective": "становятся осторожнее", "in volatile": "при волатильной",
 "faces a wave": "сталкивается с волной", "face a wave": "сталкиваются с волной",
 "deepen losses": "усиливают потери", "is that a good thing": "хорошо ли это",
 "moving towards": "движутся к", "hits an ace": "делает удачный ход",
 "investment in": "инвестицией в", "für anfänger": "для начинающих",
 "ab 2027": "с 2027 года", "wegen": "из-за", "fehlendem impressum": "отсутствующего импрессума",
 "mahnt": "предупреждает", "verbraucherzentrale": "центр защиты потребителей",
}
WORDS_RU = {
 "the":"", "my":"мой", "if":"если", "i":"я", "you":"вы", "your":"ваш", "it":"это", "this":"это", "that":"что", "how":"как", "what":"что", "when":"когда", "why":"почему", "a":"", "an":"", "and":"и", "or":"или", "of":"", "to":"к", "in":"в",
 "on":"на", "for":"для", "with":"с", "from":"из", "by":"", "at":"в", "as":"как",
 "is":"", "are":"", "was":"был", "were":"были", "be":"быть", "will":"будет",
 "can":"можно", "could":"мог", "may":"может", "new":"новый", "more":"больше",
 "most":"больше всего", "up":"вверх", "down":"вниз", "out":"", "over":"над",
 "after":"после", "before":"до", "about":"о", "into":"в", "than":"чем",
 "investors":"инвесторы", "investor":"инвестор", "investing":"инвестирование",
 "investment":"инвестиция", "investments":"инвестиции", "stocks":"акции",
 "stock":"акция", "shares":"акции", "market":"рынок", "markets":"рынки",
 "fund":"фонд", "funds":"фонды", "etf":"ETF", "etfs":"ETF", "dividend":"дивиденд",
 "dividends":"дивиденды", "retirement":"пенсия", "pension":"пенсия",
 "pensions":"пенсии", "savings":"накопления", "saver":"вкладчик",
 "savers":"вкладчики", "income":"доход", "money":"деньги", "wealth":"богатство",
 "tax":"налог", "taxes":"налоги", "debt":"долг", "job":"работа", "jobs":"работы",
 "business":"бизнес", "startup":"стартап", "startups":"стартапы",
 "entrepreneur":"предприниматель", "freelance":"фриланс", "trading":"торговля",
 "trade":"торговля", "ai":"ИИ", "ki":"ИИ", "tech":"технологий",
 "technology":"технологии", "automation":"автоматизация",
 "automatisierung":"автоматизация", "agent":"агент", "agents":"агенты",
 "bank":"банк", "banks":"банки", "bond":"облигация", "bonds":"облигации",
 "yield":"доходность", "portfolio":"портфель", "index":"индекс",
 "china":"Китай", "chinese":"китайская", "chinas":"Китая", "china’s":"Китая",
 "japan":"Япония", "us":"США", "hong":"Гонконг", "kong":"Конг",
 "star":"звезда", "tennis":"тенниса", "record":"рекордное число",
 "closures":"закрытий", "liquidations":"ликвидаций", "wave":"волна",
 "losses":"потери", "strike":"удар", "cuba":"Кубу", "chip":"чипов",
 "curb":"ограничений", "jitters":"опасений", "volatile":"волатильной",
 "selective":"осторожнее", "supply":"поставок", "chain":"цепочка",
 "labels":"бирки", "sell":"продать", "selling":"продажа", "presents":"подарки",
 "christmas":"рождественские", "unwanted":"ненужные", "attractive":"привлекательно",
 "beaten":"упали", "dip":"лезть", "pay":"оплатить", "lose":"потеряю",
 "match":"доплата", "starts":"начинается", "get":"получить", "who":"кто",
 "good":"хорошо", "thing":"это", "towards":"к", "moving":"движутся",
 "around":"круглосуточной", "clock":"", "themed":"тематические",
 "fofs":"фонды фондов", "face":"сталкиваются", "amid":"на фоне",
 "deepen":"усиливают", "deepens":"усиливает", "hits":"делает", "ace":"удачный ход",
 "aktien":"акции", "sparen":"копить", "sparplan":"план накоплений",
 "rente":"пенсия", "zinsen":"проценты", "investieren":"инвестировать",
 "dividende":"дивиденд", "nebenverdienst":"подработка",
 "altersvorsorgedepot":"пенсионный депозит", "anfänger":"начинающих",
 "erklärt":"объясняется", "für":"для", "und":"и", "der":"", "die":"",
 "das":"", "den":"", "dem":"", "im":"в", "am":"в", "ab":"", "von":"из",
 "mit":"с", "ohne":"без", "gegen":"против", "über":"о", "nach":"после",
 "vor":"до", "bei":"у", "aus":"из", "ist":"", "sind":"", "wird":"будет",
 "werden":"станут", "mehr":"больше", "weniger":"меньше", "neu":"новый",
 "neue":"новые", "neuen":"новых", "geld":"деньги", "arbeit":"работа",
 "steuer":"налог", "steuern":"налоги", "bank":"банк", "banken":"банки",
 "staat":"государство", "regierung":"правительство", "deutschland":"Германия",
 "europa":"Европа", "welt":"мир", "jahr":"год", "jahre":"лет",
 "million":"миллион", "milliarden":"миллиардов", "prozent":"процентов",
 "verbraucherzentrale":"центр защиты потребителей", "mahnt":"предупреждает",
 "wegen":"из-за", "fehlendem":"отсутствующего", "impressum":"импрессума",
 "ki-agent":"ИИ-агент", "agent":"агент",
}

def translate_ru(title):
    """Словарный перевод: фразы целиком, потом слова; незнакомое не трогаем."""
    text = " " + title.strip() + " "
    for phrase in sorted(PHRASES_RU, key=len, reverse=True):
        text = re.sub(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)',
                      PHRASES_RU[phrase], text, flags=re.I)
    def repl(m):
        w = m.group(0)
        return WORDS_RU.get(w.lower(), w)
    text = re.sub(r"[A-Za-zÄÖÜäöüß’'-]+", repl, text)
    text = re.sub(r'\s+([,.:;!?])', r'\1', text)
    text = re.sub(r'\s+', ' ', text).strip(' -')
    return text[:1].upper() + text[1:] if text else title


# Бесплатный машинный перевод заголовков без токенов и без ключа.
# Цепочка: Google Translate (публичный gtx) -> MyMemory -> словарь выше.
# Переводятся только финальные заголовки после фильтра (<=30), не весь поток.
# Честно: это машинный перевод, оригинал всегда рядом на странице.
GERMAN_HINTS = {"der", "die", "das", "und", "für", "mit", "von", "im", "am",
                "aktien", "sparen", "sparplan", "rente", "zinsen", "geld",
                "investieren", "anfänger", "erklärt", "wegen", "mahnt"}

def detect_lang(title):
    if re.search(r"[а-яё]", title.lower()):
        return "ru"
    words = set(re.findall(r"[a-zäöüßăâîșț]+", title.lower()))
    if re.search(r"[ăâîșț]", title.lower()) or len(words & {"afacere", "venit", "pentru", "online", "românia", "aplicație", "investiții"}) >= 2:
        return "ro"
    if re.search(r"[äöüß]", title.lower()) or len(words & GERMAN_HINTS) >= 2:
        return "de"
    return "en"

def is_russian_title(title):
    """Беларусь: только идеи на русском; белорусский (і/ў) не показываем."""
    t = title.lower()
    return bool(re.search(r"[а-яё]", t)) and not re.search(r"[іїўґ]", t)

def _fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'income-collector/1.0'})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read().decode('utf-8', 'replace')

def _parse_google(text):
    data = json.loads(text)
    parts = [seg[0] for seg in data[0] if seg and seg[0]]
    return "".join(parts).strip()

def _parse_mymemory(text):
    data = json.loads(text)
    return (data.get("responseData") or {}).get("translatedText", "").strip()

def translate_title(title, fetch=None):
    """Вернуть (перевод, источник). Сервис упал — честный словарный запасной."""
    fetch = fetch or _fetch
    lang = detect_lang(title)
    if lang in ("ru", "ro"):
        # Андрей знает русский и румынский: не переводим.
        return title, "original"
    q = urllib.parse.quote(title)
    attempts = [
        ("google", f"https://translate.googleapis.com/translate_a/single?client=gtx&sl={lang}&tl=ru&dt=t&q={q}", _parse_google),
        ("mymemory", f"https://api.mymemory.translated.net/get?q={q}&langpair={lang}|ru", _parse_mymemory),
    ]
    for name, url, parse in attempts:
        try:
            out = parse(fetch(url))
            # Сервис вернул оригинал или мусор — не считаем переводом.
            if out and out.lower() != title.lower() and re.search(r"[а-яё]", out, re.I):
                return out, name
        except Exception:
            continue
    return translate_ru(title), "dictionary"


def _hit(term, text):
    # Границы слова: "anlage" внутри "Telefonanlagen" больше не срабатывает.
    return re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', text) is not None

def score(title):
    t = title.lower()
    if any(_hit(n, t) for n in NEGATIVE + FOREIGN_BENEFITS):
        return -1
    return (2 * sum(1 for p in STRONG if _hit(p, t))
            + sum(1 for p in MEDIUM if _hit(p, t)))

def applies_de(title, region=""):
    """True — применимо из Германии; False — чужая новость/идея, проверить."""
    t = title.lower()
    if any(_hit(p, t) for p in DE_APPLICABLE):
        return True
    return region == "Europe" and detect_lang(title) == "de"

def parse_feed(xml_text, source, region=""):
    items = []
    def add(title, link):
        s = score(title)
        if region in ("Russia", "Romania", "Moldova", "Belarus") and not applies_de(title, region):
            return
        if region == "Belarus" and not is_russian_title(title):
            return
        if title and s >= MIN_SCORE:
            items.append({"title": title, "title_ru": title if detect_lang(title) in ("ru", "ro") else translate_ru(title), "link": link, "source": source,
                          "region": region, "score": s, "applies_de": applies_de(title, region)})
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        for title, link in re.findall(r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>\s*<link>(.*?)</link>', xml_text, re.S):
            add(re.sub(r'<[^>]+>', '', title).strip(), link.strip())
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
        add(title, link)
    return items


# Topic.md (молдавский форум): RSS нет, робот читает только первую страницу
# разделов Economie/Internet/Proiecte personale и только заголовки тем.
# Темы Андрея: заработок онлайн, ИИ, трейдинг, инвестиции (RU/RO/EN).
TOPICMD_THEMES = ["заработок", "заработать", "доход онлайн", "venit online",
                  "bani online", "venit pasiv", "искусственный интеллект",
                  "inteligență artificială", "ии", "ai", "трейдинг",
                  "trading", "инвестиции", "investiții", "investitii",
                  "акции", "acțiuni", "пассивный доход", "онлайн-бизнес",
                  "afacere online", "приложение для", "aplicație pentru"]

def parse_topicmd(html_text, source, region="Moldova"):
    import html as _html
    items, seen = [], set()
    for href, inner in re.findall(r'<a[^>]+href=["\']([^"\']*action=viewtopic[^"\']*)["\'][^>]*>(.*?)</a>', html_text, re.S | re.I):
        title = _html.unescape(re.sub(r'<[^>]+>', ' ', inner))
        title = re.sub(r'\s+', ' ', title).strip()
        link = _html.unescape(href)
        if link.startswith('/'):
            link = 'https://www.topicmd.com' + link
        elif not link.startswith('http'):
            link = 'https://www.topicmd.com/' + link.lstrip('./')
        key = re.sub(r'\W+', '', title.lower())
        if not title or key in seen or len(title) < 8:
            continue
        seen.add(key)
        t = title.lower()
        if not any(_hit(k, t) for k in TOPICMD_THEMES):
            continue
        sc = score(title)
        # Тема форума сама переносимая идея; местные льготы/мусор уже отсечены score.
        if sc >= MIN_SCORE:
            items.append({"title": title,
                          "title_ru": title if detect_lang(title) in ("ru", "ro") else translate_ru(title),
                          "link": link, "source": source, "region": region,
                          "score": sc, "applies_de": True})
    return items[:10]


# GitHub: только заголовки-идеи, код чужих проектов не копируется.
# Пропускаем только разрешительные лицензии; без лицензии или с
# копилефтом (GPL/AGPL) проект в список не попадает.
ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause",
                    "ISC", "CC0-1.0", "Unlicense", "0BSD"}

def parse_github(json_text, source, region="GitHub"):
    items = []
    try:
        repos = json.loads(json_text).get("items", [])
    except Exception:
        return items
    for r in repos:
        lic = ((r.get("license") or {}).get("spdx_id") or "").strip()
        if lic not in ALLOWED_LICENSES:
            continue
        title = (r.get("full_name", "") + " — " + (r.get("description") or "")).strip(" —")
        s = score(title)
        if region in ("Russia", "Romania", "Moldova", "Belarus") and not applies_de(title, region):
            return
        if region == "Belarus" and not is_russian_title(title):
            return
        if title and s >= MIN_SCORE:
            items.append({"title": title, "title_ru": title if detect_lang(title) in ("ru", "ro") else translate_ru(title),
                          "link": r.get("html_url", ""), "source": source,
                          "region": region, "score": s,
                          "applies_de": applies_de(title, region),
                          "license": lic, "stars": r.get("stargazers_count", 0)})
    return items


def parse_hn(json_text, source, region="Forums"):
    """Hacker News через публичный Algolia API: только заголовки форума."""
    items = []
    try:
        hits = json.loads(json_text).get("hits", [])
    except Exception:
        return items
    for h in hits:
        title = (h.get("title") or "").strip()
        link = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID','')}"
        sc = score(title)
        if title and sc >= MIN_SCORE:
            items.append({"title": title, "title_ru": title if detect_lang(title) in ("ru", "ro") else translate_ru(title),
                          "link": link, "source": source, "region": region,
                          "score": sc, "applies_de": applies_de(title, region)})
    return items

def main():
    sources = json.loads((HERE / 'sources.json').read_text(encoding='utf-8'))
    all_items, errors = [], []
    for src in sources:
        try:
            if src.get('type') == 'hn':
                q = urllib.parse.quote(src['query'])
                url = f"https://hn.algolia.com/api/v1/search_by_date?query={q}&tags=story&hitsPerPage=20"
                req = urllib.request.Request(url, headers={'User-Agent': 'income-collector/1.0'})
                with urllib.request.urlopen(req, timeout=20) as r:
                    all_items += parse_hn(r.read().decode('utf-8', 'replace'),
                                          src['name'], src.get('region', 'Forums'))
                continue
            if src.get('type') == 'github':
                q = urllib.parse.quote(src['query'])
                url = f"https://api.github.com/search/repositories?q={q}&sort=stars&order=desc&per_page=10"
                req = urllib.request.Request(url, headers={'User-Agent': 'income-collector/1.0',
                                                           'Accept': 'application/vnd.github+json'})
                with urllib.request.urlopen(req, timeout=20) as r:
                    all_items += parse_github(r.read().decode('utf-8', 'replace'),
                                              src['name'], src.get('region', 'GitHub'))
                continue
            if src.get('type') == 'topicmd':
                req = urllib.request.Request(src['url'], headers={'User-Agent': 'income-collector/1.0'})
                with urllib.request.urlopen(req, timeout=20) as r:
                    all_items += parse_topicmd(r.read().decode('utf-8', 'replace'),
                                               src['name'], src.get('region', 'Moldova'))
                continue
            req = urllib.request.Request(src['url'], headers={'User-Agent': 'income-collector/1.0'})
            with urllib.request.urlopen(req, timeout=20) as r:
                xml_text = r.read().decode('utf-8', 'replace')
            all_items += parse_feed(xml_text, src['name'], src.get('region', ''))
        except Exception as e:  # источник упал — честно в отчёт, не падаем
            errors.append(f"{src['name']}: {e}")
    seen, uniq = set(), []
    for it in sorted(all_items, key=lambda x: (not x.get('applies_de'), -x['score'])):
        key = re.sub(r'\W+', '', it['title'].lower())
        if key not in seen:
            seen.add(key); uniq.append(it)
    uniq = uniq[:MAX_ITEMS]
    for it in uniq:  # машинный перевод только финального списка
        it["title_ru"], it["translation"] = translate_title(it["title"])
    now = datetime.now(timezone.utc).isoformat()
    (HERE / 'data.json').write_text(json.dumps(
        {"updated": now, "items": uniq, "errors": errors}, ensure_ascii=False, indent=1), encoding='utf-8')
    lines = [f"# Заголовки после фильтра · {now}", ""]
    lines += [f"- {'✅ применимо из Германии' if it.get('applies_de') else '💡 идея, проверить применимость'} · {it.get('title_ru', it['title'])} · оригинал: [{it['title']}]({it['link']}) · {it['source']} ({it['region']}) · балл {it['score']}" + (f" · лицензия {it['license']} (только заголовок, код не копируем)" if it.get('license') else '') for it in uniq]
    if errors:
        lines += ["", "Ошибки источников:"] + [f"- {e}" for e in errors]
    (HERE / 'headlines.md').write_text("\n".join(lines) + "\n", encoding='utf-8')
    print(f"items={len(uniq)} errors={len(errors)}")
    return 0

if __name__ == '__main__':
    sys.exit(main())
