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

exec python3 server.py "$@"
