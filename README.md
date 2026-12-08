# <img src="static/logo.svg" alt="MyOdia TTS logo" width="44" align="top"> MyOdia TTS — Odia text to speech

A local Odia text-to-speech engine with a web UI. It works **fully offline** on
your device using [Indic Tiny TTS Odia](https://huggingface.co/sulabhkatiyar/indic-tiny-tts-odia)
(22.5M params, ONNX, no PyTorch). If you add API keys, the same app can also use
**Sarvam Bulbul v3 / v4 Flash**, **ElevenLabs (Eleven v3)**, **Cartesia Sonic**,
**Voicefinder (Voyager 1)**, **Maya Research (Maya Calyx / Maya 2 Native)** or
**AI4Bharat Indic Parler-TTS** in the cloud.

> **Offline by default.** The offline engine never sends text anywhere. Bulbul,
> ElevenLabs, Cartesia, Voicefinder, Maya and Indic Parler-TTS are cloud APIs:
> those modes need internet and send the text to their servers.

## Features

- Offline Odia synthesis at ~6.8× real time on a mid-range CPU
- Female and male Odia voices
- Web UI with progress bar and usage stats (characters, audio length, time)
- Header with logo and GitHub link, footer with social links
- Live balance cards: ElevenLabs plan/credits, Sarvam app usage, Cartesia,
  Voicefinder, Maya and Indic Parler-TTS dashboards
- Optional Sarvam Bulbul v3 / v4 Flash engines (11 Indic languages)
- Optional ElevenLabs Eleven v3 engine (auto-detects Odia)
- Optional Cartesia Sonic and Voicefinder Voyager 1 engines with Odia artists
- Optional Maya Research engines: Maya Calyx (26 artists) and Maya 2 Native
  (Ananya and Arjun) across all 11 Indian languages, including Odia
- Optional AI4Bharat Indic Parler-TTS engine (20 official Indic languages plus
  Indian English; Punjabi also works unofficially) with description-controlled
  voices and Odia speakers Manas and Debjani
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
| `GET /voices` | Offline, Bulbul, ElevenLabs, Cartesia, Voicefinder, Maya, Indic Parler-TTS and both local engines' voice lists |
| `GET /credits` | ElevenLabs plan and credits (`?refresh=1` bypasses the cache) |
| `GET /credits?provider=sarvam` | Sarvam local usage counter |
| `GET /credits?provider=cartesia` | Cartesia balance (admin key required) |
| `GET /credits?provider=voicefinder` | Voicefinder plan and remaining characters |
| `GET /credits?provider=maya` | Maya local usage counter and studio link |
| `GET /credits?provider=parler` | Indic Parler-TTS local usage counter and billing link |
| `POST /config/key` | Save an API key (`{"provider":"sarvam"\|"elevenlabs"\|"cartesia"\|"voicefinder"\|"maya"\|"parler","key":"…"}`) |

### Usage headers

Every `/tts` response reports usage so clients can display it:

| Header | Meaning |
|---|---|
| `X-Engine` | `offline`, `bulbul`, `elevenlabs`, `cartesia`, `voicefinder`, `maya` or `parler` |
| `X-Model` | `indic-tiny-tts-odia`, `bulbul:v3`, `bulbul:v4-flash`, `eleven_v3`, `sonic-3.6`, `voyager-1`, `Maya Calyx`, `Maya 2 Native` or `indic-parler-tts` |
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

The other key files are `cartesia.key`, `voicefinder.key`, `maya.key` and
`replicate.key` in the same directory; the equivalent environment variables are
`CARTESIA_API_KEY`, `VOICEFINDER_API_KEY`, `MAYA_API_KEY` and
`REPLICATE_API_TOKEN`.

## Languages

| Engine | Languages |
|---|---|
| Offline (Indic Tiny TTS) | **Odia only** |
| Bulbul v3 / v4 Flash | Odia, Hindi, Bengali, Tamil, Telugu, Marathi, Gujarati, Kannada, Malayalam, Punjabi, English |
| ElevenLabs (Eleven v3) | Auto-detected; supports Odia and many more |
| Cartesia Sonic | Odia plus many other languages |
| Voicefinder (Voyager 1) | Odia plus 55+ languages |
| Maya Research | Odia, Hindi, Bengali, Gujarati, Kannada, Malayalam, Marathi, Punjabi, Tamil, Telugu and Indian English |
| Indic Parler-TTS | 20 official Indic languages (including Odia) plus Indian English; Punjabi also works unofficially |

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
  --data-urlencode 'voice=Bella' \
  --data-urlencode 'speed=1.0' -o eleven.wav
```

The curated Odia artist voices (Swastik M, Sabyasachi, …) have been removed.
The built-in list is now the classic ElevenLabs voice set plus the account's
Odia voices, each tagged with its plan tier in `/voices` (`"tier"`).

The default voice is **Bella** (used when `engine=elevenlabs` is requested
without a `voice`). Override it with `ELEVENLABS_DEFAULT_VOICE=<voice_id>`.

#### Free (verified on this account's Free key)

| Voice | Voice ID | Tier |
| --- | --- | --- |
| Bella *(default)* | `EXAVITQu4vr4xnSDxMaL` | free |
| Antoni | `ErXwobaYiN019PkySvjV` | free |
| Arnold | `VR6AewLTigWG4xSOukaG` | free |
| Adam | `pNInz6obpgDQGcFmaJgB` | free |
| Lily | `pFZP5JQG7iQjIQuC4Bku` | free |
| George | `JBFqnCBsd6RMkjVDRZzb` | free |

#### Classic voices

These are library voices: on Free the API answers `402 paid_plan_required`.
They work after upgrading.

| Voice | Voice ID |
| --- | --- |
| Rachel | `21m00Tcm4TlvDq8ikWAM` |
| Domi | `AZnzlk1XvdvUeBnXmlld` |
| Elli | `MF3mGyEYCl7XYWbV9V6O` |
| Josh | `TxGEqnHWrfWFTfGW9XjX` |
| Sam | `yoZ06aMxZJJ28mfd3POQ` |
| Charlotte | `XB0fDUnXU5powFXDhCwa` |
| Grace | `oWAxZDx7w5VEj9dCyTzz` |
| Dorothy | `ThT5KcBeYPX3keUQqHPh` |
| Emily | `LcfcDJNUP1GQjkzn1xUU` |
| Michael | `flq6f7yk4E4fJM5XTYuZ` |

The newer premade set (Callum, Charlie, Daniel, Alice, Matilda, Will, Jessica,
Eric, Chris, Brian, Bill, Roger, Laura, River, Harry, Liam) is tagged
`quota`: it could not be tested because the key's free character quota was
exhausted during verification.

#### Odia voices

| Voice | Voice ID | Tier |
| --- | --- | --- |
| Barsha | `Zcdoxp4Mfxbmk4fIwInk` | paid (402 on Free) |
| Dia | `R5wipoTROJYodqSRKyew` | paid (402 on Free) |

## Cartesia Sonic (optional)

Create an API key at <https://play.cartesia.ai/keys>, paste it into **API keys →
Cartesia API key**, then pick **Cartesia Sonic (cloud)**.

```sh
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର' \
  --data-urlencode 'engine=cartesia' \
  --data-urlencode 'voice=Sarthak' \
  --data-urlencode 'speed=1.0' -o cartesia.wav
```

- Model: `sonic-3.6` (override with `CARTESIA_MODEL`); API version header
  `2026-08-14` (override with `CARTESIA_VERSION`).
- Output: WAV, 24 kHz mono. Text is split at 2,400 characters.
- Free plan: 20,000 credits/month, and the Odia library voices below work on it.
- Balance card: `GET /credits?provider=cartesia` calls Cartesia's `/balance`.
  That endpoint needs an **admin** key (`sk_car_admin_…`); with a normal key the
  card shows a hint and links to the dashboard instead.

Odia artists from the Cartesia voice library:

| Voice | Voice ID |
| --- | --- |
| Sarthak *(default)* | `998c6d1b-0bd0-4d27-bce7-ed030e3c9e6c` |
| Akash | `cc71692b-f326-499b-8f8f-90a415b4d3fb` |
| Debashish | `29fae03b-356a-4c74-9441-c5341d5557d4` |
| Geeta | `3cd7da94-509d-4a2a-b0f0-67fd39fe4e8e` |
| Barsha | `6726f351-819a-4a2d-9749-097a261d314a` |

## Voicefinder (optional)

Create a `vf_…` key at <https://voicefinder.io/app/developers>, paste it into
**API keys → Voicefinder API key**, then pick **Voicefinder (cloud)**.

```sh
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର' \
  --data-urlencode 'engine=voicefinder' \
  --data-urlencode 'voice=Biswajit' \
  --data-urlencode 'speed=1.0' -o voicefinder.wav
```

- Model: `voyager-1`; `language=or` is sent with every request.
- Output: WAV (the API reports the delivered rate in `x-output-format`). Text
  is sent up to ~9,800 characters; the API limit is 10,000 per request.
- Free plan: 10,000 characters/month. `GET /credits?provider=voicefinder` reads
  the plan, remaining characters and reset date from
  `/v1/user/subscription`.

Native Odia voices:

| Voice | Voice ID |
| --- | --- |
| Biswajit *(default)* | `fb2024d0-91a6-4bf7-83bf-a0f8360defc7` |
| Subhash | `5df10d10-7f30-439e-bbea-4dcb373031c9` |

### Plans, models and credits

| Plan | Price/mo | Credits/mo | Library voices via API | Commercial use | Custom voice slots |
| --- | --- | --- | --- | --- | --- |
| Free | $0 | 10,000 | ✗ (blocked) | ✗ | 3 |
| Starter | $6 | 30,000 | ✓ | ✓ | 10 |
| Creator | $22 | 121,000 | ✓ (some voices need Creator) | ✓ | 30 |
| Pro | $99 | 600,000 | ✓ | ✓ | 160 |
| Scale | $299 | 1,800,000 | ✓ | ✓ | 660 |
| Business | $990 | 6,000,000 | ✓ | ✓ | 2,200 |
| Enterprise | custom | custom | ✓ | ✓ | custom |

Models: Eleven v4, Eleven v3 and Multilingual v2 are available on every plan
(including Free); Free only blocks *library* voices through the API.

`GET /credits` returns the ElevenLabs plan and credit balance. It needs the API
key to have the **User: Read** (`user_read`) permission — without it ElevenLabs
answers 401 and the UI shows “—”.

`GET /credits?provider=sarvam` returns Sarvam's plan plus local app usage
(characters/requests). Sarvam has no public balance API, so the actual
“Credits Left” value is dashboard-only (`Settings → Billing`); the server keeps
its own character counter in `~/.config/odia-tts/sarvam_usage.json`.

In the UI the balance card follows the selected engine: ElevenLabs card for
`elevenlabs`, Sarvam card for `bulbul*`, Cartesia card for `cartesia`,
Voicefinder card for `voicefinder`, Maya card for `maya`, Indic Parler-TTS card
for `parler`; all are hidden for `offline`.

- Engine values: `elevenlabs` (Eleven v3). The old `elevenlabs-legacy` engine
  and its “older version” selector option were removed; old aliases
  (`elevenlabs-old`, `elevenlabs-older`, `11labs-old`) now map to `elevenlabs`.
- Model: `eleven_v3` (override with `ELEVENLABS_MODEL`).
- Output: WAV, 24 kHz mono.
- `speed` maps to ElevenLabs `voice_settings.speed` (0.7–1.2).
- Text is split at 2,500 characters and the WAV chunks are joined.
- If your key cannot list voices, add **Voices: Read** (`voices_read`) to the
  key, or paste a voice ID into the optional field in the UI.
- Requires internet and an ElevenLabs API key.

## Maya Research (optional)

Create a key at the [Maya studio](https://www.mayaresearch.ai/studio/developers)
(access is currently limited), paste it into **API keys → Maya API key**, then
pick **Maya Research (cloud)**. Engine aliases `maya-research`, `maya2`,
`maya-2`, `calyx` and `maya-calyx` also map to `maya`.

The **Maya model** selector exposes the hosted models:

| Model | Voices | Notes |
| --- | --- | --- |
| Maya Calyx *(default)* | 26 artists — Aarav, Amit, Arushi, Diya, Gargi, Kabir, Kavita, Nila, Neeraj, Neha, Rahul, Rehan, Riya, Rohan, Sagar, Sagar M, Samar, Sana, Seema, Shailika, Shreeraj, Tarini, Tripti, Vikas, Vikram, Zara | All 11 languages; artist voices |
| Maya 2 Native | Ananya, Arjun | All 11 languages |
| Maya 2 Native Emotional | Ananya, Arjun | Supports emotion tags in the text |
| Maya 2 Global | Ananya, Arjun | HTTP only |

```sh
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର, ଆପଣ କେମିତି ଅଛନ୍ତି?' \
  --data-urlencode 'engine=maya' \
  --data-urlencode 'model=Maya Calyx' \
  --data-urlencode 'voice=Tarini' \
  --data-urlencode 'language=or' \
  -o maya.wav
```

- Endpoint: `POST https://tts.mayaresearch.ai/v1/tts` with a Bearer key.
- Output: headerless 24 kHz mono `pcm_s16le`; the server wraps it in a WAV
  header and reads the real rate from the `content-type` header.
- Voice and model names are **case-sensitive**; an unknown name is rejected by
  the API with the valid roster.
- `language` must match the script. Leave it out for code-mixed text; the API
  then auto-detects.
- `speed` is ignored because Maya's hosted API has no documented speed field.
- Maya has no public balance endpoint. `GET /credits?provider=maya` returns this
  app's own character/audio/request counters
  (`~/.config/odia-tts/maya_usage.json`) and links to the studio for billing.

## AI4Bharat Indic Parler-TTS (optional)

Indic Parler-TTS is AI4Bharat's 0.9B multilingual model. It officially speaks
20 Indic languages plus Indian English, and it is description-controlled: pick a
speaker name or write a caption describing pitch, pace, emotion and recording
quality. The language is detected from the text. Punjabi also works unofficially.

Local inference needs PyTorch plus a multi-gigabyte checkpoint, so this app
calls the hosted Replicate deployment
[`sruthiselvaraj/indicparlertts`](https://replicate.com/sruthiselvaraj/indicparlertts).
Create a token at <https://replicate.com/account/api-tokens>, paste it into
**API keys → Replicate API token**, then pick **Indic Parler-TTS (cloud)**.
Engine aliases `indic-parler-tts`, `indic_parler_tts`, `indic-parler`,
`indicparler`, `parler-tts` and `ai4bharat` map to `parler`.

Odia speakers are **Manas** (default) and **Debjani**. The full roster follows
the model card, for example Hindi: Rohit, Divya, Aman, Rani; Bengali: Arjun,
Aditi, Tapan, Rashmi, Arnav, Riya; Tamil: Kavitha, Jaya; Telugu: Prakash,
Lalitha, Kiran; Malayalam: Anjali, Anju, Harish.

```sh
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର, ଆପଣ କେମିତି ଅଛନ୍ତି?' \
  --data-urlencode 'engine=parler' \
  --data-urlencode 'voice=Debjani' \
  --data-urlencode 'language=or' \
  -o parler.wav
```

Custom caption:

```sh
curl -G 'http://127.0.0.1:8765/tts' \
  --data-urlencode 'text=ନମସ୍କାର' \
  --data-urlencode 'engine=parler' \
  --data-urlencode 'description=A warm female Odia speaker, slow pace, very clear audio' \
  -o parler-custom.wav
```

- Endpoint: Replicate `POST /v1/predictions`, then poll until `succeeded`.
- Input: `prompt` (the text) and `description` (the voice caption).
- Output: WAV; the server validates the RIFF header before returning it.
- A free-text `description` overrides the speaker preset. Use it for emotion,
  pace, pitch and recording quality.
- The language is detected from the text, so keep the selected language and the
  script in sync; code-mixed text works without pinning a language.
- `speed` is ignored; put pace changes in the description.
- Replicate has no public balance endpoint. `GET /credits?provider=parler`
  returns this app's counters (`~/.config/odia-tts/parler_usage.json`) and links
  to billing. The hosted model runs on CPU, so requests can take tens of
  seconds and are billed by Replicate per second of compute.

## Performance

- 22.5M params, ~91 MB ONNX
- Measured on a mid-range Android device: **4.94 s of audio in 0.73 s CPU**
  (~6.8× real time)
- The first request loads the ONNX sessions (a second or two)

`samples/offline-female.wav` and `samples/offline-male.wav` are unedited
outputs from the offline engine.

## Troubleshooting

- **"Offline model supports Odia only"** — choose Bulbul, ElevenLabs, Cartesia,
  Voicefinder, Maya or Indic Parler-TTS for other languages.
- **ONNX Runtime "Unsupported platform (android)" warning** — harmless; it still
  runs.
- **ElevenLabs "missing_permissions"** — enable **Voices: Read** on the API key
  or paste a voice ID manually.
- **No ElevenLabs voices** — add shared-library voices to **My Voices** in your
  ElevenLabs account.
- **Port already in use** — pass `--port 9000` (or another free port).

## Branding

- Logo: `static/logo.svg` (vector) and `static/logo.png` (1024×1024 export),
  served at `/logo.svg` and `/logo.png`; the SVG is also used as the favicon.
  Edit the colours in the SVG's `<defs>` to rebrand, then re-export with
  `rsvg-convert -w 1024 -h 1024 static/logo.svg -o static/logo.png`.
- The web UI header shows the logo, the **MyOdia TTS** wordmark and a GitHub
  button; the footer lists social handles and the licence/API links.
- Social links live in the footer markup in `server.py` (`class="socials"`):
  Facebook `@Admin.bikash`, X `@Bikasgaming`, Instagram `@Bikashgaming`,
  Telegram `t.me/Bikashgaming`, YouTube `@techbikashofficial`, GitHub
  `@Bikasmahanta`. Each has an inline SVG icon and shows its handle.

## Licences and credits

- **This project's code** (`server.py`, `engine.py`, `download_model.py`,
  `start.sh`, web UI): MIT — see `LICENSE`.
- **Indic Tiny TTS Odia** model weights: CC-BY-4.0; vocoder MIT; runtime code
  MIT. Credit the model page and the Rasa dataset. Full details and third-party
  notices are in `LICENSE.md`.
- **Sarvam Bulbul**: governed by your Sarvam API terms; cloud only.
- **ElevenLabs**: governed by your ElevenLabs terms and voice licences; cloud
  only.
- **Cartesia**: governed by your Cartesia terms and voice licences; cloud only.
- **Voicefinder**: governed by your Voicefinder terms and voice licences;
  cloud only.
- **Maya Research**: governed by your Maya Research terms and voice licences;
  cloud only.
- **AI4Bharat Indic Parler-TTS**: model weights are Apache-2.0; this app calls a
  community Replicate deployment, governed by your Replicate terms and that
  deployment's usage. Cloud only.

If you use the model in academic work, cite the model card and:

> Praveen Srinivasa Varadhan, Ashwin Sankar, Giri Raju and Mitesh M. Khapra.
> *Rasa: Building Expressive Speech Synthesis Systems for Indian Languages in
> Low-resource Settings.* INTERSPEECH 2024.
