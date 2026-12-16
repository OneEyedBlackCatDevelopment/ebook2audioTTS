#!/usr/bin/env bash
# Removes the old engine folder ~/tts-engine after the move to ~/ebook2audio/tts-engine.
#   bash cleanup_old_paths.sh          check, copy Kokoro models and voices, ask, then delete
#   bash cleanup_old_paths.sh --yes    delete without asking
#   bash cleanup_old_paths.sh --force  delete even if an engine is not installed in the new folder yet
#
# 1. Kokoro models and voices (kokoro-*.onnx, voices-*.npz, voices-v1.0.bin) are copied into the new
#    folder first, so install_kokoro.sh does not download or convert them again.
# 2. Every engine installed in the old folder must also be installed in the new one
#    (Python environments cannot be moved, they are installed again).
# 3. ~/tts-engine is deleted. Old ~/.bashrc entries are replaced by install_ebook2audio.sh.
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OLD="$HOME/tts-engine"
NEW="$HERE/tts-engine"
YES=0
FORCE=0
for a in "$@"; do
    case "$a" in
        --yes) YES=1 ;;
        --force) FORCE=1 ;;
        *) echo "Unknown option: $a"; exit 1 ;;
    esac
done

if [ ! -e "$OLD" ]; then
    echo "Nothing to do: $OLD does not exist."
    exit 0
fi
if [ "$(realpath "$OLD")" = "$(realpath "$NEW")" ]; then
    echo "Error: $OLD is the new engine folder itself (link?). Nothing deleted."
    exit 1
fi
[ -d "$NEW" ] || { echo "Error: new engine folder $NEW not found. Unpack the new zip first."; exit 1; }

echo "== 1/3 Kokoro models and voices -> $NEW/kokoro"
copied=0
if [ -d "$OLD/kokoro" ]; then
    mkdir -p "$NEW/kokoro"
    for f in "$OLD"/kokoro/kokoro-*.onnx "$OLD"/kokoro/voices-*.npz "$OLD"/kokoro/voices-v1.0.bin; do
        [ -s "$f" ] || continue
        if [ -s "$NEW/kokoro/$(basename "$f")" ]; then
            echo "  already there: $(basename "$f")"
        else
            cp -p "$f" "$NEW/kokoro/" && echo "  copied: $(basename "$f")" && copied=1
        fi
    done
fi
[ -d "$OLD/kokoro" ] || echo "  no Kokoro in the old folder"

echo "== 2/3 Engines in the new folder"
missing=()
for engine in pocket-tts kokoro; do
    old_ok=0; new_ok=0
    [ -x "$OLD/$engine/.venv/bin/python" ] && old_ok=1
    [ -x "$NEW/$engine/.venv/bin/python" ] && new_ok=1
    if [ $new_ok = 1 ]; then
        echo "  $engine: installed"
    elif [ $old_ok = 1 ]; then
        echo "  $engine: only in the old folder"
        missing+=("$engine")
    else
        echo "  $engine: not installed (not needed)"
    fi
done
if [ ${#missing[@]} -gt 0 ] && [ $FORCE = 0 ]; then
    echo
    echo "Install first, then run this script again:"
    for engine in "${missing[@]}"; do
        if [ "$engine" = kokoro ]; then
            echo "  bash $NEW/install_kokoro.sh --german   (models copied above are not downloaded again)"
        fi
    done
    echo "  bash $HERE/install_ebook2audio.sh   (installs Pocket TTS too)"
    echo "Nothing deleted. (--force deletes anyway; the engines above then have to be installed again.)"
    exit 1
fi

echo "== 3/3 Delete $OLD"
du -sh "$OLD" 2>/dev/null | awk '{print "  size: " $1}'
if [ $YES = 0 ]; then
    read -r -p "  Delete $OLD completely? [y/N] " answer
    case "$answer" in
        y|Y|j|J|yes|ja) ;;
        *) echo "  Nothing deleted."; exit 0 ;;
    esac
fi
rm -rf "$OLD"
echo "  deleted: $OLD"
echo
echo "Done. Engines: $NEW"
grep -q "tts-engine" ~/.bashrc 2>/dev/null && echo "Note: ~/.bashrc still mentions tts-engine; run bash $HERE/install_ebook2audio.sh once." || true
