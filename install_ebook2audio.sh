#!/usr/bin/env bash
# Sets up ebook2audio / ebook2video for the engines installed in ~/ebook2audio/tts-engine.
# Installs Pocket TTS (default engine) if it is missing. Kokoro is optional:
# after bash tts-engine/install_kokoro.sh run this script again.
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENGINES="$HERE/tts-engine"
PACKAGES="numpy ebooklib beautifulsoup4 lxml lameenc mutagen num2words pillow google-api-python-client google-auth-oauthlib wordfreq pyewts pypinyin indic-transliteration cmudict"

if [ ! -x "$ENGINES/pocket-tts/.venv/bin/python" ]; then
    echo "== 0/4 Pocket TTS (default engine) is not installed yet"
    EBOOK2AUDIO_INSTALL=1 bash "$ENGINES/install_pocket.sh"
fi

echo "== 1/4 System packages (ffmpeg for the videos, fonts EB Garamond + Lato for the video images)"
sudo apt-get -o Acquire::ForceIPv4=true update
sudo apt-get -o Acquire::ForceIPv4=true install -y ffmpeg fonts-dejavu-core fonts-ebgaramond fonts-lato

echo "== 2/4 Packages in the engine environments"
[ -f ~/.local/bin/env ] && source ~/.local/bin/env
found=0
for engine in pocket-tts kokoro; do
    python="$ENGINES/$engine/.venv/bin/python"
    if [ ! -x "$python" ]; then
        echo "  $engine: not installed (bash ~/ebook2audio/tts-engine/install_${engine%-tts}.sh)"
        continue
    fi
    found=1
    echo "  $engine:"
    if "$python" -m pip --version > /dev/null 2>&1; then
        "$python" -m pip install -q $PACKAGES
    else
        uv pip install --python "$python" $PACKAGES
    fi
done
if [ $found = 0 ]; then
    echo "Error: no engine installed (Pocket TTS installation failed?)."
    exit 1
fi

echo "== 3/4 Folders"
mkdir -p "$HERE/output" "$HERE/youtube"
chmod +x "$HERE/helpers/launch.sh"
echo "  output:  $HERE/output"
echo "  youtube: $HERE/youtube (put client_secret.json here for --upload)"

echo "== 4/4 Commands ebook2audio, ebook2video, play in ~/.bashrc"
touch ~/.bashrc
# the old ~/kokoro commands point to a folder that no longer exists
sed -i -e '/# >>> kokoro >>>/,/# <<< kokoro <<</d' -e '/# >>> ebook2audio >>>/,/# <<< ebook2audio <<</d' ~/.bashrc
cat >> ~/.bashrc << BASHRC
# >>> ebook2audio >>>
alias ebook2audio='bash $HERE/helpers/launch.sh ebook2audio.py'
alias ebook2video='bash $HERE/helpers/launch.sh ebook2video.py'
play() {
  local f rc stop=0
  trap 'stop=1' INT
  for f in "\$@"; do
    [ -f "\$f" ] || { echo "not found: \$f"; continue; }
    echo "Playing: \$f"
    ffplay -nodisp -autoexit -loglevel error "\$f" < /dev/null
    rc=\$?
    if [ "\$stop" -eq 1 ] || [ "\$rc" -eq 123 ] || [ "\$rc" -ge 128 ]; then
      echo " stopped"; break
    fi
  done
  trap - INT
}
# <<< ebook2audio <<<
BASHRC

echo
echo "Done. Now run:  source ~/.bashrc"
echo "Then:           ebook2audio buch.epub -l de --dry-run"
