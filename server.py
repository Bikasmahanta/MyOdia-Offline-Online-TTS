#!/usr/bin/env python3
"""My TTS: offline Odia TTS HTTP server + web UI.

Optional cloud engines: Sarvam Bulbul v3 / v4 Flash, ElevenLabs (Eleven v3),
Cartesia Sonic, Voicefinder (Voyager 1), Maya Research (Maya Calyx / Maya 2
Native) and AI4Bharat Indic Parler-TTS (via Replicate).

Run:
    python3 server.py                 # http://127.0.0.1:8765
    python3 server.py --port 9000
    SARVAM_API_KEY=... python3 server.py       # enables the Bulbul option
    ELEVENLABS_API_KEY=... python3 server.py   # enables the ElevenLabs option
    CARTESIA_API_KEY=... python3 server.py     # enables the Cartesia option
    VOICEFINDER_API_KEY=... python3 server.py  # enables the Voicefinder option
    MAYA_API_KEY=... python3 server.py         # enables the Maya option
    REPLICATE_API_TOKEN=... python3 server.py  # enables Indic Parler-TTS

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
SARVAM_USAGE_FILE = Path(os.environ.get(
    "SARVAM_USAGE_FILE", os.path.expanduser("~/.config/odia-tts/sarvam_usage.json")))
SARVAM_DASHBOARD = "https://dashboard.sarvam.ai"


def _sarvam_usage() -> dict:
    try:
        data = json.loads(SARVAM_USAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"chars": int(data.get("chars") or 0),
            "requests": int(data.get("requests") or 0)}


def _record_sarvam_usage(chars: int) -> None:
    usage = _sarvam_usage()
    usage["chars"] += max(0, int(chars))
    usage["requests"] += 1
    try:
        SARVAM_USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        SARVAM_USAGE_FILE.write_text(json.dumps(usage), encoding="utf-8")
    except OSError:
        pass


def sarvam_credits() -> dict:
    """Sarvam exposes no balance API, so report plan + local app usage."""
    usage = _sarvam_usage()
    return {
        "ok": False,
        "provider": "sarvam",
        "plan": "Starter",
        "balance": None,
        "error": "Sarvam has no public credit-balance API",
        "hint": "See Credits Left in the Sarvam dashboard: Settings → Billing.",
        "dashboard": SARVAM_DASHBOARD,
        "usage": usage,
    }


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

# Built-in ElevenLabs voices. No artist/library IDs are included any more.
#   tier "free"    -> verified to synthesize on this account's Free key
#   tier "paid"    -> library voice; API returns 402 paid_plan_required on Free
#   tier "creator" -> API returns 400 free_users_not_allowed (Creator+ needed)
#   tier "quota"   -> not verified: the key's free character quota ran out
ELEVENLABS_FREE_VOICES = [
    ("Bella", "EXAVITQu4vr4xnSDxMaL", "free"),
    ("Antoni", "ErXwobaYiN019PkySvjV", "free"),
    ("Arnold", "VR6AewLTigWG4xSOukaG", "free"),
    ("Adam", "pNInz6obpgDQGcFmaJgB", "free"),
    ("Lily", "pFZP5JQG7iQjIQuC4Bku", "free"),
    ("George", "JBFqnCBsd6RMkjVDRZzb", "free"),
]

ELEVENLABS_LEGACY_VOICES = [
    ("Rachel", "21m00Tcm4TlvDq8ikWAM", "paid"),
    ("Domi", "AZnzlk1XvdvUeBnXmlld", "paid"),
    ("Elli", "MF3mGyEYCl7XYWbV9V6O", "paid"),
    ("Josh", "TxGEqnHWrfWFTfGW9XjX", "paid"),
    ("Sam", "yoZ06aMxZJJ28mfd3POQ", "paid"),
    ("Charlotte", "XB0fDUnXU5powFXDhCwa", "paid"),
    ("Grace", "oWAxZDx7w5VEj9dCyTzz", "paid"),
    ("Dorothy", "ThT5KcBeYPX3keUQqHPh", "paid"),
    ("Emily", "LcfcDJNUP1GQjkzn1xUU", "paid"),
    ("Michael", "flq6f7yk4E4fJM5XTYuZ", "paid"),
    ("Callum", "N2lVS1w4EtoT3dr4eOWO", "quota"),
    ("Charlie", "IKne3meq5aSn9XLyUdCD", "quota"),
    ("Daniel", "onwK4e9ZLuTAKqWW03F9", "quota"),
    ("Alice", "Xb7hH8MSUJpSbSDYk0k2", "quota"),
    ("Matilda", "XrExE9yKIg1WjnnlVkGX", "quota"),
    ("Will", "bIHbv24MWmeRgasZH58o", "quota"),
    ("Jessica", "cgSgspJ2msm6clMCkdW9", "quota"),
    ("Eric", "cjVigY5qzO86Huf0OWal", "quota"),
    ("Chris", "iP95p4xoKVk53GoZ742B", "quota"),
    ("Brian", "nPczCjzI2devNBz1zQrb", "quota"),
    ("Bill", "pqHfZKP75CvOlQylNhV4", "quota"),
    ("Roger", "CwhRBWXzGAHq8TQ4Fs17", "quota"),
    ("Laura", "FGY2WhTYpPnrIDTdsKH5", "quota"),
    ("River", "SAz9YHcvj6GT2YYXdXww", "quota"),
    ("Harry", "SOYHLrjzK2X1ezoPC6cr", "quota"),
    ("Liam", "TX3LPaxmHKxFdv7VOQHJ", "quota"),
]

# Odia voices from the account. Both are library voices (paid plan).
ELEVENLABS_ODIA_VOICES = [
    ("Barsha", "Zcdoxp4Mfxbmk4fIwInk", "paid"),
    ("Dia", "R5wipoTROJYodqSRKyew", "paid"),
]

# Default voice for engine=elevenlabs when none is given. Bella works on Free.
ELEVENLABS_DEFAULT_VOICE = os.environ.get(
    "ELEVENLABS_DEFAULT_VOICE", "EXAVITQu4vr4xnSDxMaL")


def _elevenlabs_catalog() -> list[tuple[str, str, str]]:
    """(name, voice_id, tier) for every built-in voice."""
    return ELEVENLABS_FREE_VOICES + ELEVENLABS_LEGACY_VOICES + ELEVENLABS_ODIA_VOICES


def elevenlabs_builtin_voices() -> list[dict]:
    return [{"id": vid, "name": name, "tier": tier, "builtin": True}
            for name, vid, tier in _elevenlabs_catalog()]


def _voice_key(name: str) -> str:
    """Name used to spot duplicates; ignores suffixes like ' - Warm, Bright'."""
    base = (name or "").strip()
    for sep in (" - ", " – ", " — ", " ("):
        if sep in base:
            base = base.split(sep, 1)[0]
    return " ".join(base.lower().split())


# Artist/library voices that were removed. They are also filtered out of the
# account's own voice list so they cannot reappear with a descriptive suffix.
ELEVENLABS_HIDDEN = (
    "swastik", "sabyasachi", "biswajit", "archita", "aashutosh",
    "biju", "pratyasha", "monalisa", "namrata", "partha",
)


def _is_hidden_voice(name: str) -> bool:
    key = _voice_key(name)
    return any(key == h or key.startswith(h + " ") for h in ELEVENLABS_HIDDEN)


def resolve_elevenlabs_voice(voice: str) -> str:
    """Resolve a voice name (or partial label) to its ElevenLabs voice ID."""
    value = (voice or "").strip()
    if not value:
        return ""
    low = value.lower()
    key = _voice_key(value)
    catalog = _elevenlabs_catalog()
    for name, vid, _tier in catalog:
        if value == vid or key == _voice_key(name):
            return vid
    for name, vid, _tier in catalog:
        if _voice_key(name) in low:
            return vid
    return value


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
                   language: str = "or", model: str | None = None) -> bytes:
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
            "model_id": model or ELEVENLABS_MODEL,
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
    return _join_wavs(chunks)


def _elevenlabs_error(detail: str, code: int) -> str:
    try:
        payload = json.loads(detail)
        info = payload.get("detail", payload)
        message = info.get("message") or info.get("status") or detail
    except Exception:  # noqa: BLE001
        message = detail
    return f"ElevenLabs error {code}: {message}"


PLAN_NAMES = {
    "free": "Free", "starter": "Starter", "creator": "Creator", "pro": "Pro",
    "growing_business": "Scale", "scale": "Scale", "business": "Business",
    "scale_2024_08_10": "Business", "enterprise": "Enterprise",
}
_el_credits_cache: dict = {"at": 0.0, "data": None}


def elevenlabs_credits(force: bool = False) -> dict:
    """Plan name plus total/used/remaining credits for the ElevenLabs key."""
    key = _elevenlabs_key()
    if not key:
        return {"ok": False, "error": "No ElevenLabs API key configured"}
    now = time.time()
    if not force and _el_credits_cache["data"] and now - _el_credits_cache["at"] < 60:
        return _el_credits_cache["data"]
    req = urllib.request.Request(f"{ELEVENLABS_URL}/user/subscription",
                                 headers={"xi-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            body = json.load(res)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        hint = ""
        if "user_read" in detail:
            hint = ("Enable the 'User: Read' permission on the ElevenLabs API key "
                    "to show the credit balance.")
        return {"ok": False, "error": _elevenlabs_error(detail, exc.code), "hint": hint}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    total = int(body.get("character_limit") or 0)
    used = int(body.get("character_count") or 0)
    tier = str(body.get("tier") or "free")
    data = {
        "ok": True,
        "tier": tier,
        "plan": PLAN_NAMES.get(tier, tier.replace("_", " ").title()),
        "status": body.get("status") or "",
        "total": total,
        "used": used,
        "remaining": max(0, total - used),
    }
    _el_credits_cache.update(at=now, data=data)
    return data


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


# ---- Cartesia cloud mode ---------------------------------------------------
CARTESIA_URL = os.environ.get("CARTESIA_URL", "https://api.cartesia.ai")
CARTESIA_VERSION = os.environ.get("CARTESIA_VERSION", "2026-08-14")
CARTESIA_MODEL = os.environ.get("CARTESIA_MODEL", "sonic-3.6")
CARTESIA_PLAN = os.environ.get("CARTESIA_PLAN", "Free")
CARTESIA_MONTHLY_CREDITS = int(os.environ.get("CARTESIA_MONTHLY_CREDITS", "20000"))
CARTESIA_KEY_FILE = Path(os.environ.get(
    "CARTESIA_KEY_FILE", os.path.expanduser("~/.config/odia-tts/cartesia.key")))
CARTESIA_DASHBOARD = "https://play.cartesia.ai/keys"
_cartesia_cache: dict = {"at": 0.0, "voices": []}

# Odia artist voices from the Cartesia voice library (all language "or").
CARTESIA_ODIA_VOICES = [
    ("Sarthak", "998c6d1b-0bd0-4d27-bce7-ed030e3c9e6c", "Trustworthy Communicator", "masculine"),
    ("Akash", "cc71692b-f326-499b-8f8f-90a415b4d3fb", "Structured Presenter", "masculine"),
    ("Debashish", "29fae03b-356a-4c74-9441-c5341d5557d4", "Directive Caller", "masculine"),
    ("Geeta", "3cd7da94-509d-4a2a-b0f0-67fd39fe4e8e", "Informative Curator", "feminine"),
    ("Barsha", "6726f351-819a-4a2d-9749-097a261d314a", "Prompt Liaison", "feminine"),
]
CARTESIA_DEFAULT_VOICE = os.environ.get(
    "CARTESIA_DEFAULT_VOICE", CARTESIA_ODIA_VOICES[0][1])

# ---- Voicefinder cloud mode ------------------------------------------------
VOICEFINDER_URL = os.environ.get("VOICEFINDER_URL", "https://api.voicefinder.io/v1")
VOICEFINDER_MODEL = os.environ.get("VOICEFINDER_MODEL", "voyager-1")
VOICEFINDER_KEY_FILE = Path(os.environ.get(
    "VOICEFINDER_KEY_FILE", os.path.expanduser("~/.config/odia-tts/voicefinder.key")))
VOICEFINDER_DASHBOARD = "https://voicefinder.io/app/developers"
VOICEFINDER_VOICES: list[tuple[str, str, str]] = [
    ("Biswajit", "fb2024d0-91a6-4bf7-83bf-a0f8360defc7", "Male · Adult"),
    ("Subhash", "5df10d10-7f30-439e-bbea-4dcb373031c9", "Male · Adult"),
]
VOICEFINDER_DEFAULT_VOICE = os.environ.get(
    "VOICEFINDER_DEFAULT_VOICE", VOICEFINDER_VOICES[0][1])
VOICEFINDER_PLANS = {
    "free": ("Free", 10_000),
    "basic": ("Basic", 100_000),
    "plus": ("Plus", 200_000),
    "pro": ("Pro", 1_200_000),
    "growth": ("Growth", 3_750_000),
    "business": ("Business", 12_000_000),
    "enterprise": ("Enterprise", 0),
}
_vf_cache: dict = {"at": 0.0, "voices": []}

# ---- Maya Research cloud mode ---------------------------------------------
MAYA_URL = os.environ.get("MAYA_URL", "https://tts.mayaresearch.ai/v1/tts")
MAYA_MODEL = os.environ.get("MAYA_MODEL", "Maya Calyx")
MAYA_KEY_FILE = Path(os.environ.get(
    "MAYA_KEY_FILE", os.path.expanduser("~/.config/odia-tts/maya.key")))
MAYA_USAGE_FILE = Path(os.environ.get(
    "MAYA_USAGE_FILE", os.path.expanduser("~/.config/odia-tts/maya_usage.json")))
MAYA_DASHBOARD = "https://www.mayaresearch.ai/studio/developers"
MAYA_USER_AGENT = os.environ.get("MAYA_USER_AGENT", "odia-tts/1.0")

# Maya Calyx artists: 26 voices, every one speaks all 11 Indian languages
# (Assamese is not in the hosted list; Odia is).
MAYA_CALYX_VOICES = [
    "Aarav", "Amit", "Arushi", "Diya", "Gargi", "Kabir", "Kavita",
    "Nila", "Neeraj", "Neha", "Rahul", "Rehan", "Riya", "Rohan",
    "Sagar", "SagarM", "Samar", "Sana", "Seema", "Shailika",
    "Shreeraj", "Tarini", "Tripti", "Vikas", "Vikram", "Zara",
]
MAYA_NATIVE_VOICES = ["Ananya", "Arjun"]
MAYA_MODELS = {
    "Maya Calyx": MAYA_CALYX_VOICES,
    "Maya 2 Native": MAYA_NATIVE_VOICES,
    "Maya 2 Native Emotional": MAYA_NATIVE_VOICES,
    "Maya 2 Global": MAYA_NATIVE_VOICES,
}
MAYA_VOICES = MAYA_MODELS.get(MAYA_MODEL, MAYA_CALYX_VOICES)
MAYA_DEFAULT_VOICE = os.environ.get("MAYA_DEFAULT_VOICE", MAYA_VOICES[0])
MAYA_LANGS = {"or", "hi", "bn", "gu", "kn", "ml", "mr", "pa", "ta", "te", "en"}

# ---- AI4Bharat Indic Parler-TTS cloud mode (Replicate) ---------------------
PARLER_URL = os.environ.get("PARLER_URL", "https://api.replicate.com/v1")
PARLER_MODEL = os.environ.get("PARLER_MODEL", "sruthiselvaraj/indicparlertts")
PARLER_VERSION = os.environ.get(
    "PARLER_VERSION", "feba89f750cb30bd7c5fb53533b78873a313ff7cc168ae2df304f202cca5b1c8")
PARLER_KEY_FILE = Path(os.environ.get(
    "PARLER_KEY_FILE", os.path.expanduser("~/.config/odia-tts/replicate.key")))
PARLER_USAGE_FILE = Path(os.environ.get(
    "PARLER_USAGE_FILE", os.path.expanduser("~/.config/odia-tts/parler_usage.json")))
PARLER_DASHBOARD = "https://replicate.com/account/billing"
PARLER_USER_AGENT = os.environ.get("PARLER_USER_AGENT", "odia-tts/1.0")
PARLER_DEFAULT_VOICE = os.environ.get("PARLER_DEFAULT_VOICE", "Manas")

# Speaker names from the Indic Parler-TTS model card. The language is detected
# from the text; the speaker name only fixes the voice. Languages without a
# named roster use a generic description-controlled voice.
PARLER_SPEAKERS = {
    "as": ["Amit", "Sita", "Poonam", "Rakesh"],
    "bn": ["Arjun", "Aditi", "Tapan", "Rashmi", "Arnav", "Riya"],
    "brx": ["Bikram", "Maya", "Kalpana"],
    "doi": ["Karan"],
    "en": ["Thoma", "Mary", "Swapna", "Dinesh", "Meera", "Jatin", "Aakash",
           "Sneha", "Kabir", "Tisha", "Chingkhei", "Thoiba", "Priya", "Tarun",
           "Gauri", "Nisha", "Raghav", "Kavya", "Ravi", "Vikas", "Riya"],
    "gu": ["Yash", "Neha"],
    "hi": ["Rohit", "Divya", "Aman", "Rani"],
    "kn": ["Suresh", "Anu", "Chetan", "Vidya"],
    "kok": [],
    "mai": [],
    "ml": ["Anjali", "Anju", "Harish"],
    "mni": ["Laishram", "Ranjit"],
    "mr": ["Sanjay", "Sunita", "Nikhil", "Radha", "Varun", "Isha"],
    "ne": ["Amrita"],
    "or": ["Manas", "Debjani"],
    "pa": ["Divjot", "Gurpreet"],
    "sa": ["Aryan"],
    "sat": [],
    "sd": [],
    "ta": ["Kavitha", "Jaya"],
    "te": ["Prakash", "Lalitha", "Kiran"],
    "ur": [],
}
PARLER_LANGS = set(PARLER_SPEAKERS)
PARLER_ALL_SPEAKERS = {n for names in PARLER_SPEAKERS.values() for n in names}


def _read_key(env_name: str, path: Path) -> str:
    value = os.environ.get(env_name)
    if not value:
        try:
            value = path.read_text(encoding="utf-8")
        except OSError:
            return ""
    value = (value or "").strip()
    if value in ("", "YOUR_API_KEY", "YOUR_CARTESIA_KEY", "YOUR_VOICEFINDER_KEY",
                 "YOUR_REPLICATE_TOKEN"):
        return ""
    return value


def _cartesia_key() -> str:
    return _read_key("CARTESIA_API_KEY", CARTESIA_KEY_FILE)


def _voicefinder_key() -> str:
    return _read_key("VOICEFINDER_API_KEY", VOICEFINDER_KEY_FILE)


def _maya_key() -> str:
    return _read_key("MAYA_API_KEY", MAYA_KEY_FILE)


def _parler_key() -> str:
    return _read_key("REPLICATE_API_TOKEN", PARLER_KEY_FILE)


def _api_error(provider: str, detail: str, code: int) -> str:
    try:
        payload = json.loads(detail)
        info = payload.get("detail", payload)
        if isinstance(info, dict):
            message = (info.get("message") or info.get("error")
                       or info.get("code") or detail)
        else:
            message = str(info)
    except Exception:  # noqa: BLE001
        message = detail
    return f"{provider} API {code}: {str(message)[:400]}"


def cartesia_builtin_voices() -> list[dict]:
    return [{"id": vid, "name": name, "tagline": tag, "gender": gender,
             "tier": "free", "builtin": True}
            for name, vid, tag, gender in CARTESIA_ODIA_VOICES]


def cartesia_voices(force: bool = False) -> list[dict]:
    """Odia voices from the Cartesia library, cached for 5 minutes."""
    key = _cartesia_key()
    if not key:
        return []
    now = time.time()
    if not force and now - _cartesia_cache["at"] < 300:
        return _cartesia_cache["voices"]
    req = urllib.request.Request(
        f"{CARTESIA_URL}/voices?language=or&limit=100",
        headers={"Authorization": f"Bearer {key}",
                 "Cartesia-Version": CARTESIA_VERSION})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            body = json.load(res)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_api_error("Cartesia", detail, exc.code)) from exc
    voices = []
    for v in body.get("data", []):
        if not v.get("id"):
            continue
        accents = {str(a.get("locale") or "") for a in (v.get("accents") or [])}
        if (str(v.get("language") or "").lower() not in ("or", "od")
                and not accents.intersection({"or", "or-IN"})):
            continue
        voices.append({"id": v["id"], "name": v.get("name") or "voice",
                       "tagline": v.get("tagline") or "",
                       "gender": v.get("gender") or "", "tier": "free"})
    _cartesia_cache.update(at=now, voices=voices)
    return voices


def cartesia_tts(text: str, voice_id: str, speed: float = 1.0,
                 language: str = "or") -> bytes:
    key = _cartesia_key()
    if not key:
        raise RuntimeError("CARTESIA_API_KEY is not set; add a key to use Cartesia")
    if not voice_id:
        raise RuntimeError("no Cartesia voice selected")
    lang = "or" if (language or "or").lower() in ("or", "od", "or-in", "odia") else language
    chunks = []
    for part in _split_text(text, 2400):
        payload = {
            "model_id": CARTESIA_MODEL,
            "transcript": part,
            "voice": {"mode": "id", "id": voice_id},
            "language": lang or "or",
            "output_format": {"container": "wav", "sample_rate": 24000,
                              "encoding": "pcm_s16le"},
            "generation_config": {"speed": max(0.6, min(1.5, speed))},
        }
        req = urllib.request.Request(
            f"{CARTESIA_URL}/tts/bytes",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}",
                     "Cartesia-Version": CARTESIA_VERSION,
                     "Content-Type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as res:
                data = res.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(_api_error("Cartesia", detail, exc.code)) from exc
        if not data.startswith(b"RIFF"):
            raise RuntimeError("Cartesia returned no WAV audio")
        chunks.append(data)
    return _join_wavs(chunks)


def cartesia_credits(force: bool = False) -> dict:
    """Cartesia balance. GET /balance needs an admin key (sk_car_admin_*)."""
    key = _cartesia_key()
    if not key:
        return {"ok": False, "provider": "cartesia",
                "error": "No Cartesia API key configured",
                "plan": CARTESIA_PLAN, "total": CARTESIA_MONTHLY_CREDITS,
                "dashboard": CARTESIA_DASHBOARD}
    req = urllib.request.Request(
        f"{CARTESIA_URL}/balance",
        headers={"Authorization": f"Bearer {key}",
                 "Cartesia-Version": CARTESIA_VERSION})
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            body = json.load(res)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        hint = ""
        if exc.code in (401, 403):
            hint = ("Cartesia only exposes the balance to an admin key "
                    "(sk_car_admin_…). Create one at play.cartesia.ai/keys/admin.")
        return {"ok": False, "provider": "cartesia", "plan": CARTESIA_PLAN,
                "total": CARTESIA_MONTHLY_CREDITS, "remaining": None, "used": None,
                "hint": hint, "error": _api_error("Cartesia", detail, exc.code),
                "dashboard": CARTESIA_DASHBOARD}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "provider": "cartesia", "plan": CARTESIA_PLAN,
                "error": str(exc), "dashboard": CARTESIA_DASHBOARD}
    remaining = int(body.get("remaining_credits") or 0)
    total = max(CARTESIA_MONTHLY_CREDITS, remaining)
    return {"ok": True, "provider": "cartesia", "plan": CARTESIA_PLAN,
            "total": total, "remaining": remaining,
            "used": max(0, total - remaining),
            "as_of": body.get("as_of") or "",
            "dashboard": CARTESIA_DASHBOARD}


def _check_cartesia_key(key: str) -> str:
    req = urllib.request.Request(
        f"{CARTESIA_URL}/voices?limit=1",
        headers={"Authorization": f"Bearer {key}",
                 "Cartesia-Version": CARTESIA_VERSION})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            res.read(1)
        return "ok"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_api_error("Cartesia", detail, exc.code)) from exc


def voicefinder_builtin_voices() -> list[dict]:
    return [{"id": vid, "name": name, "tagline": tag, "builtin": True,
             "tier": "free"}
            for name, vid, tag in VOICEFINDER_VOICES]


def voicefinder_voices(force: bool = False) -> list[dict]:
    """Odia voices from the Voicefinder catalogue, cached for 5 minutes."""
    key = _voicefinder_key()
    if not key:
        return []
    now = time.time()
    if not force and now - _vf_cache["at"] < 300:
        return _vf_cache["voices"]
    req = urllib.request.Request(
        f"{VOICEFINDER_URL}/voices?language=or&page_size=100",
        headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            body = json.load(res)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_api_error("Voicefinder", detail, exc.code)) from exc
    voices = []
    for v in body.get("voices", []):
        if not v.get("voice_id"):
            continue
        tiers = [str(t).lower() for t in (v.get("available_for_tiers") or [])]
        voices.append({
            "id": v["voice_id"],
            "name": v.get("name") or "voice",
            "tagline": " · ".join(str(v.get(k)) for k in ("gender", "age_range")
                                  if v.get(k)).title(),
            "gender": v.get("gender") or "",
            "tier": "free" if (not tiers or "free" in tiers) else "paid",
        })
    _vf_cache.update(at=now, voices=voices)
    return voices


def voicefinder_tts(text: str, voice_id: str, speed: float = 1.0,
                    language: str = "or") -> bytes:
    key = _voicefinder_key()
    if not key:
        raise RuntimeError("VOICEFINDER_API_KEY is not set; add a key to use Voicefinder")
    if not voice_id:
        raise RuntimeError("no Voicefinder voice selected")
    lang = "or" if (language or "or").lower() in ("or", "od", "or-in", "odia") else language
    settings = {"speed": max(0.85, min(1.25, speed))}
    chunks = []
    for part in _split_text(text, 9700):
        payload = {"text": part, "language": lang or "or",
                   "output_format": "wav", "model_id": VOICEFINDER_MODEL,
                   "voice_settings": settings}
        req = urllib.request.Request(
            f"{VOICEFINDER_URL}/text-to-speech/{urllib.parse.quote(voice_id)}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"x-api-key": key, "Content-Type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=240) as res:
                data = res.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(_api_error("Voicefinder", detail, exc.code)) from exc
        if not data.startswith(b"RIFF"):
            raise RuntimeError("Voicefinder returned no WAV audio")
        chunks.append(data)
    return _join_wavs(chunks)


def voicefinder_credits(force: bool = False) -> dict:
    """Plan and remaining characters from GET /v1/user/subscription."""
    key = _voicefinder_key()
    if not key:
        return {"ok": False, "provider": "voicefinder",
                "error": "No Voicefinder API key configured",
                "plan": "Free", "total": 10_000,
                "dashboard": VOICEFINDER_DASHBOARD}
    req = urllib.request.Request(f"{VOICEFINDER_URL}/user/subscription",
                                 headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            body = json.load(res)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        hint = ""
        if exc.code == 401:
            hint = ("Create a vf_… key at voicefinder.io/app/developers and paste "
                    "it below.")
        return {"ok": False, "provider": "voicefinder", "plan": "Free",
                "hint": hint, "error": _api_error("Voicefinder", detail, exc.code),
                "dashboard": VOICEFINDER_DASHBOARD}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "provider": "voicefinder", "plan": "Free",
                "error": str(exc), "dashboard": VOICEFINDER_DASHBOARD}
    tier = str(body.get("tier") or "free").lower()
    plan = VOICEFINDER_PLANS.get(tier, (tier.replace("_", " ").title(), 0))[0]
    total = int(body.get("character_limit") or 0)
    remaining = body.get("characters_remaining")
    remaining = int(remaining) if remaining is not None else None
    used = body.get("character_count")
    used = int(used) if used is not None else (
        max(0, total - remaining) if (total and remaining is not None) else None)
    reset_at = ""
    reset_unix = body.get("next_character_count_reset_unix")
    if reset_unix:
        try:
            reset_at = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                     time.gmtime(int(reset_unix)))
        except (TypeError, ValueError):
            reset_at = ""
    return {"ok": True, "provider": "voicefinder", "plan": plan,
            "tier": tier, "status": body.get("status") or "",
            "total": total, "remaining": remaining, "used": used,
            "reset_at": reset_at, "dashboard": VOICEFINDER_DASHBOARD}


def _check_voicefinder_key(key: str) -> str:
    req = urllib.request.Request(f"{VOICEFINDER_URL}/user",
                                 headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            res.read(1)
        return "ok"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_api_error("Voicefinder", detail, exc.code)) from exc


def _maya_usage() -> dict:
    try:
        data = json.loads(MAYA_USAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"chars": int(data.get("chars") or 0),
            "requests": int(data.get("requests") or 0),
            "audio_seconds": float(data.get("audio_seconds") or 0.0)}


def _record_maya_usage(chars: int, audio_seconds: float = 0.0) -> None:
    usage = _maya_usage()
    usage["chars"] += max(0, int(chars))
    usage["requests"] += 1
    usage["audio_seconds"] = round(usage["audio_seconds"] + max(0.0, audio_seconds), 2)
    try:
        MAYA_USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        MAYA_USAGE_FILE.write_text(json.dumps(usage), encoding="utf-8")
    except OSError:
        pass


def maya_builtin_voices() -> list[dict]:
    return [{"id": name, "name": name.replace("SagarM", "Sagar M"),
             "tagline": "Maya Calyx artist", "builtin": True, "tier": "free"}
            for name in MAYA_VOICES]


def maya_voices(force: bool = False) -> list[dict]:
    """Maya has no public voice-listing endpoint; use the roster."""
    return maya_builtin_voices()


def _pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm)
    return out.getvalue()


def maya_tts(text: str, voice_id: str, speed: float = 1.0,
             language: str = "or", model: str | None = None) -> bytes:
    key = _maya_key()
    if not key:
        raise RuntimeError("MAYA_API_KEY is not set; add a key to use Maya")
    model = model if model in MAYA_MODELS else MAYA_MODEL
    roster = MAYA_MODELS[model]
    voice = (voice_id or "").strip()
    for name in roster:  # voice names are case-sensitive at the API
        if voice.lower() == name.lower():
            voice = name
            break
    else:
        voice = ""
    if not voice:
        voice = MAYA_DEFAULT_VOICE if MAYA_DEFAULT_VOICE in roster else roster[0]
    lang = (language or "or").strip().lower()
    if lang in ("od", "or-in", "odia"):
        lang = "or"
    payload = {
        "model": model,
        "voice": voice,
        "text": text,
        "sample_rate": 24000,
        "encoding": "pcm_s16le",
    }
    if lang in MAYA_LANGS:
        payload["language"] = lang
    # Maya's hosted API has no documented speed field; ignore the slider.
    req = urllib.request.Request(
        MAYA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json",
                 "User-Agent": MAYA_USER_AGENT},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=300) as res:
            ctype = (res.headers.get("Content-Type") or "").lower()
            data = res.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        hint = ""
        if exc.code == 403 and not detail.lstrip().startswith("{"):
            hint = " (set MAYA_USER_AGENT if a proxy blocks the default agent)"
        raise RuntimeError(_api_error("Maya", detail, exc.code) + hint) from exc
    if "audio/basic" in ctype or "mulaw" in ctype:
        raise RuntimeError("Maya returned mu-law audio; PCM was requested")
    if not ctype.startswith("audio/"):
        message = ""
        try:
            message = str(json.loads(data).get("error") or "")
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError("Maya returned no audio"
                           + (f": {message}" if message else ""))
    if not data:
        raise RuntimeError("Maya returned empty audio")
    rate = 24000
    for part in ctype.split(";"):
        part = part.strip()
        if part.startswith("rate="):
            try:
                rate = int(part.split("=", 1)[1].strip())
            except ValueError:
                rate = 24000
    return _pcm_to_wav(data, rate)


def maya_credits(force: bool = False) -> dict:
    """Maya exposes no public balance API; report local app usage."""
    return {"ok": True, "provider": "maya", "plan": MAYA_MODEL,
            "hint": ("Maya has no public balance API. Usage and billing are in "
                     "the Maya studio."),
            "dashboard": MAYA_DASHBOARD, "usage": _maya_usage()}


def _check_maya_key(key: str) -> str:
    # Maya has no profile endpoint, so validate with a one-character synthesis.
    # Try the configured model, then fall back to Maya 2 Native if the account
    # only exposes the native roster.
    attempts = [(MAYA_MODEL, MAYA_DEFAULT_VOICE), ("Maya 2 Native", "Ananya")]
    seen: set[tuple[str, str]] = set()
    last_error = ""
    for model, voice in attempts:
        if (model, voice) in seen:
            continue
        seen.add((model, voice))
        payload = {"model": model, "voice": voice,
                   "text": "a", "language": "en", "sample_rate": 8000,
                   "encoding": "pcm_s16le"}
        req = urllib.request.Request(
            MAYA_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json",
                     "User-Agent": MAYA_USER_AGENT},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=90) as res:
                data = res.read(64)
            if not data:
                raise RuntimeError("Maya key check returned no audio")
            return "ok"
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            message = _api_error("Maya", detail, exc.code)
            low = detail.lower()
            if exc.code == 400 and ("voice" in low or "model" in low):
                last_error = message
                continue
            raise RuntimeError(message) from exc
    raise RuntimeError(last_error or "Maya key check failed")


def _parler_usage() -> dict:
    try:
        data = json.loads(PARLER_USAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"chars": int(data.get("chars") or 0),
            "requests": int(data.get("requests") or 0),
            "audio_seconds": float(data.get("audio_seconds") or 0.0)}


def _record_parler_usage(chars: int, audio_seconds: float = 0.0) -> None:
    usage = _parler_usage()
    usage["chars"] += max(0, int(chars))
    usage["requests"] += 1
    usage["audio_seconds"] = round(usage["audio_seconds"] + max(0.0, audio_seconds), 2)
    try:
        PARLER_USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        PARLER_USAGE_FILE.write_text(json.dumps(usage), encoding="utf-8")
    except OSError:
        pass


def parler_pick_speaker(voice_id: str, language: str = "or") -> str:
    voice = (voice_id or "").strip()
    if voice:
        for name in PARLER_ALL_SPEAKERS:
            if voice.lower() == name.lower():
                return name
    names = PARLER_SPEAKERS.get((language or "or").strip().lower()) or []
    return names[0] if names else ""


def parler_description(name: str, language: str = "or") -> str:
    accent = " with an Indian English accent" if language == "en" else ""
    if name:
        return (f"{name}'s voice is clear and natural{accent}, delivered at a "
                "moderate pace with a neutral tone. The recording is of very high "
                "quality, with the speaker's voice sounding very clear and very "
                "close up.")
    return ("A clear and natural voice speaks at a moderate pace with a neutral "
            "tone. The recording is of very high quality, with the voice sounding "
            "very clear and very close up.")


def parler_builtin_voices() -> list[dict]:
    out, seen = [], set()
    for lang, names in PARLER_SPEAKERS.items():
        for name in names:
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"id": name, "name": name, "language": lang,
                        "tagline": "Indic Parler-TTS voice",
                        "builtin": True, "tier": "free"})
    return out


def _replicate_call(method: str, url: str, token: str, payload: dict | None = None,
                    extra_headers: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}",
               "User-Agent": PARLER_USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as res:
            body = res.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_api_error("Replicate", detail, exc.code)) from exc
    try:
        parsed = json.loads(body or b"{}")
    except ValueError as exc:
        raise RuntimeError("Replicate returned a non-JSON response") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("Replicate returned an unexpected response")
    return parsed


def parler_tts(text: str, voice_id: str = "", language: str = "or",
               description: str = "", speed: float = 1.0) -> bytes:
    key = _parler_key()
    if not key:
        raise RuntimeError("REPLICATE_API_TOKEN is not set; add a Replicate "
                           "token to use Indic Parler-TTS")
    lang = (language or "or").strip().lower()
    if lang in ("od", "or-in", "odia"):
        lang = "or"
    speaker = parler_pick_speaker(voice_id, lang)
    caption = (description or "").strip() or parler_description(speaker, lang)
    body = {"version": PARLER_VERSION,
            "input": {"prompt": text, "description": caption}}
    pred = _replicate_call("POST", f"{PARLER_URL}/predictions", key, body,
                           {"Prefer": "wait=60"})
    deadline = time.time() + 600
    while pred.get("status") not in ("succeeded", "failed", "canceled"):
        if time.time() > deadline:
            raise RuntimeError("Indic Parler-TTS timed out on Replicate")
        get_url = (pred.get("urls") or {}).get("get")
        if not get_url:
            raise RuntimeError("Replicate did not return a polling URL")
        time.sleep(2)
        pred = _replicate_call("GET", get_url, key)
    if pred.get("status") != "succeeded":
        reason = pred.get("error") or pred.get("status") or "unknown error"
        raise RuntimeError(f"Indic Parler-TTS failed: {str(reason)[:400]}")
    output = pred.get("output")
    urls = output if isinstance(output, list) else [output]
    audio_url = next((u for u in urls
                      if isinstance(u, str) and u.startswith("http")), "")
    if not audio_url:
        raise RuntimeError("Indic Parler-TTS returned no audio URL")
    req = urllib.request.Request(audio_url,
                                 headers={"User-Agent": PARLER_USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=180) as res:
            data = res.read()
            ctype = (res.headers.get("Content-Type") or "").lower()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_api_error("Replicate audio", detail, exc.code)) from exc
    if data[:4] == b"RIFF":
        return data
    raise RuntimeError("Indic Parler-TTS returned non-WAV audio"
                       + (f" ({ctype})" if ctype else ""))


def parler_credits(force: bool = False) -> dict:
    """Replicate has no public balance API; report local app usage."""
    return {"ok": True, "provider": "parler", "plan": "Replicate",
            "hint": ("Replicate has no public balance API. Billing and spend are "
                     "on your Replicate account page."),
            "dashboard": PARLER_DASHBOARD, "usage": _parler_usage()}


def _check_parler_key(key: str) -> str:
    req = urllib.request.Request(
        f"{PARLER_URL}/account",
        headers={"Authorization": f"Bearer {key}",
                 "User-Agent": PARLER_USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            res.read(1)
        return "ok"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(_api_error("Replicate", detail, exc.code)) from exc


def save_key(provider: str, key: str) -> str:
    """Validate and persist an API key. Returns a warning string, if any."""
    provider = (provider or "").strip().lower()
    key = (key or "").strip()
    if provider not in ("elevenlabs", "sarvam", "cartesia", "voicefinder",
                        "maya", "parler"):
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
    elif provider == "sarvam":
        path = SARVAM_KEY_FILE
        os.environ["SARVAM_API_KEY"] = key
    elif provider == "cartesia":
        _check_cartesia_key(key)
        path = CARTESIA_KEY_FILE
        os.environ["CARTESIA_API_KEY"] = key
        _cartesia_cache.update(at=0.0, voices=[])
    elif provider == "voicefinder":
        _check_voicefinder_key(key)
        path = VOICEFINDER_KEY_FILE
        os.environ["VOICEFINDER_API_KEY"] = key
        _vf_cache.update(at=0.0, voices=[])
    elif provider == "maya":
        _check_maya_key(key)
        path = MAYA_KEY_FILE
        os.environ["MAYA_API_KEY"] = key
    else:
        _check_parler_key(key)
        path = PARLER_KEY_FILE
        os.environ["REPLICATE_API_TOKEN"] = key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key, encoding="utf-8")
    path.chmod(0o600)
    return warning


STATIC_DIR = Path(__file__).resolve().parent / "static"


def _logo_file(name: str = "") -> Path | None:
    if name:
        candidate = STATIC_DIR / name
        if candidate.is_file():
            return candidate
    for name in ("logo.svg", "logo.png", "logo.jpg", "logo.jpeg", "logo.webp", "logo.gif"):
        candidate = STATIC_DIR / name
        if candidate.is_file():
            return candidate
    return None


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MyOdia TTS — Odia text to speech</title>
<meta name="description" content="MyOdia TTS — Odia text to speech with an offline engine, Sarvam Bulbul, ElevenLabs, Cartesia, Voicefinder, Maya and Indic Parler-TTS voices.">
<meta name="theme-color" content="#0e1117">
<link rel="icon" type="image/svg+xml" href="/logo.svg">
<link rel="apple-touch-icon" href="/logo.png">
<meta property="og:title" content="MyOdia TTS — Odia text to speech">
<meta property="og:description" content="Odia text to speech with an offline engine, Sarvam Bulbul, ElevenLabs, Cartesia, Voicefinder, Maya and Indic Parler-TTS voices.">
<meta property="og:image" content="/logo.png">
<style>
  :root { color-scheme: dark; font-family: system-ui, sans-serif; }
  [hidden] { display: none !important; }
  body { margin: 0; background: #0e1117; color: #e6e9ef; }
  .wrap { max-width: 720px; margin: 0 auto; padding: 24px 18px 40px; }
  header.head { display: flex; align-items: center; gap: 12px; margin-bottom: 18px; }
  .logo { width: 46px; height: 46px; border-radius: 12px; flex: 0 0 auto;
      background: #161b25; border: 1px solid #2c394d; }
  .brand { min-width: 0; flex: 1; }
  .brand .title { font-size: 20px; font-weight: 700; letter-spacing: .2px; }
  .brand .title span { color: #7aa2ff; }
  .brand .tagline { font-size: 12.5px; color: #9aa6b8; }
  .ghbtn { flex: 0 0 auto; font-size: 12.5px; font-weight: 600; color: #c9d2e0;
      text-decoration: none; border: 1px solid #2c394d; background: #1b2330;
      padding: 7px 11px; border-radius: 9px; }
  .ghbtn:hover { color: #fff; background: #222c3a; }
  .sub { font-size: 13px; color: #9aa6b8; margin-bottom: 18px; }
  footer.foot { margin-top: 28px; border-top: 1px solid #222c3a; padding-top: 14px; }
  .socials { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 8px; margin-bottom: 12px; }
  @media (max-width: 560px) {
    .socials { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 350px) {
    .socials { grid-template-columns: 1fr; }
  }
  .soc { display: flex; align-items: center; gap: 9px; min-width: 0;
      color: #c9d2e0; text-decoration: none; border: 1px solid #2c394d;
      background: #161b25; padding: 8px 10px; border-radius: 10px; }
  .soc:hover { color: #fff; border-color: #3a5580; background: #1c2433; }
  .soc .ico { width: 17px; height: 17px; flex: 0 0 auto; fill: currentColor; }
  .soc .stext { display: flex; flex-direction: column; min-width: 0; line-height: 1.25; }
  .soc .sname { font-size: 12.5px; font-weight: 600; white-space: nowrap; }
  .soc .shandle { font-size: 11.5px; color: #8b99ad; white-space: nowrap;
      overflow: hidden; text-overflow: ellipsis; }
  .soc.fb .ico { color: #3b82f6; }
  .soc.x .ico { color: #e6e9ef; }
  .soc.ig .ico { color: #e1306c; }
  .soc.tg .ico { color: #29a9eb; }
  .soc.yt .ico { color: #ff4d4d; }
  .soc.gh .ico { color: #e6e9ef; }
  .footline { font-size: 12px; color: #6f7c90; line-height: 1.6; }
  .footline b { color: #9aa6b8; font-weight: 600; }
  .footline a { color: #7aa2ff; text-decoration: none; }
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
  .balance { margin-top: 14px; background: #161b25; border: 1px solid #2c394d;
      border-radius: 12px; padding: 12px 14px; }
  .brow { display: flex; justify-content: space-between; align-items: center; gap: 12px;
      font-size: 13px; color: #9aa6b8; padding: 2px 0; }
  .brow b { color: #e6e9ef; font-weight: 600; font-variant-numeric: tabular-nums; }
  .badge { background: #1b2330; border: 1px solid #2c394d; border-radius: 999px;
      padding: 1px 10px; font-size: 12px; color: #c9d2e0; }
  .badge.ok { color: #7ee2a8; border-color: #2f6b4a; }
  .badge.warn { color: #f2c46d; border-color: #6b5520; }
  .keyhint a { color: #7aa2ff; }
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
    .brand .tagline { display: none; }
    .logo { width: 40px; height: 40px; border-radius: 10px; }
    .ghbtn { padding: 6px 9px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header class="head">
    <img class="logo" src="/logo.svg" alt="MyOdia TTS" width="46" height="46">
    <div class="brand">
      <div class="title">My<span>Odia</span> TTS</div>
      <div class="tagline">Odia text to speech — offline + cloud voices</div>
    </div>
    <a class="ghbtn" href="https://github.com/Bikasmahanta/odia-tts" target="_blank" rel="noopener">GitHub ↗</a>
  </header>

  <label for="text">Text</label>
  <textarea id="text">ମୁଁ ବିକାଶ ଆପଣମାନଙ୍କୁ ମୋର Text ରୁ Speech. Online ଆଉ Ofline ଏ ଆଇ ରେ ସ୍ୱାଗତ କରୁଛି ।
ଏହା ଆମ ସମସ୍ତଙ୍କର କାମ କୁ ସହଜ ଉପାୟରେ କରିବା ପାଇଁ ତିଆରି ହୋଇଛି.</textarea>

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
        <option value="cartesia">Cartesia Sonic (cloud)</option>
        <option value="voicefinder">Voicefinder (cloud)</option>
        <option value="maya">Maya Research (cloud)</option>
        <option value="parler">Indic Parler-TTS (cloud)</option>
      </select>
    </div>
    <div class="field">
      <label for="speed">Speed</label>
      <input id="speed" type="number" min="0.5" max="2" step="0.1" value="1.0">
    </div>
  </div>

  <div class="fields" id="mayaModelWrap" hidden>
    <div class="field">
      <label for="mayaModel">Maya model</label>
      <select id="mayaModel">
        <option value="Maya Calyx">Maya Calyx — 26 artists</option>
        <option value="Maya 2 Native">Maya 2 Native — Ananya &amp; Arjun</option>
        <option value="Maya 2 Native Emotional">Maya 2 Native Emotional</option>
        <option value="Maya 2 Global">Maya 2 Global</option>
      </select>
      <div class="keyhint" id="mayaModelHint">All eleven Indian languages, including Odia. Artist voices are case-sensitive.</div>
    </div>
  </div>

  <div id="manualVoiceWrap" hidden>
    <label for="manualVoice" id="manualVoiceLabel">Voice ID (optional)</label>
    <input id="manualVoice" type="text" placeholder="Paste a voice ID" autocomplete="off" spellcheck="false">
    <div class="keyhint" id="manualVoiceHint">Use this if your API key cannot list voices. The ID is the last part of the voice URL.</div>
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
  <div id="balance" class="balance" hidden>
    <div class="brow"><span>ElevenLabs balance</span><span id="b-plan" class="badge">—</span></div>
    <div class="brow"><span>Total credits</span><b id="b-total">—</b></div>
    <div class="brow"><span>Remaining</span><b id="b-remaining">—</b></div>
    <div class="brow"><span>Used</span><b id="b-used">—</b></div>
    <div id="b-hint" class="keyhint" hidden></div>
  </div>
  <div id="balance-sarvam" class="balance" hidden>
    <div class="brow"><span>Sarvam AI balance</span><span id="s-plan" class="badge">Starter</span></div>
    <div class="brow"><span>Credits left</span><b id="s-credits">dashboard only</b></div>
    <div class="brow"><span>Used from this app</span><b id="s-chars">0</b></div>
    <div class="brow"><span>Requests</span><b id="s-req">0</b></div>
    <div class="keyhint" id="s-hint">
      <a id="s-dash" href="https://dashboard.sarvam.ai" target="_blank" rel="noopener">Open Sarvam dashboard → Settings → Billing</a>
    </div>
  </div>
  <div id="balance-cartesia" class="balance" hidden>
    <div class="brow"><span>Cartesia balance</span><span id="c-plan" class="badge">Free</span></div>
    <div class="brow"><span>Total credits</span><b id="c-total">20,000</b></div>
    <div class="brow"><span>Remaining</span><b id="c-remaining">—</b></div>
    <div class="brow"><span>Used</span><b id="c-used">—</b></div>
    <div id="c-hint" class="keyhint" hidden></div>
  </div>
  <div id="balance-vf" class="balance" hidden>
    <div class="brow"><span>Voicefinder balance</span><span id="vf-plan" class="badge">Free</span></div>
    <div class="brow"><span>Total credits</span><b id="vf-total">10,000</b></div>
    <div class="brow"><span>Remaining</span><b id="vf-remaining">—</b></div>
    <div class="brow"><span>Used</span><b id="vf-used">—</b></div>
    <div id="vf-hint" class="keyhint" hidden></div>
  </div>
  <div id="balance-maya" class="balance" hidden>
    <div class="brow"><span>Maya usage</span><span id="my-plan" class="badge">Maya Calyx</span></div>
    <div class="brow"><span>Characters used here</span><b id="my-chars">0</b></div>
    <div class="brow"><span>Audio generated</span><b id="my-audio">0.0 min</b></div>
    <div class="brow"><span>Requests</span><b id="my-req">0</b></div>
    <div class="keyhint" id="my-hint">
      <a id="my-dash" href="https://www.mayaresearch.ai/studio/developers" target="_blank" rel="noopener">Open Maya studio → usage</a>
    </div>
  </div>
  <div id="balance-parler" class="balance" hidden>
    <div class="brow"><span>Indic Parler-TTS usage</span><span id="pl-plan" class="badge">Replicate</span></div>
    <div class="brow"><span>Characters used here</span><b id="pl-chars">0</b></div>
    <div class="brow"><span>Audio generated</span><b id="pl-audio">0.0 min</b></div>
    <div class="brow"><span>Requests</span><b id="pl-req">0</b></div>
    <div class="keyhint" id="pl-hint">
      <a id="pl-dash" href="https://replicate.com/account/billing" target="_blank" rel="noopener">Open Replicate billing →</a>
    </div>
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
    <div class="keyrow">
      <label for="ctkey">Cartesia API key</label>
      <div class="keyline">
        <input id="ctkey" type="password" placeholder="sk_car_…" autocomplete="off" spellcheck="false">
        <button class="savekey" data-provider="cartesia">Save</button>
      </div>
      <div class="keystatus" id="ctstatus">Checking…</div>
    </div>
    <div class="keyrow">
      <label for="vfkey">Voicefinder API key</label>
      <div class="keyline">
        <input id="vfkey" type="password" placeholder="vf_…" autocomplete="off" spellcheck="false">
        <button class="savekey" data-provider="voicefinder">Save</button>
      </div>
      <div class="keystatus" id="vfstatus">Checking…</div>
    </div>
    <div class="keyrow">
      <label for="mykey">Maya API key</label>
      <div class="keyline">
        <input id="mykey" type="password" placeholder="maya_sk_live_…" autocomplete="off" spellcheck="false">
        <button class="savekey" data-provider="maya">Save</button>
      </div>
      <div class="keystatus" id="mystatus">Checking…</div>
    </div>
    <div class="keyrow">
      <label for="rpkey">Replicate API token (Indic Parler-TTS)</label>
      <div class="keyline">
        <input id="rpkey" type="password" placeholder="r8_…" autocomplete="off" spellcheck="false">
        <button class="savekey" data-provider="parler">Save</button>
      </div>
      <div class="keystatus" id="rpstatus">Checking…</div>
    </div>
    <div class="keyhint">Keys are stored privately in ~/.config/odia-tts/ (mode 600) and are never sent back to the page.</div>
  </details>

  <footer class="foot">
    <div class="socials">
      <a class="soc fb" href="https://www.facebook.com/Admin.bikash" target="_blank" rel="noopener">
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M24 12.073C24 5.405 18.627 0 12 0S0 5.405 0 12.073C0 18.1 4.388 23.094 10.125 24v-8.437H7.078v-3.49h3.047V9.412c0-3.026 1.792-4.697 4.533-4.697 1.313 0 2.686.235 2.686.235v2.971h-1.513c-1.49 0-1.956.93-1.956 1.886v2.266h3.328l-.532 3.49h-2.796V24C19.612 23.094 24 18.1 24 12.073z"/></svg>
        <span class="stext"><span class="sname">Facebook</span><span class="shandle">@Admin.bikash</span></span>
      </a>
      <a class="soc x" href="https://x.com/Bikasgaming" target="_blank" rel="noopener">
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231 5.45-6.231zm-1.161 17.52h1.833L7.084 4.126H5.117l11.966 15.644z"/></svg>
        <span class="stext"><span class="sname">X / Twitter</span><span class="shandle">@Bikasgaming</span></span>
      </a>
      <a class="soc ig" href="https://www.instagram.com/Bikashgaming" target="_blank" rel="noopener">
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 2.163c3.204 0 3.584.012 4.85.07 3.252.148 4.771 1.691 4.919 4.919.058 1.265.069 1.645.069 4.849 0 3.205-.012 3.584-.069 4.849-.149 3.225-1.664 4.771-4.919 4.919-1.266.058-1.644.07-4.85.07-3.204 0-3.584-.012-4.849-.07-3.26-.149-4.771-1.699-4.919-4.92-.058-1.265-.07-1.644-.07-4.849 0-3.204.013-3.583.07-4.849.149-3.227 1.664-4.771 4.919-4.919 1.266-.057 1.645-.069 4.849-.069zm0-2.163c-3.259 0-3.667.014-4.947.072-4.358.2-6.78 2.618-6.98 6.98-.059 1.281-.073 1.689-.073 4.948 0 3.259.014 3.668.072 4.948.2 4.358 2.618 6.78 6.98 6.98 1.281.058 1.689.072 4.948.072 3.259 0 3.668-.014 4.948-.072 4.354-.2 6.782-2.618 6.979-6.98.059-1.28.073-1.689.073-4.948 0-3.259-.014-3.667-.072-4.947-.196-4.354-2.617-6.78-6.979-6.98-1.281-.059-1.69-.073-4.949-.073zm0 5.838c-3.403 0-6.162 2.759-6.162 6.162s2.759 6.163 6.162 6.163 6.162-2.759 6.162-6.163c0-3.403-2.759-6.162-6.162-6.162zm0 10.162c-2.209 0-4-1.79-4-4 0-2.209 1.791-4 4-4s4 1.791 4 4c0 2.21-1.791 4-4 4zm6.406-11.845c-.796 0-1.441.645-1.441 1.44s.645 1.44 1.441 1.44c.795 0 1.439-.645 1.439-1.44s-.644-1.44-1.439-1.44z"/></svg>
        <span class="stext"><span class="sname">Instagram</span><span class="shandle">@Bikashgaming</span></span>
      </a>
      <a class="soc tg" href="https://t.me/Bikashgaming" target="_blank" rel="noopener">
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z"/></svg>
        <span class="stext"><span class="sname">Telegram</span><span class="shandle">t.me/Bikashgaming</span></span>
      </a>
      <a class="soc yt" href="https://www.youtube.com/@techbikashofficial" target="_blank" rel="noopener">
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>
        <span class="stext"><span class="sname">YouTube</span><span class="shandle">@techbikashofficial</span></span>
      </a>
      <a class="soc gh" href="https://github.com/Bikasmahanta" target="_blank" rel="noopener">
        <svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12"/></svg>
        <span class="stext"><span class="sname">GitHub</span><span class="shandle">@Bikasmahanta</span></span>
      </a>
    </div>
    <div class="footline">
      <b>MyOdia TTS</b> · Odia text to speech with an offline engine and cloud voices.<br>
      Built by <a href="https://github.com/Bikasmahanta" target="_blank" rel="noopener">Bikas Mahanta</a>
      · © 2026 MyOdia TTS
      · <a href="https://github.com/Bikasmahanta/odia-tts" target="_blank" rel="noopener">Source on GitHub</a>
      · <a href="/health">API status</a>
    </div>
  </footer>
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
  const PARLER_LANGS = [
    ['or', 'Odia'], ['hi', 'Hindi'], ['bn', 'Bengali'], ['as', 'Assamese'],
    ['ta', 'Tamil'], ['te', 'Telugu'], ['mr', 'Marathi'], ['gu', 'Gujarati'],
    ['kn', 'Kannada'], ['ml', 'Malayalam'], ['pa', 'Punjabi'], ['ur', 'Urdu'],
    ['ne', 'Nepali'], ['sa', 'Sanskrit'], ['kok', 'Konkani'], ['mai', 'Maithili'],
    ['doi', 'Dogri'], ['brx', 'Bodo'], ['mni', 'Manipuri'], ['sat', 'Santali'],
    ['sd', 'Sindhi'], ['en', 'English'],
  ];
  const LANGUAGES = {
    offline: [['or', 'Odia']],
    'bulbul:v3': INDIC_LANGS,
    'bulbul:v4-flash': INDIC_LANGS,
    elevenlabs: INDIC_LANGS,
    cartesia: INDIC_LANGS,
    voicefinder: INDIC_LANGS,
    maya: INDIC_LANGS,
    parler: PARLER_LANGS,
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
  const ENGINE_LABELS = {
    elevenlabs: 'ElevenLabs',
    cartesia: 'Cartesia',
    voicefinder: 'Voicefinder',
    maya: 'Maya',
    parler: 'Indic Parler-TTS',
  };
  const cloudVoices = { elevenlabs: null, cartesia: null, voicefinder: null,
                        maya: null, parler: null };
  let mayaRosters = null;
  let parlerSpeakers = null;
  function engineGroup(sel) {
    if (sel.startsWith('elevenlabs')) return 'elevenlabs';
    if (sel === 'cartesia') return 'cartesia';
    if (sel === 'voicefinder') return 'voicefinder';
    if (sel === 'maya') return 'maya';
    if (sel === 'parler') return 'parler';
    return '';
  }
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
    const hints = {
      elevenlabs: 'ElevenLabs auto-detects the language from the text.',
      cartesia: 'Cartesia Sonic · Free tier: 20,000 credits/month · 5 Odia artists.',
      voicefinder: 'Voicefinder · Free tier: 10,000 characters/month · 2 Odia artists.',
      maya: 'Maya Research · 11 Indian languages · 26 artist voices · Odia supported.',
      parler: 'Indic Parler-TTS · 21 Indian languages · description-controlled voices · Odia supported.',
    };
    $('langHint').textContent = hints[engineGroup(sel)]
      || (sel === 'offline' ? 'Offline model supports Odia only.' : '');
  }
  async function syncVoices() {
    const sel = $('engine').value;
    const group = engineGroup(sel);
    $('manualVoiceWrap').hidden = !group;
    $('mayaModelWrap').hidden = group !== 'maya';
    if (!group) {
      setVoiceOptions(VOICES[sel] || VOICES.offline);
      return;
    }
    const isParler = group === 'parler';
    $('manualVoiceLabel').textContent = isParler
      ? 'Custom voice description (optional)'
      : (group === 'maya' ? 'Maya voice (optional)'
          : ENGINE_LABELS[group] + ' voice ID (optional)');
    $('manualVoice').placeholder = isParler
      ? 'e.g. A warm female Odia speaker, slow pace, very clear audio'
      : (group === 'maya'
        ? 'Paste a Maya voice name (e.g. Tarini)'
        : 'Paste a ' + ENGINE_LABELS[group] + ' voice ID');
    $('manualVoiceHint').textContent = group === 'elevenlabs'
      ? 'Use this if your API key cannot list voices. The ID is the last part of the voice URL.'
      : (group === 'maya'
        ? 'Names are case-sensitive; the API rejects anything outside the chosen model roster.'
        : (isParler
          ? 'Overrides the speaker preset with a free-text Parler caption.'
          : 'Paste a voice ID from the ' + ENGINE_LABELS[group] + ' voice library to override the list.'));
    if (group === 'maya') {
      if (!mayaRosters) {
        $('voice').innerHTML = '<option value="">Loading voices…</option>';
        try {
          const j = await (await fetch('/voices')).json();
          mayaRosters = j.maya_models || null;
          if (j.maya_model) $('mayaModel').value = j.maya_model;
        } catch (e) { mayaRosters = null; }
      }
      const names = (mayaRosters && mayaRosters[$('mayaModel').value]) || [];
      setVoiceOptions(names.map(n => [n, n.replace('SagarM', 'Sagar M')]));
      if (!names.length) {
        $('voice').innerHTML = '<option value="">No voices — use a voice name below</option>';
        say('Maya: voice list unavailable. Add the API key or paste a voice name.');
      }
      return;
    }
    if (isParler) {
      if (!parlerSpeakers) {
        $('voice').innerHTML = '<option value="">Loading voices…</option>';
        try {
          const j = await (await fetch('/voices')).json();
          parlerSpeakers = j.parler_speakers || {};
        } catch (e) { parlerSpeakers = {}; }
      }
      const names = (parlerSpeakers && parlerSpeakers[$('language').value]) || [];
      if (names.length) {
        setVoiceOptions(names.map(n => [n, n + ' — Parler']));
      } else {
        setVoiceOptions([['', 'Auto — description-based voice']]);
      }
      return;
    }
    if (cloudVoices[group] && cloudVoices[group].length) {
      setVoiceOptions(cloudVoices[group]);
      return;
    }
    $('voice').innerHTML = '<option value="">Loading voices…</option>';
    try {
      const j = await (await fetch('/voices')).json();
      const raw = j[group] || [];
      let list = raw.map(v => [v.id, v.name
        + (v.tagline ? ' — ' + v.tagline : '')
        + (v.tier ? ' (' + v.tier + ')' : '')]);
      const def = j[group + '_default'];
      if (def) {
        const hit = list.find(v => v[0] === def);
        if (hit) list = [hit].concat(list.filter(v => v !== hit));
      }
      if (j[group + '_error']) {
        setKeyStatus(group, 'warn', String(j[group + '_error']).slice(0, 160));
      }
      cloudVoices[group] = list;
    } catch (e) { cloudVoices[group] = []; }
    if (cloudVoices[group].length) {
      setVoiceOptions(cloudVoices[group]);
    } else {
      $('voice').innerHTML = '<option value="">No voices — use a voice ID below</option>';
      say(ENGINE_LABELS[group] + ': no voices loaded. Add the API key or paste a voice ID.');
    }
  }
  const isElEngine = () => $('engine').value.startsWith('elevenlabs');
  const isSvEngine = () => $('engine').value.startsWith('bulbul');
  const isCtEngine = () => $('engine').value === 'cartesia';
  const isVfEngine = () => $('engine').value === 'voicefinder';
  const isMayaEngine = () => $('engine').value === 'maya';
  const isParlerEngine = () => $('engine').value === 'parler';
  async function refreshCredits(force) {
    if (!isElEngine()) return;
    try {
      const res = await fetch('/credits' + (force ? '?refresh=1' : ''));
      const j = await res.json();
      if (!isElEngine()) return;
      if (!j.ok) {
        if (!j.error || /No ElevenLabs API key/i.test(j.error)) { $('balance').hidden = true; return; }
        $('balance').hidden = false;
        $('b-plan').textContent = '—'; $('b-plan').className = 'badge warn';
        ['b-total', 'b-remaining', 'b-used'].forEach(id => $(id).textContent = '—');
        $('b-hint').hidden = !j.hint;
        $('b-hint').textContent = j.hint || '';
        return;
      }
      const n = v => Number(v || 0).toLocaleString();
      $('balance').hidden = false;
      $('b-plan').textContent = j.plan; $('b-plan').className = 'badge ok';
      $('b-total').textContent = n(j.total) + ' credits';
      $('b-remaining').textContent = n(j.remaining) + ' credits';
      $('b-used').textContent = n(j.used) + ' credits';
      $('b-hint').hidden = true;
    } catch (e) {}
  }
  async function refreshSarvam() {
    if (!isSvEngine()) return;
    try {
      const j = await (await fetch('/credits?provider=sarvam')).json();
      if (!isSvEngine()) return;
      const n = v => Number(v || 0).toLocaleString();
      $('balance-sarvam').hidden = false;
      $('s-plan').textContent = j.plan || 'Starter';
      $('s-plan').className = 'badge warn';
      $('s-chars').textContent = n(j.usage && j.usage.chars) + ' chars';
      $('s-req').textContent = n(j.usage && j.usage.requests);
      if (j.dashboard) $('s-dash').href = j.dashboard;
      $('s-hint').title = j.hint || '';
    } catch (e) {}
  }
  async function refreshCartesia(force) {
    if (!isCtEngine()) return;
    try {
      const j = await (await fetch('/credits?provider=cartesia'
        + (force ? '&refresh=1' : ''))).json();
      if (!isCtEngine()) return;
      if (!j.ok && /No Cartesia API key/i.test(j.error || '')) {
        $('balance-cartesia').hidden = true; return;
      }
      const n = v => (v === null || v === undefined) ? '—' : Number(v).toLocaleString();
      $('balance-cartesia').hidden = false;
      $('c-plan').textContent = j.plan || 'Free';
      $('c-plan').className = 'badge ' + (j.ok ? 'ok' : 'warn');
      $('c-total').textContent = j.total ? n(j.total) + ' credits' : '—';
      $('c-remaining').textContent = n(j.remaining);
      $('c-used').textContent = n(j.used);
      const ctHint = j.hint || (!j.ok ? (j.error || '') : '');
      $('c-hint').hidden = !ctHint;
      $('c-hint').textContent = ctHint;
    } catch (e) {}
  }
  async function refreshVoicefinder() {
    if (!isVfEngine()) return;
    try {
      const j = await (await fetch('/credits?provider=voicefinder')).json();
      if (!isVfEngine()) return;
      if (!j.ok && /No Voicefinder API key/i.test(j.error || '')) {
        $('balance-vf').hidden = true; return;
      }
      const n = v => (v === null || v === undefined) ? '—' : Number(v).toLocaleString();
      $('balance-vf').hidden = false;
      $('vf-plan').textContent = j.plan || 'Free';
      $('vf-plan').className = 'badge ' + (j.ok ? 'ok' : 'warn');
      $('vf-total').textContent = j.total ? n(j.total) + ' credits' : '—';
      $('vf-remaining').textContent = n(j.remaining);
      $('vf-used').textContent = n(j.used);
      let hint = j.hint || (!j.ok ? (j.error || '') : '');
      if (!hint && j.reset_at) hint = 'Resets ' + new Date(j.reset_at).toLocaleDateString();
      $('vf-hint').hidden = !hint;
      $('vf-hint').textContent = hint;
    } catch (e) {}
  }
  async function refreshMaya() {
    if (!isMayaEngine()) return;
    try {
      const j = await (await fetch('/credits?provider=maya')).json();
      if (!isMayaEngine()) return;
      const n = v => Number(v || 0).toLocaleString();
      const u = j.usage || {};
      $('balance-maya').hidden = false;
      $('my-plan').textContent = j.plan || 'Maya Calyx';
      $('my-plan').className = 'badge ok';
      $('my-chars').textContent = n(u.chars) + ' chars';
      $('my-audio').textContent = (Number(u.audio_seconds || 0) / 60).toFixed(1) + ' min';
      $('my-req').textContent = n(u.requests);
      if (j.dashboard) $('my-dash').href = j.dashboard;
      $('my-hint').title = j.hint || '';
    } catch (e) {}
  }
  async function refreshParler() {
    if (!isParlerEngine()) return;
    try {
      const j = await (await fetch('/credits?provider=parler')).json();
      if (!isParlerEngine()) return;
      const n = v => Number(v || 0).toLocaleString();
      const u = j.usage || {};
      $('balance-parler').hidden = false;
      $('pl-plan').textContent = j.plan || 'Replicate';
      $('pl-plan').className = 'badge ok';
      $('pl-chars').textContent = n(u.chars) + ' chars';
      $('pl-audio').textContent = (Number(u.audio_seconds || 0) / 60).toFixed(1) + ' min';
      $('pl-req').textContent = n(u.requests);
      if (j.dashboard) $('pl-dash').href = j.dashboard;
      $('pl-hint').title = j.hint || '';
    } catch (e) {}
  }
  function syncBalances() {
    $('balance').hidden = !isElEngine();
    $('balance-sarvam').hidden = !isSvEngine();
    $('balance-cartesia').hidden = !isCtEngine();
    $('balance-vf').hidden = !isVfEngine();
    $('balance-maya').hidden = !isMayaEngine();
    $('balance-parler').hidden = !isParlerEngine();
    if (isElEngine()) refreshCredits();
    if (isSvEngine()) refreshSarvam();
    if (isCtEngine()) refreshCartesia();
    if (isVfEngine()) refreshVoicefinder();
    if (isMayaEngine()) refreshMaya();
    if (isParlerEngine()) refreshParler();
  }
  $('engine').addEventListener('change', () => {
    $('manualVoice').value = '';
    syncLanguage(); syncVoices(); syncBalances();
  });
  $('mayaModel').addEventListener('change', () => { syncVoices(); });
  $('language').addEventListener('change', () => {
    const sel = $('engine').value;
    if (sel === 'parler') syncVoices();
  });
  syncLanguage();
  syncVoices();
  syncBalances();

  const KEY_INPUTS = {
    elevenlabs: 'elkey', sarvam: 'svkey',
    cartesia: 'ctkey', voicefinder: 'vfkey', maya: 'mykey', parler: 'rpkey',
  };
  const KEY_STATUS = {
    elevenlabs: 'elstatus', sarvam: 'svstatus',
    cartesia: 'ctstatus', voicefinder: 'vfstatus', maya: 'mystatus',
    parler: 'rpstatus',
  };
  function setKeyStatus(provider, kind, msg) {
    const el = $(KEY_STATUS[provider] || 'svstatus');
    el.className = 'keystatus' + (kind ? ' ' + kind : '');
    el.textContent = msg || (kind === 'ok' ? 'Configured' : 'Not configured');
  }
  async function refreshKeyStatus() {
    try {
      const j = await (await fetch('/health')).json();
      setKeyStatus('elevenlabs', j.elevenlabs_configured ? 'ok' : '');
      setKeyStatus('sarvam', j.bulbul_configured ? 'ok' : '');
      setKeyStatus('cartesia', j.cartesia_configured ? 'ok' : '');
      setKeyStatus('voicefinder', j.voicefinder_configured ? 'ok' : '');
      setKeyStatus('maya', j.maya_configured ? 'ok' : '');
      setKeyStatus('parler', j.parler_configured ? 'ok' : '');
    } catch (e) {
      Object.keys(KEY_STATUS).forEach(p => setKeyStatus(p, 'bad', 'Status unavailable'));
    }
  }
  document.querySelectorAll('.savekey').forEach(btn => {
    btn.addEventListener('click', async () => {
      const provider = btn.dataset.provider;
      const input = $(KEY_INPUTS[provider] || 'svkey');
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
        if (provider === 'elevenlabs') cloudVoices.elevenlabs = null;
        if (provider === 'cartesia') cloudVoices.cartesia = null;
        if (provider === 'maya') { cloudVoices.maya = null; mayaRosters = null; }
        if (provider === 'parler') { cloudVoices.parler = null; parlerSpeakers = null; }
        if (engineGroup($('engine').value) === provider) syncVoices();
        syncBalances();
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
      } else if (sel.startsWith('elevenlabs')) {
        const manual = $('manualVoice').value.trim();
        const voice = manual || params.voice;
        if (!voice) {
          throw new Error('No ElevenLabs voice selected. Paste a voice ID below, or add a voice in ElevenLabs.');
        }
        params.voice = voice;
        params.engine = sel;
      } else if (sel === 'parler') {
        const manual = $('manualVoice').value.trim();
        params.engine = 'parler';
        if (manual) params.description = manual;
      } else if (sel === 'cartesia' || sel === 'voicefinder' || sel === 'maya') {
        const manual = $('manualVoice').value.trim();
        const voice = manual || params.voice;
        if (!voice) {
          throw new Error('No ' + ENGINE_LABELS[sel] + ' voice selected. Add the API key or paste a voice name.');
        }
        params.voice = voice;
        params.engine = sel;
        if (sel === 'maya') params.model = $('mayaModel').value;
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
      if (sel.startsWith('elevenlabs')) refreshCredits(true);
      if (sel.startsWith('bulbul')) refreshSarvam();
      if (sel === 'cartesia') refreshCartesia(true);
      if (sel === 'voicefinder') refreshVoicefinder();
      if (sel === 'maya') refreshMaya();
      if (sel === 'parler') refreshParler();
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


def _join_wavs(chunks: list[bytes]) -> bytes:
    """Concatenate WAV chunks (same format) into one WAV."""
    if not chunks:
        raise RuntimeError("engine returned no audio")
    if len(chunks) == 1:
        return chunks[0]
    pcm, params = [], None
    for data in chunks:
        frames, channels, width, rate = _decode_wav(data)
        params = params or (channels, width, rate)
        pcm.append(frames)
    channels, width, rate = params
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(width)
        f.setframerate(rate)
        f.writeframes(b"".join(pcm))
    return out.getvalue()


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
        extra = extra or {}
        if "Cache-Control" not in extra:
            self.send_header("Cache-Control", "no-store")
        for key, value in extra.items():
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
                "cartesia_configured": bool(_cartesia_key()),
                "voicefinder_configured": bool(_voicefinder_key()),
                "maya_configured": bool(_maya_key()),
                "parler_configured": bool(_parler_key()),
            })
        elif path == "/voices":
            el_voices, el_error = [], ""
            try:
                el_voices = elevenlabs_voices()
            except Exception as exc:  # noqa: BLE001
                el_error = str(exc)
            builtin = elevenlabs_builtin_voices()
            seen_ids = {v["id"] for v in builtin}
            seen_names = {_voice_key(v["name"]) for v in builtin}
            extra = []
            for v in el_voices:
                key = _voice_key(v["name"])
                if v["id"] in seen_ids or key in seen_names or _is_hidden_voice(v["name"]):
                    continue
                seen_ids.add(v["id"])
                seen_names.add(key)
                extra.append({**v, "tier": "", "builtin": False})
            payload = {
                "offline": list(engine.list_voices().keys()),
                "bulbul": {
                    "bulbul:v3": ["aditya"],
                    "bulbul:v4-flash": V4_SPEAKERS,
                },
                "elevenlabs": builtin + extra,
                "elevenlabs_default": ELEVENLABS_DEFAULT_VOICE,
                "defaults": DEFAULT_SPEAKERS,
            }
            if el_error:
                payload["elevenlabs_error"] = el_error
            # Cartesia: Odia artist voices from the library.
            ct_builtin = cartesia_builtin_voices()
            ct_ids = {v["id"] for v in ct_builtin}
            ct_names = {_voice_key(v["name"]) for v in ct_builtin}
            ct_extra, ct_error = [], ""
            try:
                for v in cartesia_voices():
                    k = _voice_key(v["name"])
                    if v["id"] in ct_ids or k in ct_names:
                        continue
                    ct_ids.add(v["id"])
                    ct_names.add(k)
                    ct_extra.append({**v, "builtin": False})
            except Exception as exc:  # noqa: BLE001
                ct_error = str(exc)
            payload["cartesia"] = ct_builtin + ct_extra
            payload["cartesia_default"] = CARTESIA_DEFAULT_VOICE
            if ct_error:
                payload["cartesia_error"] = ct_error
            # Voicefinder: two native Odia artists.
            vf_builtin = voicefinder_builtin_voices()
            vf_ids = {v["id"] for v in vf_builtin}
            vf_names = {_voice_key(v["name"]) for v in vf_builtin}
            vf_extra, vf_error = [], ""
            try:
                for v in voicefinder_voices():
                    k = _voice_key(v["name"])
                    if v["id"] in vf_ids or k in vf_names:
                        continue
                    vf_ids.add(v["id"])
                    vf_names.add(k)
                    vf_extra.append({**v, "builtin": False})
            except Exception as exc:  # noqa: BLE001
                vf_error = str(exc)
            payload["voicefinder"] = vf_builtin + vf_extra
            payload["voicefinder_default"] = VOICEFINDER_DEFAULT_VOICE
            if vf_error:
                payload["voicefinder_error"] = vf_error
            # Maya Calyx: 26 hosted artists, all speak Odia.
            payload["maya"] = maya_voices()
            payload["maya_default"] = MAYA_DEFAULT_VOICE
            payload["maya_model"] = MAYA_MODEL
            payload["maya_models"] = {name: voices for name, voices in MAYA_MODELS.items()}
            # AI4Bharat Indic Parler-TTS: speaker names per language.
            payload["parler"] = parler_builtin_voices()
            payload["parler_default"] = PARLER_DEFAULT_VOICE
            payload["parler_speakers"] = {lang: names for lang, names
                                          in PARLER_SPEAKERS.items()}
            self._json(200, payload)
        elif path in ("/logo.svg", "/logo.png", "/favicon.ico"):
            logo = _logo_file("favicon.png" if path == "/favicon.ico" else path.lstrip("/"))
            if logo is None:
                self._send(404, b"no logo", "text/plain; charset=utf-8")
            else:
                ctype = {"svg": "image/svg+xml", "png": "image/png",
                         "jpg": "image/jpeg", "jpeg": "image/jpeg",
                         "webp": "image/webp", "gif": "image/gif"}.get(
                    logo.suffix.lstrip(".").lower(), "application/octet-stream")
                self._send(200, logo.read_bytes(), ctype,
                           {"Cache-Control": "public, max-age=3600"})
        elif path == "/credits":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            provider = (query.get("provider", ["elevenlabs"])[0] or "elevenlabs").lower()
            if provider == "sarvam":
                self._json(200, sarvam_credits())
            elif provider == "cartesia":
                self._json(200, cartesia_credits(force="1" in query.get("refresh", [""])))
            elif provider == "voicefinder":
                self._json(200, voicefinder_credits())
            elif provider == "maya":
                self._json(200, maya_credits())
            elif provider == "parler":
                self._json(200, parler_credits())
            else:
                self._json(200, elevenlabs_credits(force="1" in query.get("refresh", [""])))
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
        engine_name = (p.get("engine") or "offline").strip().lower()
        engine_name = {
            "elevenlab": "elevenlabs", "eleven-labs": "elevenlabs",
            "eleven_labs": "elevenlabs", "11labs": "elevenlabs",
            "elevenlabs-old": "elevenlabs", "elevenlabs_old": "elevenlabs",
            "elevenlabs-older": "elevenlabs", "elevenlabs-legacy": "elevenlabs",
            "elevenlab-old": "elevenlabs", "11labs-old": "elevenlabs",
            "sarvam": "bulbul", "local": "offline",
            "cartesia-ai": "cartesia", "sonic": "cartesia", "ct": "cartesia",
            "voice-finder": "voicefinder", "voice_finder": "voicefinder",
            "vf": "voicefinder",
            "maya-research": "maya", "maya2": "maya", "maya-2": "maya",
            "calyx": "maya", "maya-calyx": "maya",
            "indic-parler-tts": "parler", "indic_parler_tts": "parler",
            "indic-parler": "parler", "indicparler": "parler",
            "parler-tts": "parler", "ai4bharat": "parler",
        }.get(engine_name, engine_name)
        voice = (p.get("voice") or "").strip()
        if not voice:
            if engine_name == "cartesia":
                voice = CARTESIA_DEFAULT_VOICE
            elif engine_name == "voicefinder":
                voice = VOICEFINDER_DEFAULT_VOICE
            elif engine_name == "maya":
                voice = MAYA_DEFAULT_VOICE
            elif engine_name == "parler":
                voice = PARLER_DEFAULT_VOICE
            elif engine_name.startswith("elevenlabs"):
                voice = ELEVENLABS_DEFAULT_VOICE
            else:
                voice = "female"
        if engine_name.startswith("elevenlabs"):
            voice = resolve_elevenlabs_voice(voice)
        model = p.get("model") or "bulbul:v3"
        language = (p.get("language") or "or").strip().lower()
        description = (p.get("description") or "").strip()
        try:
            speed = float(p.get("speed") or 1.0)
        except ValueError:
            speed = 1.0
        if engine_name == "offline" and language not in ("or", "od", "or-in"):
            self._send(400, b"Offline model supports Odia only; choose a cloud engine for other languages.",
                       "text/plain; charset=utf-8")
            return
        known_engines = ("offline", "bulbul", "cartesia", "voicefinder", "maya",
                         "parler")
        if (engine_name not in known_engines
                and not engine_name.startswith("elevenlabs")):
            self._send(400, f"unknown engine: {engine_name}".encode("utf-8"),
                       "text/plain; charset=utf-8")
            return
        started = time.time()
        request_id = ""
        try:
            if engine_name == "bulbul":
                data, request_id = sarvam_tts(text, speaker=voice, pace=speed, model=model,
                                              language=language)
                model_name = resolve_model(model)
                _record_sarvam_usage(len(text))
            elif engine_name == "cartesia":
                model_name = CARTESIA_MODEL
                data = cartesia_tts(text, voice_id=voice, speed=speed,
                                    language=language)
            elif engine_name == "voicefinder":
                model_name = VOICEFINDER_MODEL
                data = voicefinder_tts(text, voice_id=voice, speed=speed,
                                       language=language)
            elif engine_name == "maya":
                model_name = model if model in MAYA_MODELS else MAYA_MODEL
                data = maya_tts(text, voice_id=voice, speed=speed,
                                language=language, model=model_name)
                _record_maya_usage(len(text), _wav_duration(data))
            elif engine_name == "parler":
                model_name = "indic-parler-tts"
                data = parler_tts(text, voice_id=voice, language=language,
                                  description=description)
                _record_parler_usage(len(text), _wav_duration(data))
            elif engine_name.startswith("elevenlabs"):
                model_name = ELEVENLABS_MODEL
                data = elevenlabs_tts(text, voice_id=voice, speed=speed,
                                      language=language, model=model_name)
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
    if _cartesia_key():
        print(f"Cartesia cloud mode enabled (model={CARTESIA_MODEL}).", flush=True)
    else:
        print("Cartesia cloud mode disabled (set CARTESIA_API_KEY or ~/.config/odia-tts/cartesia.key).", flush=True)
    if _voicefinder_key():
        print(f"Voicefinder cloud mode enabled (model={VOICEFINDER_MODEL}).", flush=True)
    else:
        print("Voicefinder cloud mode disabled (set VOICEFINDER_API_KEY or ~/.config/odia-tts/voicefinder.key).", flush=True)
    if _maya_key():
        print(f"Maya cloud mode enabled (model={MAYA_MODEL}).", flush=True)
    else:
        print("Maya cloud mode disabled (set MAYA_API_KEY or ~/.config/odia-tts/maya.key).", flush=True)
    if _parler_key():
        print(f"Indic Parler-TTS cloud mode enabled (Replicate model={PARLER_MODEL}).", flush=True)
    else:
        print("Indic Parler-TTS cloud mode disabled (set REPLICATE_API_TOKEN or ~/.config/odia-tts/replicate.key).", flush=True)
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
