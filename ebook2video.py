#!/usr/bin/env python3
"""ebook2video: EPUB -> audiobook (ebook2audio) -> subtitles with original text -> YouTube video(s).

Steps (ebook2audio.py in this folder, the others in helpers/):
  1 audio   ebook2audio     MP3, AAC or M4A (--format) + SRT per chapter (with --resume, retried after a
                            crash), then the sync: SRTs with the original text + illustrations
                            (without ORIGINAL_EPUB the TTS EPUB is used as original)
  2 srt     sync_text_figures  only the sync again (with --from-step srt; normally done in step 1)
  3 frames  video_frames    one image per subtitle entry
  4 videos  make_videos     one video per audio file
  5 join    join_videos     one long video, SRT and kapitel.txt in <outdir>/finalvideo
                            (longer than --max-hours, default 10: several videos of about equal
                            length, cut between chapters, e.g. 11 h -> 2 x 5.5 h)
                            (with --per-chapter: one video + SRT per chapter)
  6 upload  upload_videos   only with --upload: everything in finalvideo to YouTube
All options not listed below are passed on to ebook2audio (-l is required).
Everything ends up in ~/ebook2audio/output/<book title>/ (videos in finalvideo/).
--testrun: the first minute of each chapter in <book title>/testrun/, one video per chapter in
testrun/Videos/, no joining and no upload.
--dry-run: shows settings, voices, planned files and steps and checks the tools; nothing is made.
"""
import os
import sys
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), "helpers"))
import engine_switch  # noqa: E402
if __name__ == "__main__":
    engine_switch.switch(__file__)           # continue in ~/ebook2audio/tts-engine/<engine>/.venv

import argparse
import shlex
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
STEPS = ["audio", "srt", "frames", "videos", "join", "upload"]
NOT_ALLOWED = {"--no-srt": "the videos need the SRT files",
               "--sync-only": "ebook2video makes the audio; for the sync alone use --from-step srt",
               "--original": "give the original EPUB right after the TTS EPUB"}


def stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def run(step, script, arguments, log):
    path = os.path.join(HERE, script) if script == "ebook2audio.py" else os.path.join(HERE, "helpers", script)
    command = [sys.executable, path] + arguments
    line = f"[{stamp()}] START {step}: {script} {' '.join(arguments)}"
    print(f"\n{line}", flush=True)
    log.write(line + "\n")
    log.flush()
    began = time.time()
    code = subprocess.run(command).returncode
    line = f"[{stamp()}] END   {step} (exit {code}, {(time.time() - began) / 60:.1f} min)"
    print(line, flush=True)
    log.write(line + "\n")
    log.flush()
    return code


def option_usage(action):
    name = action.option_strings[0]
    if action.nargs == 0:
        return f"[{name}]"
    metavar = action.metavar or ("{" + ",".join(map(str, action.choices)) + "}" if action.choices
                                 else action.dest.upper())
    return f"[{name} {metavar}]"


def usage_line(parser, audio_parser):
    """TTS_EPUB [ORIGINAL_EPUB], then this script's options, then the usable ebook2audio options."""
    skip = {"-h", "--dry-run", "--no-srt"}
    parts = ["TTS_EPUB", "[ORIGINAL_EPUB]"]
    for p in (parser, audio_parser):
        parts += [option_usage(a) for a in p._actions if a.option_strings and not skip & set(a.option_strings)]
    prefix = "ebook2video "
    lines, line = [], ""
    for part in parts:  # break lines only between options
        if line and len(line) + 1 + len(part) > 78 - len(prefix):
            lines.append(line)
            line = part
        else:
            line = f"{line} {part}".strip()
    return prefix + ("\n" + " " * (len(prefix) + 7)).join(lines + [line])


def audio_format(passthrough):
    """--format of ebook2audio among the passed-on options (default mp3)."""
    for n, item in enumerate(passthrough):
        if item == "--format" and n + 1 < len(passthrough):
            return passthrough[n + 1]
        if item.startswith("--format="):
            return item.split("=", 1)[1]
    return "mp3"


def audio_bitrate(passthrough):
    """--bitrate of ebook2audio among the passed-on options (default 160), also used for the video sound."""
    for n, item in enumerate(passthrough):
        if item == "--bitrate" and n + 1 < len(passthrough):
            return passthrough[n + 1]
        if item.startswith("--bitrate="):
            return item.split("=", 1)[1]
    return "160"


def dry_run_report(args, passthrough, outdir, testrun, language):
    """Planned audio files (from ebook2audio --dry-run), the steps and checks of tools and files."""
    import shutil
    subprocess.run([sys.executable, os.path.join(HERE, "ebook2audio.py"), args.tts_epub] + passthrough
                   + (["--original", args.original_epub] if args.original_epub else []))
    start = STEPS.index(args.from_step)
    last = STEPS.index("videos") if testrun else STEPS.index("upload" if args.upload else "join")
    plan = {
        "audio": f"{audio_format(passthrough).upper()} + SRT per file -> {outdir}"
                 + (" (first ~minute of each chapter)" if testrun else ", existing files are kept (--resume)")
                 + f", then the sync with {os.path.basename(args.original_epub or args.tts_epub)} -> {outdir}/original",
        "srt": ("done in the audio step" if start <= STEPS.index("audio") else
                f"subtitles with the text of {os.path.basename(args.original_epub or args.tts_epub)} -> {outdir}/original"),
        "frames": f"one Full HD image per subtitle -> {outdir}/Videobilder",
        "videos": f"one video per audio file -> {outdir}/Videos",
        "join": f"{'one video per chapter' if args.per_chapter else 'one video for the book'} -> {outdir}/finalvideo"
                + ("" if args.per_chapter or not args.max_hours else
                   f" (longer than {args.max_hours:g} h: several videos of about equal length, cut between chapters)"),
        "upload": f"YouTube, {args.upload}" + (f", playlist {args.playlist}" if args.playlist else ""),
    }
    print("\nSteps:")
    for n, step in enumerate(STEPS):
        if n > last:
            break
        print(f"  {n + 1} {step:7} {'skipped (--from-step)' if n < start else plan[step]}")
    if testrun:
        print("    (TESTRUN: no joining, no upload)")
    print("\nChecks:")
    ok = lambda good, text, fix="": print(f"  {'OK     ' if good else 'MISSING'} {text}" + ("" if good else f"  -> {fix}"))
    ok(shutil.which("ffmpeg") is not None, "ffmpeg", "sudo apt install ffmpeg")
    fonts = ["/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf", "/usr/share/fonts/truetype/lato/Lato-Bold.ttf"]
    ok(all(os.path.isfile(f) for f in fonts), "fonts EB Garamond + Lato", "sudo apt install fonts-ebgaramond fonts-lato "
       "(else DejaVu is used)")
    import importlib.util
    ok(importlib.util.find_spec("PIL") is not None, "Pillow (video images)", "bash ~/ebook2audio/install_ebook2audio.sh")
    if args.original_epub:
        ok(os.path.isfile(args.original_epub), f"original EPUB {args.original_epub}")
    if args.upload:
        secret = os.path.join(HERE, "youtube", "client_secret.json")
        ok(os.path.isfile(secret), f"YouTube login file {secret}", "see prepare_ebook.readme, YouTube upload")
        if args.description:
            ok(os.path.isfile(args.description), f"description file {args.description}")
    print("\nDry run: nothing was made. Without --dry-run the steps above run.")


def main():
    import ebook2audio as e2a
    audio_parser = e2a.build_parser()
    audio_parser.prog = "ebook2video"
    audio_help = audio_parser.format_help()
    audio_options = audio_help[audio_help.find("options:"):].split("\n", 1)[1]
    if audio_parser.epilog:  # leave out ebook2audio's own examples
        audio_options = audio_options.split(audio_parser.epilog.strip().splitlines()[0])[0]
    audio_options = "\n".join(line for line in audio_options.rstrip().splitlines()
                              if not line.strip().startswith("-h, --help"))
    parser = argparse.ArgumentParser(
        prog="ebook2video",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Run the whole workflow from EPUB to finished YouTube video:\n"
                    "audio -> srt (original text + illustrations) -> frames -> videos -> join -> upload",
        epilog="ebook2audio options (passed on; --no-srt is not possible here):\n"
               + audio_options + "\n\nExamples:\n"
               "  ebook2video buch.epub -l de --per-chapter\n"
               "  ebook2video buch_tts.epub buch_original.epub -l de --upload unlisted\n"
               "  ebook2video book.epub -l en-us -v charles --playlist \"My Book\" --upload\n"
               "  ebook2video buch.epub -l de --engine kokoro --from-step srt")
    parser.add_argument("tts_epub", metavar="TTS_EPUB", help="EPUB that is read aloud")
    parser.add_argument("original_epub", metavar="ORIGINAL_EPUB", nargs="?", default=None,
                        help="original book, right after TTS_EPUB (optional): its text and illustrations "
                             "are shown in subtitles and images; without it TTS_EPUB is used")
    parser.add_argument("--from-step", choices=STEPS, default="audio",
                        help="start at this step, e.g. after fixing something (default: audio)")
    parser.add_argument("--per-chapter", action="store_true",
                        help="one video per chapter instead of one for the whole book (e.g. story collections)")
    parser.add_argument("--max-hours", type=float, default=10.0,
                        help="a book video longer than this is cut into several videos of about equal length, "
                             "only between chapters (default: 10; 0 = one video however long)")
    parser.add_argument("--upload", choices=["private", "unlisted", "public"], nargs="?", const="private",
                        help="upload the result to YouTube with this visibility, default private "
                             "(login at the end; the videos are made in any case)")
    parser.add_argument("--youtube-login-first", action="store_true",
                        help="with --upload: log in to YouTube before the work starts (be at the computer); "
                             "if the login fails, the videos are still made and only the upload is left out")
    parser.add_argument("--playlist", help="with --upload: add the videos to a new playlist with this name")
    parser.add_argument("--description", help="with --upload: text file placed at the top of the description")
    parser.add_argument("--retries", type=int, default=3,
                        help="restart the audio step this often after it was killed (e.g. out of memory), "
                             "continuing where it stopped (default: 3)")
    parser.usage = usage_line(parser, audio_parser)
    audio_parser.usage = parser.usage
    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)
    if "-h" in sys.argv or "--help" in sys.argv:
        parser.print_help()
        sys.exit(0)
    # the optional original EPUB must not swallow values of ebook2audio options (e.g. the "de" of "-l de")
    argv = sys.argv[1:]
    original = argv.pop(1) if len(argv) > 1 and argv[1].lower().endswith(".epub") and not argv[0].startswith("-") else None
    parser.set_defaults(original_epub=None)
    parser._actions = [a for a in parser._actions if a.dest != "original_epub"]
    parser._positionals._group_actions = [a for a in parser._positionals._group_actions if a.dest != "original_epub"]
    args, passthrough = parser.parse_known_args(argv)
    args.original_epub = original

    for option, reason in NOT_ALLOWED.items():
        if option in passthrough:
            sys.exit(f"{option} is not possible here: {reason}")
    for path in filter(None, [args.tts_epub, args.original_epub]):
        if not os.path.isfile(path):
            sys.exit(f"File not found: {path}")

    # check the ebook2audio options now, not after hours of work
    testrun = "--testrun" in passthrough
    dry_run = "--dry-run" in passthrough
    if testrun and args.upload:
        sys.exit("--testrun and --upload together are not possible: test videos are not uploaded.")
    audio_args = audio_parser.parse_args([args.tts_epub] + passthrough)
    audio_args.original = args.original_epub          # given to ebook2audio as --original
    e2a.resolve_defaults(audio_args, *e2a.read_voice_table(args.tts_epub))
    title, _, chapters = e2a.read_book(args.tts_epub)
    outdir = audio_args.outdir or os.path.join(e2a.OUTPUT, e2a.safe_filename(audio_args.title or title))
    if testrun:                       # test files stay apart, so they never mix with the real book
        outdir = os.path.join(outdir, "testrun")
        cleaned, skip = [], False
        for item in passthrough:      # the audio step writes into the testrun folder
            if skip:
                skip = False
            elif item in ("-o", "--outdir"):
                skip = True
            elif not item.startswith("--outdir="):
                cleaned.append(item)
        passthrough = cleaned + ["-o", outdir]
    language = "de" if audio_args.lang == "de" else "en"
    print("Settings")
    for line in e2a.settings_lines(audio_args):
        print("  " + line)
    print(f"  Original EPUB:   {args.original_epub or '- (text and pictures from ' + os.path.basename(args.tts_epub) + ')'}")
    videos = ("TESTRUN: first minute of each chapter, one video each, not joined" if testrun else
              "one per chapter" if args.per_chapter else "one for the whole book")
    print(f"  Videos:          {videos}, starting at step {args.from_step}")
    print(f"  Upload:          {args.upload or 'no'}"
          + (f", playlist {args.playlist}" if args.playlist else "")
          + (f", description {args.description}" if args.description else ""))
    print(f"  Output folder:   {os.path.abspath(outdir)}\n")
    for line in e2a.hint_lines(chapters, audio_args):
        print(line)
    print(flush=True)
    os.environ["E2A_SETTINGS_SHOWN"] = "1"      # ebook2audio does not repeat them
    if dry_run:
        dry_run_report(args, passthrough, outdir, testrun, language)
        return
    os.makedirs(outdir, exist_ok=True)

    if args.description and not os.path.isfile(args.description):
        sys.exit(f"File not found: {args.description}")
    if (args.playlist or args.description) and not args.upload:
        sys.exit("--playlist and --description need --upload")
    if args.youtube_login_first and not args.upload:
        sys.exit("--youtube-login-first needs --upload")
    again, skip = [], False
    for item in sys.argv[1:]:          # the same command, starting at the upload step
        if skip:
            skip = False
        elif item == "--from-step":
            skip = True
        elif item != "--youtube-login-first" and not item.startswith("--from-step="):
            again.append(item)
    upload_later = "  Upload later: ebook2video " + shlex.join(again + ["--from-step", "upload"])
    if args.youtube_login_first:  # optional: log in while someone is at the computer; never blocks the videos
        login = subprocess.run([sys.executable, os.path.join(HERE, "helpers", "upload_videos.py"), outdir, "--login"])
        if login.returncode:
            print("\nERROR: YouTube login failed" + (" (timeout)" if login.returncode == 3 else "")
                  + ". The videos are made anyway, the upload is left out.\n" + upload_later + "\n", flush=True)
            args.upload = None

    start = STEPS.index(args.from_step)
    began = time.time()
    with open(os.path.join(outdir, "workflow.log"), "a", encoding="utf-8") as log:
        log.write(f"\n[{stamp()}] ebook2video {' '.join(sys.argv[1:])}\n")

        if start <= STEPS.index("audio"):
            audio = [args.tts_epub] + passthrough + ([] if "--resume" in passthrough or testrun else ["--resume"])
            audio += ["--original", args.original_epub] if args.original_epub else []   # the sync runs in this step
            for attempt in range(1, args.retries + 2):
                code = run(f"audio (attempt {attempt})", "ebook2audio.py", audio, log)
                if code == 0:
                    break
                if 0 < code < 128:  # a normal error repeats on every run, retrying would not help
                    sys.exit("Audio step stopped with an error, see the messages above.")
                if attempt > args.retries:
                    sys.exit("Audio step was killed repeatedly, stopping. See the messages above.")
                print("Audio step stopped unexpectedly, continuing with the missing files ...")
                time.sleep(10)

        if start == STEPS.index("srt"):   # normally the audio step syncs; this is the sync alone
            # without a separate original the TTS EPUB is the original (still needed for the illustrations)
            if run("srt", "sync_text_figures.py", [outdir, args.original_epub or args.tts_epub]
                   + (["--tts", args.tts_epub] if args.original_epub else [])
                   + (["--testrun"] if testrun else []), log):
                sys.exit("sync_text_figures failed")

        if start <= STEPS.index("frames") and run("frames", "video_frames.py", [outdir], log):
            sys.exit("video_frames failed")
        if start <= STEPS.index("videos") and run("videos", "make_videos.py", [outdir, "-l", language,
                                                                     "--audio-bitrate", audio_bitrate(passthrough)], log):
            sys.exit("make_videos failed")
        if testrun:
            line = f"[{stamp()}] TESTRUN DONE in {(time.time() - began) / 60:.1f} min"
            print(f"\n{line}\nTest videos: {os.path.abspath(os.path.join(outdir, 'Videos'))}")
            log.write(line + "\n")
            return
        join = [outdir, "-l", language, "--max-hours", str(args.max_hours)] + (["--per-chapter"] if args.per_chapter else [])
        if start <= STEPS.index("join") and run("join", "join_videos.py", join, log):
            sys.exit("join_videos failed")
        if args.upload:
            upload = [outdir, "-p", args.upload, "-l", language]
            upload += ["--playlist", args.playlist] if args.playlist else []
            upload += ["-d", args.description] if args.description else []
            code = run("upload", "upload_videos.py", upload, log)
            if code:
                sys.exit(f"\nERROR: upload failed{' (YouTube login timed out)' if code == 3 else ''}. "
                         f"The videos are finished: {os.path.abspath(os.path.join(outdir, 'finalvideo'))}\n" + upload_later)

        line = f"[{stamp()}] ALL DONE in {(time.time() - began) / 3600:.1f} h"
        print(f"\n{line}\nResult: {os.path.abspath(os.path.join(outdir, 'finalvideo'))}")
        log.write(line + "\n")


if __name__ == "__main__":
    main()
