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

PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#07110d"><title>DeepX Live Control</title>
<style>
:root{color-scheme:dark;--bg:#050907;--panel:#0b1510;--line:#1d3829;--muted:#8ca496;--green:#20e68a;--blue:#59aaff;--yellow:#ffd45c;--red:#ff626d}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at top,#10251a 0,#07100b 48%,#040705 100%);color:#e8f4ec;font:14px/1.45 Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:18px}
.wrap{max-width:1050px;margin:0 auto}.top{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
.brand{display:flex;align-items:center;gap:10px}.mark{width:38px;height:38px;border:1px solid #2b7650;border-radius:12px;display:grid;place-items:center;color:var(--green);background:#0c2116;font-weight:900}
h1{font-size:18px;letter-spacing:.08em;margin:0}.sub{color:var(--muted);font-size:11px;letter-spacing:.12em;text-transform:uppercase}
.live{display:flex;align-items:center;gap:7px;color:#a8c6b4;font-size:11px;letter-spacing:.12em}.pulse{width:8px;height:8px;border-radius:50%;background:var(--green);box-shadow:0 0 12px var(--green)}
.panel{background:linear-gradient(145deg,rgba(14,28,20,.97),rgba(7,14,10,.98));border:1px solid var(--line);border-radius:16px;box-shadow:0 12px 34px #0008;overflow:hidden;margin-bottom:14px}
.panel-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:14px 16px;border-bottom:1px solid #1a3023}
.panel-title{font-size:12px;font-weight:800;letter-spacing:.13em}.hint{font-size:11px;color:var(--muted)}
.equity-panel{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:18px 20px}
.equity-label{font-size:10px;color:var(--muted);letter-spacing:.16em;font-weight:800}
.equity-value{font-size:clamp(25px,5vw,36px);font-weight:900;letter-spacing:-.04em;margin-top:3px;font-variant-numeric:tabular-nums}
.mode-pill{min-width:94px;text-align:center;padding:10px 17px;border:1px solid currentColor;border-radius:12px;font-size:17px;font-weight:950;letter-spacing:.12em;background:#101a14}
.mode-high{color:#20e68a;box-shadow:0 0 22px #20e68a18}
.mode-low{color:#ff626d;box-shadow:0 0 22px #ff626d18}
.mode-wait{color:#ffd45c}
.log-card{display:grid;grid-template-columns:112px 82px 68px 70px 82px minmax(0,1fr);align-items:center;gap:9px;padding:12px 14px;border:1px solid #26382d;border-radius:12px;background:linear-gradient(110deg,#0d1811,#09120d);min-width:0;box-shadow:inset 0 1px #ffffff08}
.log-open-long{color:var(--green);border-left:3px solid var(--green)}
.log-open-short{color:var(--blue);border-left:3px solid var(--blue)}
.log-close{color:#00e5ff;border-left:3px solid #00e5ff}
.log-modify{color:var(--yellow);border-left:3px solid var(--yellow)}
.log-error{color:var(--red);border-left:3px solid var(--red)}
.log-other{color:#b8c8bd;border-left:3px solid #617469}
.log-time,.log-mode,.log-side,.log-kind{font-size:10px;font-weight:800;white-space:nowrap;font-variant-numeric:tabular-nums}
.log-kind{letter-spacing:.08em}.log-symbol{font-size:12px;font-weight:950;letter-spacing:.06em;white-space:nowrap}
.log-data{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;font-size:11px;font-variant-numeric:tabular-nums;min-width:0}
.metric{display:flex;flex-direction:column;gap:2px;min-width:0}.metric span{opacity:.62;font-size:8px;letter-spacing:.12em;font-weight:800}.metric b{font-size:11px;font-weight:850;overflow-wrap:anywhere}
.log-message{grid-column:1/-1;font-size:11px;overflow-wrap:anywhere;opacity:.9}
.empty{padding:34px 12px;text-align:center;color:#789181;font-size:12px}
@media(max-width:650px){body{padding:10px}.top{margin-bottom:10px}h1{font-size:15px}.equity-panel{padding:14px}.log-card{grid-template-columns:1fr 1fr 1fr;gap:8px;padding:11px}.log-time{grid-column:1}.log-kind{grid-column:2}.log-mode{grid-column:3;text-align:right}.log-side{grid-column:1}.log-symbol{grid-column:2/-1}.log-data{grid-column:1/-1;gap:8px}.log-message{grid-column:1/-1}}
.log-head-right{display:flex;align-items:center;gap:10px}#log-count{color:#8da99a;font-size:11px;font-variant-numeric:tabular-nums}
#logs{padding:10px;display:flex;flex-direction:column;gap:7px;min-height:150px;max-height:65vh;overflow:auto;scrollbar-width:thin;scrollbar-color:#315a41 #09110c}
.log-card{display:grid;grid-template-columns:minmax(95px,auto) auto minmax(60px,auto) minmax(0,1fr);align-items:center;gap:10px;padding:10px 12px;border:1px solid #26382d;border-left:4px solid #617469;border-radius:10px;background:#0a120d;min-width:0;box-sizing:border-box}
.log-open-long{color:var(--green);border-left-color:var(--green)}
.log-open-short{color:var(--blue);border-left-color:var(--blue)}
.log-close{color:#00e5ff;border-left-color:#00e5ff}
.log-modify{color:var(--yellow);border-left-color:var(--yellow)}
.log-error{color:var(--red);border-left-color:var(--red)}
.log-other{color:#b8c8bd;border-left-color:#617469}
.log-time{font-size:11px;color:inherit;opacity:.88;font-variant-numeric:tabular-nums;white-space:nowrap}
.log-tags{display:flex;align-items:center;gap:5px;flex-wrap:wrap}.tag{font-size:9px;font-weight:900;letter-spacing:.08em;border:1px solid currentColor;border-radius:5px;padding:3px 6px}
.log-symbol{font-weight:900;letter-spacing:.08em}.log-data{display:flex;justify-content:flex-end;gap:14px;flex-wrap:wrap;font-size:11px;font-variant-numeric:tabular-nums}
.metric{display:flex;gap:5px;white-space:nowrap}.metric span{opacity:.65;font-size:9px;letter-spacing:.08em}
.log-message{font-size:12px;overflow-wrap:anywhere;min-width:0}.metric b{font-weight:800}.empty{padding:30px 12px;text-align:center;color:#789181;font-size:12px}
@media(max-width:560px){body{padding:10px}.top{margin-bottom:10px}h1{font-size:15px}#pairs{gap:6px;padding:9px}.pair{padding:9px}.log-card{grid-template-columns:minmax(0,1fr) auto;gap:7px;padding:9px}.log-time{grid-column:1/-1}.log-tags{grid-column:1}.log-symbol{grid-column:2;grid-row:2}.log-data{grid-column:1/-1;justify-content:flex-start;gap:11px}.log-message{grid-column:1/-1}}
</style></head><body><main class="wrap">
<header class="top"><div class="brand"><div class="mark">DX</div><div><h1>DEEPX CONTROL</h1><div class="sub">Live execution console</div></div></div><div class="live"><i class="pulse"></i><span>LIVE HOST LOG</span></div></header>
<section class="panel"><div class="equity-panel"><div><div class="equity-label">LIVE ACCOUNT EQUITY</div><div class="equity-value" id="equity-value">—</div><div class="hint" id="equity-updated">Waiting for account data</div></div><div class="mode-pill mode-wait" id="mode-pill">WAIT</div></div></section>
<section class="panel"><div class="panel-head"><div><div class="panel-title">LIVE ACTIVITY</div><div class="hint">ONE FORMAT · LIVE EXECUTION EVENTS</div></div><div class="log-head-right"><span class="pulse"></span><span id="log-count">0 EVENTS</span></div></div><div id="logs"><div class="empty">Waiting for host logs...</div></div></section>
</main><script>
const $=id=>document.getElementById(id);
async function loadOverview(){
 try{
  const r=await fetch('/api/overview?ts='+Date.now(),{cache:'no-store'});
  if(!r.ok)throw Error('HTTP '+r.status);
  const j=await r.json();
  $('equity-value').textContent=j.equity===null?'—':'$'+Number(j.equity).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:4});
  const mode=(j.mode||'WAIT').toUpperCase();
  const pill=$('mode-pill');pill.textContent=mode;pill.className='mode-pill '+(mode==='HIGH'?'mode-high':mode==='LOW'?'mode-low':'mode-wait');
  $('equity-updated').textContent=j.updated?'UPDATED '+j.updated:'Waiting for account data';
 }catch(e){$('equity-updated').textContent='ACCOUNT DATA UNAVAILABLE · '+e.message}
}
function cell(parent,label,value){const d=document.createElement('div');d.className='metric';const l=document.createElement('span');l.textContent=label;const v=document.createElement('b');v.textContent=value??'—';d.append(l,v);parent.append(d)}
function addLogLine(root,line){
 const p=line.split('|'),kind=(p[0]||'').trim().toUpperCase();
 const row=document.createElement('article');row.className='log-card';
 const time=document.createElement('div');time.className='log-time';
 const event=document.createElement('div');event.className='log-kind';
 const mode=document.createElement('div');mode.className='log-mode';
 const side=document.createElement('div');side.className='log-side';
 const symbol=document.createElement('div');symbol.className='log-symbol';
 const data=document.createElement('div');data.className='log-data';
 let stamp='',m='—',s='—',sym='—',price='—',notional='—',qty='—',message='';
 if(['OPEN','CLOSE','MODIFY'].includes(kind)){
  if(kind==='MODIFY'&&p.length>=7){stamp=p[1]||'';m=p[2]||'—';s=p[3]||'—';sym=p[4]||'—';price=p[5]||'—';notional=p[6]||'—';qty=p[7]||'—';}
  else {stamp=p[1]||'';m=p[2]||'—';s=p[3]||'—';sym=p[4]||'—';price=p[5]||'—';notional=p[6]||'—';qty=p[7]||'—';}
  row.classList.add(kind==='OPEN'?(s.toUpperCase()==='LONG'?'log-open-long':'log-open-short'):kind==='CLOSE'?'log-close':'log-modify');
 }else if(kind==='ERROR'){
  stamp=p[1]||'';message=p.slice(2).join('|');sym=p[2]&&p[2].includes('ACCOUNT')?'ACCOUNT':'SYSTEM';row.classList.add('log-error');
 }else{message=line;row.classList.add('log-other')}
 time.textContent=stamp;event.textContent=kind||'LOG';mode.textContent=m;side.textContent=s;symbol.textContent=sym;
 cell(data,'PRICE',price);cell(data,'NOTIONAL',notional==='—'?'—':'$'+notional);cell(data,'QTY',qty);
 row.append(time,event,mode,side,symbol,data);
 if(message){const msg=document.createElement('div');msg.className='log-message';msg.textContent=message;row.append(msg)}
 root.append(row);
}
async function refreshLogs(){
 const root=$('logs');
 try{
  const r=await fetch('/logs?ts='+Date.now(),{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);
  const raw=await r.text();const lines=raw.split(String.fromCharCode(10)).map(x=>x.replaceAll(String.fromCharCode(13),'')).filter(x=>x.trim()).slice(-300);
  root.replaceChildren();
  if(!lines.length){const e=document.createElement('div');e.className='empty';e.textContent='No log events yet. Waiting for bot.log...';root.append(e)}
  else{for(const line of lines)addLogLine(root,line);$('log-count').textContent=lines.length+' EVENTS';root.scrollTop=root.scrollHeight}
 }catch(e){$('log-count').textContent='RECONNECTING';/* Keep the last good log cards visible during a temporary host/network failure. */}
}
loadOverview();refreshLogs();setInterval(loadOverview,5000);setInterval(refreshLogs,3000);
</script></body></html>"""
PAGE_BYTES = PAGE.encode("utf-8")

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
        elif self.path.startswith("/api/overview"):
            equity = None
            mode = "WAIT"
            updated = ""
            try:
                with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(max(0, size - 200000))
                    lines = f.read().splitlines()
                for line in reversed(lines):
                    if line.startswith("EQUITY|"):
                        parts = line.split("|", 3)
                        if len(parts) >= 4:
                            updated, raw_equity, mode = parts[1], parts[2], parts[3].upper()
                            equity = float(raw_equity)
                        break
            except (FileNotFoundError, ValueError, OSError):
                pass
            self._json(200, {"equity": equity, "mode": mode, "updated": updated})
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(PAGE_BYTES)))
            self.end_headers()
            self.wfile.write(PAGE_BYTES)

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
