#!/usr/bin/env bash
# Installs the Pocket TTS engine (Kyutai, CPU) into ~/ebook2audio/tts-engine/pocket-tts (Ubuntu / WSL).
# The built-in voices (juergen, alba, caro_davy, ...) need no login.
# Afterwards run ~/ebook2audio/install_ebook2audio.sh (again), so ebook2audio can use this engine.
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/pocket-tts"
PY="$DIR/.venv/bin/python"

echo "== 1/4 System packages"
sudo apt-get -o Acquire::ForceIPv4=true update
sudo apt-get -o Acquire::ForceIPv4=true install -y curl

echo "== 2/4 uv (Python installer)"
if ! command -v uv > /dev/null; then
    [ -f ~/.local/bin/env ] && source ~/.local/bin/env
fi
if ! command -v uv > /dev/null; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    source ~/.local/bin/env
fi

echo "== 3/4 Python environment with Pocket TTS ($DIR/.venv)"
mkdir -p "$DIR"
[ -x "$PY" ] || uv venv --python 3.12 "$DIR/.venv"
uv pip install --python "$PY" torch --index-url https://download.pytorch.org/whl/cpu
uv pip install --python "$PY" "pocket-tts[audio]"
"$PY" -c "import pocket_tts" && echo "  Pocket TTS OK"

echo "== 4/4 German model (main language, downloaded now)"
"$PY" -c "from pocket_tts import TTSModel; TTSModel.load_model(language='german')" && echo "  German model OK"

echo
echo "Pocket TTS is installed in $DIR (German model ready; other languages are downloaded on first use)."
[ -n "$EBOOK2AUDIO_INSTALL" ] || echo "Next: bash ~/ebook2audio/install_ebook2audio.sh"
