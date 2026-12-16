#!/usr/bin/env bash
# Create a new voice by blending the weights of two German Kokoro voices.
#
# Usage:  bash blend_voices.sh SHARE [VOICE_A VOICE_B] [--name NAME] [--keep]
#   SHARE     share of VOICE_A in percent (0-100), the rest is VOICE_B
#   VOICE_A/B martin or victoria (default: martin victoria), or a Hugging Face repo "owner/repo"
#   --name    name of the new voice (default e.g. martin60victoria40)
#   --keep    keep the conversion environment (~1.5 GB) and downloads for further blends
#
# Examples:
#   bash blend_voices.sh 50                    -> martin50victoria50
#   bash blend_voices.sh 70 victoria martin    -> victoria70martin30
#   bash blend_voices.sh 60 --name erzaehler   -> voice "erzaehler"
set -e

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

SHARE=""; A="martin"; B="victoria"; NAME=""; KEEP=0; POS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --name) NAME="$2"; shift 2 ;;
        --keep) KEEP=1; shift ;;
        -h|--help) usage 0 ;;
        *) POS+=("$1"); shift ;;
    esac
done
[ ${#POS[@]} -ge 1 ] || usage 0
SHARE="${POS[0]/,/.}"
[ ${#POS[@]} -ge 2 ] && A="${POS[1]}"
[ ${#POS[@]} -ge 3 ] && B="${POS[2]}"
[[ "$SHARE" =~ ^[0-9]+([.][0-9]+)?$ ]] && awk -v v="$SHARE" 'BEGIN{exit !(v>=0 && v<=100)}' \
    || { echo "Error: SHARE must be a number from 0 to 100."; exit 1; }

repo_for() {
    case "$1" in
        martin) echo "kikiri-tts/kikiri-german-martin" ;;
        victoria) echo "kikiri-tts/kikiri-german-victoria" ;;
        */*) echo "$1" ;;
        *) echo "Error: unknown voice '$1' (use martin, victoria or owner/repo)" >&2; exit 1 ;;
    esac
}
short() { basename "$1" | sed 's/^kikiri-german-//'; }
REPO_A=$(repo_for "$A"); REPO_B=$(repo_for "$B")
SA=$(short "$A"); SB=$(short "$B")
REST=$(awk -v v="$SHARE" 'BEGIN{printf "%g", 100-v}')
[ -n "$NAME" ] || NAME="${SA}${SHARE%.*}${SB}${REST%.*}"

TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KOKORO="$(dirname "$TOOLS")/kokoro"
ENV="$KOKORO/.export-venv"
WORK="$KOKORO/.export-work"

[ -x "$KOKORO/.venv/bin/python" ] || { echo "Error: ~/ebook2audio/tts-engine/kokoro is not set up. Run ~/ebook2audio/tts-engine/install_kokoro.sh first."; exit 1; }
echo "New voice '$NAME': $SHARE % $SA + $REST % $SB"

echo "== 1/4 Conversion environment ($ENV)"
[ -d "$ENV" ] || { echo "   PyTorch CPU + helpers, about 1.5 GB"; python3 -m venv "$ENV"; }
"$ENV/bin/pip" install -q -U pip
"$ENV/bin/pip" install -q torch --index-url https://download.pytorch.org/whl/cpu
"$ENV/bin/pip" install -q "transformers<5" huggingface_hub loguru onnx attrs numpy
"$ENV/bin/pip" install -q --no-deps --ignore-requires-python "kokoro==0.9.4"

echo "== 2/4 Download $REPO_A and $REPO_B"
FILES=$("$ENV/bin/python" - "$WORK" "$REPO_A" "$SA" "$REPO_B" "$SB" << 'PY'
import os, sys
from huggingface_hub import hf_hub_download, list_repo_files
work = sys.argv[1]
pairs = [(sys.argv[2], sys.argv[3]), (sys.argv[4], sys.argv[5])]
out = []
config = None
for repo, name in pairs:
    files = list_repo_files(repo)
    pths = [f for f in files if f.endswith(".pth") and "/" not in f]
    preferred = [f for f in pths if f == "model.pth"] or \
                [f for f in pths if "raw" not in f.lower() and "stage" not in f.lower()] or pths
    model = sorted(preferred)[-1] if preferred else None
    voices = [f for f in files if f.startswith("voices/") and f.endswith(".pt")]
    voice = f"voices/{name}.pt" if f"voices/{name}.pt" in voices else (voices[0] if voices else None)
    if not model or not voice:
        sys.exit(f"Could not find a .pth model and a voices/*.pt file in {repo}: {files}")
    print(f"   {repo}: {model}, {voice}", file=sys.stderr)
    target = os.path.join(work, repo.replace("/", "_"))
    if config is None and "config.json" in files:
        config = hf_hub_download(repo, "config.json", local_dir=target)
    out += [hf_hub_download(repo, model, local_dir=target), hf_hub_download(repo, voice, local_dir=target)]
if config is None:
    print("   config: hexgrad/Kokoro-82M (base model)", file=sys.stderr)
    config = hf_hub_download("hexgrad/Kokoro-82M", "config.json", local_dir=os.path.join(work, "base"))
print("\n".join([config] + out))
PY
)
mapfile -t P <<< "$FILES"

echo "== 3/4 Blend and convert to ONNX (a few minutes)"
"$ENV/bin/python" -W ignore "$TOOLS/blend_kokoro.py" --config "${P[0]}" \
    --model-a "${P[1]}" --voice-a "${P[2]}" --model-b "${P[3]}" --voice-b "${P[4]}" \
    --share "$SHARE" --name "$NAME" --outdir "$KOKORO" \
    2>&1 | grep -v -i -E "warn|_generic_rnn|symbolic_helper|_jit_pass|torch.tensor|rsqrt" || true
[ -s "$KOKORO/kokoro-$NAME.onnx" ] || { echo "Error: blending failed."; exit 1; }

echo "== 4/4 Test with your setup"
"$KOKORO/.venv/bin/python" - "$KOKORO" "$NAME" << 'PY'
import os, sys
import soundfile as sf
from kokoro_onnx import Kokoro
kokoro_dir, name = sys.argv[1:3]
k = Kokoro(os.path.join(kokoro_dir, f"kokoro-{name}.onnx"), os.path.join(kokoro_dir, f"voices-{name}.npz"))
samples, sr = k.create("Hallo, ich bin eine gemischte Stimme. So klinge ich, wenn ich ein Buch vorlese.",
                       voice=name, lang="de", speed=1.0)
out = f"/tmp/test_{name}.wav"
sf.write(out, samples, sr)
print(f"   OK: {out} ({len(samples) / sr:.1f} s)")
PY

if [ "$KEEP" = 0 ]; then
    rm -rf "$ENV" "$WORK"
    echo "   Conversion environment and downloads removed (use --keep to keep them for more blends)."
fi
echo
echo "Done. Listen:  play /tmp/test_$NAME.wav"
echo "Use it:        ebook2audio buch.epub -l de --engine kokoro -v $NAME"
echo "Remove it:     rm ~/ebook2audio/tts-engine/kokoro/kokoro-$NAME.onnx ~/ebook2audio/tts-engine/kokoro/voices-$NAME.npz"
