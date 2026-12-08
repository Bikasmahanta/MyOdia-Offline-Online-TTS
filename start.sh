#!/bin/sh
# Start My TTS: local HTTP server + web UI.
set -e
cd "$(dirname "$0")" || exit 1

# Fetch the model weights on first run (resumable; ~91 MB).
if [ ! -f onnx/text_encoder.onnx ] || [ ! -f onnx/flow_decoder.onnx ] || [ ! -f onnx/vocoder.onnx ]; then
  echo "Model files missing; downloading…"
  python3 download_model.py
fi

# Load the Sarvam key from a private file if it isn't already exported.
KEY_FILE="${SARVAM_KEY_FILE:-$HOME/.config/odia-tts/sarvam.key}"
if [ -z "${SARVAM_API_KEY:-}" ] && [ -f "$KEY_FILE" ]; then
  SARVAM_API_KEY="$(cat "$KEY_FILE")"
  export SARVAM_API_KEY
fi

# Load the ElevenLabs key from a private file if it isn't already exported.
EL_KEY_FILE="${ELEVENLABS_KEY_FILE:-$HOME/.config/odia-tts/elevenlabs.key}"
if [ -z "${ELEVENLABS_API_KEY:-}" ] && [ -f "$EL_KEY_FILE" ]; then
  ELEVENLABS_API_KEY="$(cat "$EL_KEY_FILE")"
  export ELEVENLABS_API_KEY
fi

# Load the Cartesia key from a private file if it isn't already exported.
CT_KEY_FILE="${CARTESIA_KEY_FILE:-$HOME/.config/odia-tts/cartesia.key}"
if [ -z "${CARTESIA_API_KEY:-}" ] && [ -f "$CT_KEY_FILE" ]; then
  CARTESIA_API_KEY="$(cat "$CT_KEY_FILE")"
  export CARTESIA_API_KEY
fi

# Load the Voicefinder key from a private file if it isn't already exported.
VF_KEY_FILE="${VOICEFINDER_KEY_FILE:-$HOME/.config/odia-tts/voicefinder.key}"
if [ -z "${VOICEFINDER_API_KEY:-}" ] && [ -f "$VF_KEY_FILE" ]; then
  VOICEFINDER_API_KEY="$(cat "$VF_KEY_FILE")"
  export VOICEFINDER_API_KEY
fi

# Load the Maya key from a private file if it isn't already exported.
MY_KEY_FILE="${MAYA_KEY_FILE:-$HOME/.config/odia-tts/maya.key}"
if [ -z "${MAYA_API_KEY:-}" ] && [ -f "$MY_KEY_FILE" ]; then
  MAYA_API_KEY="$(cat "$MY_KEY_FILE")"
  export MAYA_API_KEY
fi

# Load the Replicate token used by Indic Parler-TTS.
RP_KEY_FILE="${REPLICATE_KEY_FILE:-$HOME/.config/odia-tts/replicate.key}"
if [ -z "${REPLICATE_API_TOKEN:-}" ] && [ -f "$RP_KEY_FILE" ]; then
  REPLICATE_API_TOKEN="$(cat "$RP_KEY_FILE")"
  export REPLICATE_API_TOKEN
fi

exec python3 server.py "$@"
