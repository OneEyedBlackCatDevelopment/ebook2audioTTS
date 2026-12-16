#!/usr/bin/env python3
"""Join the chapter MP3s of an audiobook into one M4B (with chapters and cover) or one MP3 (with chapters).

usage: python3 join_audio.py <folder> [-f m4b|mp3] [--cover image.jpg]
Also called by ebook2audio --join. The result goes to <folder>/komplett/<Author - Book>.m4b|.mp3, apart from
the chapter files (the video tool makes one video per MP3 in <folder>).
Parts of one chapter ("(Part 1)", "(Part 2)") become a single chapter mark.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags",
                          "-of", "json", path], capture_output=True, text=True)
    fmt = json.loads(out.stdout)["format"]
    return float(fmt["duration"]), {k.lower(): v for k, v in fmt.get("tags", {}).items()}


def ffmeta_escape(text):
    return re.sub(r"([=;#\\\n])", r"\\\1", text)


def safe_name(text):
    return re.sub(r'[\\/:*?"<>|]', "", text).strip()


def chapter_title(tags, path):
    title = tags.get("title") or os.path.splitext(os.path.basename(path))[0].split(" - ")[-1]
    return re.sub(r" \(Part \d+\)$", "", title)


def join_audio(paths, out_dir, fmt="m4b", cover=None, bitrate=64):
    """paths: chapter MP3s in reading order. Returns the path of the joined file."""
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found. Install it with: sudo apt install ffmpeg")
    items = []
    for path in paths:
        duration, tags = probe(path)
        items.append({"path": path, "duration": duration, "tags": tags})
    if not items:
        sys.exit("No MP3 files to join.")
    first = items[0]["tags"]
    artist, album = first.get("artist", ""), first.get("album", "")
    name = safe_name(f"{artist} - {album}" if artist and album else album or os.path.basename(out_dir.rstrip("/")))

    chapters, offset = [], 0.0
    for item in items:
        title = chapter_title(item["tags"], item["path"])
        if chapters and chapters[-1]["title"] == title:
            chapters[-1]["end"] = offset + item["duration"]
        else:
            chapters.append({"title": title, "start": offset, "end": offset + item["duration"]})
        offset += item["duration"]

    target_dir = os.path.join(out_dir, "komplett")
    os.makedirs(target_dir, exist_ok=True)
    out = os.path.join(target_dir, f"{name}.{fmt}")
    part = out + ".part"
    with tempfile.TemporaryDirectory() as tmp:
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w", encoding="utf-8") as f:
            for item in items:
                f.write("file '" + os.path.abspath(item["path"]).replace("'", "'\\''") + "'\n")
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
        if fmt == "m4b":
            if cover:
                command += ["-i", cover]
            command += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
                        "-c:a", "aac", "-b:a", f"{bitrate}k"]
            if cover:
                command += ["-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
            command += ["-movflags", "+faststart", "-f", "mp4", part]
        else:   # MP3: no re-encoding, chapters as ID3 CHAP frames
            command += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1", "-c:a", "copy",
                        "-id3v2_version", "3", "-f", "mp3", part]
        hours = offset / 3600
        print(f"\nJoining {len(items)} MP3 file(s) -> {os.path.basename(out)} ({hours:.1f} h, {len(chapters)} chapters)")
        if subprocess.run(command).returncode != 0:
            if os.path.exists(part):
                os.remove(part)
            sys.exit("ffmpeg failed")
    os.replace(part, out)
    print(f"  saved: {out} ({os.path.getsize(out) / 1e6:.0f} MB)")
    return out


def main():
    parser = argparse.ArgumentParser(prog="join_audio",
                                     description="Join the chapter MP3s in a folder into one M4B or MP3 with chapters.")
    parser.add_argument("folder", help="audiobook folder with the chapter MP3s (made by ebook2audio)")
    parser.add_argument("-f", "--format", choices=["m4b", "mp3"], default="m4b", help="default: m4b")
    parser.add_argument("--cover", help="cover image for the M4B (JPEG or PNG)")
    args = parser.parse_args()
    paths = sorted(p for p in glob.glob(os.path.join(args.folder, "*.mp3"))
                   if not os.path.basename(p).startswith("TESTRUN - "))
    join_audio(paths, args.folder, args.format, args.cover)


if __name__ == "__main__":
    main()
