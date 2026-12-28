#!/usr/bin/env python3
"""Render one image per subtitle cue for audiobook videos ("book page" style).

For every MP3 in the folder the matching SRT is taken from <folder>/original/ if that
subfolder exists, otherwise from the folder itself. Images go to <folder>/Videobilder/
and are named "<mp3 name> - <cue number>.png". The cue being read is highlighted.
Illustrations found by sync_text_figures (<name>.figures.json) are shown on the left, from the
paragraph before them until at least 30 s after, with a narrower text column on the right.
"""
import argparse
import json
import os
import re
import sys

from PIL import Image, ImageDraw, ImageFont

# fonts: EB Garamond for the text, Lato for titles (sudo apt install fonts-ebgaramond fonts-lato);
# DejaVu is the fallback
FONTS = {
    "text": ["/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"],
    "chapter": ["/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"],
    "caption": ["/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Italic.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"],
    "book": ["/usr/share/fonts/truetype/lato/Lato-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
}
BACKGROUND_TOP = (27, 29, 38)
BACKGROUND_BOTTOM = (11, 12, 17)
TEXT_PAST = (118, 118, 128)
TEXT_NEXT = (172, 170, 166)
TEXT_CURRENT = (252, 248, 238)
MARKER = (214, 176, 110, 34)     # soft gold glow behind the sentence being read
ACCENT = (214, 176, 110)
CHAPTER = (236, 231, 221)
PARAGRAPH_GAP = 1.4  # seconds of silence that start a new paragraph (paragraph pause > sentence pause)
FIGURE_SECONDS = 30  # an illustration stays at least this long after the text reaches it
FILE_NUMBER = re.compile(r" - (\d{3,}) - ")
_warned = set()
try:                                   # lining figures ("1" instead of the old-style Garamond "ı")
    from PIL import features as _features
    LNUM = {"features": ["lnum"]} if _features.check("raqm") else {}
except Exception:
    LNUM = {}


def find_font(kind):
    for path in FONTS[kind]:
        if os.path.isfile(path):
            if path != FONTS[kind][0] and kind not in _warned:
                _warned.add(kind)
                print("Note: nicer fonts are missing, using DejaVu (sudo apt install fonts-ebgaramond fonts-lato)")
            return path
    sys.exit("No usable font found. Install fonts: sudo apt install fonts-ebgaramond fonts-lato fonts-dejavu-core")


def to_seconds(stamp):
    h, m, rest = stamp.strip().split(":")
    s, ms = rest.replace(".", ",").split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def parse_srt(path):
    cues = []
    for block in re.split(r"\n\s*\n", open(path, encoding="utf-8-sig").read().strip()):
        lines = block.strip().splitlines()
        if len(lines) >= 3 and "-->" in lines[1]:
            start, end = (to_seconds(t) for t in lines[1].split("-->"))
            cues.append({"number": int(lines[0]), "start": start, "end": end, "text": " ".join(lines[2:])})
    for i, cue in enumerate(cues):
        cue["new_paragraph"] = i == 0 or cue["start"] - cues[i - 1]["end"] >= PARAGRAPH_GAP
    return cues


def titles(mp3_path):
    """Header ("Author - Book") and chapter title from the audio file's tags, falling back to the file name."""
    stem = os.path.splitext(os.path.basename(mp3_path))[0]
    stem = stem[len("TESTRUN - "):] if stem.startswith("TESTRUN - ") else stem
    parts = FILE_NUMBER.split(stem, maxsplit=1)
    book, chapter = (parts[0], parts[2]) if len(parts) == 3 else ("", stem)
    from audio_files import audio_tags
    tags = audio_tags(mp3_path)                 # MP3 and M4A tags; plain AAC has none: file name
    book = tags.get("album", book)
    chapter = tags.get("title", chapter)
    author = tags.get("artist", "")
    if author and author != "-":
        book = f"{author} - {book}"
    chapter = chapter[len("TESTRUN - "):] if chapter.startswith("TESTRUN - ") else chapter
    chapter = re.sub(r" \(Part \d+\)$", "", chapter)
    return book, chapter


class PageRenderer:
    def __init__(self, height):
        self.width = round(height * 16 / 9) // 2 * 2
        self.height = height
        self.scale = height / 1080  # sizes below are given for 1080p
        self.font_book = self.font("book", 30)
        self.font_chapter = self.font("chapter", 64)
        self.font_caption = self.font("caption", 36)
        self.left, self.right = self.px(170), self.width - self.px(170)
        self.top, self.bottom = self.px(282), self.height - self.px(120)
        # full page of text, or a narrow text column next to an illustration
        self.full = {"left": self.left, "right": self.right, "font": self.font("text", 60),
                     "line": self.px(86), "marker": self.px(72), "indent": self.px(60)}
        figure_right = self.px(90) + round(self.width * 0.50)
        self.split = {"left": figure_right + self.px(70), "right": self.width - self.px(110),
                      "font": self.font("text", 48), "line": self.px(68), "marker": self.px(58),
                      "indent": self.px(36)}
        self.figure_box = (self.px(110), self.top, figure_right, self.bottom - self.px(50))
        self.background = self.make_background()

    def px(self, value):
        return round(value * self.scale)

    def font(self, kind, size):
        return ImageFont.truetype(find_font(kind), self.px(size))

    def make_background(self):
        """Dark vertical gradient with a soft vignette, made once."""
        gradient = Image.new("RGB", (1, 256))
        for y in range(256):
            t = y / 255
            gradient.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(BACKGROUND_TOP, BACKGROUND_BOTTOM)))
        image = gradient.resize((self.width, self.height), Image.BILINEAR)
        from PIL import ImageFilter
        shade = Image.new("L", (self.width, self.height), 0)
        ImageDraw.Draw(shade).ellipse((-self.width * 0.15, -self.height * 0.25, self.width * 1.15, self.height * 1.25),
                                      fill=255)
        shade = shade.filter(ImageFilter.GaussianBlur(self.px(160)))
        dark = Image.new("RGB", (self.width, self.height), (4, 4, 7))
        return Image.composite(image, dark, shade)

    def layout(self, cues, mode):
        """Place every word on a page; page breaks only between cues."""
        draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        left, right, fnt = mode["left"], mode["right"], mode["font"]
        line_height, indent = mode["line"], mode["indent"]
        space = draw.textlength(" ", font=fnt, **LNUM)

        def place(cue, n, x, y):
            placed = []
            for word in cue["text"].split():
                w = draw.textlength(word, font=fnt, **LNUM)
                if x + w > right and x > left + indent:
                    x, y = left, y + line_height
                placed.append((x, y, w, word, n))
                x += w + space
            return placed, x, y

        pages, page, x, y = [], [], left, self.top
        page_of = {}
        for n, cue in enumerate(cues):
            if cue["new_paragraph"] and page:
                x, y = left + indent, y + line_height + self.px(22)
            placed, nx, ny = place(cue, n, x, y)
            if ny + line_height > self.bottom and page:
                pages.append(page)
                placed, nx, ny = place(cue, n, left + (indent if cue["new_paragraph"] else 0), self.top)
                page = []
            page += placed
            page_of[n] = len(pages)
            x, y = nx, ny
        pages.append(page)
        return pages, page_of

    def draw_figure(self, image, figure):
        """Illustration in its original colours with rounded corners and a soft shadow, caption below."""
        from PIL import ImageFilter
        x0, y0, x1, y1 = self.figure_box
        picture = Image.open(figure["path"]).convert("RGB")
        factor = min((x1 - x0) / picture.width, (y1 - y0) / picture.height)
        size = (max(1, round(picture.width * factor)), max(1, round(picture.height * factor)))
        picture = picture.resize(size, Image.LANCZOS)
        px, py = x0 + (x1 - x0 - size[0]) // 2, y0 + (y1 - y0 - size[1]) // 2
        radius = self.px(18)
        shadow = Image.new("L", image.size, 0)
        ImageDraw.Draw(shadow).rounded_rectangle((px + self.px(8), py + self.px(14), px + size[0] + self.px(8),
                                                 py + size[1] + self.px(14)), radius, fill=170)
        shadow = shadow.filter(ImageFilter.GaussianBlur(self.px(18)))
        image.paste(Image.new("RGB", image.size, (0, 0, 0)), (0, 0), shadow)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius, fill=255)
        image.paste(picture, (px, py), mask)
        if figure.get("caption"):
            draw = ImageDraw.Draw(image)
            width = draw.textlength(figure["caption"], font=self.font_caption)
            draw.text((x0 + (x1 - x0 - width) / 2, py + size[1] + self.px(18)), figure["caption"],
                      font=self.font_caption, fill=(175, 172, 165))

    def spaced(self, draw, xy, text, font, fill, tracking):
        """Letter-spaced text (for the small caps book line)."""
        x, y = xy
        for ch in text:
            draw.text((x, y), ch, font=font, fill=fill)
            x += draw.textlength(ch, font=font) + tracking
        return x

    def render(self, words, index, book, chapter, out, mode=None, figure=None):
        mode = mode or self.full
        image = self.background.copy()
        draw = ImageDraw.Draw(image)

        # header: book (letter-spaced, gold), chapter (large serif), a short gold line
        header, size, fnt = book.upper(), 30, self.font_book
        tracking = self.px(5)
        width = lambda f, t: sum(draw.textlength(c, font=f) + t for c in header)
        while width(fnt, tracking) > self.right - self.left and size > 18:
            size -= 2
            fnt = self.font("book", size)
            tracking = max(1, tracking - 1)
        self.spaced(draw, (self.left, self.px(60)), header, fnt, ACCENT, tracking)
        chapter_font, size = self.font_chapter, 64
        while draw.textlength(chapter, font=chapter_font, **LNUM) > self.right - self.left and size > 36:
            size -= 2
            chapter_font = self.font("chapter", size)
        draw.text((self.left, self.px(116)), chapter, font=chapter_font, fill=CHAPTER, **LNUM)
        draw.rounded_rectangle((self.left, self.px(222), self.left + self.px(110), self.px(226)), self.px(2), fill=ACCENT)
        if figure:
            self.draw_figure(image, figure)
            draw = ImageDraw.Draw(image)

        # soft glow behind the sentence being read
        rows = {}
        for x, y, w, _, n in words:
            if n == index:
                x0, x1 = rows.get(y, (x, x + w))
                rows[y] = (min(x0, x), max(x1, x + w))
        if rows:
            glow = Image.new("RGBA", image.size, (0, 0, 0, 0))
            glow_draw = ImageDraw.Draw(glow)
            for y, (x0, x1) in rows.items():
                glow_draw.rounded_rectangle((x0 - self.px(14), y - self.px(2), x1 + self.px(14), y + mode["marker"]),
                                            self.px(14), fill=MARKER)
            image = Image.alpha_composite(image.convert("RGBA"), glow).convert("RGB")
            draw = ImageDraw.Draw(image)
        for x, y, _, word, n in words:
            color = TEXT_CURRENT if n == index else TEXT_PAST if n < index else TEXT_NEXT
            draw.text((x, y), word, font=mode["font"], fill=color, **LNUM)

        image.save(out)


def figure_schedule(cues, figure_file, srt_dir):
    """Which illustration is shown with which cue: from the paragraph before it until
    FIGURE_SECONDS after it (a later illustration replaces an earlier one)."""
    active = [None] * len(cues)
    if not os.path.isfile(figure_file):
        return active
    index_of = {cue["number"]: n for n, cue in enumerate(cues)}
    for figure in json.load(open(figure_file, encoding="utf-8")):
        anchor = index_of.get(figure["after_cue"])
        path = os.path.join(srt_dir, figure["image"])
        if anchor is None or not os.path.isfile(path):
            continue
        first = anchor
        while first > 0 and not cues[first]["new_paragraph"]:
            first -= 1
        until = cues[anchor]["end"] + FIGURE_SECONDS
        shown = dict(figure, path=path)
        n = first
        while n < len(cues) and (n <= anchor or cues[n]["start"] < until):
            active[n] = shown
            n += 1
    return active


def selected(mp3_path, chapter_filter):
    """--chapter: file numbers ("5", "5-7", "5,9") or a part of the chapter name ("Kapitel 2")."""
    if not chapter_filter:
        return True
    name = os.path.basename(mp3_path)
    if re.fullmatch(r"[\d,\- ]+", chapter_filter):
        match = FILE_NUMBER.search(name)
        if not match:
            return False
        number = int(match.group(1))
        for part in chapter_filter.replace(" ", "").split(","):
            low, _, high = part.partition("-")
            if low and int(low) <= number <= int(high or low):
                return True
        return False
    _, chapter = titles(mp3_path)
    return chapter_filter.lower() in chapter.lower()


def main():
    parser = argparse.ArgumentParser(
        prog="video_frames",
        description="Render one image per subtitle cue (current cue highlighted) for audiobook videos.")
    parser.add_argument("folder", help="folder with the audio files (MP3, AAC or M4A) and SRT files")
    parser.add_argument("-c", "--chapter",
                        help='only these files: file numbers ("5", "5-7", "5,9") or part of the chapter name ("Kapitel 2")')
    parser.add_argument("--height", type=int, default=1080, help="image height in pixels, 16:9 (default: 1080 = Full HD)")
    args = parser.parse_args()

    folder = args.folder.rstrip("/")
    srt_dir = os.path.join(folder, "original")
    if not os.path.isdir(srt_dir):
        srt_dir = folder
    out_dir = os.path.join(folder, "Videobilder")
    print(f"Subtitles from: {srt_dir}")

    from audio_files import find_audio
    mp3s = [p for p in find_audio(folder, testrun=None) if selected(p, args.chapter)]
    if not mp3s:
        sys.exit("No matching audio files (MP3, AAC, M4A) found.")
    os.makedirs(out_dir, exist_ok=True)
    renderer = PageRenderer(args.height)

    for mp3 in mp3s:
        stem = os.path.splitext(os.path.basename(mp3))[0]
        srt = os.path.join(srt_dir, stem + ".srt")
        if not os.path.isfile(srt):
            print(f"SKIP {stem}: no SRT in {srt_dir}")
            continue
        cues = parse_srt(srt)
        if not cues:
            print(f"SKIP {stem}: SRT is empty")
            continue
        book, chapter = titles(mp3)
        figures = figure_schedule(cues, os.path.join(srt_dir, stem + ".figures.json"), srt_dir)
        pages, page_of = renderer.layout(cues, renderer.full)
        if any(figures):
            split_pages, split_page_of = renderer.layout(cues, renderer.split)
        width = max(3, len(str(cues[-1]["number"])))
        for n, cue in enumerate(cues):
            out = os.path.join(out_dir, f"{stem} - {cue['number']:0{width}d}.png")
            if figures[n]:
                renderer.render(split_pages[split_page_of[n]], n, book, chapter, out, renderer.split, figures[n])
            else:
                renderer.render(pages[page_of[n]], n, book, chapter, out)
        shown = len({f["image"] for f in figures if f})
        print(f"{stem}: {len(cues)} images" + (f", {shown} illustration(s)" if shown else ""))
    print(f"Done -> {out_dir}")


if __name__ == "__main__":
    main()
