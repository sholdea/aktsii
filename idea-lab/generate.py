#!/usr/bin/env python3
"""IdeaLab: daily combinatorial idea generator. No AI, no tokens, stdlib only.
Combines pain x format x channel x market x product language x twist, scores against the owner's
goals (free start, <=10000 EUR, ~1% participation, legal, real pain),
keeps only the best, deduplicated, in data.json. Idea != proof of demand."""
import hashlib, itertools, json, os, random, re, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data.json")
KEEP = 30          # best ideas kept overall
PER_DAY = 500      # combinations tried per run

PAINS = [  # (who, pain, pain_strength 1-5)
 ("ученики экзамена DTZ B1", "не знают, что говорить на Sprechen", 5, "de"),
 ("ученики немецкого A2-B1", "забывают фразы без повторения вслух", 4, "de"),
 ("новички-инвесторы", "не понимают, дешёвая акция или ловушка", 4, "global"),
 ("искатели работы", "пропускают новые вакансии своей профессии", 4, "global"),
 ("продавцы подержанных вещей онлайн", "не знают честную цену вещи", 3, "global"),
 ("учителя языков", "тратят вечера на карточки и упражнения", 4, "global"),
 ("родители школьников", "детям скучно учить науку", 3, "global"),
 ("владельцы малых фирм", "теряют заявки без автоответа", 4, "global"),
 ("трейдеры MT4", "считают лот и риск вручную и ошибаются", 3, "global"),
 ("люди, изучающие английский", "боятся говорить и молчат", 4, "global"),
 ("переехавшие в Германию", "не понимают письма ведомств", 5, "de"),
 ("покупатели подержанной техники", "переплачивают, не зная рыночной цены", 3, "global"),
 ("люди с телефоном Android/iPhone", "нет простого приложения одной задачи без рекламы и подписки", 4, "global"),
 ("пожилые люди с телефоном", "приложения перегружены, нужна одна большая кнопка", 4, "global"),
 ("люди в Германии без немецкого", "нет приложения-помощника для писем, терминов и звонков", 5, "de"),
 ("родители и дети", "нет безопасного приложения науки без рекламы", 3, "global"),
 ("велосипедисты и любители прогулок", "нет простого приложения маршрутов и аудио без подписки", 3, "global"),
 ("фрилансеры и самозанятые", "путаются в счетах, сроках и напоминаниях клиентам", 4, "global"),
 ("создатели видео и уроков", "долго делают субтитры и описания вручную", 4, "global"),
 ("малые продавцы онлайн", "не умеют коротко и честно описать товар своими словами", 4, "global"),
 ("люди, изучающие китайский", "не хватает короткой разговорной практики каждый день", 3, "global"),
 ("владельцы собак и кошек", "забывают корм, прививки и визиты к ветеринару", 3, "global"),
]
MARKETS = [  # (market, compatible pain scopes, product languages, reach bonus)
 ("Германия", {"de", "eu", "global"}, ["русский", "немецкий", "английский", "украинский", "арабский"], 2),
 ("Европа", {"eu", "global"}, ["английский", "немецкий", "русский", "украинский"], 2),
 ("США", {"en", "global"}, ["английский", "русский"], 2),
 ("Великобритания", {"en", "global"}, ["английский", "русский", "украинский"], 1),
 ("Канада", {"en", "global"}, ["английский", "русский", "украинский"], 1),
 ("Австралия", {"en", "global"}, ["английский", "русский"], 1),
 ("Япония", {"global"}, ["английский", "русский"], 1),
 ("Сингапур", {"en", "global"}, ["английский", "китайский", "русский"], 1),
 ("Швейцария", {"eu", "global"}, ["немецкий", "английский", "русский"], 1),
 ("Нидерланды", {"eu", "global"}, ["английский", "немецкий", "русский"], 1),
 ("Скандинавия", {"eu", "global"}, ["английский", "русский"], 1),
]
FORMATS = [  # (format, build_effort 1-5 low=cheap, automatable 1-5)
 ("веб-приложение по ссылке", 2, 5),
 ("набор карточек Anki", 1, 5),
 ("PDF-шпаргалка с аудио", 1, 5),
 ("YouTube-серия с паузами для повторения", 3, 4),
 ("ежедневный робот-список на GitHub", 2, 5),
 ("калькулятор в браузере", 1, 5),
 ("аудиокурс для прогулок MP3", 2, 4),
 ("шаблоны текстов для копирования", 1, 5),
 ("мини-курс из 7 писем/страниц", 2, 5),
 ("игра-викторина в браузере", 3, 4),
 ("приложение Android и iPhone, сначала веб-версия", 3, 5),
 ("приложение Android, одна задача, офлайн", 3, 5),
 ("приложение iPhone и iPad, одна задача, офлайн", 3, 5),
]
CHANNELS = [  # (channel, reach 1-5, cost_eur)
 ("Etsy, цифровое скачивание", 4, 1),
 ("YouTube, бесплатные видео -> платный набор", 4, 0),
 ("GitHub Pages, бесплатная версия -> платная полная", 2, 0),
 ("eBay Kleinanzeigen, цифровое", 2, 0),
 ("сообщества и форумы по теме", 3, 0),
 ("Google-поиск, страница под запрос", 3, 0),
 ("веб-версия бесплатно, магазины приложений позже после спроса (Google Play 25 $ один раз, App Store 99 $/год — только после доказательства)", 4, 0),
]
TWISTS = [  # uniqueness angle, own content only
 "только собственные тексты и примеры, чужие материалы не копируются",
 "с объяснением каждого шага простыми словами и примером в евро",
 "с ежедневной порцией на 10 минут и продолжением с места остановки",
 "с честной проверкой результата на будущих данных, без обещаний",
 "на двух языках сразу: объяснение на родном, практика на целевом",
 "с кнопкой одной главной задачи на первом экране, без перегрузки",
 "с тёмной темой и работой на телефоне, планшете и компьютере",
 "с офлайн-копией одним файлом, без зависимости от сервиса",
]
PRICES = [4.99, 7.99, 9.99, 14.99, 19.99]
BANNED = ["казино", "ставки", "сигналы", "гарантированный доход", "пирамида", "скрапинг чужих сайтов"]

def score(pain, fmt, chan, market=None):
    _, strength = pain[1], pain[2]
    effort, auto = fmt[1], fmt[2]
    reach, cost = chan[1], chan[2]
    s = strength * 4 + auto * 3 + reach * 2 - effort * 2 - cost + (market[3] if market else 0)
    return s  # max ~ 20+15+10-2=43


def describe_idea(idea):
    """Полное понятное описание идеи: без обещания дохода."""
    who, pain, fmt = idea["who"], idea["pain"], idea["format"]
    chan, price = idea["channel"], idea["price_eur"]
    return {
        "what": f"{fmt} для: {who}. Продукт решает одну задачу простыми шагами, без перегрузки; особенность: {idea['twist']}.",
        "pain": f"Чья боль: {who} — {pain}. Если боль редкая или слабая, платить не будут, поэтому спрос проверяется до большой работы.",
        "payer": f"Кто платит и за что: платит сам пользователь ({who}) за готовый результат и экономию времени, ориентир цены {price} €. Это гипотеза цены, не доказательство, что купят.",
        "monetization": f"Как зарабатывать: {chan}. Сначала бесплатный образец для проверки интереса; платные продажи только после оформления Gewerbe и налогов, если спрос подтвердится.",
        "start_costs": f"Стартовые расходы: около {idea['start_cost_eur']} € на проверку спроса; магазины приложений и реклама — только после доказательства спроса, не на старте.",
        "participation": f"Участие: {idea['participation']}. Робот и страница делают рутину; решение о продолжении — по цифрам теста, не по надежде.",
        "risks": "Риски и почему может не сработать: спроса может не быть, конкуренты уже закрыли задачу бесплатно, канал может не дать покупателей, а поддержка и правила площадки могут съесть время. Доход не обещается, продажи могут быть 0.",
        "first_test": idea["test"],
    }

def _norm_date(value):
    """Дата сигнала в ISO (YYYY-MM-DD) или пустая строка, если даты нет."""
    if not value:
        return ""
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(text)
        except Exception:
            return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).date().isoformat()

def make_idea(rng, combo):
    pain, fmt, chan, twist, market = combo
    if pain[3] not in market[1]:
        return None
    language = rng.choice(market[2])
    title = f"{fmt[0].capitalize()} для: {pain[0]} — {pain[1]}"
    if any(b in title.lower() for b in BANNED):
        return None
    price = rng.choice(PRICES)
    idea = {
        "title": title,
        "who": pain[0], "pain": pain[1], "format": fmt[0],
        "channel": chan[0], "twist": twist, "market": market[0], "language": language, "price_eur": price,
        "start_cost_eur": chan[2], "participation": "около 1%: публикация и проверка",
        "legal": "свои тексты/код, чужие права не используются; перед продажей проверить правила площадки, Gewerbe и налоги",
        "score": score(pain, fmt, chan, market),
        "test": "Проверка спроса до большой работы: 1 бесплатный образец + 1 платное объявление, 60-90 дней; продолжать при продажах или явном интересе",
        "first_seen": date.today().isoformat(),
    }
    demand = min(10, pain[2] * 2)
    competition = max(1, 11 - demand + (1 if "приложение" in fmt[0] else 0))
    idea["expectation"] = {
        "demand_0_10": demand, "competition_0_10": competition,
        "effort_0_10": fmt[1] * 2,
        "expected_90d": "оценка, не обещание: сначала тест спроса, продажи возможны от 0; продолжать только при явном интересе",
    }
    idea["description"] = describe_idea(idea)
    idea["id"] = hashlib.sha256((title + twist + market[0] + language).encode()).hexdigest()[:12]
    return idea

def select_best(ideas, keep=KEEP):
    """Best first, but cap repeats so one German pain cannot fill the list."""
    ranked = sorted(ideas, key=lambda x: (-x["score"], x.get("market", ""), x["title"]))
    best, per_pain, per_market, per_format = [], {}, {}, {}
    for idea in ranked:
        pain = idea.get("who", idea["title"])
        market = idea.get("market", "не указан")
        fmt = idea.get("format", "")
        if per_pain.get(pain, 0) >= 3 or per_market.get(market, 0) >= 6 or per_format.get(fmt, 0) >= 6:
            continue
        best.append(idea)
        per_pain[pain] = per_pain.get(pain, 0) + 1
        per_market[market] = per_market.get(market, 0) + 1
        per_format[fmt] = per_format.get(fmt, 0) + 1
        if len(best) >= keep:
            return best
    for idea in ranked:  # fill only if caps were too strict for a small pool
        if idea not in best:
            best.append(idea)
        if len(best) >= keep:
            break
    return best[:keep]


# Сигналы с форумов и GitHub: только заголовки для вдохновения, без Muse.
# Чужой код и тексты не копируются; с GitHub проходят только проекты
# с разрешительной лицензией (MIT, Apache-2.0 и т.п.).
ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause",
                    "ISC", "CC0-1.0", "Unlicense", "0BSD"}
SIGNAL_NEGATIVE = ["casino", "betting", "get rich", "guaranteed", "signal",
                   "webinar", "coaching", "scam", "fraud", "namecheap",
                   "bing rewards", "crypto", "bitcoin", "ethereum", "nft",
                   "cleanup", "clean up", "refactor", "complaint", "rant",
                   "giveaway", "airdrop", "forex", "trading bot", "binary options",
                   "бинарные опционы", "opțiuni binare",
                   # Россия/Румыния/Молдова/Беларусь: местные льготы, санкции, переводы — мимо,
                   # показываем только идеи, применимые в ЕС/Германии.
                   "маткапитал", "материнский капитал", "пособие", "пособия",
                   "льгота", "льготы", "санкции", "санкций", "денежные переводы",
                   "перевод денег", "обход санкций", "параллельный импорт", "сбп",
                   "startup nation", "anaf", "tezaur", "ajutor de stat",
                   "subvenție", "subvenții", "sancțiuni", "transfer de bani",
                   "alocație", "pensie", "impozit", "granturi", "grant de stat",
                   "ajutor social", "compensații", "remitențe",
                   "transferuri bănești", "program de stat", "oda",
                   # Беларусь: местные режимы/льготы/переводы — мимо.
                   "парк высоких технологий", "пвт", "единый налог",
                   "налог на профессиональный доход", "самозанятость в беларуси",
                   "белорусские рубли", "белорусских рублей", "базовая величина",
                   "нацбанк беларуси", "национальный банк беларуси"]
SIGNAL_POSITIVE = ["side hustle", "passive income", "earn", "income",
                   "etsy", "sell", "selling", "business", "app", "tool",
                   "automation", "ai agent", "agent", "digital product",
                   "printable", "template", "saas", "indie", "maker",
                   "пассивный доход", "подработка", "заработать онлайн",
                   "онлайн-бизнес", "малый бизнес", "цифровой продукт",
                   "приложение для", "автоматизация", "фриланс",
                   "venit pasiv", "afacere online", "mică afacere",
                   "produs digital", "aplicație pentru", "venit suplimentar",
                   "automatizare", "vânzări online",
                   # Topic.md темы владельца: заработок онлайн, ИИ, трейдинг, инвестиции
                   "заработок онлайн", "доход онлайн", "venit online",
                   "bani online", "искусственный интеллект",
                   "inteligență artificială", "трейдинг", "trading",
                   "инвестиции", "investiții", "акции", "acțiuni"]
# Hacker News: официальный API/Algolia. Ask HN = боль и вопросы; Show HN =
# только проверка «такое уже существует», не источник боли.
HN_ASK_QUERIES = ["how do you handle", "is there a tool", "spreadsheet",
                  "tired of", "what do you use for"]
HN_PAIN_WORDS = ["how do you", "is there", "tool", "spreadsheet", "tired of",
                 "what do you use", "looking for", "alternative to", "pain"]
HN_SHOW_MIN_POINTS = 50
FORUM_FEEDS = [
    # Reddit в робот не включаем: автоматизированный/коммерческий доступ по
    # Data API Terms требует одобренного применения; RSS неподдерживаемый.
    ("Россия: vc.ru стартапы и бизнес", "https://vc.ru/rss/all"),
    ("Россия: Habr", "https://habr.com/ru/rss/all/all/"),
    ("Румыния: StartupCafe", "https://startupcafe.ro/feed"),
    ("Румыния: HotNews Economie", "https://hotnews.ro/c/economie/feed"),
    ("Молдова: Bani.md стартапы", "https://bani.md/tag/startup-moldova/feed/"),
    ("Молдова: NewsMaker afaceri", "https://newsmaker.md/ro/tag/afaceri/feed"),
    ("Беларусь: dev.by ИТ и бизнес", "https://dev.by/rss"),
    ("Беларусь: Про бизнес", "https://probusiness.io/rss/all.rss"),
    ("Беларусь: Onliner Деньги", "https://money.onliner.by/feed"),
]
TOPICMD_PAGES = [
    ("Молдова: Topic.md форум Economie", "https://www.topicmd.com/forum.php?action=viewforum&forumid=8&subcat=71"),
    ("Молдова: Topic.md форум Internet", "https://www.topicmd.com/forum.php?action=viewforum&forumid=25"),
    ("Молдова: Topic.md форум Proiecte personale", "https://www.topicmd.com/forum.php?action=viewforum&forumid=35"),
]
# GitHub: только permissive-лицензии, живые проекты, без торговых ботов
# (стоп-слова в SIGNAL_NEGATIVE). Дата свежести подставляется в fetch_signals.
GITHUB_QUERIES = ["license:mit topic:etsy stars:20..5000 archived:false",
                  "license:apache-2.0 topic:template stars:20..5000 archived:false",
                  "license:mit topic:automation stars:20..5000 archived:false",
                  "license:bsd-3-clause topic:tool stars:20..5000 archived:false"]

def _signal_ok(title):
    t = title.lower()
    if not title or any(n in t for n in SIGNAL_NEGATIVE):
        return False
    return any(p in t for p in SIGNAL_POSITIVE)

# Бесплатный машинный перевод заголовков сигналов без токенов и ключа:
# Google Translate (публичный gtx) -> MyMemory -> Argos офлайн ->
# словарь -> честное «перевод не удался». Молча original больше нет.
def _parse_google(text):
    data = json.loads(text)
    return "".join(seg[0] for seg in data[0] if seg and seg[0]).strip()

def _parse_mymemory(text):
    data = json.loads(text)
    return (data.get("responseData") or {}).get("translatedText", "").strip()

# Словарный запасной перевод, когда сервисы недоступны (Google/MyMemory
# с IP GitHub Actions отвечают 429: квота на общий IP исчерпана, проверено
# 02.01.2027). Словарь не заменяет машинный перевод, но заголовок становится
# читаемым по-русски, а подпись честно говорит "dictionary".
WORDS_RU = {
 "passive":"пассивный","income":"доход","app":"приложение","apps":"приложения",
 "tool":"инструмент","tools":"инструменты","template":"шаблон","templates":"шаблоны",
 "automation":"автоматизация","automated":"автоматизированный","agent":"агент",
 "agents":"агенты","ai":"ИИ","open":"открытый","source":"исходный код",
 "free":"бесплатный","online":"онлайн","business":"бизнес","small":"малый",
 "make":"зарабатывать","money":"деньги","earn":"зарабатывать","earning":"заработок",
 "side":"подработка","hustle":"подработка","job":"работа","jobs":"работа",
 "work":"работа","remote":"удалённая","freelance":"фриланс","sell":"продавать",
 "selling":"продажа","shop":"магазин","store":"магазин","market":"рынок",
 "digital":"цифровой","product":"продукт","products":"продукты","service":"сервис",
 "platform":"платформа","website":"сайт","web":"веб","api":"API","data":"данные",
 "local":"локальный","cloud":"облако","desktop":"компьютер","mobile":"мобильный",
 "phone":"телефон","video":"видео","audio":"аудио","voice":"голос","text":"текст",
 "language":"язык","learn":"учить","learning":"обучение","course":"курс",
 "book":"книга","guide":"руководство","list":"список","best":"лучший",
 "new":"новый","simple":"простой","easy":"лёгкий","fast":"быстрый",
 "general":"универсальный","purpose":"назначение","all-in-one":"всё в одном",
 "one":"один","click":"клик","everything":"всё","included":"включено",
 "project":"проект","projects":"проекты","code":"код","developer":"разработчик",
 "developers":"разработчики","software":"программы","test":"тест","testing":"тестирование",
 "engine":"движок","framework":"фреймворк","library":"библиотека","server":"сервер",
 "client":"клиент","user":"пользователь","users":"пользователи","personal":"личный",
 "private":"приватный","privacy":"приватность","secure":"безопасный","security":"безопасность",
 "avoid":"избежать","using":"используете","use":"использовать","what":"что",
 "how":"как","why":"почему","when":"когда","where":"где","who":"кто",
 "your":"ваш","you":"вы","for":"для","with":"с","without":"без","and":"и",
 "the":"","a":"","an":"","to":"к","of":"","in":"в","on":"на","from":"из",
 "background":"фоновые","login":"логин","logins":"логины","connector":"коннектор",
 "connectors":"коннекторы","control":"управление","plane":"плоскость","long-horizon":"долгосрочных",
 "coding":"программирования","cross-session":"между сессиями","memory":"память",
 "adaptive":"адаптивная","workflow":"рабочий процесс","workflows":"рабочие процессы",
 "routing":"маршрутизация","multi-agent":"многоагентная","teams":"команды",
 "resumable":"возобновляемая","overnight":"ночная","execution":"выполнение",
 "verifiable":"проверяемые","evidence":"доказательства","top":"поверх",
 "modular":"модульный","monolith":"монолит","boilerplate":"заготовка",
 "vertical":"вертикальные","slices":"срезы","clean":"чистая","architecture":"архитектура",
 "feature":"функция","features":"функции","transactional":"транзакционный",
 "outbox":"исходящие","identity":"идентификация","run":"запуск","single":"один",
 "environment":"окружение","variable":"переменная","pure":"чистый",
 "generate":"генерировать","edit":"редактировать","validate":"проверять",
 "documents":"документы","document":"документ","file":"файл","files":"файлы",
 "titles":"заголовки","descriptions":"описания","tags":"теги","written":"написанные",
 "lock":"привязка","in":"в","ask":"спрашивают","show":"показывают",
 "looking":"ищу","friend":"друг","help":"помощь","need":"нужно","want":"хочу",
 "build":"строить","built":"построил","made":"сделал","create":"создать",
 "generator":"генератор","ideas":"идеи","idea":"идея","startup":"стартап",
 "invest":"инвестировать","investing":"инвестирование","stocks":"акции",
 "trading":"трейдинг","crypto":"крипта","price":"цена","cheap":"дешёвый",
 "home":"дом","house":"дом","garden":"сад","dog":"собака","cat":"кот",
 "health":"здоровье","food":"еда","travel":"путешествия","car":"машина",
 "children":"дети","kids":"дети","school":"школа","teacher":"учитель",
 "german":"немецкий","english":"английский","russian":"русский",
 "exam":"экзамен","speaking":"разговорная практика","practice":"практика",
 "daily":"ежедневный","every":"каждый","day":"день","week":"неделя",
 "month":"месяц","year":"год","today":"сегодня","first":"первый",
 "real":"настоящий","problem":"проблема","solution":"решение",
 "check":"проверка","find":"найти","search":"поиск","monitor":"мониторинг",
 "alert":"оповещение","alerts":"оповещения","notification":"уведомление",
 "calendar":"календарь","task":"задача","tasks":"задачи","note":"заметка",
 "notes":"заметки","photo":"фото","image":"картинка","music":"музыка",
 "game":"игра","games":"игры","fitness":"фитнес","sleep":"сон",
}
PHRASES_RU = {
 "passive income":"пассивный доход","side hustle":"подработка",
 "open source":"открытый исходный код","all-in-one":"всё в одном",
 "machine learning":"машинное обучение","artificial intelligence":"искусственный интеллект",
 "small business":"малый бизнес","make money":"зарабатывать деньги",
 "work from home":"работа из дома","lock in":"привязки к поставщику",
 "lock-in":"привязки к поставщику",
}

def dictionary_translate(title):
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

_ARGOS = {"tried": False, "fn": None}
ARGOS_MODEL_URL = "https://argos-net.com/v1/translate-en_ru-1_9.argosmodel"

def _argos_translate(title):
    """Офлайн-перевод en->ru внутри робота, без квот сервисов.
    Модель Argos (187 МБ) + ctranslate2/sentencepiece ставятся один раз
    за запуск; любая ошибка -> None, робот не падает, дальше словарь."""
    if not _ARGOS["tried"]:
        _ARGOS["tried"] = True
        try:
            try:
                import ctranslate2, sentencepiece
            except ImportError:
                import subprocess, sys
                subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                                "ctranslate2", "sentencepiece"],
                               check=True, timeout=600)
                import ctranslate2, sentencepiece
            import glob, tempfile, zipfile
            tmp = tempfile.mkdtemp(prefix="idea-lab-argos-")
            archive = os.path.join(tmp, "en_ru.argosmodel")
            req = urllib.request.Request(ARGOS_MODEL_URL,
                                         headers={"User-Agent": "idea-lab/1.0"})
            with urllib.request.urlopen(req, timeout=300) as r, open(archive, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
            with zipfile.ZipFile(archive) as z:
                z.extractall(tmp)
            base = glob.glob(os.path.join(tmp, "*", "model"))[0]
            spm_path = glob.glob(os.path.join(tmp, "*", "sentencepiece.model"))[0]
            sp = sentencepiece.SentencePieceProcessor(model_file=spm_path)
            translator = ctranslate2.Translator(base, device="cpu")
            def run(s):
                toks = sp.encode(s, out_type=str)
                out = translator.translate_batch([toks])[0].hypotheses[0]
                return sp.decode(out)
            _ARGOS["fn"] = run
        except Exception:
            _ARGOS["fn"] = None
    if _ARGOS["fn"] is None:
        return None
    try:
        out = (_ARGOS["fn"](title) or "").strip()
        return out or None
    except Exception:
        return None

def translate_signal(title, fetch=None, argos=None):
    real_run = fetch is None
    if fetch is None:
        def fetch(url):
            req = urllib.request.Request(url, headers={"User-Agent": "idea-lab/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.read().decode("utf-8", "replace")
    if re.search(r"[а-яё]", title.lower()):
        return title, "original"
    if re.search(r"[ăâîșț]", title.lower()) or any(
            w in title.lower() for w in ("venit", "afacere", "aplicație", "pentru", "moldova")):
        # Румынский не переводим.
        return title, "original"
    lang = "en"
    q = urllib.parse.quote(title)
    attempts = [
        ("google", f"https://translate.googleapis.com/translate_a/single?client=gtx&sl={lang}&tl=ru&dt=t&q={q}", _parse_google),
        ("mymemory", f"https://api.mymemory.translated.net/get?q={q}&langpair={lang}|ru", _parse_mymemory),
    ]
    for name, url, parse in attempts:
        try:
            out = parse(fetch(url))
            if out and out.lower() != title.lower() and re.search(r"[а-яё]", out, re.I):
                return out, name
        except Exception:
            continue
    # Сервисы недоступны (429 на общем IP): офлайн Argos, затем словарь.
    # Argos ставим только в настоящем запуске робота, не в тестах.
    argos_fn = argos if argos is not None else (_argos_translate if real_run else None)
    if argos_fn is not None:
        out = argos_fn(title)
        if out and out.lower() != title.lower() and re.search(r"[а-яё]", out, re.I):
            return out, "argos"
    out = dictionary_translate(title)
    if out and out.lower() != title.lower() and re.search(r"[а-яё]", out, re.I):
        return out, "dictionary"
    return title, "перевод не удался"

def add_translations(signals, fetch=None, argos=None):
    for it in signals:
        it["title_ru"], it["translation"] = translate_signal(it["title"], fetch=fetch, argos=argos)
    return signals

BELARUS_EU_IDEAS = ["пассивный доход", "подработка", "заработать онлайн",
                    "онлайн-бизнес", "малый бизнес", "цифровой продукт",
                    "приложение для", "автоматизация", "фриланс",
                    "удалённая работа", "продажи онлайн", "заработок онлайн",
                    "искусственный интеллект"]

def _belarus_signal_ok(title):
    """Беларусь: только применимые в ЕС идеи и только на русском."""
    t = title.lower()
    if not re.search(r"[а-яё]", t) or re.search(r"[іїўґ]", t):
        return False
    if any(n in t for n in SIGNAL_NEGATIVE):
        return False
    return any(p in t for p in BELARUS_EU_IDEAS)

def parse_forum_feed(xml_text, source):
    out = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    for node in root.iter():
        if node.tag.rsplit('}', 1)[-1] not in ('item', 'entry'):
            continue
        title = link = sig_date = ''
        for child in node:
            tag = child.tag.rsplit('}', 1)[-1]
            if tag == 'title' and child.text:
                title = child.text.strip()
            elif tag == 'link':
                link = (child.text or child.get('href') or '').strip()
            elif tag in ('pubDate', 'published', 'updated', 'date') and child.text:
                sig_date = _norm_date(child.text)
        ok = _belarus_signal_ok(title) if source.startswith("Беларусь:") else _signal_ok(title)
        if ok:
            out.append({"title": title, "link": link, "source": source, "kind": "forum", "date": sig_date})
    return out[:5]

def parse_topicmd_signals(html_text, source):
    """Topic.md: RSS нет; только заголовки тем с первой страницы раздела."""
    import html as _html
    out, seen = [], set()
    for href, inner in re.findall(r'<a[^>]+href=["\']([^"\']*action=viewtopic[^"\']*)["\'][^>]*>(.*?)</a>', html_text, re.S | re.I):
        title = re.sub(r'\s+', ' ', _html.unescape(re.sub(r'<[^>]+>', ' ', inner))).strip()
        link = _html.unescape(href)
        if link.startswith('/'):
            link = 'https://www.topicmd.com' + link
        elif not link.startswith('http'):
            link = 'https://www.topicmd.com/' + link.lstrip('./')
        key = re.sub(r'\W+', '', title.lower())
        if not title or len(title) < 8 or key in seen:
            continue
        seen.add(key)
        if _signal_ok(title):
            out.append({"title": title, "link": link, "source": source, "kind": "forum"})
    return out[:5]


def parse_hn_signals(json_text, kind="ask"):
    out = []
    try:
        hits = json.loads(json_text).get("hits", [])
    except Exception:
        return out
    for h in hits:
        title = (h.get("title") or "").strip()
        low = title.lower()
        if not title or any(n in low for n in SIGNAL_NEGATIVE):
            continue
        if kind == "show":
            if (h.get("points") or 0) < HN_SHOW_MIN_POINTS or not _signal_ok(title):
                continue
            source = "Hacker News Show HN — уже существует, проверка конкурентов"
        else:
            if not any(w in low for w in HN_PAIN_WORDS):
                continue
            source = "Hacker News Ask HN — боль и вопросы"
        out.append({"title": title,
                    "link": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID','')}",
                    "source": source, "kind": "forum", "date": _norm_date(h.get("created_at"))})
    return out[:5]

def parse_github_signals(json_text):
    out = []
    try:
        repos = json.loads(json_text).get("items", [])
    except Exception:
        return out
    for r in repos:
        lic = ((r.get("license") or {}).get("spdx_id") or "").strip()
        if lic not in ALLOWED_LICENSES:
            continue
        title = (r.get("full_name", "") + " — " + (r.get("description") or "")).strip(" —")
        if _signal_ok(title):
            out.append({"title": title, "link": r.get("html_url", ""),
                        "source": "GitHub", "kind": "github", "license": lic,
                        "stars": r.get("stargazers_count", 0), "date": _norm_date(r.get("pushed_at") or r.get("created_at"))})
    return out[:5]

def fetch_signals(fetch=None, old_signals=None):
    """fetch(url)->text подменяется в тестах; ошибки источников не падаем."""
    if fetch is None:
        def fetch(url):
            req = urllib.request.Request(url, headers={"User-Agent": "idea-lab/1.0",
                                                       "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8", "replace")
    signals, errors = [], []
    for q in HN_ASK_QUERIES:
        try:
            url = ("https://hn.algolia.com/api/v1/search_by_date?query="
                   + urllib.parse.quote(q) + "&tags=ask_hn&hitsPerPage=20")
            signals += parse_hn_signals(fetch(url), kind="ask")
        except Exception as e:
            errors.append(f"Hacker News Ask HN: {e}")
    try:
        url = ("https://hn.algolia.com/api/v1/search_by_date?query="
               + urllib.parse.quote("tool app template automation")
               + "&tags=show_hn&hitsPerPage=30")
        signals += parse_hn_signals(fetch(url), kind="show")
    except Exception as e:
        errors.append(f"Hacker News Show HN: {e}")
    for name, url in FORUM_FEEDS:
        try:
            signals += parse_forum_feed(fetch(url), name)
        except Exception as e:
            errors.append(f"{name}: {e}")
    for name, url in TOPICMD_PAGES:
        try:
            signals += parse_topicmd_signals(fetch(url), name)
        except Exception as e:
            errors.append(f"{name}: {e}")
    from datetime import timedelta
    fresh_after = (date.today() - timedelta(days=365)).isoformat()
    for q in GITHUB_QUERIES:
        try:
            url = ("https://api.github.com/search/repositories?q="
                   + urllib.parse.quote(q + f" pushed:>{fresh_after}")
                   + "&sort=updated&order=desc&per_page=10")
            signals += parse_github_signals(fetch(url))
        except Exception as e:
            errors.append(f"GitHub {q}: {e}")
    seen, uniq = set(), []
    for it in signals:
        key = re.sub(r"\W+", "", it["title"].lower())
        if key not in seen:
            seen.add(key); uniq.append(it)
    old_first = {}
    for it in (old_signals or []):
        k = re.sub(r"\W+", "", str(it.get("title", "")).lower())
        if k and it.get("first_seen"):
            old_first[k] = it["first_seen"]
    today = date.today().isoformat()
    for it in uniq:
        k = re.sub(r"\W+", "", it["title"].lower())
        it["first_seen"] = old_first.get(k, today)
        if not it.get("date"):
            it["date"] = it["first_seen"]
    uniq.sort(key=lambda x: (x.get("date", ""), x.get("first_seen", "")), reverse=True)
    return add_translations(uniq[:20]), errors

def main():
    seed = int(date.today().strftime("%Y%m%d"))
    rng = random.Random(seed)
    combos = [c for c in itertools.product(PAINS, FORMATS, CHANNELS, TWISTS, MARKETS) if c[0][3] in c[4][1]]
    rng.shuffle(combos)
    fresh = [i for i in (make_idea(rng, c) for c in combos[:PER_DAY]) if i]
    old, old_signals = [], []
    if os.path.exists(DATA):
        try:
            prev = json.load(open(DATA, encoding="utf-8"))
            old = prev.get("ideas", []); old_signals = prev.get("signals", [])
        except Exception:
            old, old_signals = [], []
    for i in old:
        if not (i.get("description") or {}).get("what") and i.get("who") and i.get("pain"):
            try:
                i["description"] = describe_idea(i)
            except Exception:
                pass
    by_id = {i["id"]: i for i in old}
    for i in fresh:
        by_id.setdefault(i["id"], i)
    best = select_best(list(by_id.values()), KEEP)
    signals, signal_errors = fetch_signals(old_signals=old_signals)
    out = {"updated": date.today().isoformat(), "tried_today": PER_DAY,
           "signals": signals, "signal_errors": signal_errors,
           "kept": len(best), "ideas": best,
           "note": "Идея не доказательство спроса и не обещание дохода. Уникальность комбинации не гарантия отсутствия похожих продуктов: перед продажей проверить чужие права и правила площадки."}
    json.dump(out, open(DATA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"tried={PER_DAY} kept={len(best)} top_score={best[0]['score'] if best else 0}")

if __name__ == "__main__":
    main()
