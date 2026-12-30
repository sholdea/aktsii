#!/usr/bin/env python3
"""Build humour-deutsch/index.html from scenes.json (audio pre-embedded, Katja).
No network, no edge-tts needed: scenes and queue carry base64 mp3 in item["a"].
Run from repo root: python3 humour-deutsch/build.py"""
import datetime, json, os
HERE=os.path.dirname(os.path.abspath(__file__))
TEMPLATE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex, nofollow, noarchive"><title>Немецкий с юмором</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0d1117;color:#e6edf3;font-family:system-ui,sans-serif}
main{max-width:760px;margin:auto;padding:clamp(12px,4vw,24px)}
h1{font-size:clamp(24px,6vw,32px);margin:.3em 0}.sub{color:#9fb0c3;line-height:1.5}
.card{background:#161b22;border:1px solid #2b3542;border-radius:16px;padding:clamp(12px,3.5vw,18px);margin:14px 0}
.de{font-size:clamp(19px,5vw,23px);font-weight:700;color:#7ee2c8;line-height:1.35}
.ru{color:#c9d6e3;margin:8px 0;line-height:1.45}
.why{background:#1d2633;border-radius:12px;padding:12px;line-height:1.55}
button{background:#1f6feb;color:#fff;border:0;border-radius:12px;padding:12px 16px;font-size:16px;margin:8px 6px 0 0;cursor:pointer;min-height:48px}
button.alt{background:#2b3542}button:active{opacity:.8}
select{width:100%;background:#161b22;color:#e6edf3;border:1px solid #2b3542;border-radius:12px;padding:13px;font-size:17px;margin-top:6px}
.ok{color:#7ee2c8}.bad{color:#ff9d9d}.new{color:#ffd479;font-weight:700}
@media(max-width:480px){button{width:100%;margin-right:0}}.langtoggle{display:flex;gap:8px;margin:14px 0}.langtoggle button{flex:1;background:#1a222c;border:1px solid #2b3745;font-weight:700}.langtoggle button.on{background:#1f6feb}
</style></head>
<body><main><h1 id="appTitle">😄 Немецкий с юмором</h1>
<p class="sub">Живая сцена → смешная фраза → разбор по кусочкам → повтори вслух. Как в кино, только ты главный герой.<br>
Сцен: <b>__COUNT__</b>. Каждый день добавляются 3 новые сцены — самые свежие сверху списка.</p>
<label>Сцена:<select id="scene"></select></label><div id="app"></div>
<p class="sub">Тексты придуманы специально для этого приложения. Голос — естественный, как у живого человека, с интонацией.</p></main>
<script>
const L=__DATA__;
const sel=document.getElementById('scene'),app=document.getElementById('app');
const order=L.map((s,i)=>i).reverse();
order.forEach((i,pos)=>{let o=document.createElement('option');o.value=i;o.textContent=(pos<3?'🆕 ':'')+L[i].t;sel.appendChild(o)});
let _player=null;
function speak(i,j){if(!_player){_player=new Audio();_player.preload='auto';}try{_player.pause();}catch(e){}_player.src='data:audio/mpeg;base64,'+L[i].items[j].a;const pr=_player.play();if(pr&&pr.catch)pr.catch(()=>{})}
function esc(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;')}
function render(){let i=+sel.value,s=L[i];
let quizOpts=s.items.map((x,j)=>j).sort((a,b)=>((a*7+i)%3)-((b*7+i)%3));
app.innerHTML='<h2>'+esc(s.t)+'</h2>'+s.items.map((x,j)=>`<div class="card"><div class="de">${esc(x.de)}</div><div class="ru">${esc(x.ru)}</div><div class="why">💡 ${esc(x.why)}</div><button onclick="speak(${i},${j})">🔊 Слушать</button><button class="alt" onclick="this.textContent='🎤 Повтори вслух 3 раза!'">🎤 Повторить вслух</button></div>`).join('')
+`<div class="card"><b>Мини-проверка:</b> как переводится «${esc(s.items[0].de)}»?<br>`
+quizOpts.map(j=>`<button class="alt" onclick="chk(this,${j===0?1:0})">${esc(s.items[j].ru)}</button>`).join('')
+`<div id="res"></div></div>`}
function chk(b,ok){document.getElementById('res').innerHTML=ok?'<p class="ok">✅ Верно! Ты уже почти в кино.</p>':'<p class="bad">❌ Не то. Посмотри первую карточку выше.</p>'}
sel.onchange=render;render();
</script><style>.appfooter{max-width:760px;margin:26px auto 10px;padding:14px 16px 22px;color:#9fb0c0;font-size:13px;line-height:1.55;border-top:1px solid #2b3947;overflow-wrap:anywhere}</style><footer class="appfooter">Эта версия страницы собрана __BUILDDATE__; новые сцены добавляются ежедневно, и дата сборки обновляется при каждой новой сборке. Страница скрыта из поиска (noindex), но это не пароль: её откроет любой, у кого есть ссылка, — ссылку давай только своим.</footer></body></html>"""

scenes=json.load(open(os.path.join(HERE,"scenes.json"),encoding="utf-8"))
for s in scenes:
    for it in s["items"]:
        assert it.get("a"), f"missing audio: {it.get('de')}"
html=(TEMPLATE.replace("__DATA__",json.dumps(scenes,ensure_ascii=False))
      .replace("__COUNT__",str(len(scenes)))
      .replace("__BUILDDATE__",datetime.date.today().strftime("%d.%m.%Y")))
out=os.path.join(HERE,"index.html")
open(out,"w",encoding="utf-8").write(html)
print(f"scenes={len(scenes)} phrases={sum(len(s['items']) for s in scenes)} bytes={len(html.encode())}")
