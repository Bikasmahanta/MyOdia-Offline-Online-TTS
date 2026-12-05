#!/usr/bin/env python3
"""My TTS: offline Odia TTS HTTP server + web UI.

Optional cloud engines: Sarvam Bulbul v3 / v4 Flash and ElevenLabs (Eleven v3).

Run:
    python3 server.py                 # http://127.0.0.1:8765
    python3 server.py --port 9000
    SARVAM_API_KEY=... python3 server.py       # enables the Bulbul option
    ELEVENLABS_API_KEY=... python3 server.py   # enables the ElevenLabs option

API:
    GET  /health
    GET  /voices
    GET  /tts?text=...&voice=female&speed=1.0&engine=offline&language=or
    POST /tts          (JSON or form: text, voice, speed, engine, model, language)
    POST /config/key   (JSON: provider, key)   saves a key privately
    -> /tts returns audio/wav
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import engine

SARVAM_URL = "https://api.sarvam.ai/text-to-speech"
SARVAM_LANG = "od-IN"
SARVAM_LANGS = {
    "or": "od-IN", "od": "od-IN", "hi": "hi-IN", "bn": "bn-IN", "ta": "ta-IN",
    "te": "te-IN", "mr": "mr-IN", "gu": "gu-IN", "kn": "kn-IN", "ml": "ml-IN",
    "pa": "pa-IN", "en": "en-IN",
}
SARVAM_MODELS = {"bulbul": "bulbul:v3", "bulbul:v3": "bulbul:v3", "bulbul:v4-flash": "bulbul:v4-flash"}
DEFAULT_SPEAKERS = {"bulbul:v3": "aditya", "bulbul:v4-flash": "aditya_hi_conversational"}
# Curated v4-flash personas that work with Odia text (v4 has no Odia-specific ID).
V4_SPEAKERS = [
    "aditya_hi_conversational", "kavya_hi_conversational", "rahul_hi_conversational",
    "sumit_hi_conversational", "amit_hi_conversational", "manan_hi_conversational",
]
DEVICE_FILE = Path(os.environ.get("SARVAM_DEVICE_FILE",
                                  os.path.expanduser("~/.config/odia-tts/device_id")))
SARVAM_KEY_FILE = Path(os.environ.get(
    "SARVAM_KEY_FILE", os.path.expanduser("~/.config/odia-tts/sarvam.key")))


def _device_id() -> str:
    """Stable X-Device-Id for bulbul:v4-flash (required by the API)."""
    env = os.environ.get("SARVAM_DEVICE_ID")
    if env:
        return env
    try:
        value = DEVICE_FILE.read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        pass
    import uuid

    value = str(uuid.uuid4())
    try:
        DEVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        DEVICE_FILE.write_text(value, encoding="utf-8")
        DEVICE_FILE.chmod(0o600)
    except OSError:
        pass
    return value


def resolve_model(name: str) -> str:
    return SARVAM_MODELS.get((name or "").strip().lower(), "bulbul:v3")


def _sarvam_key() -> str:
    value = os.environ.get("SARVAM_API_KEY")
    if not value:
        try:
            value = SARVAM_KEY_FILE.read_text(encoding="utf-8")
        except OSError:
            return ""
    value = (value or "").strip()
    if value in ("YOUR_SARVAM_KEY", "YOUR_API_KEY", "api-subscription-key"):
        return ""
    return value


# ---- ElevenLabs cloud mode -------------------------------------------------
ELEVENLABS_URL = "https://api.elevenlabs.io/v1"
ELEVENLABS_MODEL = os.environ.get("ELEVENLABS_MODEL", "eleven_v3")
ELEVENLABS_KEY_FILE = Path(os.environ.get(
    "ELEVENLABS_KEY_FILE", os.path.expanduser("~/.config/odia-tts/elevenlabs.key")))
_el_cache: dict = {"at": 0.0, "voices": []}


def _elevenlabs_key() -> str:
    value = os.environ.get("ELEVENLABS_API_KEY")
    if not value:
        try:
            value = ELEVENLABS_KEY_FILE.read_text(encoding="utf-8")
        except OSError:
            return ""
    value = (value or "").strip()
    if value in ("YOUR_ELEVENLABS_KEY", "YOUR_API_KEY", "xi-api-key"):
        return ""
    return value


def elevenlabs_voices(force: bool = False) -> list[dict]:
    """Return the account's voices as [{id, name}], cached for 5 minutes."""
    key = _elevenlabs_key()
    if not key:
        return []
    now = time.time()
    if not force and now - _el_cache["at"] < 300:
        return _el_cache["voices"]
    req = urllib.request.Request(f"{ELEVENLABS_URL}/voices", headers={"xi-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            body = json.load(res)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_elevenlabs_error(detail, exc.code)) from exc
    voices = [{"id": v.get("voice_id", ""), "name": v.get("name", "voice")}
              for v in body.get("voices", []) if v.get("voice_id")]
    _el_cache.update(at=now, voices=voices)
    return voices


def elevenlabs_tts(text: str, voice_id: str, speed: float = 1.0,
                   language: str = "or") -> bytes:
    key = _elevenlabs_key()
    if not key:
        raise RuntimeError(
            "ELEVENLABS_API_KEY is not set; add a key to use ElevenLabs")
    if not voice_id:
        raise RuntimeError("no ElevenLabs voice selected")
    chunks = []
    for part in _split_text(text, 2500):
        payload = {
            "text": part,
            "model_id": ELEVENLABS_MODEL,
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
                "speed": max(0.7, min(1.2, speed)),
            },
        }
        # Eleven v3 auto-detects the language; it rejects some explicit
        # language_code values (including Odia), so we omit it.
        req = urllib.request.Request(
            f"{ELEVENLABS_URL}/text-to-speech/{urllib.parse.quote(voice_id)}"
            "?output_format=wav_24000",
            data=json.dumps(payload).encode("utf-8"),
            headers={"xi-api-key": key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as res:
                chunks.append(res.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"ElevenLabs API {exc.code}: {detail}") from exc
    if not chunks:
        raise RuntimeError("ElevenLabs returned no audio")
    if len(chunks) == 1:
        return chunks[0]
    # Concatenate multiple WAV chunks into one 24 kHz mono stream.
    pcm, rate = [], 24000
    for data in chunks:
        with wave.open(io.BytesIO(data), "rb") as f:
            rate = f.getframerate()
            pcm.append(f.readframes(f.getnframes()))
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"".join(pcm))
    return out.getvalue()


def _elevenlabs_error(detail: str, code: int) -> str:
    try:
        payload = json.loads(detail)
        info = payload.get("detail", payload)
        message = info.get("message") or info.get("status") or detail
    except Exception:  # noqa: BLE001
        message = detail
    return f"ElevenLabs error {code}: {message}"


def _check_elevenlabs_key(key: str) -> str:
    """Return 'ok' or 'missing_permissions'; raise for an invalid key."""
    req = urllib.request.Request(f"{ELEVENLABS_URL}/voices", headers={"xi-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            res.read(1)
        return "ok"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        if exc.code == 401 and "missing_permissions" in detail:
            return "missing_permissions"
        raise RuntimeError(_elevenlabs_error(detail, exc.code)) from exc


def save_key(provider: str, key: str) -> str:
    """Validate and persist an API key. Returns a warning string, if any."""
    provider = (provider or "").strip().lower()
    key = (key or "").strip()
    if provider not in ("elevenlabs", "sarvam"):
        raise ValueError("unknown provider")
    if not key:
        raise ValueError("empty key")
    warning = ""
    if provider == "elevenlabs":
        if _check_elevenlabs_key(key) == "missing_permissions":
            warning = ("Key saved, but it lacks the voices_read permission, so the "
                       "voice list cannot load. Enable Voices: Read in ElevenLabs, "
                       "or paste a voice ID manually below.")
        path = ELEVENLABS_KEY_FILE
        os.environ["ELEVENLABS_API_KEY"] = key
        _el_cache.update(at=0.0, voices=[])
    else:
        path = SARVAM_KEY_FILE
        os.environ["SARVAM_API_KEY"] = key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key, encoding="utf-8")
    path.chmod(0o600)
    return warning


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>My TTS</title>
<style>
  :root { color-scheme: dark; font-family: system-ui, sans-serif; }
  [hidden] { display: none !important; }
  body { margin: 0; background: #0e1117; color: #e6e9ef; }
  .wrap { max-width: 720px; margin: 0 auto; padding: 24px 18px 40px; }
  h1 { font-size: 21px; margin: 0 0 6px; }
  .sub { font-size: 13px; color: #9aa6b8; margin-bottom: 18px; }
  label { display: block; font-size: 13px; font-weight: 600; margin: 14px 0 6px; color: #c9d2e0; }
  textarea, select, input[type=number], input[type=password], input[type=text] { width: 100%; box-sizing: border-box; background: #161b25;
      color: #e6e9ef; border: 1px solid #2c394d; border-radius: 10px; padding: 10px 12px; font: inherit; font-size: 15px; }
  textarea { min-height: 110px; resize: vertical; font-size: 17px; }
  .fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }
  .field label { margin-top: 0; }
  .btn { display: block; width: 100%; box-sizing: border-box; margin-top: 16px; padding: 13px;
      border: 0; border-radius: 10px; font: inherit; font-weight: 700; font-size: 15px;
      text-align: center; text-decoration: none; cursor: pointer; }
  .btn-primary { background: #4f7cff; color: #fff; }
  .btn-primary:disabled { opacity: .55; cursor: default; }
  .btn-secondary { background: #1b2330; color: #e6e9ef; border: 1px solid #2c394d; }
  .btn-secondary:hover { background: #222c3a; }
  #status { margin-top: 12px; font-size: 13px; color: #9aa6b8; min-height: 20px; }
  #status.err { color: #ff8b8b; }
  audio { width: 100%; margin-top: 14px; }
  code { background: #161b25; padding: 2px 5px; border-radius: 5px; font-size: 12px; }
  #progress { height: 10px; margin-top: 14px; background: #1b2330; border-radius: 999px; overflow: hidden; }
  #bar { height: 100%; width: 0%; border-radius: 999px;
      background: linear-gradient(90deg, #4f7cff, #7aa2ff); transition: width .25s ease; }
  #stats { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
  .stat { background: #161b25; border: 1px solid #2c394d; border-radius: 8px;
      padding: 6px 10px; font-size: 12px; color: #9aa6b8; }
  .stat b { color: #e6e9ef; font-weight: 600; }
  details { margin-top: 24px; border-top: 1px solid #222c3a; padding-top: 12px; }
  summary { cursor: pointer; font-size: 13px; font-weight: 600; color: #c9d2e0; }
  .keyrow { margin-top: 14px; }
  .keyline { display: flex; gap: 8px; }
  .keyline input { flex: 1; min-width: 0; }
  .keyline button { margin: 0; width: auto; padding: 0 18px; min-height: 44px; border: 0;
      border-radius: 10px; background: #4f7cff; color: #fff; font: inherit; font-weight: 700;
      font-size: 14px; cursor: pointer; }
  .keyline button:disabled { opacity: .55; cursor: default; }
  .keystatus { font-size: 12px; color: #9aa6b8; margin-top: 5px; }
  .keystatus.ok { color: #7ee2a8; }
  .keystatus.bad { color: #ff8b8b; }
  .keystatus.warn { color: #f2c46d; }
  .keyhint { font-size: 12px; color: #6f7c90; margin-top: 12px; line-height: 1.5; }
  @media (max-width: 460px) {
    .wrap { padding: 18px 14px 32px; }
    .keyline { flex-direction: column; }
    .keyline button { width: 100%; padding: 12px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <h1>My TTS</h1>
  <div class="sub">Offline Odia engine plus Sarvam Bulbul and ElevenLabs cloud voices.</div>

  <label for="text">Text</label>
  <textarea id="text">ନମସ୍କାର! ସର୍ବମ୍ ଏଆଇକୁ ଆପଣଙ୍କ ସ୍ୱାଗତ। ଆଜି ପାଣିପାଗ ବହୁତ ଭଲ ଅଛି।</textarea>

  <div class="fields">
    <div class="field">
      <label for="language">Language</label>
      <select id="language"></select>
      <div class="keyhint" id="langHint"></div>
    </div>
    <div class="field">
      <label for="voice">Artist</label>
      <select id="voice">
        <option value="female">Female (offline)</option>
        <option value="male">Male (offline)</option>
      </select>
    </div>
  </div>

  <div class="fields">
    <div class="field">
      <label for="engine">Engine</label>
      <select id="engine">
        <option value="offline">Offline (Tiny TTS)</option>
        <option value="bulbul:v3">Bulbul v3 (cloud)</option>
        <option value="bulbul:v4-flash">Bulbul v4 Flash (cloud)</option>
        <option value="elevenlabs">ElevenLabs (cloud)</option>
      </select>
    </div>
    <div class="field">
      <label for="speed">Speed</label>
      <input id="speed" type="number" min="0.5" max="2" step="0.1" value="1.0">
    </div>
  </div>

  <div id="manualVoiceWrap" hidden>
    <label for="manualVoice">ElevenLabs voice ID (optional)</label>
    <input id="manualVoice" type="text" placeholder="Paste a voice ID from ElevenLabs" autocomplete="off" spellcheck="false">
    <div class="keyhint">Use this if your API key cannot list voices. The ID is the last part of the voice URL.</div>
  </div>

  <button id="go" class="btn btn-primary">Generate speech</button>
  <div id="status">Ready.</div>
  <div id="progress" hidden><div id="bar"></div></div>
  <div id="stats" hidden>
    <span class="stat" title="Characters sent to the engine (Sarvam/ElevenLabs bill per character)">Token used: <b id="s-chars">0</b> chars</span>
    <span class="stat">Audio: <b id="s-dur">0.0</b> s</span>
    <span class="stat">Time: <b id="s-time">0.00</b> s</span>
    <span class="stat">Model: <b id="s-model">—</b></span>
  </div>
  <audio id="player" controls hidden></audio>
  <a id="dl" class="btn btn-secondary" hidden download="odia.wav">Download WAV</a>

  <details id="keys">
    <summary>API keys</summary>
    <div class="keyrow">
      <label for="elkey">ElevenLabs API key</label>
      <div class="keyline">
        <input id="elkey" type="password" placeholder="xi-api-key" autocomplete="off" spellcheck="false">
        <button class="savekey" data-provider="elevenlabs">Save</button>
      </div>
      <div class="keystatus" id="elstatus">Checking…</div>
    </div>
    <div class="keyrow">
      <label for="svkey">Sarvam API key</label>
      <div class="keyline">
        <input id="svkey" type="password" placeholder="api-subscription-key" autocomplete="off" spellcheck="false">
        <button class="savekey" data-provider="sarvam">Save</button>
      </div>
      <div class="keystatus" id="svstatus">Checking…</div>
    </div>
    <div class="keyhint">Keys are stored privately in ~/.config/odia-tts/ (mode 600) and are never sent back to the page.</div>
  </details>
</div>
<script>
  const $ = id => document.getElementById(id);
  const statusEl = $('status'), player = $('player'), dl = $('dl');
  const progressEl = $('progress'), barEl = $('bar'), statsEl = $('stats');
  let url = null, timer = null, pct = 0;
  function say(m, err) { statusEl.textContent = m; statusEl.className = err ? 'err' : ''; }
  function startProgress() {
    clearInterval(timer);
    pct = 4;
    barEl.style.width = pct + '%';
    progressEl.hidden = false;
    statsEl.hidden = true;
    timer = setInterval(() => {
      pct += (92 - pct) * 0.05;
      barEl.style.width = pct.toFixed(1) + '%';
      statusEl.textContent = 'Generating… ' + Math.round(pct) + '%';
    }, 120);
  }
  function finishProgress() {
    clearInterval(timer); timer = null;
    barEl.style.width = '100%';
    setTimeout(() => { progressEl.hidden = true; barEl.style.width = '0%'; }, 500);
  }
  const INDIC_LANGS = [
    ['or', 'Odia'], ['hi', 'Hindi'], ['bn', 'Bengali'], ['ta', 'Tamil'],
    ['te', 'Telugu'], ['mr', 'Marathi'], ['gu', 'Gujarati'], ['kn', 'Kannada'],
    ['ml', 'Malayalam'], ['pa', 'Punjabi'], ['en', 'English'],
  ];
  const LANGUAGES = {
    offline: [['or', 'Odia']],
    'bulbul:v3': INDIC_LANGS,
    'bulbul:v4-flash': INDIC_LANGS,
    elevenlabs: INDIC_LANGS,
  };
  const VOICES = {
    offline: [['female', 'Female (offline)'], ['male', 'Male (offline)']],
    'bulbul:v3': [['aditya', 'Aditya (Bulbul v3)']],
    'bulbul:v4-flash': [
      ['aditya_hi_conversational', 'Aditya (v4 Flash)'],
      ['kavya_hi_conversational', 'Kavya (v4 Flash)'],
      ['rahul_hi_conversational', 'Rahul (v4 Flash)'],
      ['sumit_hi_conversational', 'Sumit (v4 Flash)'],
      ['amit_hi_conversational', 'Amit (v4 Flash)'],
      ['manan_hi_conversational', 'Manan (v4 Flash)'],
    ],
  };
  let elevenVoices = null;
  function setVoiceOptions(list) {
    $('voice').innerHTML = list.length
      ? list.map(([v, label]) => `<option value="${v}">${label}</option>`).join('')
      : '<option value="">No voices available</option>';
  }
  function syncLanguage() {
    const sel = $('engine').value;
    const list = LANGUAGES[sel] || LANGUAGES.offline;
    const current = $('language').value;
    $('language').innerHTML = list.map(([v, label]) =>
      `<option value="${v}">${label}</option>`).join('');
    if (list.some(([v]) => v === current)) $('language').value = current;
    $('langHint').textContent = sel === 'elevenlabs'
      ? 'ElevenLabs auto-detects the language from the text.'
      : (sel === 'offline' ? 'Offline model supports Odia only.' : '');
  }
  async function syncVoices() {
    const sel = $('engine').value;
    $('manualVoiceWrap').hidden = sel !== 'elevenlabs';
    if (sel !== 'elevenlabs') {
      setVoiceOptions(VOICES[sel] || VOICES.offline);
      return;
    }
    if (elevenVoices && elevenVoices.length) { setVoiceOptions(elevenVoices); return; }
    $('voice').innerHTML = '<option value="">Loading voices…</option>';
    try {
      const res = await fetch('/voices');
      const j = await res.json();
      elevenVoices = (j.elevenlabs || []).map(v => [v.id, v.name]);
      if (j.elevenlabs_error) {
        setKeyStatus('elevenlabs', 'warn', String(j.elevenlabs_error).slice(0, 160));
      }
    } catch (e) { elevenVoices = []; }
    if (elevenVoices.length) {
      setVoiceOptions(elevenVoices);
    } else {
      $('voice').innerHTML = '<option value="">No voices — use a voice ID below</option>';
      say('ElevenLabs: no voices loaded. Paste a voice ID below, or enable Voices: Read on your key.');
    }
  }
  $('engine').addEventListener('change', () => { syncLanguage(); syncVoices(); });
  syncLanguage();
  syncVoices();

  function setKeyStatus(provider, kind, msg) {
    const el = provider === 'elevenlabs' ? $('elstatus') : $('svstatus');
    el.className = 'keystatus' + (kind ? ' ' + kind : '');
    el.textContent = msg || (kind === 'ok' ? 'Configured' : 'Not configured');
  }
  async function refreshKeyStatus() {
    try {
      const j = await (await fetch('/health')).json();
      setKeyStatus('elevenlabs', j.elevenlabs_configured ? 'ok' : '');
      setKeyStatus('sarvam', j.bulbul_configured ? 'ok' : '');
    } catch (e) {
      setKeyStatus('elevenlabs', 'bad', 'Status unavailable');
      setKeyStatus('sarvam', 'bad', 'Status unavailable');
    }
  }
  document.querySelectorAll('.savekey').forEach(btn => {
    btn.addEventListener('click', async () => {
      const provider = btn.dataset.provider;
      const input = provider === 'elevenlabs' ? $('elkey') : $('svkey');
      const key = input.value.trim();
      if (!key) { setKeyStatus(provider, 'bad', 'Paste a key first.'); return; }
      btn.disabled = true;
      setKeyStatus(provider, '', 'Saving…');
      try {
        const res = await fetch('/config/key', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ provider, key })
        });
        const j = await res.json().catch(() => ({}));
        if (!res.ok || !j.ok) throw new Error(j.error || ('HTTP ' + res.status));
        input.value = '';
        const warning = j.warning || '';
        if (warning) {
          setKeyStatus(provider, 'warn', warning);
        } else {
          setKeyStatus(provider, 'ok', 'Saved — ready to use.');
        }
        if (provider === 'elevenlabs') {
          elevenVoices = null;
          if ($('engine').value === 'elevenlabs') syncVoices();
        }
      } catch (e) {
        setKeyStatus(provider, 'bad', 'Error: ' + (e && e.message ? e.message : e));
      } finally {
        btn.disabled = false;
      }
    });
  });
  refreshKeyStatus();
  $('go').addEventListener('click', async () => {
    const text = $('text').value.trim();
    if (!text) { say('Enter some text.', true); return; }
    $('go').disabled = true;
    if (url) { URL.revokeObjectURL(url); url = null; }
    player.hidden = true; dl.hidden = true;
    startProgress();
    say('Generating…');
    try {
      const sel = $('engine').value;
      const params = { text, voice: $('voice').value, speed: $('speed').value,
                       language: $('language').value };
      if (sel === 'offline') {
        params.engine = 'offline';
      } else if (sel === 'elevenlabs') {
        const manual = $('manualVoice').value.trim();
        const voice = manual || params.voice;
        if (!voice) {
          throw new Error('No ElevenLabs voice selected. Paste a voice ID below, or add a voice in ElevenLabs.');
        }
        params.voice = voice;
        params.engine = 'elevenlabs';
        params.model = 'eleven_v3';
      } else {
        params.engine = 'bulbul';
        params.model = sel;
      }
      const res = await fetch('/tts?' + new URLSearchParams(params).toString());
      if (!res.ok) throw new Error((await res.text()).trim() || ('HTTP ' + res.status));
      const h = res.headers;
      const blob = await res.blob();
      url = URL.createObjectURL(blob);
      player.src = url; player.hidden = false;
      dl.href = url; dl.hidden = false;
      $('s-chars').textContent = h.get('X-Chars') || text.length;
      $('s-dur').textContent = (parseFloat(h.get('X-Audio-Seconds')) || 0).toFixed(1);
      $('s-time').textContent = (parseFloat(h.get('X-Gen-Seconds')) || 0).toFixed(2);
      $('s-model').textContent = h.get('X-Model') || '—';
      statsEl.hidden = false;
      finishProgress();
      say('Done — ' + (blob.size / 1024).toFixed(0) + ' KB');
      player.play().catch(() => {});
    } catch (e) {
      clearInterval(timer); timer = null;
      progressEl.hidden = true; barEl.style.width = '0%';
      say('Error: ' + (e && e.message ? e.message : e), true);
    } finally {
      $('go').disabled = false;
    }
  });
</script>
</body>
</html>
"""


def _split_text(text: str, limit: int) -> list[str]:
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    parts, cur = [], ""
    for ch in text:
        cur += ch
        if len(cur) >= limit and (ch in "।.!?" or len(cur) >= limit + 200):
            parts.append(cur.strip())
            cur = ""
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _decode_wav(data: bytes) -> tuple[bytes, int, int, int]:
    with wave.open(io.BytesIO(data), "rb") as f:
        return f.readframes(f.getnframes()), f.getnchannels(), f.getsampwidth(), f.getframerate()


def _wav_duration(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data), "rb") as f:
            return f.getnframes() / float(f.getframerate() or 1)
    except Exception:  # noqa: BLE001
        return 0.0


def sarvam_tts(text: str, speaker: str, pace: float, model: str = "bulbul:v3",
               language: str = "or") -> tuple[bytes, str]:
    key = _sarvam_key()
    if not key:
        raise RuntimeError("SARVAM_API_KEY is not set; Bulbul mode needs a Sarvam API key")
    model = resolve_model(model)
    speaker = (speaker or "").strip() or DEFAULT_SPEAKERS[model]
    headers = {"api-subscription-key": key, "Content-Type": "application/json"}
    if model == "bulbul:v4-flash":
        headers["X-Device-Id"] = _device_id()
    pcm_all, params, request_id = [], None, ""
    for part in _split_text(text, 2400):
        payload = {
            "text": part,
            "language_code": SARVAM_LANGS.get((language or "or").lower(), SARVAM_LANG),
            "speaker": speaker,
            "model": model,
            "pace": max(0.5, min(2.0, pace)),
            "speech_sample_rate": 24000,
            "enable_preprocessing": True,
        }
        req = urllib.request.Request(
            SARVAM_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as res:
                body = json.load(res)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"Sarvam API {exc.code}: {detail}") from exc
        request_id = request_id or body.get("request_id", "")
        for audio in body.get("audios", []):
            frames, channels, width, rate = _decode_wav(base64.b64decode(audio))
            params = params or (channels, width, rate)
            pcm_all.append(frames)
    if not pcm_all:
        raise RuntimeError("Sarvam returned no audio")
    channels, width, rate = params
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(width)
        f.setframerate(rate)
        f.writeframes(b"".join(pcm_all))
    return out.getvalue(), request_id


class Handler(BaseHTTPRequestHandler):
    server_version = "OdiaTTS/1.0"

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers",
                         "X-Engine, X-Model, X-Chars, X-Audio-Seconds, X-Gen-Seconds, X-Request-Id")
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, str(value))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _params(self) -> dict[str, str]:
        parsed = urllib.parse.urlparse(self.path)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        if self.command == "POST":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            ctype = self.headers.get("Content-Type", "")
            if "application/json" in ctype:
                try:
                    body = json.loads(raw or b"{}")
                    params.update({k: str(v) for k, v in body.items()})
                except json.JSONDecodeError:
                    pass
            elif raw:
                params.update({k: v[0] for k, v in urllib.parse.parse_qs(raw.decode("utf-8", "replace")).items()})
        return params

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/health":
            self._json(200, {
                "status": "ok",
                "engine": "offline",
                "model": "indic-tiny-tts-odia",
                "bulbul_configured": bool(_sarvam_key()),
                "elevenlabs_configured": bool(_elevenlabs_key()),
            })
        elif path == "/voices":
            el_voices, el_error = [], ""
            try:
                el_voices = elevenlabs_voices()
            except Exception as exc:  # noqa: BLE001
                el_error = str(exc)
            payload = {
                "offline": list(engine.list_voices().keys()),
                "bulbul": {
                    "bulbul:v3": ["aditya"],
                    "bulbul:v4-flash": V4_SPEAKERS,
                },
                "elevenlabs": el_voices,
                "defaults": DEFAULT_SPEAKERS,
            }
            if el_error:
                payload["elevenlabs_error"] = el_error
            self._json(200, payload)
        elif path == "/tts":
            self._handle_tts()
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path == "/tts":
            self._handle_tts()
        elif path == "/config/key":
            self._handle_key()
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")

    def _handle_key(self) -> None:
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if origin and (not host or urllib.parse.urlparse(origin).netloc != host):
            self._json(403, {"ok": False, "error": "forbidden origin"})
            return
        p = self._params()
        provider = (p.get("provider") or "").strip().lower()
        key = (p.get("key") or "").strip()
        try:
            warning = save_key(provider, key)
        except Exception as exc:  # noqa: BLE001
            self._json(400, {"ok": False, "error": str(exc)})
            return
        sys.stderr.write(f"config saved key for {provider}\n")
        self._json(200, {"ok": True, "provider": provider, "warning": warning})

    def _handle_tts(self) -> None:
        p = self._params()
        text = (p.get("text") or "").strip()
        if not text:
            self._send(400, b"missing text", "text/plain; charset=utf-8")
            return
        voice = p.get("voice") or "female"
        engine_name = p.get("engine") or "offline"
        model = p.get("model") or "bulbul:v3"
        language = (p.get("language") or "or").strip().lower()
        try:
            speed = float(p.get("speed") or 1.0)
        except ValueError:
            speed = 1.0
        if engine_name == "offline" and language not in ("or", "od", "or-in"):
            self._send(400, b"Offline model supports Odia only; choose a cloud engine for other languages.",
                       "text/plain; charset=utf-8")
            return
        started = time.time()
        request_id = ""
        try:
            if engine_name == "bulbul":
                data, request_id = sarvam_tts(text, speaker=voice, pace=speed, model=model,
                                              language=language)
                model_name = resolve_model(model)
            elif engine_name == "elevenlabs":
                data = elevenlabs_tts(text, voice_id=voice, speed=speed, language=language)
                model_name = ELEVENLABS_MODEL
            else:
                wav, rate, _ = engine.synthesize(text, voice=voice, speed=speed)
                data = engine.wav_bytes(wav, rate)
                model_name = "indic-tiny-tts-odia"
        except Exception as exc:  # noqa: BLE001
            self._send(500, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
            return
        took = time.time() - started
        headers = {
            "X-Engine": engine_name,
            "X-Model": model_name,
            "X-Chars": len(text),
            "X-Audio-Seconds": f"{_wav_duration(data):.2f}",
            "X-Gen-Seconds": f"{took:.2f}",
        }
        if request_id:
            headers["X-Request-Id"] = request_id
        sys.stderr.write(f"tts engine={engine_name} model={model_name} voice={voice} chars={len(text)} "
                         f"took={took:.2f}s bytes={len(data)}\n")
        self._send(200, data, "audio/wav", headers)


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Offline Odia TTS server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    print(f"Loading Odia model from {Path(__file__).resolve().parent} …", flush=True)
    engine.get_engine()
    print(f"Model ready. Open http://{args.host}:{args.port}/", flush=True)
    if os.environ.get("SARVAM_API_KEY"):
        print(f"Bulbul cloud mode enabled (default model={resolve_model(os.environ.get('SARVAM_MODEL', 'bulbul:v3'))}).", flush=True)
    else:
        print("Bulbul cloud mode disabled (set SARVAM_API_KEY to enable).", flush=True)
    if _elevenlabs_key():
        print(f"ElevenLabs cloud mode enabled (model={ELEVENLABS_MODEL}).", flush=True)
    else:
        print("ElevenLabs cloud mode disabled (set ELEVENLABS_API_KEY or ~/.config/odia-tts/elevenlabs.key).", flush=True)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
