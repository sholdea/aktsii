#!/usr/bin/env python3
"""Тесты приложения акций. Ничего не меняют: читают index.html и data/data.json
прямо из репозитория (скрипт лежит в tests/, приложение — уровнем выше).
Запуск: python3 tests/test_aktsii.py [index.html] [data.json]
Ловит: дубли блоков/дат, пропавшие кнопки/таблицы/руководство/секторы/тикеры,
порядок блоков внизу, базовый ETF, суммы бумажных портфелей и счётчики скана.
"""
import json, re, subprocess, sys, tempfile, collections, os
HERE=os.path.dirname(os.path.abspath(__file__))
IDX=sys.argv[1] if len(sys.argv)>1 else os.path.join(HERE,'..','index.html')
DATA=sys.argv[2] if len(sys.argv)>2 else os.path.join(HERE,'..','data','data.json')
s=open(IDX,encoding='utf-8').read()
fails=[]; passes=0
def check(name,cond,detail=''):
    global passes
    if cond: passes+=1; print(f'PASS {name}')
    else: fails.append(name); print(f'FAIL {name} {detail}')
def cnt(p): return s.count(p)
# Приватность и каркас
check('noindex meta один раз', cnt('<meta name="robots" content="noindex, nofollow, noarchive">')==1)
check('title один', cnt('<title>Поиск недооценённых акций</title>')==1)
ids=re.findall(r'\bid="([^"]+)"',s)
dup=[k for k,v in collections.Counter(ids).items() if v>1]
# sectorsSlot/potentialGuide живут в шаблонах Рейтинга и Потенциала, на экране один таб за раз
check('нет дублей id кроме шаблонных', set(dup)<={'sectorsSlot','potentialGuide'}, f'дубли={dup}')
# Руководство / секторы / данные: каждый блок один раз на таб
check('руководство Рейтинга один раз', cnt('Руководство по выбору акций: каждый столбец простыми словами</b>')==1)
check('руководство Потенциала один раз', cnt('Руководство по выбору акций: как читать показатели</b>')==1)
check('секторы один источник', cnt('Секторы и виды диверсификации простыми словами')>=1)
check('дата Потенциала без дубля в шаблоне', cnt('Данные раздела: свежий скан от ${')==1, f"count={cnt('Данные раздела: свежий скан от ${')}")
check('нет старой подписи столбцов сверху', 'Что означает каждый столбец таблицы, хорошие и плохие значения' not in s)
# Порядок внизу: руководство -> секторы -> данные/рейтинг, в обоих табах
for tab,guide,data_mark in [('Рейтинг','каждый столбец простыми словами</b>','Рейтинг S&P 500: скан от ${'),
                            ('Потенциал','как читать показатели</b>','Данные раздела: свежий скан от ${')]:
    g=s.find(guide); slot=s.find('id="sectorsSlot"',g); d=s.find(data_mark,g)
    check(f'порядок внизу {tab}: руководство<секторы<данные', -1<g<slot<d, f'{g},{slot},{d}')
# Кнопки и вкладки не пропали
for label in ['✓ Только дешёвые по модели','По баллу','Идеи по потенциалу','€ Евро','$ Доллар','Как читать','Мой портфель','Потенциал']:
    check(f'кнопка/вкладка: {label}', label in s)
check('кнопки Крупный шрифт нет (убрана 01.01.2027 по слову владельца)', 'Крупный шрифт' not in s and 'PREFS.big' not in s)
# Таблицы: ключевые столбцы и порядок цена->диапазон->запас, отчёт перед флагами (в шаблоне заголовков)
for col in ['Справедливый диапазон','Запас прочности','Риск','Отчёт','Флаги','Инсайдеры']:
    check(f'столбец есть: {col}', col in s)
check('таблиц в шаблонах >=5', cnt('<table')>=5, f"count={cnt('<table')}")
# Тикеры-ссылки
check('класс тикера-ссылки задан', '.tickerbtn' in s)
check('тикер синий подчёркнутый', bool(re.search(r'\.tickerbtn\{[^}]*color:[^}]*text-decoration:underline',s)) or 'underline' in s[s.find('.tickerbtn'):s.find('.tickerbtn')+400])
check('карточка тикера открывается', 'openTicker' in s)
check('отрасль бизнеса в карточке', 'Чем зарабатывает' in s)
# Ссылки SEC 10-K в карточке тикера читаются на тёмной и светлой теме, не браузерный тёмно-синий
check('ссылки светло-синие подчёркнутые на тёмной теме', 'a{color:#60a5fa;text-decoration:underline' in s)
check('посещённые ссылки светло-синие на тёмной теме', 'a:visited{color:#93c5fd}' in s)
check('ссылки тёмно-синие на светлой теме', 'body.light a{color:#1d4ed8}' in s)
check('посещённые ссылки читаются на светлой теме', 'body.light a:visited{color:#6d28d9}' in s)
check('ссылки SEC 10-K в карточке есть', s.count('10-K в SEC')>=2 and 'Отчёты компании в SEC (10-K' in s)
# Базовый ETF неизменен и сумма 100
m=re.search(r'id:"base".*?positions:\[(.*?)\]\}',s,re.S)
targets=[int(x) for x in re.findall(r'target:(\d+)',m.group(1))] if m else []
check('базовый ETF веса 40/15/15/10/10/10', targets==[40,15,15,10,10,10], f'{targets}')
check('базовый ETF сумма 100%', sum(targets)==100)
# UCITS пять фондов: как другие готовые портфели, на графике и в картах символов
m=re.search(r'id:"ucits5".*?positions:\[(.*?)\]\}',s,re.S)
utargets=[float(x) for x in re.findall(r'target:([\d.]+)',m.group(1))] if m else []
check('UCITS5 веса 35/20/10/10/25', utargets==[35,20,10,10,25], f'{utargets}')
check('UCITS5 сумма 100%', sum(utargets)==100)
for tk in ['SXR8','SXRV','ZPRR','SXRU','PPFB']:
    check(f'UCITS5 {tk} в ETF_SYM', f'{tk}:"{tk}.DE"' in s.split('const ETF_SYM=')[1].split('};')[0])
    check(f'UCITS5 {tk} в symMap/SYM', s.count(f'{tk}:"{tk}.DE"')>=3, f"count={s.count(chr(34))}")
check('UCITS5 белый на тёмной теме', 'ucits5:"#ffffff"' in s)
check('UCITS5 чёрный на светлой теме', 'id==="ucits5"&&PREFS.theme==="light"?"#000000"' in s)
check('смена темы перерисовывает Портфели', 'if(tab==="port")render()' in s)
check('таблица и графики берут цвет через portfolioColor', s.count('portfolioColor(')>=7, f"count={s.count('portfolioColor(')}")
# Цвета линий вкладки Портфели вариант 1, но UCITS белый/чёрный по теме: Компании зелёные, S&P 500 серый как был
chart_colors={'base':'#3b82f6','companies':'#4ade80','ucits5':'#ffffff','careful':'#06b6d4','balanced':'#eab308','growth':'#f97316'}
check('единая карта цветов портфелей один раз', s.count('const PORTFOLIO_COLORS=')==1)
for pid,col in chart_colors.items():
    check(f'цвет {pid} задан в единой карте', s.count(f'{pid}:"{col}"')==1, f"count={s.count(pid+chr(58)+chr(34)+col+chr(34))}")
check('единая карта только в определении и portfolioColor', s.count('PORTFOLIO_COLORS')==2, f"count={s.count('PORTFOLIO_COLORS')}")
check('Компании снова зелёные', chart_colors['companies']=='#4ade80' and 'companies:"#a78bfa"' not in s)
check('цвета портфелей без дублей', len(set(chart_colors.values()))==len(chart_colors))
import colorsys
hues=[];rgbs=[]
for col in chart_colors.values():
    r,g,b=(int(col[i:i+2],16)/255 for i in (1,3,5)); hues.append(colorsys.rgb_to_hsv(r,g,b)[0]*360)
    rgbs.append(tuple(int(col[i:i+2],16) for i in (1,3,5)))
check('фиолетового и фуксии на графике портфелей нет', not any(250<=h<=340 for h in hues), f'hues={[round(x) for x in hues]}')
rgb_dists=[sum((a[k]-b[k])**2 for k in range(3))**0.5 for i,a in enumerate(rgbs) for b in rgbs[i+1:]]
check('цвета портфелей различимы по RGB минимум на 60', min(rgb_dists)>=60, f'min={min(rgb_dists):.1f}')
check('Рост оранжевый, не фиолетовый', chart_colors['growth']=='#f97316' and '#d946ef' not in s and '#6366f1' not in s)
# График просадок: шкала по фактическому минимуму, точные подписи, выше; состав внизу удалён
check('состав портфелей внизу удалён', 'Состав портфелей на графике:' not in s)
check('график просадок высотой 250', 'id="ddch" width="900" height="250"' in s and 'H=250' in s)
check('просадки: запас сверху и снизу шкалы', 'const top=depth*0.12,mn=-(depth*1.18)' in s)
check('просадки: линии обрезаны рамкой области', 'x.rect(L,T,iw,ih);x.clip()' in s and 'x.strokeRect(L,T,iw,ih)' in s)
check('просадки: координаты зажаты в область', 'const clamp=' in s and 'Y=v=>clamp(' in s and 'X=d=>clamp(' in s)
check('просадки: перерисовка при повороте/размере', 'addEventListener("resize"' in s and 'tab==="port"' in s)
check('шкала просадок по фактическому минимуму', 'rawMin' in s and 'mn=Math.floor(mn/5)*5' not in s)
check('подписи просадок точные без -0%', 'v===0?"0"' in s and 'for(let v=0;v>=mn;v-=step)' in s)
check('S&P 500 серый как был', 'const SP500_COLOR="#8a97ad"' in s and '#8a97ad' not in chart_colors.values())
check('старый зелёный UCITS5 убран', 'ucits5:"#34d399"' not in s)
check('UCITS5 кнопка на графике общая', 'toggleChartSel' in s and 'Показать на графике' in s)
check('слияние истории цен для новых фондов', 'mergeMissingPH' in s and 'data/portfolio_history.json' in s)
# Мой портфель всегда для сравнения на вкладке Портфели, как S&P 500, бежевый
check('мой портфель бежевый на тёмной теме', 'MY_PORTFOLIO_COLOR="#d6c7a8"' in s)
check('мой портфель бежевый темнее на светлой теме', 'MY_PORTFOLIO_COLOR_LIGHT="#9c7c4c"' in s and 'PREFS.theme==="light"?MY_PORTFOLIO_COLOR_LIGHT:MY_PORTFOLIO_COLOR' in s)
check('ряд моего портфеля строится из вкладки Мой портфель', 'function myPortfolioSeries()' in s and 'pfWeights()' in s.split('function myPortfolioSeries()')[1].split('function myPortfolioInRange')[0])
check('мой портфель нормируется к 10000 в периоде', 'function myPortfolioInRange(s)' in s and 'x.v/baseV*10000' in s)
check('мой портфель всегда строкой в таблице Портфелей', '${mineRow}${row("S&amp;P 500"' in s)
check('мой портфель не зависит от кнопок выбора графика', 'chartSel().includes("mine")' not in s and 'toggleChartSel(\'mine\')' not in s)
check('мой портфель линия на графике линий', 'x.strokeStyle=myPortfolioColor()' in s)
check('мой портфель линия на графике просадок', 'ddSeries.push({dates:mine.dates,vals:mine.vals,col:myPortfolioColor()})' in s)
check('шкала графика учитывает мой портфель', 'if(mine)all.push(...mine.vals)' in s)
check('приватность моего портфеля подписана', 'позиции никуда не отправляются' in s and 'в публичный код не попадают' in s)
check('позиции без истории цен честно названы', 'Без истории цен и потому не в линии' in s)
check('нет данных моего портфеля честно показано', 'нет линии: введи позиции с историей цен' in s)
# JS синтаксис каждого script
scripts=re.findall(r'<script>(.*?)</script>',s,re.S)
ok=True
for i,js in enumerate(scripts):
    with tempfile.NamedTemporaryFile('w',suffix='.js',delete=False,encoding='utf-8') as f: f.write(js); p=f.name
    r=subprocess.run(['node','--check',p],capture_output=True,text=True)
    if r.returncode!=0: ok=False; print('JS error script',i,r.stderr[:300])
check(f'JavaScript синтаксис ({len(scripts)} блоков)', ok)
# Данные: счётчики и суммы сходятся
try:
    d=json.load(open(DATA,encoding='utf-8'))
    check('данные: pricedCount = строк Рейтинга', d.get('pricedCount')==len(d.get('value',[])), f"{d.get('pricedCount')} vs {len(d.get('value',[]))}")
    check('данные: totals.count = строк Рейтинга', d.get('totals',{}).get('count')==len(d.get('value',[])))
    check('данные: growthScanned = строк Потенциала', d.get('growthScanned')==len(d.get('growth',[])))
    tickers=[r.get('ticker') for r in d.get('value',[])]
    check('данные: тикеры Рейтинга без дублей', len(tickers)==len(set(tickers)))
    for key in ['paperCurrent','paperGrowthCurrent']:
        pc=d.get(key,{})
        pos=pc.get('positions',[])
        if pos and pc.get('total') is not None:
            total=sum(p.get('value',0) for p in pos)
            check(f'сумма позиций {key} = total', abs(total-pc['total'])<1.0, f'{total:.2f} vs {pc["total"]}')
    print(f"INFO data scanDate={d.get('scanDate')} growthDate={d.get('growthDate')} value={len(d.get('value',[]))} growth={len(d.get('growth',[]))}")
except Exception as e:
    check('данные читаются', False, str(e))
check('руководство по портфелю внизу вкладки Портфели', 'readyPortfoliosCard()+portfoliosCard()+' in s and s.find('portfoliosCard()+') < s.find('Руководство по портфелю: состав'))
check('руководство по портфелю дизайн как Потенциал', '<details class="card rowcompact"><summary><b>📖 Руководство по портфелю: состав' in s)
check('нет дубля заголовка руководства по портфелю', 'Руководство: как собрать портфель и следить за ним' not in s)
check('нет дубля заголовка руководства по акциям', 'Руководство: как выбирать акцию по этой таблице' not in s)
check('руководства одним блоком без ontoggle-хака', "ontoggle=\"document.getElementById('portfolioGuide')" not in s and "ontoggle=\"document.getElementById('potentialGuide')" not in s)
check('содержимое руководства по портфелю внутри details', 'По экспертам и книгам: Грэм' in s and s.find('Руководство по портфелю: состав') < s.find('Главная мысль книг одной фразой') < s.find('Главная мысль книг одной фразой')+20000)
check('синей кнопки руководства по портфелю нет', 'Скрыть руководство по портфелю' not in s)

# Безопасность импорта: чужая ссылка/копия не должна внедрять код через тикер или ID портфеля
check('jsArg кодирует апостроф', 'const jsArg=' in s and 'replace(/\'/g,"%27")' in s)
check('тикер-кнопка без сырого onclick', "openTicker(decodeURIComponent('${jsArg(s)}'))" in s and "openTicker('${esc(s)" not in s)
check('ID портфеля без сырого onclick', "switchPF(decodeURIComponent('${jsArg(x.id)}'))" in s and "switchPF('${x.id}')" not in s)
check('ID портфеля проверяется при загрузке', '/^[A-Za-z0-9_-]{1,40}$/.test(x.id' in s)
check('тикеры чистятся при загрузке', s.count('replace(/[^A-Za-z0-9.\\-]/g,"")')>=2)

check('числовые поля импорта только числа', 'function numPF(' in s and 'x.goal.amount=numPF(x.goal.amount)' in s and 'x.tax.used=numPF(x.tax.used)' in s)
check('суммы и количество позиций числа', 'q.amount=Math.max(0,numPF(q.amount))' in s and 'q.qty=Math.max(0,numPF(q.qty))' in s and 'q.priceEur=numPF(q.priceEur)' in s)
check('старый формат копии тоже чистится', 'cleanPF({id:"main"' in s and s.count('cleanPF(')>=3)
check('период и тип сделки из списка', 'includes(x.period)?x.period:"half"' in s and 'q.type=q.type==="sell"?"sell":"buy"' in s)
check('ID готовых портфелей через jsArg', "toggleChartSel(decodeURIComponent('${jsArg(r.id)}'))" in s and "chooseReady(decodeURIComponent('${jsArg(r.id)}'))" in s)
check('поиск и черновик конструктора экранированы', 'value="${esc(query)}"' in s and 'sum:numPF(v.sum,10000)' in s)
check('дата последней копии проверяется', 'p.lastBackupAt=/^\\d{4}-\\d{2}-\\d{2}$/.test(p.lastBackupAt' in s and 'p.lastBackupAt=p.lastBackupAt||null' not in s)
check('fmtDate не возвращает сырой текст', 'p.every(x=>/^\\d+$/.test(x))' in s)
check('предупреждение о необычных цифрах в приложении', 'suspiciousFlags' in s and 'FCF доходность необычно высокая' in s and 'P/E необычно низкий' in s)
check('цитаты разового дохода в карточке', 'oneOffEvidence' in s and 'Робот прочитал текст годового отчёта 10-K' in s)
check('вывод для новичка в карточке', 'beginnerVerdict' in s and 'Не покупай без глубокой проверки' in s)
check('перспектива бизнеса в карточке', 'prospectOf' in s and 'Качество прошлого бизнеса' in s and 'не прогноз спроса' in s)
check('качество прошлого по доле и данным', 'данных мало для оценки прошлого' in s and 'денег больше, чем долга' in s)
check('пустые позиции отфильтрованы', 'filter(q=>q&&typeof q==="object")' in s)
# Внешний аудит 01.01.2027: IBKR/HON/PURR (акции/P/B/медиана), ADM (алмаз/запас)
check('алмаз: балл>=60 и запас 25-80%', 'c.score>=60' in s and '(c.margin||0)<=0.8' in s and 'нереально большой' in s)
import importlib.util as _ilu
os.environ.setdefault('SEC_CONTACT_EMAIL','test@example.com')
_spec=_ilu.spec_from_file_location('scan_mod', os.path.join(HERE,'..','scan.py'))
_scan=_ilu.module_from_spec(_spec); _spec.loader.exec_module(_scan)
def _facts(cover,diluted):
    from datetime import date as _d
    today=_d.today().isoformat()
    return {"facts":{"dei":{"EntityCommonStockSharesOutstanding":{"units":{"shares":[{"form":"10-K","end":today,"filed":today,"val":cover}]}}},
      "us-gaap":{"WeightedAverageNumberOfDilutedSharesOutstanding":{"units":{"shares":[{"form":"10-K","end":today,"filed":today,"val":diluted,"fp":"FY","start":str(_d.today().year-1)+today[4:]}]}}}}}
_sh,_corr=_scan.resolve_shares(_facts(444e6,1963e6))
check('IBKR: разбавленные акции вместо обложки', _corr and _sh==1963e6, f'{_sh} {_corr}')
_sh2,_corr2=_scan.resolve_shares(_facts(317e6,643e6))
check('HON: разбавленные акции вместо обложки', _corr2 and _sh2==643e6, f'{_sh2} {_corr2}')
_sh3,_corr3=_scan.resolve_shares(_facts(100e6,105e6))
check('обычная компания: обложка без коррекции', not _corr3 and _sh3==100e6)
_purr={"ticker":"PURR","sector":"Financials","price":10,"eps":0.5,"pe":5,"pb":1.13,"fcfYield":None,"margin":None,"netIncome":1e8,"sharesCorrected":True,"marketCap":1e9}
_scan.score_company(_purr)
check('PURR: баллы за P/B не начисляются при расхождении', _purr.get('valueScore') is None or _purr['valueScore']<90, str(_purr.get('valueScore')))
_med=[{"sector":"X","pe":10,"price":100,"eps":10},{"sector":"X","pe":12,"price":120,"eps":10},{"sector":"X","pe":14,"price":140,"eps":10},{"sector":"X","pe":16,"price":160,"eps":10},{"sector":"X","pe":18,"price":180,"eps":10},{"sector":"X","pe":2,"price":100,"eps":2}]
_scan.sector_medians(_med)
check('медиана сектора без расходящегося P/E', _med[0]['sectorMedianPe']==14, str(_med[0]['sectorMedianPe']))
check('расходящейся компании peVsSector не считается', _med[-1]['peVsSector'] is None)
_adm={"ticker":"ADM","sector":"Consumer Staples","price":62.02,"eps":2.26,"pe":27.4,"pb":1.0,"fcfYield":0.142,"margin":1.373,"marginBase":1.611,"netIncome":1.08e9,"epsGrowth":-0.40,"niCagr5":-0.095,"revGrowth":-0.033,"fcfToNi":3.9,"marketCap":29.5e9,"roe":0.04,"qualityScore":None}
_scan.score_company(_adm)
check('ADM: предупреждение о нереальном запасе в флагах', any('нереально большой' in f for f in _adm['flags']), str(_adm['flags']))
check('ADM: ловушка стоимости по падению прибыли и FCF>>прибыли', any('ловушка стоимости' in f for f in _adm['flags']), str(_adm['flags']))
check('ADM: не дешёвая по модели', _adm['verdict']!='дешёвая по модели', _adm['verdict'])
check('баллы за запас ограничены сверху', _adm['valueScore'] is not None and _adm['valueScore']<=85, str(_adm['valueScore']))
check('User-Agent без личного имени', (chr(65)+'ndrey Stocks') not in open(os.path.join(HERE,'..','scan.py'),encoding='utf-8').read())

_adm2=dict(_adm,margin=0.50,marginBase=0.55,momentum6m=0.30,flags=[])
_scan.score_company(_adm2)
check('ADM-подобная с запасом 50% тоже ловушка', any('ловушка стоимости' in f for f in _adm2['flags']) and _adm2['verdict']!='дешёвая по модели', str(_adm2['flags']))
check('карточка тикера алмаз только через isCheap', 'isCheap(c)?" 💎 дешёвая по модели"' in s)
check('флаг нереального запаса дублирован в JS до перескана', s.count('запас нереально большой')>=3)
_sh4,_corr4=_scan.resolve_shares(_facts(400e6,100e6), ni=1e9, eps=2.5)
check('сплит: свежая обложка не заменяется старым diluted', not _corr4 and _sh4==400e6, f'{_sh4} {_corr4}')
_sh5,_corr5=_scan.resolve_shares(_facts(100e6,105000))
check('diluted в тысячах не уничтожает компанию', not _corr5 and _sh5==100e6, f'{_sh5} {_corr5}')
_cand={"ticker":"XXX","sector":"Energy","score":71.1,"price":10,"margin":1.37,"netIncome":1e8,"pe":15,"eps":0.67,"flags":["⚠ запас нереально большой, модель может ошибаться"],"instrumentType":"common stock","turnover":5e6}
check('check3 не покупает запас +137%', _scan.check3_candidates([_cand],set(),{})==[])
_cand2=dict(_cand,margin=0.5,flags=[],score=53.8)
check('check3 не покупает балл ниже 60', _scan.check3_candidates([_cand2],set(),{})==[])

print(f'\nИТОГО: PASS {passes}, FAIL {len(fails)}' + (f' — {fails}' if fails else ''))
sys.exit(1 if fails else 0)
