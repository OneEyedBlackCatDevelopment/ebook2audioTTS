#!/usr/bin/env python3
"""Turn each audiobook MP3 plus its subtitle images into a video (MP4).

Expects the folder layout of video_frames: MP3s in <folder>, SRTs in <folder>/original/
if that exists (else in <folder>), images in <folder>/Videobilder/. Every image is shown
from the start of its subtitle entry until the next one begins. Videos go to
<folder>/Videos/ together with a copy of the SRT named for upload (e.g. "<name>.de.srt").
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile

from video_frames import parse_srt, selected

LANGUAGES = {"de": "ger", "en": "eng", "en-us": "eng", "en-gb": "eng"}


def audio_seconds(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=noprint_wrappers=1:nokey=1", path],
                         capture_output=True, text=True)
    return float(out.stdout.strip())


def concat_line(path):
    return "file '" + os.path.abspath(path).replace("'", "'\\''") + "'"


def make_video(mp3, srt, image_dir, out_dir, args):
    stem = os.path.splitext(os.path.basename(mp3))[0]
    cues = parse_srt(srt)
    if not cues:
        print(f"SKIP {stem}: SRT is empty")
        return
    width = max(3, len(str(cues[-1]["number"])))
    images = [os.path.join(image_dir, f"{stem} - {c['number']:0{width}d}.png") for c in cues]
    missing = [p for p in images if not os.path.isfile(p)]
    if missing:
        print(f"SKIP {stem}: {len(missing)} images missing, run video_frames first")
        return

    total = audio_seconds(mp3)
    # image k is shown from the start of cue k (the first from 0) until cue k+1 starts;
    # switching a little before the words are spoken feels in sync
    starts = [0.0] + [max(0.0, c["start"] - args.lead) for c in cues[1:]] + [total]
    lines = []
    for image, begin, end in zip(images, starts, starts[1:]):
        lines += [concat_line(image), f"duration {max(0.04, end - begin):.3f}"]
    lines.append(concat_line(images[-1]))  # concat demuxer needs the last file repeated

    out = os.path.join(out_dir, stem + ".mp4")
    part = os.path.join(out_dir, stem + ".part.mp4")
    lang = LANGUAGES[args.language]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as listing:
        listing.write("\n".join(lines) + "\n")
    command = [
        "ffmpeg", "-y", "-loglevel", "error", "-stats",
        "-f", "concat", "-safe", "0", "-i", listing.name,
        "-i", mp3, "-i", srt,
        "-map", "0:v", "-map", "1:a", "-map", "2:s", "-map_metadata", "1",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", str(args.crf),
        "-pix_fmt", "yuv420p",
        # constant frame rate; hold the last image until the audio ends
        "-vf", f"fps={args.fps},tpad=stop_mode=clone:stop_duration=30",
        "-c:a", "aac", "-b:a", f"{args.audio_bitrate}k",
        "-c:s", "mov_text",
        "-metadata:s:a:0", f"language={lang}", "-metadata:s:s:0", f"language={lang}",
        "-t", f"{total:.3f}", "-movflags", "+faststart", part,
    ]
    print(f"START {stem}")
    try:
        result = subprocess.run(command)
    finally:
        os.unlink(listing.name)
    if result.returncode != 0:
        if os.path.exists(part):
            os.remove(part)
        sys.exit(f"ffmpeg failed for {stem}")
    os.replace(part, out)
    shutil.copyfile(srt, os.path.join(out_dir, f"{stem}.{args.language.split('-')[0]}.srt"))
    print(f"END   {stem}.mp4 ({os.path.getsize(out) / 1e6:.1f} MB)")


def main():
    parser = argparse.ArgumentParser(
        prog="make_videos",
        description="Make one video per audiobook MP3 from its subtitle images (see video_frames).")
    parser.add_argument("folder", help="folder with MP3s, SRTs and the Videobilder subfolder")
    parser.add_argument("-l", "--language", required=True, choices=sorted(LANGUAGES),
                        help="language of audio and subtitles (stored in the video)")
    parser.add_argument("-c", "--chapter",
                        help='only these files: file numbers ("5", "5-7", "5,9") or part of the chapter name ("Kapitel 2")')
    parser.add_argument("--lead", type=float, default=0.3,
                        help="switch images this many seconds before the subtitle time (default: 0.3)")
    parser.add_argument("--fps", type=int, default=10, help="frame rate; sets how exactly images switch (default: 10)")
    parser.add_argument("--crf", type=int, default=23, help="video quality, lower = better and bigger (default: 23)")
    parser.add_argument("--audio-bitrate", type=int, default=128, help="AAC bitrate in kbit/s (default: 128)")
    parser.add_argument("--resume", action="store_true", help="skip videos that already exist (size > 0)")
    args = parser.parse_args()

    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found. Install it with: sudo apt install ffmpeg")
    folder = args.folder.rstrip("/")
    srt_dir = os.path.join(folder, "original")
    if not os.path.isdir(srt_dir):
        srt_dir = folder
    image_dir = os.path.join(folder, "Videobilder")
    if not os.path.isdir(image_dir):
        sys.exit(f"No folder {image_dir}. Run video_frames first.")
    out_dir = os.path.join(folder, "Videos")
    os.makedirs(out_dir, exist_ok=True)
    print(f"Subtitles from: {srt_dir}")

    mp3s = sorted(p for p in glob.glob(os.path.join(folder, "*.mp3")) if selected(p, args.chapter))
    if not mp3s:
        sys.exit("No matching MP3 files found.")
    for mp3 in mp3s:
        stem = os.path.splitext(os.path.basename(mp3))[0]
        srt = os.path.join(srt_dir, stem + ".srt")
        if not os.path.isfile(srt):
            print(f"SKIP {stem}: no SRT in {srt_dir}")
            continue
        out = os.path.join(out_dir, stem + ".mp4")
        if args.resume and os.path.isfile(out) and os.path.getsize(out) > 0:
            print(f"SKIP {stem}: video exists")
            continue
        make_video(mp3, srt, image_dir, out_dir, args)
    print(f"Done -> {out_dir}")


if __name__ == "__main__":
    main()
