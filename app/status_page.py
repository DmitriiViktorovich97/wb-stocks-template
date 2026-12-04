"""Локальная веб-страница состояния и ручной запуск проверки."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


PAGE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="15">
<title>WB FBS — синхронизация остатков</title>
<style>
:root{color-scheme:dark}body{font:15px/1.5 system-ui,sans-serif;background:#111827;color:#e5e7eb;margin:0;padding:32px}
main{max-width:900px;margin:auto}h1{font-size:25px}section{background:#1f2937;border:1px solid #374151;border-radius:12px;padding:20px;margin:16px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}.metric{font-size:27px;font-weight:700}
small,.muted{color:#9ca3af}button{background:#2563eb;color:white;border:0;border-radius:8px;padding:11px 16px;font-weight:600;cursor:pointer}
button:disabled{opacity:.5;cursor:wait}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:420px;overflow:auto;background:#111827;padding:12px;border-radius:8px}
.status{font-weight:700}.ok{color:#86efac}.bad{color:#fca5a5}.running{color:#93c5fd}
</style>
</head>
<body><main>
<h1>Синхронизация остатков WB FBS</h1>
<p class="muted">Страница обновляется автоматически каждые 15 секунд.</p>
<section>
<button id="run" onclick="runCheck()">Запустить синхронизацию</button>
<span id="notice" class="muted"></span>
</section>
<section>
<div class="grid">
<div><small>Состояние</small><div id="status" class="status">Нет данных</div></div>
<div><small>Обновлено</small><div id="updated" class="metric">0</div></div>
<div><small>Всего в проходе</small><div id="total" class="metric">0</div></div>
<div><small>Ошибки</small><div id="errorsCount" class="metric">0</div></div>
</div>
<p>Начало: <span id="started">—</span></p>
<p>Завершение: <span id="finished">—</span></p>
<p>Длительность: <span id="duration">—</span></p>
<p id="message" class="muted">Ожидание первого прохода.</p>
<h3>Склады</h3><pre id="warehouses">Нет данных</pre>
<p>Заказов вычтено: <strong id="ordersCount">0</strong> · Кодов маркировки закреплено: <strong id="markingAssigned">0</strong></p>
</section>
<section><h2>Ошибки последнего прохода</h2><pre id="errors">Нет ошибок</pre></section>
<p class="muted">Подробные запросы и ответы записываются в logs/sync.log. Токен авторизации в логах скрывается.</p>
</main>
<script>
async function refresh(){
  try{
    const response=await fetch('/api/status',{cache:'no-store'});
    const s=await response.json();
    const status=document.getElementById('status');
    status.textContent=s.status||'Нет данных';
    status.className='status '+(s.status==='completed'?'ok':(s.status==='failed'||s.status==='completed_with_errors'?'bad':'running'));
    document.getElementById('updated').textContent=s.updated??0;
    document.getElementById('total').textContent=s.total??0;
    document.getElementById('errorsCount').textContent=(s.errors||[]).length;
    document.getElementById('started').textContent=s.started_at||'—';
    document.getElementById('finished').textContent=s.finished_at||'—';
    document.getElementById('duration').textContent=s.duration_seconds==null?'—':s.duration_seconds+' сек.';
    document.getElementById('message').textContent=s.message||'';
    document.getElementById('warehouses').textContent=JSON.stringify(s.warehouses||{},null,2);
    document.getElementById('ordersCount').textContent=s.orders_count??0;
    document.getElementById('markingAssigned').textContent=s.marking_assigned??0;
    document.getElementById('errors').textContent=(s.errors||[]).join('\\n')||'Нет ошибок';
    document.getElementById('run').disabled=s.status==='running';
  }catch(e){document.getElementById('notice').textContent='Не удалось получить состояние';}
}
async function runCheck(){
  const notice=document.getElementById('notice');
  notice.textContent=' Запускаю проход в режиме, заданном настройками .env...';
  try{
    const response=await fetch('/api/run-once',{method:'POST'});
    const data=await response.json();
    notice.textContent=response.ok?' Проверка запущена':' '+(data.message||'Не удалось запустить');
    await refresh();
  }catch(e){notice.textContent=' Ошибка запуска';}
}
refresh();
</script>
</body></html>"""


def load_state(state_file):
    path = Path(state_file)
    if not path.is_file():
        return {
            "status": "waiting", "updated": 0, "total": 0,
            "errors": [], "message": "Ожидание первого прохода.",
        }
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "unknown", "errors": ["Не удалось прочитать state.json"]}


class StatusServer:
    def __init__(self, host, port, state_file, start_callback):
        self.state_file = state_file
        self.start_callback = start_callback
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, status, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/status":
                    self._json(200, load_state(owner.state_file))
                    return
                if self.path not in ("/", "/index.html"):
                    self.send_error(404)
                    return
                body = PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if self.path != "/api/run-once":
                    self.send_error(404)
                    return
                started = owner.start_callback()
                if started:
                    self._json(202, {"message": "Проверка запущена"})
                else:
                    self._json(409, {"message": "Проход уже выполняется"})

            def log_message(self, fmt, *args):
                return

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="status-http", daemon=True
        )

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
