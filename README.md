# My TTS — Odia text to speech

A local Odia text-to-speech engine with a web UI. It works **fully offline** on
your device using [Indic Tiny TTS Odia](https://huggingface.co/sulabhkatiyar/indic-tiny-tts-odia)
(22.5M params, ONNX, no PyTorch). If you add API keys, the same app can also use
**Sarvam Bulbul v3 / v4 Flash** or **ElevenLabs (Eleven v3)** in the cloud.

> **Offline by default.** The offline engine never sends text anywhere. Bulbul
> and ElevenLabs are cloud APIs: those modes need internet and send the text to
> their servers.

## Features

- Offline Odia synthesis at ~6.8× real time on a mid-range CPU
- Female and male Odia voices
- Web UI with progress bar and usage stats (characters, audio length, time)
- Optional Sarvam Bulbul v3 / v4 Flash engines (11 Indic languages)
- Optional ElevenLabs Eleven v3 engine (auto-detects Odia)
- CLI and HTTP API
- Save API keys from the UI; keys are stored privately with mode `600`

## Quick start

```sh
git clone https://github.com/Bikasmahanta/odia-tts.git
cd odia-tts

python3 -m pip install -r requirements.txt
python3 download_model.py        # ~91 MB, resumable; skipped if present

./start.sh                       # or: python3 server.py
```

Open **http://127.0.0.1:8765/** in a browser.

### Prebuilt download

To skip the separate model download, grab **`odia-tts-full.zip`** from the
[v1.0.0 release](https://github.com/Bikasmahanta/odia-tts/releases/tag/v1.0.0),
extract it, install the requirements, and run `./start.sh`.

On Termux/Android:

```sh
pkg install python python-onnxruntime python-numpy curl
```

The model weights are not committed to git. `download_model.py` fetches the
ONNX graphs and runtime code from Hugging Face. `start.sh` also downloads them
automatically on first run.

## Files

| File | Purpose |
|---|---|
| `engine.py` | CLI + importable offline synthesis API |
| `server.py` | Local HTTP server and web UI (all engines) |
| `download_model.py` | Resumable model downloader |
| `start.sh` | First-run download + launcher |
| `config.json` | Model config, voices, ids |
| `indic_tiny_tts/` | Model runtime code (MIT, vendored licences included) |
| `onnx/` | ONNX graphs (downloaded; not in git) |
| `samples/` | Offline demo WAVs |
| `LICENSE` | MIT licence for this project's code |
| `LICENSE.md` | Model and third-party licences and attribution |

## CLI

```sh
python3 engine.py "ନମସ୍କାର, ଆପଣ କେମିତି ଅଛନ୍ତି?"
python3 engine.py "ଆଜି ପାଣିପାଗ ଭଲ ଅଛି।" --voice male --out male.wav
python3 engine.py --file input.txt --speed 1.2 --out speech.wav
python3 engine.py --list-voices
```

Voices: `female` (`or_F`) and `male` (`or_M`). Output is 24 kHz mono WAV.

## Local server

```sh
./start.sh                     # http://127.0.0.1:8765
./start.sh --host 0.0.0.0 --port 9000
```

### HTTP API

```sh
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର' \
  --data-urlencode 'engine=offline' \
  --data-urlencode 'voice=female' \
  --data-urlencode 'language=or' \
  --data-urlencode 'speed=1.0' \
  -o out.wav

curl 'http://127.0.0.1:8765/health'
curl 'http://127.0.0.1:8765/voices'
```

`POST /tts` accepts JSON (or form data):

```sh
curl -X POST 'http://127.0.0.1:8765/tts' \
  -H 'Content-Type: application/json' \
  -d '{"text":"ନମସ୍କାର","engine":"offline","voice":"female","language":"or","speed":1.0}' \
  -o out.wav
```

The response is always `audio/wav`. CORS is enabled so other local apps and
pages can call it.

| Endpoint | Description |
|---|---|
| `GET /` | Web UI |
| `GET /tts` | Synthesize from query parameters |
| `POST /tts` | Synthesize from JSON or form body |
| `GET /health` | Engine status and configured keys |
| `GET /voices` | Offline, Bulbul and ElevenLabs voice lists |
| `POST /config/key` | Save an API key (`{"provider":"sarvam"\|"elevenlabs","key":"…"}`) |

### Usage headers

Every `/tts` response reports usage so clients can display it:

| Header | Meaning |
|---|---|
| `X-Engine` | `offline`, `bulbul` or `elevenlabs` |
| `X-Model` | `indic-tiny-tts-odia`, `bulbul:v3`, `bulbul:v4-flash` or `eleven_v3` |
| `X-Chars` | Characters sent (cloud engines bill per character) |
| `X-Audio-Seconds` | Length of the generated audio |
| `X-Gen-Seconds` | Server-side generation time |
| `X-Request-Id` | Sarvam request ID (cloud only) |

The UI shows a progress bar while generating and a **Token used** chip
(characters), plus audio length, generation time and model.

### API keys in the web UI

Open **http://127.0.0.1:8765/**, expand **API keys**, paste a key and click
**Save**. The server validates it and stores it privately in
`~/.config/odia-tts/` with mode `600`. Keys are never sent back to the page.

You can also save them manually:

```sh
umask 077
mkdir -p ~/.config/odia-tts
printf '%s' 'YOUR_KEY' > ~/.config/odia-tts/elevenlabs.key   # or sarvam.key
chmod 600 ~/.config/odia-tts/elevenlabs.key
```

## Languages

| Engine | Languages |
|---|---|
| Offline (Indic Tiny TTS) | **Odia only** |
| Bulbul v3 / v4 Flash | Odia, Hindi, Bengali, Tamil, Telugu, Marathi, Gujarati, Kannada, Malayalam, Punjabi, English |
| ElevenLabs (Eleven v3) | Auto-detected; supports Odia and many more |

In the API, pass `language` as an ISO code (`or`, `hi`, `bn`, `ta`, `te`, `mr`,
`gu`, `kn`, `ml`, `pa`, `en`). The offline engine rejects non-Odia languages
with a clear error. ElevenLabs auto-detects the language (Eleven v3 rejects an
explicit `language_code` for Odia), so the selector is informational there.

## Sarvam Bulbul (optional)

Export the key or let the launcher read `~/.config/odia-tts/sarvam.key`:

```sh
export SARVAM_API_KEY="sk_..."
./start.sh
```

```sh
# Bulbul v3 (Aditya)
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର' \
  --data-urlencode 'engine=bulbul' \
  --data-urlencode 'model=bulbul:v3' \
  --data-urlencode 'voice=aditya' -o v3.wav

# Bulbul v4 Flash (X-Device-Id is added automatically)
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର' \
  --data-urlencode 'engine=bulbul' \
  --data-urlencode 'model=bulbul:v4-flash' \
  --data-urlencode 'voice=aditya_hi_conversational' -o v4.wav
```

Notes:

- v3 speaker: `aditya`.
- v4 Flash has no Odia-specific persona, so the server uses Hindi
  conversational personas with `language_code=od-IN`. The UI offers
  `aditya_`, `kavya_`, `rahul_`, `sumit_`, `amit_` and `manan_hi_conversational`.
- v4 Flash requires an `X-Device-Id` header; the server generates and stores a
  stable ID in `~/.config/odia-tts/device_id`.
- Bulbul accepts up to 2,500 characters per request; longer text is split
  automatically.
- Requires internet and a Sarvam subscription key.

## ElevenLabs (optional)

ElevenLabs **Eleven v3** supports Odia. Paste your API key (ElevenLabs →
Profile → API keys) into the **API keys** section of the UI, or save it manually
as shown above, then pick **ElevenLabs (cloud)**.

```sh
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର' \
  --data-urlencode 'engine=elevenlabs' \
  --data-urlencode 'voice=<voice_id>' \
  --data-urlencode 'speed=1.0' -o eleven.wav
```

- Model: `eleven_v3` (override with `ELEVENLABS_MODEL`).
- Output: WAV, 24 kHz mono.
- `speed` maps to ElevenLabs `voice_settings.speed` (0.7–1.2).
- Text is split at 2,500 characters and the WAV chunks are joined.
- To use shared-library Odia voices (Barsha, Manohar, Archita, Swastik,
  Pratyasha, etc.), open each voice in ElevenLabs and click **Add to My Voices**
  first; they then appear in the Artist list.
- If your key cannot list voices, add **Voices: Read** (`voices_read`) to the
  key, or paste a voice ID into the optional field in the UI.
- Requires internet and an ElevenLabs API key.

## Performance

- 22.5M params, ~91 MB ONNX
- Measured on a mid-range Android device: **4.94 s of audio in 0.73 s CPU**
  (~6.8× real time)
- The first request loads the ONNX sessions (a second or two)

`samples/offline-female.wav` and `samples/offline-male.wav` are unedited
outputs from the offline engine.

## Troubleshooting

- **"Offline model supports Odia only"** — choose Bulbul or ElevenLabs for other
  languages.
- **ONNX Runtime "Unsupported platform (android)" warning** — harmless; it still
  runs.
- **ElevenLabs "missing_permissions"** — enable **Voices: Read** on the API key
  or paste a voice ID manually.
- **No ElevenLabs voices** — add shared-library voices to **My Voices** in your
  ElevenLabs account.
- **Port already in use** — pass `--port 9000` (or another free port).

## Licences and credits

- **This project's code** (`server.py`, `engine.py`, `download_model.py`,
  `start.sh`, web UI): MIT — see `LICENSE`.
- **Indic Tiny TTS Odia** model weights: CC-BY-4.0; vocoder MIT; runtime code
  MIT. Credit the model page and the Rasa dataset. Full details and third-party
  notices are in `LICENSE.md`.
- **Sarvam Bulbul**: governed by your Sarvam API terms; cloud only.
- **ElevenLabs**: governed by your ElevenLabs terms and voice licences; cloud
  only.

If you use the model in academic work, cite the model card and:

> Praveen Srinivasa Varadhan, Ashwin Sankar, Giri Raju and Mitesh M. Khapra.
> *Rasa: Building Expressive Speech Synthesis Systems for Indian Languages in
> Low-resource Settings.* INTERSPEECH 2024.
