#!/usr/bin/env python3
"""Upload all videos in <folder>/finalvideo to YouTube, with subtitles and chapter list.

For every MP4 in finalvideo/:
  - title: the file name (max. 100 characters)
  - description: optional text (--description) plus the chapter list (kapitel*.txt) if one belongs to the video
  - subtitles: the matching <name>.<lang>.srt
  - privacy: private (default), unlisted or public
Every run uploads every video in finalvideo/ (nothing is remembered between runs), so an
interrupted run (e.g. quota exhausted) can simply be started again the next day.

One-time setup: a Google Cloud project with "YouTube Data API v3" enabled and an OAuth
client of type "Desktop app"; save its JSON as ~/ebook2audio/youtube/client_secret.json
(see prepare_ebook.readme, "YouTube upload").
"""
import argparse
import glob
import os
import re
import sys
import time

YOUTUBE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "youtube")
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.force-ssl"]
LANGUAGES = {"de": "de", "en": "en"}
RETRY_STATUS = {500, 502, 503, 504}


LOGIN_TIMEOUT = 600   # seconds: token refresh and browser login together


class LoginTimeout(Exception):
    pass


def youtube_service(client_secret, token_file):
    """Logged-in YouTube API. Gives up after LOGIN_TIMEOUT with a clear error (exit code 3)."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError:
        sys.exit("Missing packages. Install them with:\n"
                 "  bash ~/ebook2audio/install_ebook2audio.sh")
    import signal

    def give_up(signum, frame):
        raise LoginTimeout()

    print("Logging in to YouTube ...", flush=True)
    old = signal.signal(signal.SIGALRM, give_up)
    signal.alarm(LOGIN_TIMEOUT)
    try:
        creds = None
        if os.path.isfile(token_file):
            creds = Credentials.from_authorized_user_file(token_file, SCOPES)
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except LoginTimeout:
                raise
            except Exception:
                creds = None  # e.g. refresh token expired: log in again
        if not creds or not creds.valid:
            if not os.path.isfile(client_secret):
                sys.exit(f"No OAuth client file at {client_secret} (see ~/ebook2audio/prepare_ebook.readme, section YouTube upload).")
            flow = InstalledAppFlow.from_client_secrets_file(client_secret, SCOPES)
            print(f"Open the link below in your browser (Windows is fine), log in and allow access.\n"
                  f"Waiting up to {LOGIN_TIMEOUT // 60} minutes for the login ...", flush=True)
            creds = flow.run_local_server(port=8085, open_browser=False)
            with open(token_file, "w") as f:
                f.write(creds.to_json())
            os.chmod(token_file, 0o600)
    except LoginTimeout:
        print(f"\nERROR: YouTube login timed out after {LOGIN_TIMEOUT // 60} minutes "
              "(no answer from Google, or no login in the browser).\n"
              f"  If it keeps happening: delete {token_file} and log in again.", file=sys.stderr, flush=True)
        sys.exit(3)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    print("YouTube login done.", flush=True)
    return build("youtube", "v3", credentials=creds)


def chapter_list(folder, name):
    """kapitel.txt belongs to the whole-book video, "kapitel - X.txt" to "... - Kapitel X",
    "kapitel - Teil 2.txt" to "... - Teil 2" (a long book cut into parts)."""
    part = re.search(r" - ((?:Teil|Part) \d+)$", name)
    match = re.search(r" - Kapitel (.+)$", name)
    if part:
        match = part
        path = os.path.join(folder, f"kapitel - {part.group(1)}.txt")
    else:
        path = os.path.join(folder, f"kapitel - {match.group(1)}.txt" if match else "kapitel.txt")
    whole_book = not match and not re.search(r" - \d{2,} - ", name)
    if os.path.isfile(path) and (match or whole_book):
        return open(path, encoding="utf-8").read().strip()
    return ""


def upload_file(request, label):
    """Resumable upload with progress and retries on server errors."""
    from googleapiclient.errors import HttpError
    response, retries = None, 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"\r  {label}: {status.progress() * 100:5.1f} %", end="", flush=True)
        except HttpError as error:
            if error.resp.status not in RETRY_STATUS or retries >= 8:
                print()
                raise
            retries += 1
            time.sleep(min(60, 2 ** retries))
        except (ConnectionError, TimeoutError, OSError):
            if retries >= 8:
                raise
            retries += 1
            time.sleep(min(60, 2 ** retries))
    print(f"\r  {label}: 100.0 %")
    return response


def main():
    sys.stdout.reconfigure(line_buffering=True)   # the login link must show at once
    parser = argparse.ArgumentParser(
        prog="upload_videos",
        description="Upload the videos in <folder>/finalvideo to YouTube with subtitles and chapters.")
    parser.add_argument("folder", help="audiobook folder containing the finalvideo subfolder")
    parser.add_argument("-p", "--privacy", choices=["private", "unlisted", "public"], default="private",
                        help="visibility on YouTube (default: private)")
    parser.add_argument("-l", "--language", choices=sorted(LANGUAGES),
                        help="language of audio and subtitles (default: from the SRT names, e.g. .de.srt)")
    parser.add_argument("-d", "--description", help="text file placed at the top of every description")
    parser.add_argument("--playlist", help="add the videos to a new playlist with this name")
    parser.add_argument("--category", default="27", help="YouTube category id (default: 27 = Education)")
    parser.add_argument("--client-secret", default=os.path.join(YOUTUBE_DIR, "client_secret.json"),
                        help="OAuth client file (default: ~/ebook2audio/youtube/client_secret.json)")
    parser.add_argument("--dry-run", action="store_true", help="only show what would be uploaded")
    parser.add_argument("--login", action="store_true",
                        help="only log in to YouTube (or check the saved login) and exit")
    args = parser.parse_args()

    if args.login:
        youtube = youtube_service(args.client_secret, os.path.join(YOUTUBE_DIR, "youtube_token.json"))
        channel = youtube.channels().list(part="snippet", mine=True).execute().get("items", [])
        print("YouTube login OK" + (f": {channel[0]['snippet']['title']}" if channel else ""))
        return

    out_dir = os.path.join(args.folder.rstrip("/"), "finalvideo")
    videos = sorted(p for p in glob.glob(os.path.join(out_dir, "*.mp4")) if not p.endswith(".part.mp4"))
    if not videos:
        sys.exit(f"No videos in {out_dir}. Run join_videos first.")
    intro = open(args.description, encoding="utf-8").read().strip() if args.description else ""

    jobs = []
    for path in videos:
        name = os.path.splitext(os.path.basename(path))[0]
        srts = sorted(glob.glob(glob.escape(os.path.join(out_dir, name)) + ".*.srt"))
        language = args.language or (srts[0].rsplit(".", 2)[-2] if srts else None)
        if language not in LANGUAGES:
            sys.exit(f"Language unknown for {name}, give it with -l de or -l en")
        description = "\n\n".join(t for t in (intro, chapter_list(out_dir, name)) if t)
        if len(description.encode("utf-8")) > 5000:
            print(f"WARNING {name}: description longer than YouTube's 5000 bytes, it will be cut")
            description = description.encode("utf-8")[:5000].decode("utf-8", "ignore")
        title = name if len(name) <= 100 else name[:99] + "…"
        jobs.append({"path": path, "file": os.path.basename(path), "title": title, "language": language,
                     "description": description.replace("<", "‹").replace(">", "›"),
                     "srt": srts[0] if srts else None})

    for job in jobs:
        print(f"{job['title']}  [{args.privacy}, {job['language']}, "
              f"{'subtitles' if job['srt'] else 'NO subtitles'}, "
              f"{'chapters' if re.search(r'^0?0:00', job['description'], re.M) else 'no chapters'}]")
    if not jobs:
        print("Nothing to upload.")
        return
    if args.dry_run:
        return

    from googleapiclient.http import MediaFileUpload
    youtube = youtube_service(args.client_secret, os.path.join(YOUTUBE_DIR, "youtube_token.json"))

    playlist_id = None
    if args.playlist:
        playlist_id = youtube.playlists().insert(part="snippet,status", body={
            "snippet": {"title": args.playlist[:150]}, "status": {"privacyStatus": args.privacy}}).execute()["id"]
        print(f"Playlist created: https://www.youtube.com/playlist?list={playlist_id}")

    for job in jobs:
        print(f"\nUPLOAD {job['title']}")
        body = {
            "snippet": {"title": job["title"], "description": job["description"], "categoryId": args.category,
                        "defaultLanguage": job["language"], "defaultAudioLanguage": job["language"]},
            "status": {"privacyStatus": args.privacy, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": True},  # the narration is a synthetic (AI) voice
        }
        media = MediaFileUpload(job["path"], mimetype="video/mp4", chunksize=16 * 1024 * 1024, resumable=True)
        try:
            video = upload_file(youtube.videos().insert(part="snippet,status", body=body, media_body=media), "video")
        except Exception as error:
            reason = str(error)
            if "uploadLimitExceeded" in reason or "uploadRateLimitExceeded" in reason:
                sys.exit("\nYouTube's daily upload limit for this channel is reached. Nothing more can be "
                         "uploaded now;\ntry again in 24 hours (the videos in finalvideo/ stay as they are).")
            if "quotaExceeded" in reason:
                sys.exit("\nThe daily API quota of your Google Cloud project is used up; "
                         "it resets at midnight Pacific time (9:00 in Vienna).")
            raise
        video_id = video["id"]
        print(f"  https://youtu.be/{video_id}")

        if job["srt"]:
            caption = MediaFileUpload(job["srt"], mimetype="application/octet-stream", resumable=True)
            try:
                upload_file(youtube.captions().insert(part="snippet", body={"snippet": {
                    "videoId": video_id, "language": job["language"], "name": "", "isDraft": False}},
                    media_body=caption), "subtitles")
            except Exception as error:
                print(f"  WARNING: subtitles not uploaded ({error}); add {os.path.basename(job['srt'])} in YouTube Studio")
        if playlist_id:
            youtube.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()

    print("\nDone.")


if __name__ == "__main__":
    main()
