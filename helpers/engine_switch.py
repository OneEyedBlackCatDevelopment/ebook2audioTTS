"""Restart a script with the Python environment of the chosen TTS engine (no third-party imports here).

ebook2audio.py and ebook2video.py call switch() first, so `python3 ebook2audio.py ...` works too:
the script continues in ~/ebook2audio/tts-engine/<engine>/.venv, where all packages are installed.
"""
import os
import sys

FOLDERS = {"pocket": "pocket-tts", "kokoro": "kokoro"}
NEW_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tts-engine")
OLD_DIR = os.path.expanduser("~/tts-engine")


def engine_dir():
    """TTS_ENGINE_DIR if set, else ~/ebook2audio/tts-engine; the old ~/ebook2audio/tts-engine only while
    no engine is installed in the new folder yet."""
    if os.environ.get("TTS_ENGINE_DIR"):
        return os.environ["TTS_ENGINE_DIR"]
    installed = lambda d: any(os.path.isfile(os.path.join(d, f, ".venv", "bin", "python")) for f in FOLDERS.values())
    if not installed(NEW_DIR) and installed(OLD_DIR):
        return OLD_DIR
    return NEW_DIR


ENGINE_DIR = engine_dir()


def engine_from_argv(argv):
    for i, arg in enumerate(argv):
        if arg in ("-e", "--engine") and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--engine="):
            return arg.split("=", 1)[1]
    return "pocket"


def switch(script):
    if len(sys.argv) == 1 or "-h" in sys.argv or "--help" in sys.argv:
        return                                   # help works with any Python
    engine = engine_from_argv(sys.argv[1:])
    if engine not in FOLDERS:
        return                                   # argparse reports the wrong value
    venv = os.path.join(ENGINE_DIR, FOLDERS[engine], ".venv")
    python = os.path.join(venv, "bin", "python")
    if os.path.realpath(sys.prefix) == os.path.realpath(venv):
        return                                   # already in the engine's environment
    if not os.path.isfile(python):
        sys.exit(f"Engine '{engine}' is not installed. Install it with:\n"
                 f"  bash ~/ebook2audio/tts-engine/install_{engine}.sh\n"
                 f"  bash ~/ebook2audio/install_ebook2audio.sh")
    sys.stdout.flush()
    os.execv(python, [python, os.path.abspath(script)] + sys.argv[1:])
