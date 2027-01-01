#!/usr/bin/env python3
"""ebook2audio: convert an EPUB into audio files (MP3, AAC or M4A, + SRT subtitles) with Pocket TTS or Kokoro TTS.

- Engines live in ~/ebook2audio/tts-engine (install_pocket.sh, install_kokoro.sh); this script switches to the
  Python environment of the chosen engine by itself.
- Voices from the book: a voice table in the OPF (narrator, heading, one entry per speaker) and
  <span data-speaker="Hiob"> in the text; older books with <span data-voice="english_male_1"> work too.
  <span data-speed="0.85"> reads a single word slowly (see prepare_ebook.readme).
  -v, -H and --voice-map override the book (with a warning). The EPUB itself is never changed.
- One audio file per chapter (--format mp3, aac or m4a); chapters longer than --max-minutes are split after a paragraph (never between a heading and its first paragraph).
- Splits are planned in advance from the text length, so file numbers are the same
  in --dry-run, in partial runs (--chapters) and in a full run.
- Headings are read by a separate voice, with a pause before and after.
- File names: "<Book title> - <NNN> - <Chapter name>[ (Part n)].mp3" (.aac, .m4a)
- After the audio the subtitles are synced with the original text and its illustrations are found
  (helpers/sync_text_figures.py, folder original/); --original names the original EPUB, without it
  the EPUB being read is the original. --sync-only does only this step.
- --create-m4b: one M4B with chapters, square cover, the text as subtitle track and the illustrations.
"""
import os
import sys
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), "helpers"))
import engine_switch  # noqa: E402
if __name__ == "__main__":
    engine_switch.switch(__file__)           # continue in ~/ebook2audio/tts-engine/<engine>/.venv

import json
import re
import subprocess
import time
import argparse
import warnings
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT = os.path.join(HERE, "output")
ENGINE_DIR = engine_switch.ENGINE_DIR
ENGINE_PYTHON = {name: os.path.join(ENGINE_DIR, name, ".venv", "bin", "python") for name in ("kokoro", "pocket-tts")}
KOKORO_DIR = os.path.join(ENGINE_DIR, "kokoro")
DEFAULT_MODEL = (os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx"), os.path.join(KOKORO_DIR, "voices-v1.0.bin"))


def find_models():
    """English model plus every pair kokoro-<name>.onnx + voices-<name>.npz (German voices)."""
    models = {"default": DEFAULT_MODEL}
    for file in sorted(os.listdir(KOKORO_DIR)) if os.path.isdir(KOKORO_DIR) else []:
        match = re.fullmatch(r"kokoro-(.+)\.onnx", file)
        if match and match.group(1) != "v1.0":
            voices = os.path.join(KOKORO_DIR, f"voices-{match.group(1)}.npz")
            if os.path.exists(voices):
                models[match.group(1)] = (os.path.join(KOKORO_DIR, file), voices)
    return models


MODELS = find_models()
SAMPLE_RATE = 24000
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCK_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "dd", "dt", "pre"]
MAX_CHUNK_CHARS = 400
CHARS_PER_SECOND = 15.0  # rough speaking rate at speed 1.0, used to plan splits


# ---------------------------------------------------------------- helpers

def load_voice_names(path):
    try:
        return sorted(np.load(path).files)
    except Exception:
        return []


def parse_voice_spec(spec):
    """'am_michael' or 'bf_emma:0.5+am_michael:0.5' -> [(name, weight), ...] (weights normalized)."""
    items = []
    for part in spec.split("+"):
        name, _, weight = part.partition(":")
        items.append((name.strip(), float(weight) if weight else 1.0))
    total = sum(w for _, w in items)
    return [(n, w / total) for n, w in items]


def german_voices():
    return [n for key, (_, v) in MODELS.items() if key != "default" for n in load_voice_names(v)]


def voice_model(name):
    for key, (_, voices) in MODELS.items():
        if key != "default" and name in load_voice_names(voices):
            return key
    return "default"


def model_key_for(spec):
    """Model that renders a voice; for a mix across models the model of the largest share."""
    mix = parse_voice_spec(spec)
    keys = {voice_model(name) for name, _ in mix}
    main = voice_model(max(mix, key=lambda item: item[1])[0])
    if len(keys) > 1:
        print(f"WARNING: '{spec}' mixes voices from different models ({', '.join(sorted(keys))}).\n"
              f"         Experimental: it runs on the '{main}' model and may sound distorted\n"
              f"         or mostly like that model's own voice.", file=sys.stderr)
    return main


def clean_text(text):
    text = text.replace("­", "")  # soft hyphens
    text = re.sub(r"\s+", " ", text).strip()
    # free-standing dots between words (e.g. quotes converted to " . ") would end sentences
    return re.sub(r"(?<=\w) \.(?= \w)", "", text)


def safe_filename(name, max_len=150):
    name = re.sub(r'[\\/:*?"<>|]+', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len].rstrip(" .") or "untitled"


def split_into_chunks(text, limit=MAX_CHUNK_CHARS):
    """Split long paragraphs at sentence boundaries so Kokoro gets manageable pieces."""
    if len(text) <= limit:
        return [text]
    sentences = re.split(r"(?<=[.!?…;:])\s+", text)
    chunks, current = [], ""
    for sentence in sentences:
        while len(sentence) > limit:  # very long sentence: cut at a comma or space
            cut = max(sentence.rfind(",", 0, limit), sentence.rfind(" ", 0, limit))
            cut = cut if cut > 0 else limit
            if current:
                chunks.append(current)
                current = ""
            chunks.append(sentence[:cut + 1].strip())
            sentence = sentence[cut + 1:].strip()
        if current and len(current) + 1 + len(sentence) > limit:
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return [c for c in chunks if c]


ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "st", "jr", "sr", "prof", "rev", "capt", "col", "gen", "lt", "sgt",
    "mt", "vs", "etc", "no", "vol", "ch", "fig", "e.g", "i.e", "cf",
    "z.b", "d.h", "u.a", "bzw", "ca", "nr", "hr", "fr", "vgl", "usw", "evtl", "ggf", "inkl", "s",
}


def all_abbreviations():
    if not hasattr(all_abbreviations, "words"):
        try:
            import text_prep
            all_abbreviations.words = ABBREVIATIONS | text_prep.abbreviation_words()
        except Exception:
            all_abbreviations.words = ABBREVIATIONS
    return all_abbreviations.words


def split_sentences(text):
    """Split text into sentences, ignoring common abbreviations and initials."""
    parts = re.split(r'(?<=[.!?…])(["\'‘’“”»)]*)\s+(?=["\'‘“„«(]*[A-ZÄÖÜ0-9])', text)
    sentences, current = [], ""
    for i in range(0, len(parts), 2):
        piece = parts[i] + (parts[i + 1] if i + 1 < len(parts) and parts[i + 1] else "")
        current = f"{current} {piece}".strip() if current else piece
        words = current.rstrip(".").split()
        last_word = words[-1].lower() if words else ""
        is_abbrev = current.endswith(".") and (last_word in all_abbreviations()
                                                or re.fullmatch(r"[a-zäöü]|\d{1,2}|[a-z]\.[a-z]|\d{1,2}\.?[-–—]\d{1,2}"
                                                                r"|\d+(?:\.\d+)+|[a-zäöüß]*str|[a-z]\.[a-z]\.?",
                                                                last_word))
        if not is_abbrev:
            sentences.append(current)
            current = ""
    if current:
        sentences.append(current)
    return [s for s in sentences if s.strip()]


DOTS = re.compile(r"(?:\s?\.){3,}|\s?…")   # "...", "....", ". . .", "…": a pause (--dot-pause)


def split_dots(text):
    """'wait.... you can' -> [('wait', True, 'wait...'), ('you can', False, 'you can')]:
    spoken text, dots after it (a pause follows), text for the subtitle."""
    parts = DOTS.split(text)
    pieces = []
    for n, part in enumerate(parts):
        dotted = n < len(parts) - 1
        closing = re.match(r"\s*[”’«»\"')]+(?=\s|$)", part) if pieces else None
        if closing and any(ch.isalnum() for ch in part):         # 'wait....” and' -> the quote ends 'wait'
            spoken, was_dotted, shown = pieces[-1]
            pieces[-1] = (spoken, was_dotted, shown + closing.group().strip())
            part = part[closing.end():]
        if part.strip() and any(ch.isalnum() for ch in part):
            pieces.append((part.strip(), dotted, part.strip() + ("..." if dotted else "")))
        elif pieces and (dotted or part.strip()):      # only dots or a closing quote: belongs to the piece before
            spoken, was_dotted, shown = pieces[-1]
            pieces[-1] = (spoken, was_dotted or dotted, shown + part.strip() + ("..." if dotted else ""))
    return pieces or [(text, False, text)]


def seconds_arg(value):
    """'3', '3s' or '1.5 s' -> seconds."""
    return float(str(value).strip().rstrip("sS").strip())


def parse_chapter_selection(spec, count):
    if not spec:
        return list(range(1, count + 1))
    selected = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            selected.update(range(int(start), int(end) + 1))
        elif part:
            selected.add(int(part))
    return sorted(n for n in selected if 1 <= n <= count)


# ---------------------------------------------------------------- voice hints

END = re.compile(r"[.!?…][\"'“”»«‘’)]*$")


def new_sentence_after(previous, current, voice_changed=False):
    """A full sentence pause only between real sentences: not before '... sagte er.' / '“Hurt!” Jamie said.'"""
    if voice_changed and len(current) <= 30 and END.search(current):
        return False                     # short dialogue tag right after the spoken words
    return bool(END.search(previous)) and not re.match(r"[^\w]*[a-zäöüß]", current)


# In the EPUB: <span data-voice="english_male_1" data-speaker="Gordon">“...”</span> and
# <span data-speed="0.85">“word”</span>. read_book() turns them into these markers in the text.
HINT = re.compile(r"\[\s*(?:(?P<key>voice_(?:male|female)_\d+|speaker)(?:\|(?P<who>[^\]]*))?|narrator)\s*\]", re.I)
SLOW = re.compile(r"\[\s*slow(?:\s+(?P<speed>[\d.]+))?\s*\](?P<text>.*?)\[\s*/\s*slow\s*\]", re.I | re.S)
ANY_TAG = re.compile(r"\[\s*/?\s*(voice[^\]]*|narrator|slow)\s*\]", re.I)
LANG_TAG = re.compile(r"\s?\[(?:lang ([A-Za-z-]+)|/lang)\]\s?")   # parts with lang="..." in the EPUB
SWITCH_PAUSE = 0.3      # seconds between narrator and character within a sentence
SLOW_PAUSE = 0.25       # seconds before and after a slowly read word
SLOW_SPEED = 0.85       # Kokoro speed for single words without their own data-speed

# voices used for the hints, in order; the narrator and heading voices are skipped
HINT_VOICES = {
    "pocket": {"male": ["juergen", "alba", "peter_yearsley", "charles"],
               "female": ["caro_davy", "eponine", "vera", "anna"]},
    "pocket-en": {"male": ["alba", "george", "peter_yearsley", "charles"],
                  "female": ["caro_davy", "eponine", "vera", "anna"]},
    "kokoro-en": {"male": ["am_adam", "bm_george", "am_eric", "bm_lewis", "am_liam", "bm_daniel", "am_onyx", "bm_fable"],
                  "female": ["bf_emma", "af_nicole", "bf_isabella", "af_sarah", "af_sky", "bf_lily", "af_nova", "af_jessica"]},
    "kokoro-de": {"male": ["martin"], "female": ["victoria"]},
}


def strip_hints(text):
    """Text without any hint tags (for subtitles, chapter names and length estimates)."""
    text = SLOW.sub(lambda m: m.group("text"), text)
    text = LANG_TAG.sub(" ", text)
    return re.sub(r"\s{2,}", " ", ANY_TAG.sub("", text)).strip()


# languages a lang tag can switch to (Pocket has a model for each; Kokoro has no Dutch)
LANGUAGE_NAMES = {"de": "German", "en": "English", "fr": "French", "es": "Spanish", "it": "Italian",
                  "pt": "Portuguese", "nl": "Dutch"}


def short_lang(code, book):
    """'en-GB' -> 'en', 'fr-CA' -> 'fr'; a language without a model is read in the book's language."""
    code = (code or "").lower()[:2]
    if code in LANGUAGE_NAMES:
        return code
    return "de" if book == "de" else "en"


def split_languages(text, current, book):
    """'a [lang en] b [/lang] c' -> [('de', 'a'), ('en', 'b'), ('de', 'c')]; current: list used as a stack."""
    out, position = [], 0
    for match in LANG_TAG.finditer(text):
        if match.start() > position:
            out.append((current[-1], text[position:match.start()]))
        if match.group(1):
            current.append(short_lang(match.group(1), book))
        elif len(current) > 1:
            current.pop()
        position = match.end()
    if position < len(text):
        out.append((current[-1], text[position:]))
    return [(lang, part.strip()) for lang, part in out if part.strip()]


def unknown_hints(text):
    """Tags that look like hints but are not valid ([voice_mal_1], [slow] without [/slow] ...)."""
    rest = SLOW.sub(lambda m: m.group("text"), text)
    rest = HINT.sub("", rest)
    return [m.group(0) for m in ANY_TAG.finditer(rest)]


def split_hints(text):
    """'... [voice_male_1] „Komm!“ [narrator] sagte er.' -> [(None, '...'), ('voice_male_1', '„Komm!“'), (None, 'sagte er.')]
    Every paragraph starts with the narrator. Each piece: (voice key or None, text, slow)."""
    pieces, voice, position = [], None, 0
    for match in HINT.finditer(text):
        pieces.append((voice, text[position:match.start()]))
        key = (match.group("key") or "").lower()
        voice = ("speaker:" + (match.group("who") or "").strip()) if key == "speaker" else (key or None)
        position = match.end()
    pieces.append((voice, text[position:]))
    result = []
    for voice, part in pieces:
        position = 0
        for match in SLOW.finditer(part):
            result.append((voice, part[position:match.start()], False))
            try:
                speed = float(match.group("speed") or SLOW_SPEED)
            except ValueError:
                speed = SLOW_SPEED
            result.append((voice, match.group("text"), speed))   # slow: the speed factor
            position = match.end()
        result.append((voice, part[position:], False))
    cleaned, prefix = [], ""
    for voice, part, slow in result:
        part = re.sub(r"\s+", " ", ANY_TAG.sub("", part)).strip()
        if not part:
            continue
        if not any(ch.isalnum() for ch in part):     # only punctuation/quotes left around a tag
            if cleaned:
                v, t, sl = cleaned[-1]
                cleaned[-1] = (v, t + part, sl)
            else:
                prefix += part
            continue
        cleaned.append((voice, prefix + part, slow))
        prefix = ""
    return cleaned


# slots for the voice table in the book: male_1 = first voice of the list, ...
SLOT_VOICES = {
    ("pocket", "de"): {"male": ["juergen", "alba", "peter_yearsley", "charles"],
                       "female": ["caro_davy", "eponine", "vera", "anna"]},
    ("pocket", "en"): {"male": ["alba", "george", "peter_yearsley", "charles"],
                       "female": ["caro_davy", "eponine", "vera", "anna"]},
    ("kokoro", "de"): {"male": ["martin"], "female": ["victoria"]},
    ("kokoro", "en"): {"male": ["am_michael", "am_adam", "bm_george", "am_eric", "bm_lewis", "am_liam", "bm_daniel", "am_onyx", "bm_fable"],
                       "female": ["af_bella", "bf_emma", "af_nicole", "bf_isabella", "af_sarah", "af_sky", "bf_lily", "af_nova"]},
}
SLOT = re.compile(r"(?:voice_)?(male|female)_(\d+)", re.I)
ROLE_NAMES = {"narrator": "narrator", "default": "narrator", "erzähler": "narrator", "erzaehler": "narrator",
              "heading": "heading", "headline": "heading", "überschrift": "heading", "ueberschrift": "heading"}


def kokoro_german_slots():
    """German Kokoro voices found in ~/ebook2audio/tts-engine/kokoro, including blends like martin70victoria30:
    male = martin and blends with at least 50 % martin, female = victoria and blends with at least 50 % victoria."""
    installed = german_voices()
    male, female = [], []
    for name in installed:
        blend = re.fullmatch(r"martin(\d+)victoria(\d+)", name)
        if name == "martin":
            male.append((101, name))
        elif name == "victoria":
            female.append((101, name))
        elif blend:
            m, v = int(blend.group(1)), int(blend.group(2))
            if m >= v:
                male.append((m, name))
            if v >= m:
                female.append((v, name))
        else:                       # another German voice (e.g. thorsten): gender unknown, last in the male list
            male.append((0, name))
    pick = lambda items, default: [n for _, n in sorted(items, key=lambda x: -x[0])] or [default]
    return {"male": pick(male, "martin"), "female": pick(female, "victoria")}


def resolve_slot(value, args):
    """'male_2' -> the 2nd male voice of the engine/language; anything else is a voice name."""
    match = SLOT.fullmatch(value.strip())
    if not match:
        return value.strip()
    if args.engine == "kokoro" and args.lang == "de":
        voices = kokoro_german_slots()[match.group(1).lower()]
    else:
        voices = SLOT_VOICES[(args.engine, "de" if args.lang == "de" else "en")][match.group(1).lower()]
    return voices[(int(match.group(2)) - 1) % len(voices)]


# Kokoro voices and language codes for tagged French, Spanish, Italian, Portuguese (English model file)
KOKORO_OTHER = {"fr": ("fr-fr", {"male": ["ff_siwis"], "female": ["ff_siwis"]}),
                "es": ("es", {"male": ["em_alex", "em_santa"], "female": ["ef_dora"]}),
                "it": ("it", {"male": ["im_nicola"], "female": ["if_sara"]}),
                "pt": ("pt-br", {"male": ["pm_alex", "pm_santa"], "female": ["pf_dora"]})}


def slot_in_language(spec, lang, args):
    """Kokoro: the voice with the same slot (male_1, female_2 ...) in another language."""
    lists = {"de": kokoro_german_slots(), "en": SLOT_VOICES[("kokoro", "en")]}
    lists.update({code: voices for code, (_, voices) in KOKORO_OTHER.items()})
    target = lists[lang]
    first = parse_voice_spec(spec)[0][0] if spec else ""
    for source in (lists["de"], lists["en"]):
        for gender in ("male", "female"):
            if first in source[gender]:
                index = source[gender].index(first)
                return target[gender][index % len(target[gender])]
    gender = "female" if first in ("victoria",) or first[1:2] == "f" and first[2:3] == "_" else "male"
    return target[gender][0]


def book_sentences(chapters, selection, book):
    """(chapter number, sentence, language, first in paragraph) for the selected chapters, in reading order;
    a chapter starts with (number, None, None, None)."""
    for number, chapter in enumerate(chapters, 1):
        if number not in selection:
            continue
        yield number, None, None, None
        for kind, text in chapter["blocks"]:
            pieces = [(None, strip_hints(text), False)] if kind == "heading" else (
                split_hints(text) or [(None, strip_hints(text), False)])
            languages = [book]
            for p_index, (key, part, slow) in enumerate(pieces):
                for l_index, (lang, sub) in enumerate(split_languages(part, languages, book)):
                    for s_index, sentence in enumerate(split_sentences(sub)):
                        yield number, sentence, lang, p_index == 0 and l_index == 0 and s_index == 0


def show_text(chapters, selection, args):
    """--show-text: what the TTS will say, sentence by sentence (no audio)."""
    import text_prep
    book = "de" if args.lang == "de" else "en"
    for number, sentence, lang, start in book_sentences(chapters, selection, book):
        if sentence is None:
            print(f"\n=== {number}: {chapters[number - 1]['name']}")
            continue
        spoken = sentence if args.plain_text else text_prep.show(
            text_prep.prepare(sentence, lang, para_start=start), book)
        mark = "  " if spoken == sentence else "* "
        print(f"{mark}{sentence}")
        if spoken != sentence:
            print(f"  -> {spoken}")


def chapter_ranges(numbers):
    """[3, 5, 6, 7, 9] -> '3, 5-7, 9'"""
    numbers, out = sorted(set(numbers)), []
    for n in numbers:
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


SCRIPT_KINDS = ["Tibetan", "Sanskrit", "Chinese", "Greek", "Russian"]


def language_lines(chapters, selection, args, examples=True):
    """Warnings for parts the TTS model does not know, and for parts in the other language."""
    if args.plain_text:
        return []
    import text_prep
    book = "de" if args.lang == "de" else "en"
    found = {}                                   # kind -> [count, chapters, example]
    for number, sentence, lang, start in book_sentences(chapters, selection, book):
        if sentence is None:
            continue
        items = []
        if lang != book:
            items.append((f"{LANGUAGE_NAMES[lang]} (tagged)", sentence, sentence))
        items += text_prep.scan(sentence, lang, para_start=start)[1]
        for kind, original, spoken in items:
            entry = found.setdefault(kind, [0, set(), (original, spoken)])
            entry[0] += 1
            entry[1].add(number)

    def line(kind, unit):
        count, numbers, (original, spoken) = found[kind]
        where = ("chapter " if len(numbers) == 1 else "chapters ") + chapter_ranges(numbers)
        text = f"  {kind:<20} {count:>5} {unit + ('s' if count != 1 else ''):<10} in {where}"
        if examples:
            short = lambda x: x if len(x) <= 40 else x[:39] + "…"
            text += f"   e.g. {short(original)}" + (f" -> {short(spoken)}" if spoken != original else "")
        return text

    lines = []
    scripts = [k for k in SCRIPT_KINDS if k in found]
    if scripts:
        lines.append("Warning: the TTS model does not know these languages. Their pronunciation is approximated")
        lines.append("in German spelling" + (" and read with the German model:" if book == "en" else ":"))
        lines += [line(k, "place") for k in scripts]
    other = [k for k in found if k not in SCRIPT_KINDS]
    other.sort(key=lambda k: (k.split()[0] != "English", k))
    if other:
        if lines:
            lines.append("")
        lines.append(f"Warning: sentences in other languages in this {LANGUAGE_NAMES[book]} book:")
        lines += [line(k, "part" if "detected" in k else "sentence") for k in other]
        if args.engine == "pocket":
            lines.append("  read with the model of their language, same voice")
        else:
            lines.append("  read with a Kokoro voice of their language" +
                         (" (Dutch: no Kokoro voice, read in the book's language)" if "Dutch (tagged)" in found else ""))
    return lines


def read_voice_table(path):
    """<meta name="ebook2audio:voices" content="narrator=male_1; heading=female_1; Hiob=male_2"/> from the OPF
    -> ({role or speaker: slot/voice}, problems)"""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            container = z.read("META-INF/container.xml").decode("utf-8", "replace")
            opf = re.search(r'full-path="([^"]+)"', container).group(1)
            text = z.read(opf).decode("utf-8", "replace")
    except Exception:
        return {}, []
    match = re.search(r'<meta\b[^>]*name="ebook2audio:voices"[^>]*>', text) or \
        re.search(r'<meta\b[^>]*property="ebook2audio:voices"[^>]*>.*?</meta>', text, re.S)
    if not match:
        return {}, []
    tag = match.group(0)
    content = re.search(r'content="([^"]*)"', tag)
    content = content.group(1) if content else re.sub(r"<[^>]+>", "", tag)
    import html
    table, problems = {}, []
    for item in filter(None, (part.strip() for part in re.split(r"[;\n]", html.unescape(content)))):
        name, _, value = item.partition("=")
        name, value = name.strip(), value.strip()
        if not name or not value:
            problems.append(f"voice table: '{item}' is not 'Name=voice'")
            continue
        table[ROLE_NAMES.get(name.lower(), name)] = value
    return table, problems


def hint_voice_list(engine, lang):
    if engine == "pocket":
        return HINT_VOICES["pocket" if lang == "de" else "pocket-en"]
    return HINT_VOICES["kokoro-de" if lang == "de" else "kokoro-en"]


def speaker_voice(name, args):
    """Voice for a speaker of the new format: --voice-map, then the book's table; None if it has none."""
    value = args.voice_map.get(name) or args.book_voices.get(name)
    if not value:
        return None
    voice = resolve_slot(value, args)
    if args.engine == "pocket":
        import pocket_engine
        voice = pocket_engine.voice_name(voice)
    return voice


def hint_voice(key, args):
    """voice_male_2 -> the 2nd male voice that is not the narrator or heading voice (wraps around).
    speaker:Hiob -> the voice of Hiob in the voice table (the narrator's voice if there is none)."""
    if key.startswith("speaker:"):
        return speaker_voice(key[8:], args) or args.voice
    if key in args.voice_map:
        return args.voice_map[key]
    _, gender, number = key.split("_")
    voices = hint_voice_list(args.engine, args.lang)[gender]
    free = [v for v in voices if v not in (args.voice, args.heading_voice)] or voices
    return free[(int(number) - 1) % len(free)]


def parse_voice_map(spec):
    """'Hiob=charles,voice_female_1=vera' -> dict (speaker names or old voice_* keys)"""
    mapping = {}
    for item in filter(None, (spec or "").split(",")):
        key, _, value = item.partition("=")
        key = key.strip()
        if re.fullmatch(r"voice_(male|female)_\d+", key, re.I):
            key = key.lower()
        if not key or not value.strip():
            sys.exit(f"Error: --voice-map expects e.g. Hiob=charles,voice_female_1=vera (got '{item}')")
        mapping[key] = value.strip()
    return mapping


def book_hints(chapters):
    """{hint: number of passages}, {hint: speaker names} and the invalid tags of the whole book."""
    counts, speakers, bad = {}, {}, []
    for chapter in chapters:
        for _, text in chapter["blocks"]:
            for match in HINT.finditer(text):
                key = match.group("key")
                if key and key.lower() == "speaker":
                    key = "speaker:" + (match.group("who") or "").strip()
                    counts[key] = counts.get(key, 0) + 1
                    speakers.setdefault(key, chapter["name"])          # first chapter it appears in
                elif key:
                    key = key.lower()
                    counts[key] = counts.get(key, 0) + 1
                    who = (match.group("who") or "").strip()
                    if who and who not in speakers.setdefault(key, []):
                        speakers[key].append(who)
            counts["[slow]"] = counts.get("[slow]", 0) + len(SLOW.findall(text))
            bad += unknown_hints(text)
    if not counts.get("[slow]"):
        counts.pop("[slow]", None)
    def order(k):                                     # speaker names may end with a digit (Frau1)
        slot = re.search(r"_(male|female)_(\d+)$", k)
        return (k == "[slow]", not k.startswith("speaker:"), slot.group(1) if slot else "",
                int(slot.group(2)) if slot else 0, k)
    return dict(sorted(counts.items(), key=lambda item: order(item[0]))), speakers, bad


def hint_key(value):
    """'english_male_1', 'german_female_2' or 'voice_male_1' -> 'voice_male_1'"""
    match = re.fullmatch(r"(?:[a-z]+_)?(male|female)_(\d+)", value.strip().lower())
    return f"voice_{match.group(1)}_{match.group(2)}" if match else "voice_unknown_" + re.sub(r"\W", "", value)


def mark_lang_spans(body):
    """Elements with lang="en" / xml:lang="de" ... -> [lang en] ... [/lang], so the TTS can switch the language."""
    for el in body.find_all(True):
        code = el.get("lang") or el.get("xml:lang")
        if not code or el.name in ("html", "body"):
            continue
        el.insert(0, f" [lang {code}] ")
        el.append(" [/lang] ")


SUPERSCRIPT_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def mark_superscripts(soup):
    """<sup>4</sup> right after a letter or number (m<sup>4</sup>) -> ^4; other <sup> (footnote marks) are dropped."""
    for sup in soup.find_all("sup"):
        text = sup.get_text("").strip()
        before = sup.previous_sibling
        if (not sup.find("a") and re.fullmatch(r"[0-9a-z]{1,3}", text) and isinstance(before, str)
                and re.search(r"(?:^|\s)(?:[A-Za-z]|\d+[a-z]{0,2}|[a-z]{1,2})$", before)):
            sup.replace_with(text.translate(SUPERSCRIPT_DIGITS) if text.isdigit() else "^" + text)
        else:
            sup.decompose()


def mark_hint_spans(body):
    """<span data-voice=...> and <span data-speed=...> -> text markers, so they survive get_text()."""
    for span in body.find_all(attrs={"data-voice": True}):           # old format: voice in every span
        who = re.sub(r"[\]|\[]", " ", span.get("data-speaker", "")).strip()
        span.insert_before(f" [{hint_key(span['data-voice'])}{'|' + who if who else ''}] ")
        span.insert_after(" [narrator] ")
        span.unwrap()
    for span in body.find_all(attrs={"data-speaker": True}):         # new format: only the speaker
        who = re.sub(r"[\]|\[]", " ", span["data-speaker"]).strip()
        span.insert_before(f" [speaker|{who}] ")
        span.insert_after(" [narrator] ")
        span.unwrap()
    for span in body.find_all(attrs={"data-speed": True}):
        span.insert_before(f" [slow {span['data-speed']}]")
        span.insert_after("[/slow] ")
        span.unwrap()


# ---------------------------------------------------------------- planning

def estimate_seconds(kind, text, args):
    """Rough audio length of one block including its pauses (used only for planning)."""
    speed = (args.heading_speed or args.speed) if kind == "heading" else args.speed
    seconds = len(text) / CHARS_PER_SECOND / speed
    if args.sentence_pause > 0:
        seconds += (len(split_sentences(text)) - 1) * max(0.0, args.sentence_pause - 0.35)
    if kind != "heading":
        seconds += len([p for p in split_dots(text) if p[1]]) * args.dot_pause
    if kind == "heading":
        return seconds + 2 * args.heading_pause + args.paragraph_pause
    return seconds + args.paragraph_pause


def write_levels(outdir, files, paths):
    """<outdir>/chapter-levels.json: the level of each chapter file (1 = top level of the contents),
    for the M4B (join_audio stores it as ----:audiobook:chapter-levels)."""
    entries = [{"file": os.path.basename(p), "title": f["chapter"]["name"] + f["suffix"], "level": f["chapter"]["level"]}
               for f, p in zip(files, paths)]
    with open(os.path.join(outdir, "chapter-levels.json"), "w", encoding="utf-8") as out:
        json.dump(entries, out, ensure_ascii=False, indent=1)


def plan_files(chapters, args):
    """Decide up front which blocks go into which file, so numbering never changes.

    Headings and the first paragraph after them count as one unit: a file may end before a heading
    or after any paragraph, never between a heading and its first paragraph. A very short last
    part (under a fifth of --max-minutes) is added to the part before it."""
    limit = args.max_minutes * 60
    files = []
    for chapter_number, chapter in enumerate(chapters, 1):
        units, unit = [], []                       # [(indices, seconds)]
        for index, (kind, text) in enumerate(chapter["blocks"]):
            unit.append((index, estimate_seconds(kind, text, args)))
            if kind == "text":                     # a unit ends with its first paragraph
                units.append(unit)
                unit = []
        if unit:
            units.append(unit)
        parts, current, current_len = [], [], 0.0
        for unit in units:
            unit_len = sum(sec for _, sec in unit)
            if current and current_len + unit_len > limit:
                parts.append((current, current_len))
                current, current_len = [], 0.0
            current += [i for i, _ in unit]
            current_len += unit_len
        if current:
            parts.append((current, current_len))
        if len(parts) > 1 and parts[-1][1] < limit / 5:
            (a, a_len), (b, b_len) = parts[-2], parts[-1]
            parts[-2:] = [(a + b, a_len + b_len)]
        for part_number, (indices, seconds) in enumerate(parts, 1):
            files.append({
                "chapter_number": chapter_number,
                "chapter": chapter,
                "blocks": indices,
                "suffix": f" (Part {part_number})" if len(parts) > 1 else "",
                "first_part": part_number == 1,
                "seconds": seconds,
            })
    width = max(3, len(str(len(files))))
    for number, f in enumerate(files, 1):
        f["number"] = number
    return files, width


# ---------------------------------------------------------------- EPUB reading

def read_book(path):
    import ebooklib
    from ebooklib import epub
    from bs4 import BeautifulSoup

    warnings.filterwarnings("ignore")
    book = epub.read_epub(path, {"ignore_ncx": False})

    def first_meta(field):
        values = book.get_metadata("DC", field)
        return clean_text(values[0][0]) if values and values[0][0] else None

    title = first_meta("title") or os.path.splitext(os.path.basename(path))[0]
    author = first_meta("creator")

    toc_titles, toc_depth = {}, {}      # file -> title and level (1 = top) in the table of contents

    def walk_toc(entries, depth=1):
        for entry in entries:
            if isinstance(entry, tuple):
                section, children = entry
                walk_toc([section], depth)
                walk_toc(children, depth + 1)
                continue
            href, entry_title = getattr(entry, "href", None), getattr(entry, "title", None)
            if href and entry_title:
                toc_titles.setdefault(href.split("#")[0], clean_text(entry_title))
                toc_depth.setdefault(href.split("#")[0], depth)

    walk_toc(book.toc)

    chapters = []
    file_level = 1                       # files that are not in the contents keep the level before them
    for item_id, _linear in book.spine:
        item = book.get_item_with_id(item_id)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT or isinstance(item, epub.EpubNav):
            continue
        soup = BeautifulSoup(item.get_content(), "lxml")
        for tag in soup(["script", "style", "rt", "rp", "nav"]):
            tag.decompose()
        mark_superscripts(soup)
        body = soup.body or soup
        mark_lang_spans(body)
        mark_hint_spans(body)
        # keep drop caps and small caps intact ("F"+"rom" -> "From"): join inline text without
        # separators, but add a space at line breaks and at the end of block elements
        for br in body.find_all("br"):
            br.replace_with(" ")
        for tag in body.find_all(BLOCK_TAGS + ["div", "tr", "td", "th", "section"]):
            tag.append(" ")

        elements = [el for el in body.find_all(BLOCK_TAGS) if not el.find_parent(BLOCK_TAGS)]
        blocks = []
        for el in elements:
            text = clean_text(el.get_text(""))
            if text:
                blocks.append(("heading" if el.name in HEADING_TAGS else "text", text,
                               int(el.name[1]) if el.name in HEADING_TAGS else None))
        if not elements:  # no block tags at all: fall back to plain text lines
            blocks = [("text", clean_text(line), None)
                      for line in body.get_text("\n").split("\n") if clean_text(line)]

        file_level = toc_depth.get(item.get_name(), file_level)
        first_heading = next((level for kind, _, level in blocks if kind == "heading"), None)
        current = {"blocks": [], "toc_title": toc_titles.get(item.get_name()), "level": file_level}
        for kind, text, level in blocks:
            # a top-level heading after body text starts a new chapter within the same file;
            # it is one level deeper if its heading is lower than the file's first heading (h2 under h1)
            if kind == "heading" and level <= 2 and any(k == "text" for k, _ in current["blocks"]):
                chapters.append(current)
                current = {"blocks": [], "toc_title": None,
                           "level": file_level + (1 if first_heading and level > first_heading else 0)}
            current["blocks"].append((kind, text))
        if current["blocks"]:
            chapters.append(current)

    for number, chapter in enumerate(chapters, 1):
        leading = []
        for kind, text in chapter["blocks"]:
            if kind != "heading":
                break
            leading.append(text)
        # name of the chapter files, M4B chapters and video titles: the table of contents (the TTS version keeps the
        # original titles there), the spoken heading only for a chapter without an entry
        chapter["name"] = chapter["toc_title"] or " - ".join(leading) or f"Section {number}"

    return title, author, chapters


# ---------------------------------------------------------------- audio

class Narrator:
    def __init__(self):
        self.engines = {}

    def engine(self, model_key):
        if model_key not in self.engines:
            from kokoro_onnx import Kokoro
            model_path, voices_path = MODELS[model_key]
            for p in (model_path, voices_path):
                if not os.path.exists(p):
                    sys.exit(f"Error: Kokoro model not found: {p}\n  Install it: bash ~/ebook2audio/tts-engine/install_kokoro.sh")
            import onnxruntime as ort
            # no memory arena: with ever-changing sentence lengths it keeps growing over a long book
            options = ort.SessionOptions()
            options.enable_cpu_mem_arena = False
            options.enable_mem_pattern = False
            session = ort.InferenceSession(model_path, sess_options=options, providers=["CPUExecutionProvider"])
            self.engines[model_key] = Kokoro.from_session(session, voices_path)
        return self.engines[model_key]

    def resolve_voice(self, spec):
        model_key = model_key_for(spec)
        kokoro = self.engine(model_key)
        mix = parse_voice_spec(spec)
        for name, _ in mix:
            if name not in load_voice_names(MODELS[voice_model(name)][1]):
                hint = ""
                if name in ("martin", "victoria"):
                    hint = " German voice not installed: bash ~/ebook2audio/tts-engine/install_kokoro.sh"
                sys.exit(f"Error: unknown voice '{name}'.{hint}")
        # each voice's style comes from its own voice file, so voices of different models can be mixed
        style = mix[0][0] if len(mix) == 1 else sum(
            np.load(MODELS[voice_model(n)][1])[n].astype(np.float32) * w for n, w in mix)
        return kokoro, style, model_key != "default"

    sentence_pause = 0.0
    dot_pause = 0.0       # pause after "...", "....", "…"
    ends_dotted = False   # the last speak() ended with dots
    plain = False         # --plain-text: no text preparation
    prep_lang = "de"      # language of the text given to speak() (book language or lang="..." part)
    para_start = False    # the text starts a paragraph (for "1." -> "Erstens.")
    voice_for = None      # language -> (engine, style, kokoro language): same voice slot in another language
    shown = []            # --show-text: collected (original, prepared) pairs instead of audio
    block = ""            # "3/45", set by main
    role = "narrator"     # heading, narrator or a hint (voice_male_1 ...), set by main
    end_pause = "paragraph"  # pause after the last piece, for the progress line
    voice_label = ""

    def speak(self, kokoro, style, text, speed, lang):
        """Speak each sentence separately and insert a pause between sentences."""
        units = []  # (text, starts_new_sentence, dots after it)
        sentences = split_sentences(text) if self.sentence_pause > 0 else [text]
        for sentence in sentences:
            parts = split_dots(sentence) if self.dot_pause > 0 else [(sentence, False, sentence)]
            for k, (part, dotted, shown) in enumerate(parts):
                chunks = split_into_chunks(part)
                for n, chunk in enumerate(chunks):
                    last = n == len(chunks) - 1
                    units.append((chunk, n == 0 and k == 0, dotted and last,
                                  chunk + shown[len(part):] if last else chunk))   # subtitle keeps dots, quotes
        gap = np.zeros(int(SAMPLE_RATE * self.sentence_pause), dtype=np.float32)
        dot_gap = np.zeros(int(SAMPLE_RATE * self.dot_pause), dtype=np.float32)
        self.ends_dotted = bool(units) and units[-1][2]
        pieces, position = [], 0
        self.last_cues = []  # (start, end, text) in samples, one per sentence, relative to the result
        unspeakable = np.zeros(int(SAMPLE_RATE * UNSPEAKABLE_PAUSE), dtype=np.float32)
        for number, (unit, new_sentence, dotted, subtitle) in enumerate(units):
            samples = None
            began = time.time()
            if any(ch.isalnum() for ch in unit):
                segments = prepared(self, unit, number == 0)
                parts = []
                for seg_lang, spoken in segments:
                    engine, voice, code = self.voice_for(seg_lang) if self.voice_for else (kokoro, style, lang)
                    try:
                        audio, _ = engine.create(spoken, voice=voice, speed=speed, lang=code)
                        parts.append(audio.astype(np.float32))
                    except ValueError as error:
                        if "Nothing to synthesize" not in str(error):
                            raise
                if parts:
                    samples = join_segments(parts)
                    unit_spoken = " | ".join(t for _, t in segments)
            if samples is None:  # "* * *", "—" etc.: a pause instead of speech
                print(progress_line(self.block, "-", "silence", "", UNSPEAKABLE_PAUSE, 0, unit))
                pieces.append(unspeakable)
                position += len(unspeakable)
                continue
            if pieces and units[number - 1][2] and len(dot_gap):    # "..." before this piece
                pieces.append(dot_gap)
                position += len(dot_gap)
            elif pieces and new_sentence and len(gap):
                pieces.append(gap)
                position += len(gap)
            samples = samples.astype(np.float32)
            last = number == len(units) - 1
            pause = (("dots" if dotted else self.end_pause) if last
                     else "dots" if dotted else "sentence" if units[number + 1][1] else "chunk")
            print(progress_line(self.block, self.role, pause, self.voice_label, len(samples) / SAMPLE_RATE,
                                time.time() - began, unit_spoken), flush=True)
            cue_text = subtitle
            if new_sentence or not self.last_cues:
                self.last_cues.append([position, position + len(samples), cue_text])
            else:  # continuation of a long sentence
                self.last_cues[-1][1] = position + len(samples)
                self.last_cues[-1][2] += " " + cue_text
            pieces.append(samples)
            position += len(samples)
        return np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)


SEGMENT_GAP = 0.06      # seconds between parts of one sentence in different languages


def prepared(narrator, unit, first):
    """Text preparation for one sentence: [(language, spoken text)]; --show-text collects it."""
    if narrator.plain:
        segments = [(narrator.prep_lang, unit)]
    else:
        import text_prep
        segments = text_prep.prepare(unit, narrator.prep_lang, para_start=narrator.para_start and first)
        segments = segments or [(narrator.prep_lang, unit)]
    if narrator.shown is not None and getattr(narrator, "show_only", False):
        import text_prep
        narrator.shown.append((unit, text_prep.show(segments, narrator.book_lang)))
    return segments


def join_segments(parts):
    gap = np.zeros(int(SAMPLE_RATE * SEGMENT_GAP), dtype=np.float32)
    out = []
    for i, part in enumerate(parts):
        if i:
            out.append(gap)
        out.append(part)
    return np.concatenate(out)


def progress_line(block, role, pause, voice, seconds, took, text, expected=None, warning=""):
    """One line per spoken piece: [block] role | pause after it | voice | length | text"""
    exp = f" (expected ~{expected:.1f} s)" if expected is not None else ""
    return (f"  [{block:>7}] {role[:14]:14} | {pause:9} | {voice[:14]:14} | {seconds:4.1f} s audio{exp} "
            f"in {took:4.1f} s | {text[:70]}{'…' if len(text) > 70 else ''}{warning}")


UNSPEAKABLE_PAUSE = 1.0  # seconds of silence for text without anything to pronounce (e.g. "* * *")


def peak_memory_gb():
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024


def srt_time(samples):
    ms = int(round(samples / SAMPLE_RATE * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def subtitle_pieces(text, limit=84):
    """Split a long sentence into subtitle-sized pieces, preferably after punctuation."""
    pieces, rest = [], text.strip()
    while len(rest) > limit:
        cut = max(rest.rfind(", ", 0, limit), rest.rfind("; ", 0, limit), rest.rfind(": ", 0, limit))
        if cut < limit // 3:
            cut = rest.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit - 1
        pieces.append(rest[:cut + 1].strip())
        rest = rest[cut + 1:].strip()
    return pieces + ([rest] if rest else [])


def write_srt(path, cues):
    """Write SubRip subtitles; long sentences are split with time shared by text length."""
    import textwrap
    lines, number = [], 0
    for start, end, text in cues:
        parts = subtitle_pieces(text)
        total = sum(len(p) for p in parts) or 1
        position = start
        for part in parts:
            part_end = end if part is parts[-1] else position + (end - start) * len(part) // total
            number += 1
            width = max(42, (len(part) + 1) // 2 + 6)
            lines += [str(number), f"{srt_time(position)} --> {srt_time(part_end)}",
                      "\n".join(textwrap.wrap(part, width)), ""]
            position = part_end
    partial = path + ".part"
    with open(partial, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    os.replace(partial, path)


def silence(seconds):
    return np.zeros(int(SAMPLE_RATE * seconds), dtype=np.float32)


def write_mp3(path, audio, bitrate, tags):
    import lameenc
    from mutagen.mp3 import EasyMP3

    encoder = lameenc.Encoder()
    encoder.set_bit_rate(bitrate)
    encoder.set_in_sample_rate(SAMPLE_RATE)
    encoder.set_channels(1)
    encoder.set_quality(2)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
    partial = path + ".part"  # only a complete file gets the final name
    with open(partial, "wb") as f:
        f.write(encoder.encode(pcm) + encoder.flush())

    mp3 = EasyMP3(partial)
    if mp3.tags is None:
        mp3.add_tags()
    for key, value in tags.items():
        if value:
            mp3[key] = str(value)
    mp3.save()
    os.replace(partial, path)


def write_aac(path, audio, bitrate, tags, container):
    """AAC with ffmpeg: container "adts" (.aac, no tags possible) or "mp4" (.m4a, with tags)."""
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
    partial = path + ".part"  # only a complete file gets the final name
    command = ["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "-",
               "-c:a", "aac", "-b:a", f"{bitrate}k", "-f", container]
    if container == "mp4":
        command += ["-movflags", "+faststart"]
    if subprocess.run(command + [partial], input=pcm).returncode != 0:
        sys.exit(f"ffmpeg failed while writing {path}")
    if container == "mp4":
        from mutagen.easymp4 import EasyMP4
        m4a = EasyMP4(partial)
        for key, value in tags.items():
            if value:
                m4a[key] = str(value)
        m4a.save()
    os.replace(partial, path)


def write_audio(path, audio, fmt, bitrate, tags):
    if fmt == "mp3":
        write_mp3(path, audio, bitrate, tags)
    else:
        write_aac(path, audio, bitrate, tags, "adts" if fmt == "aac" else "mp4")


# ---------------------------------------------------------------- main

def build_parser():
    ap = argparse.ArgumentParser(
        prog="ebook2audio",
        description="Convert an EPUB into audio files (MP3, AAC or M4A, + SRT subtitles) with Pocket TTS or Kokoro TTS.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Pocket voices (default engine):\n"
            "  male:   juergen (text, German), alba (text, English), george (English), peter, charles\n"
            "  female: caro_davy (headings), eponine, vera, anna   - also: male, female\n"
            "Kokoro voices: German martin (text), victoria (headings); English e.g. am_michael, bf_emma,\n"
            "  mixes like bf_emma:0.5+am_michael:0.5\n\n"
            "Voices from the book: <meta name=\"ebook2audio:voices\" content=\"narrator=male_1; heading=female_1;\n"
            "  Hiob=male_2\"/> in the OPF, <span data-speaker=\"Hiob\">“...”</span> in the text,\n"
            "  <span data-speed=\"0.85\">“word”</span> (see prepare_ebook.readme; -v, -H, --voice-map override it)\n\n"
            "Examples:\n"
            "  ebook2audio buch.epub -l de --dry-run\n"
            "  ebook2audio buch.epub -l de --testrun --chapters 1\n"
            "  ebook2audio buch.epub -l de\n"
            "  ebook2audio buch.epub -l de -v female -H charles --voice-map voice_male_1=peter\n"
            "  ebook2audio buch.epub -l de --engine kokoro\n"
            "  ebook2audio book.epub -l en-us\n"
            "  ebook2audio buch.epub -l de --resume          (continue after an abort)\n"
            "  ebook2audio buch.epub -l de --format m4a --original original.epub --create-m4b\n"
            "  ebook2audio buch.epub -l de --sync-only --original original.epub"
        ),
    )
    ap.add_argument("epub", nargs="?", help="EPUB file to convert")
    ap.add_argument("-l", "--lang", choices=["de", "en-us", "en-gb"],
                    help="language of the book (required): de, en-us or en-gb")
    ap.add_argument("--list-voices", action="store_true",
                    help="list the voices of the engine (built-in names, gender, language, slots male_1 ... "
                         "female_4) and stop; no EPUB needed")
    ap.add_argument("-e", "--engine", choices=["pocket", "kokoro"], default="pocket",
                    help="TTS engine from ~/ebook2audio/tts-engine (default: pocket)")
    ap.add_argument("-o", "--outdir", help="output folder (default: ~/ebook2audio/output/<book title>)")
    ap.add_argument("-v", "--voice", default=None,
                    help="narrator voice (default: pocket juergen / English alba; kokoro martin / English "
                         "am_michael:0.6+bf_alice:0.4)")
    ap.add_argument("-H", "--heading-voice", default=None,
                    help="voice for headings (default: pocket caro_davy; kokoro victoria / English af_bella:0.8+bf_alice:0.2)")
    ap.add_argument("--voice-map", default=None,
                    help="override voices of the book, e.g. Hiob=charles,Zitat=female_4 (or voice_male_1=charles)")
    ap.add_argument("-s", "--speed", type=float, default=1.0, help="speed for body text, Kokoro only (default: 1.0)")
    ap.add_argument("--heading-speed", type=float, default=None, help="speed for headings, Kokoro only (default: same as -s)")
    ap.add_argument("--heading-pause", type=float, default=1.0, help="extra pause before/after headings in s, on top of the paragraph pause (default: 1.0)")
    ap.add_argument("--paragraph-pause", type=float, default=1.5, help="pause after paragraphs in s (default: 1.5)")
    ap.add_argument("--sentence-pause", type=float, default=1.0, help="pause between sentences in s (default: 1.0)")
    ap.add_argument("--dot-pause", type=seconds_arg, default=None, metavar="SECONDS",
                    help='pause at "...", "...." and "…" in s, e.g. 3 or 3s (default: the paragraph pause; 0 = no pause)')
    ap.add_argument("--max-minutes", type=float, default=25.0, help="split chapters longer than this (estimated, default: 25)")
    ap.add_argument("--format", choices=["mp3", "aac", "m4a"], default="mp3",
                    help="audio format of the chapter files: mp3, aac (plain AAC, no tags) or m4a (AAC with tags) "
                         "(default: mp3)")
    ap.add_argument("--bitrate", type=int, default=160, choices=[32, 48, 64, 96, 128, 160],
                    help="kbit/s for MP3 or AAC (default: 160)")
    ap.add_argument("--title", help="override the book title used in file names")
    ap.add_argument("--chapters", help="only these chapters, e.g. 3 or 2-5 or 1,4,7 (numbers from the 'ch' column of --dry-run)")
    ap.add_argument("--dry-run", action="store_true", help="only list the planned files, lengths and voice hints, no audio")
    ap.add_argument("--testrun", action="store_true",
                    help="only the first ~minute of each chapter, files start with 'TESTRUN - '")
    ap.add_argument("--testrun-seconds", type=float, default=60, help="length per chapter in testrun (default: 60)")
    ap.add_argument("--no-srt", action="store_true",
                    help="do not write a subtitle file (.srt) next to each audio file (then there is no sync either)")
    ap.add_argument("--original", metavar="EPUB",
                    help="the original EPUB (if the audio is made from a TTS version): after the audio, the subtitles "
                         "are synced with its text and its illustrations are found (folder original/); "
                         "without it the EPUB being read counts as the original")
    ap.add_argument("--sync-only", action="store_true",
                    help="no audio: only sync the existing subtitles with the original text and find the "
                         "illustrations (as after the audio)")
    ap.add_argument("--show-text", action="store_true",
                    help="no audio: print what the TTS will say for each sentence (after the text preparation), "
                         "for the chosen --chapters; parts in another language are marked like ⟨en: ...⟩")
    ap.add_argument("--plain-text", action="store_true",
                    help="no text preparation (numbers, abbreviations, foreign scripts ... are read as written)")
    ap.add_argument("--detect-english", action="store_true",
                    help="German books: find English sentences and words without lang tag and read them in English "
                         "(single words get a German spelling); off by default, the English word list always applies")
    ap.add_argument("--resume", action="store_true",
                    help="skip files that already exist with a size > 0 (continue an aborted run)")
    ap.add_argument("--create-m4b", action="store_true",
                    help="at the end, make one M4B audiobook in <output>/komplett/: chapters, the cover (square), "
                         "the text as subtitle track and the illustrations; AAC and M4A are not encoded again; "
                         "with --resume existing files are used, nothing is read again if all are there")
    ap.add_argument("--join", choices=["mp3"],
                    help="at the end, join all chapter MP3s into one MP3 with chapter marks in <output>/komplett/ "
                         "(needs --format mp3)")
    return ap


def resolve_defaults(args, book_voices=None, problems=None):
    """Fill in the voices: -v / -H, else the book's voice table, else the engine default.
    args.voice_notes collects the info/warnings about where the voices come from."""
    args.book_voices = dict(book_voices or {})
    args.voice_notes = [f"WARNING: {p}" for p in (problems or [])]
    args.voice_map = parse_voice_map(args.voice_map) if isinstance(args.voice_map, (str, type(None))) else args.voice_map
    book_narrator, book_heading = args.book_voices.pop("narrator", None), args.book_voices.pop("heading", None)
    args.book_roles = {"narrator": book_narrator, "heading": book_heading}
    args.given_roles = {"narrator": args.voice, "heading": args.heading_voice}
    args.defaulted = set()
    for attr, role, book_value in (("voice", "narrator", book_narrator), ("heading_voice", "heading", book_heading)):
        given = getattr(args, attr)
        if given and book_value:
            args.voice_notes.append(f"WARNING: {'-v' if attr == 'voice' else '-H'} {given} overrides the book's "
                                    f"{role} voice ({book_value})")
        elif book_value:
            setattr(args, attr, resolve_slot(book_value, args))
            args.defaulted.add(attr + ":book")
        else:
            args.defaulted.add(attr) if not given else None
    for name, value in args.voice_map.items():
        if name in args.book_voices:
            args.voice_notes.append(f"WARNING: --voice-map {name}={value} overrides the book ({args.book_voices[name]})")
    if args.book_voices or book_narrator or book_heading:
        table = "; ".join(f"{k}={v}" for k, v in ([("narrator", book_narrator), ("heading", book_heading)]
                                                    if book_narrator or book_heading else []) if v)
        table = "; ".join(filter(None, [table] + [f"{k}={v}" for k, v in args.book_voices.items()]))
        args.voice_notes.insert(0, f"INFO: voices taken from the book: {table}")
    if args.engine == "pocket":
        import pocket_engine
        default = pocket_engine.DEFAULT_VOICE if args.lang == "de" else pocket_engine.DEFAULT_VOICE_EN
        for attr in ("voice", "heading_voice"):          # "male" follows the language
            if (getattr(args, attr) or "").strip().lower() in ("male", "mann"):
                setattr(args, attr, default)
        args.voice = pocket_engine.voice_name(args.voice or default)
        args.heading_voice = pocket_engine.voice_name(args.heading_voice or pocket_engine.DEFAULT_HEADING_VOICE)
        args.voice_map = {k: (v if SLOT.fullmatch(v) else pocket_engine.voice_name(v)) for k, v in args.voice_map.items()}
    elif args.lang == "de":
        args.voice = args.voice or "martin"
        args.heading_voice = args.heading_voice or "victoria"
    else:
        args.voice = args.voice or "am_michael:0.6+bf_alice:0.4"
        args.heading_voice = args.heading_voice or "af_bella:0.8+bf_alice:0.2"
    return args


def settings_lines(args):
    """The settings this run uses, defaults marked."""
    def mark(name):
        return " (from the book)" if name + ":book" in args.defaulted else (" (default)" if name in args.defaulted else "")
    pocket = args.engine == "pocket"
    gender = lambda v: ""
    if pocket:
        import pocket_engine
        gender = lambda v: (" male" if v in pocket_engine.MALE_VOICES else
                            " female" if v in pocket_engine.FEMALE_VOICES else "")
    lines = [
        f"Engine:          {args.engine}" + (" (default)" if pocket else "") + f"  ({os.path.join(ENGINE_DIR, 'pocket-tts' if pocket else 'kokoro')})",
        f"Language:        {args.lang}",
        f"Narrator voice:  {args.voice}{gender(args.voice)}{mark('voice')}",
        f"Heading voice:   {args.heading_voice}{gender(args.heading_voice)}{mark('heading_voice')}",
        "Speed:           " + ("- (Pocket has no speed setting)" if pocket else
                                f"{args.speed:g}, headings {args.heading_speed or args.speed:g}")
        + f", data-speed words: {'short pause around them' if pocket else f'speed {SLOW_SPEED:g} unless set'}",
        f"Pauses:          sentence {args.sentence_pause:g} s, paragraph {args.paragraph_pause:g} s, "
        f"heading +{args.heading_pause:g} s, dots {args.dot_pause:g} s, voice switch {SWITCH_PAUSE:g} s" + (", comma cut 0.35 s" if pocket else ""),
        f"Split files at:  {args.max_minutes:g} min, {args.format.upper()} {args.bitrate} kbit/s",
        "Sync:            " + ("- (--no-srt)" if args.no_srt else
                               f"subtitles + illustrations from {os.path.basename(args.original or args.epub)}"
                               + ("" if args.original else " (no --original: the book being read)")),
        "Text:            " + ("as written (--plain-text)" if args.plain_text else "prepared, English detection "
                               + ("on" if args.detect_english else "off (--detect-english)" if args.lang == "de"
                                  else "-")),
        f"Chapters:        {args.chapters or 'all'}",
    ]
    if args.create_m4b:
        lines.append("M4B:             one M4B with chapters, cover, subtitles and illustrations in <output>/komplett/"
                     + (" (not in testrun)" if args.testrun else ""))
    if args.join:
        lines.append(f"Join:            one {args.join.upper()} with chapters in <output>/komplett/"
                     + (" (not in testrun)" if args.testrun else ""))
    mode = [m for m, on in (("testrun", args.testrun), ("resume", args.resume), ("dry run", args.dry_run),
                            ("no subtitles", args.no_srt)) if on]
    if mode:
        lines.append(f"Mode:            {', '.join(mode)}")
    return lines


def hint_lines(chapters, args):
    """Narrator, heading and the voice hints found in the book, each with the voice it gets."""
    role_lines = []
    for role, voice in (("narrator", args.voice), ("heading", args.heading_voice)):
        book = getattr(args, "book_roles", {}).get(role)
        given = getattr(args, "given_roles", {}).get(role)
        option = "-v" if role == "narrator" else "-H"
        if given and book:
            role_lines.append(f"  {role:16} {'':4} {'':10} -> {voice}  ({option}, overrides the book's {book})")
        elif given:
            role_lines.append(f"  {role:16} {'':4} {'':10} -> {voice}  ({option})")
        elif book and SLOT.fullmatch(book):
            role_lines.append(f"  {role:16} {'':4} {'':10} -> {book} -> {voice}")
        elif book:
            role_lines.append(f"  {role:16} {'':4} {'':10} -> {voice}")
        else:
            role_lines.append(f"  {role:16} {'':4} {'':10} -> {voice}  (default)")
    counts, speakers, bad = book_hints(chapters)
    unused = [n for n in args.book_voices if "speaker:" + n not in counts]
    notes = list(getattr(args, "voice_notes", []))
    if unused:
        notes.append("INFO: in the voice table but not in the text: " + ", ".join(unused))
    if not counts and not bad:
        return notes + ["Voices:"] + role_lines + ["  no voice hints in the text (one narrator voice)"]
    lines = ["Voices:"] + role_lines
    for key, count in counts.items():
        if key.startswith("speaker:"):
            name = key[8:]
            voice = speaker_voice(name, args)
            source = args.voice_map.get(name) or args.book_voices.get(name)
            if voice:
                own = " (--voice-map)" if name in args.voice_map else ""
                slot = f"{source} -> " if SLOT.fullmatch(source or "") else ""
                lines.append(f"  {name:16} {count:4d} passage(s) -> {slot}{voice}{own}")
            else:
                lines.append(f"  WARNING: speaker '{name}' ({count} passage(s), first in '{speakers[key][:40]}') "
                             f"has no voice in the book's table -> narrator. Add it to ebook2audio:voices "
                             f"or use --voice-map {name}=male_2")
            continue
        if key == "[slow]":
            lines.append(f"  data-speed       {count:4d} word(s)")
        else:
            own = " (--voice-map)" if key in args.voice_map else ""
            who = ", ".join(speakers.get(key, []) if isinstance(speakers.get(key), list) else [])
            who = f"  ({who[:60]}{'…' if len(who) > 60 else ''})" if who else ""
            lines.append(f"  {key:16} {count:4d} passage(s) -> {hint_voice(key, args):14}{own}{who}")
    if args.engine == "kokoro":
        installed = set(german_voices()) | set(load_voice_names(MODELS["default"][1]))
        used = {args.voice, args.heading_voice} | {hint_voice(k, args) for k in counts if k != "[slow]"}
        for voice in sorted(v for v in used if v and "+" not in v and ":" not in v and v not in installed):
            lines.append(f"  WARNING: Kokoro voice '{voice}' is not installed: kokoro-{voice}.onnx and voices-{voice}.npz "
                         f"must both be in {KOKORO_DIR}")
    lines = notes + lines
    for tag in sorted(set(bad)):
        unknown = re.match(r"\[voice_unknown_([^|\]]*)", tag)
        shown = f'data-voice="{unknown.group(1)}"' if unknown else tag
        lines.append(f"  WARNING: invalid {shown} ({bad.count(tag)}x): read by the narrator - check the spelling")
    return lines


def print_lines(lines):
    if os.environ.get("E2A_SETTINGS_SHOWN"):
        return
    for line in lines:
        print(line)
    print(flush=True)


class Voices:
    """Resolves narrator, heading and hint voices once and speaks the pieces of a block."""

    def __init__(self, narrator, args):
        self.narrator, self.args, self.cache = narrator, args, {}
        self.book_lang = "de" if args.lang == "de" else "en"
        narrator.book_lang = self.book_lang

    def for_language(self, spec, lang):
        """The voice 'spec' in another language: Pocket keeps the voice; Kokoro takes the voice with the
        same slot (male_1 ...) in the other language's model."""
        if self.args.engine == "pocket":
            return self.narrator.for_language(spec, lang)
        engine, style, code = self.get(spec)
        if lang not in ("de", "en") and lang not in KOKORO_OTHER:
            lang = self.book_lang                      # Dutch: no Kokoro voice, read in the book's language
        if code[:2] == lang:
            return engine, style, code
        key = ("lang", spec, lang)
        if key not in self.cache:
            other = slot_in_language(spec, lang, self.args)
            if other not in getattr(self, "noted", set()):
                print(f"Note: Kokoro reads {LANGUAGE_NAMES[lang]} parts with '{other}' (same slot as '{spec}').")
                self.noted = getattr(self, "noted", set()) | {other}
            e2, s2, _ = self.narrator.resolve_voice(other)
            if lang == "de":
                code2 = "de"
            elif lang == "en":
                code2 = self.args.lang if self.args.lang != "de" else "en-us"
            else:
                code2 = KOKORO_OTHER[lang][0]
            self.cache[key] = (e2, s2, code2)
        return self.cache[key]

    def get(self, spec):
        if spec not in self.cache:
            engine, style, german = self.narrator.resolve_voice(spec)
            self.cache[spec] = (engine, style, "de" if german else self.args.lang)
        return self.cache[spec]

    def speak_block(self, kind, text, heading_speed):
        """Audio and cues for one paragraph or heading, with voice hints and [slow] words."""
        args, narrator = self.args, self.narrator
        if kind == "heading":
            pieces = [(None, strip_hints(text), False)]
        else:
            pieces = split_hints(text) or [(None, strip_hints(text), False)]
        audio, cues, position = [], [], 0
        languages = [self.book_lang]
        expanded = []                     # pieces split at [lang xx] markers
        for key, part, slow in pieces:
            for piece_lang, sub in split_languages(part, languages, self.book_lang):
                expanded.append((key, sub, slow, piece_lang))
        pieces = [(k, p, s) for k, p, s, _ in expanded] or pieces
        piece_langs = [lang for _, _, _, lang in expanded] or [self.book_lang] * len(pieces)
        for number, (key, part, slow) in enumerate(pieces):
            if kind == "heading":
                spec, role, speed = args.heading_voice, "heading", heading_speed
            elif key:
                spec, role, speed = hint_voice(key, args), key.replace("speaker:", ""), args.speed
            else:
                spec, role, speed = args.voice, "narrator", args.speed
            last = number == len(pieces) - 1
            following = None if last else pieces[number + 1]
            if last:
                narrator.end_pause = "heading" if kind == "heading" else "paragraph"
            elif slow or following[2]:
                narrator.end_pause = "slow"
            else:
                narrator.end_pause = ("sentence" if new_sentence_after(part, following[1], following[0] != key)
                                      else "switch")
            if audio:                                   # pause before this piece
                previous = pieces[number - 1]
                if narrator.ends_dotted and narrator.dot_pause > 0:
                    gap = narrator.dot_pause
                elif slow or previous[2]:
                    gap = SLOW_PAUSE
                elif new_sentence_after(previous[1], part, previous[0] != key):
                    gap = args.sentence_pause
                else:
                    gap = SWITCH_PAUSE
                audio.append(silence(gap))
                position += len(audio[-1])
            engine, style, lang = self.get(spec)
            narrator.prep_lang = piece_langs[number]
            narrator.para_start = number == 0
            narrator.voice_for = (lambda l, s=spec: self.for_language(s, l))
            narrator.role = role + (" slow" if slow else "")
            narrator.voice_label = spec
            spoken = part
            if slow:
                word = part.strip("„“”\"'‚‘’»«()[] ")
                if args.engine == "kokoro":             # Kokoro reads a lone quoted word better as ". word"
                    spoken, speed = f". {word}", speed * slow
                else:
                    spoken = word
            pause = narrator.sentence_pause
            if slow:
                narrator.sentence_pause = 0          # ". word" must stay one piece
            samples = narrator.speak(engine, style, spoken, speed, lang)
            narrator.sentence_pause = pause
            for start, end, cue_text in narrator.last_cues:
                cues.append((position + start, position + end, part if slow else cue_text))
            audio.append(samples)
            position += len(samples)
        if kind == "heading" and len(cues) > 1:         # a heading is one subtitle, even with several sentences
            cues = [(cues[0][0], cues[-1][1], " ".join(c[2] for c in cues))]
        if kind == "text" and len(cues) > 1:            # pieces of one sentence share a subtitle
            merged = [list(cues[0])]
            for start, end, cue_text in cues[1:]:
                if not new_sentence_after(merged[-1][2], cue_text):
                    merged[-1][1] = end
                    merged[-1][2] += " " + cue_text
                else:
                    merged.append([start, end, cue_text])
            cues = [tuple(c) for c in merged]
        narrator.last_cues = cues
        if kind == "text" and narrator.ends_dotted and narrator.dot_pause > args.paragraph_pause:
            audio.append(silence(narrator.dot_pause - args.paragraph_pause))   # longer than the paragraph pause
        return np.concatenate(audio) if audio else silence(0)


# Pocket built-in voices: gender and language model (all others are English); from the names and their sources
POCKET_GENDER = {
    "male": ["juergen", "alba", "peter_yearsley", "charles", "george", "michael", "paul", "marius", "javert", "jean",
             "bill_boerst", "stuart_bell", "giovanni", "rafael", "daan"],
    "female": ["caro_davy", "eponine", "vera", "anna", "fantine", "azelma", "mary", "jane", "eve", "cosette",
               "lola", "estelle"]}
POCKET_LANGUAGE = {"juergen": "German", "giovanni": "Italian", "lola": "Spanish", "rafael": "Portuguese",
                   "daan": "Dutch", "estelle": "French"}


def list_voices(args):
    """--list-voices: the voices of the engine and which voice each slot (male_1 ...) stands for."""
    langs = [args.lang] if args.lang else ["de", "en-us"]
    if args.engine == "pocket":
        import pocket_engine
        try:
            from pocket_tts.utils.utils import _ORIGINS_OF_PREDEFINED_VOICES as origins
        except ImportError:
            sys.exit("Pocket TTS is not installed: bash ~/ebook2audio/tts-engine/install_pocket.sh")
        gender = {v: g for g, names in POCKET_GENDER.items() for v in names}
        print("Pocket TTS: built-in voices (no login needed). Any of them can be used with -v, -H or in the voice table.")
        print("All voices can speak every language; the voice's own language is where it sounds most natural.\n")
        print(f"  {'voice':16} {'gender':8} {'language':11} source")
        for name in sorted(origins, key=lambda n: (POCKET_LANGUAGE.get(n, "English") != "German",
                                                    gender.get(n, "?"), n)):
            source = re.sub(r"^.*?tts-voices/|\.(?:wav|safetensors)$", "", str(origins[name] or ""))
            print(f"  {name:16} {gender.get(name, '?'):8} {POCKET_LANGUAGE.get(name, 'English'):11} {source}")
        print("\nDefaults: narrator juergen (German) / alba (English), headings caro_davy")
        print("Short names: " + ", ".join(f"{k} = {v}" for k, v in pocket_engine.ALIASES.items()))
    else:
        print("Kokoro: installed voices")
        print("  German:  " + (" ".join(german_voices()) or "- (bash ~/ebook2audio/tts-engine/install_kokoro.sh)"))
        print("  English: am_* / bm_* (male), af_* / bf_* (female), e.g. " + " ".join(
            SLOT_VOICES[("kokoro", "en")]["male"][:3] + SLOT_VOICES[("kokoro", "en")]["female"][:3]))
    print("\nSlots for the voice table of a book (meta ebook2audio:voices, e.g. \"Anna=female_2\"):")
    for lang in langs:
        key = "de" if lang == "de" else "en"
        slots = kokoro_german_slots() if (args.engine, key) == ("kokoro", "de") else SLOT_VOICES[(args.engine, key)]
        print(f"  {LANGUAGE_NAMES[key]}:")
        for g in ("male", "female"):
            print("    " + "  ".join(f"{g}_{k}={v}" for k, v in enumerate(slots[g], 1)))


def join_name(book_title, author):
    import join_audio
    return join_audio.safe_name(f"{author} - {book_title}" if author else book_title)


def epub_cover(path, outdir):
    """The book's cover image as a file (for the M4B), or None."""
    import ebooklib
    from ebooklib import epub
    try:
        book = epub.read_epub(path, options={"ignore_ncx": True})
    except Exception:
        return None
    image = None
    for item in book.get_items():
        if item.get_type() == ebooklib.ITEM_COVER or "cover-image" in (getattr(item, "properties", None) or []):
            image = item
            break
    if image is None:
        meta = book.get_metadata("OPF", "cover")
        cover_id = meta[0][1].get("content") if meta else None
        image = book.get_item_with_id(cover_id) if cover_id else None
    if image is None or not image.media_type.startswith("image/"):
        return None
    target = os.path.join(outdir, "komplett", "cover" + (".png" if "png" in image.media_type else ".jpg"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(image.get_content())
    return target


def join_book(args, all_paths, outdir, book_title=None, author=None):
    """--create-m4b / --join mp3: all chapter files of the book (in order) -> one file in <outdir>/komplett/."""
    import join_audio
    present = [p for p in all_paths if os.path.isfile(p) and os.path.getsize(p) > 0]
    missing = len(all_paths) - len(present)
    if not present:
        print("Join: no audio files found, nothing joined.")
        return
    if missing:
        print(f"WARNING: {missing} of {len(all_paths)} chapter file(s) are missing, the joined file is incomplete "
              "(make them with --resume)")
    if args.create_m4b:
        cover = epub_cover(args.original or args.epub, outdir) or epub_cover(args.epub, outdir)
        join_audio.join_audio(present, outdir, "m4b", cover, bitrate=args.bitrate, language=args.lang[:2],
                              album=book_title, artist=author)
        if cover:
            os.remove(cover)
    if args.join == "mp3":
        join_audio.join_audio(present, outdir, "mp3", album=book_title, artist=author)


def sync_original(args, outdir):
    """Subtitles with the original text + illustrations (helpers/sync_text_figures.py) -> <outdir>/original/."""
    if args.no_srt:
        print("Sync: left out (--no-srt, there are no subtitles to sync)")
        return True
    original = args.original or args.epub
    command = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "helpers",
                                            "sync_text_figures.py"), outdir, original]
    if args.original:
        command += ["--tts", args.epub]           # illustrations from the TTS version
    if args.testrun:
        command.append("--testrun")
    print(f"\nSync with the original text and illustrations: {os.path.basename(original)}"
          + ("" if args.original else " (no --original: the book being read)"), flush=True)
    if subprocess.run(command).returncode != 0:
        print("WARNING: sync failed, the subtitles keep the TTS text and there are no illustrations")
        return False
    return True


def main():
    ap = build_parser()
    if len(sys.argv) == 1:
        ap.print_help()
        sys.exit(0)
    args = ap.parse_args()
    if args.dot_pause is None:
        args.dot_pause = args.paragraph_pause
    if args.list_voices:
        list_voices(args)
        return
    if not args.epub or not args.lang:
        ap.error("the EPUB file and -l/--lang are required (or use --list-voices)")
    if not os.path.exists(args.epub):
        sys.exit(f"Error: file not found: {args.epub}")
    if args.original and not os.path.exists(args.original):
        sys.exit(f"Error: file not found: {args.original}")
    if args.join == "mp3" and args.format != "mp3":
        ap.error("--join mp3 needs --format mp3 (AAC and M4A files: use --create-m4b)")
    if args.sync_only and args.no_srt:
        ap.error("--sync-only needs the subtitles, it cannot be used with --no-srt")
    resolve_defaults(args, *read_voice_table(args.epub))
    import text_prep
    text_prep.DETECT_ENGLISH = args.detect_english and args.lang == "de"
    pocket = args.engine == "pocket"
    print_lines(["Settings"] + ["  " + line for line in settings_lines(args)])

    book_title, author, chapters = read_book(args.epub)
    book_title = args.title or book_title
    if not chapters:
        sys.exit("Error: no readable text found in this EPUB.")
    for chapter in chapters:
        chapter["name"] = strip_hints(chapter["name"])
    print_lines(hint_lines(chapters, args))

    selection = set(parse_chapter_selection(args.chapters, len(chapters)))
    files, width = plan_files(chapters, args)

    def file_name(f, suffix):
        prefix = "TESTRUN - " if args.testrun else ""
        return f"{prefix}{book_title} - {f['number']:0{width}d} - {f['chapter']['name']}{suffix}"

    if args.show_text:
        show_text(chapters, selection, args)
        warnings = language_lines(chapters, selection, args)
        if warnings:
            print()
            print("\n".join(warnings) + "\n", flush=True)
        return

    if args.dry_run:
        print(f"Title:  {book_title}")
        print(f"Author: {author or '-'}")
        print(f"Chapters: {len(chapters)}, planned files: {len(files)} (lengths estimated)\n")
        print(f"  {'ch':>{len(str(len(chapters)))}}  {'length':>9}  file")
        for f in files:
            if f["chapter_number"] in selection:
                print(f"  {f['chapter_number']:>{len(str(len(chapters)))}}  {f['seconds'] / 60:5.1f} min  "
                      f"{safe_filename(file_name(f, f['suffix']), 200)}.{args.format}")
        total = sum(f["seconds"] for f in files)
        print(f"\nTotal: about {total / 3600:.1f} hours of audio")
        print(f"Output: {os.path.abspath(args.outdir or os.path.join(OUTPUT, safe_filename(book_title)))}")
        if not args.no_srt:
            print(f"Sync:   original/ (subtitles with the text of {os.path.basename(args.original or args.epub)}, "
                  "illustrations)")
        if args.create_m4b and not args.testrun:
            print(f"M4B:    komplett/{join_name(book_title, author)}.m4b (chapters, cover, subtitles, illustrations)")
        if args.join and not args.testrun:
            print(f"Joined: komplett/{join_name(book_title, author)}.{args.join} (all chapters, with chapter marks)")
        warnings = language_lines(chapters, selection, args)
        if warnings:
            print()
            print("\n".join(warnings) + "\n", flush=True)
        return

    warnings = language_lines(chapters, selection, args, examples=False)
    if warnings:
        print("\n".join(warnings) + "\n", flush=True)

    outdir = args.outdir or os.path.join(OUTPUT, safe_filename(book_title))
    all_paths = [os.path.join(outdir, safe_filename(file_name(f, f["suffix"]), 200) + "." + args.format)
                 for f in files]
    if args.sync_only:
        if not os.path.isdir(outdir):
            sys.exit(f"Error: no output folder {outdir} (make the audio first)")
        if not sync_original(args, outdir):
            sys.exit(1)
        return
    if (args.join or args.create_m4b) and args.resume and not args.testrun and all(
            os.path.isfile(p) and os.path.getsize(p) > 0 for p, f in zip(all_paths, files)
            if f["chapter_number"] in selection):
        print("All files of the selection exist (--resume), nothing to read.")
        write_levels(outdir, files, all_paths)
        synced = sync_original(args, outdir)
        join_book(args, all_paths, outdir, book_title, author)
        if not synced:
            sys.exit("The sync failed (see above); repeat it with --sync-only.")
        return

    heading_speed = args.heading_speed or args.speed
    if pocket:
        import pocket_engine
        if args.speed != 1.0 or (args.heading_speed or 1.0) != 1.0:
            print("Note: Pocket TTS has no speed setting, -s / --heading-speed are ignored.")
        narrator = pocket_engine.PocketNarrator(args.lang)
    else:
        narrator = Narrator()
    narrator.sentence_pause = args.sentence_pause
    narrator.dot_pause = args.dot_pause
    narrator.plain = args.plain_text
    voices = Voices(narrator, args)
    voices.get(args.voice)                       # fails early if a voice is unknown
    voices.get(args.heading_voice)
    counts, _, _ = book_hints(chapters)
    for key in counts:
        if key != "[slow]":
            voices.get(hint_voice(key, args))

    outdir = args.outdir or os.path.join(OUTPUT, safe_filename(book_title))
    os.makedirs(outdir, exist_ok=True)
    write_levels(outdir, files, all_paths)

    selected = [f for f in files if f["chapter_number"] in selection]
    if args.testrun:
        selected = [f for f in selected if f["first_part"]]  # one short sample per chapter
        test_samples = int(args.testrun_seconds * SAMPLE_RATE)
        print(f"TESTRUN: about {args.testrun_seconds:.0f} s per chapter")

    print(f"Book: {book_title} | files: {len(selected)} of {len(files)} | output: {outdir}/")
    run_start = time.time()

    for f in selected:
        chapter = f["chapter"]
        suffix = "" if args.testrun else f["suffix"]
        name = file_name(f, suffix)
        path = os.path.join(outdir, safe_filename(name, 200) + "." + args.format)
        if args.resume and not args.testrun and os.path.isfile(path) and os.path.getsize(path) > 0:
            print(f"skip (exists): {os.path.basename(path)}")
            continue
        print(f"\n{time.strftime('%H:%M:%S')}  START [{f['number']:0{width}d}/{len(files):0{width}d}] "
              f"{chapter['name']}{suffix}")
        file_start = time.time()

        buffer, buffer_len, last_kind, cues = [], 0, None, []
        for count, index in enumerate(f["blocks"], 1):
            kind, text = chapter["blocks"][index]
            narrator.block = f"{count}/{len(f['blocks'])}"
            if kind == "heading":
                segment = [] if last_kind == "heading" else [silence(args.heading_pause)]
                speech_offset = sum(len(s) for s in segment)
                segment += [voices.speak_block(kind, text, heading_speed),
                            silence(args.heading_pause + args.paragraph_pause)]
            else:
                speech_offset = 0
                segment = [voices.speak_block(kind, text, heading_speed), silence(args.paragraph_pause)]
            segment_cues = [(buffer_len + speech_offset + s, buffer_len + speech_offset + e, t)
                            for s, e, t in narrator.last_cues]
            segment_len = sum(len(s) for s in segment)

            # keep the testrun below the limit: keep the whole sentences of the crossing block that fit
            if args.testrun and buffer_len + segment_len > test_samples:
                remaining = test_samples - buffer_len
                if kind == "text":
                    fitting = [cue for cue in narrator.last_cues if cue[1] <= remaining]
                    if fitting:
                        used = fitting[-1][1]
                        buffer.append(np.concatenate(segment)[:used])
                        cues += [(buffer_len + s, buffer_len + e, t) for s, e, t in fitting]
                        buffer_len += used
                    else:                    # not even one sentence fits: cut it with a short fade-out
                        audio = np.concatenate(segment)[:max(remaining, int(20 * SAMPLE_RATE))].copy()
                        fade = min(len(audio), int(0.3 * SAMPLE_RATE))
                        audio[len(audio) - fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
                        cues += [(buffer_len + s, min(buffer_len + e, buffer_len + len(audio)), t)
                                 for s, e, t in narrator.last_cues if s < len(audio)]
                        buffer.append(audio)
                        buffer_len += len(audio)
                if buffer_len == 0:  # nothing at all yet: hard cut with a short fade-out
                    audio = np.concatenate(segment)[:test_samples].copy()
                    fade = min(len(audio), int(0.3 * SAMPLE_RATE))
                    audio[len(audio) - fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
                    buffer.append(audio)
                    buffer_len = len(audio)
                break

            buffer += segment
            buffer_len += segment_len
            cues += segment_cues
            last_kind = kind

        audio = np.concatenate(buffer) if buffer else silence(0.1)
        write_audio(path, audio, args.format, args.bitrate, {
            "title": f"{'TESTRUN - ' if args.testrun else ''}{chapter['name']}{suffix}",
            "album": book_title,
            "artist": author,
            "tracknumber": f["number"],
            "genre": "Audiobook",
        })
        if not args.no_srt:
            write_srt(os.path.splitext(path)[0] + ".srt", cues)
        print(f"   saved: {os.path.basename(path)} ({len(audio) / SAMPLE_RATE / 60:.1f} min)"
              f"{'' if args.no_srt else ' + .srt'}")
        print(f"{time.strftime('%H:%M:%S')}  END   [{f['number']:0{width}d}/{len(files):0{width}d}] "
              f"({(time.time() - file_start) / 60:.1f} min, peak memory {peak_memory_gb():.1f} GB)")

    print(f"\nFinished: {len(selected)} file(s) in {outdir}/ ({(time.time() - run_start) / 60:.1f} min total)")
    if pocket and narrator.suspicious:
        print(f"\nWARNING: {len(narrator.suspicious)} piece(s) may be cut off (listen to these places):")
        for text in narrator.suspicious:
            print(f"  - {text[:100]}")
    synced = sync_original(args, outdir)
    if (args.join or args.create_m4b) and not args.testrun:
        join_book(args, all_paths, outdir, book_title, author)
    if not synced:
        sys.exit("The audio files are finished, but the sync failed (see above); repeat it with --sync-only.")


if __name__ == "__main__":
    main()
