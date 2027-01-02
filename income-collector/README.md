# Сборщик заголовков о заработке (без Muse)

GitHub-робот собирает публичные RSS Европы, США, Азии и Австралии
(20 источников в `sources.json`), строго фильтрует мусор по словам:
сильный признак (ETF, Sparplan, passive income, Altersvorsorgedepot)
проходит один, слабые слова только по два вместе, минус-слова
(garantiert, schnell reich, Signal, Webinar, Coaching, Millionär,
casino, lotto) отсекают заголовок целиком. Пишет короткий список
`data.json` + `headlines.md` (максимум 30).
Заголовки переводятся на русский бесплатным машинным переводчиком
в `collect.py` (`title_ru`, поле `translation` — источник), без токенов
и без ключа: Google Translate, запасной MyMemory, если оба упали —
словарный перевод. Переводится только финальный список после фильтра.
Честно: машинный перевод может ошибаться в именах и терминах,
оригинал показан рядом.
Muse смотрит только короткий список — токенов мало. Доход не обещается,
заголовок — не доказательство.
Чужие льготы и пенсионные программы (Saver's Match, 401(k), Roth IRA,
superannuation и т.п.) отсекаются целиком: из Германии недоступны.
Заголовки с пометкой ✅ применимо из Германии (немецкие программы и
переносимые идеи) робот ставит первыми, 💡 — чужая новость/идея,
применимость проверить. На странице кнопка «☆ Мне интересно» сохраняет
выбор в браузере, «Скопировать интересные» даёт список для Tinka —
анализ только выбранного, токенов мало.

## Шаг владельца: создать workflow (один раз)

Открой https://github.com/sholdea/aktsii/new/main/.github/workflows
Имя файла: `income-collector.yml`
Содержимое:

```yaml
name: Income collector
on:
  schedule:
    - cron: "15 5 * * 1"
  workflow_dispatch:
permissions:
  contents: write
jobs:
  collect:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: python3 income-collector/collect.py
      - run: |
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add income-collector/data.json income-collector/headlines.md
          git diff --cached --quiet || git commit -m "income collector headlines"
          git pull --rebase
          git push
```

Commit changes. Дальше робот сам по понедельникам, карточек одобрения нет.
