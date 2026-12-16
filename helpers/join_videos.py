#!/usr/bin/env python3
"""Join all chapter videos of an audiobook into one long video with subtitles and chapters.

Takes <folder>/Videos/ (made by make_videos) and writes to <folder>/finalvideo/:
  <Author - Book>.mp4        all videos joined (no re-encoding), subtitle track, chapter marks
  <Author - Book>.<lang>.srt all subtitles with shifted times, for the YouTube upload
  kapitel.txt                chapter list for the YouTube description
Parts of one chapter ("(Part 1)", "(Part 2)") become a single chapter.
A book longer than --max-hours (default 10) becomes several videos of about equal length, cut only
between chapters: "<Author - Book> - Teil 1" (English: "Part 1") with its own SRT and "kapitel - Teil 1.txt".
With --per-chapter every chapter becomes its own video (+ SRT) instead, e.g. for story collections.
"""
import argparse
import glob
import math
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

LANGUAGES = {"de": "ger", "en": "eng"}
MIN_CHAPTER = 10.0  # YouTube: chapters must be at least 10 seconds long


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags",
                          "-of", "json", path], capture_output=True, text=True)
    fmt = json.loads(out.stdout)["format"]
    tags = {k.lower(): v for k, v in fmt.get("tags", {}).items()}
    return float(fmt["duration"]), tags


def srt_time(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def parse_time(stamp):
    h, m, rest = stamp.strip().split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def read_srt(path):
    """Cues as (start, end, [text lines])."""
    cues = []
    for block in re.split(r"\n\s*\n", open(path, encoding="utf-8-sig").read().strip()):
        lines = block.strip().splitlines()
        if len(lines) >= 3 and "-->" in lines[1]:
            start, end = (parse_time(t) for t in lines[1].split("-->"))
            cues.append((start, end, lines[2:]))
    return cues


def chapter_title(tags, stem):
    title = tags.get("title") or stem.split(" - ")[-1]
    title = re.sub(r"^TESTRUN - ", "", title)
    return re.sub(r" \(Part \d+\)$", "", title)


def youtube_time(seconds, long_video):
    s = int(seconds)
    if long_video:
        return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"
    return f"{s // 60:02d}:{s % 60:02d}"


def ffmeta_escape(text):
    return re.sub(r"([=;#\\\n])", r"\\\1", text)


def safe_name(text):
    return re.sub(r'[\\/:*?"<>|]', "", text).strip()


def group_chapters(items):
    """Consecutive files with the same chapter title (its parts) form one chapter."""
    groups = []
    for item in items:
        title = chapter_title(item["tags"], item["stem"])
        if not groups or groups[-1]["title"] != title:
            groups.append({"title": title, "items": []})
        groups[-1]["items"].append(item)
    return groups


def select_chapters(groups, selection):
    """-c: chapter numbers ("2", "2-5", "1,4") or part of a chapter name; keeps the original numbers."""
    numbered = list(enumerate(groups, 1))
    if not selection:
        return numbered
    if re.fullmatch(r"[\d,\- ]+", selection):
        wanted = set()
        for part in selection.replace(" ", "").split(","):
            low, _, high = part.partition("-")
            if low:
                wanted.update(range(int(low), int(high or low) + 1))
        return [(n, g) for n, g in numbered if n in wanted]
    return [(n, g) for n, g in numbered if selection.lower() in g["title"].lower()]


def join(items, name, out_dir, language, tags, chapters=None):
    """Join the items into <name>.mp4 + <name>.<language>.srt; chapters become chapter marks."""
    offset, subtitles = 0.0, []
    for item in items:
        if item["srt"]:
            for start, end, text in read_srt(item["srt"]):
                subtitles.append((start + offset, end + offset, text))
        offset += item["duration"]

    srt_out = os.path.join(out_dir, f"{name}.{language}.srt")
    with open(srt_out, "w", encoding="utf-8") as f:
        for n, (start, end, text) in enumerate(subtitles, 1):
            f.write(f"{n}\n{srt_time(start)} --> {srt_time(end)}\n" + "\n".join(text) + "\n\n")

    with tempfile.TemporaryDirectory() as tmp:
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w", encoding="utf-8") as f:
            for item in items:
                f.write("file '" + os.path.abspath(item["path"]).replace("'", "'\\''") + "'\n")
        meta = os.path.join(tmp, "metadata.txt")
        with open(meta, "w", encoding="utf-8") as f:
            f.write(";FFMETADATA1\n")
            for key, value in tags.items():
                if value:
                    f.write(f"{key}={ffmeta_escape(value)}\n")
            for chapter in chapters or []:
                f.write(f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={round(chapter['start'] * 1000)}\n"
                        f"END={round(chapter['end'] * 1000)}\ntitle={ffmeta_escape(chapter['title'])}\n")
        out = os.path.join(out_dir, f"{name}.mp4")
        part = os.path.join(out_dir, f"{name}.part.mp4")
        lang = LANGUAGES[language]
        command = [
            "ffmpeg", "-y", "-loglevel", "error", "-stats",
            "-f", "concat", "-safe", "0", "-i", listing, "-i", srt_out, "-i", meta,
            "-map", "0:v", "-map", "0:a", "-map", "1:s", "-map_metadata", "2", "-map_chapters", "2",
            "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
            "-metadata:s:a:0", f"language={lang}", "-metadata:s:s:0", f"language={lang}",
            "-movflags", "+faststart", part,
        ]
        print(f"Joining {len(items)} video(s) -> {name}.mp4 ({youtube_time(offset, True)})")
        if subprocess.run(command).returncode != 0:
            if os.path.exists(part):
                os.remove(part)
            sys.exit("ffmpeg failed")
        os.replace(part, out)
    print(f"  Video:     {out} ({os.path.getsize(out) / 1e6:.1f} MB)")
    print(f"  Subtitles: {srt_out}")
    return offset


def split_parts(groups_with_length, max_seconds):
    """Cut the chapter list into ceil(total / max) parts of about equal length, only between chapters.
    groups_with_length: [(chapter, seconds)]; returns a list of lists of chapters."""
    total = sum(length for _, length in groups_with_length)
    count = min(len(groups_with_length), math.ceil(total / max_seconds)) if total > max_seconds else 1
    if count <= 1:
        return [[g for g, _ in groups_with_length]]
    ends, offset = [], 0.0
    for _, length in groups_with_length:
        offset += length
        ends.append(offset)
    cuts, previous = [], 0
    for k in range(1, count):
        target = total * k / count
        # chapter end closest to the target, at least one chapter per part
        low, high = previous + 1, len(ends) - (count - k)
        best = min(range(low, high + 1), key=lambda i: abs(ends[i - 1] - target))
        cuts.append(best)
        previous = best
    bounds = [0] + cuts + [len(groups_with_length)]
    return [[g for g, _ in groups_with_length[a:b]] for a, b in zip(bounds, bounds[1:])]


def whole_book(chosen, name, out_dir, language, tags, part_label=None):
    """One video with chapter marks for the chosen chapters; part_label: "Teil 2" / "Part 2" or None."""
    if part_label:
        name = safe_name(f"{name} - {part_label}")
    items = [item for _, group in chosen for item in group["items"]]
    chapters, offset = [], 0.0
    for _, group in chosen:
        length = sum(item["duration"] for item in group["items"])
        chapters.append({"title": group["title"], "start": offset, "end": offset + length})
        offset += length

    # chapters shorter than 10 s are merged into the next one (the last into the previous)
    merged = []
    for chapter in chapters:
        if merged and merged[-1]["end"] - merged[-1]["start"] < MIN_CHAPTER:
            short = merged.pop()
            chapter = dict(chapter, start=short["start"])
            print(f"Chapter '{short['title']}' is shorter than 10 s, merged into '{chapter['title']}'")
        merged.append(chapter)
    if len(merged) > 1 and merged[-1]["end"] - merged[-1]["start"] < MIN_CHAPTER:
        short = merged.pop()
        merged[-1]["end"] = short["end"]
        print(f"Chapter '{short['title']}' is shorter than 10 s, merged into '{merged[-1]['title']}'")
    chapters = merged

    video_tags = dict(tags, title=f"{tags['title']} - {part_label}" if part_label else tags["title"])
    total = join(items, name, out_dir, language, video_tags, chapters)
    long_video = total >= 3600
    return chapters, total, long_video, name


def main():
    parser = argparse.ArgumentParser(
        prog="join_videos",
        description="Join the videos in <folder>/Videos into one video with subtitles and YouTube chapters.")
    parser.add_argument("folder", help="audiobook folder containing the Videos subfolder")
    parser.add_argument("-l", "--language", choices=sorted(LANGUAGES),
                        help="language of audio and subtitles (default: taken from the SRT names, e.g. .de.srt)")
    parser.add_argument("-n", "--name", help='output name (default: "Author - Book" from the video tags)')
    parser.add_argument("-c", "--chapter",
                        help='only these chapters: numbers ("2", "2-5", "1,4") as in the --per-chapter '
                             'file names, or part of a chapter name ("Kapitel 2")')
    parser.add_argument("--per-chapter", action="store_true",
                        help="one video per chapter instead of one for the whole book "
                             "(only the parts of each chapter are joined; e.g. for story collections)")
    parser.add_argument("--max-hours", type=float, default=10.0,
                        help="a book longer than this becomes several videos of about equal length, "
                             "cut between chapters (default: 10; 0 = never split)")
    args = parser.parse_args()

    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found. Install it with: sudo apt install ffmpeg")
    folder = args.folder.rstrip("/")
    video_dir = os.path.join(folder, "Videos")
    videos = sorted(p for p in glob.glob(os.path.join(video_dir, "*.mp4"))
                    if not p.endswith(".part.mp4") and not os.path.basename(p).startswith("TESTRUN - "))
    if not videos:
        sys.exit(f"No videos in {video_dir}. Run make_videos first.")

    # collect durations, chapter titles and subtitles
    items, language = [], args.language
    for path in videos:
        stem = os.path.splitext(os.path.basename(path))[0]
        duration, tags = probe(path)
        srts = sorted(glob.glob(glob.escape(os.path.join(video_dir, stem)) + ".*.srt"))
        if srts and not language:
            language = srts[0].rsplit(".", 2)[-2]
        if not srts:
            print(f"WARNING {stem}: no SRT, this part will have no subtitles")
        items.append({"path": path, "stem": stem, "duration": duration, "tags": tags,
                      "srt": srts[0] if srts else None})
    if language not in LANGUAGES:
        sys.exit("Language unknown, give it with -l de or -l en")

    first_tags = items[0]["tags"]
    artist, album = first_tags.get("artist", ""), first_tags.get("album", "")
    name = args.name or (f"{artist} - {album}" if artist and album else album or os.path.basename(folder))
    name = safe_name(name)
    out_dir = os.path.join(folder, "finalvideo")
    os.makedirs(out_dir, exist_ok=True)

    groups = group_chapters(items)
    width = max(2, len(str(len(groups))))
    chosen = select_chapters(groups, args.chapter)
    if not chosen:
        print("Chapters found:")
        for n, group in enumerate(groups, 1):
            print(f"  {n:0{width}d}  {group['title']}")
        sys.exit(f"No chapter matches -c {args.chapter}")

    if args.per_chapter:
        for number, group in chosen:
            join(group["items"], safe_name(f"{name} - {number:0{width}d} - {group['title']}"), out_dir, language,
                 {"title": group["title"], "artist": artist, "album": album, "track": str(number)})
        print(f"Done: {len(chosen)} chapter videos in {out_dir}")
        return

    # whole book: chapter marks and YouTube chapter list; longer than --max-hours: several parts
    if args.chapter:  # a selection must not overwrite the whole-book files
        name = safe_name(f"{name} - Kapitel {args.chapter}")
    lengths = [((n, g), sum(item["duration"] for item in g["items"])) for n, g in chosen]
    max_seconds = args.max_hours * 3600 if args.max_hours > 0 else float("inf")
    parts = split_parts(lengths, max_seconds)
    tags = {"title": album or name, "artist": artist, "album": album}
    word = "Teil" if language == "de" else "Part"
    if len(parts) > 1:
        hours = [sum(l for (c, l) in lengths if c in part) / 3600 for part in parts]
        print(f"Book is {sum(hours):.1f} h long (more than {args.max_hours:g} h): {len(parts)} videos of "
              + ", ".join(f"{h:.1f}" for h in hours) + " h, cut between chapters")
    for k, part in enumerate(parts, 1):
        label = f"{word} {k}" if len(parts) > 1 else None
        chapters, total, long_video, video_name = whole_book(part, name, out_dir, language, tags, label)
        if label:
            chapter_file = os.path.join(out_dir, f"kapitel - {label}.txt")
        else:
            chapter_file = os.path.join(out_dir, f"kapitel - {safe_name(args.chapter)}.txt" if args.chapter
                                        else "kapitel.txt")
        with open(chapter_file, "w", encoding="utf-8") as f:
            for chapter in chapters:
                f.write(f"{youtube_time(chapter['start'], long_video)} {chapter['title']}\n")
        print(f"  Chapters:  {chapter_file} ({len(chapters)} chapters)")
        if len(chapters) < 3:
            print("WARNING: fewer than 3 chapters, YouTube will not show them")
        if total > 12 * 3600:
            print("WARNING: longer than 12 h, YouTube does not accept videos this long; use a smaller --max-hours")

if __name__ == "__main__":
    main()
