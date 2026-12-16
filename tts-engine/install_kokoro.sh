#!/usr/bin/env bash
# Installs the Kokoro TTS engine into ~/ebook2audio/tts-engine/kokoro (Ubuntu / WSL).
#   bash install_kokoro.sh            English voices
#   bash install_kokoro.sh --german   also the German voices martin and victoria
#                                     (victoria is converted once, needs ~1.5 GB temporarily)
# Afterwards run ~/ebook2audio/install_ebook2audio.sh (again), so ebook2audio can use this engine.
set -e
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIR="$SRC/kokoro"
GERMAN=0
for a in "$@"; do
    case "$a" in
        --german) GERMAN=1 ;;
        *) echo "Unknown option: $a"; exit 1 ;;
    esac
done

KOKORO_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
MARTIN_URL="https://huggingface.co/Godelaune/Kokoro-82M-ONNX-German-Martin/resolve/main"

download() {
    if [ -s "$2" ]; then echo "  already there: $(basename "$2")"; return; fi
    echo "  downloading: $(basename "$2")"
    wget -q --show-progress -O "$2.part" "$1"
    mv "$2.part" "$2"
}

echo "== 1/4 System packages"
sudo apt-get -o Acquire::ForceIPv4=true update
sudo apt-get -o Acquire::ForceIPv4=true install -y python3-venv python3-pip wget

echo "== 2/4 Python environment ($DIR/.venv)"
mkdir -p "$DIR"
[ -x "$DIR/.venv/bin/python" ] || python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q -U pip
"$DIR/.venv/bin/pip" install -q kokoro-onnx soundfile numpy

echo "== 3/4 Models"
download "$KOKORO_URL/kokoro-v1.0.onnx" "$DIR/kokoro-v1.0.onnx"
download "$KOKORO_URL/voices-v1.0.bin" "$DIR/voices-v1.0.bin"
if [ "$GERMAN" = 1 ]; then
    download "$MARTIN_URL/kokoro-martin.onnx" "$DIR/kokoro-martin.onnx"
    download "$MARTIN_URL/voices-martin.npz" "$DIR/voices-martin.npz"
fi

echo "== 4/4 German voice victoria"
if [ "$GERMAN" = 1 ]; then
    bash "$SRC/tools/add_german_voice.sh"
else
    echo "  skipped (bash install_kokoro.sh --german adds martin and victoria)"
fi

echo
echo "Kokoro is installed in $DIR."
echo "Next: bash ~/ebook2audio/install_ebook2audio.sh"
