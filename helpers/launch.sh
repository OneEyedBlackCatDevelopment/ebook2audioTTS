#!/usr/bin/env bash
# Starts ebook2audio.py / ebook2video.py with the Python of the chosen engine (--engine, default pocket).
# Used by the commands ebook2audio and ebook2video (see install_ebook2audio.sh).
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENGINES="${TTS_ENGINE_DIR:-$HERE/tts-engine}"
# the old ~/ebook2audio/tts-engine is used only while no engine is installed in the new folder
if [ -z "$TTS_ENGINE_DIR" ] && ! ls "$ENGINES"/*/.venv/bin/python > /dev/null 2>&1 \
   && ls "$HOME"/tts-engine/*/.venv/bin/python > /dev/null 2>&1; then
    ENGINES="$HOME/tts-engine"
fi
script="$1"; shift
engine=pocket
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    case "${args[i]}" in
        -e|--engine) engine="${args[i + 1]}" ;;
        --engine=*) engine="${args[i]#*=}" ;;
    esac
done
case "$engine" in
    pocket) folder=pocket-tts ;;
    kokoro) folder=kokoro ;;
    *) echo "Unknown engine '$engine' (pocket or kokoro)"; exit 2 ;;
esac
python="$ENGINES/$folder/.venv/bin/python"
if [ ! -x "$python" ]; then
    echo "Engine '$engine' is not installed. Install it with:"
    echo "  bash ~/ebook2audio/tts-engine/install_$engine.sh"
    echo "  bash ~/ebook2audio/install_ebook2audio.sh"
    exit 1
fi
exec "$python" "$HERE/$script" "$@"
