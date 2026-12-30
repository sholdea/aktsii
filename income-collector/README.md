# Сборщик заголовков о заработке (без Muse)

GitHub-робот собирает публичные RSS, фильтрует мусор по словам
(минус: garantiert, schnell reich, Signal, Webinar, Coaching, Millionär;
плюс: ETF, Sparplan, Investieren, Automatisierung, passives Einkommen),
пишет короткий список `data.json` + `headlines.md` (максимум 20).
Muse смотрит только короткий список — токенов мало. Доход не обещается,
заголовок — не доказательство.

## Шаг Андрея: создать workflow (один раз)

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
