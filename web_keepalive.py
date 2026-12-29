import json
import os
import tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = Path(__file__).resolve().parent
LOG_FILE = BASE_DIR / "bot.log"
CONTROL_FILE = BASE_DIR / "pair-control.json"
SYMBOLS = ["SUI","HYPE","DOGE","SOL","ZEC"]
DEFAULT_ENABLED = ["SUI","HYPE","DOGE","SOL","ZEC"]

PAGE = b"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#07110d"><title>DeepX Live Control</title>
<style>
:root{color-scheme:dark;--bg:#050907;--panel:#0b1510;--line:#1d3829;--muted:#8ca496;--green:#20e68a;--blue:#59aaff;--yellow:#ffd45c;--red:#ff626d}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(ellipse at top,#10251a 0,#07100b 48%,#040705 100%);color:#e8f4ec;font:14px/1.45 Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:18px}
.wrap{max-width:1050px;margin:0 auto}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
.brand{display:flex;align-items:center;gap:10px}.mark{width:38px;height:38px;border:1px solid #2b7650;border-radius:12px;display:grid;place-items:center;color:var(--green);background:#0c2116;font-weight:900}
h1{font-size:18px;letter-spacing:.08em;margin:0}.sub{color:var(--muted);font-size:11px;letter-spacing:.12em;text-transform:uppercase}
.live{display:flex;align-items:center;gap:7px;color:#a8c6b4;font-size:11px;letter-spacing:.12em}.pulse{width:8px;height:8px;border-radius:50%;background:var(--green);box-shadow:0 0 12px var(--green)}
.panel{background:linear-gradient(145deg,rgba(14,28,20,.97),rgba(7,14,10,.98));border:1px solid var(--line);border-radius:16px;box-shadow:0 12px 34px #0008;overflow:hidden;margin-bottom:14px}
.panel-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:14px 16px;border-bottom:1px solid #1a3023}
.panel-title{font-size:12px;font-weight:800;letter-spacing:.13em}.hint{font-size:11px;color:var(--muted)}
#pairs{padding:12px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.pair{display:flex;align-items:center;justify-content:space-between;padding:11px 12px;border:1px solid #203a2b;border-radius:11px;background:#0a1710}
.pair-name{font-weight:800;letter-spacing:.08em}
button{border:1px solid #315d43;border-radius:8px;background:#10271a;color:#ccebd8;padding:7px 12px;font:700 11px inherit;cursor:pointer}
button.on{background:#0b5633;border-color:#1a9b5c;color:#fff}
#status{padding:0 14px 13px;color:#9db9a7;font-size:12px}
.log-head-right{display:flex;align-items:center;gap:10px}
#log-count{color:#8da99a;font-size:11px;font-variant-numeric:tabular-nums}
#logs{padding:10px;display:flex;flex-direction:column;gap:7px;min-height:150px;max-height:65vh;overflow:auto;scrollbar-width:thin;scrollbar-color:#315a41 #09110c}
.log-card{display:grid;grid-template-columns:minmax(118px,auto) auto minmax(55px,auto) 1fr;align-items:center;gap:10px;padding:10px 12px;border:1px solid #26382d;border-left:4px solid #617469;border-radius:10px;background:#0a120d;min-width:0}
.log-open-long{color:var(--green);border-color:#1b6d48;background:linear-gradient(90deg,#0b2418,#09130e)}
.log-open-short{color:var(--blue);border-color:#285f91;background:linear-gradient(90deg,#0c1c2b,#09121a)}
.log-modify{color:var(--yellow);border-color:#806a2d;background:linear-gradient(90deg,#28220e,#151208)}
.log-error{color:var(--red);border-color:#873943;background:linear-gradient(90deg,#2a1014,#160a0c)}
.log-other{color:#b8c8bd;border-color:#425348}
.log-time{font-size:11px;color:inherit;opacity:.88;font-variant-numeric:tabular-nums;white-space:nowrap}
.log-tags{display:flex;align-items:center;gap:5px;flex-wrap:wrap}
.tag{font-size:9px;font-weight:900;letter-spacing:.08em;border:1px solid currentColor;border-radius:5px;padding:3px 6px}
.log-symbol{font-weight:900;letter-spacing:.08em}
.log-data{display:flex;justify-content:flex-end;gap:14px;flex-wrap:wrap;font-size:11px;font-variant-numeric:tabular-nums}
.metric{display:flex;gap:5px;white-space:nowrap}.metric span{opacity:.65;font-size:9px;letter-spacing:.08em}
.log-message{font-size:12px;overflow-wrap:anywhere;grid-column:2/-1}
.empty{padding:30px 12px;text-align:center;color:#789181;font-size:12px}
@media(max-width:560px){body{padding:10px}.top{margin-bottom:10px}h1{font-size:15px}#pairs{gap:6px;padding:9px}.pair{padding:9px}.log-card{grid-template-columns:1fr auto;gap:6px;padding:9px}.log-tags{grid-column:1}.log-symbol{grid-column:2;grid-row:1}.log-data{grid-column:1/-1;justify-content:flex-start;gap:11px}.log-time{grid-column:1/-1}.log-message{grid-column:1/-1}}
</style></head><body><main class="wrap">
<header class="top"><div class="brand"><div class="mark">DX</div><div><h1>DEEPX CONTROL</h1><div class="sub">Live execution console</div></div></div><div class="live"><i class="pulse"></i><span>LIVE HOST LOG</span></div></header>
<section class="panel"><div class="panel-head"><div class="panel-title">MARKET CONTROL</div><div class="hint">Tap ON / OFF to change</div></div><div id="pairs"></div><div id="status">Connecting to host...</div></section>
<section class="panel"><div class="panel-head"><div><div class="panel-title">LIVE ACTIVITY</div><div class="hint">OPEN · MODIFY · ERROR</div></div><div class="log-head-right"><span class="pulse"></span><span id="log-count">0 EVENTS</span></div></div><div id="logs"><div class="empty">Waiting for host logs...</div></div></section>
</main><script>
const symbols=["SUI","HYPE","DOGE","SOL","ZEC"];let enabled=[];
const $=id=>document.getElementById(id);
function draw(){const root=$('pairs');root.replaceChildren();for(const s of symbols){const on=enabled.includes(s);const d=document.createElement('div');d.className='pair';const name=document.createElement('span');name.className='pair-name';name.textContent=s;const b=document.createElement('button');b.textContent=on?'ON':'OFF';b.className=on?'on':'';b.addEventListener('click',()=>toggle(s,!on));d.append(name,b);root.append(d)}$('status').textContent='ACTIVE MARKETS: '+(enabled.join(' · ')||'NONE')}
async function loadStatus(){try{const r=await fetch('/api/status?ts='+Date.now(),{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const j=await r.json();enabled=Array.isArray(j.enabled)?j.enabled:[];draw()}catch(e){$('status').textContent='HOST STATUS UNAVAILABLE · '+e.message}}
async function toggle(s,on){const next=new Set(enabled);if(on)next.add(s);else next.delete(s);try{const r=await fetch('/api/pairs',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:[...next]})});if(!r.ok)throw Error('HTTP '+r.status);await loadStatus()}catch(e){$('status').textContent='UPDATE FAILED · '+e.message}}
function cell(parent,label,value){const d=document.createElement('div');d.className='metric';const l=document.createElement('span');l.textContent=label;const v=document.createElement('b');v.textContent=value;d.append(l,v);parent.append(d)}
function addLogLine(root,line){
 const p=line.split('|');const row=document.createElement('article');row.className='log-card';
 const kind=(p[0]||'').trim();
 if(kind==='OPEN'&&p.length>=8){
  const side=(p[3]||'').trim().toUpperCase();row.classList.add(side==='LONG'?'log-open-long':'log-open-short');
  const time=document.createElement('div');time.className='log-time';time.textContent=p[1];row.append(time);
  const tags=document.createElement('div');tags.className='log-tags';const mode=document.createElement('span');mode.className='tag';mode.textContent=p[2];const dir=document.createElement('span');dir.className='tag';dir.textContent=side;tags.append(mode,dir);row.append(tags);
  const sym=document.createElement('div');sym.className='log-symbol';sym.textContent=p[4];row.append(sym);
  const data=document.createElement('div');data.className='log-data';cell(data,'PRICE',p[5]);cell(data,'NOTIONAL','$'+p[6]);cell(data,'QTY',p[7]);row.append(data);
 }else if(kind==='MODIFY'&&p.length>=7){
  row.classList.add('log-modify');const time=document.createElement('div');time.className='log-time';time.textContent=p[1];row.append(time);
  const tags=document.createElement('div');tags.className='log-tags';const dir=document.createElement('span');dir.className='tag';dir.textContent=p[2];tags.append(dir);row.append(tags);
  const sym=document.createElement('div');sym.className='log-symbol';sym.textContent=p[3];row.append(sym);
  const data=document.createElement('div');data.className='log-data';cell(data,'PRICE',p[4]);cell(data,'NOTIONAL','$'+p[5]);cell(data,'QTY',p[6]);row.append(data);
 }else if(kind==='ERROR'&&p.length>=3){
  row.classList.add('log-error');const time=document.createElement('div');time.className='log-time';time.textContent=p[1];row.append(time);
  const tags=document.createElement('div');tags.className='log-tags';const tag=document.createElement('span');tag.className='tag';tag.textContent='ERROR';tags.append(tag);row.append(tags);
  const msg=document.createElement('div');msg.className='log-message';msg.textContent=p.slice(2).join('|');row.append(msg);
 }else{
  row.classList.add('log-other');const msg=document.createElement('div');msg.className='log-message';msg.textContent=line;row.append(msg);
 }
 root.append(row);
}
async function refreshLogs(){const root=$('logs');try{const r=await fetch('/logs?ts='+Date.now(),{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const raw=await r.text();const lines=raw.replace(/\x1b\[[0-9;]*m/g,'').split(/\r?\n/).filter(x=>x.trim()).slice(-300);root.replaceChildren();if(!lines.length){const e=document.createElement('div');e.className='empty';e.textContent='No log events yet. Waiting for bot.log...';root.append(e)}else{for(const line of lines)addLogLine(root,line);$('log-count').textContent=lines.length+' EVENTS';root.scrollTop=root.scrollHeight}}catch(e){root.textContent='Unable to load host logs: '+e.message}}
loadStatus();refreshLogs();setInterval(loadStatus,4000);setInterval(refreshLogs,2500);
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    def _json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_enabled(self):
        try:
            obj = json.loads(CONTROL_FILE.read_text(encoding="utf-8"))
            values = obj.get("enabled", DEFAULT_ENABLED) if isinstance(obj, dict) else DEFAULT_ENABLED
            return sorted({str(x).upper() for x in values if str(x).upper() in SYMBOLS})
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
            return DEFAULT_ENABLED[:]

    def do_GET(self):
        if self.path.startswith("/logs"):
            try:
                with open(LOG_FILE, "rb") as f:
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(max(0, size - 150000))
                    data = f.read()
            except FileNotFoundError:
                data = b""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/api/status"):
            self._json(200, {"symbols": SYMBOLS, "enabled": self._read_enabled()})
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

    def do_POST(self):
        if self.path != "/api/pairs":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 4096:
                raise ValueError("invalid request size")
            body = json.loads(self.rfile.read(length))
            values = body.get("enabled") if isinstance(body, dict) else None
            if not isinstance(values, list):
                raise ValueError("enabled must be a list")
            clean = sorted({str(x).strip().upper() for x in values if str(x).strip().upper() in SYMBOLS})
            fd, tmp = tempfile.mkstemp(prefix="pair-control-", dir=BASE_DIR)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"enabled": clean}, f)
                os.replace(tmp, CONTROL_FILE)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self._json(200, {"enabled": clean})
        except Exception as exc:
            self._json(400, {"error": str(exc)})

    def log_message(self, format, *args):
        pass

port = int(os.environ.get("PORT", "10000"))
server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
server.serve_forever()
+p[6]+' | QTY '+p[7];}
 else if(p[0]==='MODIFY'&&p.length>=7){row.classList.add('log-modify');row.textContent=p[1]+' | '+p[2]+' | '+p[3]+' | PRICE '+p[4]+' | NOTIONAL 
loadStatus();refreshLogs();setInterval(loadStatus,2000);setInterval(refreshLogs,2000);
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    def _json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_enabled(self):
        try:
            obj = json.loads(CONTROL_FILE.read_text(encoding="utf-8"))
            values = obj.get("enabled", DEFAULT_ENABLED) if isinstance(obj, dict) else DEFAULT_ENABLED
            return sorted({str(x).upper() for x in values if str(x).upper() in SYMBOLS})
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
            return DEFAULT_ENABLED[:]

    def do_GET(self):
        if self.path.startswith("/logs"):
            try:
                with open(LOG_FILE, "rb") as f:
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(max(0, size - 150000))
                    data = f.read()
            except FileNotFoundError:
                data = b""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/api/status"):
            self._json(200, {"symbols": SYMBOLS, "enabled": self._read_enabled()})
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

    def do_POST(self):
        if self.path != "/api/pairs":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 4096:
                raise ValueError("invalid request size")
            body = json.loads(self.rfile.read(length))
            values = body.get("enabled") if isinstance(body, dict) else None
            if not isinstance(values, list):
                raise ValueError("enabled must be a list")
            clean = sorted({str(x).strip().upper() for x in values if str(x).strip().upper() in SYMBOLS})
            fd, tmp = tempfile.mkstemp(prefix="pair-control-", dir=BASE_DIR)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"enabled": clean}, f)
                os.replace(tmp, CONTROL_FILE)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self._json(200, {"enabled": clean})
        except Exception as exc:
            self._json(400, {"error": str(exc)})

    def log_message(self, format, *args):
        pass

port = int(os.environ.get("PORT", "10000"))
server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
server.serve_forever()
+p[5]+' | QTY '+p[6];}
 else if(p[0]==='ERROR'&&p.length>=3){row.classList.add('log-error');row.textContent=p[1]+' | ERROR | '+p.slice(2).join('|');}
 else{row.classList.add('log-other');row.textContent=line;}
 root.appendChild(row);
}
async function refreshLogs(){try{const r=await fetch('/logs?t='+Date.now());const raw=await r.text();const root=document.getElementById('logs');root.replaceChildren();raw.split(/\r?\n/).filter(Boolean).slice(-500).forEach(line=>addLogLine(root,line));}catch(e){}}
loadStatus();refreshLogs();setInterval(loadStatus,2000);setInterval(refreshLogs,2000);
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    def _json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_enabled(self):
        try:
            obj = json.loads(CONTROL_FILE.read_text(encoding="utf-8"))
            values = obj.get("enabled", DEFAULT_ENABLED) if isinstance(obj, dict) else DEFAULT_ENABLED
            return sorted({str(x).upper() for x in values if str(x).upper() in SYMBOLS})
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
            return DEFAULT_ENABLED[:]

    def do_GET(self):
        if self.path.startswith("/logs"):
            try:
                with open(LOG_FILE, "rb") as f:
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(max(0, size - 150000))
                    data = f.read()
            except FileNotFoundError:
                data = b""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/api/status"):
            self._json(200, {"symbols": SYMBOLS, "enabled": self._read_enabled()})
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

    def do_POST(self):
        if self.path != "/api/pairs":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 4096:
                raise ValueError("invalid request size")
            body = json.loads(self.rfile.read(length))
            values = body.get("enabled") if isinstance(body, dict) else None
            if not isinstance(values, list):
                raise ValueError("enabled must be a list")
            clean = sorted({str(x).strip().upper() for x in values if str(x).strip().upper() in SYMBOLS})
            fd, tmp = tempfile.mkstemp(prefix="pair-control-", dir=BASE_DIR)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"enabled": clean}, f)
                os.replace(tmp, CONTROL_FILE)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self._json(200, {"enabled": clean})
        except Exception as exc:
            self._json(400, {"error": str(exc)})

    def log_message(self, format, *args):
        pass

port = int(os.environ.get("PORT", "10000"))
server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
server.serve_forever()
