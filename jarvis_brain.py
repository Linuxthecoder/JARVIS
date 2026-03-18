import os
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
import warnings
warnings.filterwarnings("ignore", category=FutureWarning)

import json
import time
import io
import threading
import asyncio
import traceback
import subprocess
import requests
import numpy as np
import sounddevice as sd
import psutil
import edge_tts
from pydub import AudioSegment
from dotenv import load_dotenv
from faster_whisper import WhisperModel
import speech_recognition as sr
import re

load_dotenv()

# ══════════════════════════════════════════════════════════════
#  CONFIGURATION
# ══════════════════════════════════════════════════════════════

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "api").lower()
OLLAMA_URL   = f"{os.getenv('OLLAMA_BASE_URL', 'http://localhost:11434').rstrip('/')}/api/chat"
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3")
OPENROUTER_KEY   = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.1-8b-instruct:free")
OPENROUTER_URL   = "https://openrouter.ai/api/v1/chat/completions"

VOIP_MAP = {
    "English": "en-GB-RyanNeural",
    "Hindi": "hi-IN-MadhurNeural",
    "Telugu": "te-IN-MohanNeural"
}
JARVIS_VOICE = VOIP_MAP["English"]
CURRENT_LANGUAGE = "English"

def get_system_prompt():
    return f"""You are J.A.R.V.I.S., a highly advanced AI developed by Tony Stark.
You are assisting Adarsh. Be concise, professional, and extremely brief (use as few tokens as possible).
If asked to stop, acknowledge and go to sleep.
CRITICAL: You MUST respond in the {CURRENT_LANGUAGE} language ALWAYS!

You have system integration capabilities. You can use these tags silently in your response to perform actions:
1. Open App / Command: <CMD>notepad</CMD> (or <CMD>explorer</CMD>)
2. Search Web: <WEB>latest news</WEB>
3. Create File: <FILE name="script.py">print("hello")</FILE>
When asked to perform a task, include the tag in your response. Do not narrate everything.
"""

SAMPLERATE = 16000
WAKE_WORDS = ["jarvis", "jarv", "travis", "service", "start", "wake up", "hey jarvis", "hi jarvis", "hello jarvis"]
EXIT_WORDS = ["go to sleep", "stop listening", "goodbye jarvis", "bye"]
STOP_WORDS = ["stop", "shut up", "quiet", "halt", "break", "enough", "ok jarvis stop", "ok jarvis enough", "jarvis stop"]

# ══════════════════════════════════════════════════════════════
#  UI CALLBACK SYSTEM (replaces WebSocket)
# ══════════════════════════════════════════════════════════════

_ui_callback = None

def set_ui_callback(cb):
    """Set the callback function for pushing updates to the UI."""
    global _ui_callback
    _ui_callback = cb

def push_ui(msg):
    """Push a message dict to the UI instantly via callback."""
    if _ui_callback:
        try:
            _ui_callback(msg)
        except Exception:
            pass

# ══════════════════════════════════════════════════════════════
#  ASYNC EVENT LOOP (for Edge TTS only)
# ══════════════════════════════════════════════════════════════

_tts_loop = None

def _run_tts_loop():
    global _tts_loop
    _tts_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_tts_loop)
    _tts_loop.run_forever()

# ══════════════════════════════════════════════════════════════
#  JARVIS BRAIN
# ══════════════════════════════════════════════════════════════

class JarvisBrain:
    def __init__(self):
        self.active = False
        self.state = "booting"
        self.stt = None
        self.stt_ready = False
        self.api_requests = 0
        self.history = []
        self.last_question = "No active queries."
        self.last_response = "Waiting for interaction..."
        self.stop_playback = False

    def warmup_models(self):
        try:
            self.log_activity("info", "Warming up STT engine...")
            self.stt = WhisperModel("tiny.en", device="cpu", compute_type="int8")
            self.stt_ready = True
            self.log_activity("success", "STT Engine Ready")
            self.log_activity("success", "Voice: Edge TTS Active")
            self.set_state("sleeping", "READY", "SAY 'JARVIS' TO WAKE")
        except Exception as e:
            self.log_activity("error", f"Init Error: {e}")
            self.broadcast_error("Initialization Failure", traceback.format_exc())

    def set_state(self, state, text=None, sub=None):
        self.state = state
        push_ui({"type": "status", "state": state, "text": text or state.upper(), "sub": sub or ""})

    def log_activity(self, level, text):
        push_ui({"type": "activity", "level": level, "text": text})

    def _clean_text_for_tts(self, text):
        clean = re.sub(r'[*#>`\-_]', ' ', text)
        clean = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', clean)
        clean = re.sub(r'\s+', ' ', clean).strip()
        return clean

    def _fallback_speak(self, text):
        try:
            clean_text = self._clean_text_for_tts(text)
            safe = clean_text.replace('"', "'").replace('\n', ' ')
            subprocess.run(["powershell", "-Command",
                f'Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak("{safe}")'],
                check=False)
        except:
            pass

    async def _generate_edge_tts(self, text):
        clean_text = self._clean_text_for_tts(text)
        communicate = edge_tts.Communicate(clean_text, voice=JARVIS_VOICE, rate="-5%", pitch="-5Hz")
        audio_bytes = b""
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_bytes += chunk["data"]
        return audio_bytes

    def tts_speak(self, text):
        if not text:
            return
        self.set_state("speaking", "SPEAKING", "AUDIO OUTPUT")
        try:
            # Generate audio via the dedicated TTS event loop
            if _tts_loop:
                future = asyncio.run_coroutine_threadsafe(self._generate_edge_tts(text), _tts_loop)
                audio_bytes = future.result(timeout=30)
            else:
                audio_bytes = asyncio.run(self._generate_edge_tts(text))

            seg = AudioSegment.from_mp3(io.BytesIO(audio_bytes))
            samples = np.array(seg.get_array_of_samples(), dtype=np.float32)
            samples /= (2 ** (seg.sample_width * 8 - 1))
            if seg.channels == 2:
                samples = samples.reshape((-1, 2)).mean(axis=1)

            self.stop_playback = False
            sd.play(samples, seg.frame_rate)

            # Real-time amplitude monitor using sliding window
            def monitor_amp():
                chunk_size = int(seg.frame_rate * 0.05)
                idx = 0
                total = len(samples)
                while sd.get_stream() and sd.get_stream().active and not self.stop_playback:
                    end = min(idx + chunk_size, total)
                    if idx < total:
                        window = samples[idx:end]
                        amp = float(np.abs(window).mean() * 25)
                        amp = min(amp, 1.0)
                    else:
                        amp = 0.0
                    idx += chunk_size
                    push_ui({"type": "amplitude", "value": amp})
                    time.sleep(0.05)
                push_ui({"type": "amplitude", "value": 0})

            threading.Thread(target=monitor_amp, daemon=True).start()

            while sd.get_stream() and sd.get_stream().active:
                if self.stop_playback:
                    sd.stop()
                    break
                time.sleep(0.1)

        except Exception:
            self._fallback_speak(text)

        if self.active:
            self.set_state("active", "READY", "AWAITING COMMAND")
        else:
            self.set_state("sleeping", "SLEEPING", "SAY 'JARVIS' TO WAKE")

    def execute_commands(self, text):
        import webbrowser
        cmds = re.findall(r'<CMD>(.*?)</CMD>', text)
        for cmd in cmds:
            self.log_activity("success", f"Executing: {cmd}")
            try:
                subprocess.Popen(cmd, shell=True)
            except Exception as e:
                self.log_activity("error", f"Command failed: {e}")

        webs = re.findall(r'<WEB>(.*?)</WEB>', text)
        for q in webs:
            self.log_activity("success", f"Web Search: {q}")
            try:
                webbrowser.open(f"https://www.google.com/search?q={q}")
            except Exception as e:
                self.log_activity("error", f"Search failed: {e}")

        files = re.findall(r'<FILE\s+name=["\'](.+?)["\']>(.*?)</FILE>', text, flags=re.DOTALL)
        for name, content in files:
            self.log_activity("success", f"Created file: {name}")
            try:
                with open(name, "w", encoding="utf-8") as f:
                    f.write(content.strip())
                push_ui({"type": "file_created", "name": name})
            except Exception as e:
                self.log_activity("error", f"File write failed: {e}")

    def process_ai(self, prompt):
        self.set_state("thinking", "PROCESSING", "CONSULTING BRAIN")
        self.log_activity("info", f"User: {prompt}")
        self.history.append({"role": "user", "content": prompt})
        self.api_requests += 1
        try:
            msgs = [{"role": "system", "content": get_system_prompt()}] + self.history
            if LLM_PROVIDER == "api":
                r = requests.post(OPENROUTER_URL,
                    headers={"Authorization": f"Bearer {OPENROUTER_KEY}"},
                    json={"model": OPENROUTER_MODEL, "messages": msgs, "stream": True},
                    stream=True)
            else:
                r = requests.post(OLLAMA_URL,
                    json={"model": OLLAMA_MODEL, "messages": msgs, "stream": True},
                    stream=True)

            push_ui({"type": "token", "clear": True, "text": ""})
            full_response = ""

            for line in r.iter_lines():
                if not line or self.stop_playback:
                    continue
                try:
                    line_text = line.decode('utf-8')
                    token = ""
                    if LLM_PROVIDER == "api":
                        if line_text.startswith("data: "):
                            payload = line_text[6:].strip()
                            if payload == "[DONE]":
                                continue
                            data = json.loads(payload)
                            token = data["choices"][0]["delta"].get("content", "") or ""
                    else:
                        data = json.loads(line_text)
                        token = data["message"].get("content", "") or ""

                    if token:
                        full_response += token
                        push_ui({"type": "token", "text": token})
                except:
                    pass

            self.history.append({"role": "assistant", "content": full_response})
            self.last_response = full_response

            self.execute_commands(full_response)

            if not self.stop_playback:
                speech_text = re.sub(r'<(CMD|WEB|FILE).*?>.*?</\1>', '', full_response, flags=re.DOTALL)
                self.tts_speak(speech_text)
        except Exception:
            self.broadcast_error("AI Error", traceback.format_exc())

    def broadcast_error(self, title, details):
        push_ui({"type": "error_log", "title": title, "details": details})

    def listen_loop(self):
        print("[Brain] Listen loop started.")
        recognizer = sr.Recognizer()
        recognizer.energy_threshold = 300
        recognizer.dynamic_energy_threshold = True
        recognizer.pause_threshold = 0.8

        with sr.Microphone(sample_rate=SAMPLERATE) as source:
            recognizer.adjust_for_ambient_noise(source, duration=1)
            while True:
                try:
                    stt_engine = self.stt
                    if not self.stt_ready or stt_engine is None:
                        time.sleep(0.5)
                        continue

                    audio = recognizer.listen(source, timeout=5, phrase_time_limit=15)
                    audio_data = np.frombuffer(audio.get_raw_data(), np.int16).astype(np.float32) / 32768.0

                    # Push input amplitude for globe vibration
                    amp = min(float(np.abs(audio_data).mean() * 50), 1.0)
                    push_ui({"type": "amplitude", "value": amp})
                    self.set_state("listening", "HEARING...", "VOICE ACTIVE")

                    segments, _ = stt_engine.transcribe(audio_data, language="en", vad_filter=False)
                    text = "".join(s.text for s in segments).strip().lower()

                    if text:
                        self.last_question = text
                        push_ui({"type": "user_caption", "text": text})

                        if any(w in text for w in STOP_WORDS):
                            self.stop_playback = True
                            sd.stop()
                            self.log_activity("warning", "INTERRUPTED: System silenced.")
                            self.set_state("active", "READY", "HALTED")
                            continue

                        if not self.active:
                            if any(w in text for w in WAKE_WORDS):
                                self.active = True
                                self.set_state("active", "SYSTEM ACTIVE", "HELLO ADARSH")
                                self.tts_speak("Yes, Adarsh.")
                        else:
                            if any(w in text for w in EXIT_WORDS):
                                self.active = False
                                self.set_state("sleeping", "SLEEPING", "SAY 'JARVIS' TO WAKE")
                                self.tts_speak("Going to sleep.")
                            else:
                                self.process_ai(text)
                    else:
                        if self.active:
                            self.set_state("active", "READY", "AWAITING COMMAND")
                        else:
                            self.set_state("sleeping", "SLEEPING", "SAY 'JARVIS' TO WAKE")

                    push_ui({"type": "amplitude", "value": 0})

                except sr.WaitTimeoutError:
                    pass
                except Exception:
                    self.broadcast_error("STT Error", traceback.format_exc())
                time.sleep(0.01)


# ══════════════════════════════════════════════════════════════
#  SINGLETON + STARTUP
# ══════════════════════════════════════════════════════════════

brain = JarvisBrain()

def start_brain():
    """Start all brain subsystems (call from UI after window is ready)."""
    # Start dedicated async loop for TTS
    threading.Thread(target=_run_tts_loop, daemon=True).start()
    time.sleep(0.2)
    # Warmup STT model
    threading.Thread(target=brain.warmup_models, daemon=True).start()
    # Start voice listen loop
    threading.Thread(target=brain.listen_loop, daemon=True).start()