"""HTML-шаблоны страниц OrdersPanel.

Вынесены из app.py: шаблоны занимают много строк и не связаны с логикой.
"""

TEMPLATES_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>Шаблоны</title>
<style>body{font-family:system-ui;margin:20px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:6px}input,textarea,select{padding:4px}</style></head><body>
<h2>Шаблоны заказов</h2>
<form method=post action='/template/new' style='margin-bottom:20px'>
<input name=name placeholder='Имя шаблона' required> <input name=title placeholder='Название заказа' required>
<input name=deadline_days type=number value=0 min=0 placeholder='Срок через (дней)'>
<select name=client_id><option value=''>— клиент —</option>{% for c in clients %}<option value='{{c.id}}'>{{c.name}}</option>{% endfor %}</select><br>
<textarea name=description placeholder='Описание' rows=2 cols=60></textarea><br>
<button>Сохранить шаблон</button></form>
<table><tr><th>Имя</th><th>Заказ</th><th>Клиент</th><th>Срок (дн.)</th><th></th></tr>
{% for t in rows %}<tr><td>{{t.name}}</td><td>{{t.title}}</td><td>{{t.client_name or '—'}}</td><td>{{t.deadline_days}}</td>
<td><form method=post action='/template/{{t.id}}/apply' style='display:inline'><button>Создать заказ</button></form>
<form method=post action='/template/{{t.id}}/delete' style='display:inline'><button>Удалить</button></form></td></tr>{% endfor %}
</table><p><a href='/'>Назад</a></p></body></html>"""

AUDIT_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>Журнал</title>
<style>body{font-family:system-ui;margin:20px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:6px;font-size:13px}</style></head><body>
<h2>Журнал изменений</h2>
<table><tr><th>Время</th><th>Пользователь</th><th>Действие</th><th>Объект</th><th>ID</th><th>Было</th><th>Стало</th></tr>
{% for r in rows %}<tr><td>{{r['at']}}</td><td>{{r['username']}}</td><td>{{r['action']}}</td><td>{{r['entity']}}</td><td>{{r['entity_id']}}</td><td>{{r['old_value']}}</td><td>{{r['new_value']}}</td></tr>{% endfor %}
</table><p><a href='/'>Назад</a></p></body></html>"""

BACKUPS_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>Снимки</title>
<style>body{font-family:system-ui;margin:20px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:6px}button{padding:4px 8px}</style></head><body>
<h2>Резервные снимки</h2>
<form method=post action='/backups/make'><button>Сделать снимок сейчас</button></form>
<table><tr><th>Файл</th><th>Размер</th><th>Дата</th><th></th></tr>
{% for it in items %}<tr><td>{{it.name}}</td><td>{{it.size}}</td><td>{{it.mtime}}</td>
<td><form method=post action='/backups/restore' style='display:inline'><input type=hidden name=name value='{{it.name}}'><button>Восстановить</button></form></td></tr>{% endfor %}
</table><p><a href='/settings'>Назад</a></p></body></html>"""

SIMPLE_CSS = """
body{font-family:system-ui,'Segoe UI',sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#0f172a;background:#f4f6f8;line-height:1.5}
a{color:#0f766e}h1{font-size:22px}h2{font-size:17px;margin-top:22px}.mute{color:#64748b;font-size:13px}
input,select,textarea,button{font:inherit}button{background:#0f766e;color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border:1px solid #ccd5cf;padding:8px;text-align:left}
"""

PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="csrf" content="{{ csrf_token() }}"><title>{{ (section ~ ' — ') if section }}Панель заказов</title>
<link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#232629">
<link rel="icon" href="/icon-192.png" sizes="192x192" type="image/png">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="default"><meta name="apple-mobile-web-app-title" content="Заказы">
<link rel="apple-touch-icon" href="/icon-192.png">
<style>
:root{--bg:#f4f6f8;--panel:#ffffff;--ink:#0f172a;--mute:#64748b;--line:#e2e8f0;--accent:#0f766e;--accent-2:#14b8a6;--accent-ink:#ffffff;--warn:#dc2626;--warn-bg:#fee2e2;--soon:#b45309;--soon-bg:#fef3c7;--radius:12px;--radius-sm:8px;--shadow:0 1px 2px rgba(15,23,42,.06),0 4px 12px rgba(15,23,42,.04);--shadow-lg:0 8px 24px rgba(15,23,42,.10);--ring:0 0 0 3px rgba(15,118,110,.25)}
@media(prefers-color-scheme:dark){:root{--bg:#0b1220;--panel:#111827;--ink:#e5e7eb;--mute:#94a3b8;--line:#1f2937;--accent:#2dd4bf;--accent-2:#5eead4;--accent-ink:#042f2e;--warn:#f87171;--warn-bg:#450a0a;--soon:#fbbf24;--soon-bg:#422006;--radius:12px;--radius-sm:8px;--shadow:0 1px 2px rgba(0,0,0,.4),0 4px 12px rgba(0,0,0,.3);--shadow-lg:0 8px 24px rgba(0,0,0,.5);--ring:0 0 0 3px rgba(45,212,191,.25)}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 "Inter","Segoe UI",system-ui,-apple-system,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:30;background:color-mix(in srgb,var(--panel) 88%,transparent);backdrop-filter:saturate(140%) blur(10px);border-bottom:1px solid var(--line);padding:12px 24px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header h1{font-size:18px;margin:0}header .me{margin-left:auto;font-size:14px}
main{max-width:1180px;margin:0 auto;padding:24px}
.narrow{max-width:380px;margin:60px auto}
.flash{background:var(--panel);border-left:4px solid var(--accent);padding:12px 16px;margin-bottom:16px;border-radius:var(--radius-sm);box-shadow:var(--shadow)}
.alert{padding:10px 14px;border-radius:5px;margin-bottom:8px;font-size:14px}
.alert.late{background:var(--warn-bg);color:var(--warn)}.alert.soon{background:var(--soon-bg);color:var(--soon)}
.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}
.tab{padding:6px 12px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink);font-size:14px}
.tab.on{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}.tab b{margin-left:6px;opacity:.7}
.alerts{margin-bottom:12px}.alerts>summary{cursor:pointer;background:var(--panel);border:1px solid var(--line);border-radius:5px;padding:9px 14px;font-size:14px}.alerts[open]>summary{margin-bottom:8px}.alerts .late-t{color:var(--warn);font-weight:600}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}.filters input:not([type=checkbox]):not([type=radio]),.filters select{width:auto;flex:1;min-width:140px}.filters button{margin:0;flex:none}.filters a{align-self:center;font-size:13px}.filters .chk{flex:0 0 auto;min-width:0}.filters .chk input[type=checkbox]{flex:none;min-width:0;width:46px}
.stform{display:flex;gap:4px;align-items:center;margin-top:6px}.stform select{width:auto;padding:3px 6px;font-size:12px}.stform button{margin:0;padding:3px 8px;font-size:12px}
.nf a{display:inline-block;color:var(--mute);white-space:nowrap}.nf a{margin-right:8px}.nf a:hover{color:var(--accent)}
.dlg{border:1px solid var(--line);border-radius:var(--radius);padding:20px;background:var(--panel);color:var(--ink);width:min(460px,92vw);max-height:90vh;overflow:auto;box-shadow:var(--shadow-lg)}
.dlg::backdrop{background:rgba(0,0,0,.45)}
.dlg form{margin:0}.dlg .dlg-h{display:flex;align-items:center;gap:10px;margin-bottom:4px}.dlg .dlg-h h2{margin:0}
.dlg-x{margin:0 0 0 auto;padding:3px 9px;background:transparent;color:var(--mute);border:1px solid var(--line);font-weight:400}
.client-info{display:none;margin:6px 0 10px;padding:8px;border:1px solid var(--line);border-radius:6px;font-size:13px}.client-info a{font-size:12px}
.tabs .newbtn{margin:0 0 0 auto;padding:6px 12px;font-size:14px}
.grid{display:grid;grid-template-columns:1fr 340px;gap:24px;align-items:start}.grid>div{min-width:0}
.grid.one{grid-template-columns:1fr}
@media(max-width:860px){.grid{grid-template-columns:1fr}}
.box{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:20px;margin-bottom:20px;box-shadow:var(--shadow)}
.box h2{font-size:17px;margin:0 0 14px;font-weight:600;letter-spacing:-.01em}
.paybox{padding:0}.paybox>summary{list-style:none;cursor:pointer;padding:20px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}.paybox>summary::-webkit-details-marker{display:none}.paybox>summary h2{margin:0}.paybox-summeta{margin-left:auto;font-size:13px}.paybox[open]>summary{border-bottom:1px solid var(--line)}.paybox-body{padding:16px 20px 20px}.paybox>summary::after{content:'▾';font-size:14px;color:var(--mute);transition:transform .15s}.paybox:not([open])>summary::after{transform:rotate(-90deg)}
table{width:100%;border-collapse:separate;border-spacing:0}
.client-group td{background:var(--panel,#f4f6f4);font-size:13px;padding:6px 10px;border-top:2px solid var(--line,#d9e0dc)}
th,td{text-align:left;padding:11px 10px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:12px;color:var(--mute);font-weight:600;text-transform:uppercase;letter-spacing:.04em;background:var(--panel);position:sticky;top:0}tr:last-child td{border-bottom:0}
tbody tr[data-href]{cursor:pointer}tbody tr[data-href]:hover{background:var(--bg)}
.wrap{overflow-x:auto}
label{display:block;font-size:13px;color:var(--mute);margin:10px 0 4px}
input,select,textarea{width:100%;padding:9px 12px;border:1px solid var(--line);border-radius:var(--radius-sm);background:var(--bg);color:var(--ink);font:inherit;transition:border-color .15s,box-shadow .15s}input:hover,select:hover,textarea:hover{border-color:color-mix(in srgb,var(--accent) 40%,var(--line))}
input:focus,select:focus,textarea:focus,button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
button{display:inline-block;margin-top:12px;padding:9px 16px;border:0;border-radius:var(--radius-sm);background:var(--accent);color:var(--accent-ink);font:inherit;font-weight:600;cursor:pointer;transition:transform .08s,filter .15s,box-shadow .15s;box-shadow:0 1px 2px rgba(0,0,0,.08)}button:hover{filter:brightness(1.08)}button:active{transform:translateY(1px)}
button.ghost{background:transparent;color:var(--warn);border:1px solid var(--line);margin:0;padding:3px 9px;font-weight:500;font-size:13px}
.st{display:inline-block;padding:2px 9px;border-radius:10px;font-size:12px;border:1px solid var(--line);white-space:nowrap}
.st-Новый{border-color:var(--line);color:var(--mute)}.st-В\\ работе{border-color:var(--accent);color:var(--accent)}
.st-На\\ проверке{border-color:var(--soon);color:var(--soon);background:var(--soon-bg)}.st-Выполнен{background:var(--line);color:var(--ink);border-color:var(--line)}
.due{font-size:12px;display:block}.due.late{color:var(--warn)}.due.soon{color:var(--soon)}
.mute{color:var(--mute);font-size:13px}.empty{color:var(--mute);padding:8px 0}
.path{font-family:Consolas,monospace;font-size:12px;color:var(--mute);word-break:break-all}
.row{display:flex;gap:10px}.row>*{flex:1}.inline{display:flex;gap:6px;margin:0}.inline input{width:140px}.inline button{margin:0;padding:3px 9px}
input[type=checkbox],input[type=radio]{width:auto}.chk{display:flex;gap:8px;align-items:center;color:var(--ink);font-size:14px}
.ph{width:84px;height:84px;object-fit:cover;border-radius:50%;border:1px solid var(--line);flex:none}.ph.sm{width:40px;height:40px}
.ph[hidden],.ini[hidden]{display:none!important}
.cl{display:flex;gap:14px;align-items:flex-start}.star{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.clbox .cl{display:flex;gap:14px;align-items:center}
.clbox .ph{width:64px;height:64px}
.clbox .cl-info{flex:1;min-width:0;display:flex;flex-direction:column;gap:5px}
.clbox .cl-name{font-size:15px;line-height:1.3;overflow-wrap:anywhere}
.clbox .cl-name b{font-weight:600}
.clbox .cl-name .st{margin-left:6px;font-size:11px;padding:1px 8px;vertical-align:middle;white-space:nowrap}
.clbox .cl-contacts{display:flex;flex-direction:column;gap:1px;font-size:13px;line-height:1.4;color:var(--mute)}
.clbox .cl-contacts span{overflow-wrap:anywhere}
.clbox .cl-contacts a{color:var(--accent)}
.clbox .cl-empty{font-style:italic;opacity:.8}
.clbox .cl-notes{margin:12px 0 0;padding-top:10px;border-top:1px solid var(--line);font-size:13px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere}
.who{display:flex;gap:10px;align-items:center}
.av-wrap{position:relative;display:inline-block;outline:none;flex:none;cursor:default}
.ini{display:inline-flex;align-items:center;justify-content:center;background:var(--accent);color:var(--accent-ink);font-weight:600}
.ini.none{background:var(--line);color:var(--mute)}
.pop{display:none;position:absolute;left:0;top:46px;z-index:20;width:260px;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px 12px;box-shadow:0 6px 20px rgba(0,0,0,.2);font-size:13px;line-height:1.55;white-space:normal;word-break:break-word}
.av-wrap:hover .pop,.av-wrap:focus .pop{display:block}
.burger{margin:0;padding:9px 8px;background:transparent;border:1px solid var(--line);display:flex;flex-direction:column;gap:4px;align-self:center;cursor:pointer}
.burger span{display:block;width:20px;height:2px;background:var(--ink);border-radius:2px}
.burger:hover{background:var(--bg)}
.scrim{position:fixed;inset:0;background:rgba(0,0,0,.35);opacity:0;pointer-events:none;transition:opacity .14s ease;z-index:40}.scrim.open{opacity:1;pointer-events:auto}
.drawer{position:fixed;top:56px;left:16px;width:220px;max-width:85vw;max-height:70vh;background:var(--panel);border:1px solid var(--line);border-radius:10px;opacity:0;visibility:hidden;pointer-events:none;transform:translateY(-6px) scale(.98);transform-origin:top left;transition:opacity .14s ease,transform .14s ease,visibility 0s linear .14s;z-index:50;padding:8px 0;display:flex;flex-direction:column;overflow-y:auto;box-shadow:0 12px 32px rgba(0,0,0,.35)}
.drawer.open{opacity:1;visibility:visible;pointer-events:auto;transform:translateY(0) scale(1);transition:opacity .14s ease,transform .14s ease,visibility 0s}
.drawer a{display:block;padding:11px 20px;color:var(--ink)}.drawer a:hover{background:var(--bg);text-decoration:none}
.drawer a.cur{border-left:3px solid var(--accent);padding-left:17px;color:var(--accent);font-weight:600}
.d-head{padding:4px 20px 14px}.d-sep{height:1px;background:var(--line);margin:8px 0}.d-foot{margin-top:auto;padding:14px 20px 4px;font-size:12px;word-break:break-all}
.drawer .d-link{display:block;width:100%;padding:11px 20px;text-align:left;background:none;border:0;color:var(--ink);font:inherit;cursor:pointer}.drawer .d-link:hover{background:var(--bg)}
@media(prefers-reduced-motion:reduce){.drawer,.scrim,.burger span{transition:none}}
.crumb{border-left:1px solid var(--line);padding-left:16px;font-size:17px}.crumb b{color:var(--accent)}
.pfmenu{position:relative;align-self:center}
.pfbtn{margin:0;padding:6px 12px;background:transparent;color:var(--ink);border:1px solid var(--line);font-weight:600;display:flex;gap:6px;align-items:center;cursor:pointer}
.pfbtn:hover{background:var(--bg)}
.pfpanel{position:absolute;right:0;top:calc(100% + 6px);min-width:230px;background:var(--panel);border:1px solid var(--line);border-radius:6px;box-shadow:0 6px 20px rgba(0,0,0,.2);z-index:30;padding:6px 0}
.pfpanel[hidden]{display:none}
.pfpanel a{display:flex;justify-content:space-between;gap:16px;padding:9px 16px;color:var(--ink)}.pfpanel a:hover{background:var(--bg);text-decoration:none}
.badge{display:inline-block;min-width:22px;padding:0 7px;border-radius:11px;background:var(--line);color:var(--ink);font-size:12px;font-weight:600;text-align:center;line-height:20px}
.badge.warn{background:var(--warn);color:var(--accent-ink)}.badge.ok{background:var(--accent);color:var(--accent-ink)}.badge.portfolio{background:var(--soon);color:var(--accent-ink);text-decoration:none;white-space:nowrap}
.hpill{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border-radius:999px;font-size:13px;font-weight:600;white-space:nowrap;text-decoration:none;color:var(--ink);background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise)}
.hpill:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.18)}
.hpill.late{color:#ff9a9a;border-color:rgba(255,90,90,.35);box-shadow:var(--raise),0 0 14px rgba(255,70,70,.18)}
.hpill.late:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 16px rgba(255,70,70,.28)}
.hpill.soon{color:var(--soon);border-color:rgba(255,196,0,.3);box-shadow:var(--raise),0 0 14px rgba(255,196,0,.15)}
.hpill.soon:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 16px rgba(255,196,0,.25)}
.pfc{font-size:13px;white-space:nowrap}.pfc.ok{color:var(--accent)}.pfc.no{color:var(--warn)}
.ovbox{overflow:visible}
@media(max-width:700px){main{padding:12px}.box{padding:12px}header{padding:10px 12px;gap:8px}.me{display:none}.crumb{padding-left:8px;font-size:14px}.ovbox{overflow-x:auto}.pfpanel{min-width:0;max-width:92vw}.taskpop{min-width:0;max-width:92vw}.dlg{width:94vw;padding:14px}.row{flex-direction:column}.inline{flex-wrap:wrap}.filters input,.filters select{min-width:0;flex:1 1 100%}.fhead{flex-direction:column;align-items:stretch}.ftools{margin-left:0;justify-content:flex-start}.thumbs img{height:90px}.smp{width:84px;height:100px}.taskbtn{padding:5px 10px;font-size:13px}.box table{min-width:0} .box{overflow-x:auto}.th-wrap{overflow-x:auto}.paybox>summary{padding:14px}.paybox-body{padding:12px 14px 14px}}
@media(max-width:480px){main{padding:8px}header h1{font-size:16px}.crumb{font-size:13px}table{font-size:12px}th,td{padding:6px 4px}.box{padding:10px}.narrow{margin:20px auto}.tabs .tab{padding:5px 9px;font-size:13px}.badge{font-size:11px}.pfbtn{padding:5px 9px;font-size:13px}}
@media(max-width:700px){.kpi{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.kpi>div{min-width:0}input,select,textarea{font-size:16px}button{min-height:40px}.tabs{flex-wrap:nowrap;overflow-x:auto}.taskpop{position:fixed!important;left:8px!important;right:8px!important;top:auto!important;bottom:8px;width:auto!important;max-width:none!important;max-height:72vh}.grid{gap:14px}}
.thumbs{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}.thumbs img{height:150px;border:1px solid var(--line);border-radius:4px}
.smp{width:120px;height:150px;object-fit:cover;border:1px solid var(--line);border-radius:4px;flex:none}
.sw{display:flex;gap:6px;margin:6px 0}.sw span{width:22px;height:22px;border-radius:50%;border:1px solid var(--line)}
.run{border-top:1px solid var(--line);padding:12px 0}
[hidden]{display:none!important}
.fhead{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin-bottom:10px}.fhead h2{margin:0}
.ftools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-left:auto}
.ftools input,.ftools select{width:auto;padding:5px 8px;font-size:13px}
.ftools .tl{margin:0;padding:5px 10px;background:transparent;color:var(--ink);border:1px solid var(--line);border-radius:5px;font-size:13px;font-weight:500;cursor:pointer;display:inline-block;text-decoration:none}
.fmode{display:inline-flex}.fmode button{margin:0;padding:4px 9px;background:transparent;color:var(--ink);border:1px solid var(--line);font-size:14px;font-weight:400;border-radius:0;cursor:pointer}
.fmode button:first-child{border-radius:5px 0 0 5px}.fmode button:last-child{border-radius:0 5px 5px 0;border-left:0}.fmode button.on{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.bulkbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:8px 10px;margin-bottom:10px;position:sticky;top:0;z-index:5}
.bulkbar select{width:auto;padding:5px 8px}.bulkbar button{margin:0;padding:5px 12px;font-size:13px}.bulkbar .plain{background:transparent;color:var(--ink);border:1px solid var(--line)}
.fgrid{display:flex;flex-direction:column;gap:2px;max-height:min(62vh,580px);overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable;padding-right:4px}
.fsec[data-mode=cards] .fgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px;max-height:min(70vh,680px);align-content:start}
.fitem{position:relative;display:flex;align-items:center;gap:12px;padding:6px 8px;border-radius:6px;border:1px solid transparent}
.fitem:hover,.fitem.picked{background:var(--bg)}.fitem.picked{border-color:var(--accent)}
.fsel{width:auto;flex:none}
.fthumb{width:56px;height:56px;flex:none;border:1px solid var(--line);border-radius:6px;overflow:hidden;display:flex;align-items:center;justify-content:center;background:var(--bg);color:inherit}
.fthumb img{width:100%;height:100%;object-fit:cover;display:block}
.fmeta{display:flex;flex-direction:column;min-width:0;flex:1}.fname{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink)}
.fact{display:flex;gap:4px;align-items:center;flex:none}
.ib{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;margin:0;padding:0;border:1px solid var(--line);border-radius:5px;background:transparent;color:var(--ink);cursor:pointer;font-size:15px;list-style:none;text-decoration:none}
.ib:hover{background:var(--panel);text-decoration:none}summary.ib::-webkit-details-marker{display:none}
.fmenu{position:relative}.fmenu-list{position:absolute;right:0;top:36px;z-index:20;min-width:240px;background:var(--panel);border:1px solid var(--line);border-radius:6px;box-shadow:0 6px 20px rgba(0,0,0,.2);padding:4px 0}
.fmenu-list form{margin:0}.fmenu-list button{display:block;width:100%;text-align:left;margin:0;padding:8px 14px;background:transparent;color:var(--ink);border:0;border-radius:0;font-weight:400;font-size:14px;cursor:pointer}
.fmenu-list button:hover{background:var(--bg)}.fmenu-list button.danger{color:var(--warn)}
.fsec[data-mode=cards] .fitem{flex-direction:column;align-items:stretch;gap:8px;padding:0 0 10px;border:1px solid var(--line);background:var(--panel)}
.fsec[data-mode=cards] .fitem.picked{border-color:var(--accent)}
.fsec[data-mode=cards] .fthumb{width:100%;height:150px;border:0;border-radius:6px 6px 0 0}
.fsec[data-mode=cards] .fsel{position:absolute;top:8px;left:8px;z-index:2;width:18px;height:18px}
.fsec[data-mode=cards] .fmeta,.fsec[data-mode=cards] .fact{padding:0 10px}.fsec[data-mode=cards] .fact{justify-content:flex-end}
.fico{width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:var(--line)}
.fico b{font-size:11px;padding:3px 6px;border-radius:4px;background:rgba(0,0,0,.55);color:#fff;letter-spacing:.04em}.fsec[data-mode=cards] .fico b{font-size:15px;padding:5px 10px}
.fi-pdf{background:#e7b1a8}.fi-doc{background:#a9c3ea}.fi-sheet{background:#a8d8b5}.fi-slide{background:#f0c796}.fi-archive{background:#c9c9c9}.fi-design{background:#cbb3ea}
.fi-vid{background:#efb3cd}.fi-aud{background:#a8dcd6}.fi-text{background:#c6d0d8}.fi-img{background:#d8d8d8}.fi-other{background:#dcdcdc}
.dropform{margin-top:12px}.drop{border:2px dashed var(--line);border-radius:8px;padding:12px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.drop input[type=file]{width:auto;flex:1;min-width:160px}.drop button{margin:0}
.drop .cam-btn{display:none;align-items:center;gap:6px;padding:8px 14px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);cursor:pointer;font:inherit;white-space:nowrap}
.drop .cam-btn input{display:none}
@media (hover:none) and (pointer:coarse){.drop .cam-btn{display:inline-flex}}
.fsec.dragging{outline:2px dashed var(--accent);outline-offset:2px}.fsec.dragging .drop{border-color:var(--accent);background:var(--bg)}
.prog{flex-basis:100%;display:flex;align-items:center;gap:10px}.prog i{display:block;height:6px;width:0;background:var(--accent);border-radius:3px}.prog span{font-size:12px}
.viewer{position:fixed;inset:0;z-index:100;background:rgba(10,14,12,.93);display:flex;flex-direction:column;color:#eee}
.v-bar{display:flex;gap:12px;align-items:center;padding:10px 16px;background:rgba(0,0,0,.45)}
.v-bar a,.v-bar button{margin:0;padding:6px 12px;background:transparent;color:#eee;border:1px solid #64748b;border-radius:5px;font-size:14px;font-weight:400;cursor:pointer;text-decoration:none}
#v-title{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}.v-sp{flex:1}.v-bar .mute{color:#aaa;white-space:nowrap}
#v-body{flex:1;display:flex;align-items:center;justify-content:center;overflow:auto;padding:10px 64px;min-height:0}
.v-img{max-width:100%;max-height:100%;object-fit:contain;cursor:zoom-in}.v-img.zoom{max-width:none;max-height:none;cursor:zoom-out}
.v-frame{width:100%;height:100%;border:0;background:#fff}.v-media{max-width:100%;max-height:100%}
.v-text{margin:0;max-width:900px;width:100%;max-height:100%;overflow:auto;background:#fff;color:#222;padding:20px;border-radius:6px;white-space:pre-wrap;font:13px/1.5 Consolas,monospace}
.v-msg{color:#ccc;text-align:center}
.v-nav{position:absolute;top:50%;transform:translateY(-50%);margin:0;width:48px;height:72px;font-size:34px;background:rgba(0,0,0,.35);color:#fff;border:0;cursor:pointer;z-index:2;padding:0}.v-prev{left:0}.v-next{right:0}
body.noscroll{overflow:hidden}
@media(max-width:700px){ #v-body{padding:6px 0}.v-nav{width:36px}.fitem .fmeta{max-width:44vw}}
.taskwrap{position:relative;display:inline-block}
.hist .hnote{display:none}
.clist{display:block;min-width:0;width:100%}
.clist tbody{display:block}
.clist tr:first-child{display:none}
.clist tr{display:grid;grid-template-columns:auto minmax(0,1fr) auto;column-gap:10px;align-items:center;padding:9px 0;border-bottom:1px solid var(--line)}
.clist tr:last-child{border-bottom:0}
.clist td{display:block;border:0;padding:0;vertical-align:middle;min-width:0}
.clist td:nth-child(1){grid-column:1;grid-row:1 / span 2}
.clist td:nth-child(2){grid-column:2;grid-row:1;font-size:14px;line-height:1.35;overflow-wrap:anywhere}
.clist td:nth-child(3){grid-column:2;grid-row:2;font-size:12px}
.clist td:nth-child(4){grid-column:3;grid-row:1 / span 2}
.clist td form{margin:0}
.clist td button{min-height:0;line-height:1.2;margin:0}
.clist td:nth-child(1) button{padding:3px 8px!important;font-size:16px!important}
.clist td:nth-child(4) button{padding:0!important;width:34px;height:34px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;font-size:14px!important}
.box form.clist-add{flex-direction:row;align-items:stretch;gap:8px}
.box form.clist-add input{flex:1 1 auto;min-width:0;width:auto}
.box form.clist-add button{flex:none;width:44px;min-height:44px;margin:0;padding:0;font-size:22px;line-height:1;border-radius:50%}
@media(max-width:760px){
  .clist tr{padding:8px 0;column-gap:8px}
  .clist td:nth-child(4) button{width:32px;height:32px}
  .box form.clist-add button{width:44px;min-height:40px}
}
.mquick{display:none}
@media(max-width:760px){
  .mquick{display:flex;flex-direction:column;gap:6px;position:sticky;bottom:calc(72px + env(safe-area-inset-bottom));z-index:55;background:#2b3035;padding:8px;border:1px solid var(--line);border-radius:14px;margin:10px 0 4px;box-shadow:0 4px 18px rgba(0,0,0,.35)}
  .mquick .mq-row{display:flex;gap:6px;align-items:stretch}
  .mquick .mq-row form{display:flex;flex:1 1 0;min-width:0;margin:0}
  .mquick .mq-row a{flex:1 1 0;min-width:0}
  .mquick button,.mquick a{width:100%;min-width:0;text-align:center;margin:0;padding:8px 4px;font-size:12.5px;line-height:1.15;border-radius:10px;text-decoration:none;background:linear-gradient(180deg,#373c42,#282c30);color:var(--ink);border:1px solid rgba(255,255,255,.07);font-weight:600;white-space:normal;overflow-wrap:anywhere}
  .hist .wrap{overflow:visible}
  .hist table{min-width:0;width:100%}
  .hist table tr:first-child{display:none}
  .hist table tr{display:block;padding:8px 0;border-bottom:1px solid var(--line)}
  .hist table tr:last-child{border-bottom:0}
  .hist table td{display:block;border:0;padding:2px 0;text-align:left;white-space:normal}
  .hist table td:nth-child(3){font-weight:600}
  .hist table td:nth-child(4)::before{content:"Изменение: ";color:var(--mute)}
  .hist table .hnote{display:inline}
  .hist table td:last-child{padding-top:6px}
  .hist table td button{padding:6px 14px!important;font-size:13px!important}
}
@media(max-width:760px){
  .osum-tools{position:absolute;width:0;height:0;margin:0;padding:0;overflow:visible;z-index:95}
  .osum-tools .taskbtn{display:none}
  .osum-tools .taskpop{position:fixed;left:8px;right:8px;top:auto;bottom:calc(84px + env(safe-area-inset-bottom));width:auto;min-width:0;max-width:none;max-height:68vh;z-index:90;box-shadow:0 8px 30px rgba(0,0,0,.5)}
}
@media(max-width:700px){
  dialog#newdlg{inset:auto 0 0 0;margin:0;width:100%;max-width:100%;max-height:92vh;max-height:92dvh;border-radius:18px 18px 0 0;border-left:0;border-right:0;border-bottom:0;padding:16px 14px calc(14px + env(safe-area-inset-bottom))}
  dialog#newdlg[open]{display:flex;flex-direction:column;overflow:hidden}
  dialog#newdlg form{display:flex;flex-direction:column;min-height:0;flex:1 1 auto;overflow-y:auto;margin:0;padding:0 2px 2px}
  dialog#newdlg form>button{position:sticky;bottom:0;z-index:2;width:100%;margin:14px 0 0;padding:12px 16px;font-size:15px;border-radius:12px;box-shadow:0 -6px 18px var(--panel),0 4px 14px rgba(0,0,0,.3)}
}
.taskbtn{margin:0;padding:6px 12px;background:transparent;color:var(--ink);border:1px solid var(--line);border-radius:6px;font-weight:600;cursor:pointer;display:flex;gap:6px;align-items:center}
.taskbtn:hover{background:var(--bg)}
.taskpop{display:none;position:absolute;right:0;top:calc(100% + 6px);min-width:360px;max-width:560px;max-height:85vh;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:8px;box-shadow:0 8px 28px rgba(0,0,0,.25);z-index:30;padding:12px 14px;font-size:13px;line-height:1.5}
.taskwrap:hover .taskpop,.taskwrap:focus-within .taskpop,.taskwrap.pinned .taskpop{display:block}
.taskwrap.closed .taskpop{display:none !important}
.taskpin{padding:0 6px;font-size:12px;background:transparent;border:1px solid var(--line);border-radius:4px;cursor:pointer;color:var(--mute)}.taskpin.on{color:var(--accent);border-color:var(--accent)}
.tclose{padding:0 6px;font-size:12px;background:transparent;border:1px solid var(--line);border-radius:4px;cursor:pointer;color:var(--mute)}
.taskbox.collapsed{display:none}
.moneycards{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}.moneycards>div{flex:1;min-width:90px;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:8px}.moneycards b{display:block;font-size:16px}
.bulkbar2{display:flex;gap:8px;flex-wrap:wrap;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:8px 10px;margin-bottom:10px}.bulkbar2 select{width:auto;padding:5px 8px}.bulkbar2 button{margin:0;padding:5px 12px;font-size:13px}
.tagchip{display:inline-block;font-size:11px;line-height:1.5;padding:1px 7px;border-radius:9px;background:var(--bg);border:1px solid var(--line);color:var(--mute);text-decoration:none;margin:2px 3px 0 0;white-space:nowrap}.tagchip:hover{color:var(--accent);border-color:var(--accent);text-decoration:none}
#cmdk-list a{display:block;padding:9px 12px;color:var(--ink);border-radius:6px}#cmdk-list a:hover{background:var(--bg);text-decoration:none}#cmdk-list small{color:var(--mute)}
.fsec.collapsed .sec-body,.collapsible.collapsed .sec-body{display:none}
.collapse-btn{background:transparent;border:0;cursor:pointer;font-size:16px;line-height:1;padding:0 6px;color:var(--mute);flex:0 0 auto;min-width:18px;text-align:center}
.collapse-btn:hover{color:var(--ink)}
/* ===== Тёмный неон: палитра и все элементы управления ===== */
:root{--bg:#232629;--panel:#2b2f33;--ink:#e9eef4;--mute:#8e9aa7;--line:#3a4046;--accent:#2fa8ff;--accent-2:#00d4ff;--accent-ink:#06131b;--warn:#ff7a7a;--warn-bg:#3b2125;--soon:#ffc24b;--soon-bg:#3a2f19;--radius:18px;--radius-sm:12px;--shadow:8px 8px 20px rgba(0,0,0,.45),-6px -6px 16px rgba(255,255,255,.03);--shadow-lg:16px 16px 38px rgba(0,0,0,.55),-8px -8px 22px rgba(255,255,255,.035);--ring:0 0 0 3px rgba(47,168,255,.3);--in:inset 5px 5px 12px rgba(0,0,0,.5),inset -3px -3px 8px rgba(255,255,255,.035);--glow:0 0 16px rgba(47,168,255,.45);--raise:4px 4px 10px rgba(0,0,0,.5),-3px -3px 8px rgba(255,255,255,.04);--blue:linear-gradient(165deg,#43bdff,#0b8dff)}
html{color-scheme:dark}
body{background:radial-gradient(1100px 560px at 12% -12%,#353b41 0%,#232629 58%,#1b1e21 100%) fixed #232629;color:var(--ink)}
::selection{background:rgba(47,168,255,.35)}
::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-thumb{background:#3d434a;border:2px solid transparent;background-clip:padding-box;border-radius:8px}::-webkit-scrollbar-thumb:hover{background:#4f5760;background-clip:padding-box}
header{background:linear-gradient(180deg,rgba(48,53,58,.94),rgba(32,35,38,.9));border-bottom:1px solid rgba(255,255,255,.06);box-shadow:0 10px 28px rgba(0,0,0,.45)}
header h1{letter-spacing:-.02em}header h1 a{text-shadow:0 0 22px rgba(47,168,255,.25)}
.crumb{border-left-color:rgba(255,255,255,.1)}
.box,.dlg,.pfpanel,.taskpop,.pop,.fmenu-list{background:linear-gradient(180deg,#2e3338,#282c30);border:1px solid rgba(255,255,255,.055);box-shadow:var(--shadow)}
.flash{background:#2e3338;border-left:3px solid var(--accent);box-shadow:var(--shadow)}
.narrow .box{box-shadow:var(--shadow-lg),0 0 60px rgba(47,168,255,.1)}
input,select,textarea{background:#22262a;border:1px solid #373c42;border-radius:10px;color:var(--ink);box-shadow:inset 2px 2px 6px rgba(0,0,0,.5),inset -1px -1px 3px rgba(255,255,255,.03);transition:border-color .15s,box-shadow .18s}
input:hover,select:hover,textarea:hover{border-color:#474e57}
input:focus,select:focus,textarea:focus{outline:0;border-color:var(--accent);box-shadow:0 0 0 3px rgba(47,168,255,.16),0 0 16px rgba(47,168,255,.28)}
::placeholder{color:#6e7a87}
button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
button{background:var(--blue);color:var(--accent-ink);border-radius:999px;padding:10px 20px;font-weight:600;box-shadow:0 8px 20px rgba(11,141,255,.3),inset 0 1px 0 rgba(255,255,255,.35);transition:transform .12s,box-shadow .2s,filter .2s}
button:hover{filter:brightness(1.06);box-shadow:0 10px 26px rgba(11,141,255,.42),0 0 18px rgba(0,212,255,.3),inset 0 1px 0 rgba(255,255,255,.35)}
button:active{transform:translateY(1px)}
button.ghost,.tab,.pfbtn,.taskbtn,.tl,.ib,.dlg-x,.taskpin,.tclose,.collapse-btn{background:linear-gradient(180deg,#373c42,#282c30);color:var(--ink);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise);border-radius:999px}
button.ghost{color:#ff9a9a;padding:5px 12px;font-size:13px;font-weight:500}
button.ghost:hover,.taskbtn:hover,.pfbtn:hover,.tl:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.18)}
.tab{padding:7px 14px;font-size:14px}.tab.on{background:var(--blue);color:var(--accent-ink);border-color:transparent;box-shadow:0 6px 16px rgba(11,141,255,.4),0 0 16px rgba(0,212,255,.25)}
.ib{width:38px;height:38px;border-radius:50%;font-size:16px}.ib:hover{color:var(--accent);background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.45)}
.burger{width:42px;height:42px;border-radius:50%;padding:0;align-items:center;justify-content:center;background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise)}
.burger:hover{background:linear-gradient(180deg,#3d434a,#2c3035)}
.burger span{background:#d3dbe4;transition:transform .16s ease,opacity .12s ease}
.burger[aria-expanded="true"] span:nth-child(1){transform:translateY(6px) rotate(45deg)}
.burger[aria-expanded="true"] span:nth-child(2){opacity:0}
.burger[aria-expanded="true"] span:nth-child(3){transform:translateY(-6px) rotate(-45deg)}
.badge{background:#3a4046;color:#cfd8e1;border-radius:999px;box-shadow:inset 1px 1px 3px rgba(0,0,0,.45)}
.badge.warn{background:linear-gradient(180deg,#ff8a8a,#e54848);color:#200606;box-shadow:0 0 12px rgba(255,122,122,.5)}
.badge.ok{background:var(--blue);color:var(--accent-ink);box-shadow:0 0 12px rgba(47,168,255,.45)}.badge.portfolio{background:var(--soon);color:var(--accent-ink);box-shadow:none;text-decoration:none}
.st{border-radius:999px;padding:3px 11px;font-weight:600;letter-spacing:.01em}
th{color:#93a1af;background:rgba(36,40,44,.92);letter-spacing:.06em}
th,td{border-bottom:1px solid rgba(255,255,255,.055)}
tbody tr[data-href]:hover{background:rgba(47,168,255,.07)}
.client-group td{background:rgba(255,255,255,.025)}
.alert{border-radius:12px;border:1px solid transparent}
.alert.late{background:var(--warn-bg);color:#ffb6b6;border-color:rgba(255,122,122,.28)}
.alert.soon{background:var(--soon-bg);color:#ffd995;border-color:rgba(255,194,75,.28)}
.prog i{height:8px;border-radius:999px;background:var(--blue);box-shadow:0 0 12px rgba(47,168,255,.7)}
.drop{border:2px dashed rgba(47,168,255,.28);border-radius:var(--radius);background:rgba(255,255,255,.015)}
.fsec.dragging .drop{border-color:var(--accent);box-shadow:inset 0 0 24px rgba(47,168,255,.18),0 0 18px rgba(47,168,255,.18)}
.moneycards>div,.bulkbar,.bulkbar2{background:#262a2e;border:1px solid rgba(255,255,255,.06);border-radius:12px}
.fitem:hover,.fitem.picked{background:rgba(47,168,255,.08)}.fitem.picked{border-color:rgba(47,168,255,.55)}
.fthumb{background:#262a2e;border-color:rgba(255,255,255,.07)}
.fico{background:#3a4046}.fico b{background:rgba(0,0,0,.6)}
.ini{background:var(--blue);color:var(--accent-ink);box-shadow:0 4px 14px rgba(11,141,255,.35)}
.ini.none{background:#3a4046;color:var(--mute);box-shadow:none}
.ph{border-color:rgba(255,255,255,.09);box-shadow:var(--raise)}
.drawer{background:linear-gradient(180deg,#2c3035,#212428);border:1px solid rgba(255,255,255,.08);border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.45)}
.drawer a{border-radius:12px;margin:2px 10px;padding:11px 14px}
.drawer a:hover{background:rgba(255,255,255,.05)}
.drawer .d-link{border-radius:12px;margin:2px 10px;padding:11px 14px;width:calc(100% - 20px)}.drawer .d-link:hover{background:rgba(255,255,255,.05)}
.drawer a.cur{border-left:0;padding-left:14px;background:rgba(47,168,255,.14);color:#8fd6ff;box-shadow:inset 0 0 0 1px rgba(47,168,255,.28),0 0 18px rgba(47,168,255,.14)}
.d-sep{background:rgba(255,255,255,.07)}
.drawer{max-height:78vh}
.d-head{padding:10px 14px 8px}
.d-search{width:100%;margin-top:8px;padding:7px 10px;font-size:13px;border-radius:8px}
.d-qhead{font-size:11px;letter-spacing:.05em;text-transform:uppercase;color:var(--mute);padding:6px 20px 2px}
.d-qrow{display:flex;align-items:center}
.d-qrow .d-qlink{flex:1;margin-right:0}
.d-qx{margin:0 10px 0 0;padding:4px 8px;background:transparent;border:1px solid var(--line);border-radius:8px;color:var(--mute);box-shadow:none;font-size:11px;min-height:0}
.d-group{margin:2px 0}
.d-group>summary{list-style:none;cursor:pointer;padding:7px 20px 4px;font-size:11px;letter-spacing:.05em;text-transform:uppercase;color:var(--mute);display:flex;align-items:center;gap:6px;user-select:none}
.d-group>summary::-webkit-details-marker{display:none}
.d-group>summary::before{content:'▸';font-size:10px;transition:transform .12s}.d-group[open]>summary::before{transform:rotate(90deg)}
.d-group>summary:hover{color:var(--ink)}
.d-row{display:flex;align-items:center}
.d-row>a{flex:1;display:flex;align-items:center;gap:9px;min-width:0}
.d-ic{width:18px;text-align:center;flex:none;font-size:14px}
.d-tx{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.d-row>a .badge{flex:none;margin-left:6px;font-size:11px;min-width:0}
.d-pin{flex:none;margin:0 10px 0 2px;width:26px;height:26px;padding:0;min-height:0;background:transparent;border:0;box-shadow:none;color:var(--mute);font-size:13px;line-height:26px}
.d-pin:hover,.d-pin.on{color:var(--soon);background:rgba(255,255,255,.05)}
.g-compact{display:none}
.drawer.compact .g-full{display:none}.drawer.compact .g-compact{display:inline}
.d-note{padding:10px 20px;color:var(--mute);font-size:13px}
.d-notif{display:flex;gap:6px;align-items:center;font-size:13px}.d-nstate{color:var(--accent);font-weight:600}
.d-compact{display:flex;align-items:center;gap:8px;padding:8px 20px;font-size:13px;color:var(--mute);cursor:pointer}
.d-compact input{accent-color:var(--accent)}
.pflink{align-self:center;text-decoration:none;display:inline-flex;align-items:center;gap:6px}
.hsearch{margin-left:6px}
.mnav a,.mnav button{position:relative}
.mnav-b{position:absolute;top:0;right:8px;background:var(--warn);color:#fff;font-size:9px;line-height:14px;min-width:14px;border-radius:7px;padding:0 3px;font-weight:600}
.setstat{font-size:12px;margin:6px 0 0;color:var(--mute)}.setstat.ok{color:var(--accent)}.setstat.warn{color:var(--soon)}
.ic-sprite{position:absolute;width:0;height:0;overflow:hidden;pointer-events:none}
.ic{width:22px;height:22px;display:block;flex:none;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.drawer{width:360px;max-width:calc(100vw - 24px);max-height:calc(100vh - 86px);top:66px;left:14px;padding:8px 0 10px;border-radius:18px;background:linear-gradient(180deg,#31363c,#23272b);box-shadow:0 20px 52px rgba(0,0,0,.6),0 0 0 1px rgba(255,255,255,.03)}
.drawer a{margin:1px 8px;padding:9px 12px;border-radius:12px}
.drawer a.cur{padding-left:12px}
.d-head{padding:8px 16px 10px}.d-head>b{font-size:15px}
.d-searchwrap{position:relative;margin-top:9px}
.d-searchwrap .ic{position:absolute;left:11px;top:50%;transform:translateY(-50%);width:17px;height:17px;color:var(--mute);pointer-events:none}
.d-searchwrap .d-search{margin-top:0;padding:9px 12px 9px 35px;font-size:13.5px;border-radius:11px}
.d-qhead{padding:9px 16px 3px;font-weight:600}
.d-row>a{padding:9px 10px;gap:11px;font-size:14.5px;font-weight:500}
.d-qrow .d-qlink{flex:1;margin-right:0;gap:11px}
.d-ic{width:28px;height:28px;display:inline-flex;align-items:center;justify-content:center;border-radius:9px;background:rgba(255,255,255,.05);font-size:0;line-height:0}
.d-ic .ic{width:21px;height:21px}
.drawer a.cur .d-ic{background:rgba(47,168,255,.22);color:#c7e9ff}
.d-qlink .d-ic{width:24px;height:24px;border-radius:8px}
.d-qlink .d-ic .ic{width:18px;height:18px}
.d-pin{width:28px;height:28px;margin:0 8px 0 0;padding:0;display:inline-flex;align-items:center;justify-content:center;border-radius:9px;line-height:0}
.d-pin .ic{width:17px;height:17px;stroke-width:1.7}
.d-group>summary::before{content:'▸';font-size:11px;width:10px;display:inline-block;text-align:center}
.d-pin.on .ic{fill:currentColor}
.d-row>a .badge{line-height:18px;padding:0 6px;font-size:10.5px;margin-left:4px}
.d-sep{margin:8px 14px;height:1px}
.drawer .d-link{display:flex;align-items:center;gap:10px;padding:9px 10px;width:calc(100% - 16px);margin:1px 8px;border-radius:12px;font-size:13.5px}
.drawer .d-link .ic{width:19px;height:19px;color:var(--mute)}
.drawer .d-link:hover{background:rgba(255,255,255,.05)}
.d-compact{padding:9px 16px;margin:2px 0}
.d-foot{padding:12px 16px 4px;font-size:11.5px;line-height:1.5}
.ib{width:40px;height:40px}.ib .ic{width:21px;height:21px}
.pfbtn .ic{width:18px;height:18px}.pfbtn{gap:7px}
.burger span{width:19px}
.chk .ic{width:18px;height:18px;display:inline-block;vertical-align:-4px}
.mnav .ic{width:24px;height:24px;stroke-width:1.9}
.mnav-b{position:absolute;top:2px;left:calc(50% + 8px);right:auto}
.order-sum{padding:16px 20px;margin-bottom:12px}
[hidden]{display:none!important}
.osum-head{display:flex;gap:12px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap}
.order-sum h1{font-size:20px;line-height:1.3;margin:0 0 4px;letter-spacing:-.01em}
.osum-sub{font-size:13px;color:var(--mute);display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.osum-actions{display:flex;gap:8px;flex-wrap:wrap}.osum-actions .pfbtn{margin:0}
.osum-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px 18px;margin-top:14px}
.osum-item{min-width:0;display:flex;flex-direction:column;gap:5px}
.osum-item>span{font-size:11.5px;color:var(--mute);text-transform:uppercase;letter-spacing:.05em}
.osum-item b{font-size:15px;font-weight:600}.osum-item small{font-size:12px;color:var(--mute);font-weight:400}
.osum-q select{width:100%;padding:7px 10px;font-size:13.5px;border-radius:10px}
.osum-date{display:flex;gap:6px;align-items:center}
.osum-date input[type=date]{width:100%;padding:6px 9px;font-size:13px;border-radius:10px}
@media(max-width:860px){.order-sum{padding:14px}.order-sum h1{font-size:18px}.osum-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 12px}}
@media(max-width:480px){.osum-grid{grid-template-columns:1fr}}
.fsec.is-empty{padding:12px 14px;margin-bottom:10px}
.fsec.is-empty .fhead{margin-bottom:6px;gap:8px}
.fsec.is-empty .fhead h2{font-size:15px;margin:0}
.fsec.is-empty .fhead .mute{font-size:12px}
.fsec.is-empty .sec-body{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.fsec.is-empty.collapsed .sec-body{display:none}
.fsec.is-empty .empty{flex:1 1 150px;margin:0;padding:0;font-size:12px;line-height:1.4}
.fsec.is-empty .dropform{flex:2 1 330px;margin:0}
.fsec.is-empty .drop{padding:7px 9px;gap:8px;border-width:1px;border-radius:11px}
.fsec.is-empty .drop>span:first-child{font-size:12px;flex:1 1 auto}
.fsec.is-empty .drop input[type=file]{flex:1 1 150px;max-width:220px;padding:5px 8px;font-size:12px;min-width:0}
.fsec.is-empty .drop button{flex:none}
.dlg-wide{width:min(560px,94vw)}
.dlg-wide .dlg-row{display:grid;grid-template-columns:1fr 1fr;gap:0 12px}
@media(max-width:520px){.dlg-wide .dlg-row{grid-template-columns:1fr}}
.pfpanel,.taskpop,.pop,.fmenu-list{border-radius:16px;border:1px solid rgba(255,255,255,.07);background:linear-gradient(180deg,#30353a,#262a2e);box-shadow:var(--shadow-lg)}
.pfpanel a:hover,.fmenu-list button:hover,#cmdk-list a:hover{background:rgba(47,168,255,.12)}
.fmenu-list button{background:transparent;border:0;box-shadow:none;border-radius:8px;color:var(--ink)}
.fmenu-list button.danger{color:#ff9a9a}
.fmode button{border-radius:0;box-shadow:none;background:transparent}.fmode button.on{background:var(--blue);color:var(--accent-ink)}
.chk input[type=checkbox]{appearance:none;-webkit-appearance:none;position:relative;width:46px;min-width:0;height:25px;flex:none;border-radius:999px;background:#22262a;border:1px solid #373c42;box-shadow:inset 3px 3px 7px rgba(0,0,0,.55),inset -2px -2px 5px rgba(255,255,255,.04);cursor:pointer;transition:background .2s,box-shadow .2s}
.chk input[type=checkbox]::after{content:"";position:absolute;top:2px;left:2px;width:19px;height:19px;border-radius:50%;background:linear-gradient(180deg,#4d545c,#2f343a);box-shadow:1px 1px 4px rgba(0,0,0,.6);transition:transform .2s,background .2s}
.chk input[type=checkbox]:checked{background:rgba(47,168,255,.16);border-color:rgba(47,168,255,.55);box-shadow:inset 0 0 14px rgba(47,168,255,.35),0 0 14px rgba(47,168,255,.3)}
.chk input[type=checkbox]:checked::after{transform:translateX(21px);background:linear-gradient(180deg,#7ad4ff,#0b8dff);box-shadow:0 0 12px rgba(47,168,255,.85)}
input[type=checkbox],input[type=radio]{accent-color:var(--accent)}
.path{color:#93a1af}
.v-bar{background:rgba(20,23,26,.7);border-bottom:1px solid rgba(255,255,255,.07)}
.viewer{background:radial-gradient(900px 500px at 50% 0%,#22262a,#121518)}
/* календарь сроков */
.calhead{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:0 0 18px}
.calhead h2{margin:0 auto 0 0;font-size:20px;letter-spacing:-.02em}
.calnav{background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise);border-radius:999px;padding:8px 16px;font-size:14px;color:var(--ink)}
.calnav:hover{text-decoration:none;color:var(--accent);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.35)}
.calmon{min-width:104px;text-align:center;font-size:17px;font-weight:600;color:#cfd8e1;letter-spacing:.02em}
.calwrap{background:linear-gradient(180deg,#2e3338,#282c30);border:1px solid rgba(255,255,255,.055);border-radius:var(--radius);box-shadow:var(--shadow);padding:14px;margin-bottom:16px}
.calwrap h2{margin:0 0 12px;font-size:16px}
table.cal{table-layout:fixed;border-collapse:separate;border-spacing:6px;width:100%;margin:0}
table.cal th{border:0;background:transparent;color:var(--mute);font-size:11px;letter-spacing:.12em;text-transform:uppercase;padding:0 6px 2px;text-align:left}
table.cal td{border:1px solid rgba(255,255,255,.055);border-radius:14px;background:#22262a;box-shadow:var(--in);padding:8px;vertical-align:top;height:96px;font-size:12px}
table.cal td.empty{background:transparent;border-color:transparent;box-shadow:none}
table.cal td b{display:block;margin-bottom:6px;font-size:12px;font-weight:600;color:#93a1af}
table.cal td.today{border-color:rgba(47,168,255,.5);box-shadow:var(--in),0 0 18px rgba(47,168,255,.16)}
table.cal td.today b{color:var(--accent)}
.ev{display:block;margin:0 0 4px;padding:4px 7px;border-radius:9px;background:rgba(47,168,255,.12);border:1px solid rgba(47,168,255,.3);color:#b6e2ff;font-size:11px;line-height:1.35;text-decoration:none;overflow:hidden;transition:background .15s,box-shadow .15s}
.ev:hover{text-decoration:none;background:rgba(47,168,255,.2);box-shadow:0 0 12px rgba(47,168,255,.35)}
.ev .evn{display:block;font-style:normal;font-size:10px;letter-spacing:.04em;color:#7fb8d8}
.ev span{display:block;margin-top:2px;font-size:10px;color:var(--mute)}
.ev.late{background:rgba(255,122,122,.12);border-color:rgba(255,122,122,.35);color:#ffb6b6}
.ev.late:hover{background:rgba(255,122,122,.2);box-shadow:0 0 12px rgba(255,122,122,.3)}
.ev.late .evn{color:#e08e8e}
.cal-load .loadrow{display:flex;flex-wrap:wrap;gap:8px}
.loadchip{display:inline-flex;align-items:center;gap:10px;background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);border-radius:999px;padding:7px 14px;font-size:13px;box-shadow:var(--raise)}
.loadchip .badge{min-width:22px;text-align:center;font-style:normal}
@media(max-width:640px){table.cal th{font-size:9px;padding:0 3px}.calwrap{padding:8px;border-radius:14px}table.cal{border-spacing:3px}table.cal td{height:70px;padding:5px;border-radius:10px}.ev{font-size:10px;padding:3px 5px}.calmon{font-size:15px;min-width:84px}}
/* KPI, дашборд, календарь: дополнения */
.kpi{display:flex;gap:12px;flex-wrap:wrap;margin:0 0 16px}
.kpi>div{flex:1;min-width:150px;background:linear-gradient(180deg,#2e3338,#282c30);border:1px solid rgba(255,255,255,.055);border-radius:14px;box-shadow:var(--raise);padding:12px 14px}
.kpi>div span{display:block;color:var(--mute);font-size:12px}
.kpi>div b{font-size:20px}
.bars{display:flex;flex-direction:column;gap:4px}
.barrow{display:flex;align-items:center;gap:10px;font-size:12px}
.barrow>span{width:56px;flex:none;color:var(--mute);font-variant-numeric:tabular-nums}
.barrow>i{display:block;height:9px;min-width:2px;border-radius:999px;background:var(--blue);box-shadow:0 0 10px rgba(47,168,255,.55)}
.barrow>b{width:28px;text-align:right;color:#cfd8e1}
.calfilters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 12px}
.calfilters select{width:auto}.calfilters button{margin:0}.calfilters a{font-size:13px}
.caltoday{padding:8px 14px}
.calstats{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 12px;font-size:13px;color:var(--mute)}
.cal-d{display:flex;align-items:center;justify-content:space-between;gap:4px;margin-bottom:6px}
table.cal td b{margin:0}
table.cal td{max-height:96px;overflow:auto}
.cal-add{width:20px;height:20px;flex:none;display:inline-flex;align-items:center;justify-content:center;border-radius:50%;background:rgba(47,168,255,.12);border:1px solid rgba(47,168,255,.3);color:#8fd6ff;font-size:14px;line-height:1;text-decoration:none}
.cal-add:hover{text-decoration:none;background:rgba(47,168,255,.25);box-shadow:0 0 10px rgba(47,168,255,.4)}
.tk{display:block;margin:0 0 4px;padding:4px 7px;border-radius:9px;background:rgba(255,194,75,.1);border:1px solid rgba(255,194,75,.3);color:#ffd995;font-size:11px;line-height:1.35;text-decoration:none;overflow:hidden}
.tk:hover{text-decoration:none;background:rgba(255,194,75,.18)}
.tk .evn{display:block;font-style:normal;font-size:10px;color:#d7b075}
.tk.late{background:rgba(255,122,122,.1);border-color:rgba(255,122,122,.32);color:#ffb6b6}
@media(max-width:640px){.cal-d{margin-bottom:3px}.cal-add{width:17px;height:17px;font-size:12px}}
</style></head><body>
{% macro ic(name, cls='') %}<svg class="ic{% if cls %} {{ cls }}{% endif %}" aria-hidden="true"><use href="#i-{{ name }}"></use></svg>{% endmacro %}
{% if user %}<svg class="ic-sprite" width="0" height="0" aria-hidden="true" focusable="false" xmlns="http://www.w3.org/2000/svg">
<symbol id="i-index" viewBox="0 0 24 24"><rect x="6" y="4.5" width="12" height="16.5" rx="2.5"/><path d="M9 4.5V3.8A1.3 1.3 0 0 1 10.3 2.5h3.4A1.3 1.3 0 0 1 15 3.8v.7M9 9.5h6M9 13.5h6M9 17.5h4"/></symbol>
<symbol id="i-today" viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M8 3v4M16 3v4M3.5 10h17M12 13v3.5M12 19h.01"/></symbol>
<symbol id="i-board" viewBox="0 0 24 24"><rect x="3.5" y="4" width="17" height="16" rx="2.5"/><path d="M3.5 9h17M9 9v11M15 9v11"/></symbol>
<symbol id="i-calendar" viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M8 3v4M16 3v4M3.5 10h17"/><path d="M8 13.5h.01M12 13.5h.01M16 13.5h.01M8 17h.01M12 17h.01"/></symbol>
<symbol id="i-tasks" viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="4"/><path d="M8.2 12.3l2.6 2.6 5-5.4"/></symbol>
<symbol id="i-clients" viewBox="0 0 24 24"><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19.5c.6-3.2 2.7-5 5.5-5s4.9 1.8 5.5 5"/><path d="M16 6.2a3 3 0 0 1 0 5.8M17.5 15.2c1.5.7 2.6 2.1 3 4.3"/></symbol>
<symbol id="i-star" viewBox="0 0 24 24"><path d="M12 3.6l2.5 5.1 5.6.8-4 4 1 5.6-5.1-2.7-5.1 2.7 1-5.6-4-4 5.6-.8z"/></symbol>
<symbol id="i-reports" viewBox="0 0 24 24"><path d="M4 4v16h16"/><path d="M8.5 17v-5M12.5 17V8M16.5 17v-3.5"/></symbol>
<symbol id="i-documents" viewBox="0 0 24 24"><path d="M7 3.5h7L17.5 7v12a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 19V5A1.5 1.5 0 0 1 7 3.5z"/><path d="M14 3.5V7h3.5M8.5 11h6M8.5 14.5h6M8.5 18h3.5"/></symbol>
<symbol id="i-services" viewBox="0 0 24 24"><path d="M3.8 12.2V5.5a1.7 1.7 0 0 1 1.7-1.7h6.7l8 8a2 2 0 0 1 0 2.8l-5.4 5.4a2 2 0 0 1-2.8 0z"/><circle cx="8.2" cy="8.2" r="1.3"/></symbol>
<symbol id="i-templates" viewBox="0 0 24 24"><rect x="3.5" y="4" width="17" height="16" rx="2.5"/><path d="M3.5 9h17M9 9v11M12 12.5h5M12 16h3.5"/></symbol>
<symbol id="i-workload" viewBox="0 0 24 24"><path d="M4.2 16a8 8 0 1 1 15.6 0"/><path d="M12 16l3.8-4.8"/><circle cx="12" cy="16" r="1.2"/></symbol>
<symbol id="i-import" viewBox="0 0 24 24"><path d="M4 12a8 8 0 0 1 14-5.3L20 9"/><path d="M20 4v5h-5"/><path d="M20 12a8 8 0 0 1-14 5.3L4 15"/><path d="M4 20v-5h5"/></symbol>
<symbol id="i-portfolio" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="M4 17l4.8-4.6 3.2 3 2.5-2.2 5.5 4.8"/></symbol>
<symbol id="i-archive" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="4" rx="1.2"/><path d="M5 8.5v9a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-9"/><path d="M9.5 12.5h5"/></symbol>
<symbol id="i-agent" viewBox="0 0 24 24"><path d="M10 3l1.5 4.2 4.2 1.5-4.2 1.5L10 14.4 8.5 10.2 4.3 8.7l4.2-1.5z"/><path d="M17.5 13.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/><path d="M17 4v3M15.5 5.5h3"/></symbol>
<symbol id="i-users" viewBox="0 0 24 24"><circle cx="12" cy="8" r="3.4"/><path d="M5.2 20c.8-3.6 3.4-5.5 6.8-5.5s6 1.9 6.8 5.5"/></symbol>
<symbol id="i-backups" viewBox="0 0 24 24"><path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.5"/><path d="M4 4v4.5h4.5"/><path d="M12 8v4.3l2.8 1.7"/></symbol>
<symbol id="i-trash" viewBox="0 0 24 24"><path d="M4 7h16M9.5 7V4.5h5V7M6.5 7l.8 12a1.8 1.8 0 0 0 1.8 1.7h5.8a1.8 1.8 0 0 0 1.8-1.7l.8-12"/><path d="M10 11v6M14 11v6"/></symbol>
<symbol id="i-audit" viewBox="0 0 24 24"><path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5z"/><path d="M5 19.5A1.5 1.5 0 0 0 6.5 21H19v-3"/><path d="M9 7.5h6M9 11h4"/></symbol>
<symbol id="i-security" viewBox="0 0 24 24"><path d="M12 3l7 2.6v5.6c0 4.4-2.9 7.7-7 9.8-4.1-2.1-7-5.4-7-9.8V5.6z"/><path d="M9 12l2.2 2.2 4-4.2"/></symbol>
<symbol id="i-diagnostics" viewBox="0 0 24 24"><circle cx="10.8" cy="10.8" r="6.3"/><path d="M15.5 15.5L20.5 20.5"/><path d="M7.8 10.8h1.7l1.1-2.5 1.9 4.8 1.2-2.3h1.8"/></symbol>
<symbol id="i-settings" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2"/><path d="M12 2.8v3M12 18.2v3M2.8 12h3M18.2 12h3M5.5 5.5l2.1 2.1M16.4 16.4l2.1 2.1M18.5 5.5l-2.1 2.1M7.6 16.4l-2.1 2.1"/></symbol>
<symbol id="i-phone" viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.2"/><path d="M10.5 5h3"/><circle cx="12" cy="18.3" r=".9"/></symbol>
<symbol id="i-update" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M12 16V8M8.8 11.2L12 8l3.2 3.2"/></symbol>
<symbol id="i-owner" viewBox="0 0 24 24"><circle cx="8" cy="15" r="3.6"/><path d="M10.6 12.4L19 4M16 7l3 3"/></symbol>
<symbol id="i-bell" viewBox="0 0 24 24"><path d="M6.5 10a5.5 5.5 0 0 1 11 0c0 4 1.5 5.5 2.2 6.3H4.3c.7-.8 2.2-2.3 2.2-6.3z"/><path d="M9.8 19.2a2.4 2.4 0 0 0 4.4 0"/></symbol>
<symbol id="i-search" viewBox="0 0 24 24"><circle cx="10.8" cy="10.8" r="6.5"/><path d="M15.6 15.6L20.5 20.5"/></symbol>
<symbol id="i-plus" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></symbol>
<symbol id="i-menu" viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16"/></symbol>
<symbol id="i-logout" viewBox="0 0 24 24"><path d="M10 4H6.5A1.5 1.5 0 0 0 5 5.5v13A1.5 1.5 0 0 0 6.5 20H10"/><path d="M14 8l4 4-4 4M18 12H9"/></symbol>
</svg>{% endif %}
{% if user %}<header>
<button type="button" class="burger" id="burger" aria-label="Меню" aria-expanded="false" aria-controls="drawer" title="Меню (M)"><span></span><span></span><span></span></button>
<script>window.UI_PREFS={{ ui_prefs|tojson }};function uiSave(k,v){try{localStorage.setItem('collapse:'+k,v)}catch(e){}try{var mt=document.querySelector('meta[name="csrf"]');fetch('/ui/prefs',{method:'POST',headers:{"Content-Type":"application/json","X-CSRF-Token":mt?mt.content:''},body:JSON.stringify({items:{[k]:v}})});}catch(e){}}</script>
<div class="app-brand pywebview-drag-region" ondblclick="winCtl('maximize')">
  <span class="app-mark" aria-hidden="true"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 13l4 4L19 7"/></svg></span>
  <h1><a href="{{ url_for('index') }}" style="color:inherit">OrdersPanel</a></h1>
  <span class="mute app-ver">v{{ APP_VERSION }}</span>
</div>
{% if section %}<span class="crumb pywebview-drag-region" ondblclick="winCtl('maximize')" aria-label="Открытый раздел">{% if section_parent %}<a href="{{ section_parent[1] }}">{{ section_parent[0] }}</a> <span class="mute">›</span> {% endif %}<b aria-current="page">{{ section }}</b></span>{% endif %}
<span class="tb-spacer pywebview-drag-region" aria-hidden="true" ondblclick="winCtl('maximize')"></span>
<span class="me">{{ user.full_name }} · {{ ROLES[user.role] }}</span>
<a href="#" class="ib hsearch" id="searchbtn" title="Поиск и переход (Ctrl+K)" aria-label="Поиск и переход" onclick="if(window.openCmdk){openCmdk()}else{location.href='{{ url_for('search_page') }}'}return false">{{ ic('search') }}</a>
{% if user.role in ('manager', 'owner') %}
<div class="pfmenu" id="crtmenu"><button type="button" class="pfbtn" id="crtbtn" aria-expanded="false" aria-controls="crtpanel">{{ ic('plus') }} Создать <span aria-hidden="true">▾</span></button>
  <div class="pfpanel" id="crtpanel" hidden>
    <a href="{{ url_for('index', new=1) }}"><span>📋 Новый заказ</span></a>
    <a href="{{ url_for('clients') }}#newclient"><span>👤 Новый клиент</span></a>
    <a href="{{ url_for('tasks_page', new=1) }}"><span>✅ Новая задача</span></a>
    <a href="{{ url_for('services_page') }}"><span>🏷 Новая услуга</span></a>
    <a href="{{ url_for('templates_page') }}"><span>📑 Новый шаблон</span></a>
  </div></div>
{% elif user.role != 'viewer' %}<a class="pfbtn pflink" href="{{ url_for('tasks_page', new=1) }}" title="Новая задача">{{ ic('plus') }} Задача</a>{% endif %}
<a href="{{ url_for('portfolio_page') }}" class="pfbtn pflink" title="Портфолио: не загружено {{ pf.missing }}, загружено {{ pf.done }}">{{ ic('portfolio') }} Портфолио{% if pf.missing %} <span class="badge warn">{{ pf.missing }}</span>{% endif %}</a>
<a href="{{ url_for('notifications_page') }}" class="ib" title="Уведомления" aria-label="Уведомления{% if notif_count %}: непрочитанных {{ notif_count }}{% endif %}" style="position:relative">{{ ic('bell') }}{% if notif_count %}<span class="badge warn" style="position:absolute;top:-6px;right:-6px;min-width:16px;padding:0 4px;font-size:10px;line-height:16px">{{ notif_count }}</span>{% endif %}</a>
<div class="win-controls" id="winControls" aria-label="Управление окном">
  <button type="button" class="wbtn" onclick="winCtl('minimize')" title="Свернуть" aria-label="Свернуть"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M1.5 6h9"/></svg></button>
  <button type="button" class="wbtn" onclick="winCtl('maximize')" title="Развернуть" aria-label="Развернуть"><svg viewBox="0 0 12 12" aria-hidden="true"><rect x="1.7" y="1.7" width="8.6" height="8.6" rx="1"/></svg></button>
  <button type="button" class="wbtn close" onclick="winCtl('close')" title="Закрыть" aria-label="Закрыть"><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 2l8 8M10 2l-8 8"/></svg></button>
</div>
</header>
<div class="scrim" id="scrim"></div>
<nav class="drawer" id="drawer" aria-label="Главное меню" aria-hidden="true">
{% macro navlink(key, href, label, icon, badge='') %}
  <div class="d-row" data-key="{{ key }}"><a href="{{ href }}" data-key="{{ key }}" data-label="{{ label }}" data-icon="{{ icon }}" class="{{ 'cur' if nav_key == key }}"{% if nav_key == key %} aria-current="page"{% endif %}><span class="d-ic" aria-hidden="true">{{ ic(icon) }}</span><span class="d-tx">{{ label }}</span>{{ badge|safe }}</a><button type="button" class="d-pin" data-pin="{{ key }}" title="Закрепить раздел" aria-label="Закрепить раздел {{ label }}">{{ ic('star') }}</button></div>
{% endmacro %}
  <div class="d-head"><b>{{ user.full_name }}</b> <span class="mute">· {{ ROLES[user.role] }}</span>
    <div class="d-searchwrap">{{ ic('search') }}<input type="search" id="dsearch" class="d-search" placeholder="Поиск по меню…" aria-label="Поиск по меню" autocomplete="off"></div>
  </div>
  <div id="dquick" class="d-quick" hidden></div>
  <div id="dgroups">
  <details class="d-group" data-group="work" open><summary>Работа</summary>
    {{ navlink('index', url_for('index'), 'Заказы', 'index') }}
    {{ navlink('today_page', url_for('today_page'), 'Сегодня и просрочки', 'today', '<span class="badge warn">' ~ nav_overdue ~ '</span>' if nav_overdue else '') }}
    {{ navlink('board_page', url_for('board_page'), 'Доска заказов', 'board') }}
    {{ navlink('calendar_page', url_for('calendar_page'), 'Календарь сроков', 'calendar') }}
    {{ navlink('tasks_page', url_for('tasks_page'), 'Задачи', 'tasks', '<span class="badge warn">' ~ tasks_open ~ '</span>' if tasks_open else '') }}
  </details>
  {% if user.role in ('manager', 'owner') %}
  <details class="d-group" data-group="clients" open><summary>Клиенты</summary>
    {{ navlink('clients', url_for('clients'), 'Клиенты', 'clients') }}
    {{ navlink('clients_regular', url_for('clients', regular=1), 'Постоянные клиенты', 'star') }}
  </details>
  <details class="d-group" data-group="money" open><summary>Деньги и отчёты</summary>
    {% if has_perm('money') %}
    {{ navlink('reports_page', url_for('reports_page'), 'Отчёты', 'reports') }}
    {{ navlink('documents_page', url_for('documents_page'), 'Документы и долги', 'documents', '<span class="badge warn" title="Должников: ' ~ nav_debtors ~ '">' ~ nav_debt_text ~ '</span>' if nav_debt_text else '') }}
    {% endif %}
    {{ navlink('services_page', url_for('services_page'), 'Услуги и цены', 'services') }}
  </details>
  {% endif %}
  <details class="d-group" data-group="content" open><summary>Работа и контент</summary>
    {% if user.role in ('manager', 'owner') %}
    {{ navlink('templates_page', url_for('templates_page'), 'Шаблоны', 'templates') }}
    {{ navlink('workload_page', url_for('workload_page'), 'Загрузка сотрудников', 'workload') }}
    {% if has_perm('export') %}{{ navlink('import_page', url_for('import_page'), 'Импорт и выгрузка', 'import') }}{% endif %}
    {% endif %}
    {{ navlink('portfolio_page', url_for('portfolio_page'), 'Портфолио', 'portfolio', '<span class="badge warn">' ~ pf.missing ~ '</span>' if pf.missing else '') }}
    {{ navlink('archive_page', url_for('archive_page'), 'Архив', 'archive', '<span class="badge">' ~ pf.archived ~ '</span>' if pf.archived else '') }}
    {{ navlink('agent_page', url_for('agent_page'), 'ИИ-агент', 'agent') }}
  </details>
  {% if user.role in ('manager', 'owner') %}
  <details class="d-group d-admin" data-group="admin" open><summary><span class="g-full">Администрирование</span><span class="g-compact">Ещё</span></summary>
    {% if has_perm('settings') %}
    {{ navlink('users', url_for('users'), 'Сотрудники', 'users') }}
    {{ navlink('backups_page', url_for('backups_page'), 'Снимки', 'backups', '<span class="badge warn" title="Снимок давно не делался">!</span>' if nav_backup_warn else '') }}
    {% endif %}
    {{ navlink('links_page', url_for('links_page'), 'Публичные ссылки', 'documents') }}
    {{ navlink('trash_page', url_for('trash_page'), 'Корзина', 'trash') }}
    {{ navlink('audit_page', url_for('audit_page'), 'Журнал', 'audit') }}
    {% if has_perm('settings') %}
    {{ navlink('security_page', url_for('security_page'), 'Вход и 2FA', 'security') }}
    {{ navlink('diagnostics_page', url_for('diagnostics_page'), 'Диагностика файлов', 'diagnostics') }}
    {{ navlink('settings_page', url_for('settings_page'), 'Настройки', 'settings') }}
    {{ navlink('settings_phone_page', url_for('settings_phone_page'), 'Приложение на телефон', 'phone') }}
    {{ navlink('update_page', url_for('update_page'), 'Обновление', 'update') }}
    {% endif %}
    {% if user.role == 'owner' %}{{ navlink('owner_page', url_for('owner_page'), 'Владелец: ключи', 'owner') }}{% endif %}
  </details>
  {% endif %}
  </div>
  <div id="dnores" class="d-note" hidden>Ничего не найдено</div>
  <div class="d-sep"></div>
  <button type="button" class="d-link d-notif" id="notifbtn" title="Настроить уведомления в браузере">{{ ic('bell') }}<span>Уведомления:</span> <span id="notifstate" class="d-nstate">проверка…</span></button>
  <button type="button" class="d-link" id="themedrawer" onclick="toggleTheme()">🌙 <span>Сменить тему</span></button>
  <label class="d-compact"><input type="checkbox" id="compactchk"> Компактное меню</label>
  <form method="post" action="{{ url_for('logout') }}"><button class="d-link" type="submit">{{ ic('logout') }} Выйти</button></form>
  <div class="d-foot mute">📁 {{ root }}<br>Версия {{ APP_VERSION }}</div>
</nav>
<script>
(function(){var b=document.getElementById('burger'),d=document.getElementById('drawer'),s=document.getElementById('scrim');if(!b||!d)return;
function desktop(){return window.innerWidth>860}
function set(o,focus){d.classList.toggle('open',o);s.classList.toggle('open',o);b.setAttribute('aria-expanded',o);d.setAttribute('aria-hidden',!o);
 if(o&&focus!==false){try{(d.querySelector('#dsearch')||d.querySelector('a')).focus()}catch(e){}}else if(!o&&d.contains(document.activeElement))b.focus();
 try{if(desktop()){if(o)sessionStorage.setItem('op_menu','1');else sessionStorage.removeItem('op_menu')}}catch(e){}}
b.onclick=function(){set(!d.classList.contains('open'))};s.onclick=function(){set(false)};
function readLS(k,dv){try{var v=JSON.parse(localStorage.getItem(k));return v==null?dv:v}catch(e){return dv}}
function writeLS(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}
var pins=readLS('menu_pins',[]),recent=readLS('menu_recent',[]);
var quick=document.getElementById('dquick'),nores=document.getElementById('dnores'),search=document.getElementById('dsearch');
function ic(n){return '<svg class="ic" aria-hidden="true"><use href="#i-'+n+'"></use></svg>'}
function linkFor(k){return d.querySelector('#dgroups a[data-key="'+k+'"]')}
function renderQuick(){if(!quick)return;var html='';
 function add(title,keys,cls){var items='';keys.forEach(function(k){var a=linkFor(k);if(!a)return;
  items+='<div class="d-qrow"><a href="'+a.getAttribute('href')+'" class="d-qlink"><span class="d-ic">'+ic(a.dataset.icon)+'</span><span class="d-tx">'+a.dataset.label+'</span></a>'+(cls==='pin'?'<button type="button" class="d-qx" data-unpin="'+k+'" title="Открепить" aria-label="Открепить раздел">✕</button>':'')+'</div>'});
  if(items)html+='<div class="d-qhead">'+title+'</div><div class="'+cls+'">'+items+'</div>'}
 add('Закреплённые',pins,'pin');add('Недавние',recent.filter(function(k){return pins.indexOf(k)<0}).slice(0,4),'recent');
 quick.innerHTML=html;quick.hidden=!html||!!(search&&search.value.trim());
 d.querySelectorAll('.d-pin').forEach(function(btn){var on=pins.indexOf(btn.dataset.pin)>-1;btn.classList.toggle('on',on);btn.title=on?'Открепить раздел':'Закрепить раздел'})}
d.addEventListener('click',function(e){
 var pb=e.target.closest('[data-pin]');if(pb){e.preventDefault();e.stopPropagation();var k=pb.dataset.pin,i=pins.indexOf(k);if(i>-1)pins.splice(i,1);else pins.push(k);writeLS('menu_pins',pins);renderQuick();return}
 var un=e.target.closest('[data-unpin]');if(un){e.preventDefault();e.stopPropagation();var k2=un.dataset.unpin,i2=pins.indexOf(k2);if(i2>-1)pins.splice(i2,1);writeLS('menu_pins',pins);renderQuick();return}
 var a=e.target.closest('a[data-key]');if(a){var key=a.dataset.key;if(a.closest('#dgroups')){recent=[key].concat(recent.filter(function(x){return x!==key})).slice(0,6);writeLS('menu_recent',recent);renderQuick()}if(window.innerWidth<=860)set(false)}});
renderQuick();
if(search){search.addEventListener('input',function(){var q=search.value.trim().toLowerCase();if(quick)quick.hidden=!!q;var shown=0;
 d.querySelectorAll('.d-row').forEach(function(row){var a=row.querySelector('a');var ok=!q||(a&&(a.dataset.label.toLowerCase().indexOf(q)>-1));row.hidden=!ok;if(ok&&q)shown++});
 d.querySelectorAll('details.d-group').forEach(function(g){var any=Array.prototype.some.call(g.querySelectorAll('.d-row'),function(r){return !r.hidden});g.hidden=!!q&&!any;if(q&&any)g.open=true});
 if(nores)nores.hidden=!(q&&shown===0)});}
var compact=readLS('menu_compact',false),cchk=document.getElementById('compactchk');
d.querySelectorAll('details.d-group').forEach(function(g){var k='menu_grp_'+g.dataset.group,saved=readLS(k,null);if(saved!==null)g.open=!!saved;
g.addEventListener('toggle',function(){if(!search||!search.value.trim())writeLS(k,g.open)})});
function applyCompact(){d.classList.toggle('compact',!!compact);if(cchk)cchk.checked=!!compact;var ad=d.querySelector('.d-admin');if(ad&&(!search||!search.value.trim()))ad.open=compact?!!ad.querySelector('a.cur'):true}
if(cchk)cchk.addEventListener('change',function(){compact=cchk.checked;writeLS('menu_compact',compact);applyCompact()});
applyCompact();
var nb=document.getElementById('notifbtn'),ns=document.getElementById('notifstate');
function notifState(){if(!ns)return;if(!('Notification' in window)){ns.textContent='не поддерживаются';return}var p=Notification.permission;ns.textContent=p==='granted'?'включены ✔':(p==='denied'?'запрещены в браузере':'выключены')}
if(nb){notifState();nb.onclick=function(){if(!('Notification' in window)){alert('Браузер не поддерживает уведомления');return}if(Notification.permission==='granted'){if(window.askNotify)window.askNotify();else alert('Уведомления уже включены');return}if(Notification.permission==='denied'){alert('Браузер запретил уведомления. Разрешите их в настройках сайта.');return}if(window.askNotify)window.askNotify();if(Notification.permission==='default'){Notification.requestPermission().then(notifState,notifState)}else setTimeout(notifState,100)}}
function focusables(){return Array.prototype.filter.call(d.querySelectorAll('a[href],button:not([disabled]),input,summary'),function(el){return el.offsetParent!==null&&!el.closest('[hidden]')})}
d.addEventListener('keydown',function(e){if(!d.classList.contains('open'))return;
 if(e.key==='Escape'){e.preventDefault();set(false);b.focus();return}
 if(e.key==='Tab'){var f=focusables();if(!f.length)return;var first=f[0],last=f[f.length-1];
  if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}return}
 var tt=e.target||{};if(tt.tagName==='INPUT'||tt.tagName==='TEXTAREA'||tt.tagName==='SELECT')return;
 if(e.key==='ArrowDown'||e.key==='ArrowUp'||e.key==='Home'||e.key==='End'){var f=focusables();if(!f.length)return;var i=f.indexOf(document.activeElement);
  if(e.key==='Home')i=0;else if(e.key==='End')i=f.length-1;else if(e.key==='ArrowDown')i=(i+1)%f.length;else i=(i<=0?f.length:i)-1;e.preventDefault();f[i].focus()}});
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&d.classList.contains('open'))set(false);
 if(e.ctrlKey||e.metaKey||e.altKey)return;var t=e.target||{};if(t.tagName==='INPUT'||t.tagName==='TEXTAREA'||t.tagName==='SELECT'||t.isContentEditable)return;
 if(e.key==='m'||e.key==='ь'){e.preventDefault();set(!d.classList.contains('open'))}});
try{if(sessionStorage.getItem('op_menu')==='1'&&desktop())set(true,false)}catch(e){}})();
(function(){var b=document.getElementById('crtbtn'),p=document.getElementById('crtpanel');if(!b||!p)return;
function tog(o){p.hidden=!o;b.setAttribute('aria-expanded',o)}
b.onclick=function(e){e.stopPropagation();tog(p.hidden)};
document.addEventListener('click',function(e){if(!p.hidden&&!p.contains(e.target))tog(false)});
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&!p.hidden){tog(false);b.focus()}})})();
</script>{% endif %}
<main>
{% for m in get_flashed_messages() %}<div class="flash">{{ m }}</div>{% endfor %}

{% macro cphoto(c, cls='ph sm') %}{% if c.photo %}<img class="{{ cls }}" src="{{ url_for('client_photo', cid=c.id) }}" alt="{{ c.name }}" onerror="this.hidden=true;this.nextElementSibling.hidden=false">{% endif %}<span class="{{ cls }} ini"{% if c.photo %} hidden{% endif %} aria-hidden="true">{{ (c.name or '?')[:1]|upper }}</span>{% endmacro %}
{% macro emptybox(text) %}<div class="empty">{{ text }}</div>{% endmacro %}
{% macro avatar(c) %}{% if c %}<span class="av-wrap" tabindex="0">
  {{ cphoto(c) }}
  <span class="pop"><b>{{ c.name }}</b>{% if c.regular %} <span class="st star">★ Постоянный</span>{% endif %}
  {% if user.role in ('manager', 'owner') %}{% if c.phone %}<br>📞 {{ c.phone }}{% endif %}{% if c.email %}<br>✉ {{ c.email }}{% endif %}{% if c.telegram %}<br>Telegram: {{ c.telegram }}{% endif %}{% if c.whatsapp %}<br>WhatsApp: {{ c.whatsapp }}{% endif %}{% if c.notes %}<br><i class="mute">{{ c.notes[:120] }}</i>{% endif %}{% endif %}</span></span>
{% else %}<span class="ph sm ini none" title="Клиент не указан">?</span>{% endif %}{% endmacro %}
{% if view in ('login', 'setup') %}
<form class="box narrow" method="post">
  <h2>{{ 'Вход' if view == 'login' else 'Первый запуск: создайте менеджера' }}</h2>
  {% if view == 'setup' %}<label>Имя</label><input name="full_name">{% endif %}
  <label>Логин</label><input name="username" value="{{ login_name or '' }}" required autofocus>
  <label>Пароль{{ ' (от 8 символов)' if view == 'setup' }}</label><input type="password" name="password" minlength="8" required>
  {% if need_totp %}<label>Код 2FA (6 цифр)</label><input name="code" inputmode="numeric" autocomplete="one-time-code" placeholder="000000" required>{% endif %}
  <button>{{ 'Войти' if view == 'login' else 'Создать' }}</button>
  {% if view == 'login' %}<p class="mute" style="margin-bottom:0">Нужен дизайн? <a href="/brief">Оставить заявку</a></p>{% endif %}
</form>
<details class="box narrow" style="margin-top:12px">
  <summary style="cursor:pointer">📁 Папка хранилища: <b>{{ root }}</b></summary>
  <form method="post" action="{{ url_for('login_storage') }}" style="margin-top:10px">
    <label>Полный путь к папке с orders.db</label>
    <div class="row"><input id="stpath" name="path" value="{{ root }}" placeholder="J:/Заказы">
      <button type="button" id="stbrowse" class="ghost" style="display:none;flex:none">Обзор…</button>
      <button style="flex:none">Открыть</button></div>
  </form>
  <p class="mute" style="margin-bottom:0">Если в папке нет orders.db, создастся новая база и будет предложено создать менеджера.</p>
</details>
<script>
var stb=document.getElementById('stbrowse');
function showSt(){if(window.pywebview&&window.pywebview.api&&stb)stb.style.display='inline-block'}
window.addEventListener('pywebviewready',showSt);showSt();
if(stb)stb.onclick=async function(){var r=await window.pywebview.api.pick_folder();if(r)document.getElementById('stpath').value=r};
</script>

{% elif view == 'users' %}
<div class="grid one">
  <div class="box wrap"><h2>Сотрудники</h2>
    <table><tr><th>Имя</th><th>Логин</th><th>Роль</th><th>Права менеджера</th><th>Пароль и удаление</th></tr>
    {% for r in rows %}<tr><td><form class="inline" method="post" action="{{ url_for('user_name', uid=r.id) }}"><input name="name" value="{{ r.full_name }}" style="width:110px"><button>✓</button></form></td><td>{{ r.username }}</td><td>{{ ROLES[r.role] }}</td>
      <td>{% if r.role == 'manager' %}<form method="post" action="{{ url_for('user_perms', uid=r.id) }}" style="font-size:12px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">{% for k, label in PERM_LIST %}<label class="chk" title="{{ label }}" style="margin:0"><input type="checkbox" name="{{ k }}" {{ 'checked' if perm_checked(r, k) }}> {{ 'Деньги' if k == 'money' else ('Удаление' if k == 'delete' else ('Настройки' if k == 'settings' else 'Выгрузка')) }}</label>{% endfor %}<button style="padding:2px 6px;font-size:12px;margin:0">✓</button></form>{% else %}—{% endif %}</td>
      <td><form class="inline" method="post" action="{{ url_for('user_password', uid=r.id) }}"><input type="password" name="password" placeholder="от 8 символов" minlength="8" style="width:150px"><button>Сменить</button></form>
        {% if r.id != user.id %}<form method="post" action="{{ url_for('user_delete', uid=r.id) }}" onsubmit="return confirm('Удалить сотрудника?')" style="margin-top:6px"><button class="ghost">Удалить</button></form>{% endif %}</td></tr>{% endfor %}</table></div>
  <form class="box" method="post" action="{{ url_for('user_add') }}" style="max-width:420px"><h2>Новый сотрудник</h2>
    <label>Имя</label><input name="full_name"><label>Логин</label><input name="username" required>
    <label>Пароль</label><input type="password" name="password" minlength="8" required>
    <label>Роль</label><select name="role"><option value="executor">Исполнитель</option><option value="manager">Менеджер</option><option value="viewer">Наблюдатель (только чтение)</option></select>
    <button>Добавить</button></form>
</div>

{% elif view == 'import' %}
<div class="grid">
  <div class="box"><h2>Импорт из CSV</h2>
    <p class="mute">Файл с разделителем ; или , и первой строкой-заголовком. Кодировка UTF-8 или Windows-1251.</p>
    <form method="post" enctype="multipart/form-data" action="{{ url_for('import_page') }}">
      <label>Что импортировать</label>
      <select name="kind"><option value="clients">Клиенты</option><option value="orders">Заказы</option></select>
      <label>Файл CSV</label>
      <input type="file" class="photo-file" name="file" accept=".csv,text/csv" required>
      <p class="mute">Колонки клиентов: имя, телефон, e-mail, telegram, whatsapp, заметки. Колонки заказов: заказ, клиент, описание, срок, сумма.</p>
      <button>Импортировать</button>
    </form></div>
  <div class="box"><h2>Выгрузка</h2>
    <p class="mute">Файлы XLSX открываются в Excel, LibreOffice и Google Таблицах.</p>
    <div class="tabs" style="flex-direction:column;margin:0">
      <a class="tab" href="/export/xlsx/orders">⬇ Заказы (XLSX)</a>
      <a class="tab" href="/export/xlsx/payments">⬇ Платежи (XLSX)</a>
      <a class="tab" href="/export/xlsx/clients">⬇ Клиенты (XLSX)</a>
                  <a class="tab" href="/export/xlsx/documents">⬇ Реестр документов (XLSX)</a>
      <a class="tab" href="{{ url_for('export_full') }}">⬇ Полный архив с файлами (ZIP)</a>
    </div>
    <p class="mute" style="margin-bottom:0">Полный архив — для переноса на другой компьютер. В нём база, ключ, настройки и все файлы заказов. На новом компьютере распакуйте архив и укажите папку <code>storage</code> при входе: «Папка хранилища» → «Открыть».</p></div>
</div>

{% elif view == 'settings' %}
<div class="box" style="margin-bottom:14px">
  <label for="setsearch">Поиск по настройкам</label>
  <input type="search" id="setsearch" placeholder="Например: почта, снимки, реквизиты, меню…" autocomplete="off">
  <p class="mute" id="setnores" hidden style="margin:6px 0 0">Ничего не найдено.</p>
</div>
<div class="grid" id="setgrid">
  <a class="box setcard" href="{{ url_for('settings_general_page') }}" style="text-decoration:none;color:inherit"><h2>Общие настройки</h2><p class="mute">Имя, папка хранилища, доступ по сети, брандмауэр.</p><p class="setstat {{ 'ok' if ss.general.ok else 'warn' }}">{{ ss.general.text }}</p></a>
  <a class="box setcard" href="{{ url_for('settings_notifications_page') }}" style="text-decoration:none;color:inherit"><h2>Уведомления</h2><p class="mute">Telegram, почта, оплата, стоимость часа, автоподстановка.</p><p class="setstat {{ 'ok' if ss.notifications.ok else 'warn' }}">{{ ss.notifications.text }}</p></a>
  <a class="box setcard" href="{{ url_for('settings_messages') }}" style="text-decoration:none;color:inherit"><h2>Шаблоны сообщений</h2><p class="mute">Готовые тексты клиенту: согласование, готово, напоминания.</p><p class="setstat ok">{{ ss.messages.text }}</p></a>
  <a class="box setcard" href="{{ url_for('settings_docs_page') }}" style="text-decoration:none;color:inherit"><h2>Реквизиты и шаблоны документов</h2><p class="mute">Данные для КП, счетов, договоров и актов.</p><p class="setstat {{ 'ok' if ss.docs.ok else 'warn' }}">{{ ss.docs.text }}</p></a>
  <a class="box setcard" href="{{ url_for('settings_intake_page') }}" style="text-decoration:none;color:inherit"><h2>Приём заявок</h2><p class="mute">Вебхук, команды Telegram-бота.</p><p class="setstat {{ 'ok' if ss.intake.ok else 'mute' }}">{{ ss.intake.text }}</p></a>
  <a class="box setcard" href="{{ url_for('backups_page') }}" style="text-decoration:none;color:inherit"><h2>Снимки</h2><p class="mute">Резервные копии базы: создание, проверка, восстановление.</p><p class="setstat {{ 'ok' if ss.backup.ok else 'warn' }}">{{ ss.backup.text }}</p></a>
  {% if user.id == 1 %}<a class="box setcard" href="{{ url_for('settings_license_page') }}" style="text-decoration:none;color:inherit"><h2>Подписка и лицензии</h2><p class="mute">Срок пробного периода, генерация ключей продления.</p></a>{% endif %}
  <div class="box setcard" id="menubox"><h2>Меню и навигация</h2><p class="mute">Закреплённые и недавние разделы, компактное меню и быстрые кнопки на телефоне.</p>
    <label class="chk" style="margin-top:8px"><input type="checkbox" id="setcompact"> Компактное меню: административные пункты в «Ещё»</label>
    <p class="mute" style="margin:10px 0 4px">Кнопки внизу на телефоне (выберите до 4):</p>
    <div id="setslots" class="row" style="flex-wrap:wrap;gap:4px 12px"></div>
    <p class="mute" id="setsaved" style="margin:6px 0 0"></p>
    <p class="mute" style="margin:6px 0 0"><a href="#" onclick="document.getElementById('burger').click();return false">Открыть меню →</a></p>
  </div>
  <form class="box setcard" method="post" action="{{ url_for('ui_prefs_reset') }}"><h2>Вид разделов</h2><p class="mute">Свёрнутые и развёрнутые блоки запоминаются для вашего пользователя. Сброс вернёт их к обычному виду.</p><button>Сбросить вид</button></form>
</div>
<script>
(function(){
var q=document.getElementById('setsearch'),cards=document.querySelectorAll('#setgrid .setcard'),no=document.getElementById('setnores');
if(q){q.oninput=function(){var v=q.value.trim().toLowerCase(),n=0;cards.forEach(function(c){var ok=!v||c.textContent.toLowerCase().indexOf(v)>-1;c.hidden=!ok;if(ok&&v)n++});if(no)no.hidden=!(v&&!n)}}
var d=document.getElementById('drawer');if(!d)return;
function readLS(k,dv){try{var x=JSON.parse(localStorage.getItem(k));return x==null?dv:x}catch(e){return dv}}
function writeLS(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}
var chk=document.getElementById('setcompact');if(chk){chk.checked=!!readLS('menu_compact',false);chk.onchange=function(){writeLS('menu_compact',chk.checked);d.classList.toggle('compact',chk.checked);var ad=d.querySelector('.d-admin');if(ad)ad.open=chk.checked?!!ad.querySelector('a.cur'):true;var dc=document.getElementById('compactchk');if(dc)dc.checked=chk.checked}}
var box=document.getElementById('setslots'),saved=readLS('mnav_slots',['index','today_page','board_page','tasks_page']);
if(box){var html='';d.querySelectorAll('#dgroups a[data-key]').forEach(function(a){var k=a.dataset.key,ch=saved.indexOf(k)>-1;
 var ico=a.querySelector('.d-ic')?a.querySelector('.d-ic').innerHTML:'';
 html+='<label class="chk" style="font-size:13px"><input type="checkbox" value="'+k+'"'+(ch?' checked':'')+'> '+ico+' '+a.dataset.label+'</label>'});
 box.innerHTML=html;
 box.addEventListener('change',function(e){var checked=box.querySelectorAll('input:checked');
  if(checked.length>4){e.target.checked=false;alert('Можно выбрать не больше 4 кнопок');checked=box.querySelectorAll('input:checked')}
  var keys=Array.prototype.map.call(checked,function(i){return i.value});
  writeLS('mnav_slots',keys.length?keys:['index','today_page','board_page','tasks_page']);
  var msg=document.getElementById('setsaved');if(msg)msg.textContent='Сохранено. Обновите страницу, чтобы увидеть кнопки на телефоне.'})}
})();
</script>

{% elif view == 'settings_general' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
<div class="grid"><div class="box"><h2>Имя</h2>
  <p class="mute">Текущее имя: <b>{{ user.full_name }}</b></p>
  <form method="post" action="{{ url_for('user_name', uid=user.id) }}" class="row" style="align-items:end;margin-top:12px">
    <div style="flex:1"><label>Новое имя</label><input name="name" value="{{ user.full_name }}" required></div>
    <button style="margin:0;flex:none">Сменить</button></form></div>
<div class="box"><h2>Папка хранилища</h2>
  <p class="path" style="font-size:14px;color:var(--ink)">{{ root }}</p>
  <p class="mute">Задана: {{ stor_src }}<br>Свободно на диске: {{ free }}</p>
  {% if note %}<div class="alert late">{{ note }}</div>{% endif %}
  <p class="mute">Выбор запоминается в файле {{ settings_file }} и не сбрасывается при обновлении программы.</p></div>
  <form class="box" method="post" action="{{ url_for('settings_storage') }}" onsubmit="return confirm('Сменить папку хранилища и перезапустить программу?')"><h2>Сменить папку</h2>
    <label>Новая папка (полный путь)</label>
    <div class="row"><input id="path" name="path" placeholder="D:/Заказы" required><button type="button" id="browse" style="display:none;margin:0;flex:none">Обзор…</button></div>
    <label class="chk" style="margin-top:12px"><input type="radio" name="mode" value="copy" checked> Скопировать в неё текущие данные (старая папка останется)</label>
    <label class="chk"><input type="radio" name="mode" value="use"> Использовать как есть (в папке уже лежат данные программы; если там пусто, программа начнёт с нуля)</label>
    <button>Сохранить и перезапустить</button></form></div>
<div class="box"><h2>Доступ с других устройств (Wi-Fi, локальная сеть)</h2>
  <p class="mute">Установить панель на телефон как приложение и посмотреть QR-коды: <a href="{{ url_for('settings_phone_page') }}">Приложение на телефон</a>.</p>
  <p>Сейчас: {% if net.lan %}<b style="color:var(--accent)">включён</b>{% else %}<b>выключен</b> <span class="mute">(программа открывается только на этом компьютере)</span>{% endif %}
    {% if net.env %}<span class="mute"> · адрес или порт заданы переменной окружения</span>{% endif %}</p>
  {% if net.lan %}<p class="mute">Откройте в браузере телефона, планшета или ноутбука, подключённого к тому же Wi-Fi, один из адресов:</p>
    {% for a in net.addrs %}<p style="margin:4px 0"><code style="font-size:15px">{{ a.url }}</code> <span class="mute">{{ a.note }}</span></p>
    {% else %}<p class="mute">Сетевые адреса не найдены. Подключите компьютер к сети.</p>{% endfor %}{% endif %}
  <form method="post" action="{{ url_for('settings_network') }}" class="row" style="align-items:end;margin-top:12px">
    <div style="flex:none;width:110px"><label>Порт</label><input name="port" value="{{ net.port }}" inputmode="numeric"></div>
    <label class="chk" style="margin:0 0 9px"><input type="checkbox" name="lan" {{ 'checked' if net.lan }}> Разрешить доступ с других устройств в сети</label>
    <button style="margin:0;flex:none">Сохранить и перезапустить</button></form>
  {% if net.lan %}<h2 style="margin-top:20px">Если с телефона не открывается</h2>
    <ul class="mute" style="margin:0 0 10px;padding-left:20px">
      <li>Телефон и компьютер должны быть в одной сети Wi-Fi (не в гостевой). На роутере не должна быть включена «изоляция клиентов».</li>
      <li>Отключите VPN на телефоне и на компьютере на время проверки.</li>
      <li>Сеть Wi-Fi в Windows должна быть «Частной». Правило брандмауэра ниже добавляется только для частных сетей.</li>
      <li>Адрес компьютера в сети может меняться. Чтобы он не менялся, закрепите его за компьютером в настройках роутера (резервирование DHCP).</li></ul>
    {% if net.win and net.local %}<form method="post" action="{{ url_for('settings_firewall') }}"><button>Открыть порт {{ net.port }} в брандмауэре Windows</button></form>
      <p class="mute">Появится запрос Windows на права администратора.</p>{% endif %}
    <p class="mute">Вручную (командная строка от администратора):<br><code>netsh advfirewall firewall add rule name="OrdersPanel" dir=in action=allow protocol=TCP localport={{ net.port }} profile=private,domain</code></p>
  {% endif %}</div>
<script>
const b=document.getElementById('browse');
function show(){if(window.pywebview&&window.pywebview.api)b.style.display='inline-block'}
window.addEventListener('pywebviewready',show);show();
b.onclick=async()=>{const r=await window.pywebview.api.pick_folder();if(r)document.getElementById('path').value=r};
</script>
{% endif %}

{% elif view == 'settings_phone' %}
<div class="grid"><div>
<div class="box"><h2>Приложение на телефон (Android и iPhone)</h2>
  <p class="mute">Панель заказов устанавливается на телефон как приложение. Оно открывает ту же программу и ту же базу: заказы, клиенты, задачи и файлы всегда совпадают с компьютером. Установить приложение можно только с адреса <b>https://…</b>.</p>
  {% if tun.on %}
  {% if tun.note %}<div class="alert">{{ tun.note }}</div>{% endif %}
  {% if last_ok %}<p class="mute" style="margin:0 0 6px">Последняя успешная связь: {{ last_ok }}</p>{% endif %}
  <div class="alert soon">HTTPS-туннель включён. Пока он работает, панель доступна из интернета по адресу ниже. Защита — вход по логину и паролю. Выключайте туннель, когда он не нужен.</div>
  <p style="display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin:12px 0">
    <img src="{{ url_for('settings_phone_qr', u=tun.url) }}" alt="QR-код для установки приложения" width="180" height="180" style="background:#fff;padding:8px;border-radius:10px;flex:none">
    <span><b>Адрес для телефона</b><br><code style="font-size:15px;word-break:break-all">{{ tun.url }}</code><br>
    <span class="mute">Отсканируйте QR-код камерой телефона или откройте адрес в браузере.</span></span></p>
  {% if tun.source == 'program' %}
  <form method="post" action="{{ url_for('settings_phone_tunnel') }}" style="margin-bottom:6px"><input type="hidden" name="action" value="stop"><button>Выключить HTTPS-туннель</button></form>
  {% else %}
  <p class="mute">Туннель запущен в отдельном окне (start_https.bat). Закройте то окно, чтобы выключить доступ из интернета.</p>
  {% endif %}
  {% elif tun.busy %}
  <div class="alert">{{ tun.note }}</div>
  <form method="post" action="{{ url_for('settings_phone_tunnel') }}" style="margin-bottom:6px"><input type="hidden" name="action" value="stop"><button>Выключить HTTPS-туннель</button></form>
  {% else %}
  <div class="alert">HTTPS-туннель выключен. Без него установить приложение на телефон нельзя.</div>
  {% if local and ssh_ok %}
  <form method="post" action="{{ url_for('settings_phone_tunnel') }}" style="margin-bottom:6px"><input type="hidden" name="action" value="start"><button>Включить доступ из интернета (HTTPS)</button></form>
  <p class="mute">Программа сама поднимет бесплатный туннель Cloudflare (при первом включении скачает компонент ~55 МБ, нужен интернет) или localhost.run через ssh. При обрыве туннель переподключается сам. Пока он включён, панель доступна из интернета; после работы его можно выключить этой же кнопкой.</p>
  {% elif local %}
  <p class="mute">Не найден ssh.exe. Включите в Windows компонент «Клиент OpenSSH» или запускайте <code>start_https.bat</code>.</p>
  {% else %}
  <p class="mute">Включать и выключать HTTPS-туннель можно только в окне программы на компьютере.</p>
  {% endif %}
  {% endif %}
  <p class="mute" style="margin-top:10px">Бесплатный туннель без регистрации не может иметь постоянный адрес: при перезапуске программы адрес меняется. Если адрес сменился, откройте новый адрес на телефоне и установите приложение заново: старый ярлык откроет нерабочий адрес. Пока программа запущена, туннель сам переподключается при обрыве.</p>
</div>
<div class="box"><h2>Как установить</h2>
  <ol style="padding-left:20px;margin:0;line-height:1.7">
    <li>Включите HTTPS-туннель и отсканируйте QR-код камерой телефона (или откройте адрес в браузере телефона).</li>
    <li>Войдите в панель своим логином и паролем.</li>
    <li><b>Android (Chrome):</b> меню «⋮» → «Установить приложение» (или «Добавить на главный экран»).<br><b>iPhone (Safari):</b> кнопка «Поделиться» → «На экран “Домой”» → «Добавить».</li>
    <li>На главном экране появится значок «Заказы». Открывайте панель через него.</li>
  </ol>
  <p class="mute" style="margin-top:10px">Приложение работает, пока включены компьютер и программа. Если компьютер выключен, телефон покажет страницу «Нет сети».</p>
</div>
</div><div>
<div class="box"><h2>Проверка связи и постоянный адрес</h2>
  <form method="post" action="{{ url_for('settings_phone_diag') }}" style="margin-bottom:8px"><button>Проверить соединение</button></form>
  {% if diag %}<table><tr><th>Проверка</th><th>Итог</th><th>Что делать</th></tr>
  {% for d in diag %}<tr><td>{{ d.name }}</td><td>{{ '✔' if d.ok else '✖' }}</td><td class="mute">{{ d.text }}</td></tr>{% endfor %}</table>{% endif %}
  {% if last_ok %}<p class="mute" style="margin:6px 0 0">Последняя успешная связь: {{ last_ok }}</p>{% endif %}
  <details style="margin-top:10px"{% if named.token and not tun.on %} open{% endif %}><summary style="cursor:pointer">Постоянный адрес (необязательно, нужен свой домен Cloudflare)</summary>
  <p class="mute">Если у вас есть домен на Cloudflare, создайте там именованный туннель на этот компьютер, направьте его на адрес http://127.0.0.1:{{ net.port }} и скопируйте сюда токен и адрес сайта. Тогда адрес не будет меняться после перезапуска программы, а приложение на телефоне установится один раз.</p>
  {% if local %}
  <form method="post" action="{{ url_for('settings_phone_named') }}">
    <label>Токен туннеля Cloudflare</label><input name="token" value="{{ named.token }}" placeholder="eyJhIjoi...">
    <label>Постоянный адрес сайта</label><input name="host" value="{{ named.host }}" placeholder="orders.example.ru">
    <p class="mute" style="margin:4px 0 4px">Сейчас: {{ ('https://' ~ named.host) if named.host else 'не задан' }}</p>
    <button>Сохранить постоянный адрес</button>
    {% if named.token or named.host %}<button name="clear" value="1" class="ghost" style="color:var(--ink);margin-top:6px" onclick="return confirm('Отключить постоянный адрес?')">Отключить постоянный адрес</button>{% endif %}
  </form>
  {% else %}<p class="mute">Настраивается только в окне программы на компьютере.</p>{% endif %}
  </details>
</div>
<div class="box"><h2>Дома по Wi-Fi</h2>
  {% set lan_links = links|selectattr('kind', 'equalto', 'lan')|list %}
  {% if net.lan and lan_links %}
    {% for l in lan_links %}
    <div style="display:flex;gap:12px;align-items:center;margin:10px 0;flex-wrap:wrap">
      <img src="{{ url_for('settings_phone_qr', u=l.url) }}" alt="QR-код" width="120" height="120" style="background:#fff;padding:6px;border-radius:8px;flex:none">
      <span><code style="font-size:14px;word-break:break-all">{{ l.url }}</code>{% if l.note %}<br><span class="mute">{{ l.note }}</span>{% endif %}</span>
    </div>
    {% endfor %}
    <p class="mute">Дома панель открывается в браузере телефона по этому адресу, если телефон и компьютер в одной сети Wi-Fi. Значок приложения по адресу http:// не установить — для установки нужен HTTPS-туннель выше.</p>
  {% elif not net.lan %}
    <p class="mute">Доступ по Wi-Fi выключен: программа открывается только на этом компьютере. Включите его в <a href="{{ url_for('settings_general_page') }}">Общих настройках</a>.</p>
  {% else %}
    <p class="mute">Доступ по Wi-Fi включён, но сетевые адреса компьютера не найдены. Подключите компьютер к сети Wi-Fi.</p>
  {% endif %}
</div>
<div class="box"><h2>Если с телефона не открывается</h2>
  <ul class="mute" style="margin:0;padding-left:20px;line-height:1.6">
    <li>Проверьте, что на компьютере запущены программа и HTTPS-туннель.</li>
    <li>Для Wi-Fi: телефон и компьютер в одной сети (не в гостевой), без «изоляции клиентов» на роутере.</li>
    <li>VPN на телефоне может мешать открытию домашнего Wi-Fi адреса.</li>
    <li>Для Wi-Fi сеть в Windows должна быть «Частной», а порт открыт в брандмауэре (кнопка есть в <a href="{{ url_for('settings_general_page') }}">Общих настройках</a>).</li>
  </ul>
</div>
</div></div>

{% elif view == 'settings_notifications' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
<div class="grid">
<div class="box"><h2>Уведомления в Telegram и на почту</h2>
  <p class="mute">Когда заполнено, панель присылает сообщения о новых сообщениях клиента, замечаниях, согласовании файлов, платежах и просроченных сроках. Пустое поле выключает канал.</p>
  <form method="post" action="{{ url_for('settings_notify') }}">
    <div class="row"><div><label>Telegram: токен бота</label><input name="TELEGRAM_BOT_TOKEN" value="{{ st.get('TELEGRAM_BOT_TOKEN','') }}" placeholder="123456:ABC..."></div>
      <div><label>Telegram: chat_id</label><input name="TELEGRAM_CHAT_ID" value="{{ st.get('TELEGRAM_CHAT_ID','') }}" placeholder="-1001234567890"></div></div>
    <label>Почта: SMTP-сервер</label><input name="SMTP_HOST" value="{{ st.get('SMTP_HOST','') }}" placeholder="smtp.yandex.ru">
    <div class="row"><div><label>Порт</label><input name="SMTP_PORT" value="{{ st.get('SMTP_PORT','465') }}"></div>
      <div><label>Логин</label><input name="SMTP_USER" value="{{ st.get('SMTP_USER','') }}"></div>
      <div><label>Пароль</label><input type="password" name="SMTP_PASS" value="" placeholder="{{ 'сохранён' if st.get('SMTP_PASS') else 'не задан' }}"></div></div>
    <div class="row"><div><label>От кого</label><input name="SMTP_FROM" value="{{ st.get('SMTP_FROM','') }}"></div>
      <div><label>Кому</label><input name="SMTP_TO" value="{{ st.get('SMTP_TO','') }}"></div></div>
    <h2 style="margin-top:18px">Ответы клиентов с почты (IMAP)</h2>
    <p class="mute">Панель читает непрочитанные письма и добавляет их в историю заказа. Укажите тот же ящик, с которого отправляете письма.</p>
    <label>IMAP-сервер</label><input name="IMAP_HOST" value="{{ st.get('IMAP_HOST','') }}" placeholder="imap.yandex.ru">
    <div class="row"><div><label>Порт</label><input name="IMAP_PORT" value="{{ st.get('IMAP_PORT','993') }}"></div>
      <div><label>Логин</label><input name="IMAP_USER" value="{{ st.get('IMAP_USER','') }}"></div>
      <div><label>Папка</label><input name="IMAP_FOLDER" value="{{ st.get('IMAP_FOLDER','INBOX') }}"></div></div>
    <label>Пароль IMAP</label><input type="password" name="IMAP_PASS" value="" placeholder="{{ 'сохранён' if st.get('IMAP_PASS') else 'не задан' }}">
    <div class="row"><div><label>Проверять каждые, минут</label><input name="IMAP_INTERVAL" value="{{ st.get('IMAP_INTERVAL','10') }}"></div></div>
    <label class="chk"><input type="checkbox" name="IMAP_SSL" {{ 'checked' if st.get('IMAP_SSL','1') != '0' }}> Защищённое соединение (SSL)</label>
    <label class="chk"><input type="checkbox" name="clear_imap_pass"> Удалить сохранённый пароль IMAP</label>
    <label>Папка облачной копии снимков (полный путь)</label><input name="BACKUP_CLOUD_DIR" value="{{ st.get('BACKUP_CLOUD_DIR','') }}" placeholder="D:/Backup/Заказы">
    <h2 style="margin-top:18px">Онлайн-оплата (ЮKassa)</h2>
    <p class="mute">Если заполнено, клиент платит картой прямо на странице оплаты, а панель сама добавляет платёж в заказ после подтверждения ЮKassa. Данные: личный кабинет ЮKassa → Интеграция → Ключи API. Адрес уведомлений (webhook): <code>{{ yk_webhook or url_for('yk_callback') }}</code>, события payment.succeeded и payment.canceled.</p>
    <div class="row"><div><label>ЮKassa: shopId</label><input name="YOOKASSA_SHOP_ID" value="{{ st.get('YOOKASSA_SHOP_ID','') }}" placeholder="123456"></div>
      <div><label>ЮKassa: секретный ключ</label><input type="password" name="YOOKASSA_SECRET_KEY" value="" placeholder="{{ 'сохранён' if st.get('YOOKASSA_SECRET_KEY') else 'не задан' }}"></div></div>
    <label class="chk"><input type="checkbox" name="clear_yookassa_key"> Удалить сохранённый ключ ЮKassa</label>
    <label>Telegram: имя бота для подключения клиентов (@имя)</label><input name="TELEGRAM_BOT_USERNAME" value="{{ st.get('TELEGRAM_BOT_USERNAME','') }}" placeholder="my_orders_bot">
    <p class="mute">Клиент откроет бота по ссылке из заказа и получит сообщения о статусе заказа в Telegram.</p>
    <label>Шаблон ссылки на оплату (необязательно)</label>
    <input name="PAY_LINK_TEMPLATE" value="{{ st.get('PAY_LINK_TEMPLATE','') }}" placeholder="https://pay.example.ru/?sum={sum}&order={order}">
    <p class="mute">Подстановки: {sum} — сумма, {order} — номер заказа, {no} — номер счёта, {title} — название. Если пусто, клиенту показывается страница «я оплатил» без кнопки провайдера.</p>
    <label class="chk"><input type="checkbox" name="WINDOWS_NOTIFY" {{ 'checked' if st.get('WINDOWS_NOTIFY', '1') != '0' }}> Всплывающие уведомления Windows на этом компьютере</label>
    <label class="chk"><input type="checkbox" name="WEEKLY_SUMMARY" {{ 'checked' if st.get('WEEKLY_SUMMARY', '1') != '0' }}> Еженедельная сводка по понедельникам (новые заказы, оплаты, долги, сроки)</label>
    <label class="chk"><input type="checkbox" name="DIGEST_ENABLED" {{ 'checked' if st.get('DIGEST_ENABLED') == '1' }}> Ежедневная сводка в Telegram/почту</label>
    <label>Время ежедневной сводки (ЧЧ:ММ)</label><input name="DIGEST_TIME" value="{{ st.get('DIGEST_TIME','09:00') }}" style="max-width:120px">
    <label class="chk"><input type="checkbox" name="REMIND_ON" {{ 'checked' if st.get('REMIND_ON', '1') != '0' }}> Напоминать о сроках в Telegram или на почту (сообщение приходит и при закрытой панели)</label>
    <label>Время напоминания о сроках (ЧЧ:ММ)</label><input name="REMIND_TIME" value="{{ st.get('REMIND_TIME','09:00') }}" style="max-width:120px">
    <label class="chk"><input type="checkbox" name="AUTO_NOTIFY" {{ 'checked' if st.get('AUTO_NOTIFY') == '1' }}> Письмо клиенту при смене статуса</label>
    <label>На какие статусы отправлять</label><input name="AUTO_NOTIFY_STATUSES" value="{{ st.get('AUTO_NOTIFY_STATUSES','На проверке,Выполнен') }}">
    <label class="chk"><input type="checkbox" name="AUTO_REMIND_DEBT" {{ 'checked' if st.get('AUTO_REMIND_DEBT') == '1' }}> Напоминать клиенту о долге (не чаще раза в 7 дней)</label>
    <label>Стоимость часа работы, ₽ (для расчёта себестоимости и маржи)</label><input name="HOURLY_RATE" value="{{ st.get('HOURLY_RATE','') }}" placeholder="например, 800">
    <label>Сколько дней ждать ответа клиента</label><input name="REPLY_REMIND_DAYS" value="{{ st.get('REPLY_REMIND_DAYS','2') }}" inputmode="numeric" style="max-width:120px">
    <label class="chk"><input type="checkbox" name="clear_smtp_pass"> Удалить сохранённый пароль почты</label>
    <button>Сохранить уведомления</button></form>
  <form method="post" action="{{ url_for('settings_test_notify') }}" style="display:inline"><button class="ghost" style="color:var(--ink)">Отправить тестовое сообщение</button></form>
  <form method="post" action="{{ url_for('settings_imap_check') }}" style="display:inline"><button class="ghost" style="color:var(--ink)">Проверить почту сейчас</button></form>
  <form method="post" action="{{ url_for('settings_test_email') }}" class="row" style="align-items:end;margin-top:10px">
    <div style="flex:1"><label>Проверка почты: адрес</label><input name="to" value="{{ st.get('SMTP_TO','') }}" placeholder="you@example.ru"></div>
    <button style="margin:0;flex:none">Отправить тестовое письмо</button></form></div>
</div>
{% endif %}

{% elif view == 'settings_messages' %}
<div class="grid"><div class="box"><h2>Шаблоны сообщений клиенту</h2>
  <p class="mute">Эти тексты появляются в окне «Клиенту». Подстановки: {id} — номер заказа, {title} — название, {link} — ссылка для клиента, {hi} — имя клиента, {deadline} — срок, {debt} — долг.</p>
  <form method="post">
    {% for k, label in labels.items() %}<label>{{ label }}</label><textarea name="{{ k }}" rows="4">{{ saved.get(k) or defaults[k] }}</textarea>{% endfor %}
    <button>Сохранить шаблоны</button></form>
  <form method="post" style="margin-top:8px" onsubmit="return confirm('Вернуть стандартные тексты?')"><input type="hidden" name="reset" value="1"><button class="ghost" style="color:var(--ink)">Вернуть стандартные</button></form></div></div>

{% elif view == 'settings_docs' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
<div class="grid">
<div class="box"><h2>Реквизиты для КП и счёта</h2>
  <p class="mute">Попадают в документ и PDF. Пустые поля не печатаются.</p>
  <form method="post" action="{{ url_for('settings_docs') }}">
    <label>Название / ФИО</label><input name="COMPANY_NAME" value="{{ st.get('COMPANY_NAME','') }}" placeholder="Студия «Пример» / Иванов И. И.">
    <div class="row"><div><label>ИНН</label><input name="COMPANY_INN" value="{{ st.get('COMPANY_INN','') }}"></div>
      <div><label>Телефон</label><input name="COMPANY_PHONE" value="{{ st.get('COMPANY_PHONE','') }}"></div></div>
    <label>Адрес</label><input name="COMPANY_ADDRESS" value="{{ st.get('COMPANY_ADDRESS','') }}">
    <label>E-mail</label><input name="COMPANY_EMAIL" value="{{ st.get('COMPANY_EMAIL','') }}">
    <label>Банковские реквизиты (для счёта)</label><textarea name="COMPANY_BANK" rows="2">{{ st.get('COMPANY_BANK','') }}</textarea>
    <label>Подпись в документе</label><input name="COMPANY_SIGN" value="{{ st.get('COMPANY_SIGN','') }}" placeholder="Исполнитель __________________">
    <label>Условия оплаты и сроки</label><textarea name="QUOTE_TERMS" rows="3">{{ st.get('QUOTE_TERMS','') }}</textarea>
    <label>Срок сессии, часов</label><input name="SESSION_HOURS" inputmode="numeric" value="{{ st.get('SESSION_HOURS','12') }}" style="max-width:120px">
    <button>Сохранить реквизиты</button></form></div>
<div class="box"><h2>Шаблоны договоров, актов и счетов</h2>
  <p class="mute">Текст для печати и PDF. Подстановки: {company}, {requisites}, {client}, {client_phone}, {order}, {title}, {date}, {number}, {deadline}, {amount}, {paid}, {debt}, {items}, {terms}, {sign}. Пустое поле вернёт стандартный текст.</p>
  <form method="post" action="{{ url_for('settings_docs') }}">
    <label>Договор</label><textarea name="DOC_TPL_CONTRACT" rows="8">{{ st.get('DOC_TPL_CONTRACT','') }}</textarea>
    <label>Акт выполненных работ</label><textarea name="DOC_TPL_ACT" rows="6">{{ st.get('DOC_TPL_ACT','') }}</textarea>
    <label>Счёт на оплату</label><textarea name="DOC_TPL_INVOICE" rows="6">{{ st.get('DOC_TPL_INVOICE','') }}</textarea>
    <button>Сохранить шаблоны</button>
    <p class="mute">Пустые поля используют стандартный текст. Документы открываются из карточки заказа: «Договор», «Акт (текст)», «Счёт (текст)».</p></form></div>
</div>
{% endif %}

{% elif view == 'settings_intake' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
<div class="grid">
<div class="box"><h2>Приём заявок</h2>
  <p class="mute">Публичная форма для клиентов: <a href="/brief">/brief</a> — заявка сразу становится заказом.</p>
  <label>Адрес вебхука (Telegram-бот или форма на сайте)</label>
  <input readonly value="{{ intake_url }}" onclick="this.select()" style="font-size:12px">
  <p class="mute" style="margin-bottom:0">POST JSON: <code>{"name":"...","contact":"...","title":"...","description":"..."}</code>. Принимает и обновления Telegram (message). Адрес содержит секрет — не публикуйте его.</p></div>
<div class="box"><h2>Команды Telegram-бота</h2>
  <p class="mute">Привяжите вебхук выше к боту. Команды работают только для chat_id из поля «Telegram: chat_id».</p>
  <p><code>/today</code> — сроки на сегодня и просроченные · <code>/tasks</code> — открытые задачи ·
     <code>/done 12</code> — выполнить задачу · <code>/status 5 В работе</code> — сменить статус заказа · <code>/help</code></p></div>
</div>
{% endif %}
{% elif view == 'agent' %}
{% if not has_pil %}<div class="alert late">Не установлена библиотека Pillow: страницы портфолио нарисовать нельзя. Установите её (pip install pillow) или пересоберите программу через build_exe.bat.</div>{% endif %}
<div class="grid">
<form class="box" method="post" action="{{ url_for('agent_settings_save') }}"><h2>Подключение и настройки</h2>
  <label>Ключ API Anthropic</label>
  <input type="password" name="api_key" autocomplete="off" placeholder="{{ key_mask or 'sk-ant-...' }}">
  <p class="mute">{% if key_env %}Ключ задан переменной окружения ANTHROPIC_API_KEY.{% elif key_mask %}Ключ сохранён ({{ key_mask }}). Оставьте поле пустым, чтобы не менять.{% else %}Ключ создаётся в консоли Claude: platform.claude.com → Settings → API keys. Работа агента оплачивается по тарифам API.{% endif %}</p>
  {% if key_mask and not key_env %}<label class="chk"><input type="checkbox" name="clear_key"> Удалить сохранённый ключ</label>{% endif %}
  <label>Модель</label><input name="model" list="models" value="{{ ag.model }}" required><datalist id="models">{% for m in models %}<option value="{{ m }}">{% endfor %}</datalist>
  <label>Подпись / название студии (появится в портфолио)</label><input name="brand" value="{{ ag.brand }}">
  <label>Общие указания агенту</label><textarea name="brief" rows="4" placeholder="Например: деловой тон, без восклицательных знаков, всегда указывать, что работа выполнена на заказ">{{ ag.brief }}</textarea>
  <h2 style="margin-top:18px">Фирменный стиль студии</h2>
  <p class="mute">Применяется ко всем новым макетам и важнее стиля образца: цвета, шрифт и правила.</p>
  <label>Фирменные цвета (HEX через запятую)</label><input name="brand_colors" value="{{ ag.brand_colors }}" placeholder="#0f766e, #f59e0b, #111827">
  <label>Фирменный шрифт</label><select name="brand_font"><option value="" {{ 'selected' if not ag.brand_font }}>По стилю образца</option><option value="sans" {{ 'selected' if ag.brand_font == 'sans' }}>Гротеск (sans)</option><option value="serif" {{ 'selected' if ag.brand_font == 'serif' }}>Антиква (serif)</option></select>
  <label>Фирменные правила (что всегда и что никогда)</label><textarea name="brand_rules" rows="4" placeholder="Например: логотип-подпись всегда внизу; не использовать красный; без восклицательных знаков">{{ ag.brand_rules }}</textarea>
  <div class="row"><div><label>Макс. страниц</label><input type="number" min="1" max="8" name="max_pages" value="{{ ag.max_pages }}"></div>
    <div><label>Макс. изображений</label><input type="number" min="1" max="20" name="max_images" value="{{ ag.max_images }}"></div>
    <div><label>Размер, px (длинная сторона)</label><input type="number" min="800" max="4000" name="long_side" value="{{ ag.long_side }}"></div>
    <div><label>Лимит токенов в месяц</label><input type="number" min="0" name="limit_month" value="{{ ag.limit_month }}"></div></div>
  <p class="mute">Лимит 0 — без ограничения. Когда лимит исчерпан, новые сборки не запускаются.</p>
  <button>Сохранить</button></form>
<div><div class="box"><h2>Проверка</h2>
  <form method="post" action="{{ url_for('agent_test') }}"><button>Проверить подключение</button></form>
  <p class="mute">Выполнено сборок: {{ usage.runs }} · токенов: {{ usage.tin }} вх. / {{ usage.tout }} исх.<br>В этом месяце: {{ usage.month_runs }} сборок, {{ usage.month_tokens }} токенов{% if usage.limit %} из {{ usage.limit }}{% else %} (лимита нет){% endif %}.<br>Материалы заказа и образцы отправляются в Anthropic API для анализа.</p></div>
  <form class="box" method="post" action="{{ url_for('agent_sample_upload') }}" enctype="multipart/form-data"><h2>Загрузить образец портфолио</h2>
    <label>Название</label><input name="name" placeholder="Например: Лендинги, светлый стиль">
    <label>Файл образца (JPG)</label><input type="file" class="photo-file" name="file" accept=".jpg,.jpeg,.png,.webp" required>
    <button>Загрузить и изучить</button></form></div>
</div>
<h2 style="margin:8px 0 12px;font-size:17px">Образцы</h2>
{% for s in samples %}<div class="box"><div class="cl"><img class="smp" src="{{ url_for('agent_sample_image', sid=s.id) }}" alt="">
  <div style="flex:1"><b>{{ s.name }}</b> {% if s.active %}<span class="st star">основной</span>{% endif %} <span class="st">{{ s.label }}</span>
    {% if s.error %}<p style="color:var(--warn);margin:6px 0">{{ s.error }}</p>{% endif %}
    {% if s.profile %}<p style="margin:8px 0">{{ s.profile.summary }}</p>
      <div class="sw">{% for c in s.profile.palette %}<span style="background:{{ c }}" title="{{ c }}"></span>{% endfor %}</div>
      <details><summary class="mute">Что изучил агент</summary><p class="mute">Сетка: {{ s.profile.layout }}<br>Типографика: {{ s.profile.typography }}<br>Текст: {{ s.profile.text_structure }}<br>Изображения: {{ s.profile.image_treatment }}{% if s.profile.tone %}<br>Тон: {{ s.profile.tone }}{% endif %}</p>
        {% if s.profile.rules %}<ul class="mute" style="margin:0;padding-left:20px">{% for r in s.profile.rules %}<li>{{ r }}</li>{% endfor %}</ul>{% endif %}</details>
    {% elif s.measured_list %}<div class="sw">{% for c in s.measured_list %}<span style="background:{{ c }}" title="{{ c }}"></span>{% endfor %}</div>{% endif %}
    <form method="post" action="{{ url_for('agent_sample_notes', sid=s.id) }}"><label>Название</label><input name="name" value="{{ s.name }}">
      <label>Заметки к образцу (что важно повторить)</label><textarea name="notes" rows="2" placeholder="Например: логотип всегда в левом нижнем углу">{{ s.notes or '' }}</textarea>
      <button class="ghost" style="margin-top:8px">Сохранить заметки</button></form>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
      {% if not s.active %}<form method="post" action="{{ url_for('agent_sample_activate', sid=s.id) }}"><button style="margin:0">Сделать основным</button></form>{% endif %}
      <form method="post" action="{{ url_for('agent_sample_study', sid=s.id) }}"><button class="ghost" style="color:var(--ink)">Изучить заново</button></form>
      <form method="post" action="{{ url_for('agent_sample_delete', sid=s.id) }}" onsubmit="return confirm('Удалить образец?')"><button class="ghost">Удалить</button></form></div>
  </div></div></div>
{% else %}<div class="box"><div class="empty">Образцов пока нет. Загрузите JPG с примером вашего портфолио: агент изучит стиль и будет делать по нему новые работы.</div></div>{% endfor %}
{% if studying %}<script>setTimeout(function(){location.reload()},3000)</script>{% endif %}

{% elif view == 'archive' %}
<div class="tabs">
  <a class="tab {{ 'on' if tab == 'archived' }}" href="{{ url_for('archive_page') }}">В архиве<b>{{ pf.archived }}</b></a>
  {% if user.role in ('manager', 'owner') %}<a class="tab {{ 'on' if tab == 'soon' }}" href="{{ url_for('archive_page', tab='soon') }}">Скоро в архив<b>{{ soon|length }}</b></a>
  <a class="tab {{ 'on' if tab == 'settings' }}" href="{{ url_for('archive_page', tab='settings') }}">Настройки архива</a>{% endif %}
</div>
<script>function selAll(e){document.querySelectorAll('.cb').forEach(function(c){c.checked=e.checked})}</script>

{% if tab == 'archived' %}
<form method="get" class="row" style="margin-bottom:12px"><input name="q" value="{{ q }}" placeholder="Поиск по названию или клиенту"></form>
<form method="post" action="{{ url_for('archive_bulk') }}"><div class="box wrap">
  {% if rows %}<table><tr><th><input type="checkbox" aria-label="Выбрать все" onclick="selAll(this)"></th><th>№</th><th>Заказ</th><th>Статус</th><th>В архиве с</th><th>Файлы</th><th></th></tr>
  {% for o in rows %}<tr><td><input class="cb" type="checkbox" name="ids" value="{{ o.id }}"></td><td>{{ o.id }}</td>
    <td><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a><br><span class="mute">{{ o.client or 'Клиент не указан' }}</span></td>
    <td><span class="st st-{{ o.status }}">{{ o.status }}</span></td>
    <td class="mute">{{ o.archived_at|dt }}<br>{{ 'автоматически' if o.archive_reason == 'auto' else 'вручную' }}</td>
    <td class="mute">{{ o.fn }} · {{ (o.fsize or 0)|human }}</td>
    <td style="white-space:nowrap"><a href="{{ url_for('order', oid=o.id) }}">Открыть</a> <button class="ghost" style="margin-left:8px" formaction="{{ url_for('order_restore', oid=o.id) }}">Восстановить</button>{% if user.role in ('manager', 'owner') %} <button class="ghost" style="margin-left:8px" formaction="{{ url_for('order_pack', oid=o.id) }}" onclick="return confirm('Сжать все файлы заказа №{{ o.id }} в ZIP? Исходные файлы будут удалены.')" title="Сжать все файлы заказа в ZIP">🗜 Сжать файлы</button>{% endif %}</td></tr>{% endfor %}</table>
  <button name="action" value="restore">Восстановить выбранные</button>
  {% if user.role in ('manager', 'owner') %}<button name="action" value="pack" class="ghost" onclick="return confirm('Сжать все файлы выбранных заказов в ZIP? Исходные файлы будут удалены.')">🗜 Сжать файлы выбранных</button>{% endif %}
  {% else %}<div class="empty">{{ 'Ничего не найдено.' if q else 'В архиве пока пусто. Заказы попадут сюда автоматически после периода без активности или по кнопке «Отправить в архив».' }}</div>{% endif %}
</div></form>

{% elif tab == 'soon' %}
<form method="post" action="{{ url_for('archive_bulk') }}"><div class="box wrap">
  {% if not st.enabled %}<div class="alert soon">Автоархивация выключена. Заказы можно отправлять в архив вручную.</div>{% endif %}
  {% if soon %}<table><tr><th><input type="checkbox" aria-label="Выбрать все" onclick="selAll(this)"></th><th>№</th><th>Заказ</th><th>Статус</th><th>Последняя активность</th><th>Срок архивации</th><th></th></tr>
  {% for c in soon %}<tr><td><input class="cb" type="checkbox" name="ids" value="{{ c.o.id }}"></td><td>{{ c.o.id }}</td>
    <td><a href="{{ url_for('order', oid=c.o.id) }}"><b>{{ c.o.title }}</b></a><br><span class="mute">{{ c.o.client or 'Клиент не указан' }}</span></td>
    <td><span class="st st-{{ c.o.status }}">{{ c.o.status }}</span></td><td class="mute">{{ c.o.updated_at|dt }}</td>
    <td>{{ c.due.strftime('%d.%m.%Y') }}<span class="due {{ 'late' if c.ready else 'soon' }}">{% if c.state == 'wait' %}ждёт портфолио{% elif c.ready %}готов к архивации{% else %}через {{ c.days_left }} дн.{% endif %}</span></td>
    <td style="white-space:nowrap"><button class="ghost" formaction="{{ url_for('order_archive', oid=c.o.id) }}">В архив</button> <button class="ghost" formaction="{{ url_for('order_keep', oid=c.o.id) }}">Не архивировать</button></td></tr>{% endfor %}</table>
  <button name="action" value="archive">Архивировать выбранные</button>
  {% else %}<div class="empty">В ближайшие {{ SOON_ARCHIVE_DAYS }} дней архивировать нечего.</div>{% endif %}
</div></form>

{% else %}
<div class="grid">
<form class="box" method="post" action="{{ url_for('archive_settings_save') }}"><h2>Автоматическая архивация</h2>
  <label class="chk"><input type="checkbox" name="enabled" {{ 'checked' if st.enabled }}> Включена</label>
  <div class="row"><div><label>Выполненные: через сколько дней без активности</label><input type="number" min="0" max="3650" name="days_done" value="{{ st.days_done }}"></div>
    <div><label>Невыполненные: через сколько дней</label><input type="number" min="0" max="3650" name="days_open" value="{{ st.days_open }}"></div></div>
  <p class="mute">0 = автоматически не архивировать. Активность — это любые изменения заказа: статус, данные, загрузка и удаление файлов.</p>
  <label class="chk"><input type="checkbox" name="wait_portfolio" {{ 'checked' if st.wait_portfolio }}> Не архивировать выполненные заказы, пока не загружено портфолио</label>
  <label>Папка архива</label>
  <div class="row"><input id="aroot" name="root" value="{{ eff_root if st.root else '' }}" placeholder="{{ default_root }}"><button type="button" id="abrowse" style="display:none;margin:0;flex:none">Обзор…</button></div>
  <p class="mute">Пусто = папка «Архив» внутри хранилища. Можно указать другой диск. Уже архивированные заказы остаются там, где лежат.</p>
  <button>Сохранить</button></form>
<div><div class="box"><h2>Проверка</h2>
  <p class="mute">Автоматическая проверка идёт раз в час. {% if last %}Последняя: {{ last[0]|dt }}, отправлено в архив: {{ last[1] }}{% if last[2] != '0' %}, ошибок: {{ last[2] }}{% endif %}.{% else %}Ещё не запускалась.{% endif %}</p>
  <form method="post" action="{{ url_for('archive_run') }}" onsubmit="return confirm('Отправить в архив все заказы, срок которых наступил?')"><button>Архивировать устаревшие сейчас</button></form></div>
  <div class="box wrap"><h2>Журнал</h2>
  {% if log %}<table>{% for r in log %}<tr><td class="mute">{{ r.at|dt }}</td><td>№{{ r.order_id }} {{ r.title }}</td><td>{{ 'В архив' if r.action == 'archive' else 'Восстановлен' }}<span class="mute"> · {{ r.who }}</span></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Событий пока нет.</div>{% endif %}</div></div>
</div>
<script>var ab=document.getElementById('abrowse');function sh(){if(window.pywebview&&window.pywebview.api)ab.style.display='inline-block'}
window.addEventListener('pywebviewready',sh);sh();
ab.onclick=async function(){var r=await window.pywebview.api.pick_folder();if(r)document.getElementById('aroot').value=r};</script>
{% endif %}

{% elif view == 'backups' %}
<div class="box">
  <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
    <h2 style="margin:0">Снимки</h2>
    <form method="post" action="{{ url_for('backups_make') }}" style="margin-left:auto"><button>Сделать снимок сейчас</button></form>
    <form method="post" action="{{ url_for('backups_verify') }}"><button class="ghost" style="color:var(--ink)">Проверить снимки</button></form>
  </div>
  <form method="post" action="{{ url_for('backups_cloud') }}" class="row" style="align-items:end;margin-bottom:12px">
    <div style="flex:1"><label>Папка облачной копии (полный путь)</label><input name="path" value="{{ cloud }}" placeholder="D:/Backup/Заказы"></div>
    <button style="margin:0;flex:none">Скопировать последний снимок</button>
  </form>
  <p class="mute">Перед каждым обновлением программы снимок создаётся автоматически.</p>
  {% if items %}<table><tr><th>Файл</th><th>Размер</th><th>Дата</th><th></th></tr>
  {% for it in items %}<tr><td>{{ it.name }}</td><td>{{ it.size }}</td><td>{{ it.mtime }}</td>
    <td><a class="tab" href="{{ url_for('backups_download', name=it.name) }}" title="Скачать снимок на компьютер">⬇ Скачать</a> <form method="post" action="{{ url_for('backups_restore') }}" style="display:inline"><input type="hidden" name="name" value="{{ it.name }}"><button class="ghost">Восстановить</button></form></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Снимков пока нет.</div>{% endif %}
</div>

{% elif view == 'audit' %}
<div class="box wrap">
  <h2 style="margin:0 0 8px">Журнал изменений</h2>
  <form method="get" class="filters" style="margin-bottom:10px">
    <select name="entity" aria-label="Объект"><option value="">Все объекты</option>{% for k, v in (('order','Заказ'),('file','Файл'),('client','Клиент'),('user','Сотрудник')) %}<option value="{{ k }}" {{ 'selected' if entity == k }}>{{ v }}</option>{% endfor %}</select>
    <input name="eid" value="{{ eid }}" inputmode="numeric" placeholder="ID объекта" style="max-width:130px" aria-label="ID объекта">
    <input name="action" value="{{ action }}" placeholder="Действие (например, edit)" style="max-width:210px" aria-label="Действие">
    <button>Показать</button>
    {% if entity or eid or action %}<a href="{{ url_for('audit_page') }}">Сбросить</a>{% endif %}
  </form>
  {% if rows %}<table><tr><th>Время</th><th>Пользователь</th><th>Действие</th><th>Объект</th><th>ID</th><th>Было</th><th>Стало</th><th>Примечание</th></tr>
  {% for r in rows %}<tr><td class="mute" style="white-space:nowrap">{{ r['at']|dt }}</td><td>{{ r['username'] or '—' }}</td><td>{{ r['action'] }}</td><td>{{ r['entity'] }}</td><td>{% if r['entity'] == 'order' and r['entity_id'] %}<a href="{{ url_for('order', oid=r['entity_id']) }}">{{ r['entity_id'] }}</a>{% else %}{{ r['entity_id'] or '—' }}{% endif %}</td><td class="mute">{{ r['old_value'] or '' }}</td><td class="mute">{{ r['new_value'] or '' }}</td><td class="mute">{{ r['note'] or '' }}</td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Событий пока нет.</div>{% endif %}
</div>

{% elif view == 'templates' %}
<div class="box">
  <h2 style="margin:0 0 8px">Шаблоны заказов</h2>
  <form method="post" action="{{ url_for('template_new') }}">
    <div class="row"><input name="name" placeholder="Имя шаблона" required><input name="title" placeholder="Название заказа" required><input name="deadline_days" type="number" value="0" min="0" placeholder="Срок через (дней)" style="max-width:160px"></div>
    <select name="client_id" style="margin-top:8px"><option value="">— клиент —</option>{% for c in clients %}<option value="{{ c.id }}">{{ c.name }}</option>{% endfor %}</select>
    <textarea name="description" placeholder="Описание" rows="2" style="margin-top:8px"></textarea>
    <button style="margin-top:8px">Сохранить шаблон</button>
  </form>
</div>
<div class="box wrap">
  {% if rows %}<table><tr><th>Имя</th><th>Заказ</th><th>Клиент</th><th>Срок (дн.)</th><th>Состав</th><th></th></tr>
  {% for t in rows %}<tr><td>{{ t.name }}</td><td><b>{{ t.title }}</b>{% if t.description %}<br><span class="mute" style="font-size:12px">{{ t.description[:120] }}</span>{% endif %}</td><td>{{ t.client_name or '—' }}</td><td>{{ t.deadline_days }}</td>
    <td class="mute">{{ t.n_tasks }} задач · {{ t.n_items }} позиций КП</td>
    <td style="white-space:nowrap"><form method="post" action="{{ url_for('template_apply', tid=t.id) }}" style="display:inline"><button class="ghost">Создать заказ</button></form>
      <form method="post" action="{{ url_for('template_delete', tid=t.id) }}" style="display:inline" onsubmit="return confirm('Удалить шаблон?')"><button class="ghost">Удалить</button></form></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Шаблонов пока нет.</div>{% endif %}
</div>

{% elif view == 'notifications' %}
<div class="box">
  <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
    <h2 style="margin:0">Уведомления</h2>
    <form method="post" action="{{ url_for('digest_send') }}" style="margin-left:auto"><button class="ghost" title="Отправить сводку в Telegram или на почту">📨 Отправить сводку</button></form>
    <form method="post" action="{{ url_for('notifications_read_all') }}"><button class="ghost">Прочитать все</button></form>
  </div>
  <form method="get" class="filters" style="margin-bottom:10px">
    <select name="filter" aria-label="Фильтр"><option value="all" {{ 'selected' if filt=='all' }}>Все</option><option value="unread" {{ 'selected' if filt=='unread' }}>Непрочитанные</option><option value="read" {{ 'selected' if filt=='read' }}>Прочитанные</option></select>
    <select name="kind" aria-label="Тип"><option value="" {{ 'selected' if not kind }}>Все типы</option><option value="task_overdue" {{ 'selected' if kind=='task_overdue' }}>Просроченные задачи</option><option value="order_overdue" {{ 'selected' if kind=='order_overdue' }}>Просроченные заказы</option></select>
    <button>Показать</button>
  </form>
  {% if rows %}<table><tr><th></th><th>Уведомление</th><th>Когда</th><th></th></tr>
  {% for r in rows %}<tr style="{{ 'opacity:.6' if r.read }}">
    <td>{% if r.kind == 'task_overdue' %}⏰{% else %}📅{% endif %}</td>
    <td><a href="{{ r.link or '#' }}"><b>{{ r.title }}</b></a>{% if r.body %}<br><span class="mute" style="font-size:12px">{{ r.body }}</span>{% endif %}</td>
    <td class="mute" style="white-space:nowrap">{{ r.created|dt }}</td>
    <td style="white-space:nowrap">{% if not r.read %}<form method="post" action="{{ url_for('notification_read', nid=r.id) }}" style="display:inline"><button class="ghost">Прочитано</button></form>{% else %}<span class="mute" style="font-size:12px">прочитано</span>{% endif %}</td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Уведомлений нет.</div>{% endif %}
</div>

{% elif view == 'portfolio' %}
<div class="tabs">
  <a class="tab {{ 'on' if tab == 'missing' }}" href="{{ url_for('portfolio_page', tab='missing') }}">Не загружено<b>{{ cnt.missing }}</b></a>
  <a class="tab {{ 'on' if tab == 'done' }}" href="{{ url_for('portfolio_page', tab='done') }}">Загружено<b>{{ cnt.done }}</b></a>
  <a class="tab {{ 'on' if tab == 'all' }}" href="{{ url_for('portfolio_page', tab='all') }}">Все заказы<b>{{ cnt.total }}</b></a>
</div>
<div class="box wrap">
  {% if rows %}<table><tr><th>№</th><th>Заказ</th><th>Клиент</th><th>Статус заказа</th><th>Портфолио</th><th></th></tr>
  {% for o in rows %}<tr><td>{{ o.id }}</td>
    <td><a href="{{ url_for('order', oid=o.id) }}#portfolio"><b>{{ o.title }}</b></a></td><td>{{ o.client or '—' }}</td>
    <td><span class="st st-{{ o.status }}">{{ o.status }}</span></td>
    <td>{% if o.pfn %}<span class="pfc ok">✔ Загружено · файлов: {{ o.pfn }}</span>{% else %}<span class="pfc no">✖ Не загружено</span>{% endif %}</td>
    <td><a href="{{ url_for('order', oid=o.id) }}#portfolio">{{ 'Открыть' if o.pfn else 'Добавить' }}</a></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">{{ 'Во всех заказах портфолио загружено.' if tab == 'missing' else 'Загруженного портфолио пока нет.' if tab == 'done' else 'Заказов пока нет.' }}</div>{% endif %}
</div>

{% elif view == 'update_build' %}
<div class="box"><h2>Сборка обновления</h2>
  <p class="mute" id="st">Идёт сборка. Не закрывайте программу, это может занять несколько минут.</p>
  <pre id="log" style="max-height:380px;overflow:auto;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:10px;font:12px/1.4 Consolas,monospace;white-space:pre-wrap"></pre>
  <a id="back" href="{{ url_for('update_page') }}" style="display:none">← К обновлению</a></div>
<script>
var log=document.getElementById('log'),st=document.getElementById('st'),back=document.getElementById('back'),down=false,n=0;
function tick(){fetch('{{ url_for("update_build_status") }}').then(function(r){return r.json()}).then(function(j){
 log.textContent=j.log.join(String.fromCharCode(10));log.scrollTop=log.scrollHeight;
 if(j.state==='running'){setTimeout(tick,1500)}
 else if(j.state==='error'){st.textContent='Ошибка: '+j.error;back.style.display='inline'}
 else if(j.state==='done'){st.textContent='Сборка готова. Программа перезапустится сама...';setTimeout(wait,2000)}
 else{st.textContent='Сборка не запущена.';back.style.display='inline'}
}).catch(function(){setTimeout(wait,1500)})}
function wait(){n++;fetch('/login').then(function(){if(down||n>60){location.href='/'}else{setTimeout(wait,1500)}}).catch(function(){down=true;setTimeout(wait,1500)})}
tick();
</script>

{% elif view == 'update' %}
<div class="grid"><div class="box"><h2>Обновление программы</h2>
  <p>Текущая версия: <b>{{ APP_VERSION }}</b> <span class="mute">({{ 'собранный .exe' if mode == 'exe' else 'скрипт app.py' }})</span></p>
  {% if not done %}
    {% if found %}<div class="alert soon">Найден файл обновления: версия <b>{{ found.version }}</b><br><span class="path">{{ found.path }}</span></div>
      <form method="post" action="{{ url_for('update_preflight') }}" style="display:inline"><button class="ghost" style="color:var(--ink);margin-right:8px">Проверить на копии базы</button></form>
      <form method="post" action="{{ url_for('update_local') }}" onsubmit="return confirm('Установить найденное обновление? Программа перезапустится.')"><button>{{ 'Собрать и установить' if mode == 'exe' else 'Установить' }}</button></form>
      {% if mode == 'exe' %}<p class="mute">Программа сама соберёт новый exe. Нужен Python 3.8+ (лучше 3.12) на этом компьютере. Сборка занимает несколько минут, интернет нужен, если пакеты ещё не установлены.</p>{% endif %}
    {% else %}<p class="mute">Файл обновления не найден. Положите новый app.py в папку <span class="path">{{ base_dir }}/update</span> и обновите страницу: программа найдёт его сама.</p>{% endif %}
  {% endif %}
  {% if done %}<div class="alert soon">Обновление установлено. Программа перезапустится через пару секунд. Данные и файлы заказов не затронуты.</div>
  {% else %}
    {% if src %}<p class="mute">Источник: {{ src }}</p><form method="post" action="{{ url_for('update_check') }}"><button>Проверить обновления</button></form>
    {% else %}<p class="mute">Источник обновлений не задан: добавьте строку UPDATE_SOURCE=адрес или папка в config.txt. Обновить можно и из файла справа.</p>{% endif %}
    {% if info %}{% if info.newer %}<div class="alert soon" style="margin-top:12px">Доступна версия <b>{{ info.version }}</b>{% if info.channel == 'beta' %} <span class="st">бета</span>{% endif %}. {{ info.notes }}</div>
      <form method="post" action="{{ url_for('update_install') }}" onsubmit="return confirm('Установить обновление и перезапустить программу?')"><button>Скачать и установить</button></form>
    {% elif info.blocked_channel %}<p style="margin-top:12px">Доступна бета-версия <b>{{ info.version }}</b>. {{ info.notes }}</p><p class="mute">Она выходит для канала «бета». Включите его ниже, если хотите ставить её раньше остальных.</p>
    {% else %}<p style="margin-top:12px">У вас последняя версия ({{ info.version }}).</p>{% endif %}{% endif %}
    {% if last_info and last_info.notes %}<div class="box" style="margin-top:12px;box-shadow:none"><h2>Что нового в версии {{ last_info.version }}</h2><p style="margin:0">{{ last_info.notes }}</p></div>{% endif %}
    <form method="post" action="{{ url_for('update_channel_set') }}" style="margin-top:12px"><h2>Канал обновлений</h2>
      <label class="chk"><input type="radio" name="channel" value="stable" {{ 'checked' if channel != 'beta' }}> Стабильный — только проверенные версии</label>
      <label class="chk"><input type="radio" name="channel" value="beta" {{ 'checked' if channel == 'beta' }}> Бета — новые версии раньше, возможны недоработки</label>
      <button style="margin-top:8px">Сохранить канал</button><p class="mute">Сейчас: <b>{{ 'бета' if channel == 'beta' else 'стабильный' }}</b>.</p></form>
  {% endif %}</div>
  <form class="box" method="post" action="{{ url_for('update_auto') }}"><h2>Автообновление</h2>
    <p class="mute">Подходит установленной копии. Ночью (2–5 часов) программа сама поставит новую версию и перезапустится. Перед этим она делает снимок базы. Если новая версия не запустится, сторож вернёт прошлую.</p>
    <label class="chk"><input type="checkbox" name="auto" value="1" {{ 'checked' if auto }}> Ставить обновления сам</label>
    <button>Сохранить</button></form>
  <form class="box" method="post" action="{{ url_for('update_upload') }}" enctype="multipart/form-data" onsubmit="return confirm('Установить обновление из файла и перезапустить программу?')">
    <h2>Обновить из файла</h2><p class="mute">Выберите файл {{ 'OrdersPanel.exe' if mode == 'exe' else 'app.py' }} новой версии и файл version.json из той же папки обновления: по нему проверяются контрольная сумма и версия. Ставьте обновления только из надёжных источников. Копия текущей версии сохранится в папке backup.</p>
    <label>Файл новой версии — {{ 'OrdersPanel.exe' if mode == 'exe' else 'app.py' }}</label>
    <input type="file" class="photo-file" name="file" accept="{{ '.exe' if mode == 'exe' else '.py' }}" required>
    <label>Файл version.json (из той же папки)</label>
    <input type="file" class="photo-file" name="meta" accept=".json,application/json" required><button>Установить</button></form>
  <div class="box"><h2>Перенос на другой компьютер</h2>
    <p class="mute">Пакет: программа, пустой config.txt и инструкция. Заказы и файлы копируются отдельно из папки данных.</p>
    <form method="get" action="{{ url_for('portable_zip') }}"><button>⬇ Скачать пакет</button></form></div></div>

{% elif view == 'clients' %}
<div class="tabs"><a class="tab {{ 'on' if not reg and not sleep }}" href="{{ url_for('clients') }}">Все клиенты</a><a class="tab {{ 'on' if reg }}" href="{{ url_for('clients', regular=1) }}">★ Постоянные клиенты</a><a class="tab {{ 'on' if sleep }}" href="{{ url_for('clients', sleep=60) }}">😴 Спящие (60+ дн.)</a></div>
<div class="grid">
  <div class="box wrap">
    <form method="get" class="row" style="margin-bottom:10px"><input name="q" value="{{ q }}" placeholder="Поиск по имени, телефону, e-mail"><select name="sleep" aria-label="Спящие клиенты"><option value="">Все клиенты</option>{% for d in (30, 60, 90, 180) %}<option value="{{ d }}" {{ 'selected' if sleep == d }}>Спящие {{ d }}+ дн.</option>{% endfor %}</select>{% if reg %}<input type="hidden" name="regular" value="1">{% endif %}<button style="flex:none">Найти</button></form>
    {% if rows %}<table><tr><th></th><th>Клиент</th><th>Контакты</th><th>Заказов</th><th>Последний заказ</th></tr>
    {% for r in rows %}<tr><td>{{ cphoto(r) }}</td>
      <td><a href="{{ url_for('client', cid=r.id) }}"><b>{{ r.name }}</b></a>{% if r.regular %} <span class="st star">★</span>{% endif %}</td>
      <td class="mute">{{ r.phone or '' }}<br>{{ r.email or '' }}{% if r.telegram %}<br>TG: {{ r.telegram }}{% endif %}{% if r.whatsapp %}<br>WA: {{ r.whatsapp }}{% endif %}</td><td>{{ r.n }}</td>
      <td class="mute">{{ r.last_date|ru_date if r.last_date else '—' }}{% if r.idle_days is not none %} · {{ r.idle_days }} дн.{% endif %}{% if r.next_contact %}<br>📞 {{ r.next_contact|ru_date }}{% endif %}</td></tr>{% endfor %}</table>
    {% if pages > 1 %}<div class="pager"><a class="tab {{ 'off' if page <= 1 }}" href="{{ url_for('clients', regular=1 if reg else None, sleep=sleep or None, q=q or None, page=page - 1) if page > 1 else '#' }}">←</a><span class="mute">Страница {{ page }} из {{ pages }}</span><a class="tab {{ 'off' if page >= pages }}" href="{{ url_for('clients', regular=1 if reg else None, sleep=sleep or None, q=q or None, page=page + 1) if page < pages else '#' }}">→</a><span class="mute">по {{ per }} на странице</span></div>{% endif %}
    {% else %}{{ emptybox('Спящих клиентов нет — все недавно заказывали.' if sleep else ('Постоянных клиентов пока нет. Отметьте клиента в его карточке.' if reg else 'Клиентов пока нет.')) }}{% endif %}
  </div>
  <form class="box" id="newclient" method="post" action="{{ url_for('client_add') }}" enctype="multipart/form-data"><h2>Новый клиент</h2>
    <label>Имя / компания</label><input name="name" required><label>Телефон</label><input name="phone">
    <label>E-mail</label><input name="email">
    <label>Telegram (@ник или номер)</label><input name="telegram" placeholder="@username"><label>WhatsApp (номер)</label><input name="whatsapp" placeholder="+90 555 000 00 00"><label>Заметки</label><textarea name="notes" rows="3"></textarea>
    <label>Фото клиента</label><input type="file" class="photo-file" name="photo" accept="image/*" capture="environment">
    <label class="chk"><input type="checkbox" name="regular"> Постоянный клиент</label><button>Добавить</button></form>
</div>

{% elif view == 'client' %}
<p><a href="{{ url_for('clients') }}">← Клиенты</a></p>
{% if follow_due %}<div class="alert soon">📞 Пора связаться с клиентом: следующий контакт был {{ c.next_contact|ru_date }}.</div>{% endif %}
<div class="kpi" style="margin-bottom:16px">
  <div><span>Заказов</span><b>{{ stats.count }}</b></div>
  <div><span>Сумма</span><b>{{ stats.amount|money }}</b></div>
  <div><span>Оплачено</span><b>{{ stats.paid|money }}</b></div>
  <div><span>Долг</span><b style="color:{{ 'var(--warn)' if stats.debt > 0 else 'inherit' }}">{{ stats.debt|money }}</b></div>
  <div><span>Средний чек</span><b>{{ stats.avg|money }}</b></div>
  <div><span>Последний заказ</span><b style="font-size:13px">{{ stats.last or '—' }}</b></div>
  <div><span>LTV (оплачено)</span><b>{{ ltv|money }}</b></div>
  <div><span>Клиент</span><b style="font-size:13px">{{ 'повторный' if repeat else 'первый заказ' }}</b></div>
  <div><span>Дней с последнего заказа</span><b>{{ stats.days }}</b></div>
  <div><span>Следующий контакт</span><b style="font-size:13px;color:{{ 'var(--warn)' if follow_due else 'inherit' }}">{{ c.next_contact|ru_date if c.next_contact else '—' }}</b></div>
</div>
<div class="grid">
  <div class="box wrap"><h2>Заказы клиента</h2>
    {% if orders %}<table><tr><th>№</th><th>Заказ</th><th>Срок</th><th>Статус</th></tr>
    {% for o in orders %}<tr><td>{{ o.id }}</td><td><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a>{% if o.archived %} <span class="st">📦 архив</span>{% endif %}</td><td>{{ o.deadline|ru_date }}</td><td><span class="st st-{{ o.status }}">{{ o.status }}</span></td></tr>{% endfor %}</table>
    {% else %}{{ emptybox('Заказов пока нет.') }}{% endif %}</div>
  <div>
    <form class="box" method="post" action="{{ url_for('client_edit', cid=c.id) }}" enctype="multipart/form-data"><h2>Клиент №{{ c.id }}</h2>
      {{ cphoto(c, 'ph') }}{% if c.photo %}<label class="chk"><input type="checkbox" name="remove_photo"> Удалить фото</label>{% endif %}
      <label>{{ 'Заменить фото' if c.photo else 'Фото клиента' }}</label><input type="file" class="photo-file" name="photo" accept="image/*" capture="environment">
      <label>Имя / компания</label><input name="name" value="{{ c.name }}" required><label>Телефон</label><input name="phone" value="{{ c.phone or '' }}">
      <label>E-mail</label><input name="email" value="{{ c.email or '' }}">
      <label>Telegram (@ник или номер)</label><input name="telegram" value="{{ c.telegram or '' }}"><label>WhatsApp (номер)</label><input name="whatsapp" value="{{ c.whatsapp or '' }}">
      <label>Адрес</label><input name="address" value="{{ c.address or '' }}">
      <div class="row"><div><label>День рождения</label><input type="date" name="birthday" value="{{ c.birthday or '' }}"></div>
        <div><label>Следующий контакт</label><input type="date" name="next_contact" value="{{ c.next_contact or '' }}"></div></div>
      <label>Заметки</label><textarea name="notes" rows="4">{{ c.notes or '' }}</textarea>
      <label class="chk"><input type="checkbox" name="regular" {{ 'checked' if c.regular }}> ★ Постоянный клиент</label>
      <button>Сохранить</button><p class="mute">Добавлен {{ c.created }}</p></form>
    <div class="box" style="margin-top:16px"><h2>Личный кабинет клиента</h2>
      <p class="mute">Программа для клиента: телефон и компьютер. Клиент видит свои заказы, оплату, сообщения и только готовые работы.</p>
      {% if portal_state == 'expired' %}<p class="mute" style="color:var(--warn)">Срок последней ссылки истёк. Нажмите «Обновить ссылку» и отправьте клиенту новую.</p>{% endif %}
      {% if portal_url %}<input id="portalUrlInput" value="{{ portal_url }}" readonly onclick="this.select()" style="font-size:12px">
      <div style="margin:8px 0"><button type="button" class="ghost" onclick="var b=this,i=document.getElementById('portalUrlInput');i.select();var ok=function(){b.textContent='Скопировано'};if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(i.value).then(ok,function(){document.execCommand('copy');ok()})}else{document.execCommand('copy');ok()}">Скопировать ссылку</button></div>
      <div style="margin:8px 0"><img src="{{ url_for('client_portal_qr', cid=c.id) }}" alt="QR-код ссылки кабинета" width="150" height="150" style="border:1px solid var(--line,#e2e8f0);border-radius:8px;padding:6px;background:#fff"></div>
      <p class="mute">Отправьте клиенту ссылку в мессенджере или дайте отсканировать QR-код с телефона. На телефоне клиент может нажать «Установить на телефон» и пользоваться кабинетом как приложением.</p>{% endif %}
      {% if portal_url %}<div style="margin:10px 0;display:flex;gap:6px;flex-wrap:wrap">
        <a class="ghost" style="display:inline-block;padding:6px 10px;border:1px solid var(--line);border-radius:8px;text-decoration:none" target="_blank" rel="noopener" href="https://t.me/share/url?url={{ portal_url|urlencode }}&text={{ ('Личный кабинет — ' ~ (c.name or ''))|urlencode }}">✈ Отправить в Telegram</a>
        <a class="ghost" style="display:inline-block;padding:6px 10px;border:1px solid var(--line);border-radius:8px;text-decoration:none" target="_blank" rel="noopener" href="https://wa.me/{% if c.whatsapp %}{{ c.whatsapp|replace('+','')|replace(' ','')|replace('-','') }}{% endif %}?text={{ ((c.name or '') ~ ', ваш личный кабинет: ' ~ portal_url)|urlencode }}">🟢 WhatsApp</a>
        <a class="ghost" style="display:inline-block;padding:6px 10px;border:1px solid var(--line);border-radius:8px;text-decoration:none" href="sms:{% if c.phone %}{{ c.phone }}{% endif %}?body={{ ((c.name or '') ~ ', ваш личный кабинет: ' ~ portal_url)|urlencode }}">✉ SMS</a>
      </div>{% endif %}
      <div style="margin:12px 0;padding:10px;border:1px solid var(--line);border-radius:8px">
        <p class="mute" style="margin:0 0 4px">Постоянный код входа (не истекает): <b style="font-size:16px;letter-spacing:1px">{{ portal_code }}</b></p>
        <p class="mute" style="margin:0">Клиент открывает <b>адрес программы + /c</b> и вводит код. Код можно передать в письме или мессенджере вместо ссылки.</p>
        <form method="post" action="{{ url_for('client_portal_code', cid=c.id) }}" style="margin-top:6px" onsubmit="return confirm('Выпустить новый код? Старый код перестанет работать.')"><button class="ghost" style="color:var(--ink)">Новый код входа</button></form>
      </div>
      <div style="margin:12px 0">
        <p class="mute" style="margin:0 0 4px">Сотрудники клиента (свой код входа, те же заказы):</p>
        {% if portal_users %}<table>{% for u in portal_users %}<tr><td>{{ u.name }}</td><td class="mute">{{ u.role or '—' }}</td><td><b>{{ u.code }}</b></td><td><form method="post" action="{{ url_for('client_portal_user_delete', cid=c.id, uid=u.id) }}" onsubmit="return confirm('Закрыть доступ сотрудника?')"><button class="ghost" style="margin:0">✕</button></form></td></tr>{% endfor %}</table>{% endif %}
        <form method="post" action="{{ url_for('client_portal_user_add', cid=c.id) }}" class="row" style="margin-top:6px"><input name="name" placeholder="Имя сотрудника" required><input name="role" placeholder="Должность"><button class="ghost" style="color:var(--ink);flex:none">Добавить доступ</button></form>
      </div>
      {% if portal_stats %}<p class="mute" style="margin:8px 0 0">Открытий кабинета: {{ portal_stats.opens }} (за 30 дней: {{ portal_stats.opens30 }}){% if portal_stats.last %} · последнее действие: {{ portal_stats.last }}{% endif %}{% if portal_stats.pending %} · ждут одобрения работ: {{ portal_stats.pending }}{% if portal_stats.oldest %} (самая старая {{ portal_stats.oldest }} дн.){% endif %}{% endif %}</p>{% endif %}
      <form method="post" action="{{ url_for('client_portal_create', cid=c.id) }}"><button class="ghost" style="color:var(--ink)">{{ 'Показать ссылку' if portal_state == 'none' else ('Обновить ссылку' if portal_state == 'expired' else 'Обновить ссылку') }}</button></form></div>
    <form method="post" action="{{ url_for('client_delete', cid=c.id) }}" onsubmit="return confirm('Удалить клиента?')"><button class="ghost">Удалить клиента</button></form>
    {% if merge_targets %}<form method="post" action="{{ url_for('client_merge', cid=c.id) }}" onsubmit="return confirm('Объединить клиентов? Эта карточка будет удалена, заказы и письма перейдут к выбранному клиенту.')">
      <h2>Объединить дубль</h2>
      <label>Перенести всё к клиенту</label>
      <select name="target" required><option value="">— выберите клиента —</option>{% for t in merge_targets %}<option value="{{ t.id }}">{{ t.name }}{% if t.phone %} · {{ t.phone }}{% endif %}</option>{% endfor %}</select>
      <button class="ghost" style="margin-top:8px">Объединить</button>
      <p class="mute">Заказы, письма, шаблоны и контакты перейдут к выбранному клиенту. Эта карточка удалится.</p></form>{% endif %}
  </div>
</div>
<div class="box" style="margin-top:16px"><h2>История клиента</h2>
  <form method="get" action="{{ url_for('reconcile_pdf', cid=c.id) }}" class="row" style="align-items:end;margin-bottom:10px">
    <div><label>Акт сверки с</label><input type="date" name="from" value="{{ rec_from }}"></div>
    <button style="margin:0;flex:none">Скачать акт сверки (PDF)</button></form>
  {% if timeline %}<table><tr><th>Когда</th><th>Событие</th></tr>
  {% for at, text, url in timeline %}<tr><td class="mute" style="white-space:nowrap">{{ at[:16] }}</td><td>{% if url %}<a href="{{ url }}">{{ text }}</a>{% else %}{{ text }}{% endif %}</td></tr>{% endfor %}
  </table>{% else %}{{ emptybox('Событий пока нет.') }}{% endif %}</div>

{% elif view == 'index' %}
{% if remote_upd %}<div class="alert soon" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;border-left:4px solid var(--soon)">⬆ <span>Доступно обновление программы: версия <b>{{ remote_upd.version }}</b>{% if remote_upd.notes %} — {{ remote_upd.notes }}{% endif %}</span><a href="{{ url_for('update_page') }}" style="font-weight:600;white-space:nowrap">Обновить →</a></div>{% endif %}
{% if upd and not (remote_upd and remote_upd.version == upd.version) %}<div class="alert soon">Найдено обновление программы: версия <b>{{ upd.version }}</b>. <a href="{{ url_for('update_page') }}">Установить</a></div>{% endif %}
{% if arch and arch.n %}<div class="alert soon">Скоро в архив: заказов — <b>{{ arch.n }}</b>. <a href="{{ url_for('archive_page', tab='soon') }}">Посмотреть</a></div>{% endif %}
{% if alerts %}<details class="alerts">
  <summary>Сроки: <b>{{ alerts|length }}</b>{% if late_n %} · <a class="alnk late-t" href="{{ index_url(due='late') }}" onclick="event.preventDefault();event.stopPropagation();location.href=this.href">просрочено {{ late_n }}</a>{% endif %}{% if alerts|length > late_n %} · <a class="alnk" href="{{ index_url(due='soon') }}" onclick="event.preventDefault();event.stopPropagation();location.href=this.href">скоро {{ alerts|length - late_n }}</a>{% endif %}</summary>
  {% for o, d in alerts %}<div class="alert {{ d[0] }}"><a href="{{ url_for('order', oid=o.id) }}">№{{ o.id }} {{ o.title }}</a> — {{ d[1] }}</div>{% endfor %}
</details>{% endif %}
<div class="tabs">
  <a class="tab {{ 'on' if not status }}" href="{{ index_url(status='') }}">Все<b>{{ total }}</b></a>
  {% for s in statuses %}<a class="tab {{ 'on' if status == s }}" href="{{ index_url(status=s) }}">{{ s }}<b>{{ counts.get(s, 0) }}</b></a>{% endfor %}
  {% if user.role in ('manager', 'owner') %}<button type="button" class="newbtn" onclick="document.getElementById('newdlg').showModal()">+ Новый заказ</button>{% endif %}
</div>
{% if user.role in ('manager', 'owner') %}<button type="button" class="fab fab-index" onclick="document.getElementById('newdlg').showModal()" aria-label="Новый заказ" title="Новый заказ">+</button>{% endif %}
<div class="grid one">
  <div class="box ovbox">
    {% set af = (1 if ex else 0) + (1 if due else 0) + (1 if client else 0) + (1 if hasf else 0) + (1 if tag else 0) + (1 if sort != 'new' else 0) + (1 if group else 0) %}
    <form method="get" class="filters" id="filters">
      {% if status %}<input type="hidden" name="status" value="{{ status }}">{% endif %}
      <input type="search" name="q" value="{{ q }}" placeholder="Поиск: №, название, описание, клиент, телефон">
      <button type="button" class="fbtn" id="fopen" aria-expanded="false" aria-controls="fmore">Фильтры<span class="fcnt" id="fcnt">{{ af if af else '' }}</span></button>
      <div class="fmore" id="fmore">
      <input name="tag" value="{{ tag }}" placeholder="Тег" aria-label="Тег" style="max-width:130px">
      {% if user.role in ('manager', 'owner') %}<select name="exec" aria-label="Исполнитель"><option value="">Все исполнители</option>
        <option value="none" {{ 'selected' if ex == 'none' }}>Без исполнителя</option>
        {% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if ex == e.id|string }}>{{ e.full_name }}</option>{% endfor %}</select>
      <select name="due" aria-label="Срок"><option value="">Любой срок</option>
        <option value="late" {{ 'selected' if due == 'late' }}>Просроченные</option>
        <option value="soon" {{ 'selected' if due == 'soon' }}>Срок ≤ {{ SOON_DAYS }} дн.</option>
        <option value="week" {{ 'selected' if due == 'week' }}>Срок до 7 дней</option>
        <option value="none" {{ 'selected' if due == 'none' }}>Без срока</option></select>{% endif %}
      {% if user.role in ('manager', 'owner') %}<select name="client" aria-label="Клиент"><option value="">Все клиенты</option>
        {% for c in cls %}<option value="{{ c.id }}" {{ 'selected' if client == c.id|string }}>{{ c.name }}</option>{% endfor %}</select>
      <select name="has" aria-label="Файлы"><option value="">Любые файлы</option>
        <option value="none" {{ 'selected' if hasf == 'none' }}>Без файлов</option>
        <option value="any" {{ 'selected' if hasf == 'any' }}>С файлами</option>
        <option value="material" {{ 'selected' if hasf == 'material' }}>Есть материалы</option>
        <option value="result" {{ 'selected' if hasf == 'result' }}>Есть результаты</option>
        <option value="portfolio" {{ 'selected' if hasf == 'portfolio' }}>Есть портфолио</option>
        <option value="source" {{ 'selected' if hasf == 'source' }}>Есть исходники</option></select>{% endif %}
      <select name="sort" aria-label="Сортировка"><option value="new" {{ 'selected' if sort == 'new' }}>Новые сверху</option>
        <option value="old" {{ 'selected' if sort == 'old' }}>Старые сверху</option>
        <option value="deadline" {{ 'selected' if sort == 'deadline' }}>По сроку</option>
        <option value="status" {{ 'selected' if sort == 'status' }}>По статусу</option></select>
      <label class="chk grp"><input type="checkbox" name="group" value="1" {{ 'checked' if group }}> По клиенту</label>
      <button>Найти</button>
      {% if q or ex or due or client or hasf or tag or sort != 'new' or group %}<a href="{{ url_for('index', status=status or None) }}">Сбросить</a>{% endif %}
      </div>
    </form>
    {% if af %}<div class="fchips">
      {% if q %}<a class="fchip" href="{{ index_url(q='') }}" title="Убрать поиск">Поиск: {{ q[:24] }}{{ '…' if q|length > 24 }} <b>✕</b></a>{% endif %}
      {% if tag %}<a class="fchip" href="{{ index_url(tag='') }}" title="Убрать фильтр по тегу">Тег: #{{ tag }} <b>✕</b></a>{% endif %}
      {% if ex %}{% set exn = namespace(v='Без исполнителя') %}{% for e in execs %}{% if e.id|string == ex %}{% set exn.v = e.full_name %}{% endif %}{% endfor %}<a class="fchip" href="{{ index_url(exec='') }}" title="Убрать фильтр по исполнителю">Исполнитель: {{ exn.v }} <b>✕</b></a>{% endif %}
      {% if due %}{% set duel = {'late':'Просроченные','soon':'Срок ≤ ' ~ SOON_DAYS ~ ' дн.','week':'Срок до 7 дней','none':'Без срока'} %}<a class="fchip" href="{{ index_url(due='') }}" title="Убрать фильтр по сроку">Срок: {{ duel.get(due, due) }} <b>✕</b></a>{% endif %}
      {% if client %}{% set cln = namespace(v='Клиент') %}{% for c in cls %}{% if c.id|string == client %}{% set cln.v = c.name %}{% endif %}{% endfor %}<a class="fchip" href="{{ index_url(client='') }}" title="Убрать фильтр по клиенту">Клиент: {{ cln.v }} <b>✕</b></a>{% endif %}
      {% if hasf %}{% set hasl = {'none':'Без файлов','any':'С файлами','material':'Есть материалы','result':'Есть результаты','portfolio':'Есть портфолио','source':'Есть исходники'} %}<a class="fchip" href="{{ index_url(has='') }}" title="Убрать фильтр по файлам">Файлы: {{ hasl.get(hasf, hasf) }} <b>✕</b></a>{% endif %}
      {% if sort != 'new' %}{% set sortl = {'old':'Старые сверху','deadline':'По сроку','status':'По статусу'} %}<a class="fchip" href="{{ index_url(sort='new') }}" title="Убрать сортировку">Сортировка: {{ sortl.get(sort, sort) }} <b>✕</b></a>{% endif %}
      {% if group %}<a class="fchip" href="{{ index_url(group='') }}" title="Убрать группировку">По клиенту <b>✕</b></a>{% endif %}
    </div>{% endif %}
    <div class="savedf">
      {% for f in filters %}<span class="chip"><a href="{{ url_for('index') }}?{{ f.query }}" title="{{ f.query }}">{{ f.name }}</a><form method="post" action="{{ url_for('filter_delete', fid=f.id) }}"><button class="x" title="Удалить фильтр">✕</button></form></span>{% endfor %}
      {% if q or ex or due or client or hasf or tag or status %}<form method="post" action="{{ url_for('filter_save') }}" class="savef"><input type="hidden" name="query" value="{{ saved_query }}"><input name="name" placeholder="Название фильтра" required><button class="ghost" style="color:var(--ink)">★ Сохранить фильтр</button></form>{% endif %}
    </div>
    {% if q or ex or due or client or hasf or tag %}<p class="mute">Найдено: {{ orders|length }} из {{ total }}</p>{% endif %}
    {% if orders and user.role in ('manager', 'owner') %}<form id="bulkorders" method="post" action="{{ url_for('orders_bulk') }}" class="bulkbar2" hidden>
      <b>Выбрано: <span id="bulkcnt">0</span></b>
      <select name="status" aria-label="Новый статус"><option value="">Статус…</option>{% for s in statuses %}<option>{{ s }}</option>{% endfor %}</select>
      <button name="action" value="status">Применить статус</button>
      <select name="assignee" aria-label="Исполнитель"><option value="">Исполнитель…</option>{% for e in execs %}<option value="{{ e.id }}">{{ e.full_name }}</option>{% endfor %}</select>
      <button name="action" value="assign">Назначить</button>
      <input type="date" name="new_deadline" aria-label="Новый срок заказа">
      <button name="action" value="deadline">Указать срок</button>
      <button name="action" value="archive" class="ghost" style="color:var(--warn)" onclick="return confirm('Отправить выбранные заказы в архив?')">В архив</button>
      <button type="button" onclick="var ids=[].map.call(document.querySelectorAll('.osel:checked'),function(c){return c.value}).join(',');if(!ids){alert('Выберите заказы');return;}window.open('/orders/print?ids='+encodeURIComponent(ids),'_blank')">🖨 Печать</button>
    </form>{% endif %}
    {% if orders %}<table class="tbl-orders"><tr>{% if user.role in ('manager', 'owner') %}<th><input type="checkbox" aria-label="Выбрать все" onclick="document.querySelectorAll('.osel').forEach(function(c){c.checked=this.checked},this);if(window.updBulk)updBulk()"></th>{% endif %}<th>№</th><th>Заказ</th><th>Исполнитель</th><th>Срок</th><th>Статус</th><th>Файлы<br><span class="mute">мат./гот./исх.</span></th><th>Задачи</th><th>Портфолио</th></tr>
    {% set ns = namespace(prev=None) %}
    {% for o in orders %}{% set _cname = (cmap.get(o.client_id).name if cmap.get(o.client_id) else (o.client or 'Клиент не указан')) %}{% if group and _cname != ns.prev %}<tr class="client-group"><td colspan="9"><b>{{ _cname }}</b> <span class="mute">· {{ client_counts.get(_cname.lower(), 0) }} заказ(ов)</span></td></tr>{% set ns.prev = _cname %}{% endif %}{% set d = due_info(o) %}<tr data-href="{{ url_for('order', oid=o.id) }}">
      {% if user.role in ('manager', 'owner') %}<td><input type="checkbox" class="osel" form="bulkorders" name="ids" value="{{ o.id }}" aria-label="Выбрать заказ №{{ o.id }}" onclick="event.stopPropagation();event.stopImmediatePropagation()" onchange="event.stopPropagation();if(window.updBulk)updBulk()"></td>{% endif %}
      <td>{{ o.id }}</td>
      <td><div class="who">{{ avatar(cmap.get(o.client_id)) }}<div class="who-t"><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a>{% if o.tags %}{% for t in o.tags.split(',') %}{% if t %} <a class="tagchip" href="{{ url_for('index', tag=t) }}">#{{ t }}</a>{% endif %}{% endfor %}{% endif %}<span class="mute who-cl">{{ '★ ' if regs.get(o.client_id) }}{% if cmap.get(o.client_id) and not o.archived %}<a href="{{ url_for('client', cid=o.client_id) }}" title="Карточка клиента">{{ o.client }}</a>{% if cmap[o.client_id].phone %} · {{ cmap[o.client_id].phone }}{% endif %}{% else %}{{ o.client or 'Клиент не указан' }}{% endif %}</span></div></div></td>
      <td>{{ names.get(o.assignee_id) or '—' }}</td>
      <td>{{ o.deadline|ru_date }}{% if d %}<span class="due {{ d[0] }}">{{ d[1] }}</span>{% endif %}</td>
      <td>{% if user.role != 'viewer' and (user.role in ('manager', 'owner') or o.status != 'Выполнен') %}<form class="stform" method="post" action="{{ url_for('set_status', oid=o.id) }}">
          <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
          <select name="status" class="st st-{{ o.status }} stsel" aria-label="Сменить статус заказа №{{ o.id }}" onchange="this.form.submit()">
            {% if o.status not in my_statuses %}<option value="" selected disabled>{{ o.status }}</option>{% endif %}
            {% for s in my_statuses %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select>
          <noscript><button title="Применить">✓</button></noscript></form>{% else %}<span class="st st-{{ o.status }}">{{ o.status }}</span>{% endif %}</td>
      {% set mat, res, port, src = nfiles.get(o.id) or (0, 0, 0, 0) %}<td class="nf">
        {% if mat %}<a href="{{ url_for('order', oid=o.id) }}#sec-material" title="Материалы заказа">{{ mat }} мат.</a>{% endif %}
        {% if res %}<a href="{{ url_for('order', oid=o.id) }}#sec-result" title="Выполненные работы">{{ res }} гот.</a>{% endif %}
        {% if src %}<a href="{{ url_for('order', oid=o.id) }}#sec-source" title="Исходники для портфолио">{{ src }} исх.</a>{% endif %}</td>
      {% set tc = tcounts.get(o.id) %}<td>{% if tc %}<a href="{{ url_for('order', oid=o.id) }}#sec-tasks" title="Задачи заказа">{{ tc[0] }}/{{ tc[1] }}</a>{% endif %}</td>
      <td>{% if port %}<a class="pfc ok" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Портфолио заказа">✔ {{ port }}</a>{% elif o.status == 'Выполнен' %}<a class="pfc no" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Заказ выполнен, портфолио не загружено">✖ нет</a>{% endif %}</td></tr>    {% endfor %}</table>
    {% if orders %}<div class="ocards" aria-label="Заказы">{% set nc = namespace(prev=None) %}{% for o in orders %}{% set _cname = (cmap.get(o.client_id).name if cmap.get(o.client_id) else (o.client or 'Клиент не указан')) %}{% if group and _cname != nc.prev %}<div class="ocard-grp"><b>{{ _cname }}</b> · {{ client_counts.get(_cname.lower(), 0) }} заказ(ов)</div>{% set nc.prev = _cname %}{% endif %}{% set d = due_info(o) %}{% set mat, res, port, src = nfiles.get(o.id) or (0, 0, 0, 0) %}{% set tc = tcounts.get(o.id) %}
      <div class="ocard" data-ohref="{{ url_for('order', oid=o.id) }}">
        {% if user.role in ('manager', 'owner') %}<input type="checkbox" class="osel" form="bulkorders" name="ids" value="{{ o.id }}" aria-label="Выбрать заказ №{{ o.id }}">{% endif %}
        <div class="oc-main">
          <div class="oc-top"><span>№{{ o.id }}</span><span class="st st-{{ o.status }}">{{ o.status }}</span>{% if names.get(o.assignee_id) %}<span>{{ names[o.assignee_id] }}</span>{% endif %}</div>
          <a class="oc-title" href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a>{% if o.tags %}<div>{% for t in o.tags.split(',') %}{% if t %}<a class="tagchip" href="{{ url_for('index', tag=t) }}">#{{ t }}</a>{% endif %}{% endfor %}</div>{% endif %}
          <div class="oc-meta">{{ '★ ' if regs.get(o.client_id) }}{% if cmap.get(o.client_id) and not o.archived %}<a href="{{ url_for('client', cid=o.client_id) }}">{{ o.client }}</a>{% if cmap[o.client_id].phone %} · {{ cmap[o.client_id].phone }}{% endif %}{% else %}{{ o.client or 'Клиент не указан' }}{% endif %}</div>
          <div class="oc-foot"><span class="mute">{{ o.deadline|ru_date }}{% if d %} · <span class="due {{ d[0] }}" style="display:inline">{{ d[1] }}</span>{% endif %}</span>
            <span class="oc-ic">{% if mat or res or src %}<a href="{{ url_for('order', oid=o.id) }}#sec-material" title="Файлы">📎 {{ mat + res + src }}</a>{% endif %}{% if tc %}<a href="{{ url_for('order', oid=o.id) }}#sec-tasks" title="Задачи">{{ tc[0] }}/{{ tc[1] }} задач</a>{% endif %}{% if port %}<a href="{{ url_for('order', oid=o.id) }}#portfolio" title="Портфолио">✔ {{ port }}</a>{% endif %}</span></div>
        </div>
      </div>{% endfor %}</div>{% endif %}
    {% if pages > 1 %}<div class="pager"><a class="tab {{ 'off' if page <= 1 }}" href="{{ purl(page - 1) if page > 1 else '#' }}">←</a><span class="mute">Страница {{ page }} из {{ pages }}</span><a class="tab {{ 'off' if page >= pages }}" href="{{ purl(page + 1) if page < pages else '#' }}">→</a><span class="mute">по {{ per }} на странице</span></div>{% endif %}
    {% else %}{{ emptybox('Заказов нет. Создайте первый кнопкой «+ Новый заказ».' if user.role in ('manager', 'owner') else 'Вам пока не назначены заказы.') }}{% endif %}
  </div>
</div>
{% if user.role in ('manager', 'owner') %}
<dialog id="newdlg" class="dlg">
  <form method="post" action="{{ url_for('new') }}" enctype="multipart/form-data">
    <div class="dlg-h"><h2>Новый заказ</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()" aria-label="Закрыть">✕</button></div>
    <label>Название</label><input name="title" required value="{{ draft.get('title','') }}"><label>Клиент</label><select name="client_id" id="clientSel"><option value="">— не выбран / новый —</option>{% for c in cls %}{% set lo = last_orders.get(c.id) %}<option value="{{ c.id }}" {{ 'selected' if draft.get('client_id')|string == c.id|string }} data-href="{{ url_for('client', cid=c.id) }}" data-phone="{{ c.phone or '' }}" data-regular="{{ 1 if c.regular else 0 }}" data-title="{{ (lo['title'] if lo else '')|e }}" data-desc="{{ (lo['description'] if lo else '')|e }}" data-deadline="{{ (lo['deadline'] if lo else '')|e }}" data-assignee="{{ (lo['assignee_id'] if lo else '')|e }}" data-source="{{ (lo['source'] if lo else '')|e }}">{{ '★ ' if c.regular }}{{ c.name }}</option>{% endfor %}</select>
    <div id="clientInfo" class="client-info">
      <div id="clientInfoText"></div>
      <a id="clientLink" href="#" target="_blank">Открыть карточку клиента →</a>
    </div>
    <div id="newClientBlock">
    <label>Или новый клиент</label><input name="new_client" placeholder="Имя / компания" value="{{ draft.get('new_client','') }}"><input name="new_phone" placeholder="Телефон" style="margin-top:6px" value="{{ draft.get('new_phone','') }}">
    <label>Фото нового клиента</label><input type="file" class="photo-file" name="new_photo" accept="image/*" capture="environment">
    <label class="chk"><input type="checkbox" name="new_regular" {{ 'checked' if draft.get('new_regular') }}> Постоянный клиент</label>
    </div>
    <label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if draft.get('assignee')|string == e.id|string }}>{{ e.full_name }}</option>{% endfor %}</select>
    <label>Источник заказа</label><select name="source"><option value="">Не указан</option>{% for s in ORDER_SOURCES %}<option {{ 'selected' if draft.get('source') == s }}>{{ s }}</option>{% endfor %}</select>
    <label>Срок сдачи</label><input type="date" name="deadline" value="{{ draft.get('deadline') or new_deadline or '' }}">
    <label>Описание и требования</label><textarea name="description" rows="4">{{ draft.get('description','') }}</textarea>
    <label>Прикрепить файлы (ТЗ, образцы)</label><input type="file" class="photo-file" name="files" multiple><input type="file" class="photo-file" name="files" accept="image/*" capture="environment" aria-label="Снять фото на телефон" style="margin-top:6px">
    <button>Создать заказ</button></form>
<script>
(function(){
  var sel=document.getElementById('clientSel');
  var info=document.getElementById('clientInfo');
  var txt=document.getElementById('clientInfoText');
  var link=document.getElementById('clientLink');
  var blk=document.getElementById('newClientBlock');
  if(!sel) return;
  var form=sel.closest('form');
  function fillIfEmpty(name, val){
    var el=form && form.querySelector('[name="'+name+'"]');
    if(el && !el.value && val) el.value=val;
  }
  function upd(){
    var o=sel.options[sel.selectedIndex];
    if(sel.value){
      var phone=o.getAttribute('data-phone')||'';
      var reg=o.getAttribute('data-regular')==='1';
      txt.textContent=[phone?'Телефон: '+phone:'', reg?'постоянный':''].filter(Boolean).join(' · ');
      link.href=o.getAttribute('data-href')||'#';
      info.style.display=(phone||reg)?'block':'none';
      blk.style.display='none';
      fillIfEmpty('title', o.getAttribute('data-title'));
      fillIfEmpty('description', o.getAttribute('data-desc'));
      fillIfEmpty('deadline', o.getAttribute('data-deadline'));
      fillIfEmpty('assignee', o.getAttribute('data-assignee'));
      fillIfEmpty('source', o.getAttribute('data-source'));
    } else {
      info.style.display='none';
      blk.style.display='block';
    }
  }
  sel.addEventListener('change',upd);
  upd();
})();
</script>
</dialog>
{% if new_open %}<script>document.getElementById('newdlg').showModal()</script>{% endif %}
{% endif %}

{% elif view == 'tasks' %}
<div class="box">
  <h2>Мои задачи <span class="mute">· всего {{ tasks|length }}, открыто {{ open_n }}</span></h2>
  {% if user.role != 'viewer' %}<details class="newtask-box" {% if new_open %}open{% endif %} style="margin-bottom:12px">
    <summary class="tl" style="display:inline-block;cursor:pointer">+ Новая задача</summary>
    <form method="post" action="{{ url_for('task_new') }}" class="row" style="margin-top:8px;align-items:flex-end">
      <div style="flex:2"><label>Заказ</label><select name="order_id" required><option value="">— выберите заказ —</option>{% for o in orders_open %}<option value="{{ o.id }}">№{{ o.id }} {{ o.title }}</option>{% endfor %}</select></div>
      <div style="flex:2"><label>Название</label><input name="title" required placeholder="Что сделать"></div>
      <div><label>Срок</label><input type="date" name="due"></div>
      <div><label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for u in users %}<option value="{{ u.id }}">{{ u.full_name }}</option>{% endfor %}</select></div>
      <button style="margin:0;flex:none">Добавить</button>
    </form>
  </details>{% endif %}
  <form method="get" class="filters">
    <select name="status" aria-label="Статус"><option value="">Все статусы</option>
      {% for s in TASK_STATUSES %}<option value="{{ s }}" {{ 'selected' if status == s }}>{{ s }}</option>{% endfor %}</select>
    <select name="due" aria-label="Срок"><option value="">Любой срок</option>
      <option value="late" {{ 'selected' if due == 'late' }}>Просроченные</option>
      <option value="soon" {{ 'selected' if due == 'soon' }}>Срок ≤ {{ SOON_DAYS }} дн.</option>
      <option value="week" {{ 'selected' if due == 'week' }}>Срок до 7 дней</option>
      <option value="none" {{ 'selected' if due == 'none' }}>Без срока</option></select>
    {% if user.role in ('manager', 'owner') %}<select name="assignee" aria-label="Исполнитель"><option value="">Все исполнители</option>
      <option value="none" {{ 'selected' if assignee == 'none' }}>Без исполнителя</option>
      {% for u in users %}<option value="{{ u.id }}" {{ 'selected' if assignee == u.id|string }}>{{ u.full_name }}</option>{% endfor %}</select>{% endif %}
    <input type="search" name="q" value="{{ q }}" placeholder="Поиск: задача, описание, заказ">
    <button>Найти</button>
    {% if status or due or q or assignee %}<a href="{{ url_for('tasks_page') }}">Сбросить</a>{% endif %}
  </form>
  {% if tasks %}<table><tr><th>Задача</th><th>Заказ</th><th>Исполнитель</th><th>Срок</th><th>Приор.</th><th>Время</th><th>Статус</th><th></th></tr>
  {% for t in tasks %}<tr>
    <td><b>{{ t.title }}</b>{% if t.description %}<br><span class="mute" style="font-size:12px">{{ t.description }}</span>{% endif %}</td>
    <td><a href="{{ url_for('order', oid=t.order_id) }}">№{{ t.order_id }} {{ t.order_title }}</a></td>
    <td>{{ t.assignee_name or '—' }}</td>
    <td>{{ t.due|ru_date }}</td>
    <td>{{ t.priority or 0 }}</td>
    <td style="white-space:nowrap">
      <span class="tasktimer" data-seconds="{{ t.timer_seconds or 0 }}" data-started="{{ t.timer_started or '' }}" style="font-variant-numeric:tabular-nums">{{ (t.timer_seconds or 0)|fmt_time }}</span>
      <form method="post" action="{{ url_for('task_timer_stop' if t.timer_started else 'task_timer_start', tid=t.id) }}" style="display:inline;margin:0">
        <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
        <button type="submit" class="ib" title="{{ 'Остановить' if t.timer_started else 'Запустить' }}">{{ '⏸' if t.timer_started else '▶' }}</button>
      </form>
    </td>
    <td><form class="stform" method="post" action="{{ url_for('task_status', tid=t.id) }}">
      <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
      <select name="status" aria-label="Статус задачи" onchange="this.form.submit()">
        {% for s in TASK_STATUSES %}<option {{ 'selected' if s == t.status }}>{{ s }}</option>{% endfor %}</select>
      <noscript><button>✓</button></noscript></form></td>
    <td style="white-space:nowrap">
      {% if user.role in ('manager', 'owner') or t.created_by == user.id or t.assignee_id == user.id %}
      <button type="button" class="ib" onclick="document.getElementById('edittask{{ t.id }}').showModal()" title="Редактировать">✎</button>
      {% endif %}
      {% if user.role in ('manager', 'owner') or t.created_by == user.id %}
      <form method="post" action="{{ url_for('task_delete', tid=t.id) }}" style="display:inline" onsubmit="return confirm('Удалить задачу?')"><input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}"><button class="ib ghost" title="Удалить">✕</button></form>
      {% endif %}
    </td>
  </tr>
  {% if user.role in ('manager', 'owner') or t.created_by == user.id or t.assignee_id == user.id %}
  <dialog id="edittask{{ t.id }}" class="dlg">
    <form method="post" action="{{ url_for('task_edit', tid=t.id) }}">
      <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
      <div class="dlg-h"><h2>Задача №{{ t.id }}</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()" aria-label="Закрыть">✕</button></div>
      <label>Название</label><input name="title" value="{{ t.title }}" required>
      <label>Описание</label><textarea name="description" rows="3">{{ t.description or '' }}</textarea>
      <label>Исполнитель</label><select name="assignee"><option value="">— не назначен —</option>{% for u in users %}<option value="{{ u.id }}" {{ 'selected' if u.id == t.assignee_id }}>{{ u.full_name }}</option>{% endfor %}</select>
      <label>Срок</label><input type="date" name="due" value="{{ t.due or '' }}">
      <label>Приоритет (0-5)</label><input type="number" name="priority" min="0" max="5" value="{{ t.priority or 0 }}">
      <button>Сохранить</button>
    </form>
  </dialog>
  {% endif %}
  {% endfor %}</table>
  {% else %}<div class="empty">Задач нет.</div>{% endif %}
</div>

{% elif view == 'calendar' %}
{{ cal_html|safe }}
{% elif view == 'dashboard' %}
{{ dash_html|safe }}
{% elif view == 'reports' %}
{{ rep_html|safe }}
{% elif view == 'links' %}
{{ links_html|safe }}
{% elif view == 'integrity' %}
{{ integrity_html|safe }}
{% elif view == 'documents' %}
{{ docs_html|safe }}
{% elif view == 'workload' %}
{{ wl_html|safe }}
{% elif view == 'trash' %}
{{ trash_html|safe }}
{% elif view == 'services' %}
{{ services_html|safe }}
{% elif view == 'quote' %}
{{ quote_html|safe }}
{% elif view == 'today' %}
<div class="tabs"><a class="tab on" href="{{ url_for('today_page') }}">Сроки</a><a class="tab" href="{{ url_for('board_page') }}">Доска</a><a class="tab" href="{{ url_for('calendar_page') }}">Календарь</a></div>
{% set over = orders|selectattr('deadline','lt',today)|list %}
{% set tday = orders|selectattr('deadline','eq',today)|list %}
{% set week = orders|rejectattr('deadline','lt',today)|rejectattr('deadline','gt',soon)|list %}
<div class="kpi" style="margin-bottom:16px">
  <div><span>Просрочено заказов</span><b style="color:var(--warn)">{{ over|length }}</b></div>
  <div><span>Сдать сегодня</span><b>{{ tday|length }}</b></div>
  <div><span>На неделе</span><b>{{ week|length }}</b></div>
  <div><span>Задач в работе</span><b>{{ tasks|selectattr('due','lt',today)|list|length + tasks|selectattr('due','eq',today)|list|length }}</b></div>
  <div><span>Ждут ответа</span><b style="color:{{ 'var(--warn)' if awaiting else 'inherit' }}">{{ awaiting|length }}</b></div>
</div>
<div class="box"><h2>Заказы по срокам</h2>
{% if orders %}<table><tr><th>№</th><th>Заказ</th><th>Клиент</th><th>Срок</th><th>Исполнитель</th><th>Статус</th><th></th></tr>
{% for o in orders %}{% if o.deadline <= soon %}<tr>
  <td>{{ o.id }}</td><td><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a></td>
  <td class="mute">{{ o.client or '—' }}</td>
  <td class="{{ 'due late' if o.deadline < today else ('due soon' if o.deadline == today else '') }}">{{ o.deadline|ru_date }}</td>
  <td class="mute">{{ names.get(o.assignee_id) or '—' }}</td>
  <td><span class="st st-{{ o.status }}">{{ o.status }}</span></td>
  <td>{% if user.role != 'viewer' %}<form method="post" action="{{ url_for('set_status', oid=o.id) }}" style="margin:0"><input type="hidden" name="next" value="{{ url_for('today_page') }}">
    <select name="status" onchange="this.form.submit()" style="width:auto;padding:2px 5px;font-size:12px">{% for s in (statuses if user.role in ('manager', 'owner') else ['В работе','На проверке']) %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select></form>{% endif %}</td></tr>{% endif %}{% endfor %}</table>
{% else %}<div class="empty">На ближайшую неделю сроков нет. Так держать.</div>{% endif %}</div>
<div class="box"><h2>Задачи по срокам</h2>
{% if tasks %}<table><tr><th>Задача</th><th>Заказ</th><th>Исполнитель</th><th>Срок</th><th>Статус</th></tr>
{% for t in tasks %}{% if t.due <= soon %}<tr>
  <td>{{ t.title }}</td><td><a href="{{ url_for('order', oid=t.order_id) }}#sec-tasks">№{{ t.order_id }} {{ t.otitle }}</a></td>
  <td class="mute">{{ t.aname or '—' }}</td>
  <td class="{{ 'due late' if t.due < today else ('due soon' if t.due == today else '') }}">{{ t.due|ru_date }}</td>
  <td><span class="st">{{ t.status }}</span></td></tr>{% endif %}{% endfor %}</table>
{% else %}<div class="empty">Открытых задач с датой нет.</div>{% endif %}</div>
<div class="box"><h2>Клиенты без ответа</h2>
<p class="mute">Вы отправили сообщение, а ответа нет больше {{ reply_days }} дн.</p>
{% if awaiting %}<table><tr><th>№</th><th>Заказ</th><th>Клиент</th><th>Отправлено</th><th>Писем</th></tr>
{% for o in awaiting %}<tr><td>{{ o.id }}</td><td><a href="{{ url_for('order', oid=o.id) }}#msg"><b>{{ o.title }}</b></a></td>
  <td class="mute">{{ o.client or '—' }}</td><td class="mute">{{ o.last_at[:16] }}</td><td>{{ o.n }}</td></tr>{% endfor %}</table>
{% else %}<div class="empty">Все ответили или сообщений не было.</div>{% endif %}</div>
<div class="box"><h2>Пора связаться с клиентами</h2>
{% if followups %}<table><tr><th>Клиент</th><th>Телефон</th><th>Контакт</th></tr>
{% for c in followups %}<tr><td><a href="{{ url_for('client', cid=c.id) }}"><b>{{ c.name }}</b></a></td><td class="mute">{{ c.phone or '—' }}</td><td class="mute">{{ c.next_contact|ru_date }}</td></tr>{% endfor %}</table>
{% else %}<div class="empty">Напоминаний о контакте нет.</div>{% endif %}</div>
<div class="box"><h2>Пора напомнить о повторном заказе</h2>
<p class="mute">Клиенты, у которых заказ выполнен давно и нет нового. Напишите им — это самый дешёвый способ получить заказ.</p>
{% if repeat %}<table><tr><th>Клиент</th><th>Заказ</th><th>Выполнен</th><th>Прошло</th><th></th></tr>
{% for r in repeat %}<tr><td><a href="{{ url_for('client', cid=r.client_id) }}"><b>{{ r.client }}</b></a>{% if r.phone %}<div class="mute">{{ r.phone }}</div>{% endif %}</td>
  <td><a href="{{ url_for('order', oid=r.order_id) }}#msg">№{{ r.order_id }} {{ r.title }}</a></td>
  <td class="mute">{{ r.done|ru_date }}</td><td class="mute">{{ r.days }} дн.</td>
  <td style="white-space:nowrap"><a href="{{ url_for('order', oid=r.order_id) }}#msg">Написать</a>
  <form method="post" action="{{ url_for('repeat_snooze', oid=r.order_id) }}" style="display:inline;margin-left:8px"><button class="ghost" style="padding:3px 8px;font-size:12px">Скрыть</button></form></td></tr>{% endfor %}</table>
{% else %}<div class="empty">Повторных поводов пока нет.</div>{% endif %}</div>
{% elif view == 'board' %}
<p class="mute" style="margin-top:0">Перетащите карточку в другой столбец — статус заказа изменится. На телефоне нажмите «Переместить» на карточке.</p>
<div class="board">
{% for s in statuses %}<div class="bcol" data-status="{{ s }}">
  <h3>{{ s }} <span class="mute">{{ cols[s]|length }}</span></h3>
  {% for o in cols[s] %}<div class="bitem"><a class="bcard" href="{{ url_for('order', oid=o.id) }}" draggable="true" data-id="{{ o.id }}">
    <b>№{{ o.id }} {{ o.title }}</b>
    <span class="mute">{{ cmap.get(o.client_id).name if cmap.get(o.client_id) else (o.client or '—') }}</span>
    <span class="bmeta"><span class="{{ 'due late' if o.deadline and o.deadline < today_iso else '' }}">{{ o.deadline|ru_date if o.deadline else 'без срока' }}</span><span class="mute">{{ names.get(o.assignee_id) or '' }}</span></span></a>
    <details class="bmove"><summary>Переместить</summary><div class="bmove-list">{% for s2 in move_statuses if s2 != s %}<button type="button" data-status="{{ s2 }}" onclick="moveOrder({{ o.id }}, this.dataset.status)">{{ s2 }}</button>{% endfor %}</div></details></div>{% endfor %}
  {% if not cols[s] %}<div class="empty">Пусто</div>{% endif %}
</div>{% endfor %}
</div>
<script>
(function(){var drag=null;
document.querySelectorAll('.bcard').forEach(function(c){c.addEventListener('dragstart',function(e){drag=c;e.dataTransfer.setData('text/plain',c.dataset.id);c.classList.add('drag')});c.addEventListener('dragend',function(){c.classList.remove('drag')})});
document.querySelectorAll('.bcol').forEach(function(col){col.addEventListener('dragover',function(e){e.preventDefault();col.classList.add('over')});col.addEventListener('dragleave',function(){col.classList.remove('over')});
 col.addEventListener('drop',function(e){e.preventDefault();col.classList.remove('over');if(!drag)return;var f=new FormData();f.append('status',col.dataset.status);f.append('_csrf','{{ csrf_token() }}');
  fetch('/api/order/'+drag.dataset.id+'/move',{method:'POST',body:f}).then(function(r){return r.json()}).then(function(j){if(j.ok)location.reload();else alert(j.msg||'Не удалось')}).catch(function(){alert('Ошибка сети')})})});})();
window.moveOrder=function(id,st){var f=new FormData();f.append('status',st);f.append('_csrf','{{ csrf_token() }}');
 fetch('/api/order/'+id+'/move',{method:'POST',body:f}).then(function(r){return r.json()}).then(function(j){if(j.ok)location.reload();else alert(j.msg||'Не удалось')}).catch(function(){alert('Ошибка сети')})};
</script>
{% elif view == 'security' %}
<div class="grid">
  <div class="box"><h2>Двухфакторный вход (2FA)</h2>
    {% if enabled %}<p><b style="color:var(--accent)">Включён.</b> При входе нужен код из приложения-аутентификатора.</p>
      <form method="post" action="{{ url_for('security_page') }}"><input type="hidden" name="action" value="disable">
        <label>Пароль для отключения</label><input type="password" name="password" required><button>Отключить 2FA</button></form>
    {% else %}
      <p class="mute">Добавьте ключ вручную в Google Authenticator, Microsoft Authenticator или FreeOTP: выберите «Ввести ключ» и вставьте код ниже.</p>
      <label>Ключ</label><input readonly value="{{ secret }}" onclick="this.select()">
      <p class="mute">Ссылка для приложения: <a href="{{ otpauth }}">{{ otpauth }}</a></p>
      <form method="post" action="{{ url_for('security_page') }}"><input type="hidden" name="action" value="enable"><input type="hidden" name="secret" value="{{ secret }}">
        <label>Код из приложения (6 цифр)</label><input name="code" inputmode="numeric" required placeholder="000000"><button>Включить 2FA</button></form>
    {% endif %}
    <h2 style="margin-top:24px">Сессия</h2><p class="mute">Срок входа — {{ hours }} ч (меняется в Настройках, после перезапуска).</p>
    <form method="post" action="{{ url_for('security_page') }}"><input type="hidden" name="action" value="logout_all">
      <button class="ghost" style="color:var(--ink)">Завершить все сессии</button></form>
    <p class="mute" style="margin-top:8px">Смена пароля сотрудника тоже завершает все его сессии, кроме текущей.</p>
  </div>
  <div class="box"><h2>Журнал входов</h2><p class="mute">Неудачных попыток за сутки: <b style="color:{{ 'var(--warn)' if fails else 'inherit' }}">{{ fails }}</b></p>
    <div class="wrap"><table><tr><th>Когда</th><th>Логин</th><th>IP</th><th>Итог</th><th>Примечание</th></tr>
    {% for r in rows %}<tr><td class="mute" style="white-space:nowrap">{{ r.at }}</td><td>{{ r.username }}</td><td class="mute">{{ r.ip }}</td>
      <td>{{ '✔' if r.ok else '✖' }}</td><td class="mute">{{ r.note or '' }}</td></tr>{% endfor %}</table></div>
    {% if not rows %}<div class="empty">Записей пока нет.</div>{% endif %}</div>
</div>
{% elif view == 'owner' %}
<p class="mute">Раздел владельца: здесь вы генерируете лицензионные ключи и проверяете их.</p>
<div class="grid">
  <form class="box" method="post" action="{{ url_for('owner_keygen') }}" style="margin-bottom:0"><h2>Сгенерировать ключ</h2>
    <p class="mute">Ключ получит покупатель. Его Machine ID показан в разделе «Лицензии».</p>
    <label>Machine ID покупателя</label><input name="machine" required placeholder="26bd6a2735a19e777cde01d1">
    <label>Срок (дней)</label><input name="days" type="number" value="365" min="1" required>
    <label>Пароль приватного ключа</label><input type="password" name="password" required>
    <button>Сгенерировать</button></form>
  <div>
    <div class="box"><h2>Приватный ключ</h2>
      <p class="path" style="margin:0 0 4px">{{ key_path or 'не найден' }}</p>
      <form method="post" action="{{ url_for('owner_keyfile') }}" enctype="multipart/form-data">
        <label>Файл ключа (owner_private.pem)</label><input type="file" class="photo-file" name="keyfile" required>
        <label>Пароль приватного ключа</label><input type="password" name="password" required>
        <button>Загрузить</button></form>
      <p class="mute" style="margin-bottom:0">Файл сохранится в папку данных как owner_private.pem.</p></div>
    <div class="box"><h2>Режим только чтения</h2>
      <p class="mute" style="margin-top:0">Для поддержки: страницы открываются, но изменения не сохраняются.</p>
      <p>Сейчас: {% if readonly %}<b style="color:var(--accent)">включён</b>{% else %}<b>выключен</b>{% endif %}</p>
      <form method="post" action="{{ url_for('owner_readonly') }}" style="margin:0">
        <input type="hidden" name="on" value="{{ 0 if readonly else 1 }}">
        <button{% if readonly %} class="ghost" style="color:var(--warn)"{% endif %}>{{ 'Выключить' if readonly else 'Включить' }}</button></form></div>
  </div>
</div>
{% if key_info %}<div class="box"><h2>Ключ сгенерирован</h2>
  <p class="mute" style="margin-top:0">Machine ID: <code>{{ key_info.machine }}</code> · срок до <b>{{ key_info.expiry }}</b></p>
  <pre class="path" id="newkey" style="background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;white-space:pre-wrap">{{ key_info.key }}</pre>
  <button type="button" onclick="navigator.clipboard.writeText(document.getElementById('newkey').textContent)">Копировать</button></div>{% endif %}
<div class="box"><h2>Проверить ключ</h2>
  {% if verify_info %}<p class="alert {{ 'soon' if verify_info.ok else 'late' }}" style="margin-top:0">{{ verify_info.text }}</p>{% endif %}
  <form method="post" action="{{ url_for('owner_verify') }}">
    <label>Ключ</label><textarea name="key" rows="3" required style="font-family:Consolas,monospace"></textarea>
    <label>Machine ID (необязательно)</label><input name="machine" placeholder="если пусто — эта машина">
    <button>Проверить</button></form></div>
<div class="box wrap"><h2>Журнал действий владельца</h2>
  {% if log_rows %}<table><tr><th>Когда</th><th>Кто</th><th>Действие</th><th>Машина</th><th>Срок</th><th>Ключ</th><th>Примечание</th></tr>
  {% for r in log_rows %}<tr><td class="mute" style="white-space:nowrap">{{ r.at or '' }}</td><td>{{ r.who or '' }}</td><td>{{ r.action or '' }}</td>
    <td class="path">{{ r.machine or '—' }}</td><td>{{ r.expiry or r.days or '—' }}</td><td class="path">{{ r.key_hash or '—' }}</td><td class="mute">{{ r.note or '' }}</td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Пока нет записей.</div>{% endif %}</div>

{% elif view == 'license' %}
<div class="grid">
  <div class="box" style="margin-bottom:0"><h2>Подписка и лицензии</h2>
    <div class="kpi"><div><span>Статус</span><b style="color:{{ 'var(--warn)' if st != 'licensed' else 'var(--accent)' }}">{{ status_title }}</b></div>
      {% for k, v in facts %}<div><span>{{ k }}</span><b>{{ v }}</b></div>{% endfor %}</div>
    {% if note %}<p class="alert late">{{ note }}</p>{% endif %}
    <p class="mute" style="margin-bottom:0">Идентификатор этой машины: <code id="licmid">{{ mid }}</code>
      <button type="button" class="ghost" style="color:var(--ink)" onclick="navigator.clipboard.writeText(document.getElementById('licmid').textContent)">Копировать</button></p></div>
  <div>
    <form class="box" method="post"><h2>Пробный период</h2>
      <p class="mute" style="margin-top:0">Сколько дней даётся новой установке.</p>
      <input type="hidden" name="action" value="set_trial">
      <label>Срок (дней)</label><input name="trial_days" type="number" value="{{ info.get('days', 14) if info is mapping and info.get('days') is not none else 14 }}" min="1">
      <button>Сохранить</button></form>
    <div class="box"><h2>Сброс</h2>
      <p class="mute" style="margin-top:0">Начнёт пробный период заново и снимет ключ.</p>
      <form method="post" style="margin:0" onsubmit="return confirm('Сбросить лицензию и начать пробный период заново?')">
        <input type="hidden" name="action" value="reset">
        <button class="ghost" style="color:var(--warn)">Сбросить лицензию</button></form></div>
  </div>
</div>
<p class="mute">Покупатель вводит ключ на странице «Подписка» при входе. Ключи генерируются в разделе «Владелец».</p>

{% elif view == 'diagnostics' %}
<div class="box"><h2>Система</h2>
  <div class="kpi">
    <div><span>Адрес</span><b>{{ d.sys.host }}:{{ d.sys.port }}</b></div>
    <div><span>Работает без перезапуска</span><b>{{ d.sys.uptime }}</b></div>
    <div><span>Размер базы</span><b>{{ d.sys.db }}</b></div>
    <div><span>Снимков</span><b>{{ d.sys.backup.count if d.sys.backup else 0 }}</b></div>
    <div><span>Последний снимок</span><b style="font-size:14px">{{ d.sys.backup.at if d.sys.backup else 'нет' }}</b></div>
    <div><span>Размер журнала</span><b>{{ d.sys.log_size }}</b></div>
    <div><span>Источник обновлений</span><b style="font-size:12px;word-break:break-all">{{ d.sys.update_source }}</b></div>
    <div><span>Лицензия</span><b>{{ d.license }}</b></div>
  </div>
  <p class="mute" style="margin-bottom:0">Если снимков нет — проверьте папку снимков и свободное место. Снимок перед обновлением создаётся сам.</p>
</div>
<div class="box"><h2>Состояние файлов</h2>
  <div class="kpi"><div><span>Версия</span><b>{{ d.version }}</b></div><div><span>Лицензия</span><b>{{ d.license }}</b></div><div><span>Записей без файла</span><b style="color:{{ 'var(--warn)' if d.lost else 'inherit' }}">{{ d.lost|length }}</b></div><div><span>Нет старых версий на диске</span><b style="color:{{ 'var(--warn)' if d.missing else 'inherit' }}">{{ d.missing|length }}</b></div>
  <div><span>Файлов на диске проверено</span><b>{{ d.scanned }}</b></div><div><span>Вне базы</span><b>{{ d.orphans|length }}</b></div><div><span>Размер базы</span><b>{{ d.dbsize }}</b></div>
  <div><span>Журнал базы</span><b style="color:{{ 'var(--soon)' if d.journal != 'WAL' else 'inherit' }}">{{ d.journal }}</b></div>
  <div><span>Целостность базы</span><b style="color:{{ 'var(--warn)' if d.integrity != 'целая' else 'inherit' }}">{{ d.integrity }}</b></div>
  <div><span>Свободно на диске данных</span><b style="color:{{ 'var(--warn)' if not d.free_ok else 'inherit' }}">{{ d.free }}</b></div></div>
  <p class="mute" style="margin-bottom:0">Проверка только читает данные и ничего не удаляет.</p>
  <p><a class="btn" href="{{ url_for('diagnostics_bundle') }}">Скачать архив для поддержки</a></p>
  {% if d.journal != 'WAL' %}<p class="alert soon" style="margin:10px 0 0">Журнал базы не WAL. Так бывает на сетевом диске. Это работает, но базу лучше держать на локальном диске.</p>{% endif %}
  {% if not d.free_ok %}<p class="alert late" style="margin:10px 0 0">На диске данных меньше 1 ГБ. Освободите место: без него снимки и файлы не сохранятся.</p>{% endif %}</div>
<div class="box"><h2>Файлы, которых нет на диске</h2>
  {% if d.missing or d.lost %}<div class="wrap"><table><tr><th>Заказ</th><th>Файл</th><th>Путь</th></tr>
  {% for r in d.lost[:200] %}<tr><td>№{{ r.order_id }} {{ r.order_title or '' }}</td><td>{{ r.name }}</td><td class="path">{{ r.path }}</td></tr>{% endfor %}
  {% for r in d.missing[:200] %}<tr><td>{{ r.order_id or '—' }}</td><td>{{ r.fname or r.name }}</td><td class="path">{{ r.path }}</td></tr>{% endfor %}</table></div>
  <p class="mute">Такие файлы уже не открыть. Верните их из снимка или загрузите заново.</p>
  {% else %}<div class="empty">Все файлы на месте.</div>{% endif %}</div>
<div class="box"><h2>Файлы на диске вне базы</h2>
  {% if d.orphans %}<p class="mute">Возможно, положены вручную — панель их не видит.</p><div class="wrap"><table><tr><th>Путь</th></tr>
  {% for p in d.orphans[:200] %}<tr><td class="path">{{ p }}</td></tr>{% endfor %}</table></div>{% if d.truncated %}<p class="mute">Показаны первые 200.</p>{% endif %}
  {% else %}<div class="empty">Лишних файлов нет.</div>{% endif %}</div>

{% else %}
{% set d = due_info(o) %}{% set mgr = user.role in ('manager', 'owner') %}
<div class="box order-sum" id="order-summary">
  <div class="osum-head">
    <div>
      <h1>Заказ №{{ o.id }}: {{ o.title }}</h1>
      <div class="osum-sub">
        {% if cl %}{% if mgr %}<a href="{{ url_for('client', cid=cl.id) }}">{{ cl.name }}</a>{% else %}{{ cl.name }}{% endif %}{% if cl.phone and mgr %} · {{ cl.phone }}{% endif %}{% else %}{{ o.client or 'Клиент не указан' }}{% endif %}
        {% if o.source %}<span>· Источник: {{ o.source }}</span>{% endif %}
      </div>
    </div>
    <div class="osum-actions">
      {% if mgr and not o.archived %}<button type="button" class="pfbtn" id="editOrderBtn" onclick="document.getElementById('editorder').showModal()">✎ Редактировать</button>
      <details class="osum-more" id="osummore"><summary class="pfbtn">⋯ Ещё</summary>
        <div class="osum-more-list">
          <a href="#docbox" onclick="return openFold('docbox')">📄 Документы</a>
          <a href="#sec-checklist" onclick="return openFold('sec-checklist')">✅ Чек-лист</a>
          <a href="#sec-history" onclick="return openFold('sec-history')">🕘 История изменений</a>
          <a href="#share" onclick="return openFold('morebox','share')">🔗 Ссылка для клиента</a>
          <button type="button" onclick="openFold('morebox');submitFrm('frm-tpl')">📋 В шаблоны</button>
          <button type="button" onclick="openFold('morebox');submitFrm('frm-export')">⬇ Экспорт в ZIP</button>
          <button type="button" onclick="openFold('morebox','sec-archive')">📦 Архив</button>
          <button type="button" class="danger" onclick="openFold('morebox');submitFrm('frm-del')">🗑 Удалить заказ</button>
        </div>
      </details>{% endif %}
    </div>
  </div>
  {% if mgr and not o.archived %}
  <div class="osum-mob">
    <div class="osum-mob-line"><span class="st st-{{ o.status }}">{{ o.status }}</span>{% if assignee %}<span>{{ assignee }}</span>{% endif %}{% if o.deadline %}<span>· до {{ o.deadline|ru_date }}</span>{% endif %}{% if d %}<span class="due {{ d[0] }}" style="display:inline">{{ d[1] }}</span>{% endif %}</div>
    <div class="osum-mob-sum"><b>{{ o.amount|money }}</b></div>
    <div class="osum-mob-sum2"><span class="mute">Оплачено:</span> <b>{{ paid|money }}</b> <span class="mute">· остаток:</span> <b>{{ (o.amount - paid)|money }}</b></div>
  </div>
  <details class="osum-edit" id="osumedit"><summary>Изменить</summary><div class="osum-edit-body">
  {% endif %}
  <div class="osum-grid">
    <div class="osum-item"><span>Статус</span>
      {% if not o.archived and user.role != 'viewer' %}
      <form method="post" action="{{ url_for('order_quick', oid=o.id) }}" class="osum-q"><input type="hidden" name="field" value="status">
        <select name="value" aria-label="Статус заказа" onchange="this.form.submit()">
          {% if o.status not in quick_statuses %}<option selected disabled>{{ o.status }}</option>{% endif %}
          {% for s in quick_statuses %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}
        </select></form>
      {% else %}<b><span class="st st-{{ o.status }}">{{ o.status }}</span></b>{% endif %}
    </div>
    <div class="osum-item"><span>Исполнитель</span>
      {% if mgr and not o.archived %}
      <form method="post" action="{{ url_for('order_quick', oid=o.id) }}" class="osum-q"><input type="hidden" name="field" value="assignee">
        <select name="value" aria-label="Исполнитель" onchange="this.form.submit()"><option value="">Не назначен</option>
          {% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if e.id == o.assignee_id }}>{{ e.full_name }}</option>{% endfor %}</select></form>
      {% else %}<b>{{ assignee or '—' }}</b>{% endif %}
    </div>
    <div class="osum-item"><span>Срок сдачи</span>
      {% if mgr and not o.archived %}
      <form method="post" action="{{ url_for('order_quick', oid=o.id) }}" class="osum-date"><input type="hidden" name="field" value="deadline">
        <input type="date" name="value" value="{{ o.deadline or '' }}" aria-label="Срок сдачи" onchange="this.form.submit()"><noscript><button>ОК</button></noscript></form>
      {% else %}<b>{{ o.deadline|ru_date }}{% if d %} <span class="due {{ d[0] }}">{{ d[1] }}</span>{% endif %}</b>{% endif %}
    </div>
    <div class="osum-item"><span>Сумма</span>
      <b>{{ o.amount|money }}{% if mgr %}<br><small>оплачено {{ paid|money }} · остаток {{ (o.amount - paid)|money }}</small>{% endif %}</b>
    </div>
  </div>
  {% if mgr and not o.archived %}<button type="button" class="pfbtn osum-mob-edit" onclick="document.getElementById('editorder').showModal()">✎ Редактировать название и описание</button></div></details>{% endif %}
</div>
{% if not o.archived and user.role != 'viewer' %}
<div class="mquick" aria-label="Быстрые действия">
  <div class="mq-row">
  {% if cl and cl.phone %}<a href="tel:{{ cl.phone }}">📞 Позвонить</a>{% endif %}
  <a href="#msg" onclick="var b=document.getElementById('msgbtn');if(b)b.click();return false">💬 Клиенту</a>
  <a href="#chat" onclick="var c=document.getElementById('chat');if(c){c.open=true;c.scrollIntoView({behavior:'smooth',block:'start'})}return false">🗨 Общение</a>
  <a href="#sec-material">📷 Фото</a>
  </div>
</div>
{% endif %}
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:8px;flex-wrap:wrap">
  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
    <p style="margin:0"><a href="{{ url_for('index') }}">← Все заказы</a></p>
    {% if d and d[0] == 'late' %}<span class="hpill late" title="Срок заказа">⚠ {{ d[1]|capitalize }}</span>{% endif %}
    {% if not portfolio and not o.archived %}<a class="hpill soon" href="#portfolio" title="Портфолио не добавлено">📷 Портфолио не добавлено</a>{% endif %}
    {% if o.tags %}{% for t in o.tags.split(',') %}{% if t %}<a class="tagchip" href="{{ url_for('index', tag=t) }}">#{{ t }}</a>{% endif %}{% endfor %}{% endif %}
  </div>
  <div class="osum-tools" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end">
  <div class="taskwrap" id="msgwrap">
    <button type="button" class="taskbtn" id="msgbtn" aria-haspopup="true" aria-expanded="false" title="Сообщение клиенту">💬 Клиенту</button>
    <div class="taskpop" id="msgpop" role="dialog" aria-label="Сообщить клиенту" style="min-width:0;width:min(420px,calc(100vw - 24px))">
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:6px"><b style="flex:1">Сообщить клиенту</b><button type="button" class="tclose" id="msgclose" title="Закрыть">✕</button></div>
      <p class="mute" style="margin:0 0 8px;font-size:12px;overflow-wrap:anywhere">E-mail: {{ cl.email or 'не указан' }} · Telegram: {{ cl.telegram or '—' }} · WhatsApp: {{ cl.whatsapp or '—' }}{% if cl.telegram and not cl.telegram.lstrip('-').isdigit() %}<br>Чтобы бот отправлял сам, укажите в карточке клиента числовой chat_id вместо имени.{% endif %}</p>
      {% if tg_link %}<p class="mute" style="margin:0 0 8px;font-size:12px">Клиент в Telegram? <a href="{{ tg_link }}" target="_blank" rel="noopener">Откройте бота по ссылке</a> — после этого статусы заказа будут приходить ему в Telegram автоматически.</p>{% endif %}
      {% if mgr %}
      <form method="post" action="{{ url_for('order_notify', oid=o.id) }}" style="margin:0" id="msgform">
        <label>Готовый текст</label>
        <select onchange="var t=this.form.querySelector('textarea[name=text]');var m={{ notify_texts|tojson }};t.value=m[this.value]||t.value">
          <option value="approve">Материалы готовы к согласованию</option><option value="ready">Заказ готов</option>
          <option value="remind">Напоминание о сроке</option><option value="debt">Напоминание об оплате</option>
          <option value="custom">Своё сообщение</option></select>
        <label>Текст</label><textarea id="msgtext" name="text" rows="5" style="width:100%;min-width:0">{{ notify_texts.custom }}</textarea>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
          <button name="channel" value="email" style="margin:0;flex:none">✉ На почту</button>
          <button name="channel" value="tg" formtarget="_blank" class="ghost" style="color:var(--ink);margin:0;flex:none" title="Отправит ботом, если у клиента числовой chat_id. Иначе скопирует текст и откроет чат">Telegram</button>
          <button name="channel" value="wa" formtarget="_blank" class="ghost" style="color:var(--ink);margin:0;flex:none" title="Скопирует текст и откроет чат">WhatsApp</button>
          <button type="button" id="msgcopy" class="ghost" style="color:var(--ink);margin:0;flex:none">📋 Скопировать текст</button></div>
        <p class="mute" id="msgcopyok" style="display:none;margin:6px 0 0">Текст скопирован. Вставьте его в чат.</p>
      </form>
      {% if notify_url %}<p style="margin:8px 0 0"><a href="{{ notify_url }}" target="_blank" rel="noopener">Открыть чат с клиентом →</a></p>{% endif %}
      {% if outbox %}<details style="margin-top:8px"><summary class="mute" style="cursor:pointer">Журнал отправок ({{ outbox|length }})</summary><div style="overflow-x:auto"><table><tr><th>Когда</th><th>Куда</th><th>Событие</th><th>Итог</th><th>Ответ</th><th>Кто</th><th></th></tr>
      {% for m in outbox %}<tr><td class="mute" style="white-space:nowrap">{{ m.created[:16] }}</td><td>{{ CHANNEL_LABELS.get(m.channel, m.channel or '') }}</td><td>{{ EVENT_LABELS.get(m.event, m.event or '') }}</td><td title="{{ m.error or '' }}">{{ '✔' if m.status == 'ok' else ('✎' if m.status == 'manual' else '✖ ' ~ (m.error or 'ошибка')) }}</td><td>{% if m.replied %}<span title="{{ m.replied_at or '' }}">✔</span>{% else %}<form method="post" action="{{ url_for('order_replied', oid=o.id) }}" style="display:inline"><button class="ghost" style="padding:0 4px;font-size:11px;margin:0" title="Отметить, что клиент ответил">ответил</button></form>{% endif %}</td><td class="mute">{{ m.who or '' }}</td><td><form method="post" action="{{ url_for('outbox_resend', oid=o.id, mid=m.id) }}" style="display:inline" {% if m.channel != 'email' %}target="_blank"{% endif %}><button class="ghost" style="padding:0 4px;font-size:11px;margin:0" title="Повторить отправку">↻</button></form></td></tr>{% endfor %}</table></div></details>{% endif %}
      {% else %}
      <form method="post" action="{{ url_for('add_message', oid=o.id) }}" style="margin:0">
        <textarea id="msgtext" name="text" rows="3" required placeholder="Напишите клиенту…" style="width:100%;min-width:0"></textarea>
        <div style="display:flex;justify-content:flex-end;margin-top:6px"><button type="submit">Отправить</button></div>
      </form>
      {% endif %}
    </div>
  </div>
  <div class="taskwrap" id="taskwrap">
    <button type="button" class="taskbtn" id="taskbtn" aria-expanded="false" aria-controls="sec-tasks" title="Задачи заказа">📋 Задачи <span class="badge">{{ tasks|selectattr('status','ne','Выполнена')|selectattr('status','ne','Отменена')|list|length }}/{{ tasks|length }}</span></button>
    <div class="taskpop" id="taskpop" role="dialog" aria-label="Задачи заказа">
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:6px">
        <b style="flex:1">Задачи заказа</b>
        <button type="button" class="taskpin" id="taskpin" title="Закрепить окно">📌</button>
        <button type="button" class="tclose" id="taskclose" title="Закрыть">✕</button>
      </div>
      <form method="post" action="{{ url_for('task_add', oid=o.id) }}" style="display:flex;gap:4px;margin:6px 0">
        <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
        <input name="title" placeholder="Новая задача..." required style="flex:1;min-width:0">
        <button type="submit" title="Добавить">+</button>
      </form>
      <div style="max-height:60vh;overflow:auto">
      {% for t in tasks %}
      <div style="padding:6px 0;border-bottom:1px solid var(--line)" data-due="{{ t.due or '' }}" data-status="{{ t.status }}">
        <div style="display:flex;align-items:center;gap:4px;font-size:13px">
          <form method="post" action="{{ url_for('task_status', tid=t.id) }}" style="display:inline;margin:0">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <input type="hidden" name="status" value="{{ 'Выполнена' if t.status != 'Выполнена' else 'Новая' }}">
            <button type="submit" title="Отметить" style="padding:0 4px">{{ '☑' if t.status == 'Выполнена' else '☐' }}</button>
          </form>
          <span style="flex:1;min-width:0;{{ 'text-decoration:line-through;opacity:.6' if t.status == 'Выполнена' }}">{{ t.title }}</span>
          <span class="tasktimer" data-seconds="{{ t.timer_seconds or 0 }}" data-started="{{ t.timer_started or '' }}" style="font-size:12px;font-variant-numeric:tabular-nums;min-width:62px;text-align:right">{{ (t.timer_seconds or 0)|fmt_time }}</span>
          <form method="post" action="{{ url_for('task_timer_stop' if t.timer_started else 'task_timer_start', tid=t.id) }}" style="display:inline;margin:0">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <button type="submit" title="{{ 'Остановить таймер' if t.timer_started else 'Запустить таймер' }}" style="padding:0 4px">{{ '⏸' if t.timer_started else '▶' }}</button>
          </form>
          <form method="post" action="{{ url_for('task_timer_reset', tid=t.id) }}" style="display:inline;margin:0" onsubmit="return confirm('Сбросить таймер?')">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <button type="submit" title="Сбросить таймер" style="padding:0 4px">↺</button>
          </form>
          <form method="post" action="{{ url_for('task_delete', tid=t.id) }}" style="display:inline;margin:0" onsubmit="return confirm('Удалить задачу?')">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <button type="submit" title="Удалить" style="padding:0 4px">✕</button>
          </form>
        </div>
        {% set tfiles = task_files_map.get(t.id, []) %}
        {% if tfiles %}
        <div style="margin:6px 0 4px 22px;font-size:12px;display:flex;flex-wrap:wrap;gap:6px">
          {% for f in tfiles %}{% set fm = fmeta(f.name) %}
          <div style="display:flex;flex-direction:column;align-items:center;gap:3px;padding:4px;border:1px solid var(--line);border-radius:6px;width:150px">
            <a href="{{ url_for('download', fid=f.id) }}" data-open-viewer title="{{ f.name }}" style="display:flex;align-items:center;justify-content:center;width:142px;height:100px;overflow:hidden">
              {% if fm.thumb %}<img loading="lazy" src="{{ url_for('file_view' if fm.kind == 'svg' else 'file_thumb', fid=f.id) }}" alt="" style="max-width:142px;max-height:100px;object-fit:contain">{% else %}<span class="fico fi-{{ fm.cls }}"><b>{{ fm.label }}</b></span>{% endif %}
            </a>
            <span style="font-size:11px;word-break:break-all;text-align:center;line-height:1.2">{{ f.name }}</span>
            <form method="post" action="{{ url_for('task_detach', tid=t.id) }}" style="display:inline;margin:0">
              <input type="hidden" name="file_id" value="{{ f.id }}">
              <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
              <button type="submit" title="Открепить" style="padding:0 4px;font-size:11px">✕ открепить</button>
            </form>
          </div>
          {% endfor %}
        </div>
        {% endif %}
        <details style="margin:6px 0 2px 22px;font-size:12px">
          <summary style="cursor:pointer;color:var(--mute)">📎 прикрепить файл из материалов</summary>
          <div style="display:flex;flex-wrap:wrap;gap:6px;margin:6px 0">
            {% for m in materials %}{% set mm = fmeta(m.name) %}
            <label style="display:flex;flex-direction:column;align-items:center;gap:3px;padding:4px;border:1px solid var(--line);border-radius:6px;width:140px;cursor:pointer">
              <input type="checkbox" name="file_ids" value="{{ m.id }}" form="attach-{{ t.id }}">
              <span style="display:flex;align-items:center;justify-content:center;width:132px;height:96px;overflow:hidden">
                {% if mm.thumb %}<img loading="lazy" src="{{ url_for('file_view' if mm.kind == 'svg' else 'file_thumb', fid=m.id) }}" alt="" style="max-width:132px;max-height:96px;object-fit:contain">{% else %}<span class="fico fi-{{ mm.cls }}"><b>{{ mm.label }}</b></span>{% endif %}
              </span>
              <span style="font-size:11px;word-break:break-all;text-align:center;line-height:1.2">{{ m.name }}</span>
            </label>
            {% endfor %}
          </div>
          <form id="attach-{{ t.id }}" method="post" action="{{ url_for('task_attach', tid=t.id) }}" style="margin:4px 0">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            {% if materials %}<button type="submit" style="padding:2px 6px;font-size:12px">Прикрепить выбранные</button>{% else %}<span class="mute">Нет материалов</span>{% endif %}
          </form>
        </details>
      </div>
      {% endfor %}
      {% if not tasks %}<span class="mute" style="font-size:12px">Задач нет</span>{% endif %}
      </div>
    </div>
  </div>
  </div>
</div>
<script>
document.addEventListener('DOMContentLoaded',function(){var b=document.getElementById('taskbtn'),x=document.getElementById('sec-tasks');if(!b||!x)return;
function set(o){x.classList.toggle('collapsed',!o);b.setAttribute('aria-expanded',o);if(o)try{x.scrollIntoView({behavior:'smooth',block:'start'})}catch(e){}}
b.addEventListener('click',function(e){e.stopPropagation();set(x.classList.contains('collapsed'));});
if(location.hash==='#sec-tasks')set(true);});
document.addEventListener('DOMContentLoaded',function(){var KEY='collapse:';
function apply(el,collapsed){el.classList.toggle('collapsed',collapsed);var btn=el.querySelector('.collapse-btn');if(btn){btn.setAttribute('aria-expanded',collapsed?'false':'true');btn.textContent=collapsed?'▸':'▾';}}
function load(el){if(!el.id)return;var saved=null;var srv=window.UI_PREFS&&window.UI_PREFS[el.id];if(srv==='1'||srv==='0')saved=srv;else try{saved=localStorage.getItem(KEY+el.id)}catch(e){}var collapsed=saved==='1'||(saved===null&&el.classList.contains('is-empty'));if(location.hash==='#'+el.id)collapsed=false;apply(el,collapsed);}
document.querySelectorAll('.fsec.collapsible,.collapsible').forEach(function(el){if(!el.querySelector('.collapse-btn'))return;load(el);var btn=el.querySelector('.collapse-btn');btn.addEventListener('click',function(e){e.stopPropagation();var collapsed=!el.classList.contains('collapsed');apply(el,collapsed);try{localStorage.setItem(KEY+el.id,collapsed?'1':'0')}catch(e){}if(window.uiSave)uiSave(el.id,collapsed?'1':'0');});var hd=el.querySelector('.fhead');if(hd)hd.addEventListener('click',function(e){if(e.target.closest('a,button,input,select,textarea,label,form,summary'))return;btn.click();});});
window.addEventListener('hashchange',function(){var id=location.hash.replace('#','');var el=document.getElementById(id);if(el&&(el.classList.contains('fsec')||el.classList.contains('collapsible'))&&el.querySelector('.collapse-btn')){apply(el,false);try{localStorage.setItem(KEY+id,'0')}catch(e){}if(window.uiSave)uiSave(id,'0');}});});
(function(){var w=document.getElementById('msgwrap'),btn=document.getElementById('msgbtn'),cls=document.getElementById('msgclose');if(!w||!btn)return;
btn.addEventListener('click',function(e){e.stopPropagation();var on=!w.classList.contains('pinned');w.classList.remove('closed');w.classList.toggle('pinned',on);btn.setAttribute('aria-expanded',on?'true':'false');if(on){var t=document.getElementById('msgtext');if(t)setTimeout(function(){t.focus()},50);}});
if(cls)cls.addEventListener('click',function(e){e.stopPropagation();w.classList.remove('pinned');w.classList.add('closed');btn.setAttribute('aria-expanded','false');});
w.addEventListener('mouseenter',function(){w.classList.remove('closed');});
if(location.hash==='#msg'){w.classList.add('pinned');btn.setAttribute('aria-expanded','true');}
function copyText(v){try{if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(v);return true}}catch(e){}try{var a=document.createElement('textarea');a.value=v;a.style.position='fixed';a.style.opacity='0';document.body.appendChild(a);a.select();var r=document.execCommand('copy');document.body.removeChild(a);return r}catch(e){return false}}
function showCopied(ok){var s=document.getElementById('msgcopyok');if(!s)return;s.style.display='inline';s.textContent=ok?'Текст скопирован. Вставьте его в чат.':'Не удалось скопировать — выделите текст и нажмите Ctrl+C';setTimeout(function(){s.style.display='none'},4000)}
var cbtn=document.getElementById('msgcopy');
if(cbtn)cbtn.addEventListener('click',function(e){e.stopPropagation();var t=document.getElementById('msgtext');showCopied(copyText(t?t.value:''));});
var mform=document.getElementById('msgform');
if(mform)mform.addEventListener('submit',function(e){var b=e.submitter;if(!b||(b.value!=='tg'&&b.value!=='wa'))return;var t=document.getElementById('msgtext');if(!t||!t.value)return;e.preventDefault();copyText(t.value);var h=document.createElement('input');h.type='hidden';h.name='channel';h.value=b.value;mform.appendChild(h);HTMLFormElement.prototype.submit.call(mform);});
})();
(function(){var w=document.getElementById('taskwrap'),pin=document.getElementById('taskpin'),cls=document.getElementById('taskclose');if(!w)return;
if(pin)pin.addEventListener('click',function(e){e.stopPropagation();w.classList.toggle('pinned');pin.classList.toggle('on',w.classList.contains('pinned'));});
if(cls)cls.addEventListener('click',function(e){e.stopPropagation();w.classList.remove('pinned');if(pin)pin.classList.remove('on');w.classList.add('closed');});
w.addEventListener('mouseenter',function(){w.classList.remove('closed');});
})();
(function(){function fmt(s){s=Math.max(0,Math.floor(s));var h=Math.floor(s/3600),m=Math.floor((s%3600)/60),ss=s%60;return (h<10?'0':'')+h+':'+(m<10?'0':'')+m+':'+(ss<10?'0':'')+ss;}
function tick(){document.querySelectorAll('.tasktimer').forEach(function(el){var sec=parseInt(el.dataset.seconds||'0',10)||0,start=el.dataset.started||'';if(start){var t=new Date(start.replace(' ','T'));if(!isNaN(t)){var now=new Date();var cur=sec+Math.floor((now-t)/1000);el.textContent=fmt(cur);}}else{el.textContent=fmt(sec);}});}
tick();setInterval(tick,1000);})();
(function(){var now=new Date();now.setHours(0,0,0,0);var hasOverdue=false;document.querySelectorAll('[data-due]').forEach(function(el){var due=el.dataset.due;if(!due)return;var st=el.dataset.status||'';if(st==='Выполнена'||st==='Отменена')return;var d=new Date(due);if(!isNaN(d)&&d<now)hasOverdue=true;});if(hasOverdue&&window.speechSynthesis){var u=new SpeechSynthesisUtterance('Антон, пора работать');u.lang='ru-RU';window.speechSynthesis.speak(u);}})();
</script>
<div class="grid">
  <div>
    {% macro files(list, kind, title, hint, may_upload, may_delete, mode='list') %}
    {% set ns = namespace(t=0) %}{% for f in list %}{% set ns.t = ns.t + (f.size or 0) %}{% endfor %}
    <div class="box fsec collapsible{% if not list %} is-empty{% endif %}" id="sec-{{ kind }}" data-kind="{{ kind }}" data-mode="{{ mode }}">
      <div class="fhead"><button type="button" class="collapse-btn" aria-expanded="true" aria-controls="sec-{{ kind }}" title="Свернуть/развернуть">▾</button><h2>{{ title }}</h2><span class="mute">{% if list %}Файлов: {{ list|length }} · {{ ns.t|human }}{% else %}0{% endif %}</span>
        <div class="ftools">
          {% if list|length > 1 %}<input class="fsearch" type="search" placeholder="Поиск" aria-label="Поиск по файлам">
          <select class="fsort" aria-label="Сортировка"><option value="new">Новые сверху</option><option value="old">Старые сверху</option><option value="name">По имени</option><option value="size">По размеру</option></select>{% endif %}
          {% if list %}<span class="fmode"><button type="button" data-m="list" title="Список" aria-label="Список">☰</button><button type="button" data-m="cards" title="Карточки" aria-label="Карточки">▦</button></span>{% endif %}
          {% if list %}<a class="tl" href="{{ url_for('section_zip', oid=o.id, kind=kind) }}" title="Скачать все файлы раздела одним архивом">⬇ ZIP</a>{% endif %}
          {% if list and o.archived and user.role in ('manager', 'owner') %}<form method="post" action="{{ url_for('section_pack', oid=o.id, kind=kind) }}" style="display:inline" onsubmit="return confirm('Сжать все файлы раздела в один ZIP в этой же папке? Исходные файлы будут удалены.')"><button class="tl" title="Сжать все файлы раздела в один ZIP в этой же папке и удалить исходники">🗜 Сжать всё</button></form>{% endif %}
          {% if local %}<form method="post" action="{{ url_for('section_folder', oid=o.id, kind=kind) }}" style="display:inline"><button class="tl" title="Открыть папку раздела на компьютере">📂 Папка</button></form>{% endif %}
        </div></div>
      <div class="sec-body">
      {% if list %}
      <form class="bulkbar" id="bulk-{{ kind }}" method="post" action="{{ url_for('files_bulk', oid=o.id) }}" hidden>
        <label class="chk"><input type="checkbox" class="fall"> Все</label><b class="bcount"></b>
        {% if not o.archived %}<select name="target" aria-label="Раздел назначения">{% for k, lbl in targets %}{% if k != kind %}<option value="{{ k }}">{{ lbl }}</option>{% endif %}{% endfor %}</select>
        <button name="action" value="copy">Копировать в…</button>
        {% if may_delete %}<button name="action" value="move">Переместить в…</button>{% endif %}{% endif %}
        <button name="action" value="zip" class="plain">⬇ ZIP</button>
        {% if user.role in ('manager', 'owner') %}{% if o.archived %}<button name="action" value="pack" class="plain" onclick="return confirm('Сжать выбранные файлы в один ZIP в этой же папке? Исходные файлы будут удалены.')" title="Все выбранные файлы в один ZIP, исходники удаляются">🗜 В один ZIP</button>
        <button name="action" value="pack_each" class="plain" onclick="return confirm('Сжать каждый выбранный файл в отдельный ZIP? Исходные файлы будут удалены.')" title="Каждый файл в свой ZIP, исходники удаляются">🗜 Каждый в свой ZIP</button>{% endif %}
        <button name="action" value="unpack" class="plain" onclick="return confirm('Распаковать выбранные ZIP-файлы в эту же папку? Сами архивы будут удалены.')" title="Распаковать выбранные ZIP-файлы">📦 Распаковать</button>{% endif %}
        {% if may_delete and not o.archived %}<button name="action" value="delete" class="ghost" onclick="return confirm('Удалить выбранные файлы?')">Удалить</button>{% endif %}
      </form>
      <div class="fgrid">
        {% for f in list %}{% set m = fmeta(f.name) %}
        <div class="fitem" data-id="{{ f.id }}" data-name="{{ f.name|lower }}" data-size="{{ f.size or 0 }}" data-kind="{{ m.kind }}" data-title="{{ f.name }}"
             data-view="{{ url_for('file_view', fid=f.id) }}" data-dl="{{ url_for('download', fid=f.id) }}" data-text="{{ url_for('file_text_view', fid=f.id) }}"
             data-big="{{ url_for('file_thumb', fid=f.id, s='big') }}" data-open="{{ url_for('file_open', fid=f.id) }}">
          <input type="checkbox" class="fsel" form="bulk-{{ kind }}" name="ids" value="{{ f.id }}" aria-label="Выбрать {{ f.name }}">
          <a class="fthumb" href="{{ url_for('download', fid=f.id) }}" data-open-viewer title="Открыть">
            {% if m.thumb %}<img loading="lazy" src="{{ url_for('file_view' if m.kind == 'svg' else 'file_thumb', fid=f.id) }}" alt="" onerror="this.hidden=true;this.nextElementSibling.hidden=false">{% endif %}<span class="fico fi-{{ m.cls }}" {{ 'hidden' if m.thumb }}><b>{{ m.label }}</b></span></a>
          <div class="fmeta"><a class="fname" href="{{ url_for('download', fid=f.id) }}" data-open-viewer title="{{ f.name }}">{{ f.name }}</a><span class="mute">{{ f.size|human }} · {{ f.uploaded }}</span></div>
          <div class="fact">
            <button type="button" class="ib" data-open-viewer title="Открыть" aria-label="Открыть">👁</button>
            <a class="ib" href="{{ url_for('download', fid=f.id) }}" title="Скачать" aria-label="Скачать">⬇</a>
            <details class="fmenu"><summary class="ib" title="Ещё" aria-label="Ещё действия">⋯</summary><div class="fmenu-list">
              {% if local %}<form method="post" action="{{ url_for('file_open', fid=f.id) }}"><button>🖥 Открыть на компьютере</button></form>
              <form method="post" action="{{ url_for('file_open', fid=f.id, mode='reveal') }}"><button>📂 Показать в папке</button></form>
              <button type="button" data-path="{{ fpath(o, f) }}" onclick="copyPath(this)">📋 Копировать путь</button>{% endif %}
              {% if user.role in ('manager', 'owner') %}{% if f.name.lower().endswith('.zip') %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}" onsubmit="return confirm('Распаковать архив в эту же папку? Сам архив будет удалён.')"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="unpack"><button>📦 Распаковать</button></form>
              {% elif o.archived %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}" onsubmit="return confirm('Сжать файл в ZIP в этой же папке? Исходный файл будет удалён.')"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="pack_each"><button>🗜 Сжать в ZIP</button></form>{% endif %}{% endif %}
              {% if kind != 'source' and 'source' in target_kinds %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="copy"><input type="hidden" name="target" value="source"><button>➕ В исходники портфолио</button></form>{% endif %}
              <form method="get" action="{{ url_for('preflight_page', fid=f.id) }}"><button>🔍 Техконтроль макета</button></form>
              {% if user.role in ('manager', 'owner') %}<form method="get" action="{{ url_for('compare_versions', fid=f.id) }}"><button>🆚 Сравнить версии</button></form>{% endif %}
              {% if may_delete and not o.archived %}<form method="post" action="{{ url_for('file_rename', fid=f.id) }}"><input type="hidden" name="name"><button type="button" data-name="{{ f.name }}" onclick="renameFile(this)">✎ Переименовать</button></form>
              <form method="post" action="{{ url_for('delete_file', fid=f.id) }}" onsubmit="return confirm('Удалить файл?')"><button class="danger">🗑 Удалить</button></form>{% endif %}
            </div></details>
          </div>
        </div>{% endfor %}
      </div>
      {% else %}<div class="empty">{{ hint }}</div>{% endif %}
      {% if may_upload and not o.archived %}<form class="dropform" method="post" action="{{ url_for('upload', oid=o.id, kind=kind) }}" enctype="multipart/form-data">
        <div class="drop"><label class="drop-zone">⬆ Перетащите файлы сюда или нажмите, чтобы выбрать<input type="file" name="files" multiple class="drop-file" aria-label="Выбрать файлы"></label><label class="pick-btn" title="Выбрать файлы">📁 Выбрать файлы<input type="file" name="files" multiple aria-label="Выбрать файлы"></label><label class="cam-btn" title="Снять фото">📷 Снять фото<input type="file" name="files" accept="image/*" capture="environment" aria-label="Снять фото"></label><button type="submit" class="drop-submit">Загрузить</button>
          <div class="prog" hidden><i></i><span></span></div></div></form>{% endif %}
      </div>
    </div>{% endmacro %}
    {{ files(materials, 'material', 'Материалы заказа', 'Вложений пока нет.', mgr, mgr) }}
    {{ files(results, 'result', 'Выполненные работы', 'Готовых работ пока нет. После загрузки статус станет «На проверке».', mgr or o.status != 'Выполнен', can_delete_result) }}
    {{ files(documents, 'document', 'Документы для клиента', 'Чеки, акты, договоры: клиент увидит их в кабинете в разделе «Документы».', mgr, mgr) }}
    {{ files(sources, 'source', 'Исходники для портфолио', 'Загрузите сюда фото готовой работы, скриншоты и тексты: из них агент соберёт портфолио.', True, True, 'cards') }}
    <div class="box taskbox collapsed" id="sec-tasks">
      <div class="fhead"><h2>Задачи</h2><span class="mute">Всего: {{ tasks|length }} · открыто: {{ tasks|selectattr('status','ne','Выполнена')|selectattr('status','ne','Отменена')|list|length }}</span></div>
      {% if tasks %}
      <table><tr><th></th><th>Задача</th><th>Исполнитель</th><th>Срок</th><th></th></tr>
      {% for t in tasks %}
      <tr>
        <td>
          <form method="post" action="{{ url_for('task_status', tid=t.id) }}" style="margin:0">
            <select name="status" aria-label="Статус задачи" onchange="this.form.submit()" style="width:auto;padding:3px 6px;font-size:12px">
              {% for s in TASK_STATUSES %}<option {{ 'selected' if s == t.status }}>{{ s }}</option>{% endfor %}</select>
          </form>
        </td>
        <td>
          <b>{{ t.title }}</b>{% if t.priority == 1 %} <span class="st soon">!</span>{% elif t.priority == -1 %} <span class="mute">↓</span>{% endif %}
          {% if t.description %}<br><span class="mute" style="font-size:12px">{{ t.description }}</span>{% endif %}
          {% if t.created %}<br><span class="mute" style="font-size:11px">создана {{ t.created[:10] }}{% if t.created_by %} · автор №{{ t.created_by }}{% endif %}</span>{% endif %}
        </td>
        <td class="mute">{{ t.assignee_name or '—' }}</td>
        <td class="mute">{{ t.due|ru_date }}</td>
        <td style="white-space:nowrap">
          {% if mgr or t.created_by == user.id or t.assignee_id == user.id %}
          <details class="fmenu"><summary class="ib" title="Ещё" aria-label="Ещё">⋯</summary><div class="fmenu-list">
            <details style="margin:0"><summary style="padding:8px 14px;cursor:pointer;font-size:14px">✎ Редактировать</summary>
              <form method="post" action="{{ url_for('task_edit', tid=t.id) }}" style="padding:8px 14px">
                <label>Название</label><input name="title" value="{{ t.title }}" required>
                <label>Описание</label><textarea name="description" rows="2">{{ t.description or '' }}</textarea>
                <label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for u in users %}<option value="{{ u.id }}" {{ 'selected' if u.id == t.assignee_id }}>{{ u.full_name }}{% if u.role=='manager' %} (менеджер){% endif %}</option>{% endfor %}</select>
                <div class="row"><div><label>Срок</label><input type="date" name="due" value="{{ t.due or '' }}"></div>
                <div><label>Приоритет</label><select name="priority"><option value="0" {{ 'selected' if t.priority==0 }}>Обычный</option><option value="1" {{ 'selected' if t.priority==1 }}>Высокий</option><option value="-1" {{ 'selected' if t.priority==-1 }}>Низкий</option></select></div></div>
                <button style="margin-top:8px">Сохранить</button>
              </form>
            </details>
            {% if mgr or t.created_by == user.id %}
            <form method="post" action="{{ url_for('task_delete', tid=t.id) }}" onsubmit="return confirm('Удалить задачу?')"><button class="danger">🗑 Удалить</button></form>
            {% endif %}
          </div></details>
          {% endif %}
        </td>
      </tr>
      {% endfor %}
      </table>
      {% else %}<div class="empty">Задач пока нет. Добавьте первую ниже.</div>{% endif %}
      {% if not o.archived %}
      <details style="margin-top:10px"><summary class="mute" style="cursor:pointer">+ Добавить задачу</summary>
        <form method="post" action="{{ url_for('task_add', oid=o.id) }}" style="margin-top:8px">
          <label>Название задачи</label><input name="title" required autofocus>
          <label>Описание (необязательно)</label><textarea name="description" rows="2"></textarea>
          <div class="row">
            <div><label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for u in users %}<option value="{{ u.id }}" {{ 'selected' if (not mgr and u.id == user.id) or (mgr and u.role=='executor' and loop.first) }}>{{ u.full_name }}{% if u.role=='manager' %} (менеджер){% endif %}</option>{% endfor %}</select></div>
            <div><label>Срок</label><input type="date" name="due"></div>
            <div><label>Приоритет</label><select name="priority"><option value="0">Обычный</option><option value="1">Высокий</option><option value="-1">Низкий</option></select></div>
          </div>
          <button>Добавить задачу</button>
        </form>
      </details>
      {% endif %}
    </div>

    {% if not agent.ready %}
    <details class="box foldbox" id="agent"><summary><h2>🤖 ИИ-агент</h2><span class="mute">не подключён</span></summary><div class="fold-body"><p class="mute" style="margin:0">Агент не подключён: {{ 'добавьте ключ API в разделе «ИИ-агент» (меню ☰).' if mgr else 'попросите менеджера добавить ключ API в разделе «ИИ-агент».' }}</p></div></details>
    {% else %}
    <div class="box collapsible" id="agent">
      <div class="fhead"><button type="button" class="collapse-btn" aria-expanded="true" aria-controls="agent" title="Свернуть/развернуть">▾</button><h2>🤖 ИИ-агент: сборка портфолио</h2></div>
      <div class="sec-body">
      {% if not o.archived %}
      <form method="post" action="{{ url_for('agent_run', oid=o.id) }}">
        <label>Образец стиля</label><select name="sample_id"><option value="">Без образца (стандартный макет)</option>{% for s in agent.samples %}{% if s.status == 'ready' %}<option value="{{ s.id }}" {{ 'selected' if s.active }}>{{ s.name }}</option>{% endif %}{% endfor %}</select>
        <label>Что учесть (необязательно)</label><textarea name="note" rows="2" placeholder="Например: две страницы, акцент на фирменном стиле"></textarea>
        <label class="chk" style="margin-top:8px"><input type="checkbox" name="use_results" checked> Брать изображения из «Выполненных работ»</label>
        <label class="chk"><input type="checkbox" name="use_materials"> Брать изображения из «Материалов заказа»</label>
        <p class="mute" style="margin:8px 0 2px">Форматы (можно несколько — каждый станет отдельным запросом к API):</p>
        <div style="display:flex;gap:4px 14px;flex-wrap:wrap">
          <label class="chk"><input type="checkbox" name="formats" value="sample" checked> Как образец</label>
          <label class="chk"><input type="checkbox" name="formats" value="square"> Квадрат 1:1</label>
          <label class="chk"><input type="checkbox" name="formats" value="story"> Сторис 9:16</label>
          <label class="chk"><input type="checkbox" name="formats" value="cover"> Обложка 16:9</label>
          <label class="chk"><input type="checkbox" name="formats" value="a4"> Лист A4</label>
        </div>
        <button {{ 'disabled' if agent.active }}>Собрать портфолио</button>
        <p class="mute" style="margin-bottom:0">Готовые страницы (JPG) сохраняются в папку портфолио этого заказа. Изображения отправляются в Anthropic API для анализа.</p></form>
      {% endif %}
      {% for r in agent.runs %}<div class="run"><div class="mute">{{ r.created|dt }} · {{ r.who }}{% if r.note %} · «{{ r.note }}»{% endif %}{% if r.parent_id %} · доработка{% endif %}</div>
        {% if r.status in ('queued', 'running') %}<p>⏳ <span id="agstep">{{ r.step }}</span></p>
        {% elif r.status == 'error' %}<p style="color:var(--warn)">Ошибка: {{ r.error }}</p>
        {% else %}<p>{{ r.comment }}</p><div class="thumbs">{% for fid in r.ids %}<a href="{{ url_for('download', fid=fid) }}"><img src="{{ url_for('download', fid=fid) }}" alt="Страница {{ loop.index }}"></a>{% endfor %}</div>
          {% if not o.archived and agent.ready %}<form method="post" action="{{ url_for('agent_refine', oid=o.id, rid=r.id) }}" class="row"><input name="note" placeholder="Что поправить? Например: крупнее заголовок" required><button style="margin:0;flex:none" {{ 'disabled' if agent.active }}>Доработать</button></form>{% endif %}{% endif %}
        {% if not o.archived and r.status not in ('queued', 'running') %}<form method="post" action="{{ url_for('agent_run_delete', oid=o.id, rid=r.id) }}" onsubmit="return confirm('Удалить результат вместе с файлами из портфолио?')"><button class="ghost" style="margin-top:8px">Удалить результат</button></form>{% endif %}</div>{% endfor %}
      </div>
    </div>
    {% endif %}
    {% if agent.active %}<script>(function p(){fetch('{{ url_for("agent_status", oid=o.id) }}').then(function(r){return r.json()}).then(function(j){if(j.active){var e=document.getElementById('agstep');if(e&&j.step)e.textContent=j.step;setTimeout(p,2500)}else{location.reload()}}).catch(function(){setTimeout(p,4000)})})();</script>{% endif %}
    <div id="portfolio">{{ files(portfolio, 'portfolio', 'Портфолио: ' ~ ('✔ добавлено' if portfolio else '✖ не добавлено'), 'Портфолио к этому заказу пока не добавлено. Загрузите примеры работы.', True, True, 'cards') }}</div>
  </div>
  <div>
    {% if cl %}<div class="box clbox"><h2>Клиент</h2>
      <div class="cl">
        {{ cphoto(cl, 'ph') }}
        <div class="cl-info">
          <div class="cl-name"><b>{% if mgr %}<a href="{{ url_for('client', cid=cl.id) }}">{{ cl.name }}</a>{% else %}{{ cl.name }}{% endif %}</b>{% if cl.regular %}<span class="st star">★ Постоянный</span>{% endif %}</div>
          {% if mgr %}
          <div class="cl-contacts">
            {% if cl.phone %}<span>Телефон: {{ cl.phone }}</span>{% endif %}
            {% if cl.email %}<span>E-mail: {{ cl.email }}</span>{% endif %}
            {% if cl.telegram %}<span>Telegram: <a href="{{ url_for('client_chat', cid=cl.id, kind='tg') }}">{{ cl.telegram }}</a></span>{% endif %}
            {% if cl.whatsapp %}<span>WhatsApp: <a href="{{ url_for('client_chat', cid=cl.id, kind='wa') }}">{{ cl.whatsapp }}</a></span>{% endif %}
            {% if not (cl.phone or cl.email or cl.telegram or cl.whatsapp) %}<span class="cl-empty">Контакты не указаны</span>{% endif %}
          </div>
          {% endif %}
        </div>
      </div>
      {% if mgr and cl.notes %}<p class="cl-notes">{{ cl.notes }}</p>{% endif %}
      {% if mgr and feedback %}<div style="margin-top:8px;padding:8px;border:1px solid var(--line);border-radius:8px"><b>Отзыв клиента:</b> {{ '★' * feedback.rating }}{{ '☆' * (5 - feedback.rating) }} <span class="mute">{{ feedback.created[:16] }}{% if feedback.author %} · {{ feedback.author }}{% endif %}</span>{% if feedback.text %}<p style="margin:4px 0 0;white-space:pre-wrap">{{ feedback.text }}</p>{% endif %}</div>{% endif %}
    </div>{% endif %}
    {% if mgr %}<details class="box paybox" id="paybox-{{ o.id }}">
      <summary><h2>💰 Оплата</h2><span class="mute paybox-summeta">{{ o.amount|money }} · оплачено {{ paid|money }} · остаток {{ (o.amount - paid)|money }}</span></summary>
      <div class="paybox-body">
      <div class="moneycards"><div><span>Стоимость</span><b>{{ o.amount|money }}</b></div>
        <div><span>Оплачено</span><b>{{ paid|money }}</b></div>
        <div><span>Остаток</span><b>{{ (o.amount - paid)|money }}</b></div></div>
      <form method="post" action="{{ url_for('order_finance', oid=o.id) }}"><label>Стоимость заказа, ₽</label><div class="row"><input name="amount" value="{{ '%.2f'|format(o.amount or 0) }}"><button style="margin:0;flex:none">Сохранить</button></div></form>
      <form method="post" action="{{ url_for('order_payment', oid=o.id) }}" style="margin-top:10px"><label>Добавить платёж</label>
        <div class="row"><input name="amount" placeholder="Сумма" style="max-width:120px"><input name="note" placeholder="Примечание"><button style="margin:0;flex:none">+</button></div></form>
      {% if rate and seconds %}<p class="mute" style="margin:8px 0 0">Часы по таймерам: {{ (seconds / 3600)|round(2) }} ч · себестоимость: {{ (seconds / 3600 * rate)|money }} · маржа: {{ (o.amount - seconds / 3600 * rate)|money }}</p>{% endif %}
      {% if payments %}<table style="margin-top:10px"><tr><th>Когда</th><th>Сумма</th><th>Прим.</th><th></th></tr>
      {% for p in payments %}<tr><td class="mute" style="font-size:12px">{{ p.created[:16] }}</td><td>{{ p.amount|money }}</td><td class="mute">{{ p.note or '' }}</td>
        <td><form method="post" action="{{ url_for('payment_delete', pid=p.id) }}"><button class="ghost">✕</button></form></td></tr>{% endfor %}</table>{% endif %}
      <div class="payopen-row"><a class="tl payopen" href="{{ url_for('pay_page', token=pay_token) }}" target="_blank" rel="noopener">💳 Открыть страницу оплаты ↗</a>{% if not pay_url %} <span class="mute">шаблон ссылки задаётся в Настройках</span>{% endif %}</div>
      {% if pay_url %}<p class="mute" style="margin:6px 0 0">Ссылка на оплату: <input readonly value="{{ pay_url }}" onclick="this.select()" style="font-size:12px"></p>
      <p style="margin:8px 0 0"><img src="{{ url_for('pay_qr', token=pay_token) }}" alt="QR-код для оплаты" width="140" height="140" style="border:1px solid var(--line);border-radius:8px;background:#fff;padding:4px"></p>{% endif %}
      <form method="post" action="{{ url_for('order_pay_new', oid=o.id) }}" style="margin-top:6px" onsubmit="return confirm('Старая ссылка и QR-код перестанут работать. Выпустить новую?')"><span class="mute">Ссылка действует до {{ pay_until }}</span> <button class="ghost" style="margin:0 0 0 6px">Новая ссылка</button></form>
      {% if yk_on %}<form method="post" action="{{ url_for('order_pay_check', oid=o.id) }}" style="margin-top:6px"><span class="mute">Онлайн-оплата ЮKassa подключена</span> <button class="ghost" style="margin:0 0 0 6px">Проверить оплату</button></form>{% endif %}
      <h2 style="margin-top:18px">Затраты и маржа</h2>
      {% if costs %}<table><tr><th>Затрата</th><th>Сумма</th><th></th></tr>
      {% for c in costs %}<tr><td>{{ c.title }}</td><td>{{ c.amount|money }}</td><td><form method="post" action="{{ url_for('cost_delete', cid=c.id) }}"><button class="ghost">✕</button></form></td></tr>{% endfor %}</table>{% endif %}
      <form method="post" action="{{ url_for('cost_add', oid=o.id) }}" class="row" style="margin-top:8px"><input name="title" placeholder="Материалы, подрядчик, доставка" required><input name="amount" placeholder="Сумма" style="max-width:120px"><button style="margin:0;flex:none">+</button></form>
      <p class="mute" style="margin:8px 0 0">Время по таймерам: {{ margin.hours|round(2) }} ч{% if margin.rate %} · {{ margin.rate|money }}/ч = {{ margin.time_cost|money }}{% endif %}{% if margin.extra %} · затраты {{ margin.extra|money }}{% endif %}<br>
        Себестоимость: <b>{{ margin.cost|money }}</b> · маржа: <b style="color:{{ 'var(--warn)' if margin.margin < 0 else 'var(--accent)' }}">{{ margin.margin|money }}</b></p></div></details>
      <script>(function(){var d=document.getElementById('paybox-{{ o.id }}');if(!d)return;var k='paybox-{{ o.id }}';try{d.open=localStorage.getItem(k)!=='0';}catch(e){d.open=true;}d.addEventListener('toggle',function(){try{localStorage.setItem(k,d.open?'1':'0');}catch(e){}});})();</script>
    <details class="box foldbox docbox" id="docbox"><summary><h2>📄 Документы</h2><span class="mute">{{ o.quote_kind or 'КП' }} · {{ o.quote_status or 'Черновик' }}</span></summary>
      <div class="fold-body doclist">
        {% if o.quote_client_status %}<p class="mute" style="margin:0 0 8px">Клиент в кабинете: {% if o.quote_client_status == 'approved' %}✅ согласовал состав работ и сумму{% if o.quote_client_at %} ({{ o.quote_client_at[:16] }}){% endif %}{% else %}✏️ просит изменить состав: {{ o.quote_client_note }}{% endif %}</p>{% endif %}
        <div class="docrow"><a class="docmain" href="{{ url_for('quote_page', oid=o.id) }}"><span class="docic">📄</span><span>{{ o.quote_kind or 'КП' }} {{ o.quote_no or '' }}<small>{{ o.quote_status or 'Черновик' }}</small></span></a><span class="docsub"><a href="{{ url_for('quote_pdf', oid=o.id) }}">PDF</a><a href="{{ url_for('quote_doc', oid=o.id) }}">Документ</a></span></div>
        <div class="docrow"><a class="docmain" href="{{ url_for('doc_tpl_page', oid=o.id, kind='contract') }}"><span class="docic">📝</span><span>Договор</span></a></div>
        <div class="docrow"><a class="docmain" href="{{ url_for('doc_tpl_page', oid=o.id, kind='act') }}"><span class="docic">✅</span><span>Акт</span></a><span class="docsub"><a href="{{ url_for('act_pdf', oid=o.id) }}">PDF</a></span></div>
        <div class="docrow"><a class="docmain" href="{{ url_for('doc_tpl_page', oid=o.id, kind='invoice') }}"><span class="docic">🧾</span><span>Счёт</span></a></div>
      </div></details>{% endif %}
    {% if feed is defined %}<details class="box foldbox chatbox" id="chat">
      <summary><h2>💬 История общения</h2><span class="mute">{{ feed|length }} событий</span></summary>
      <div class="fold-body chatbody">
      {% if feed %}<div class="chatlog">
      {% for it in feed %}{% if it.kind == 'msg' %}<div class="chatmsg {{ 'me' if it.author_type=='manager' else '' }}"><b>{{ it.author }} · {{ it.at }}</b><span class="t">{{ it.text }}</span></div>{% else %}<div class="chatout" title="{{ it.text }}">{{ '✔' if it.status == 'ok' else ('✎' if it.status == 'manual' else '✖') }} {{ it.label }} · {{ it.at[:16] }}{% if it.error %} · {{ it.error }}{% endif %}</div>{% endif %}{% endfor %}
      </div>{% else %}<p class="mute" style="margin:0 0 10px">Сообщений пока нет.</p>{% endif %}
      {% if qreplies %}<div class="chatqr">{% for q in qreplies %}<button type="button" class="ghost" style="color:var(--ink)" onclick='document.getElementById("chattext").value={{ q.text|tojson }}'>{{ q.text[:38] }}{{ '…' if q.text|length > 38 }}</button>{% endfor %}</div>{% endif %}
      <form method="post" action="{{ url_for('add_message', oid=o.id) }}"><textarea id="chattext" name="text" rows="2" placeholder="Сообщение клиенту..."></textarea><div class="chatsend"><button type="submit">Отправить</button></div></form>
      <details style="margin-top:8px"><summary class="mute" style="cursor:pointer">＋ Сохранить быстрый ответ</summary>
        <form method="post" action="{{ url_for('quick_reply_add') }}" class="row" style="margin-top:6px"><input name="text" placeholder="Например: Макет готов, посмотрите, пожалуйста" required><button style="margin:0;flex:none">Сохранить</button></form>
        {% for q in qreplies %}<form method="post" action="{{ url_for('quick_reply_delete', qid=q.id) }}" style="display:inline"><button class="ghost" style="font-size:11px;margin-top:4px">✕ {{ q.text[:30] }}</button></form>{% endfor %}
      </details>
      </div>
    </details>{% endif %}
    {% if o.archived %}<div class="box"><h2>📦 Заказ в архиве</h2>
      <p class="mute">С {{ o.archived_at|dt }} · {{ 'автоматически' if o.archive_reason == 'auto' else 'вручную' }}.<br>Файлы можно смотреть и скачивать. Чтобы менять заказ и загружать файлы, восстановите его.</p>
      <p class="path">{{ base }}</p>
      <form method="post" action="{{ url_for('order_restore', oid=o.id) }}"><button>Восстановить заказ</button></form>
      {% if mgr %}<form method="post" action="{{ url_for('order_pack', oid=o.id) }}" onsubmit="return confirm('Сжать все файлы заказа в ZIP (по одному архиву на раздел, в тех же папках)? Исходные файлы будут удалены.')"><button class="ghost" style="margin-top:8px" title="Все файлы заказа в ZIP, по одному архиву на раздел">🗜 Сжать все файлы заказа в ZIP</button></form>
      <form method="post" action="{{ url_for('open_folder', oid=o.id) }}"><button class="ghost" style="margin-top:8px">Открыть папку архива</button></form>
      <form method="post" action="{{ url_for('delete_order', oid=o.id) }}" onsubmit="return confirm('Удалить заказ и его файлы навсегда?')"><button class="ghost" style="margin-top:8px">Удалить навсегда</button></form>{% endif %}</div>{% endif %}
    {% if mgr and not o.archived %}
    <dialog id="editorder" class="dlg dlg-wide" aria-label="Редактировать заказ">
      <form id="editorderform" method="post" action="{{ url_for('edit', oid=o.id) }}">
        <div class="dlg-h"><h2>Заказ №{{ o.id }}</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()" aria-label="Закрыть">✕</button></div>
        <label>Название</label><input name="title" value="{{ o.title }}" required>
        <div class="dlg-row"><div><label>Клиент</label><select name="client_id"><option value="">Не выбран</option>{% for c in cls %}<option value="{{ c.id }}" {{ 'selected' if c.id == o.client_id }}>{{ '★ ' if c.regular }}{{ c.name }}</option>{% endfor %}</select></div>
          <div><label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if e.id == o.assignee_id }}>{{ e.full_name }}</option>{% endfor %}</select></div></div>
        <div class="dlg-row"><div><label>Источник</label><select name="source"><option value="">Не указан</option>{% for s in ORDER_SOURCES %}<option {{ 'selected' if o.source == s }}>{{ s }}</option>{% endfor %}</select></div>
          <div><label>Срок сдачи</label><input type="date" name="deadline" value="{{ o.deadline or '' }}"></div></div>
        <div class="dlg-row"><div><label>Статус</label><select name="status">{% for s in statuses %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select></div>
          <div><label>Повтор каждые, дней (0 — не повторять)</label><input name="repeat_days" inputmode="numeric" value="{{ o.repeat_days or 0 }}"></div></div>
        <label>Теги (через запятую)</label><input name="tags" value="{{ o.tags or '' }}" placeholder="срочно, визитки, повторный">
        <label>Описание и требования</label><textarea name="description" rows="5">{{ o.description or '' }}</textarea>
        <button>Сохранить</button>
        <p class="mute" style="margin:10px 0 0">Создан {{ o.created }}</p><p class="path" style="margin:4px 0 0">{{ base }}</p>
      </form>
    </dialog>
    <details class="box foldbox morebox" id="morebox">
      <summary><h2>⋯ Ещё</h2><span class="mute">ссылка клиенту, шаблоны, экспорт, архив, удаление</span></summary>
      <div class="fold-body">
      {% if user.role in ('manager', 'owner') %}<form method="post" action="{{ url_for('share_order', oid=o.id) }}" style="margin:0 0 10px"><button class="ghost" style="color:var(--ink);margin:0">Поделиться с клиентом (ссылка)</button></form>{% endif %}
      <div id="share" style="margin-bottom:12px;padding:10px;background:var(--bg);border:1px solid var(--line);border-radius:10px">
        <b>Ссылка для клиента</b>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px">
          <input id="shareUrlInput" value="{{ share_url }}" readonly style="flex:1;min-width:180px;font-size:12px">
          <button type="button" class="ghost" style="color:var(--ink);margin:0" onclick="copyShareUrl()">Копировать</button>
          <span id="shareCopied" style="color:var(--accent);font-size:12px;display:none">Скопировано!</span>
        </div>
        <p class="mute" style="margin:6px 0">
          {% if o.share_revoked %}<span style="color:var(--warn)">Ссылка отключена.</span>
          {% elif o.share_expires %}Действует до {{ o.share_expires }}.
          {% else %}Бессрочная ссылка.{% endif %}
          {% if o.share_pin_hash %} Защищена кодом.{% endif %}
          <a href="{{ url_for('share_log', oid=o.id) }}">Журнал доступа</a>
        </p>
        <details><summary class="mute" style="cursor:pointer">Настроить доступ</summary>
          <form method="post" action="{{ url_for('share_settings', oid=o.id) }}" style="margin-top:8px">
            <div class="row"><div><label>Действует, дней (0 — бессрочно)</label><input name="days" type="number" min="0" max="3650" value="0"></div>
              <div><label>Код доступа (пусто — без кода)</label><input name="pin" placeholder="например, 1234"></div></div>
            <label class="chk"><input type="checkbox" name="revoke" {{ 'checked' if o.share_revoked }}> Отключить ссылку</label>
            <label class="chk"><input type="checkbox" name="clear_pin"> Убрать код доступа</label>
            <button>Сохранить настройки ссылки</button></form></details>
      </div>
      <script>function copyShareUrl(){var i=document.getElementById('shareUrlInput');i.select();var ok=false;try{if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(i.value);ok=true}}catch(e){}if(!ok){try{ok=document.execCommand('copy')}catch(e){ok=false}}var s=document.getElementById('shareCopied');if(ok){s.style.display='inline';setTimeout(function(){s.style.display='none'},2000)}else{prompt('Скопируйте ссылку:',i.value)}}</script>
      <form method="post" action="{{ url_for('order_repeat', oid=o.id) }}" class="row" style="margin-bottom:10px">
        <input name="days" inputmode="numeric" value="{{ o.repeat_days or 7 }}" aria-label="Срок копии, дней" style="max-width:120px">
        <button class="ghost" style="color:var(--ink);margin:0">Создать копию заказа (задачи и КП переносятся)</button></form>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <form method="post" action="{{ url_for('open_folder', oid=o.id) }}" style="margin:0"><button class="ghost" style="color:var(--ink);margin:0">📂 Открыть папку заказа</button></form>
        <form method="post" action="{{ url_for('order_template_save', oid=o.id) }}" id="frm-tpl" style="margin:0"><button class="ghost" style="color:var(--ink);margin:0" title="Сохранить описание, задачи и позиции КП как шаблон">📋 В шаблоны</button></form>
        <form method="post" action="{{ url_for('export_order', oid=o.id) }}" id="frm-export" style="margin:0"><button class="ghost" style="color:var(--ink);margin:0">⬇ Экспорт в ZIP</button></form>
      </div>
      <div class="box" id="sec-archive" style="margin:0 0 10px;padding:12px"><h2>📦 Архив</h2><p class="mute">{{ arch_note }}</p>
        <form method="post" action="{{ url_for('order_archive', oid=o.id) }}" onsubmit="return confirm('Отправить заказ в архив? Файлы переедут в папку архива, заказ можно будет восстановить.')"><button>Отправить в архив</button></form>
        <form method="post" action="{{ url_for('order_keep', oid=o.id) }}"><button class="ghost" style="margin-top:8px">{{ 'Снять закрепление' if o.keep else 'Не архивировать автоматически' }}</button></form></div>
      <form method="post" action="{{ url_for('delete_order', oid=o.id) }}" id="frm-del" onsubmit="return confirm('Удалить заказ и все его файлы на диске?')"><button class="ghost">🗑 Удалить заказ вместе с папкой</button></form>
      </div>
    </details>
    {% else %}
    <div class="box"><h2>Заказ №{{ o.id }}: {{ o.title }}</h2>
      <p class="mute">Срок: {{ o.deadline|ru_date }}<br>Статус: <span class="st st-{{ o.status }}">{{ o.status }}</span></p>
      <p style="white-space:pre-wrap">{{ o.description or 'Описание не заполнено.' }}</p>
      {% if o.archived %}{% elif o.status != 'Выполнен' %}<form method="post" action="{{ url_for('set_status', oid=o.id) }}" class="row">
        <select name="status">{% for s in ['В работе', 'На проверке'] %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select><button style="margin:0">Сменить статус</button></form>
      {% else %}<p class="mute">Заказ принят менеджером.</p>{% endif %}
    </div>
    {% endif %}
    <details class="box foldbox" id="sec-checklist">
      <summary><h2>✅ Чек-лист готовности</h2><span class="mute">{% if checklist %}Готово {{ checklist|selectattr('done')|list|length }} из {{ checklist|length }}{% else %}не заполнен{% endif %}</span></summary>
      <div class="fold-body">
      {% if checklist %}
      {% set cd = checklist|selectattr('done')|list|length %}
      <p class="mute">Готово: <b>{{ cd }} из {{ checklist|length }}</b>{% if cd == checklist|length %} — заказ готов к сдаче{% endif %}</p>
      <div style="height:8px;background:var(--line);border-radius:99px;overflow:hidden;margin:6px 0 10px"><i style="display:block;height:100%;width:{{ (cd * 100 / checklist|length)|round|int }}%;background:var(--accent)"></i></div>
      <table class="clist"><tr><th style="width:44px"></th><th>Пункт</th><th>Отмечено</th>{% if mgr and not o.archived %}<th></th>{% endif %}</tr>
      {% for c in checklist %}<tr>
        <td>{% if user.role in ('manager', 'owner') or (user.role == 'executor' and o.assignee_id == user.id) %}<form method="post" action="{{ url_for('checklist_toggle', iid=c.id) }}" style="margin:0"><button class="ghost" title="{{ 'Снять отметку' if c.done else 'Отметить' }}" style="padding:2px 8px;margin:0">{{ '✅' if c.done else '⬜' }}</button></form>{% else %}{{ '✅' if c.done else '⬜' }}{% endif %}</td>
        <td{% if c.done %} style="text-decoration:line-through;opacity:.65"{% endif %}>{{ c.title }}</td>
        <td class="mute">{{ (c.done_at or '')[:16] }}</td>
        {% if mgr and not o.archived %}<td><form method="post" action="{{ url_for('checklist_delete', iid=c.id) }}" style="margin:0"><button class="ghost" title="Удалить пункт">✕</button></form></td>{% endif %}
      </tr>{% endfor %}</table>
      {% if mgr and not o.archived %}<form method="post" action="{{ url_for('checklist_add', oid=o.id) }}" class="row clist-add" style="margin-top:10px"><input name="title" placeholder="Свой пункт чек-листа" required><button style="margin:0;flex:none">+</button></form>{% endif %}
      {% elif mgr and not o.archived %}
      <p class="mute">Стандартные пункты: ТЗ, материалы, проверка, согласование, оплата, передача файлов.</p>
      <form method="post" action="{{ url_for('checklist_init', oid=o.id) }}"><button>Добавить чек-лист готовности</button></form>
      {% else %}<p class="mute">Чек-лист не заполнен.</p>{% endif %}
      </div>
    </details>
    <details class="box hist foldbox" id="sec-history">
      <summary><h2>История изменений</h2><span class="mute">{{ audit_rows|length }} записей</span></summary>
      <div class="fold-body">
      {% if mgr %}<p style="margin:0 0 8px"><a href="{{ url_for('audit_page', entity='order', eid=o.id) }}">Весь журнал по заказу →</a></p>{% endif %}
      {% if audit_rows %}<div class="wrap"><table><tr><th>Когда</th><th>Кто</th><th>Действие</th><th>Было → стало</th><th>Примечание</th><th></th></tr>
      {% for a in audit_rows %}<tr><td class="mute" style="white-space:nowrap">{{ a.at }}</td><td>{{ a.username or '—' }}</td><td>{{ a.action }}</td><td class="mute">{{ a.old_value or '' }}{% if a.new_value %} → {{ a.new_value }}{% endif %}</td><td class="mute">{% if a.note %}<span class="hnote">Примечание: </span>{{ a.note }}{% endif %}</td><td>{% if mgr and not o.archived and a.action == 'status' or (mgr and not o.archived and a.action == 'edit' and a.note in ('название','срок','исполнитель')) %}<form method="post" action="{{ url_for('order_rollback', oid=o.id, aid=a.id) }}" style="display:inline;margin:0" onsubmit="return confirm('Вернуть прежнее значение?')"><button class="ghost" style="padding:2px 8px;font-size:12px;margin:0" title="Вернуть значение «{{ a.old_value or '—' }}»">↩ Вернуть</button></form>{% endif %}</td></tr>{% endfor %}</table></div>
      {% else %}<div class="empty">Изменений пока нет.</div>{% endif %}
      </div>
    </details>
  </div>
</div>
<script>
(function(){
window.openFold=function(id,anchor){var d=document.getElementById(id);if(!d)return true;if(d.tagName==='DETAILS')d.open=true;var t=(anchor&&document.getElementById(anchor))||d;setTimeout(function(){try{t.scrollIntoView({behavior:'smooth',block:'start'})}catch(e){}},30);var m=document.getElementById('osummore');if(m)m.open=false;return false};
window.submitFrm=function(id){var f=document.getElementById(id);if(!f)return;if(f.requestSubmit)f.requestSubmit();else f.submit()};
document.addEventListener('click',function(e){var m=document.getElementById('osummore');if(m&&m.open&&!m.contains(e.target))m.open=false});
function openHash(){var id=location.hash.replace('#','');var d=document.getElementById(id);if(d&&d.tagName==='DETAILS'&&d.classList.contains('foldbox'))d.open=true}
openHash();window.addEventListener('hashchange',openHash);
var ch=document.getElementById('chat');if(ch&&window.innerWidth>760)ch.open=true;
})();
</script>
{% endif %}
</main>
{% if user %}<script>
(function(){
 function bar(on){var b=document.getElementById('offbar');if(!b){b=document.createElement('div');b.id='offbar';b.style.cssText='position:fixed;left:0;right:0;bottom:0;z-index:9999;background:#8a5a00;color:#fff;text-align:center;padding:10px 14px;font:600 14px system-ui';document.body.appendChild(b)}b.textContent='Нет сети. Показаны сохранённые страницы. Связь восстановится — страница обновится сама.';b.style.display=on?'block':'none'}
 if(!navigator.onLine)bar(true);
 window.addEventListener('offline',function(){bar(true)});
 window.addEventListener('online',function(){location.reload()});
})();
(function(){
 if(!('Notification' in window))return;
 var KEY='notif_last',last=null;try{last=localStorage.getItem(KEY)}catch(e){}
 function poll(){if(document.hidden)return;
  fetch('/api/notif',{cache:'no-store'}).then(function(r){return r.json()}).then(function(j){
   if(!j||typeof j.n!=='number')return;
   if(last!==null&&j.n>Number(last)&&Notification.permission==='granted'&&j.title){
    try{var nn=new Notification('Панель заказов',{body:j.title,tag:'orders'});nn.onclick=function(){window.focus();if(j.link)window.location.href=j.link;nn.close()}}catch(e){}}
   last=j.n;try{localStorage.setItem(KEY,String(last))}catch(e){}}).catch(function(){})}
 setTimeout(poll,3000);setInterval(poll,60000);
 window.askNotify=function(){if(Notification.permission!=='granted')Notification.requestPermission().then(function(p){if(p==='granted')poll()});else alert('Уведомления уже включены')};
})();
</script>
<script>
document.addEventListener('keydown',function(e){
 if(e.ctrlKey||e.metaKey||e.altKey)return;
 var t=e.target||{};if(t.tagName==='INPUT'||t.tagName==='TEXTAREA'||t.tagName==='SELECT'||t.isContentEditable)return;
 if(e.key==='/'){var q=document.querySelector('input[name="q"]');if(q){e.preventDefault();q.focus();q.select();}}
 else if(e.key==='n'||e.key==='т'){var d=document.getElementById('newdlg');if(d&&d.showModal){e.preventDefault();d.showModal();}}
 else if(e.key==='g'||e.key==='п'){location.href='/';}
});
</script>{% endif %}
{% if view == 'order' %}
<div id="viewer" class="viewer" hidden role="dialog" aria-modal="true" aria-label="Просмотр файла">
  <div class="v-bar"><span id="v-title"></span><span id="v-count" class="mute"></span><span id="v-info" class="mute"></span><span class="v-sp"></span>
    {% if local %}<button type="button" id="v-open">🖥 Открыть на компьютере</button>{% endif %}<a id="v-dl" href="#">⬇ Скачать</a><button type="button" id="v-close" aria-label="Закрыть">✕</button></div>
  <button type="button" class="v-nav v-prev" aria-label="Предыдущий">‹</button><div id="v-body"></div><button type="button" class="v-nav v-next" aria-label="Следующий">›</button>
</div>
<script>
(function(){
function $(s,r){return (r||document).querySelector(s)}function $$(s,r){return Array.prototype.slice.call((r||document).querySelectorAll(s))}
function mark(sec){$$('.fmode button',sec).forEach(function(b){b.classList.toggle('on',b.dataset.m===sec.dataset.mode)})}
$$('.fsec').forEach(function(sec){
  var key='fmode:'+sec.dataset.kind,saved=null;try{saved=localStorage.getItem(key)}catch(e){}
  if(saved)sec.dataset.mode=saved;mark(sec);
  $$('.fmode button',sec).forEach(function(b){b.onclick=function(){sec.dataset.mode=b.dataset.m;try{localStorage.setItem(key,b.dataset.m)}catch(e){}mark(sec)}});
  var grid=$('.fgrid',sec),s=$('.fsearch',sec),so=$('.fsort',sec),bar=$('.bulkbar',sec);
  function apply(){if(!grid)return;var q=(s?s.value:'').toLowerCase(),items=$$('.fitem',grid);
    items.forEach(function(i){i.style.display=i.dataset.name.indexOf(q)>-1?'':'none'});
    if(so){var k=so.value;items.sort(function(a,b){if(k==='name')return a.dataset.name.localeCompare(b.dataset.name);if(k==='size')return b.dataset.size-a.dataset.size;var d=a.dataset.id-b.dataset.id;return k==='old'?d:-d});items.forEach(function(i){grid.appendChild(i)})}}
  if(s)s.oninput=apply;if(so)so.onchange=apply;
  function upd(){if(!bar)return;var sel=$$('.fsel',sec).filter(function(c){return c.checked});bar.hidden=!sel.length;$('.bcount',bar).textContent='Выбрано: '+sel.length;
    var vis=$$('.fsel',sec).filter(function(c){return c.closest('.fitem').style.display!=='none'});$('.fall',bar).checked=vis.length>0&&vis.every(function(c){return c.checked})}
  sec.addEventListener('change',function(e){var t=e.target;
    if(t.classList.contains('fsel')){t.closest('.fitem').classList.toggle('picked',t.checked);upd()}
    else if(t.classList.contains('fall')){$$('.fsel',sec).forEach(function(c){if(c.closest('.fitem').style.display!=='none'){c.checked=t.checked;c.closest('.fitem').classList.toggle('picked',c.checked)}});upd()}});
  var form=$('.dropform',sec);
  if(form){var prog=$('.prog',form);
    function allFiles(){var out=[];$$('input[type=file]',form).forEach(function(i){for(var k=0;k<i.files.length;k++)out.push(i.files[k])});return out}
    function compressImg(f){return new Promise(function(ok){
      try{
        if(!f||f.type.indexOf('image/')!==0||/gif|svg/.test(f.type)||f.size<900000){ok(f);return}
        var url=URL.createObjectURL(f),img=new Image();
        img.onload=function(){try{
          var mx=2400,w=img.naturalWidth||img.width,h=img.naturalHeight||img.height;
          if(!w||!h||(w<=mx&&h<=mx&&f.size<2500000)){URL.revokeObjectURL(url);ok(f);return}
          var k=Math.min(1,mx/Math.max(w,h));w=Math.round(w*k);h=Math.round(h*k);
          var cv=document.createElement('canvas');cv.width=w;cv.height=h;var cx=cv.getContext('2d');
          cx.fillStyle='#fff';cx.fillRect(0,0,w,h);cx.drawImage(img,0,0,w,h);
          cv.toBlob(function(bl){try{URL.revokeObjectURL(url)}catch(e){}
            if(!bl||bl.size>=f.size){ok(f);return}
            var nm=(f.name||'photo').replace(/\\.[^.]+$/,'')+'.jpg';
            try{ok(new File([bl],nm,{type:'image/jpeg',lastModified:Date.now()}))}catch(e){ok(f)}
          },'image/jpeg',0.82);
        }catch(e){try{URL.revokeObjectURL(url)}catch(_){}ok(f)}};
        img.onerror=function(){try{URL.revokeObjectURL(url)}catch(e){}ok(f)};
        img.src=url;
      }catch(e){ok(f)}
    })}
    function send(files){var list=Array.prototype.slice.call(files||[]);if(!list.length)return;
      prog.hidden=false;var sp=prog.querySelector('span');if(sp)sp.textContent='Подготовка фото…';
      Promise.all(list.map(compressImg)).then(function(out){
      var fd=new FormData();fd.append('_csrf','{{ csrf_token() }}');for(var i=0;i<out.length;i++)fd.append('files',out[i]);
      var x=new XMLHttpRequest();x.open('POST',form.action);x.setRequestHeader('X-Requested-With','XMLHttpRequest');
      x.upload.onprogress=function(e){if(e.lengthComputable){var p=Math.round(e.loaded*100/e.total);$('i',prog).style.width=p+'%';if(sp)sp.textContent=p+'%'}};
      x.onload=function(){var j=null;try{j=JSON.parse(x.responseText)}catch(e){}if(j&&j.ok===false){alert(j.msg||'Ошибка загрузки');prog.hidden=true;return}location.hash='sec-'+sec.dataset.kind;location.reload()};x.onerror=function(){alert('Ошибка загрузки файлов');prog.hidden=true};x.send(fd)})}
    form.addEventListener('submit',function(e){e.preventDefault();send(allFiles())});
    $$('input[type=file]',form).forEach(function(inp){inp.addEventListener('change',function(){if(inp.files&&inp.files.length)send(inp.files)})});
    function hasFiles(e){return e.dataTransfer&&Array.prototype.indexOf.call(e.dataTransfer.types,'Files')>-1}
    ['dragenter','dragover'].forEach(function(n){sec.addEventListener(n,function(e){if(hasFiles(e)){e.preventDefault();sec.classList.add('dragging')}})});
    sec.addEventListener('dragleave',function(e){if(!sec.contains(e.relatedTarget))sec.classList.remove('dragging')});
    sec.addEventListener('drop',function(e){sec.classList.remove('dragging');if(hasFiles(e)){e.preventDefault();send(e.dataTransfer.files)}})}
});
$$('details.fmenu').forEach(function(d){                // меню «⋯» не обрезается прокруткой списка файлов
  var l=d.querySelector('.fmenu-list'),s=d.querySelector('summary');
  function place(){var r=s.getBoundingClientRect(),h=l.offsetHeight;
    l.style.position='fixed';l.style.left='auto';l.style.right=(window.innerWidth-r.right)+'px';
    l.style.top=(r.bottom+4+h>window.innerHeight-8?Math.max(8,r.top-h-4):r.bottom+4)+'px'}
  d.addEventListener('toggle',function(){if(!d.open){l.style.position='';l.style.top='';l.style.right='';return}place()});
  var g=d.closest('.fgrid');if(g)g.addEventListener('scroll',function(){d.open=false},{passive:true})});
var V=$('#viewer'),body=$('#v-body'),cur=[],idx=0;
function show(){var it=cur[idx],k=it.dataset.kind,el;body.innerHTML='';$('#v-title').textContent=it.dataset.title;$('#v-count').textContent=(idx+1)+' из '+cur.length;$('#v-dl').href=it.dataset.dl;$('#v-info').textContent='';
  if(k==='image'||k==='svg'||k==='raster'){el=document.createElement('img');el.src=k==='raster'?it.dataset.big:it.dataset.view;el.className='v-img';el.onclick=function(){el.classList.toggle('zoom')};
    el.onload=function(){$('#v-info').textContent=el.naturalWidth+'×'+el.naturalHeight+' px'};el.onerror=function(){body.innerHTML='<p class="v-msg">Не удалось показать файл. PSD и AI видны, только если в них сохранён композит (PSD) или совместимость с PDF (AI). Файл можно скачать или открыть на компьютере.</p>'}}
  else if(k==='pdf'){el=document.createElement('iframe');el.src=it.dataset.view;el.className='v-frame'}
  else if(k==='video'){el=document.createElement('video');el.src=it.dataset.view;el.controls=true;el.className='v-media'}
  else if(k==='audio'){el=document.createElement('audio');el.src=it.dataset.view;el.controls=true}
  else if(k==='text'){el=document.createElement('pre');el.className='v-text';el.textContent='Загрузка…';
    fetch(it.dataset.text).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(t){el.textContent=t||'(файл пуст)'}).catch(function(){el.textContent='Не удалось прочитать файл.'})}
  else{el=document.createElement('p');el.className='v-msg';el.textContent='Просмотр этого типа файла недоступен. Его можно скачать или открыть на компьютере.'}
  body.appendChild(el)}
function step(d){idx=(idx+d+cur.length)%cur.length;show()}
function closeV(){V.hidden=true;body.innerHTML='';document.body.classList.remove('noscroll')}
document.addEventListener('click',function(e){
  var t=e.target.closest('[data-open-viewer]');
  if(t){e.preventDefault();var item=t.closest('.fitem');cur=$$('.fitem',item.closest('.fsec')).filter(function(i){return i.style.display!=='none'});idx=cur.indexOf(item);show();V.hidden=false;document.body.classList.add('noscroll');return}
  $$('details.fmenu[open]').forEach(function(d){if(!d.contains(e.target))d.removeAttribute('open')})});
$('#v-close').onclick=closeV;$('.v-prev').onclick=function(){step(-1)};$('.v-next').onclick=function(){step(1)};
V.addEventListener('click',function(e){if(e.target===V||e.target===body)closeV()});
document.addEventListener('keydown',function(e){if(V.hidden)return;if(e.key==='Escape')closeV();else if(e.key==='ArrowLeft')step(-1);else if(e.key==='ArrowRight')step(1)});
var ob=$('#v-open');if(ob)ob.onclick=function(){fetch(cur[idx].dataset.open,{method:'POST',headers:{'X-Requested-With':'XMLHttpRequest'}}).then(function(r){return r.json()}).then(function(j){if(!j.ok)alert(j.msg)}).catch(function(){alert('Не удалось открыть файл')})};
window.copyPath=function(b){var p=b.dataset.path;(navigator.clipboard?navigator.clipboard.writeText(p):Promise.reject()).then(function(){b.textContent='✔ Скопировано'},function(){prompt('Путь к файлу:',p)})};
window.renameFile=function(b){var n=prompt('Новое имя файла',b.dataset.name);if(n&&n!==b.dataset.name){b.form.querySelector('input[name=name]').value=n;b.form.submit()}};
// автообновление: файлы, добавленные или удалённые прямо в папке заказа, появляются здесь сами
var SIG='{{ fsig }}',SURL='{{ url_for("files_sig", oid=o.id) }}';
function busy(){return !V.hidden||$$('.prog').some(function(p){return !p.hidden})||$$('.fsel').some(function(c){return c.checked})||$$('details.fmenu[open]').length>0||$$('input[type=file]').some(function(i){return i.files&&i.files.length})||$$('input:not([type=file]):not([type=checkbox]),textarea').some(function(i){return i.value!==i.defaultValue})}
function poll(){if(document.hidden)return;fetch(SURL,{headers:{'X-Requested-With':'XMLHttpRequest'},cache:'no-store'}).then(function(r){return r.json()}).then(function(j){if(j&&j.sig&&j.sig!==SIG&&!busy())location.reload()}).catch(function(){})}
setInterval(poll,5000);document.addEventListener('visibilitychange',function(){if(!document.hidden)poll()});
})();
</script>
{% endif %}
{% if view in ('index', 'portfolio') or (view == 'archive' and tab == 'archived') %}<script>
(function(){var SIG=null,U='{{ url_for("files_sig_all") }}';
function dirty(){
 return Array.prototype.some.call(document.querySelectorAll('input[type=checkbox]'),function(c){return c.checked!==c.defaultChecked})||Array.prototype.some.call(document.querySelectorAll('input:not([type=checkbox]):not([type=file]),textarea'),function(i){return i.value!==i.defaultValue})||Array.prototype.some.call(document.querySelectorAll('input[type=file]'),function(i){return i.files&&i.files.length})}
function poll(){if(document.hidden)return;fetch(U,{headers:{'X-Requested-With':'XMLHttpRequest'},cache:'no-store'}).then(function(r){return r.json()}).then(function(j){if(!j||!j.sig)return;if(SIG===null)SIG=j.sig;else if(j.sig!==SIG&&!dirty())location.reload()}).catch(function(){})}
(function(){var f=document.getElementById('bulkorders');if(!f)return;
function upd(){var n=document.querySelectorAll('.osel:checked').length;var c=document.getElementById('bulkcnt');if(c)c.textContent=n;f.hidden=!n;document.body.classList.toggle('bulk-on',!!n)}
window.updBulk=upd;document.addEventListener('change',function(e){if(e.target&&e.target.classList&&e.target.classList.contains('osel'))upd()});upd();})();
(function(){var b=document.getElementById('fopen'),f=document.getElementById('filters');if(!b||!f)return;
b.addEventListener('click',function(){var o=f.classList.toggle('open');b.setAttribute('aria-expanded',o?'true':'false')});
if(f.classList.contains('open')||window.innerWidth>760)f.classList.remove('open');})();
document.addEventListener('click',function(e){var tr=e.target.closest('tr[data-href]');
 if(tr&&!e.target.closest('a,button,input,select,textarea,label,form,summary')){location.href=tr.dataset.href;return}
 var cd=e.target.closest('.ocard[data-ohref]');
 if(cd&&!e.target.closest('a,button,input,select,textarea,label,form,summary'))location.href=cd.dataset.ohref});
poll();setInterval(poll,10000);document.addEventListener('visibilitychange',function(){if(!document.hidden)poll()});})();
</script>{% endif %}
<script>document.addEventListener('keydown',function(e){
 if(e.target && (e.target.tagName==='INPUT' || e.target.tagName==='TEXTAREA' || e.target.tagName==='SELECT')) return;
 if((e.ctrlKey||e.metaKey) && (e.key==='k' || e.key==='K')){ e.preventDefault(); if(window.openCmdk)window.openCmdk(); else { var q=document.querySelector('input[name="q"]'); if(q){q.focus();q.select()} } }
 if(e.key==='/'){ e.preventDefault(); var q2=document.querySelector('input[name="q"]'); if(q2){q2.focus();q2.select()} }
 if(e.key==='n' || e.key==='N'){ var nb=document.querySelector('.newbtn'); if(nb){ e.preventDefault(); nb.click() } }
 if(e.key==='Escape'){ document.querySelectorAll('dialog[open]').forEach(function(d){d.close()}) }
});</script>
<style>/* Тема оформления задана в общих стилях */</style>
{% if anns is defined and anns %}<div class="box" id="notes" style="margin-top:12px">
  <h2>Замечания клиента на макетах</h2>
  {% for a in anns %}<div style="display:flex;gap:10px;align-items:flex-start;border-bottom:1px solid var(--line);padding:8px 0">
    <div style="flex:1"><b>{{ a.fname }}</b> <span class="mute">· точка {{ a.x|round(0)|int }}% / {{ a.y|round(0)|int }}% · {{ a.created }}</span><br>{{ a.text }}</div>
    <form method="post" action="{{ url_for('annotation_delete', oid=o.id, aid=a.id) }}"><button class="ghost">✕</button></form></div>{% endfor %}
</div>{% endif %}
{% if user %}<dialog id="cmdk" class="dlg" style="width:min(560px,94vw)">
  <div class="dlg-h"><h2>Поиск и переход</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()">✕</button></div>
  <input id="cmdk-q" placeholder="Раздел, заказ, клиент, сотрудник…" autocomplete="off">
  <div id="cmdk-list" style="margin-top:8px;max-height:50vh;overflow:auto"></div>
  <p class="mute" style="margin-bottom:0">Ctrl+K — открыть, Enter — перейти, Esc — закрыть</p>
</dialog>
<script>
window.openCmdk=function(){var d=document.getElementById('cmdk');if(!d)return;d.showModal();var q=document.getElementById('cmdk-q');q.value='';document.getElementById('cmdk-list').textContent='';q.focus()};
(function(){var d=document.getElementById('cmdk'),q=document.getElementById('cmdk-q'),l=document.getElementById('cmdk-list');if(!d)return;
q.addEventListener('input',function(){var v=q.value.trim();l.textContent='';if(v.length<2)return;
fetch('/api/search?q='+encodeURIComponent(v)).then(function(r){return r.json()}).then(function(j){l.textContent='';(j.items||[]).forEach(function(it){var a=document.createElement('a');a.href=it.url;var b=document.createElement('b');b.textContent=it.label;a.appendChild(b);if(it.hint){var s=document.createElement('small');s.textContent=' '+it.hint;a.appendChild(s)}l.appendChild(a)})}).catch(function(){})});
q.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();var a=l.querySelector('a');if(a)location.href=a.getAttribute('href')}});
})();
</script>{% endif %}
<style>
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));gap:10px;margin:0 0 16px}
.kpi>div{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px;box-shadow:var(--shadow)}
.kpi span{display:block;font-size:12px;color:var(--mute)}.kpi b{font-size:20px;letter-spacing:-.01em}
.board{display:grid;grid-template-columns:repeat(4,minmax(230px,1fr));gap:12px;overflow-x:auto;padding-bottom:8px}
.bcol{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:10px;min-height:150px}
.bcol.over{outline:2px dashed var(--accent);outline-offset:2px}
.bcol h3{font-size:14px;margin:2px 0 10px;display:flex;justify-content:space-between;gap:8px}
.bcard{display:flex;flex-direction:column;gap:4px;padding:10px;border:1px solid var(--line);border-radius:8px;margin-bottom:8px;background:var(--bg);color:var(--ink);cursor:grab}
.bcard:hover{text-decoration:none;border-color:color-mix(in srgb,var(--accent) 45%,var(--line))}
.bcard.drag{opacity:.45}.bcard .bmeta{display:flex;justify-content:space-between;gap:6px;font-size:12px;color:var(--mute)}
.savedf{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:0 0 10px}
.chip{display:inline-flex;align-items:center;gap:2px;border:1px solid var(--line);border-radius:99px;padding:2px 4px 2px 10px;background:var(--panel);font-size:13px}
.chip form{margin:0}.chip .x{margin:0;padding:0 6px;background:transparent;color:var(--mute);box-shadow:none}
.savef{display:flex;gap:4px;margin:0}.savef input{width:160px;padding:5px 8px}.savef button{margin:0;padding:5px 10px;font-size:13px}
.pager{display:flex;gap:8px;align-items:center;margin-top:12px;flex-wrap:wrap}.pager .off{opacity:.4;pointer-events:none}
.mnav{display:none}
@media(max-width:860px){
  .mnav{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:60;background:var(--panel);border-top:1px solid var(--line);padding:6px 4px calc(6px + env(safe-area-inset-bottom))}
  .mnav a,.mnav button{flex:1;text-align:center;font-size:11px;color:var(--mute);padding:6px 2px;min-height:54px;display:flex;flex-direction:column;gap:3px;align-items:center;justify-content:center;margin:0;background:transparent;border:0;box-shadow:none;font-weight:500;border-radius:12px}
  .mnav a.cur{color:var(--accent)}.mnav a.cur .ic{filter:drop-shadow(0 0 8px rgba(47,168,255,.55))}
  .mnav .ic{width:25px;height:25px;stroke-width:1.9}
  .drawer{top:62px;left:10px;width:calc(100vw - 20px);max-width:none;max-height:calc(100vh - 84px)}
  main{padding:14px 12px calc(88px + env(safe-area-inset-bottom))}
  .board{grid-template-columns:repeat(4,86vw)}
  th,td{padding:8px 6px}
  input,select,textarea,button{font-size:16px}
  .filters>*{min-width:0}
  header{padding:10px 14px}
}
@media print{.mnav,.burger,header{display:none!important}main{padding:0}}
</style><style>
/* ===== Телефон: компактная шапка заказа, шапка программы, история общения ===== */
.fab{background:var(--blue);color:var(--accent-ink);text-decoration:none;border:0;box-shadow:0 8px 22px rgba(11,141,255,.5)}
.fab:hover{text-decoration:none;filter:brightness(1.06)}
.osum-mob{display:none}
.osum-edit>summary{display:none}
.osum-mob-edit{display:none}
.chatbox .chatlog{max-height:260px;overflow-y:auto;display:flex;flex-direction:column;gap:8px;padding:10px;border:1px solid var(--line);border-radius:12px;background:var(--bg);margin:0 0 10px}
.chatmsg{max-width:88%;padding:7px 10px;border-radius:12px;background:var(--panel);border:1px solid var(--line);font-size:13px;line-height:1.45;overflow-wrap:anywhere}
.chatmsg.me{margin-left:auto;background:rgba(47,168,255,.14);border-color:rgba(47,168,255,.35)}
.chatmsg b{display:block;font-size:11px;color:var(--mute);font-weight:600;margin-bottom:2px}
.chatmsg .t{white-space:pre-wrap}
.chatout{font-size:12px;color:var(--mute);border-left:3px solid var(--line);padding:3px 8px;margin:0;overflow-wrap:anywhere}
.chatqr{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px}
.chatqr button{font-size:12px;padding:5px 10px;min-height:0;border-radius:999px;white-space:normal;text-align:left}
.chatbox textarea{width:100%;margin-bottom:8px}
.chatbox .chatsend{display:flex;justify-content:flex-end;margin:0}
@media(max-width:760px){
  header{flex-wrap:nowrap;gap:8px;padding:10px 12px}
  header>.mute,header .crumb,header .me,header #crtmenu,header>.pflink{display:none!important}
  header h1{font-size:16px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin:0}
  header h1 a{white-space:nowrap}
  header .hsearch{margin-left:auto}
  .order-sum{padding:12px 14px}
  .order-sum h1{font-size:17px}
  .osum-actions{display:none!important}
  .osum-mob{display:block;margin-top:8px}
  .osum-mob-line{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:13px}
  .osum-mob-sum{margin-top:6px;font-size:13px}
  .osum-mob-sum b{font-size:17px}
  .osum-mob-sum2{margin-top:2px;font-size:12px}
  .osum-mob-sum2 b{font-size:13px;white-space:nowrap}
  .osum-edit>summary{display:inline-flex;align-items:center;gap:6px;margin-top:10px;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--bg);font-size:13px;font-weight:600;cursor:pointer;list-style:none}
  .osum-edit>summary::-webkit-details-marker{display:none}
  .osum-edit>summary::after{content:'▾';font-size:11px;color:var(--mute);transition:transform .15s}
  .osum-edit[open]>summary::after{transform:rotate(180deg)}
  .osum-edit-body .osum-grid{margin-top:12px}
  .osum-mob-edit{display:inline-flex;margin-top:12px}
}
@media(max-width:360px){.mquick button,.mquick a{font-size:11px;padding:8px 2px;overflow-wrap:normal;word-break:normal}}
.bmove{display:none;margin:0 0 10px;border:1px solid var(--line);border-radius:8px;background:var(--panel);padding:6px 10px}
.bmove summary{cursor:pointer;font-size:12.5px;color:var(--mute);list-style:none}
.bmove summary::-webkit-details-marker{display:none}
.bmove summary::before{content:"⇄ "}
.bmove-list{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.bmove-list button{margin:0;padding:7px 10px;font-size:12.5px;border-radius:8px;background:var(--bg);color:var(--ink);border:1px solid var(--line);font-weight:600}
.bmove-list button:active{border-color:var(--accent)}
@media(max-width:860px){.bmove{display:block}}
.cal-list{display:none}
.cal-day{display:flex;gap:10px;padding:10px 0;border-bottom:1px solid var(--line)}
.cal-day:last-child{border-bottom:0}
.cal-day.today .cal-date b{color:var(--accent)}
.cal-date{flex:0 0 52px;text-align:center;font-size:12px;color:var(--mute);line-height:1.25}
.cal-date b{display:block;font-size:17px;color:var(--ink)}
.cal-items{flex:1 1 auto;min-width:0;display:flex;flex-direction:column;gap:6px}
.cal-items .ev,.cal-items .tk{display:block;font-size:13px;padding:7px 9px;border-radius:9px;white-space:normal;word-break:break-word}
.cal-items .cal-add-inline{align-self:flex-start;font-size:12px;color:var(--accent);padding:2px 0}
@media(max-width:700px){.calmtable{display:none}.cal-list{display:block}}
</style><style>
/* ===== Загрузка файлов и пустые разделы ===== */
.drop{padding:0;border:2px dashed rgba(47,168,255,.28);border-radius:var(--radius);background:rgba(255,255,255,.015);flex-wrap:wrap}
.drop-zone{position:relative;display:flex;align-items:center;justify-content:center;gap:8px;width:100%;margin:0;padding:14px 12px;cursor:pointer;font-size:13px;color:var(--mute);text-align:center;border-radius:inherit}
.drop-zone:hover{color:var(--ink)}
.drop-zone input,.pick-btn input{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none;overflow:hidden}
.pick-btn{display:none}
.drop-submit{display:none!important}
.drop .prog{padding:0 12px 10px;margin:0;flex-basis:100%}
.fsec.is-empty .sec-body{display:flex;flex-direction:column;align-items:stretch;gap:8px}
.fsec.is-empty .empty{flex:none}
.fsec.is-empty .dropform{flex:none!important;margin:0!important}
.fsec.is-empty .ftools{display:none}
.fsec.is-empty .fhead{margin-bottom:6px;flex-direction:row!important;align-items:center!important;flex-wrap:nowrap;gap:8px}
.fsec.is-empty .fhead h2{text-align:left;min-width:0;flex:1 1 auto}
.fsec.is-empty .fhead .mute{flex:none;margin-left:auto}
.fsec.is-empty.collapsed{padding:10px 14px}
.fsec.is-empty.collapsed .fhead{margin-bottom:0}
.fsec.is-empty .fhead{cursor:pointer}
.fsec.is-empty .collapse-btn{display:none}
.fsec.is-empty .fhead::before{content:'▸';color:var(--mute);font-size:12px;flex:none}
.fsec.is-empty:not(.collapsed) .fhead::before{content:'▾'}
.fsec.is-empty .fhead h2{flex:1 1 auto}
.fsec.is-empty .fhead .mute{font-size:12px}
@media(max-width:760px){
  .drop{border:0;background:none;padding:0;gap:8px;align-items:stretch}
  .drop-zone{display:none}
  .drop .cam-btn,.drop .pick-btn{display:flex;flex:1 1 0;width:auto;min-width:0;align-items:center;justify-content:center;gap:6px;padding:10px 6px;border:1px solid var(--line);border-radius:12px;background:var(--bg);color:var(--ink);font-size:12.5px;font-weight:600;line-height:1.15;cursor:pointer;min-height:44px;position:relative;white-space:normal;text-align:center}
  .drop .prog{padding:0}
}
</style><style>
/* ===== Карточка заказа: сворачиваемые блоки, оплата плитками, документы списком ===== */
.foldbox{padding:0}
.foldbox>summary{list-style:none;cursor:pointer;padding:16px 20px;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.foldbox>summary::-webkit-details-marker{display:none}
.foldbox>summary h2{margin:0;font-size:16px}
.foldbox>summary::after{content:'▾';margin-left:auto;color:var(--mute);font-size:13px;transition:transform .15s}
.foldbox:not([open])>summary::after{transform:rotate(-90deg)}
.foldbox>summary .mute{font-size:12px}
.foldbox[open]>summary{border-bottom:1px solid var(--line)}
.foldbox .fold-body{padding:14px 20px 18px}
.moneycards{display:grid!important;grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:6px!important;flex-wrap:nowrap!important;margin-bottom:10px}
.moneycards>div{min-width:0!important;padding:7px 8px!important;overflow:hidden}
.moneycards span{display:block;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.moneycards b{font-size:12px!important;white-space:nowrap;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
@media(min-width:761px){.moneycards b{font-size:11.5px!important}}
@media(max-width:760px){.moneycards b{font-size:clamp(10.5px,3.3vw,13px)!important}}
@media(max-width:360px){.paybox-body{padding-left:10px;padding-right:10px}.moneycards>div{padding:6px!important}.moneycards b{font-size:10px!important;letter-spacing:-.03em}}
.paybox>summary{flex-wrap:nowrap}
.paybox-summeta{margin-left:auto;flex:1 1 auto;min-width:0;text-align:right;font-size:12px!important;line-height:1.3}
.paybox>summary::after{flex:none}
.doclist{display:flex;flex-direction:column;gap:6px}
.docrow{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.docmain{flex:1 1 auto;min-width:0;display:flex;align-items:center;gap:10px;padding:8px 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink);font-size:14px;text-decoration:none}
.docmain:hover{border-color:var(--accent);text-decoration:none}
.docmain small{color:var(--mute);font-size:11px;margin-left:4px}
.docic{width:22px;text-align:center;flex:none}
.docsub{display:flex;gap:4px;flex:none}
.docsub a{padding:6px 10px;border:1px solid var(--line);border-radius:999px;font-size:12px;color:var(--ink);background:var(--panel);text-decoration:none}
.docsub a:hover{border-color:var(--accent)}
.payopen-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:10px}
.payopen{display:inline-flex;align-items:center;gap:6px;padding:8px 14px;border:1px solid var(--line);border-radius:999px;font-size:13px;font-weight:600;text-decoration:none;background:var(--bg);color:var(--ink)}
.payopen:hover{border-color:var(--accent);text-decoration:none}
.osum-more{position:relative;margin:0}
.osum-more>summary{list-style:none;cursor:pointer}
.osum-more>summary::-webkit-details-marker{display:none}
.osum-more-list{position:absolute;right:0;top:calc(100% + 6px);min-width:236px;z-index:30;background:linear-gradient(180deg,#30353a,#262a2e);border:1px solid rgba(255,255,255,.07);border-radius:16px;box-shadow:var(--shadow-lg);padding:6px 0}
.osum-more-list a,.osum-more-list button{display:block;width:100%;text-align:left;margin:0;padding:9px 16px;background:transparent;border:0;box-shadow:none;border-radius:0;color:var(--ink);font-weight:400;font-size:14px;text-decoration:none;min-height:0}
.osum-more-list a:hover,.osum-more-list button:hover{background:rgba(47,168,255,.12)}
.osum-more-list button.danger{color:#ff9a9a}
@media(max-width:760px){.foldbox>summary{padding:13px 14px}.foldbox .fold-body{padding:12px 14px 14px}.osum-more-list{right:-4px}}
</style><style>
/* ===== Меню заказов: мобильные карточки, шторка фильтров, компактные строки ===== */
.tbl-orders .stform{margin-top:0}
.tbl-orders .stsel{width:auto;padding:2px 8px;min-height:0;font-size:12px;line-height:1.3;border-radius:999px;background:#22262a;box-shadow:none;font-weight:600}
.tbl-orders .stsel option{color:#0f172a;background:#fff}
.who{gap:8px}
.who .ph.sm{width:30px;height:30px;font-size:12px;box-shadow:none}
.who .who-t{min-width:0}
.who .tagchip{vertical-align:middle;margin-left:4px}
.who .who-cl{display:block;margin-top:1px}
.bulkbar2 input[type=date]{width:auto}
.alerts>summary a.alnk{color:inherit;text-decoration:underline;text-underline-offset:2px;cursor:pointer}
.fbtn{display:none}
.filters{align-items:flex-start}
.tabs .tab{white-space:nowrap}
.fmore{display:flex;gap:8px;flex-wrap:wrap;flex:1;min-width:0}
.fchips{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px}
.fchip{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border:1px solid var(--line);border-radius:999px;font-size:12px;background:var(--panel);color:var(--ink);text-decoration:none}
.fchip b{color:var(--mute);font-weight:400}
.fchip:hover{border-color:var(--accent);text-decoration:none}
.ocards{display:none}
.fab{display:none}
@media(max-width:760px){
  .tbl-orders{display:none}
  .ocards{display:flex;flex-direction:column;gap:8px}
  .ocard-grp{font-size:12px;color:var(--mute);padding:4px 2px 0}
  .ocard{display:flex;gap:10px;align-items:flex-start;background:rgba(255,255,255,.03);border:1px solid rgba(255,255,255,.08);border-radius:14px;padding:10px 12px;cursor:pointer}
  .ocard:active{background:rgba(47,168,255,.08)}
  .ocard>input[type=checkbox]{flex:none;margin:3px 0 0;width:18px;height:18px}
  .oc-main{flex:1;min-width:0;display:flex;flex-direction:column;gap:3px}
  .oc-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;color:var(--mute)}
  .oc-title{color:var(--ink);font-size:15px;line-height:1.3;overflow-wrap:anywhere;text-decoration:none}
  .oc-meta{font-size:12px;color:var(--mute);overflow-wrap:anywhere}
  .oc-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-top:2px;font-size:12px}
  .oc-foot .due{display:inline;font-size:12px}
  .oc-ic{display:flex;gap:8px;color:var(--mute);font-size:12px;white-space:nowrap}
  .oc-ic a{color:var(--mute)}
  .filters{flex-wrap:wrap}
  .filters input[type=search]{flex:1 1 0!important;min-width:0!important;width:auto}
  .fbtn{display:inline-flex;align-items:center;gap:6px;flex:none!important;width:auto!important;margin:0!important;min-height:40px;padding:8px 14px;font-size:13px}
  .fbtn .fcnt{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:var(--accent);color:var(--accent-ink);font-size:11px;font-weight:700}
  .fbtn .fcnt:empty{display:none}
  .filters .fmore{display:none;flex-basis:100%;flex-direction:column;align-items:stretch;gap:8px;padding:10px;border:1px solid var(--line);border-radius:14px;background:rgba(0,0,0,.12)}
  .filters.open .fmore{display:flex}
  .filters .fmore input,.filters .fmore select{flex:1 1 auto;min-width:0;width:100%}
  .filters .fmore .chk{flex:none}
  .filters .fmore button{width:100%;margin:0}
  .newbtn{display:none!important}
  .fab{display:flex;position:fixed;right:14px;bottom:calc(72px + env(safe-area-inset-bottom));z-index:58;width:54px;height:54px;padding:0;margin:0;align-items:center;justify-content:center;border-radius:50%;font-size:28px;line-height:1;font-weight:500;box-shadow:0 8px 22px rgba(11,141,255,.5)}
  #bulkorders:not([hidden]){position:fixed;left:8px;right:8px;bottom:calc(70px + env(safe-area-inset-bottom));z-index:57;margin:0;max-height:46vh;overflow:auto;gap:6px;padding:8px 10px;box-shadow:0 10px 28px rgba(0,0,0,.55)}
  #bulkorders select,#bulkorders input[type=date]{min-height:34px;padding:5px 8px;font-size:13px}
  #bulkorders button{min-height:34px;padding:5px 10px!important;font-size:12.5px}
  body.bulk-on .fab{display:none}
  .alerts>summary .alnk{display:inline-block}
}
/* ===== Окно приложения без системной рамки ===== */
header{flex-wrap:wrap;min-height:58px;padding:10px 10px 10px 16px;gap:12px}
.app-brand{display:flex;align-items:center;gap:10px;min-width:0;flex:none}
.app-mark{width:30px;height:30px;border-radius:9px;flex:none;display:grid;place-items:center;background:var(--blue);box-shadow:0 6px 18px rgba(11,141,255,.4),inset 0 1px 0 rgba(255,255,255,.35)}
.app-mark svg{width:17px;height:17px;fill:none;stroke:#06131b;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
header h1{font-size:15px;font-weight:700;letter-spacing:-.02em;margin:0;white-space:nowrap}
header .app-ver{font-size:10.5px;color:var(--mute);white-space:nowrap;margin-top:3px}
.tb-spacer{flex:1 1 auto;min-width:16px;align-self:stretch}
header .me{margin-left:0;font-size:12px;color:var(--mute);white-space:nowrap}
header .crumb{font-size:13px;padding-left:12px;border-left:1px solid rgba(255,255,255,.1);white-space:nowrap;min-width:0;overflow:hidden;text-overflow:ellipsis}
header .ib,header .me,.pfmenu{flex:none}
.pywebview-drag-region{cursor:default;user-select:none;-webkit-user-select:none;-webkit-app-region:drag}
.win-controls{display:none;align-items:center;gap:2px;margin-left:4px;padding-left:8px;border-left:1px solid rgba(255,255,255,.08);flex:none}
html.is-app .win-controls{display:flex}
.wbtn{width:38px;height:30px;margin:0;padding:0;border:0;border-radius:8px;background:transparent;color:#c3ccd6;display:grid;place-items:center;cursor:pointer;box-shadow:none;min-height:0;transition:background .15s,color .15s}
.wbtn:hover{background:rgba(255,255,255,.09);color:#fff;box-shadow:none;filter:none}
.wbtn:active{transform:none}
.wbtn.close:hover{background:#e54848;color:#fff;box-shadow:0 0 16px rgba(229,72,72,.45)}
.wbtn svg{width:12px;height:12px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
@media(min-width:861px){header{flex-wrap:nowrap}}
@media(max-width:1120px){header .me{display:none}}
@media(max-width:700px){.tb-spacer{display:none}.app-mark{width:26px;height:26px}header h1{font-size:14px}header .app-ver{display:none}}
.rz-grip{display:none;position:fixed;z-index:9999;-webkit-user-select:none;user-select:none;touch-action:none}
html.is-app .rz-grip{display:block}
.rz-n{top:0;left:10px;right:10px;height:5px;cursor:ns-resize}
.rz-s{bottom:0;left:10px;right:10px;height:5px;cursor:ns-resize}
.rz-e{right:0;top:10px;bottom:10px;width:5px;cursor:ew-resize}
.rz-w{left:0;top:10px;bottom:10px;width:5px;cursor:ew-resize}
.rz-ne{top:0;right:0;width:12px;height:12px;cursor:nesw-resize}
.rz-nw{top:0;left:0;width:12px;height:12px;cursor:nwse-resize}
.rz-se{bottom:0;right:0;width:12px;height:12px;cursor:nwse-resize}
.rz-sw{bottom:0;left:0;width:12px;height:12px;cursor:nesw-resize}
/* Фильтры: поиск отдельной строкой, поля не обрезают текст */
#filters>input[type=search]{flex:1 1 100%;max-width:none}
#filters>.fmore{flex:1 1 100%}
#filters>.fmore>button{margin-left:auto}
#filters>.fmore input[name=tag]{flex:0 1 130px;min-width:110px}
#filters>.fmore select{flex:1 1 180px;max-width:280px}
.filters input[type=search]:not([type=checkbox]):not([type=radio]){flex:2 1 280px}
.filters select{min-width:180px}
@media(max-width:700px){.filters input[type=search]:not([type=checkbox]):not([type=radio]){flex:1 1 100%}.filters select{min-width:0}}
/* Узкое окно программы (минимум 900 px): шапка помещается целиком */
@media(max-width:1000px){header{gap:8px;padding-left:12px;padding-right:8px}header .crumb{padding-left:8px;font-size:12px}header .crumb a,header .crumb>span{display:none}header .pfbtn{padding:6px 10px}}
/* Кнопка выбора файла в стиле программы */
.photo-file{width:100%;max-width:100%;min-width:0;display:block;color:var(--mute);font-size:12.5px;padding:7px 8px}
.photo-file::file-selector-button{margin-right:10px;padding:6px 12px;border-radius:999px;border:1px solid rgba(255,255,255,.07);background:linear-gradient(180deg,#373c42,#282c30);color:var(--ink);font:inherit;font-weight:600;cursor:pointer;box-shadow:var(--raise)}
.photo-file::file-selector-button:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.18)}
</style>
{% if user and view not in ('login', 'setup') %}{% if user.role in ('manager', 'owner') %}{% if view != 'index' %}<a class="fab fab-a" href="{{ url_for('index', new=1) }}" aria-label="Новый заказ" title="Новый заказ">+</a>{% endif %}{% endif %}<nav class="mnav" id="mnav" aria-label="Быстрая навигация">
  <a href="{{ url_for('index') }}" class="{{ 'cur' if nav_key == 'index' }}">{{ ic('index') }}Заказы</a>
  <a href="{{ url_for('today_page') }}" class="{{ 'cur' if nav_key == 'today_page' }}">{{ ic('today') }}Сроки</a>
  <a href="{{ url_for('board_page') }}" class="{{ 'cur' if nav_key == 'board_page' }}">{{ ic('board') }}Доска</a>
  <a href="{{ url_for('tasks_page') }}" class="{{ 'cur' if nav_key == 'tasks_page' }}">{{ ic('tasks') }}Задачи</a>
  <button type="button" onclick="document.getElementById('burger').click()">{{ ic('menu') }}Меню</button>
</nav>
<script>
(function(){var nav=document.getElementById('mnav'),d=document.getElementById('drawer');if(!nav||!d)return;
var def=['index','today_page','board_page','tasks_page'],slots;
try{slots=JSON.parse(localStorage.getItem('mnav_slots')||'null')}catch(e){slots=null}
if(!Array.isArray(slots)||!slots.length)slots=def;
var short={index:'Заказы',today_page:'Сроки',board_page:'Доска',tasks_page:'Задачи',calendar_page:'Календарь',clients:'Клиенты',clients_regular:'Постоянные',reports_page:'Отчёты',documents_page:'Долги',portfolio_page:'Портфолио',archive_page:'Архив',settings_page:'Настройки',agent_page:'ИИ',workload_page:'Загрузка',services_page:'Услуги',templates_page:'Шаблоны',users:'Сотрудники',backups_page:'Снимки',trash_page:'Корзина',audit_page:'Журнал'};
var html='',used=[];
function addSlot(k,lbl){var a=d.querySelector('#dgroups a[data-key="'+k+'"]');if(!a)return;used.push(k);
 var bd=a.querySelector('.badge'),b=bd?'<span class="mnav-b">'+bd.textContent+'</span>':'';
 var ico=a.querySelector('.d-ic')?a.querySelector('.d-ic').innerHTML:'';
 html+='<a href="'+a.getAttribute('href')+'" class="'+(a.classList.contains('cur')?'cur':'')+'">'+ico+(lbl||short[k]||a.dataset.label)+b+'</a>'}
slots.slice(0,3).forEach(function(k){addSlot(k)});
if(used.indexOf('portfolio_page')<0)addSlot('portfolio_page','Портфолио');
html+=`<button type="button" onclick="document.getElementById('burger').click()"><svg class="ic" aria-hidden="true"><use href="#i-menu"></use></svg>Меню</button>`;
nav.innerHTML=html;})();
</script>{% endif %}
<script>if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js').catch(function(){})}</script>
<script>
function winCtl(action){
  try{
    if(!window.pywebview||!window.pywebview.api)return;
    if(action==='minimize')window.pywebview.api.win_minimize();
    else if(action==='maximize')window.pywebview.api.win_toggle_maximize();
    else if(action==='close')window.pywebview.api.win_close();
  }catch(e){}
}
(function(){
  function ready(){if(window.pywebview&&window.pywebview.api)document.documentElement.classList.add('is-app')}
  if(window.pywebview&&window.pywebview.api)ready();
  window.addEventListener('pywebviewready',ready);
})();
(function(){
  var edges=['n','s','e','w','ne','nw','se','sw'];
  edges.forEach(function(e){
    var d=document.createElement('div');
    d.className='rz-grip rz-'+e;
    d.setAttribute('data-edge',e);
    document.body.appendChild(d);
  });
  document.addEventListener('pointerdown',function(ev){
    var t=ev.target;
    if(!t||!t.classList||!t.classList.contains('rz-grip'))return;
    if(!window.pywebview||!window.pywebview.api||!window.pywebview.api.win_begin_resize)return;
    ev.preventDefault();ev.stopPropagation();
    try{window.pywebview.api.win_begin_resize(t.getAttribute('data-edge'));}catch(e){}
  },true);
})();
</script>
</body></html>"""

# --- внешние стили и скрипты: браузер кэширует их отдельно от страницы ---
import re as _re

_CSS_RE = _re.compile(r"<style>\n?(.*?)</style>\n?", _re.S)
_css_blocks = _CSS_RE.findall(PAGE)
assert len(_css_blocks) == 7, f"ожидалось 7 блоков стилей, найдено {len(_css_blocks)}"
APP_CSS = "\n".join(b.strip("\n") for b in _css_blocks) + "\n"
PAGE = _CSS_RE.sub("", PAGE)
_head_icon = '<link rel="apple-touch-icon" href="/icon-192.png">'
assert PAGE.count(_head_icon) == 1
PAGE = PAGE.replace(_head_icon, _head_icon + '\n<link rel="stylesheet" href="/static/app.css?v={{ APP_VERSION }}">')

_JS_EXTRACT = {1, 9, 12, 15, 16, 17, 18, 21, 22, 23, 24, 25}
_SCRIPT_TAG_RE = _re.compile(r"<script([^>]*)>(.*?)</script>", _re.S)
_js_out = []
_js_seen = [0]
def _js_sub(m):
    i = _js_seen[0]; _js_seen[0] += 1
    body = m.group(2)
    if i in _JS_EXTRACT:
        assert "{{" not in body and "{%" not in body, f"скрипт {i} содержит шаблон"
        _js_out.append(body.strip("\n"))
        return ""
    return m.group(0)
PAGE = _SCRIPT_TAG_RE.sub(_js_sub, PAGE)
assert len(_js_out) == len(_JS_EXTRACT), f"извлечено скриптов: {len(_js_out)}"
APP_JS = "\n".join(_js_out) + "\n"
assert PAGE.count("</body>") == 1
PAGE = PAGE.replace("</body>", '<script src="/static/app.js?v={{ APP_VERSION }}"></script>\n</body>')
