"""Pocket TTS (Kyutai) narrator for ebook2audio: same interface as its Kokoro Narrator.

Runs in the Pocket environment (~/ebook2audio/tts-engine/pocket-tts/.venv); ebook2audio switches to it by itself.
"""
import re
import sys
import time

import numpy as np

SAMPLE_RATE = 24000

# the voices picked for the video workflow (all built in, no login needed); any other built-in name works too
MALE_VOICES = ["juergen", "alba", "peter_yearsley", "charles", "george"]
FEMALE_VOICES = ["caro_davy", "eponine", "vera", "anna"]
ALIASES = {"male": "juergen", "mann": "juergen", "female": "caro_davy", "frau": "caro_davy",
           "peter": "peter_yearsley", "caro": "caro_davy", "jürgen": "juergen", "jurgen": "juergen"}
DEFAULT_VOICE = "juergen"           # body text, German
DEFAULT_VOICE_EN = "alba"           # body text, English
DEFAULT_HEADING_VOICE = "caro_davy"  # headings

MAX_CHARS = 140          # longer sentences are cut at commas: Pocket drops endings of long inputs
COMMA_PAUSE = 0.35       # seconds where a sentence was cut at a comma
CHARS_PER_SECOND = 14.0  # first guess of the speaking rate, replaced by the measured one
RETRIES = 3              # new attempts for pieces that look cut off


MAX_MODELS = 3          # Pocket models kept in memory at the same time (the book's language always stays)
MODEL_LANGUAGES = {"de": "german", "en": "english", "fr": "french", "es": "spanish", "it": "italian",
                   "pt": "portuguese", "nl": "dutch"}


def voice_name(spec):
    name = spec.strip().lower().replace(" ", "_")
    return ALIASES.get(name, name)


def all_voices():
    from pocket_tts.utils.utils import _ORIGINS_OF_PREDEFINED_VOICES
    return list(_ORIGINS_OF_PREDEFINED_VOICES)


def voice_help():
    return (f"male: {', '.join(MALE_VOICES)} (default {DEFAULT_VOICE}, English {DEFAULT_VOICE_EN}) | "
            f"female: {', '.join(FEMALE_VOICES)} (default {DEFAULT_HEADING_VOICE}) | "
            "also: male, female, peter, caro")


def split_long(sentence, limit=MAX_CHARS):
    """Cut a long sentence at commas/semicolons/colons into pieces of at most ~limit characters."""
    if len(sentence) <= limit:
        return [sentence]
    parts, current = [], ""
    for piece in re.split(r"(?<=[,;:])\s+", sentence):
        if current and len(current) + len(piece) + 1 > limit:
            parts.append(current)
            current = piece
        else:
            current = f"{current} {piece}".strip()
    return parts + [current]


def trim(wav, sr, threshold=0.005, pad=0.08):
    """Cut leading/trailing silence so the pauses are as set; keeps a margin for soft word starts/ends."""
    loud = np.nonzero(np.abs(wav) > threshold * max(1e-9, np.abs(wav).max()))[0]
    margin = int(sr * pad)
    return wav[max(0, loud[0] - margin):loud[-1] + margin] if len(loud) else wav


def ends_abruptly(raw, sr):
    """True if the audio is still loud in its last 60 ms: generation stopped mid-word."""
    tail = raw[-int(sr * 0.06):]
    peak = np.abs(raw).max()
    return peak > 0 and np.sqrt(np.mean(tail ** 2)) > 0.08 * peak


# ---- numbers to words (Pocket TTS cannot read digits) ----
ORDINAL_EN = re.compile(r"(?i)\b(am|vom|zum|im|beim|den|dem|des|einen|einem|zur|bis|ab|seit|jeden|jedem)\s*$")
ORDINAL_E = re.compile(r"(?i)\b(der|die|das|eine|jede|jeder|jedes)\s*$")
MONTHS = ("januar", "jänner", "februar", "märz", "april", "mai", "juni", "juli", "august", "september",
          "oktober", "november", "dezember", "jahrhundert", "jahrtausend", "mal", "platz", "kapitel", "teil")


def say_number(number, lang, year_ok=True):
    from num2words import num2words
    value = int(number)
    if year_ok and 1100 <= value <= 1999:
        return num2words(value, lang=lang, to="year")
    return num2words(value, lang=lang)


def numbers_to_words(text, lang):
    """1950 -> neunzehnhundertfünfzig, 3,5 -> drei Komma fünf, am 3. Mai -> am dritten Mai,
    1-3 -> eins bis drei, 20 % -> zwanzig Prozent, 1.000 -> tausend."""
    if not re.search(r"\d", text):
        return text
    try:
        from num2words import num2words
    except ImportError:
        sys.exit("Package num2words is missing: bash ~/ebook2audio/install_ebook2audio.sh")
    de = lang == "de"
    thousands = "." if de else ","
    text = re.sub(r"\b\d{1,3}(?:" + re.escape(thousands) + r"\d{3})+\b(?![.,]\d)",           # 1.000 / 1,250: never a year
                  lambda m: say_number(m.group(0).replace(thousands, ""), lang, False), text)
    if de:
        text = re.sub(r"(\d{1,2}):(\d{2})\s*Uhr", lambda m: f"{say_number(m.group(1), lang, False)} Uhr"
                      + ("" if m.group(2) == "00" else " " + say_number(m.group(2), lang, False)), text)
        text = re.sub(r"\b1\s+Uhr", "ein Uhr", text)
        text = re.sub(r"(\d+),(\d{2})\s*€|€\s*(\d+),(\d{2})", lambda m: (
            f"{say_number(m.group(1) or m.group(3), lang, False)} Euro"
            + ("" if (m.group(2) or m.group(4)) == "00" else f" {say_number(m.group(2) or m.group(4), lang, False)}")), text)
    text = re.sub(r"(\d+)\s*[–-]\s*(\d+)", lambda m: f"{m.group(1)} {'bis' if de else 'to'} {m.group(2)}", text)
    text = re.sub(r"(\d+)\s*%", lambda m: f"{m.group(1)} {'Prozent' if de else 'percent'}", text)
    text = re.sub(r"€\s*(\d[\d,]*)|(\d[\d,]*)\s*€", lambda m: f"{m.group(1) or m.group(2)} Euro", text)
    text = re.sub(r"(\d+)" + ("," if de else r"\.") + r"(\d+)", lambda m: f"{say_number(m.group(1), lang, False)} {'Komma' if de else 'point'} "
                  + " ".join(num2words(int(d), lang=lang) for d in m.group(2)), text)
    if de:
        def ordinal(m):
            before, number, after = text_before(m), m.group(1), m.group(2)
            if ORDINAL_EN.search(before) or ORDINAL_E.search(before) or after.lower().startswith(MONTHS) \
                    or after[:1].islower():
                word = num2words(int(number), lang="de", to="ordinal")          # "dritte"
                return (word + ("n" if ORDINAL_EN.search(before) else "")) + " " + after
            return m.group(0)                      # a number at the end of a sentence
        text_before = lambda m: m.string[:m.start()]
        text = re.sub(r"\b(\d+)\.\s+(\w+)", ordinal, text)
    return re.sub(r"\d+", lambda m: say_number(m.group(0), lang), text)


class PocketNarrator:
    """resolve_voice() and speak() like the Kokoro Narrator in ebook2audio, so the rest of the workflow is unchanged."""
    sentence_pause = 0.0
    dot_pause = 0.0       # pause after "...", "....", "…"
    ends_dotted = False   # the last speak() ended with dots

    plain = False         # --plain-text: no text preparation (only the old number rules)
    prep_lang = "de"      # language of the text given to speak()
    para_start = False
    voice_for = None
    shown = None
    book_lang = "de"

    def __init__(self, lang):
        self.lang = "de" if lang == "de" else "en"
        self.model = None
        self.models = {}         # language -> Pocket model (German and English are separate models)
        self.states = {}
        self.rates = []          # measured characters per second of good pieces
        self.suspicious = []     # texts that still looked cut off after all attempts
        self.last_cues = []
        self.block = ""          # "3/45", set by ebook2audio
        self.role = "narrator"   # heading, narrator or a hint, set by ebook2audio
        self.end_pause = "paragraph"  # pause after the last piece, for the progress line
        self.voice_label = ""

    def load(self, lang=None):
        lang = lang or self.lang
        if lang in self.models:
            self.models[lang] = self.models.pop(lang)           # most recently used last
        else:
            others = [l for l in self.models if l != self.lang]
            if len(self.models) >= MAX_MODELS and others:        # 8 GB RAM: drop the least recently used one
                old = others[0]
                del self.models[old]
                self.states = {k: v for k, v in self.states.items() if k[0] != old}
                import gc
                gc.collect()
            try:
                from pocket_tts import TTSModel
            except ImportError:
                sys.exit("Pocket TTS not found: bash ~/ebook2audio/tts-engine/install_pocket.sh")
            model = TTSModel.load_model(language=MODEL_LANGUAGES[lang])
            if model.sample_rate != SAMPLE_RATE:
                sys.exit(f"Unexpected Pocket sample rate {model.sample_rate}")
            self.models[lang] = model
        if lang == self.lang:
            self.model = self.models[lang]
        return self.models[lang]

    def state(self, lang, name):
        if (lang, name) not in self.states:
            self.states[(lang, name)] = self.load(lang).get_state_for_audio_prompt(name)
        return self.states[(lang, name)]

    def for_language(self, spec, lang):
        """Same voice, other language: Pocket clones the voice in that language's model."""
        return self.load(lang), voice_name(spec), lang

    def resolve_voice(self, spec):
        name = voice_name(spec)
        if name not in all_voices():
            sys.exit(f"Error: unknown Pocket voice '{spec}'.\n  {voice_help()}\n"
                     f"  all built-in voices: {', '.join(all_voices())}")
        model = self.load()
        self.state(self.lang, name)
        return model, name, self.lang == "de"

    def generate(self, name, text, lang=None):
        """One piece, regenerated if it looks cut off (too short for this voice's pace, or ends mid-word).
        text is already prepared (text_prep); with --plain-text only the old number rules apply."""
        lang = lang or self.lang
        model, state = self.load(lang), self.state(lang, name)
        learned = len(self.rates) >= 3
        rate = float(np.median(self.rates)) if learned else CHARS_PER_SECOND
        spoken = numbers_to_words(text, lang) if self.plain else text
        short_limit = 0.75 if learned and len(spoken) >= 40 else 0.5
        best, best_score, best_ok = None, -1.0, False
        for attempt in range(RETRIES + 1):
            raw = model.generate_audio(state, spoken, copy_state=True)
            raw = raw.detach().cpu().numpy().astype(np.float32).reshape(-1)
            wav = trim(raw, SAMPLE_RATE)
            ratio = (len(wav) / SAMPLE_RATE) / max(0.8, len(spoken) / rate)
            ok = short_limit <= ratio <= 2.2 and not ends_abruptly(raw, SAMPLE_RATE)
            score = (min(ratio, 1 / ratio) if ratio > 0 else 0) + (1 if ok else 0)
            if score > best_score:
                best, best_score, best_ok = wav, score, ok
            if ok:
                break
            print(f"     attempt {attempt + 1}: {len(wav) / SAMPLE_RATE:.1f} s for {len(spoken)} characters "
                  f"(expected ~{len(spoken) / rate:.1f} s), probably cut off or garbled - trying again")
        self.last_expected = len(spoken) / rate
        if best_ok and len(spoken) >= 40:
            self.rates.append(len(spoken) / (len(best) / SAMPLE_RATE))
        elif not best_ok:
            self.suspicious.append(text)
        self.last_ok = best_ok
        return best

    def speak(self, model, name, text, speed, lang):
        """Each sentence separately (long ones in comma pieces), with pauses; cues per sentence."""
        from ebook2audio import split_sentences, split_dots, UNSPEAKABLE_PAUSE, progress_line
        pieces, position, self.last_cues = [], 0, []
        gap = np.zeros(int(SAMPLE_RATE * self.sentence_pause), dtype=np.float32)
        comma = np.zeros(int(SAMPLE_RATE * COMMA_PAUSE), dtype=np.float32)
        dots = np.zeros(int(SAMPLE_RATE * self.dot_pause), dtype=np.float32)
        if self.plain:
            text = re.sub(r"\s*;", ".", text)   # a semicolon is read like a full stop (text_prep does it otherwise)
        units = []          # (text, starts a sentence, pause after it)
        for sentence in split_sentences(text):
            if not any(ch.isalnum() for ch in sentence):     # "* * *" etc.: a pause instead of speech
                units.append((sentence, True, "silence", sentence))
                continue
            dotted_parts = split_dots(sentence) if self.dot_pause > 0 else [(sentence, False, sentence)]
            for k, (dotted_part, dotted, shown) in enumerate(dotted_parts):
                parts = split_long(dotted_part)
                for n, part in enumerate(parts):
                    last = n == len(parts) - 1
                    units.append((part, n == 0 and k == 0,
                                  "dots" if dotted and last else "sentence" if last else "comma",
                                  part + shown[len(dotted_part):] if last else part))   # subtitle keeps dots, quotes
        self.ends_dotted = bool(units) and units[-1][2] == "dots"
        if units and units[-1][2] not in ("silence", "dots"):
            units[-1] = units[-1][:2] + (self.end_pause, units[-1][3])
        from ebook2audio import prepared, join_segments
        for index, (part, new_sentence, pause_after, subtitle) in enumerate(units):
            if pause_after == "silence":
                pause = np.zeros(int(SAMPLE_RATE * UNSPEAKABLE_PAUSE), dtype=np.float32)
                pieces.append(pause)
                position += len(pause)
                print(progress_line(self.block, "-", "silence", "", UNSPEAKABLE_PAUSE, 0, part))
                continue
            if pieces:
                pause = dots if units[index - 1][2] == "dots" else gap if new_sentence else comma
                pieces.append(pause)
                position += len(pause)
            began = time.time()
            segments = prepared(self, part, index == 0)
            parts, ok, expected = [], True, 0.0
            for seg_lang, spoken in segments:
                pieces_of = []                      # written-out numbers etc. can make a piece too long again
                for sub in split_long(spoken):
                    pieces_of.append(self.generate(name, sub, seg_lang))
                    ok, expected = ok and self.last_ok, expected + self.last_expected
                parts.append(np.concatenate([x for i, w in enumerate(pieces_of) for x in ((comma, w) if i else (w,))]))
            samples = join_segments(parts)
            warning = "" if ok else "  <-- CHECK: probably cut off or garbled"
            shown = " | ".join(t if l == self.book_lang else f"[{l}] {t}" for l, t in segments)
            print(progress_line(self.block, self.role, pause_after, name, len(samples) / SAMPLE_RATE,
                                time.time() - began, shown, expected, warning), flush=True)
            cue_text = subtitle
            if new_sentence or not self.last_cues:
                self.last_cues.append([position, position + len(samples), cue_text])
            else:                                       # continuation of a long sentence
                self.last_cues[-1][1] = position + len(samples)
                self.last_cues[-1][2] += " " + cue_text
            pieces.append(samples)
            position += len(samples)
        return np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
