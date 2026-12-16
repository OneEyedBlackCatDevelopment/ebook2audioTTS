#!/usr/bin/env bash
# Download a German Kokoro voice (PyTorch) from Hugging Face and convert it to ONNX,
# so ebook2audio can use it (installed into ~/ebook2audio/tts-engine/kokoro).
#
# Usage:  bash add_german_voice.sh                                   -> Victoria (female)
#         bash add_german_voice.sh Thorsten-Voice/Kokoro thorsten    -> any other repo + voice name
#         add --keep to keep the conversion environment (~1.5 GB) for further voices
set -e

REPO="kikiri-tts/kikiri-german-victoria"
NAME="victoria"
KEEP=0
ARGS=()
for a in "$@"; do
    if [ "$a" = "--keep" ]; then KEEP=1; else ARGS+=("$a"); fi
done
[ ${#ARGS[@]} -ge 1 ] && REPO="${ARGS[0]}"
[ ${#ARGS[@]} -ge 2 ] && NAME="${ARGS[1]}"

TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KOKORO="$(dirname "$TOOLS")/kokoro"
ENV="$KOKORO/.export-venv"
WORK="$KOKORO/.export-work/$NAME"

[ -x "$KOKORO/.venv/bin/python" ] || { echo "Error: ~/ebook2audio/tts-engine/kokoro is not set up. Run ~/ebook2audio/tts-engine/install_kokoro.sh first."; exit 1; }
if [ -s "$KOKORO/kokoro-$NAME.onnx" ] && [ -s "$KOKORO/voices-$NAME.npz" ]; then
    echo "Voice '$NAME' is already installed (kokoro-$NAME.onnx, voices-$NAME.npz). Delete both files to rebuild."
    exit 0
fi

echo "== 1/4 Conversion environment ($ENV)"
echo "   PyTorch CPU + helpers, about 1.5 GB, only needed for the conversion."
[ -d "$ENV" ] || python3 -m venv "$ENV"
"$ENV/bin/pip" install -q -U pip
"$ENV/bin/pip" install -q torch --index-url https://download.pytorch.org/whl/cpu
"$ENV/bin/pip" install -q "transformers<5" huggingface_hub loguru onnx attrs numpy
"$ENV/bin/pip" install -q --no-deps --ignore-requires-python "kokoro==0.9.4"

echo "== 2/4 Download $REPO"
mkdir -p "$WORK"
FILES=$("$ENV/bin/python" - "$REPO" "$NAME" "$WORK" << 'PY'
import os, sys
from huggingface_hub import hf_hub_download, list_repo_files
repo, name, work = sys.argv[1:4]
files = list_repo_files(repo)

# model: top-level .pth, preferring model.pth, then files without "raw"/"stage" (training checkpoints)
pths = [f for f in files if f.endswith(".pth") and "/" not in f]
preferred = [f for f in pths if f == "model.pth"] or \
            [f for f in pths if "raw" not in f.lower() and "stage" not in f.lower()] or pths
model = sorted(preferred)[-1] if preferred else None
voices = [f for f in files if f.startswith("voices/") and f.endswith(".pt")]
voice = f"voices/{name}.pt" if f"voices/{name}.pt" in voices else (voices[0] if voices else None)
if not model or not voice:
    sys.exit(f"Could not find a .pth model and a voices/*.pt file in {repo}: {files}")

print(f"   model: {model}\n   voice: {voice}", file=sys.stderr)
if "config.json" in files:
    config = hf_hub_download(repo, "config.json", local_dir=work)
else:  # same architecture as the base model
    print("   config: hexgrad/Kokoro-82M (base model)", file=sys.stderr)
    config = hf_hub_download("hexgrad/Kokoro-82M", "config.json", local_dir=work)
print(config)
print(hf_hub_download(repo, model, local_dir=work))
print(hf_hub_download(repo, voice, local_dir=work))
PY
)
mapfile -t P <<< "$FILES"

echo "== 3/4 Convert to ONNX (a few minutes)"
"$ENV/bin/python" -W ignore "$TOOLS/export_kokoro_onnx.py" \
    --config "${P[0]}" --model "${P[1]}" --voice "${P[2]}" --name "$NAME" --outdir "$KOKORO" \
    2>&1 | grep -v -i -E "warn|_generic_rnn|symbolic_helper|_jit_pass|torch.tensor|rsqrt" || true
[ -s "$KOKORO/kokoro-$NAME.onnx" ] || { echo "Error: conversion failed."; exit 1; }

echo "== 4/4 Test with your setup"
"$KOKORO/.venv/bin/python" - "$KOKORO" "$NAME" << 'PY'
import os, sys
import soundfile as sf
from kokoro_onnx import Kokoro
kokoro_dir, name = sys.argv[1:3]
k = Kokoro(os.path.join(kokoro_dir, f"kokoro-{name}.onnx"), os.path.join(kokoro_dir, f"voices-{name}.npz"))
samples, sr = k.create(f"Hallo, ich bin {name.capitalize()}. So klinge ich, wenn ich ein Buch vorlese.",
                       voice=name, lang="de", speed=1.0)
out = f"/tmp/test_{name}.wav"
sf.write(out, samples, sr)
print(f"   OK: {out} ({len(samples) / sr:.1f} s)")
PY

rm -rf "$KOKORO/.export-work"
if [ "$KEEP" = 0 ]; then
    rm -rf "$ENV"
    echo "   Conversion environment removed (use --keep to keep it)."
fi
echo
echo "Done. Listen:  play /tmp/test_$NAME.wav"
echo "Use it:        ebook2audio buch.epub -l de --engine kokoro   (martin text, victoria headings)"
