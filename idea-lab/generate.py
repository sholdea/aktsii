#!/usr/bin/env python3
"""IdeaLab: daily combinatorial idea generator. No AI, no tokens, stdlib only.
Combines pain x format x channel x automation x twist, scores against Andrey's
goals (free start, <=10000 EUR, ~1% participation, legal, real pain),
keeps only the best, deduplicated, in data.json. Idea != proof of demand."""
import hashlib, itertools, json, os, random
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data.json")
KEEP = 30          # best ideas kept overall
PER_DAY = 500      # combinations tried per run

PAINS = [  # (who, pain, pain_strength 1-5)
 ("ученики экзамена DTZ B1", "не знают, что говорить на Sprechen", 5),
 ("ученики немецкого A2-B1", "забывают фразы без повторения вслух", 4),
 ("новички-инвесторы в Германии", "не понимают, дешёвая акция или ловушка", 4),
 ("искатели работы в Германии", "пропускают новые вакансии своей профессии", 4),
 ("продавцы на eBay Kleinanzeigen", "не знают честную цену вещи", 3),
 ("учителя немецкого", "тратят вечера на карточки и упражнения", 4),
 ("родители школьников", "детям скучно учить науку", 3),
 ("владельцы малых фирм в Германии", "теряют заявки без автоответа", 4),
 ("трейдеры MT4", "считают лот и риск вручную и ошибаются", 3),
 ("люди, изучающие английский", "боятся говорить и молчат", 4),
 ("переехавшие в Германию", "не понимают письма ведомств", 5),
 ("покупатели подержанной техники", "переплачивают, не зная рыночной цены", 3),
 ("люди с телефоном Android/iPhone", "нет простого приложения одной задачи без рекламы и подписки", 4),
 ("пожилые люди с телефоном", "приложения перегружены, нужна одна большая кнопка", 4),
 ("люди в Германии без немецкого", "нет приложения-помощника для писем, терминов и звонков", 5),
 ("родители и дети", "нет безопасного приложения науки без рекламы", 3),
 ("велосипедисты и любители прогулок", "нет простого приложения маршрутов и аудио без подписки", 3),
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

def score(pain, fmt, chan):
    _, strength = pain[1], pain[2]
    effort, auto = fmt[1], fmt[2]
    reach, cost = chan[1], chan[2]
    s = strength * 4 + auto * 3 + reach * 2 - effort * 2 - cost
    return s  # max ~ 20+15+10-2=43

def make_idea(rng, combo):
    pain, fmt, chan, twist = combo
    title = f"{fmt[0].capitalize()} для: {pain[0]} — {pain[1]}"
    if any(b in title.lower() for b in BANNED):
        return None
    price = rng.choice(PRICES)
    idea = {
        "title": title,
        "who": pain[0], "pain": pain[1], "format": fmt[0],
        "channel": chan[0], "twist": twist, "price_eur": price,
        "start_cost_eur": chan[2], "participation": "около 1%: публикация и проверка",
        "legal": "свои тексты/код, чужие права не используются; перед продажей проверить правила площадки, Gewerbe и налоги",
        "score": score(pain, fmt, chan),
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
    idea["id"] = hashlib.sha256((title + twist).encode()).hexdigest()[:12]
    return idea

def main():
    seed = int(date.today().strftime("%Y%m%d"))
    rng = random.Random(seed)
    combos = list(itertools.product(PAINS, FORMATS, CHANNELS, TWISTS))
    rng.shuffle(combos)
    fresh = [i for i in (make_idea(rng, c) for c in combos[:PER_DAY]) if i]
    old = []
    if os.path.exists(DATA):
        try:
            old = json.load(open(DATA, encoding="utf-8")).get("ideas", [])
        except Exception:
            old = []
    by_id = {i["id"]: i for i in old}
    for i in fresh:
        by_id.setdefault(i["id"], i)
    best = sorted(by_id.values(), key=lambda x: -x["score"])[:KEEP]
    out = {"updated": date.today().isoformat(), "tried_today": PER_DAY,
           "kept": len(best), "ideas": best,
           "note": "Идея не доказательство спроса и не обещание дохода. Уникальность комбинации не гарантия отсутствия похожих продуктов: перед продажей проверить чужие права и правила площадки."}
    json.dump(out, open(DATA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"tried={PER_DAY} kept={len(best)} top_score={best[0]['score'] if best else 0}")

if __name__ == "__main__":
    main()
