"""The audio files of an audiobook folder: MP3, AAC or M4A (ebook2audio --format).

Used by join_audio, video_frames, make_videos: find the chapter files, read their tags and their
exact length. Plain AAC (ADTS) files have no tags; title and book then come from the file name.
"""
import glob
import json
import os
import subprocess

AUDIO_EXTS = (".mp3", ".aac", ".m4a")


def find_audio(folder, testrun=False):
    """The chapter files in a folder, sorted by name (testrun: only "TESTRUN - " files, None: all).
    If one chapter exists in several formats
    (e.g. after a run with another --format), the newest file is taken."""
    newest = {}
    for ext in AUDIO_EXTS:
        for path in glob.glob(os.path.join(glob.escape(folder), "*" + ext)):
            if testrun is not None and os.path.basename(path).startswith("TESTRUN - ") != testrun:
                continue
            stem = os.path.splitext(path)[0]
            if stem not in newest or os.path.getmtime(path) > os.path.getmtime(newest[stem]):
                newest[stem] = path
    return [newest[stem] for stem in sorted(newest)]


def audio_tags(path):
    """title, album, artist from the file's tags ({} for plain AAC or unreadable tags)."""
    try:
        import mutagen
        tags = mutagen.File(path, easy=True)
    except Exception:
        return {}
    if not tags or not tags.tags:
        return {}
    return {key: tags[key][0] for key in ("title", "album", "artist") if key in tags and tags[key]}


def audio_codec(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "stream=codec_name,sample_rate,channels", "-of", "json", path],
                         capture_output=True, text=True)
    streams = json.loads(out.stdout or "{}").get("streams") or [{}]
    return streams[0]


def audio_duration(path):
    """Length in seconds. Plain AAC has no length in its header (ffprobe only estimates it), so its
    packets are counted: every AAC packet holds 1024 samples."""
    if path.lower().endswith(".aac"):
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-count_packets",
                              "-show_entries", "stream=nb_read_packets,sample_rate", "-of", "json", path],
                             capture_output=True, text=True)
        stream = json.loads(out.stdout)["streams"][0]
        return int(stream["nb_read_packets"]) * 1024 / int(stream["sample_rate"])
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=noprint_wrappers=1:nokey=1", path], capture_output=True, text=True)
    return float(out.stdout.strip())
