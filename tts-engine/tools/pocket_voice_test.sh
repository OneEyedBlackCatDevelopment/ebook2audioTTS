#!/usr/bin/env bash
# Short voice sample with Pocket TTS.
# usage: pocket_voice_test.sh -l <language> -v <voice name or path to a .wav> [-o out.wav] "short text"
#   -l   de, en, fr, es, it, pt, nl (default de)
#   -v   built-in voice (juergen, alba, caro_davy, ...) or a recording to clone (10-20 s, clean, no music)
#   -o   output file (default: <voice>_<language>.wav in the current folder)
set -e
PY="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/pocket-tts/.venv/bin/python"
[ -x "$PY" ] || { echo "Pocket TTS not installed ($PY). Run tts-engine/install_pocket.sh first."; exit 1; }
LANG_CODE=de; VOICE=""; OUT=""
while getopts "l:v:o:h" opt; do
    case $opt in
        l) LANG_CODE="$OPTARG" ;;
        v) VOICE="$OPTARG" ;;
        o) OUT="$OPTARG" ;;
        *) sed -n '2,6p' "$0"; exit 1 ;;
    esac
done
shift $((OPTIND - 1))
TEXT="$*"
if [ -z "$VOICE" ] || [ -z "$TEXT" ]; then sed -n '2,6p' "$0"; exit 1; fi
if [ -z "$OUT" ]; then OUT="$(basename "${VOICE%.*}")_${LANG_CODE}.wav"; fi
"$PY" - "$LANG_CODE" "$VOICE" "$OUT" "$TEXT" <<'EOF'
import os, sys, wave
import numpy as np
from pocket_tts import TTSModel
lang, voice, out, text = sys.argv[1:5]
LANGUAGES = {"de": "german", "en": "english", "fr": "french", "es": "spanish", "it": "italian",
             "pt": "portuguese", "nl": "dutch"}
if lang not in LANGUAGES:
    sys.exit(f"Unknown language {lang!r} (known: {', '.join(LANGUAGES)})")
if os.path.sep in voice or voice.lower().endswith((".wav", ".mp3", ".flac")):
    if not os.path.isfile(voice):
        sys.exit(f"Voice file not found: {voice}")
    voice = os.path.abspath(voice)
model = TTSModel.load_model(language=LANGUAGES[lang])
state = model.get_state_for_audio_prompt(voice)
audio = model.generate_audio(state, text).detach().cpu().numpy().astype(np.float32).reshape(-1)
with wave.open(out, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(model.sample_rate)
    w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
print(f"{out}  ({len(audio) / model.sample_rate:.1f} s)")
EOF
