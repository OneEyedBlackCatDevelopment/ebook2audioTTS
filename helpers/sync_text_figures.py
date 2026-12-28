#!/usr/bin/env python3
"""Bring the book's original text AND its illustrations into the audiobook SRT files.

Needed for every video: video_frames only shows illustrations found by this script.
If the audio was made directly from the book (no separate TTS version), give that same EPUB.

Replaces the (TTS-adapted) text in the SRT files with the original book text.

Timings stay unchanged. For every SRT (in file name order) the matching passage of the
original EPUB is located and aligned word by word; words that differ (Greek letters,
changed punctuation, written-out numbers ...) are distributed proportionally.
Results go to <srt_dir>/original/ with the same file names.

Illustrations: with --tts (the TTS EPUB the audio was made from) they are taken from the TTS version
at their exact place in the spoken text, so a picture can be shown several times and pictures made
only for listening (formulas, tables) are shown too. The caption is the original's if the same
image is in the original. A picture that is only in the original is placed as before, with a warning.
"""
import argparse
import difflib
import glob
import hashlib
import io
import json
import os
import posixpath
import re
import sys
import textwrap
import warnings

import ebooklib
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from ebooklib import epub

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
warnings.filterwarnings("ignore", category=UserWarning, module="ebooklib")
warnings.filterwarnings("ignore", category=FutureWarning, module="ebooklib")

BLOCK_TAGS = ["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "br", "tr", "td", "section"]
ANCHOR_WORDS = 12        # words used to locate a file's start in the original
MAX_INSERT_WORDS = 3     # original-only words between cues kept; longer gaps (TOC, notes) dropped
LINE_WIDTH = 42


def key(word):
    """Comparison key: lower case letters and digits only (any script)."""
    return "".join(ch for ch in word.lower() if ch.isalnum())


def tokenize(text):
    """Words with comparison keys; pure punctuation is glued to the previous word."""
    tokens = []
    for match in re.finditer(r"\S+", text):
        k = key(match.group())
        if k or not tokens:
            tokens.append([k, match.group()])
        else:
            tokens[-1][1] += " " + match.group() if match.group() not in ",.;:!?)»«\"'" else match.group()
    return tokens


FIGURE_MARK = re.compile(r"^figmark(\d+)$")


def image_href(item, src):
    return posixpath.normpath(posixpath.join(posixpath.dirname(item.get_name()), src.split("#")[0]))


def figure_caption(img):
    """Frame and caption of an illustration: <figure>/class "...fig..." and figcaption/class "...caption..."."""
    container = img.find_parent("figure") or img.find_parent(
        lambda tag: any("fig" in c.lower() for c in tag.get("class", [])))
    if container:
        caption = container.find("figcaption") or container.find(
            lambda tag: any("caption" in c.lower() for c in tag.get("class", [])))
        if caption:
            return container, caption.get_text(" ", strip=True)
    return container, ""


def is_decoration(img, uses):
    """Ornaments: no figure frame and no caption, and at the end of a chapter or used several times.
    A picture alone on its own page is never an ornament. Anything else counts as an illustration."""
    container, caption = figure_caption(img)
    if container or caption:
        return False
    body = img.find_parent("body")
    if body is not None and not body.get_text(strip=True):
        return False                                   # full-page picture
    text_after = "".join(img.find_all_next(string=True)).split()
    return not text_after or uses >= 3


def read_original(path):
    """Tokens of the original book text plus its illustrations (pos = token index)."""
    book = epub.read_epub(path, options={"ignore_ncx": True})
    documents = []
    for idref, _ in book.spine:
        item = book.get_item_with_id(idref)
        if item is not None and item.get_type() == ebooklib.ITEM_DOCUMENT:
            documents.append((item, BeautifulSoup(item.get_content(), "lxml")))
    uses = {}
    for item, soup in documents:
        for img in soup.find_all("img"):
            href = image_href(item, img.get("src", ""))
            uses[href] = uses.get(href, 0) + 1

    parts, figures = [], []
    for item, soup in documents:
        for tag in soup.find_all(["script", "style"]):
            tag.decompose()
        for img in soup.find_all("img"):
            href = image_href(item, img.get("src", ""))
            image = book.get_item_with_href(href)
            if image is None or is_decoration(img, uses[href]):
                continue
            _, caption = figure_caption(img)
            img.insert_before(f" figmark{len(figures)} ")
            figures.append({"href": href, "data": image.get_content(), "caption": caption})
        for tag in soup.find_all(BLOCK_TAGS):
            tag.append("\n")
        parts.append(soup.get_text(""))
    text = "\n".join(parts).replace("­", "")
    # voice hints of ebook2audio ([voice_male_1], [narrator], [slow]...[/slow]) are not shown
    text = re.sub(r"\[\s*/?\s*(voice[^\]]*|narrator|slow)\s*\]", " ", text, flags=re.I)

    tokens = []
    for token in tokenize(text):
        mark = FIGURE_MARK.match(token[0])
        if mark:
            figures[int(mark.group(1))]["pos"] = len(tokens)
            rest = token[1][len("figmark" + mark.group(1)):].strip()
            if rest and tokens:
                tokens[-1][1] += rest  # punctuation that got glued to the marker
        else:
            tokens.append(token)
    return tokens, [f for f in figures if "pos" in f]


def figure_hash(figure):
    return hashlib.sha1(figure["data"]).hexdigest()


def save_figure(figure, out_dir):
    """Store an illustration as PNG in <out_dir>/figures, original colours (transparency on white)."""
    from PIL import Image
    folder = os.path.join(out_dir, "figures")
    os.makedirs(folder, exist_ok=True)
    name = hashlib.sha1(figure["data"]).hexdigest()[:16] + ".png"
    target = os.path.join(folder, name)
    if not os.path.isfile(target):
        image = Image.open(io.BytesIO(figure["data"])).convert("RGBA")
        paper = Image.new("RGBA", image.size, (255, 255, 255, 255))
        Image.alpha_composite(paper, image).convert("RGB").save(target)
    return "figures/" + name


def to_seconds(stamp):
    h, m, rest = stamp.strip().split(":")
    sec, ms = rest.replace(".", ",").split(",")
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000


def parse_srt(path):
    cues = []
    for block in re.split(r"\n\s*\n", open(path, encoding="utf-8-sig").read().strip()):
        lines = block.strip().splitlines()
        if len(lines) >= 3 and "-->" in lines[1]:
            cues.append({"time": lines[1].strip(), "text": " ".join(lines[2:])})
    return cues


def find_start(srt_keys, orig_keys, cursor):
    """Position of the SRT's first words in the original, searching from cursor."""
    for shift in range(0, min(60, len(srt_keys))):
        anchor = srt_keys[shift:shift + ANCHOR_WORDS]
        if len(anchor) < 4:
            break
        for pos in range(cursor, len(orig_keys) - len(anchor) + 1):
            if orig_keys[pos] == anchor[0] and orig_keys[pos:pos + len(anchor)] == anchor:
                return max(cursor, pos - shift)
    return None


def map_positions(srt_keys, orig_keys):
    """For every SRT word boundary 0..n, the corresponding boundary in orig_keys."""
    matcher = difflib.SequenceMatcher(None, srt_keys, orig_keys, autojunk=False)
    # the file ends near its last real match (3+ words): a stray single word further on must not
    # pull the end of the file past text that comes later in the book
    real = [b for b in matcher.get_matching_blocks() if b.size >= 3]
    if real:
        cut = real[-1].b + real[-1].size + len(srt_keys) - (real[-1].a + real[-1].size)
        if cut < len(orig_keys):
            orig_keys = orig_keys[:cut]
            matcher = difflib.SequenceMatcher(None, srt_keys, orig_keys, autojunk=False)
    mapping = [0] * (len(srt_keys) + 1)
    skipped = set()
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert" and j2 - j1 > MAX_INSERT_WORDS:
            skipped.update(range(j1, j2))  # longer original-only passage the audio left out
        for i in range(i1, i2 + 1):
            if tag == "equal":
                mapping[i] = j1 + (i - i1)
            elif tag == "replace":
                mapping[i] = j1 + round((i - i1) * (j2 - j1) / (i2 - i1))
            else:  # delete: SRT words missing in the original
                mapping[i] = j1
    matched = sum(b.size for b in matcher.get_matching_blocks())
    skipped = {j for j in skipped if j < mapping[-1]}  # ignore the text after this file
    return mapping, skipped, matched / max(1, len(srt_keys))


FOOTNOTE_MARK = re.compile(r"(?<=[^\W\d_]|[»«.,;:!?)\]])\d{1,3}(?=[\s.,;:!?»«)]|$)")


def format_cue(text):
    text = FOOTNOTE_MARK.sub("", text)
    width = max(LINE_WIDTH, -(-len(text) // 2))
    while len(textwrap.wrap(text, width)) > 2:
        width += 2
    return "\n".join(textwrap.wrap(text, width)) or text


def figures_in(figures, placed, mapping, bounds, start, cues, title):
    """Illustrations whose place lies in this file: [(index, after_cue)]."""
    found = []
    for index, figure in enumerate(figures):
        relative = figure["pos"] - start
        if index in placed or not 0 <= relative <= mapping[-1]:
            continue
        n = next((k for k in range(len(cues)) if relative < mapping[bounds[k + 1]]), len(cues))
        found.append((index, max(1, len(title) + n)))
        placed.add(index)
    return found


def convert(srt_path, orig_tokens, orig_keys, cursor, out_dir, figures, placed, tts=None):
    """tts: None, or a dict with the TTS version's tokens, keys, figures, placed set, cursor and the
    hashes of its images (illustrations are then taken from it)."""
    all_cues = parse_srt(srt_path)
    name = os.path.basename(srt_path)
    # a file that starts a chapter begins with its title: keep that entry exactly as spoken
    part = re.search(r"\(Part (\d+)\)\.srt$", name)
    title = all_cues[:1] if all_cues and not (part and int(part.group(1)) > 1) else []
    # older files split a title with several sentences into several entries: the title ends at
    # the long pause after it (heading pause + paragraph pause)
    while title and len(title) < len(all_cues) - 1 and len(title) < 4:
        end = to_seconds(all_cues[len(title) - 1]["time"].split("-->")[1])
        nxt = to_seconds(all_cues[len(title)]["time"].split("-->")[0])
        if nxt - end >= 2.0:
            break
        title = all_cues[:len(title) + 1]
    cues = all_cues[len(title):]
    srt_keys, starts = [], []
    for cue in cues:
        starts.append(len(srt_keys))
        srt_keys += [k for k, _ in tokenize(cue["text"]) if k]
    start = find_start(srt_keys, orig_keys, cursor)
    if start is None:
        print(f"WARNING {name}: start not found in original, file skipped")
        return cursor
    end = min(len(orig_keys), start + int(len(srt_keys) * 1.5) + 300)
    mapping, skipped, ratio = map_positions(srt_keys, orig_keys[start:end])
    bounds = starts + [len(srt_keys)]

    lines = [f"{n}\n{cue['time']}\n{format_cue(cue['text'])}\n" for n, cue in enumerate(title, 1)]
    for n, cue in enumerate(cues):
        span = range(mapping[bounds[n]], mapping[bounds[n + 1]])
        words = [orig_tokens[start + j][1] for j in span if j not in skipped]
        if not words:
            words = cue["text"].split()  # nothing mapped: keep TTS text
        lines.append(f"{len(lines) + 1}\n{cue['time']}\n{format_cue(' '.join(words))}\n")

    with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # illustrations inside this file: shown after the subtitle entry that precedes them
    found = []
    if tts is None:
        for index, after in figures_in(figures, placed, mapping, bounds, start, cues, title):
            found.append({"image": save_figure(figures[index], out_dir), "caption": figures[index]["caption"],
                          "after_cue": after})
    else:
        tts_start = find_start(srt_keys, tts["keys"], tts["cursor"])
        if tts_start is None:
            print(f"WARNING {name}: start not found in the TTS version, illustrations of the original used")
        else:
            tts_end = min(len(tts["keys"]), tts_start + int(len(srt_keys) * 1.5) + 300)
            tts_mapping, _, _ = map_positions(srt_keys, tts["keys"][tts_start:tts_end])
            for index, after in figures_in(tts["figures"], tts["placed"], tts_mapping, bounds, tts_start, cues, title):
                figure = tts["figures"][index]
                found.append({"image": save_figure(figure, out_dir),
                              "caption": tts["captions"].get(figure_hash(figure), figure["caption"]),
                              "after_cue": after})
            tts["cursor"] = tts_start + tts_mapping[-1]
        # pictures that are only in the original: placed by the original text, as before
        for index, after in figures_in(figures, placed, mapping, bounds, start, cues, title):
            if tts_start is not None:
                if figure_hash(figures[index]) in tts["hashes"]:
                    continue
                print(f"WARNING {name}: picture only in the original ({figures[index]['href']}), placed by the original text")
            found.append({"image": save_figure(figures[index], out_dir), "caption": figures[index]["caption"],
                          "after_cue": after})
        found.sort(key=lambda f: f["after_cue"])
    figure_file = os.path.join(out_dir, os.path.splitext(name)[0] + ".figures.json")
    if found:
        with open(figure_file, "w", encoding="utf-8") as f:
            json.dump(found, f, ensure_ascii=False, indent=1)
    elif os.path.exists(figure_file):
        os.remove(figure_file)
    flag = "  <-- check" if ratio < 0.7 else ""
    note = f", {len(skipped)} original-only words left out" if skipped else ""
    pictures = f", {len(found)} illustration(s)" if found else ""
    print(f"{name}: {ratio:.0%} words matched{note}{pictures}{flag}")
    return start + mapping[-1]


def main():
    parser = argparse.ArgumentParser(
        prog="sync_text_figures",
        description="Write copies of the audiobook SRT files with the original book text and find its "
                    "illustrations (needed by video_frames). Timings stay unchanged.")
    parser.add_argument("srt_dir", help="folder with the SRT files from ebook2audio")
    parser.add_argument("original_epub",
                        help="original EPUB; the same EPUB as for the audio if there is no separate TTS version")
    parser.add_argument("--tts", metavar="EPUB",
                        help="the TTS EPUB the audio was made from: illustrations are taken from it")
    parser.add_argument("-o", "--out", help="output folder (default: <srt_dir>/original)")
    parser.add_argument("--testrun", action="store_true", help="only the 'TESTRUN - ' files (they are skipped otherwise)")
    args = parser.parse_args()

    files = sorted(f for f in glob.glob(os.path.join(args.srt_dir, "*.srt"))
                   if os.path.basename(f).startswith("TESTRUN - ") == args.testrun)
    if not files:
        sys.exit(f"No SRT files in {args.srt_dir}")
    out_dir = args.out or os.path.join(args.srt_dir, "original")
    os.makedirs(out_dir, exist_ok=True)

    orig_tokens, figures = read_original(args.original_epub)
    placed = set()
    orig_keys = [k for k, _ in orig_tokens]
    tts = None
    if args.tts and os.path.abspath(args.tts) != os.path.abspath(args.original_epub):
        tts_tokens, tts_figures = read_original(args.tts)
        captions = {}
        for figure in figures:                       # caption of the same picture in the original
            if figure["caption"]:
                captions.setdefault(figure_hash(figure), figure["caption"])
        tts = {"keys": [k for k, _ in tts_tokens], "figures": tts_figures, "placed": set(), "cursor": 0,
               "hashes": {figure_hash(f) for f in tts_figures}, "captions": captions}
        print(f"Illustrations from the TTS version: {len(tts_figures)} place(s)")
    cursor = 0
    for path in files:
        cursor = convert(path, orig_tokens, orig_keys, cursor, out_dir, figures, placed, tts)
    print(f"Done -> {out_dir}")


if __name__ == "__main__":
    main()
