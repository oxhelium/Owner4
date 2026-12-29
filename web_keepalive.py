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
<html><head><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>DeepX</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#000;color:#00ff66;font:14px monospace}
#pairs{padding:10px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.pair{border:1px solid #176b38;padding:10px;display:flex;align-items:center;justify-content:space-between}
button{background:#092012;color:#00ff66;border:1px solid #00a84b;padding:7px 10px;font:inherit}
button.on{background:#075c2c;color:#fff}
#logs{white-space:pre-wrap;overflow-wrap:anywhere;padding:12px;margin:0;border-top:1px solid #176b38;background:#050907;min-height:160px;font:13px/1.65 ui-monospace,monospace}
.log-line{padding:3px 7px;margin:2px 0;border-left:3px solid transparent;border-radius:3px}
.log-open-long{color:#00e676;border-left-color:#00e676;background:rgba(0,230,118,.07)}
.log-open-short{color:#42a5f5;border-left-color:#42a5f5;background:rgba(66,165,245,.08)}
.log-modify{color:#ffd740;border-left-color:#ffd740;background:rgba(255,215,64,.07)}
.log-error{color:#ff5252;border-left-color:#ff5252;background:rgba(255,82,82,.07)}
.log-other{color:#d6e2da}
#status{padding:0 10px 10px;color:#9bffb9}
</style></head><body>
<div id=\"pairs\"></div><div id=\"status\">Loading pair status...</div><pre id=\"logs\">Loading logs...</pre>
<script>
const symbols=["SUI","HYPE","DOGE","SOL","ZEC"];let enabled=[];
function draw(){const root=document.getElementById('pairs');root.innerHTML='';for(const s of symbols){const on=enabled.includes(s);const d=document.createElement('div');d.className='pair';const name=document.createElement('span');name.textContent=s;const b=document.createElement('button');b.textContent=on?'ON':'OFF';b.className=on?'on':'';b.onclick=()=>toggle(s,!on);d.append(name,b);root.append(d)}document.getElementById('status').textContent='ACTIVE: '+(enabled.join(', ')||'NONE')}
async function loadStatus(){try{const r=await fetch('/api/status?t='+Date.now());const j=await r.json();enabled=j.enabled||[];draw()}catch(e){document.getElementById('status').textContent='Status unavailable'}}
async function toggle(s,on){const next=new Set(enabled);if(on)next.add(s);else next.delete(s);try{const r=await fetch('/api/pairs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:[...next]})});if(!r.ok)throw Error('save failed');await loadStatus()}catch(e){alert('Could not update pair: '+e)}}
function addLogLine(root,line){
 const p=line.split('|');const row=document.createElement('div');row.className='log-line';
 if(p[0]==='OPEN'&&p.length>=8){const side=p[3];row.classList.add(side==='LONG'?'log-open-long':'log-open-short');row.textContent=p[1]+' | '+p[2]+' | '+side+' | '+p[4]+' | PRICE '+p[5]+' | NOTIONAL 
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
async function refreshLogs(){try{const r=await fetch('/logs?t='+Date.now());const raw=await r.text();const root=document.getElementById('logs');root.replaceChildren();raw.split(/\\r?\\n/).filter(Boolean).slice(-500).forEach(line=>addLogLine(root,line));}catch(e){}}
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
