import os
import json
import time
import threading
import signal
import psutil
import webview
from jarvis_brain import brain, start_brain, set_ui_callback, push_ui, VOIP_MAP

# ══════════════════════════════════════════════════════════════
#  GLOBALS
# ══════════════════════════════════════════════════════════════

_window = None
_window_ready = False
JARVIS_VOICE_REF = "English"

# ══════════════════════════════════════════════════════════════
#  JS ESCAPE HELPER
# ══════════════════════════════════════════════════════════════

def _esc(s):
    """Escape a string for safe inclusion in JS single-quoted strings."""
    return str(s).replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "")

def _safe_js(code):
    """Execute JS in the webview, safely."""
    if _window and _window_ready:
        try:
            _window.evaluate_js(code)
        except Exception:
            pass

# ══════════════════════════════════════════════════════════════
#  UI CALLBACK (Brain -> JS, real-time)
# ══════════════════════════════════════════════════════════════

def _ui_callback(msg):
    """Called by brain whenever it wants to update the UI. Runs in any thread."""
    t = msg.get("type")
    if t == "status":
        state = _esc(msg.get("state", ""))
        text = _esc(msg.get("text", ""))
        sub = _esc(msg.get("sub", ""))
        _safe_js(f"_pushState('{state}','{text}','{sub}')")

    elif t == "activity":
        level = _esc(msg.get("level", "info"))
        text = _esc(msg.get("text", ""))
        _safe_js(f"_pushActivity('{level}','{text}')")

    elif t == "token":
        text = _esc(msg.get("text", ""))
        clear = "true" if msg.get("clear") else "false"
        _safe_js(f"_pushToken('{text}',{clear})")

    elif t == "user_caption":
        text = _esc(msg.get("text", ""))
        _safe_js(f"_pushUserCaption('{text}')")

    elif t == "amplitude":
        val = msg.get("value", 0)
        _safe_js(f"_pushAmplitude({val})")

    elif t == "system_stats":
        cpu = msg.get("cpu", 0)
        ram = msg.get("ram", 0)
        bat = msg.get("battery", 0)
        _safe_js(f"_pushStats({cpu},{ram},{bat})")

    elif t == "api_stats":
        rem = _esc(msg.get("remaining", "0"))
        req = msg.get("requests", 0)
        bar = msg.get("bar", 0)
        _safe_js(f"_pushApiStats('{rem}',{req},{bar})")

    elif t == "error_log":
        title = _esc(msg.get("title", ""))
        details = _esc(msg.get("details", ""))
        _safe_js(f"_pushError('{title}','{details}')")

    elif t == "file_created":
        name = _esc(msg.get("name", ""))
        _safe_js(f"_pushFileCreated('{name}')")

# ══════════════════════════════════════════════════════════════
#  JS -> PYTHON API (exposed to webview)
# ══════════════════════════════════════════════════════════════

class JarvisAPI:
    def wake_jarvis(self):
        if not brain.active:
            brain.active = True
            brain.set_state("active", "SYSTEM ACTIVE", "MANUAL OVERRIDE")
            threading.Thread(target=brain.tts_speak, args=("I am awake and ready.",), daemon=True).start()

    def switch_language(self, name):
        import jarvis_brain
        if name in VOIP_MAP:
            jarvis_brain.JARVIS_VOICE = VOIP_MAP[name]
            jarvis_brain.CURRENT_LANGUAGE = name
            brain.log_activity("info", f"Language Switched to {name}")

    def click_sphere(self):
        import subprocess
        brain.log_activity("info", "Sphere Interaction: Opening Files")
        subprocess.Popen(["explorer", "."], shell=True)

    def get_chat_history(self):
        return json.dumps({
            "question": brain.last_question,
            "response": brain.last_response
        })

# ══════════════════════════════════════════════════════════════
#  SYSTEM STATS LOOP
# ══════════════════════════════════════════════════════════════

def _sys_stats_loop():
    while True:
        try:
            push_ui({
                "type": "system_stats",
                "cpu": psutil.cpu_percent(),
                "ram": round(psutil.virtual_memory().used / (1024**3), 1),
                "battery": psutil.sensors_battery().percent if psutil.sensors_battery() else 100
            })
            push_ui({
                "type": "api_stats",
                "remaining": "0.42",
                "requests": brain.api_requests,
                "bar": 85
            })
        except:
            pass
        time.sleep(3)

# ══════════════════════════════════════════════════════════════
#  WINDOW LIFECYCLE
# ══════════════════════════════════════════════════════════════

def _on_loaded():
    global _window_ready
    _window_ready = True
    # Wire the callback so brain pushes directly to this UI
    set_ui_callback(_ui_callback)
    # Start brain subsystems
    start_brain()
    # Start system stats
    threading.Thread(target=_sys_stats_loop, daemon=True).start()

# ══════════════════════════════════════════════════════════════
#  HTML UI (embedded, no external file)
# ══════════════════════════════════════════════════════════════

HTML_CODE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>J.A.R.V.I.S</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Share+Tech+Mono&family=Rajdhani:wght@300;400;500;600;700&display=swap');
  * { margin: 0; padding: 0; box-sizing: border-box; }

  body {
    background: #000;
    color: #00d4ff;
    font-family: 'Share Tech Mono', monospace;
    height: 100vh;
    overflow: hidden;
    display: flex;
    position: relative;
  }

  body::before {
    content: " ";
    display: block;
    position: absolute;
    top: 0; left: 0; bottom: 0; right: 0;
    background: linear-gradient(rgba(18, 16, 16, 0) 50%, rgba(0, 0, 0, 0.25) 50%),
                linear-gradient(90deg, rgba(255, 0, 0, 0.06), rgba(0, 255, 0, 0.02), rgba(0, 0, 255, 0.06));
    z-index: 2000;
    background-size: 100% 2px, 3px 100%;
    pointer-events: none;
    opacity: 0.15;
  }

  .j-section-label {
    font-size: 8px; letter-spacing: 3px; color: rgba(0,212,255,0.35);
    border-bottom: 1px solid rgba(0,212,255,0.08); padding-bottom: 5px; margin-bottom: 8px;
  }

  /* LEFT PANEL */
  .j-left {
    width: 260px; border-right: 1px solid rgba(0,212,255,0.12);
    display: flex; flex-direction: column; padding: 16px; gap: 16px;
    background: rgba(0,2,5,0.85); flex-shrink: 0; overflow-y: auto; backdrop-filter: blur(5px);
  }
  .j-left::-webkit-scrollbar { width: 2px; }
  .j-left::-webkit-scrollbar-thumb { background: rgba(0,212,255,0.15); }

  .j-activity-log { display: flex; flex-direction: column; gap: 4px; max-height: 300px; overflow-y: auto; }
  .j-activity-log::-webkit-scrollbar { width: 2px; }
  .j-activity-log::-webkit-scrollbar-thumb { background: rgba(0,212,255,0.1); }

  .j-activity-item {
    font-size: 11px; color: #fff; padding: 10px 14px;
    background: rgba(0, 212, 255, 0.05); border-left: 2px solid rgba(0, 212, 255, 0.4);
    line-height: 1.5; border-radius: 0 4px 4px 0; margin-bottom: 2px;
    animation: slideIn 0.3s ease-out;
  }
  @keyframes slideIn { from { opacity: 0; transform: translateX(-10px); } to { opacity: 1; transform: translateX(0); } }
  .j-activity-item .time { color: rgba(0,212,255,0.3); font-size: 8px; margin-right: 8px; font-weight: bold; }
  .j-activity-item.success { border-left-color: #22c55e; background: rgba(34,197,94,0.05); }
  .j-activity-item.warning { border-left-color: #f97316; background: rgba(249,115,22,0.05); }
  .j-activity-item.info    { border-left-color: #00d4ff; }
  .j-activity-item.error   { border-left-color: #ef4444; background: rgba(239,68,68,0.05); }

  .j-voice-btn {
    display: flex; align-items: center; gap: 10px; padding: 10px 14px; margin-bottom: 6px;
    border: 1px solid rgba(0,212,255,0.1); background: rgba(0,212,255,0.02);
    cursor: pointer; font-family: 'Rajdhani', sans-serif; font-weight: 500; font-size: 12px;
    color: rgba(0,212,255,0.5); transition: all 0.3s; letter-spacing: 2px; text-align: left;
    width: 100%; border-radius: 4px;
  }
  .j-voice-btn:hover { background: rgba(0,212,255,0.08); border-color: rgba(0,212,255,0.4); color: #fff; transform: translateX(4px); }
  .j-voice-btn.active { background: rgba(0,212,255,0.12); border-color: #00d4ff; color: #00d4ff; box-shadow: 0 0 15px rgba(0,212,255,0.15); }
  .j-voice-dot { width: 4px; height: 4px; border-radius: 50%; background: currentColor; box-shadow: 0 0 4px currentColor; flex-shrink: 0; }

  /* CENTER GLOBE */
  .j-center { flex: 1; display: flex; flex-direction: column; position: relative; overflow: hidden; }

  .j-captions {
    position: absolute; top: 75%; left: 50%; transform: translateX(-50%);
    width: 80%; text-align: center; z-index: 9999; pointer-events: none;
    display: flex; flex-direction: column; gap: 12px;
  }
  .j-caption-user {
    font-size: 16px; color: rgba(255,255,255,0.7); font-style: italic;
    background: rgba(0,0,0,0.5); padding: 4px 12px; border-radius: 6px;
    display: none; margin: 0 auto; text-shadow: 0 0 5px rgba(0,0,0,0.8);
  }
  .j-caption-ai {
    font-size: 16px; color: #00d4ff; font-style: italic;
    background: rgba(0,50,100,0.5); padding: 4px 12px; border-radius: 6px;
    display: none; margin: 0 auto; text-shadow: 0 0 8px rgba(0,212,255,0.6);
    max-width: 90%; word-wrap: break-word;
  }

  #globe-canvas { flex: 1; width: 100%; display: block; cursor: pointer; }

  .j-globe-status {
    position: absolute; top: 50%; left: 50%; transform: translate(-50%,-50%);
    text-align: center; z-index: 10; pointer-events: none;
    background: radial-gradient(circle, rgba(0,0,0,0.4) 0%, transparent 80%); padding: 40px;
  }
  .j-globe-status-text {
    font-family: 'Rajdhani', sans-serif; font-size: 18px; font-weight: 700;
    letter-spacing: 10px; color: #fff; text-shadow: 0 0 20px rgba(255,255,255,0.3);
    animation: status-flicker 4s infinite;
  }
  @keyframes status-flicker { 0%,95%,100% { opacity:1; } 96% { opacity:0.6; } 98% { opacity:0.9; } }
  .j-globe-sub { font-size: 10px; letter-spacing: 4px; color: rgba(0,212,255,0.4); margin-top: 10px; }

  .j-connection { position: absolute; top: 8px; left: 50%; transform: translateX(-50%); display: flex; align-items: center; gap: 6px; z-index: 10; }
  .j-conn-dot { width: 5px; height: 5px; border-radius: 50%; background: #22c55e; box-shadow: 0 0 6px #22c55e; }
  .j-conn-label { font-size: 7px; letter-spacing: 2px; color: rgba(0,212,255,0.3); }

  /* RIGHT PANEL */
  .j-right {
    width: 220px; border-left: 1px solid rgba(0,212,255,0.08);
    display: flex; flex-direction: column; padding: 12px; gap: 14px;
    background: rgba(0,5,10,0.6); flex-shrink: 0; overflow-y: auto;
  }
  .j-right::-webkit-scrollbar { width: 2px; }
  .j-right::-webkit-scrollbar-thumb { background: rgba(0,212,255,0.15); }

  .j-stat-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .j-stat { border: 1px solid rgba(0,212,255,0.08); padding: 6px 8px; display: flex; flex-direction: column; gap: 2px; }
  .j-stat-label { font-size: 7px; letter-spacing: 1px; color: rgba(0,212,255,0.3); }
  .j-stat-val { font-size: 16px; font-family: 'Rajdhani', sans-serif; font-weight: 600; color: #00d4ff; line-height: 1; }
  .j-stat-unit { font-size: 7px; color: rgba(0,212,255,0.3); }

  .j-api-section { display: flex; flex-direction: column; gap: 8px; }
  .j-api-row { display: flex; flex-direction: column; gap: 3px; }
  .j-api-label { display: flex; justify-content: space-between; font-size: 8px; color: rgba(0,212,255,0.4); letter-spacing: 1px; }
  .j-api-val { color: #00d4ff; }
  .j-bar-bg { height: 3px; background: rgba(0,212,255,0.08); overflow: hidden; }
  .j-bar-fill { height: 100%; background: linear-gradient(90deg, rgba(0,212,255,0.3), #00d4ff); box-shadow: 0 0 6px rgba(0,212,255,0.4); transition: width 0.5s; }
  .j-bar-fill.good { background: linear-gradient(90deg, rgba(34,197,94,0.4), #22c55e); box-shadow: 0 0 6px rgba(34,197,94,0.4); }

  .j-btn-wake {
    width: 100%; padding: 12px; background: rgba(0,212,255,0.05);
    border: 1px solid rgba(0,212,255,0.2); color: #00d4ff;
    font-family: 'Rajdhani', sans-serif; font-size: 14px; font-weight: 600;
    letter-spacing: 3px; cursor: pointer; border-radius: 4px;
    text-shadow: 0 0 8px rgba(0,212,255,0.4); margin-top: 5px;
    transition: all 0.3s;
  }
  .j-btn-wake:hover { background: rgba(0,212,255,0.15); box-shadow: 0 0 15px rgba(0,212,255,0.2); }

  .j-btn-console {
    width: 100%; padding: 8px; background: rgba(255,0,0,0.05);
    border: 1px dashed rgba(255,68,68,0.3); color: #ef4444;
    font-family: 'Rajdhani', sans-serif; font-size: 11px; font-weight: 600;
    letter-spacing: 2px; cursor: pointer; border-radius: 4px; margin-top: 5px;
    display: flex; justify-content: center; align-items: center; gap: 8px;
  }
  .j-btn-console:hover { background: rgba(255,68,68,0.15); border-color: #ef4444; }
  .j-err-dot { width: 6px; height: 6px; border-radius: 50%; background: #555; }
  .j-err-dot.active { background: #ef4444; box-shadow: 0 0 8px #ef4444; animation: flash 1s infinite alternate; }
  @keyframes flash { from { opacity: 0.4; } to { opacity: 1; } }

  .j-error-console {
    display: none; border: 1px solid rgba(255,68,68,0.3); background: rgba(10,0,0,0.8);
    padding: 8px; margin-top: 8px; border-radius: 4px; max-height: 200px; overflow-y: auto;
  }
  .j-error-console pre { margin: 0; font-family: 'Courier New', monospace; font-size: 9px; color: #fca5a5; white-space: pre-wrap; }

  /* Chat Modal */
  .chat-modal {
    display: none; position: fixed; top: 50%; left: 50%; transform: translate(-50%,-50%);
    width: 400px; background: rgba(0,5,10,0.95); border: 1px solid #00d4ff;
    box-shadow: 0 0 30px rgba(0,212,255,0.2); z-index: 5000; padding: 20px; border-radius: 8px;
  }
  .chat-modal h3 { font-size: 14px; margin-bottom: 15px; letter-spacing: 2px; border-bottom: 1px solid rgba(0,212,255,0.2); padding-bottom: 5px; }
  .chat-q { color: rgba(0,212,255,0.5); font-size: 11px; margin-bottom: 5px; }
  .chat-a { color: #fff; font-size: 13px; margin-bottom: 20px; line-height: 1.5; }
  .close-modal { position: absolute; top: 10px; right: 10px; cursor: pointer; color: #ef4444; font-size: 12px; }
</style>
</head>
<body>

<!-- LEFT PANEL -->
<div class="j-left">
  <div>
    <div class="j-section-label">ACTIVITY LOG</div>
    <div class="j-activity-log" id="activity-log">
      <div class="j-activity-item info"><span class="time">--:--</span>Booting JARVIS...</div>
    </div>
  </div>
  <div>
    <div class="j-section-label">VOICE CONTROL</div>
    <div id="voice-models">
      <button class="j-voice-btn active" onclick="selectVoice(this,'English')"><div class="j-voice-dot"></div>ENGLISH (DEFAULT)</button>
      <button class="j-voice-btn" onclick="selectVoice(this,'Hindi')"><div class="j-voice-dot"></div>HINDI</button>
      <button class="j-voice-btn" onclick="selectVoice(this,'Telugu')"><div class="j-voice-dot"></div>TELUGU</button>
    </div>
  </div>
  <div style="margin-top:auto;">
    <button class="j-btn-wake" style="border-color:#22c55e;color:#22c55e;" onclick="openChatHistory()">CHAT HISTORY</button>
  </div>
</div>

<!-- CENTER GLOBE -->
<div class="j-center">
  <div class="j-connection">
    <div class="j-conn-dot" id="conn-dot"></div>
    <div class="j-conn-label" id="conn-label">PYTHON BRIDGE</div>
  </div>
  <div class="j-globe-status" id="globe-status">
    <div class="j-globe-status-text" id="status-text">BOOTING</div>
    <div class="j-globe-sub" id="status-sub">LOADING SUBSYSTEMS</div>
  </div>
  <canvas id="globe-canvas" onclick="clickSphere()"></canvas>
  <div class="j-captions">
    <div class="j-caption-user" id="caption-user"></div>
    <div class="j-caption-ai" id="caption-ai"></div>
  </div>
</div>

<!-- Chat Modal -->
<div id="chat-modal" class="chat-modal">
  <span class="close-modal" onclick="document.getElementById('chat-modal').style.display='none'">[ CLOSE ]</span>
  <h3>INTERACTION HISTORY</h3>
  <div class="chat-q">LAST QUESTION:</div>
  <div id="modal-q" class="chat-a">---</div>
  <div class="chat-q">LAST RESPONSE:</div>
  <div id="modal-a" class="chat-a">---</div>
</div>

<!-- RIGHT PANEL -->
<div class="j-right">
  <div>
    <div class="j-section-label">LAPTOP STATUS</div>
    <div class="j-stat-grid">
      <div class="j-stat"><div class="j-stat-label">CPU</div><div class="j-stat-val" id="stat-cpu">--</div><div class="j-stat-unit">PERCENT</div></div>
      <div class="j-stat"><div class="j-stat-label">RAM</div><div class="j-stat-val" id="stat-ram">--</div><div class="j-stat-unit">GB USED</div></div>
      <div class="j-stat"><div class="j-stat-label">BATTERY</div><div class="j-stat-val" id="stat-bat">--</div><div class="j-stat-unit">PERCENT</div></div>
      <div class="j-stat"><div class="j-stat-label">UPTIME</div><div class="j-stat-val" id="stat-uptime">00:00</div><div class="j-stat-unit">HH:MM</div></div>
    </div>
  </div>
  <div>
    <div class="j-section-label">API CREDITS</div>
    <div class="j-api-section">
      <div class="j-api-row">
        <div class="j-api-label"><span>OPENROUTER</span><span class="j-api-val" id="api-remaining">--</span></div>
        <div class="j-bar-bg"><div class="j-bar-fill good" style="width:0%" id="api-bar"></div></div>
      </div>
      <div class="j-api-row">
        <div class="j-api-label"><span>REQUESTS</span><span class="j-api-val" id="api-requests">0</span></div>
      </div>
    </div>
  </div>
  <div>
    <div class="j-section-label">NETWORK</div>
    <div class="j-stat-grid">
      <div class="j-stat"><div class="j-stat-label">BRIDGE</div><div class="j-stat-val" id="stat-ping">OK</div><div class="j-stat-unit">NATIVE</div></div>
      <div class="j-stat"><div class="j-stat-label">MODE</div><div class="j-stat-val" id="stat-port">DIRECT</div><div class="j-stat-unit">PYWEBVIEW</div></div>
    </div>
  </div>
  <div>
    <div class="j-section-label">SYSTEM LOGS</div>
    <button class="j-btn-console" onclick="toggleConsole()"><div class="j-err-dot" id="err-dot"></div> TERMINAL CONSOLE</button>
    <div class="j-error-console" id="error-console"></div>
  </div>
  <div>
    <div class="j-section-label">MANUAL CONTROL</div>
    <button class="j-btn-wake" onclick="wakeJarvis()">WAKE JARVIS</button>
  </div>
  <div>
    <div class="j-section-label">FILES CREATED</div>
    <div class="j-activity-log" id="files-log" style="max-height:120px;"></div>
  </div>
</div>

<script>
// ══════════════════════════════════════
//  GLOBAL STATE
// ══════════════════════════════════════
var globeState = 'booting';
var globeAmplitude = 0;

// ══════════════════════════════════════
//  PYTHON -> JS PUSH FUNCTIONS (called via evaluate_js from Python)
// ══════════════════════════════════════

function _pushState(state, text, sub) {
  globeState = state;
  var overlay = document.getElementById('globe-status');
  if (state === 'active' || state === 'listening' || state === 'speaking' || state === 'thinking') {
    overlay.style.display = 'none';
  } else {
    overlay.style.display = 'block';
    document.getElementById('status-text').textContent = text;
    document.getElementById('status-sub').textContent = sub;
  }
}

function _pushActivity(level, text) {
  var log = document.getElementById('activity-log');
  var now = new Date();
  var ts = String(now.getHours()).padStart(2,'0') + ':' + String(now.getMinutes()).padStart(2,'0') + ':' + String(now.getSeconds()).padStart(2,'0');
  var el = document.createElement('div');
  el.className = 'j-activity-item ' + level;
  el.innerHTML = '<span class="time">' + ts + '</span>' + text;
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
  if (log.children.length > 100) log.removeChild(log.firstChild);
}

function _pushToken(text, isClear) {
  var el = document.getElementById('caption-ai');
  if (isClear) { el.textContent = ''; }
  if (text) {
    el.style.display = 'inline-block';
    el.textContent += text;
  }
}

function _pushUserCaption(text) {
  var userEl = document.getElementById('caption-user');
  var aiEl = document.getElementById('caption-ai');
  userEl.textContent = '"' + text + '"';
  userEl.style.display = 'inline-block';
  aiEl.textContent = '';
  aiEl.style.display = 'none';
}

function _pushAmplitude(value) {
  globeAmplitude = value;
}

function _pushStats(cpu, ram, battery) {
  document.getElementById('stat-cpu').textContent = cpu;
  document.getElementById('stat-ram').textContent = ram;
  document.getElementById('stat-bat').textContent = battery;
}

function _pushApiStats(remaining, requests, bar) {
  document.getElementById('api-remaining').textContent = '$' + remaining;
  document.getElementById('api-requests').textContent = requests;
  document.getElementById('api-bar').style.width = bar + '%';
}

function _pushError(title, details) {
  document.getElementById('err-dot').classList.add('active');
  var box = document.getElementById('error-console');
  var now = new Date();
  var ts = String(now.getHours()).padStart(2,'0') + ':' + String(now.getMinutes()).padStart(2,'0');
  box.innerHTML += '<div style="margin-bottom:8px;"><b style="color:#ef4444;">[' + ts + '] ' + title + '</b><pre>' + details + '</pre></div>';
  box.scrollTop = box.scrollHeight;
}

function _pushFileCreated(name) {
  var log = document.getElementById('files-log');
  var now = new Date();
  var ts = String(now.getHours()).padStart(2,'0') + ':' + String(now.getMinutes()).padStart(2,'0');
  var el = document.createElement('div');
  el.className = 'j-activity-item success';
  el.innerHTML = '<span class="time">' + ts + '</span>' + name;
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
}

// ══════════════════════════════════════
//  JS -> PYTHON CALLS (via pywebview API)
// ══════════════════════════════════════

function wakeJarvis() {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.wake_jarvis();
    _pushActivity('info', 'Manual wake triggered');
  }
}

function selectVoice(btn, name) {
  document.querySelectorAll('.j-voice-btn').forEach(function(b) { b.classList.remove('active'); });
  btn.classList.add('active');
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.switch_language(name);
  }
  _pushActivity('info', 'Language: ' + name);
}

function clickSphere() {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.click_sphere();
  }
}

function openChatHistory() {
  if (window.pywebview && window.pywebview.api) {
    var result = window.pywebview.api.get_chat_history();
    if (result && result.then) {
      result.then(function(data) {
        var obj = JSON.parse(data);
        document.getElementById('modal-q').textContent = obj.question;
        document.getElementById('modal-a').textContent = obj.response;
        document.getElementById('chat-modal').style.display = 'block';
      });
    }
  }
}

function toggleConsole() {
  var box = document.getElementById('error-console');
  if (box.style.display === 'block') { box.style.display = 'none'; }
  else { box.style.display = 'block'; document.getElementById('err-dot').classList.remove('active'); box.scrollTop = box.scrollHeight; }
}

// ── UPTIME ──
var uptimeStart = Date.now();
setInterval(function() {
  var s = Math.floor((Date.now() - uptimeStart) / 1000);
  var m = Math.floor(s / 60);
  var sec = s % 60;
  document.getElementById('stat-uptime').textContent = String(m).padStart(2,'0') + ':' + String(sec).padStart(2,'0');
}, 1000);

// ══════════════════════════════════════
//  PARTICLE GLOBE
// ══════════════════════════════════════
var canvas = document.getElementById('globe-canvas');
var ctx = canvas.getContext('2d', { alpha: false });

var W, H, CX, CY;
function resize() {
  var rect = canvas.parentElement.getBoundingClientRect();
  W = canvas.width = rect.width;
  H = canvas.height = rect.height;
  CX = W/2; CY = H/2;
}
window.addEventListener('resize', resize);
resize();
setTimeout(resize, 500);
setTimeout(resize, 2000);

var RADIUS = 180;
var COUNT = 2500;
var particles = [];
var t = 0;

function fibonacci_sphere(n) {
  var pts = [];
  var golden = Math.PI * (3 - Math.sqrt(5));
  for (var i = 0; i < n; i++) {
    var y = 1-(i/(n-1))*2;
    var r = Math.sqrt(1-y*y);
    var theta = golden * i;
    pts.push({ x: Math.cos(theta)*r*RADIUS, y: y*RADIUS, z: Math.sin(theta)*r*RADIUS });
  }
  return pts;
}

var spherePoints = fibonacci_sphere(COUNT);
for (var i = 0; i < COUNT; i++) {
  var p = spherePoints[i];
  particles.push({
    curX: (Math.random()-0.5)*W, curY: (Math.random()-0.5)*H, curZ: (Math.random()-0.5)*500,
    tx: p.x, ty: p.y, tz: p.z,
    baseX: p.x, baseY: p.y, baseZ: p.z
  });
}

var rotX = 0, rotY = 0;
var mouseX = CX, mouseY = CY;
canvas.addEventListener('mousemove', function(e) {
  var r = canvas.getBoundingClientRect();
  mouseX = e.clientX - r.left;
  mouseY = e.clientY - r.top;
});

function drawGlobe() {
  ctx.fillStyle = 'rgba(0,0,0,0.2)';
  ctx.fillRect(0, 0, W, H);
  t += 0.035;

  var targetRotY = (mouseX - CX) / W * 1.2;
  var targetRotX = (mouseY - CY) / H * 1.2;
  rotY += (targetRotY - rotY) * 0.05;
  rotX += (targetRotX - rotX) * 0.05;

  // ── VIBRATION ──
  var jitter = 0;
  if (globeState === 'speaking') {
    jitter = globeAmplitude * 60 + 10;
  } else if (globeState === 'listening') {
    jitter = (Math.random() * 15) + 8;
  } else if (globeState === 'thinking') {
    jitter = 3;
  }

  var renderList = [];
  var sinY = Math.sin(rotY), cosY = Math.cos(rotY);
  var sinX = Math.sin(rotX), cosX = Math.cos(rotX);

  for (var i = 0; i < COUNT; i++) {
    var p = particles[i];
    var targetX = p.tx, targetY = p.ty, targetZ = p.tz;

    if (jitter > 0) {
      targetX += (Math.random()-0.5) * jitter;
      targetY += (Math.random()-0.5) * jitter;
      targetZ += (Math.random()-0.5) * jitter;
    }

    p.curX += (targetX - p.curX) * 0.25;
    p.curY += (targetY - p.curY) * 0.25;
    p.curZ += (targetZ - p.curZ) * 0.25;

    var x = p.curX, y = p.curY, z = p.curZ;
    var rx1 = x*cosY + z*sinY;
    var rz1 = -x*sinY + z*cosY;
    var ry2 = y*cosX - rz1*sinX;
    var rz2 = y*sinX + rz1*cosX;

    var perspective = 800;
    var scale = perspective / (perspective + rz2);
    if (scale > 0) {
      renderList.push({ x: CX+rx1*scale, y: CY+ry2*scale, z: rz2, s: scale });
    }
  }

  renderList.sort(function(a,b) { return b.z - a.z; });

  // ── DISTINCT COLOR MODES ──
  var cr = 0, cg = 212, cb = 255;
  if (globeState === 'booting')        { cr = 0;   cg = 180; cb = 255; t += 0.05; }
  else if (globeState === 'sleeping')  { cr = 80;  cg = 80;  cb = 80;  }
  else if (globeState === 'active')    { cr = 0;   cg = 100; cb = 255; }
  else if (globeState === 'listening') { cr = 0;   cg = 255; cb = 150; t += 0.02; }
  else if (globeState === 'thinking')  { cr = 168; cg = 85;  cb = 247; }
  else if (globeState === 'speaking')  { cr = 0;   cg = 255; cb = 255; t += 0.04; }
  else if (globeState === 'error')     { cr = 255; cg = 0;   cb = 0;   }

  for (var j = 0; j < renderList.length; j++) {
    var pt = renderList[j];
    var alpha = Math.min(1, Math.max(0.1, pt.s * 0.8));
    var size = Math.max(1, pt.s * 1.5);
    ctx.fillStyle = 'rgba(' + cr + ',' + cg + ',' + cb + ',' + alpha + ')';
    ctx.fillRect(pt.x, pt.y, size, size);
  }

  requestAnimationFrame(drawGlobe);
}
drawGlobe();
</script>
</body>
</html>"""

# ══════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("[System] Booting J.A.R.V.I.S UI...")

    api = JarvisAPI()
    _window = webview.create_window(
        "J.A.R.V.I.S",
        html=HTML_CODE,
        width=1180,
        height=750,
        background_color="#000000",
        js_api=api
    )
    _window.events.loaded += _on_loaded
    _window.events.closed += lambda: os._exit(0)
    signal.signal(signal.SIGINT, lambda s, f: os._exit(0))
    webview.start()
