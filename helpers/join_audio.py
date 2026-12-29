#!/usr/bin/env python3
"""Join the chapter files of an audiobook into one M4B or one MP3 (with chapters).

usage: python3 join_audio.py <folder> [-f m4b|mp3] [--cover image.jpg]
Also called by ebook2audio --create-m4b / --join mp3. The result goes to
<folder>/komplett/<Author - Book>.m4b|.mp3, apart from the chapter files.
Parts of one chapter ("(Part 1)", "(Part 2)") become a single chapter mark.

M4B:
- the sound: AAC and M4A chapter files are copied without encoding again; MP3s are encoded to AAC
- the cover as title picture, made square with borders in the average colour of its edges
- the text as subtitle track (mov_text): from <folder>/original/ (synced with the original book) if
  it is there, else the subtitles next to the audio files
- the illustrations (from <folder>/original/*.figures.json) as metadata entries
  ----:audiobook:illustration-001, -002 ... each holding a UTF-8 JSON part
  {"start": s, "stop": s, "caption": "..."} (seconds from the start of the book) and the picture as JPEG
  (at most 1920 x 1080). Shown from 10 s before their place in the text until 30 s after it; if another
  illustration is still shown, a new one starts exactly at its place; a new one ends the one before;
  every illustration ends with its chapter.
- the level of each chapter (1 = top level of the book's contents, 2 = below it ...) as the metadata entry
  ----:audiobook:chapter-levels, a UTF-8 JSON list [{"chapter": 1, "title": "...", "start": s, "level": 1}, ...]
  (from <folder>/chapter-levels.json, written by ebook2audio; without that file no levels)
MP3: copied without encoding again, chapters as ID3 CHAP frames.
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from audio_files import audio_codec, audio_duration, audio_tags, find_audio  # noqa: E402

BEFORE, AFTER = 10.0, 30.0          # illustration shown from 10 s before its place until 30 s after it
PICTURE_SIZE = (1920, 1080)         # illustrations: at most this size, JPEG quality 85
LANGUAGE = {"de": "deu", "en": "eng"}


def ffmeta_escape(text):
    return re.sub(r"([=;#\\\n])", r"\\\1", text)


def safe_name(text):
    return re.sub(r'[\\/:*?"<>|]', "", text).strip()


def chapter_title(tags, path):
    title = tags.get("title") or os.path.splitext(os.path.basename(path))[0].split(" - ")[-1]
    return re.sub(r" \(Part \d+\)$", "", title)


def book_tags(path):
    """title, album, artist from the tags, else from the file name "<Book> - NNN - <Chapter>"."""
    tags = audio_tags(path)
    if "album" not in tags:
        parts = re.split(r" - \d{3,} - ", os.path.splitext(os.path.basename(path))[0], maxsplit=1)
        if len(parts) == 2:
            tags.setdefault("album", parts[0])
            tags.setdefault("title", parts[1])
    return tags


# ---------------------------------------------------------------- subtitles and illustrations

def to_seconds(stamp):
    h, m, rest = stamp.strip().split(":")
    sec, ms = rest.replace(".", ",").split(",")
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000


def stamp(seconds):
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def parse_srt(path):
    cues = []
    for block in re.split(r"\n\s*\n", open(path, encoding="utf-8-sig").read().strip()):
        lines = block.strip().splitlines()
        if len(lines) >= 3 and "-->" in lines[1]:
            start, end = lines[1].split("-->")
            number = int(lines[0]) if lines[0].strip().isdigit() else len(cues) + 1
            cues.append({"number": number, "start": to_seconds(start), "end": to_seconds(end),
                         "text": "\n".join(lines[2:])})
    return cues


def subtitle_file(path):
    """The SRT of a chapter file: synced with the original (original/) if there, else the TTS one."""
    folder, stem = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    for candidate in (os.path.join(folder, "original", stem + ".srt"), os.path.join(folder, stem + ".srt")):
        if os.path.isfile(candidate):
            return candidate
    return None


def illustration_times(places, chapter_start, chapter_end):
    """places: [(time of the place in the text, figure), ...] of one chapter -> [(start, stop, figure)].
    From BEFORE s before the place until AFTER s after it; if another illustration is still shown,
    the new one starts exactly at its place; a new one ends the one before; all end with the chapter."""
    shown = []
    for place, figure in sorted(places, key=lambda p: p[0]):
        start = max(chapter_start, place - BEFORE)
        if shown and shown[-1][1] > start:            # the one before is still shown
            start = max(chapter_start, place)
            shown[-1][1] = min(shown[-1][1], start)
        shown.append([start, min(chapter_end, place + AFTER), figure])
    return [(a, b, f) for a, b, f in shown if b > a]


def screen_jpeg(path):
    from PIL import Image
    picture = Image.open(path)
    picture = picture.convert("RGB")
    picture.thumbnail(PICTURE_SIZE)
    data = io.BytesIO()
    picture.save(data, "JPEG", quality=85)
    return data.getvalue()


def square_cover(path, out_path):
    """The cover with borders in the average colour of its edges, so that it is square."""
    from PIL import Image, ImageStat
    picture = Image.open(path).convert("RGB")
    w, h = picture.size
    side = max(w, h)
    edge = max(1, round(min(w, h) * 0.02))
    strips = ([picture.crop((0, 0, edge, h)), picture.crop((w - edge, 0, w, h))] if w < h else
              [picture.crop((0, 0, w, edge)), picture.crop((0, h - edge, w, h))])
    means = [ImageStat.Stat(s).mean for s in strips]
    colour = tuple(round(sum(m[i] for m in means) / len(means)) for i in range(3))
    square = Image.new("RGB", (side, side), colour)
    square.paste(picture, ((side - w) // 2, (side - h) // 2))
    square.save(out_path, "JPEG", quality=90)
    return out_path


# ---------------------------------------------------------------- joining

def join_audio(paths, out_dir, fmt="m4b", cover=None, bitrate=160, language=None, album=None, artist=None):
    """paths: chapter files (MP3, AAC or M4A) in reading order; album / artist: book title and author
    (else from the tags, plain AAC has none). Returns the path of the joined file."""
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found. Install it with: sudo apt install ffmpeg")
    if not paths:
        sys.exit("No audio files to join.")
    items = [{"path": p, "duration": audio_duration(p), "tags": book_tags(p)} for p in paths]
    first = items[0]["tags"]
    artist, album = artist or first.get("artist", ""), album or first.get("album", "")
    name = safe_name(f"{artist} - {album}" if artist and album else album or os.path.basename(out_dir.rstrip("/")))

    chapters, offset = [], 0.0
    for item in items:
        item["offset"] = offset
        title = chapter_title(item["tags"], item["path"])
        if chapters and chapters[-1]["title"] == title:
            chapters[-1]["end"] = offset + item["duration"]
        else:
            chapters.append({"title": title, "start": offset, "end": offset + item["duration"],
                             "level": chapter_level(item["path"])})
        item["chapter"] = len(chapters) - 1
        offset += item["duration"]

    if fmt == "mp3" and any(not p.lower().endswith(".mp3") for p in paths):
        sys.exit("Joining to MP3 needs MP3 chapter files (AAC and M4A: make an M4B)")
    codecs = {(c.get("codec_name"), c.get("sample_rate"), c.get("channels")) for c in map(audio_codec, paths)}
    copy = fmt == "mp3" or (all(p.lower().endswith((".aac", ".m4a")) for p in paths) and len(codecs) == 1)

    target_dir = os.path.join(out_dir, "komplett")
    os.makedirs(target_dir, exist_ok=True)
    out = os.path.join(target_dir, f"{name}.{fmt}")
    part = out + ".part"
    with tempfile.TemporaryDirectory() as tmp:
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w", encoding="utf-8") as f:
            for item in items:   # exact lengths: plain AAC files have none in their header
                f.write("file '" + os.path.abspath(item["path"]).replace("'", "'\\''") + "'\n"
                        f"duration {item['duration']:.6f}\n")
        meta = os.path.join(tmp, "metadata.txt")
        with open(meta, "w", encoding="utf-8") as f:
            f.write(";FFMETADATA1\n")
            for key, value in (("title", album or name), ("album", album), ("artist", artist),
                               ("album_artist", artist), ("genre", "Audiobook")):
                if value:
                    f.write(f"{key}={ffmeta_escape(value)}\n")
            for ch in chapters:
                f.write(f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={round(ch['start'] * 1000)}\n"
                        f"END={round(ch['end'] * 1000)}\ntitle={ffmeta_escape(ch['title'])}\n")
        command = ["ffmpeg", "-y", "-loglevel", "error", "-stats", "-f", "concat", "-safe", "0", "-i", listing,
                   "-i", meta]
        illustrations = []
        if fmt == "m4b":
            subtitles, sources = book_subtitles(items, chapters, os.path.join(tmp, "book.srt"))
            illustrations = book_illustrations(items, chapters)
            if subtitles:
                command += ["-i", subtitles]
            command += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1"]
            command += ["-c:a", "copy"] if copy else ["-c:a", "aac", "-b:a", f"{bitrate}k"]
            if copy and any(p.lower().endswith(".aac") for p in paths):
                command += ["-bsf:a", "aac_adtstoasc"]     # plain AAC (ADTS) -> MP4
            command += ["-metadata:s:a:0", f"language={LANGUAGE.get(language or '', 'und')}"]
            if subtitles:
                command += ["-map", "2:s", "-c:s", "mov_text", "-metadata:s:s:0",
                            f"language={LANGUAGE.get(language or '', 'und')}",
                            "-metadata:s:s:0", "title=" + ("Originaltext" if sources == "original" else "Text")]
            command += ["-movflags", "+faststart", "-f", "mp4", part]
        else:   # MP3: no re-encoding, chapters as ID3 CHAP frames
            command += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1", "-c:a", "copy",
                        "-id3v2_version", "3", "-f", "mp3", part]
        kind = "copied" if copy else f"encoded to AAC {bitrate} kbit/s"
        print(f"\nJoining {len(items)} file(s) -> {os.path.basename(out)} ({offset / 3600:.1f} h, "
              f"{len(chapters)} chapters, sound {kind})")
        if subprocess.run(command).returncode != 0:
            if os.path.exists(part):
                os.remove(part)
            sys.exit("ffmpeg failed")
        if fmt == "m4b":
            add_pictures(part, cover, illustrations, tmp)
            if all(ch["level"] for ch in chapters):
                add_levels(part, chapters)
                print(f"  chapter levels: {', '.join(f'{n} x level {l}' for l, n in sorted(count_levels(chapters).items()))}")
            if subtitles:
                print(f"  subtitles: {'original text' if sources == 'original' else 'TTS text'} (mov_text)")
            print(f"  illustrations: {len(illustrations)}" + (", cover: square" if cover else ", no cover"))
    os.replace(part, out)
    print(f"  saved: {out} ({os.path.getsize(out) / 1e6:.0f} MB)")
    return out


def book_subtitles(items, chapters, out_path):
    """All chapter SRTs shifted to the book's time line, as one SRT. Returns (path or None, source)."""
    lines, number, sources = [], 0, set()
    for item in items:
        srt = subtitle_file(item["path"])
        if not srt:
            continue
        sources.add("original" if os.path.basename(os.path.dirname(srt)) == "original" else "tts")
        for cue in parse_srt(srt):
            number += 1
            lines.append(f"{number}\n{stamp(item['offset'] + cue['start'])} --> "
                         f"{stamp(item['offset'] + cue['end'])}\n{cue['text']}\n")
    if not lines:
        return None, None
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path, ("original" if sources == {"original"} else "tts")


def book_illustrations(items, chapters):
    """[(start, stop, caption, picture path)] for the whole book, from original/*.figures.json."""
    places = {}
    for item in items:
        folder, stem = os.path.dirname(item["path"]), os.path.splitext(os.path.basename(item["path"]))[0]
        srt_dir = os.path.join(folder, "original")
        figure_file = os.path.join(srt_dir, stem + ".figures.json")
        srt = os.path.join(srt_dir, stem + ".srt")
        if not (os.path.isfile(figure_file) and os.path.isfile(srt)):
            continue
        end_of = {cue["number"]: cue["end"] for cue in parse_srt(srt)}
        for figure in json.load(open(figure_file, encoding="utf-8")):
            path = os.path.join(srt_dir, figure["image"])
            if figure.get("after_cue") in end_of and os.path.isfile(path):
                place = item["offset"] + end_of[figure["after_cue"]]
                places.setdefault(item["chapter"], []).append((place, dict(figure, path=path)))
    result = []
    for index, chapter_places in sorted(places.items()):
        chapter = chapters[index]
        for start, stop, figure in illustration_times(chapter_places, chapter["start"], chapter["end"]):
            result.append((start, stop, figure.get("caption") or "", figure["path"]))
    return result


_levels = {}


def chapter_level(path):
    """Level of a chapter file from <folder>/chapter-levels.json (None if the file is not there)."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder not in _levels:
        try:
            with open(os.path.join(folder, "chapter-levels.json"), encoding="utf-8") as f:
                _levels[folder] = {e["file"]: e["level"] for e in json.load(f)}
        except (OSError, ValueError, KeyError):
            _levels[folder] = {}
    return _levels[folder].get(os.path.basename(path))


def count_levels(chapters):
    counts = {}
    for ch in chapters:
        counts[ch["level"]] = counts.get(ch["level"], 0) + 1
    return counts


def add_levels(path, chapters):
    """The chapter levels as metadata entry ----:audiobook:chapter-levels (JSON list)."""
    from mutagen.mp4 import MP4, MP4FreeForm, AtomDataType
    info = json.dumps([{"chapter": n, "title": ch["title"], "start": round(ch["start"], 3), "level": ch["level"]}
                       for n, ch in enumerate(chapters, 1)], ensure_ascii=False)
    m4b = MP4(path)
    m4b["----:audiobook:chapter-levels"] = [MP4FreeForm(info.encode("utf-8"), dataformat=AtomDataType.UTF8)]
    m4b.save()


def add_pictures(path, cover, illustrations, tmp):
    """Cover (square) and the illustrations as metadata entries of the M4B."""
    from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm, AtomDataType
    m4b = MP4(path)
    if cover:
        square = square_cover(cover, os.path.join(tmp, "cover.jpg"))
        m4b["covr"] = [MP4Cover(open(square, "rb").read(), imageformat=MP4Cover.FORMAT_JPEG)]
    for n, (start, stop, caption, picture) in enumerate(illustrations, 1):
        info = json.dumps({"start": round(start, 3), "stop": round(stop, 3), "caption": caption}, ensure_ascii=False)
        m4b[f"----:audiobook:illustration-{n:03d}"] = [
            MP4FreeForm(info.encode("utf-8"), dataformat=AtomDataType.UTF8),
            MP4FreeForm(screen_jpeg(picture), dataformat=AtomDataType.JPEG)]
    m4b.save()


def main():
    parser = argparse.ArgumentParser(prog="join_audio",
                                     description="Join the chapter files (MP3, AAC, M4A) in a folder into one M4B "
                                                 "(chapters, cover, subtitles, illustrations) or one MP3 with chapters.")
    parser.add_argument("folder", help="audiobook folder with the chapter files (made by ebook2audio)")
    parser.add_argument("-f", "--format", choices=["m4b", "mp3"], default="m4b", help="default: m4b")
    parser.add_argument("--cover", help="cover image for the M4B (JPEG or PNG)")
    parser.add_argument("-l", "--language", choices=["de", "en"], help="language of the subtitle track")
    args = parser.parse_args()
    paths = find_audio(args.folder)
    if args.format == "mp3":
        paths = [p for p in paths if p.lower().endswith(".mp3")]
    join_audio(paths, args.folder, args.format, args.cover, language=args.language)


if __name__ == "__main__":
    main()
