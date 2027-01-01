"""Text preparation for the TTS: what is written -> what is spoken (independent of the engine).

prepare(text, lang, para_start) turns one sentence (or a piece of a long sentence) into a list of
(language, spoken text) segments. The language changes for English words/sentences in German books
and for German approximations (Tibetan, Sanskrit, Greek, Cyrillic, Chinese) in English books.
Subtitles keep the original text; only the audio uses the prepared text.

Parts that a rule has already turned into spoken text are frozen, so later rules do not touch them.
The word lists in text_prep_lists/ can be edited without programming.

Self-test:  python3 text_prep.py --selftest
Try a text: python3 text_prep.py -l de "Er lebte im 3.-4. Jh."
"""
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
LISTS = os.path.join(HERE, "text_prep_lists")
DASH = "-–—"
D = "[-–—]"

# ---------------------------------------------------------------- word lists


def read_tsv(name):
    """[(key, value, exact_case)] from a list file; '#' lines are comments, '=key' means exact case.
    Further columns (pronounce_hints_de.tsv: IPA) are ignored for now."""
    rows = []
    path = os.path.join(LISTS, name)
    if not os.path.exists(path):
        return rows
    for line in open(path, encoding="utf-8"):
        if not line.strip() or line.startswith("#") or "\t" not in line:
            continue
        key, value = line.rstrip("\n").split("\t")[:2]           # a third column (IPA) is not used yet
        exact = key.startswith("=")
        rows.append((key[1:] if exact else key, value.strip(), exact))
    return rows


_cache = {}


def lists():
    if not _cache:
        _cache["foreign"] = read_tsv("pronounce_hints_de.tsv")      # English, French, Italian, Spanish ...
        _cache["english"] = _cache["foreign"]
        _cache["hints_en"] = read_tsv("pronounce_hints_en.tsv")       # English books
        # Tibetan terms (Wylie) in Latin letters in German text: entries of two or more syllables and a few
        # single syllables that are no German word; others (kun, shing, 'di, mandala ...) would hit ordinary words
        _cache["tibetan_de"] = [r for r in read_tsv("tibetan.tsv")
                                if " " in r[0].strip() or r[0] in ("bkram", "bgyi", "mchis")]
        _cache["abbr_de"] = read_tsv("abbreviations_de.tsv")
        _cache["abbr_en"] = read_tsv("abbreviations_en.tsv")
        _cache["acronyms"] = {k: v for k, v, _ in read_tsv("acronyms_de.tsv")}
    return _cache


def abbreviation_words():
    """Last words of all abbreviations (lower case, without the dot): the sentence splitter must not end there."""
    words = set()
    for key in ("abbr_de", "abbr_en"):
        for abbr, _, _ in lists()[key]:
            words.add(abbr.rstrip(".").split(".")[-1].strip().lower())
    return words | {"jh", "jahrh", "jhd", "jhdt", "chr", "nr", "s", "st", "fr", "no", "p", "pp", "vol", "ch", "fig",
                    "c", "mi", "in", "ft", "lb", "oz"}


# ---------------------------------------------------------------- numbers


def n2w(value, lang, **kw):
    from num2words import num2words
    return num2words(int(value), lang="de" if lang == "de" else "en", **kw)


def cardinal(number, lang, year_ok=True):
    value = int(number)
    if lang == "de":
        if year_ok and 1100 <= value <= 1999:
            return n2w(value, lang, to="year")
        return n2w(value, lang)
    if year_ok and 1100 <= value <= 2099 and not (2000 <= value <= 2009):
        return n2w(value, lang, to="year").replace("oh-", "oh ")
    word = n2w(value, lang)
    return word.replace(" and ", " ") if 2000 <= value <= 2009 else word


def ordinal_de(number, ending):
    """ending: 'en' (am dritten), 'e' (der dritte), 'er' (dritter Mai), 'es' (drittes Jahrhundert)."""
    word = n2w(number, "de", to="ordinal")          # "dritte"
    return word[:-1] + ending if word.endswith("e") else word + ending


def ordinal_en(number):
    return n2w(number, "en", to="ordinal")


ARTICLE_EN = re.compile(r"(?i)\b(am|vom|im|beim|zum|zur|den|dem|des|einen|einem|eines|bis|ab|seit|jeden|jedem|"
                        r"diesem|diesen|dieses|jenem|ihrem|seinem|aus|nach)\s*$")
ARTICLE_E = re.compile(r"(?i)\b(der|die|das|eine|jede|jeder|jedes|diese|dieser)\s*$")
PREP_ER = re.compile(r"(?i)\b(in|mit|zu|bei|von|aus)\s*$")
SENTENCE_STARTERS = {"der", "die", "das", "den", "dem", "des", "ein", "eine", "er", "sie", "es", "ich", "wir", "ihr",
                     "du", "man", "dann", "da", "so", "und", "aber", "doch", "auch", "nun", "jetzt", "heute", "hier",
                     "dort", "dies", "diese", "dieser", "dieses", "wenn", "als", "wie", "was", "wer", "warum"}
NO_ORDINAL_BEFORE = re.compile(r"(?:[=+×/§]|(?<!\w)[-–—]|\b(?:ist gleich|plus|minus|mal|Nr\.|Nummer|S\.|Seite|"
                               r"Seiten|Kapitel|Paragraf|Paragraph|Absatz|Abs\.|Art\.|Artikel))\s*$")
GENITIVE = re.compile(r"(?i)\b(des|eines|dieses|jenes)\s*$")
MONTHS_DE = ["januar", "jänner", "februar", "märz", "april", "mai", "juni", "juli", "august", "september",
             "oktober", "november", "dezember"]
MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
             "november", "december"]
CENTURY = r"(?:Jh\.|Jahrh\.|Jhdt\.|Jhd\.|Jahrhunderts?\b)"


PREP_DER = re.compile(r"(?i)\b(bei|mit|von|aus|zu|nach|seit|in|an|auf|vor|unter|über|hinter|neben|zwischen|"
                      r"gegenüber|während|wegen|trotz)\s+der\s*$")


def ending_de(before, default):
    if PREP_DER.search(before):                 # "bei der 2. Frage": dative -> zweiten
        return "en"
    if ARTICLE_EN.search(before):
        return "en"
    if ARTICLE_E.search(before):
        return "e"
    return default


# ---------------------------------------------------------------- frozen pieces


class Text:
    """The sentence as pieces: [lang or None (= not yet prepared), text]."""

    def __init__(self, text, lang):
        self.pieces = [[None, text]]
        self.lang = lang

    def before(self, index, match_start):
        """Everything in front of a position (spoken text of frozen parts, original of the rest)."""
        return "".join(p[1] for p in self.pieces[:index]) + self.pieces[index][1][:match_start]

    def after(self, index, match_end):
        return self.pieces[index][1][match_end:] + "".join(p[1] for p in self.pieces[index + 1:])

    def sub(self, pattern, func, flags=0):
        """Replace matches in the unprepared parts. func(match, before, after) -> spoken text, or
        (lang, text) to change the language of that part, or None to leave it unprepared."""
        regex = re.compile(pattern, flags) if isinstance(pattern, str) else pattern
        out = []
        for index, (lang, text) in enumerate(self.pieces):
            if lang is not None:
                out.append([lang, text])
                continue
            pos = 0
            for m in regex.finditer(text):
                result = func(m, self.before(index, m.start()), self.after(index, m.end()))
                if result is None:
                    continue
                if m.start() > pos:
                    out.append([None, text[pos:m.start()]])
                piece_lang, spoken = result if isinstance(result, tuple) else (self.lang, result)
                out.append([piece_lang, spoken])
                pos = m.end()
            if pos < len(text):
                out.append([None, text[pos:]])
        self.pieces = out

    def segments(self):
        """[(lang, text)] with neighbours of the same language joined."""
        out = []
        for lang, text in self.pieces:
            lang = lang or self.lang
            if out and out[-1][0] == lang:
                out[-1][1] += text
            else:
                out.append([lang, text])
        result = []
        for lang, text in out:
            text = re.sub(r"\s+", " ", text)
            if text.strip():
                result.append((lang, text.strip() if not result else text))
        return [(lang, no_inner_apostrophe(plain_quotes(re.sub(r"([(\[„])\s+", r"\1",
                                                                re.sub(r"\s+([,.!?;:)\]])", r"\1", t))), lang).strip())
                for lang, t in result if t.strip()]


def no_inner_apostrophe(text, lang):
    """German: an apostrophe between two letters is not spoken (für's -> fürs, g'sagt -> gsagt)."""
    return re.sub(r"(?<=[^\W\d_])['’](?=[^\W\d_])", "", text) if lang == "de" else text


DOUBLE_QUOTES = "„“”»«›‹‚"          # always quotation marks
LETTER = re.compile(r"[^\W\d_]")


def plain_quotes(text):
    """Every kind of quotation mark -> " (the models read some of them as a sound, like a short "k").
    „ “ ” » « › ‹ ‚ always; ‘ ’ ' only as quotation marks: an apostrophe between letters or at the end
    of a word without an open single quote stays (geht’s, don’t, the students’ books, rock ’n’ roll)."""
    out, open_single = [], False
    for i, ch in enumerate(text):
        before = text[i - 1] if i else " "
        after = text[i + 1] if i + 1 < len(text) else " "
        if ch in DOUBLE_QUOTES:
            if ch == "‚":
                open_single = True
            out.append('"')
        elif ch in "‘’'":
            inside = LETTER.match(before) and LETTER.match(after)
            if inside:
                out.append(ch)                                   # apostrophe: geht’s, don’t
            elif open_single and not LETTER.match(after):
                out.append('"')                                  # closing: ‚so‘, ‘so’, 'so'
                open_single = False
            elif not LETTER.match(before) and LETTER.match(after) and ch != "’" and closes_later(text, i + 1):
                out.append('"')                                  # opening: ‘so’, 'so'
                open_single = True
            else:
                out.append(ch)                                   # students’, ’tis, ’n’
        else:
            out.append(ch)
    return "".join(out)


def closes_later(text, start):
    """Is there a closing single quote later on: ‘ ’ ' after a letter or punctuation and not before a letter?"""
    for j in range(start, len(text)):
        if text[j] in "‘’'":
            prev, nxt = text[j - 1], text[j + 1] if j + 1 < len(text) else " "
            if (LETTER.match(prev) or prev in ".,!?;:…") and not LETTER.match(nxt):
                return True
    return False


# ---------------------------------------------------------------- foreign scripts

GREEK = re.compile(r"[Ͱ-Ͽἀ-῿]+")
CYRILLIC = re.compile(r"[Ѐ-ӿ]+")
TIBETAN = re.compile(r"[ༀ-࿿]+(?:[\s་-༔]*[ༀ-࿿]+)*")
CJK = re.compile(r"[㐀-鿿豈-﫿]+")
DEVANAGARI = re.compile(r"[ऀ-ॿ]+(?:\s+[ऀ-ॿ]+)*")
IAST_MARKS = "āīūṛṝḷṃḥśṣṇṭḍñṅĀĪŪṚṜḶṂḤŚṢṆṬḌÑṄ"
IAST_WORD = re.compile(rf"\b[A-Za-z{IAST_MARKS}]*[{IAST_MARKS}][A-Za-z{IAST_MARKS}]*\b")

GREEK_LETTERS = {"α": "Alpha", "β": "Beta", "γ": "Gamma", "δ": "Delta", "ε": "Epsilon", "ζ": "Zeta", "η": "Eta",
                 "θ": "Theta", "ι": "Iota", "κ": "Kappa", "λ": "Lambda", "μ": "My", "ν": "Ny", "ξ": "Xi",
                 "ο": "Omikron", "π": "Pi", "ρ": "Rho", "σ": "Sigma", "ς": "Sigma", "τ": "Tau", "υ": "Ypsilon",
                 "φ": "Phi", "χ": "Chi", "ψ": "Psi", "ω": "Omega"}
GREEK_SOUNDS = {"α": "a", "β": "b", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "ä", "θ": "t", "ι": "i",
                "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "x", "ο": "o", "π": "p", "ρ": "r", "σ": "s",
                "ς": "s", "τ": "t", "υ": "ü", "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o"}


def greek(word):
    if len(word) == 1:
        return GREEK_LETTERS.get(word.lower(), word)
    rough = any(unicodedata.decomposition(ch).find("0314") >= 0 for ch in word[:2])   # spiritus asper
    base = "".join(ch for ch in unicodedata.normalize("NFD", word.lower()) if not unicodedata.combining(ch))
    out, i = "", 0
    while i < len(base):
        two = base[i:i + 2]
        nxt = base[i + 2:i + 3]
        if two in ("ευ", "αυ"):
            out += ("ev" if two == "ευ" else "av") if nxt and nxt in "αεηιουω" else ("eu" if two == "ευ" else "au")
            i += 2
        elif two == "ου":
            out += "u"
            i += 2
        elif two in ("γγ", "γκ", "γξ", "γχ"):
            out += "n" + GREEK_SOUNDS[two[1]]
            i += 2
        else:
            out += GREEK_SOUNDS.get(base[i], base[i])
            i += 1
    if rough and out[:1] in "aeiouäü":
        out = "h" + out
    return out.capitalize() if word[:1].isupper() else out


CYR = {"а": "a", "б": "b", "в": "w", "г": "g", "д": "d", "е": "e", "ё": "jo", "ж": "sch", "з": "s", "и": "i",
       "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
       "ф": "f", "х": "ch", "ц": "z", "ч": "tsch", "ш": "sch", "щ": "schtsch", "ъ": "", "ы": "y", "ь": "", "э": "e",
       "ю": "ju", "я": "ja", "і": "i", "ї": "ji", "є": "je", "ґ": "g", "ј": "j", "љ": "lj", "њ": "nj", "ћ": "tsch",
       "ђ": "dsch", "џ": "dsch", "ѓ": "dj", "ќ": "tj", "ѕ": "ds"}
VOWELS_CYR = "аеёиоуыэюяіїє"


def cyrillic(word):
    w = word.lower()
    ukrainian = any(ch in w for ch in "іїєґ")
    serbian = any(ch in w for ch in "јљњћђџѓќѕ")
    out = ""
    for i, ch in enumerate(w):
        prev = w[i - 1] if i else ""
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if ukrainian and ch == "г":
            out += "h"
        elif ukrainian and ch == "и":
            out += "y"
        elif ch == "е" and not serbian and (i == 0 or prev in VOWELS_CYR or prev in "ъь"):
            out += "je"
        elif ch == "ё" and prev in "жшчщ":
            out += "o"
        elif ch == "й" and nxt in VOWELS_CYR and nxt:
            out += "j"
        elif ch == "с" and prev in VOWELS_CYR and nxt in VOWELS_CYR and prev and nxt:
            out += "ss"
        elif ch == "ъ" and i < len(w) - 1 and nxt not in VOWELS_CYR and not ukrainian:   # Bulgarian vowel
            out += "e"
        else:
            out += CYR.get(ch, ch)
    out = re.sub(r"(ij|yj)$", "i", out)
    out = re.sub(r"ii$", "i", out)
    out = re.sub(r"(ogo|ego)$", lambda m: "owo" if m.group(1) == "ogo" else "ewo", out)
    return out.capitalize() if word[:1].isupper() else out


SANSKRIT_MAP = {"jñ": "gj", "kṣ": "ksch", "kh": "k", "gh": "g", "ch": "tsch", "jh": "dsch", "ṭh": "t", "ḍh": "d",
                "th": "t", "dh": "d", "ph": "p", "bh": "b", "ā": "ah", "ī": "ie", "ū": "uh", "ṝ": "rie", "ṛ": "ri",
                "ḷ": "li", "ś": "sch", "ṣ": "sch", "sh": "sch", "c": "tsch", "j": "dsch", "y": "j", "v": "w",
                "ñ": "nj", "ṅ": "ng", "ṇ": "n", "ṭ": "t", "ḍ": "d"}
SANSKRIT_RE = re.compile("|".join(sorted(map(re.escape, SANSKRIT_MAP), key=len, reverse=True)))


def sanskrit(word):
    """IAST -> German spelling (one pass, so 'sch' is not read again as 'c')."""
    lower = SANSKRIT_RE.sub(lambda m: SANSKRIT_MAP[m.group(0)], word.lower())
    lower = re.sub(r"ṃ(?=[kg])", "ng", lower).replace("ṃ", "m")
    lower = re.sub(r"([aeiou])h?ḥ$", lambda m: m.group(1) + "h" + m.group(1), lower).replace("ḥ", "h")
    lower = lower.replace("hh", "h")
    return lower.capitalize() if word[:1].isupper() else lower


PINYIN_INITIAL = re.compile(r"^(zh|ch|sh|x|q|j|z|c|yu|y)")
PINYIN_MAP = {"zh": "dsch", "ch": "tsch", "sh": "sch", "x": "ch", "q": "tsch", "j": "dsch", "z": "ts", "c": "ts",
              "yu": "ü", "y": "j"}


def chinese(chars):
    from pypinyin import lazy_pinyin
    out = []
    for syl in lazy_pinyin(chars):
        s = PINYIN_INITIAL.sub(lambda m: PINYIN_MAP[m.group(1)], syl).replace("v", "ü")
        out.append(s)
    # words of the same run are joined in pairs of syllables like names (guan yin -> guanjin)
    return "".join(out) if len(out) <= 2 else " ".join("".join(out[i:i + 2]) for i in range(0, len(out), 2)) \
        if len(out) != 5 else "".join(out[:3]) + " " + "".join(out[3:])


def devanagari(text):
    from indic_transliteration import sanscript
    from indic_transliteration.sanscript import transliterate
    return " ".join(sanskrit(w) for w in transliterate(text, sanscript.DEVANAGARI, sanscript.IAST).split())


DETECT_ENGLISH = False  # automatic English detection in German text (--detect-english), off by default
_found = None          # list while scan() runs: (kind, original, spoken)


def note(kind, original, spoken):
    if _found is not None:
        _found.append((kind, original, spoken))
    return spoken


def foreign_scripts(t):
    for kind, pattern, convert in (("Tibetan", TIBETAN, tib), ("Chinese", CJK, chinese),
                                   ("Sanskrit", DEVANAGARI, devanagari), ("Greek", GREEK, greek),
                                   ("Russian", CYRILLIC, cyrillic), ("Sanskrit", IAST_WORD, sanskrit)):
        t.sub(pattern, lambda m, b, a, k=kind, f=convert: ("de", note(k, m.group(0), f(m.group(0)))))


def tib(text):
    sys.path.insert(0, HERE)
    import tibetan_phonetics
    return tibetan_phonetics.pronounce(text)


# ---------------------------------------------------------------- addresses

URL = re.compile(r"(?i)\b(?:https?://)?(?:www\.)?[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9_-]+)*\."
                 r"(?:de|at|ch|com|org|net|edu|gov|info|eu|io|uk|us|academy|online|shop|app|tv)\b"
                 r"(?:/[^\s,;!?)\]»“”\"']*[^\s.,;!?)\]»“”\"'])?")
EMAIL = re.compile(r"(?i)\b[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+\b")


def address(text, lang):
    de = lang == "de"
    names = {".": "Punkt" if de else "dot", "/": "Schrägstrich" if de else "slash", "@": "ät" if de else "at",
             "-": "Bindestrich" if de else "dash", "_": "Unterstrich" if de else "underscore",
             "?": "Fragezeichen" if de else "question mark", "=": "ist gleich" if de else "equals",
             "&": "und" if de else "and", "#": "Raute" if de else "hash", ":": "Doppelpunkt" if de else "colon"}
    text = re.sub(r"(?i)^https?://", "", text)
    words = []
    for part in re.split(r"([./@_?=&#:-])", text):
        if not part:
            continue
        if part in names:
            words.append(names[part])
        elif part.lower() == "www":
            words.append("weh weh weh" if de else "double-u double-u double-u")
        else:
            words.append(word_in_address(part, lang))
    return " ".join(words)


TLD_DE = {"de": "deh eh", "at": "ah teh", "ch": "tseh hah", "eu": "eh uh", "uk": "uh kah", "us": "uh ess"}


def word_in_address(part, lang):
    for key, value, exact in (lists()["hints_en"] if lang != "de" else []):
        if (part == key) if exact else (part.lower() == key.lower()):
            return value
    if lang == "de":
        listed = english_lookup(part)
        if listed:
            return listed
        if part.upper() in lists()["acronyms"]:
            return lists()["acronyms"][part.upper()]
        if part.lower() in TLD_DE:
            return TLD_DE[part.lower()]
        if part.isdigit():
            return cardinal(part, lang, False)
        if not re.search(r"[aeiouäöüy]", part.lower()):
            return spell(part, lang)
        return part
    if part.isdigit():
        return cardinal(part, lang, False)
    if len(part) <= 3 and part.lower() in ("de", "at", "ch", "eu", "uk", "us"):
        return " ".join(part.upper())
    return part


# ---------------------------------------------------------------- letters and capital-letter abbreviations

LETTERS_DE = {"a": "ah", "b": "beh", "c": "tseh", "d": "deh", "e": "eh", "f": "eff", "g": "geh", "h": "hah",
              "i": "ih", "j": "jott", "k": "kah", "l": "ell", "m": "em", "n": "enn", "o": "oh", "p": "peh",
              "q": "kuh", "r": "err", "s": "ess", "t": "teh", "u": "uh", "v": "fau", "w": "weh", "x": "iks",
              "y": "üpsilon", "z": "tsett", "ä": "äh", "ö": "öh", "ü": "üh"}


def spell(word, lang, capital=True):
    if lang != "de":
        return " ".join(word.upper())
    names = [LETTERS_DE.get(ch.lower(), ch) for ch in word]
    return " ".join(n.capitalize() if capital else n for n in names)


ONSETS = {"", "b", "bl", "br", "c", "ch", "chr", "d", "dr", "f", "fl", "fr", "g", "gl", "gn", "gr", "h", "j", "k",
          "kl", "kn", "kr", "l", "m", "n", "p", "pf", "pfl", "pfr", "ph", "pl", "pr", "ps", "qu", "r", "s", "sch",
          "schl", "schm", "schn", "schr", "schw", "sk", "sl", "sm", "sn", "sp", "spl", "spr", "st", "str", "t", "th",
          "tr", "ts", "tsch", "v", "w", "wr", "x", "z", "zw",
          "sh", "ng", "ny", "zh", "ky", "gy", "py", "by", "my", "dz", "dr", "khy", "kh", "th", "ph", "tsh"}
CODAS = {"", "b", "ch", "cht", "ck", "d", "f", "ft", "g", "gt", "k", "l", "ld", "lf", "lk", "ll", "lm", "lp", "ls",
         "lt", "m", "mm", "mp", "mpf", "ms", "mt", "n", "nd", "ng", "nk", "nn", "ns", "nst", "nt", "nz", "p", "pf",
         "ps", "pt", "r", "rb", "rch", "rd", "rf", "rg", "rk", "rl", "rm", "rn", "rp", "rs", "rst", "rt", "rz", "s",
         "sch", "sk", "sp", "ss", "st", "t", "ts", "tt", "tz", "x", "z", "chs", "cks", "gs", "ks", "ds", "ls"}
VOWEL = "aeiouyäöü"


def pronounceable(word):
    w = word.lower()
    if not any(ch in VOWEL for ch in w):
        return False
    first = re.match(rf"[^{VOWEL}]*", w).group(0)
    last = re.search(rf"[^{VOWEL}]*$", w).group(0)
    if first not in ONSETS or last not in CODAS:
        return False
    middle = w[len(first):len(w) - len(last)]
    return all(len(run) <= 3 for run in re.findall(rf"[^{VOWEL}]+", middle))


ROMAN_LIKE = re.compile(r"(?=[MDCLXVI])M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})")


def capitals(m, before, after, lang):
    word = m.group(1)
    plural = m.group(2) or ""
    if lang == "de" and word in lists()["acronyms"]:
        spoken = lists()["acronyms"][word]
        return spoken + ("s" if plural else "")
    only_y = not re.search(r"[AEIOUÄÖÜ]", word)          # XY, SYS: the Y alone makes no word
    if ROMAN_LIKE.fullmatch(word):                       # VIII, XIV, DC: always letter by letter
        return (" ".join(word) + ("'s" if plural else "")) if lang != "de" else spell(word, lang) + ("s" if plural else "")
    if len(word) > 5 or (lang == "de" and not only_y and pronounceable(word)) or (
            lang != "de" and len(word) > 3 and not only_y and pronounceable(word)):
        return word.capitalize() + plural
    if lang != "de":
        return " ".join(word) + ("'s" if plural else "")
    return spell(word, lang) + ("s" if plural else "")


# ---------------------------------------------------------------- English in German books

_cmu = None


def cmu():
    global _cmu
    if _cmu is None:
        try:
            import cmudict
            _cmu = cmudict.dict()
        except ImportError:
            _cmu = {}
    return _cmu


ARPA = {"AA": "a", "AE": "ä", "AH": "a", "AO": "o", "AW": "au", "AY": "ai", "EH": "e", "ER": "ör", "EY": "äi",
        "IH": "i", "IY": "ie", "OW": "ou", "OY": "eu", "UH": "u", "UW": "u", "B": "b", "CH": "tsch", "D": "d",
        "DH": "d", "F": "f", "G": "g", "HH": "h", "JH": "dsch", "K": "k", "L": "l", "M": "m", "N": "n", "NG": "ng",
        "P": "p", "R": "r", "S": "s", "SH": "sch", "T": "t", "TH": "s", "V": "w", "W": "w", "Y": "j", "Z": "s",
        "ZH": "sch"}


def respell_english(word):
    """CMU pronunciation -> German letters; a hyphen between vowels of different syllables (throughout -> sru-aut)."""
    entry = cmu().get(word.lower())
    if not entry:
        return None
    out, last_vowel = "", False
    for phone in entry[0]:
        base = re.sub(r"\d", "", phone)
        vowel = phone[-1].isdigit()
        if vowel and last_vowel:
            out += "-"
        out += ARPA.get(base, base.lower())
        last_vowel = vowel
    return out


def english_lookup(word):
    """Spoken form from pronounce_hints_de.tsv (exact-case entries first), with plural/genitive -s."""
    for key, value, exact in lists()["english"]:
        if " " in key:
            continue
        for suffix in ("", "s"):
            if exact and word == key + suffix:
                return value + suffix
            if not exact and word.lower() == key.lower() + suffix:
                return value + suffix
    return None


def zipf(word, lang):
    from wordfreq import zipf_frequency
    return zipf_frequency(word.lower(), lang)


def englishness(word):
    return zipf(word, "en") - zipf(word, "de")


WORD = re.compile(r"[A-Za-z][A-Za-z']*")


def english_in_german(t):
    """Whole English sentences and groups switch to English (same voice); single words get a German spelling."""
    raw = "".join(text for lang, text in t.pieces if lang is None)
    words = WORD.findall(raw)
    if len(words) >= 3:
        en = [w for w in words if englishness(w) >= 1.5 and zipf(w, "en") >= 3]
        if len(en) >= 0.7 * len(words):
            t.pieces = [[lang or "en", text] for lang, text in t.pieces]
            return

    def mark(text):
        tokens = list(WORD.finditer(text))
        flags = []
        for m in tokens:
            w = m.group(0)
            strong = englishness(w) >= 2 and zipf(w, "en") >= 3 and not (w[0].isupper() and m.start() > 0)
            weak = (englishness(w) >= 1 and zipf(w, "en") >= 4) or (englishness(w) >= 0 and zipf(w, "en") >= 3)
            flags.append("strong" if strong else ("weak" if weak else ""))
        groups, i = [], 0
        while i < len(tokens):
            if not flags[i]:
                i += 1
                continue
            j = i
            while j + 1 < len(tokens) and flags[j + 1] and text[tokens[j].end():tokens[j + 1].start()].strip() == "":
                j += 1
            count = j - i + 1
            if count >= 2 and "strong" in flags[i:j + 1]:
                groups.append((tokens[i].start(), tokens[j].end(), "en", text[tokens[i].start():tokens[j].end()]))
            elif count == 1 and flags[i] == "strong" and zipf(tokens[i].group(0), "de") < 3:
                spelled = respell_english(tokens[i].group(0))
                if spelled:
                    groups.append((tokens[i].start(), tokens[i].end(), "de", spelled))
            i = j + 1
        return groups

    out = []
    for lang, text in t.pieces:
        if lang is not None:
            out.append([lang, text])
            continue
        pos = 0
        for start, end, glang, spoken in mark(text):
            if start > pos:
                out.append([None, text[pos:start]])
            out.append([glang, spoken])
            pos = end
        if pos < len(text):
            out.append([None, text[pos:]])
    t.pieces = out


# ---------------------------------------------------------------- the rules


def loose(key):
    """Pattern for a list entry: accents optional (Déjà finds Deja), space/hyphen optional, ' or ’."""
    out = []
    for ch in key:
        if ch in " -‐–":
            out.append(r"[\s\-‐–]?")
        elif ch in "'’":
            out.append("['’]")
        else:
            base = unicodedata.normalize("NFD", ch)[0]
            out.append(f"[{re.escape(base)}{re.escape(ch)}]" if base != ch else re.escape(ch))
    return "".join(out)


PLAIN_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]+")


IN_COMPOUNDS = {"online", "update", "management", "business", "feedback", "retreat"}   # always, also inside words


def word_list(t, rows, lang_of_result):
    """Entries of a list as whole words; parts of words joined by - – — count as words. Entries with
    spaces, hyphens, apostrophes or accents are found with or without them (Déjà-vu, Deja vu, Dejavu)."""
    is_loose = lambda key: not PLAIN_WORD.fullmatch(key)
    for key, value, exact in sorted((r for r in rows if is_loose(r[0])), key=lambda r: -len(r[0])):
        t.sub(re.compile(r"(?<!\w)" + loose(key) + r"(?!\w)", 0 if exact else re.I),
              lambda m, b, a, v=value: (lang_of_result, v))
    single = {}
    for key, value, exact in rows:
        if not is_loose(key):
            single[(key if exact else key.lower(), exact)] = value
    # parts of compound words: entries longer than 7 letters and a few short ones that are clear enough
    parts = sorted(((k.lower(), v) for k, v, exact in rows if not exact and not is_loose(k)
                    and (len(k) > 7 or k.lower() in IN_COMPOUNDS)), key=lambda kv: -len(kv[0]))

    def compound(w):
        """Konfliktmanagement -> Konflikt-Mänätschment, Businesstermine -> Bissness-termine."""
        low, out, rest, i, found = w.lower(), [], "", 0, False
        while i < len(w):
            for key, value in parts:
                if low.startswith(key, i):
                    if rest:
                        out.append(rest)
                        rest = ""
                    out.append(value)
                    i += len(key)
                    found = True
                    break
            else:
                rest += w[i]
                i += 1
        if not found:
            return None
        if rest in ("s", "es"):                   # plural / genitive stays at the word
            out[-1] += rest
        elif rest:
            out.append(rest)
        return "-".join(out)

    def one(m, b=None, a=None):
        w = m.group(0)
        for suffix in ("", "s"):
            stem = w[:-1] if suffix and w.endswith("s") else (None if suffix else w)
            if stem is None:
                continue
            if (stem, True) in single:
                return (lang_of_result, single[(stem, True)] + suffix)
            if (stem.lower(), False) in single:
                return (lang_of_result, single[(stem.lower(), False)] + suffix)
        spoken = compound(w) if parts and "-" not in w else None   # hyphenated: parts one by one
        return (lang_of_result, spoken) if spoken else None
    t.sub(r"(?<![\w@./])[A-Za-zÄÖÜäöüß]+(?:-[A-Za-zÄÖÜäöüß]+)*(?![\w@])", lambda m, b, a: word_or_parts(m, one))


def word_or_parts(m, one):
    whole = one(m)
    if whole or "-" not in m.group(0):
        return whole
    parts = re.split(r"(-)", m.group(0))
    out, changed, lang = [], False, None

    class P:
        def __init__(self, s):
            self.s = s

        def group(self, _):
            return self.s
    for part in parts:
        if part == "-":
            out.append("-")
            continue
        r = one(P(part))
        if r:
            changed, lang = True, r[0]
            out.append(r[1])
        else:
            out.append(part)
    return (lang, "".join(out)) if changed else None


UNITS_DE = {"mm": ("Millimeter", "m"), "cm": ("Zentimeter", "m"), "km": ("Kilometer", "m"),
            "mg": ("Milligramm", "n"), "kg": ("Kilogramm", "n"), "ml": ("Milliliter", "m"), "cl": ("Zentiliter", "m"),
            "min": ("Minute", "f"), "kW": ("Kilowatt", "n"), "kWh": ("Kilowattstunde", "f"),
            "KB": ("Kilobyte", "n"), "MB": ("Megabyte", "n"), "GB": ("Gigabyte", "n"), "TB": ("Terabyte", "n"),
            "Hz": ("Hertz", "n"), "kHz": ("Kilohertz", "n"), "km/h": ("Kilometer pro Stunde", "m"),
            "m/s": ("Meter pro Sekunde", "m"), "m²": ("Quadratmeter", "m"), "cm²": ("Quadratzentimeter", "m"),
            "km²": ("Quadratkilometer", "m"), "m³": ("Kubikmeter", "m"), "cm³": ("Kubikzentimeter", "m"),
            "Std.": ("Stunde", "f"), "Min.": ("Minute", "f"), "Sek.": ("Sekunde", "f")}
PLURAL_DE = {"Minute": "Minuten", "Stunde": "Stunden", "Sekunde": "Sekunden", "Kilowattstunde": "Kilowattstunden"}
UNITS_EN = {"mm": "millimeters", "cm": "centimeters", "km": "kilometers", "mg": "milligrams", "kg": "kilograms",
            "ml": "milliliters", "min": "minutes", "mi": "miles", "ft": "feet", "lb": "pounds", "lbs": "pounds",
            "oz": "ounces", "mph": "miles per hour", "km/h": "kilometers per hour", "in.": "inches",
            "KB": "kilobytes", "MB": "megabytes", "GB": "gigabytes", "TB": "terabytes"}
SINGULAR_EN = {"miles": "mile", "feet": "foot", "pounds": "pound", "ounces": "ounce", "inches": "inch"}
SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


FRACTIONS_DE = {2: "ein halb", 3: "ein Drittel", 4: "ein Viertel", 5: "ein Fünftel", 6: "ein Sechstel",
                7: "ein Siebtel", 8: "ein Achtel", 9: "ein Neuntel", 10: "ein Zehntel"}
FRACTIONS_EN = {2: "one half", 3: "one third", 4: "one quarter", 5: "one fifth", 6: "one sixth",
                7: "one seventh", 8: "one eighth", 9: "one ninth", 10: "one tenth"}
FRACTION_CHARS = {"½": 2, "⅓": 3, "¼": 4, "⅕": 5, "⅙": 6, "⅐": 7, "⅛": 8, "⅑": 9, "⅒": 10}


def mixed_number(whole, char, lang):
    """1½ -> eineinhalb / one and a half; 2¾ -> zweidreiviertel / two and three quarters; 3⅓ -> drei ein Drittel."""
    if lang == "de":
        joined = {"½": "einhalb", "¼": "einviertel", "¾": "dreiviertel"}
        head = "ein" if whole == "1" else cardinal(whole, lang, False)
        return head + joined[char] if char in joined else head + " " + FRACTIONS_DE[FRACTION_CHARS[char]]
    part = {"½": "a half", "¼": "a quarter", "¾": "three quarters"}.get(char) or FRACTIONS_EN[FRACTION_CHARS[char]]
    return cardinal(whole, lang, False) + " and " + part


def unit_plural(unit, lang):
    if lang == "de":
        word = UNITS_DE[unit][0]
        return PLURAL_DE.get(word, word)
    return UNITS_EN[unit]


def digit_strings(t):
    """Numbers read digit by digit: ISBN 978-3-16-148410-0, phone numbers +43 676 1234567 (plus vier drei ...)."""
    lang = t.lang

    def digits(text):
        groups = [g for g in re.split(r"[\s/().-]+", text) if g]
        return ", ".join(" ".join(cardinal(d, lang, False) if d.isdigit() else spell(d, lang) for d in g)
                         for g in groups)
    t.sub(r"\bISBN(?:-1[03])?:?\s*((?:\d[\s-]?){9,12}[\dXx])\b",
          lambda m, b, a: spell("ISBN", lang) + " " + digits(m.group(1)))
    t.sub(r"(?<![\w+])\+\s?(\d{1,3}(?:[\s/().-]{0,3}\d){5,})",
          lambda m, b, a: "plus " + digits(m.group(1)))


def numbers_and_dates(t):
    de = t.lang == "de"
    lang = t.lang
    months = MONTHS_DE if de else MONTHS_EN

    # time, money, percent, degrees
    if de:
        t.sub(r"\b(\d{1,2})[:.](\d{2})\s*Uhr\b", lambda m, b, a: ("ein" if m.group(1) == "1" else cardinal(m.group(1), lang, False))
              + " Uhr" + ("" if m.group(2) == "00" else " " + cardinal(m.group(2), lang, False)))
        t.sub(r"\b1\s+Uhr\b", lambda m, b, a: "ein Uhr")
        t.sub(r"(\d+),(\d{2})\s*€|€\s*(\d+),(\d{2})", lambda m, b, a: (
            f"{cardinal(m.group(1) or m.group(3), lang, False)} Euro"
            + ("" if (m.group(2) or m.group(4)) == "00" else f" {cardinal(m.group(2) or m.group(4), lang, False)}")))
        t.sub(r"(\d+)\s*€|€\s*(\d+)", lambda m, b, a: f"{cardinal(m.group(1) or m.group(2), lang, False)} Euro")
    else:
        ampm = r"\s*([ap]\.\s?m\.?|[ap]m\b|[AP]\.M\.|[AP]M\b)"

        def clock_en(hour, minute, suffix=None):
            text = cardinal(hour, lang, False)
            if minute is not None:
                if minute == "00":
                    text += "" if suffix else " o'clock"
                else:
                    text += " " + (("oh " + cardinal(minute[1], lang, False)) if minute[0] == "0"
                                   else cardinal(minute, lang, False))
            if suffix:
                text += " " + " ".join(ch for ch in suffix if ch.isalpha())
            return text

        def end_dot(suffix, after):
            """a.m. at the end of the sentence: the dot is also the full stop."""
            return "." if suffix.endswith(".") and not after.strip() else ""
        t.sub(r"\b(\d{1,2}):(\d{2})" + ampm, lambda m, b, a: clock_en(m.group(1), m.group(2), m.group(3))
              + end_dot(m.group(3), a))
        t.sub(r"\b(\d{1,2})" + ampm.replace("|[ap]m\\b", ""), lambda m, b, a: clock_en(m.group(1), None, m.group(2))
              + end_dot(m.group(2), a))
        # Bible verses with a range: Genesis 3:16-17 -> three sixteen to seventeen
        t.sub(r"\b(\d{1,3}):(\d{1,3})\s?" + D + r"\s?(\d{1,3})\b(?!:)", lambda m, b, a: " ".join(
            cardinal(x, lang, False) for x in m.group(1, 2)) + " to " + cardinal(m.group(3), lang, False))
        t.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b(?!:\d)", lambda m, b, a: clock_en(m.group(1), m.group(2)))
        # $150 million, $533-million, $1.5 billion -> one hundred and fifty million dollars
        t.sub(r"([$£€])\s*(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)[\s-]?(thousand|million|billion|trillion)\b", lambda m, b, a: (
            (cardinal(m.group(2).replace(",", ""), "en", False) if "." not in m.group(2) else
             cardinal(m.group(2).split(".")[0], "en", False) + " point "
             + " ".join(cardinal(d, "en", False) for d in m.group(2).split(".")[1]))
            + f" {m.group(3)} " + {"$": "dollars", "£": "pounds", "€": "euros"}[m.group(1)]))
        t.sub(r"([$£€])\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?", lambda m, b, a: money_en(m))
    t.sub(r"(-?)(\d+(?:[.,]\d+)?)\s*°\s*([CF])\b", lambda m, b, a: (
        ("minus " if m.group(1) else "") + number_text(m.group(2), lang)
        + (" Grad " if de else " degrees ") + ("Celsius" if m.group(3) == "C" else "Fahrenheit")))
    t.sub(r"(\d+)\s*°", lambda m, b, a: cardinal(m.group(1), lang, False) + (" Grad" if de else " degrees"))
    t.sub(rf"(\d+(?:[.,]\d+)?)\s*%\s*{D}\s*(\d+(?:[.,]\d+)?)\s*%", lambda m, b, a: number_text(m.group(1), lang)
          + (" bis " if de else " to ") + number_text(m.group(2), lang) + (" Prozent" if de else " percent"))
    t.sub(r"(\d+(?:[.,]\d+)?)\s*%", lambda m, b, a: number_text(m.group(1), lang) + (" Prozent" if de else " percent"))

    # superscript ordinals in English books: 9^th, 31^st, 2^nd, 3^rd -> ninth, thirty-first ...
    if not de:
        t.sub(r"\b(\d+)\^(st|nd|rd|th)\b", lambda m, b, a: ordinal_en(m.group(1)))
    # 24/7 and 50/50 without "slash"
    t.sub(r"(?<![\d/])24/7(?![\d/])", lambda m, b, a: "vierundzwanzig sieben" if de else "twenty-four seven")
    t.sub(r"(?<![\d/])50/50(?![\d/])", lambda m, b, a: "fünfzig fünfzig" if de else "fifty-fifty")
    # simple fractions 1/2 ... 1/10 and their characters ½ ⅓ ¼ ⅕ ⅙ ⅐ ⅛ ⅑ ⅒ ¾
    # mixed numbers: 1½ cm -> eineinhalb Zentimeter, 2¾ -> zweidreiviertel, 3⅓ -> drei ein Drittel
    frac = FRACTIONS_DE if de else FRACTIONS_EN
    t.sub(r"(?<![\d/.,])1/(10|[2-9])(?![\d/])", lambda m, b, a: frac[int(m.group(1))])
    chars = "".join(FRACTION_CHARS) + "¾"
    units = UNITS_DE if de else UNITS_EN
    unit_keys = "|".join(re.escape(k) for k in sorted(units, key=len, reverse=True))
    t.sub(rf"(?:(?<![\d.,])(\d+(?:[.,]\d+)?)\s*{D}\s*)?(?<![\d.,])(\d+)\s?([{chars}])(?:\s?({unit_keys})(?![\wäöü²³]))?",
          lambda m, b, a: (number_text(m.group(1), lang) + (" bis " if de else " to ") if m.group(1) else "")
          + mixed_number(m.group(2), m.group(3), lang) + (" " + unit_plural(m.group(4), lang) if m.group(4) else ""))
    t.sub("[" + "".join(FRACTION_CHARS) + "]", lambda m, b, a: frac[FRACTION_CHARS[m.group(0)]])
    t.sub("¾", lambda m, b, a: "drei Viertel" if de else "three quarters")

    # dates with slashes: 3/5/1998 -> drei Schrägstrich fünf Schrägstrich ...
    slash = " Schrägstrich " if de else " slash "
    t.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\b", lambda m, b, a: slash.join(
        [cardinal(m.group(1), lang, False), cardinal(m.group(2), lang, False),
         cardinal(m.group(3), lang, len(m.group(3)) == 4)]))

    if de:
        # centuries: (im) 3.(-4.) Jh. -> (im) dritten (bis vierten) Jahrhundert(s)
        def century(m, before, after):
            gen = bool(GENITIVE.search(before))
            end = ending_de(before, "es")
            words = [ordinal_de(m.group(1), end)]
            if m.group(2):
                words += ["bis", ordinal_de(m.group(2), end)]
            ends = m.group(0).endswith(".") and (not after.strip() or re.match(r"\s+[A-ZÄÖÜ„»\"]", after))
            return " ".join(words) + (" Jahrhunderts" if gen else " Jahrhundert") + ("." if ends else "")
        t.sub(rf"\b(\d{{1,2}})\.(?:\s*{D}\s*(\d{{1,2}})\.)?\s*{CENTURY}", century)

        # numeric dates: am 3. 5. 1998 -> am dritten fünften neunzehnhundertachtundneunzig
        def numeric_date(m, before, after):
            end = ending_de(before, "er")
            return " ".join([ordinal_de(m.group(1), end), ordinal_de(m.group(2), end), cardinal(m.group(3), lang)])
        t.sub(r"\b(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4}|\d{2})\b", numeric_date)

        # day (range) before a month: 3.-4. Mai, am 3. Mai
        month_re = "|".join(m.capitalize() for m in months) + r"|Jan\.|Feb\.|Mär\.|Apr\.|Jun\.|Jul\.|Aug\.|Sept?\.|Okt\.|Nov\.|Dez\."

        def day_month(m, before, after):
            end = ending_de(before, "er")
            words = [ordinal_de(m.group(1), end)]
            if m.group(2):
                words += ["bis", ordinal_de(m.group(2), end)]
            return " ".join(words) + " "
        t.sub(rf"\b(\d{{1,2}})\.(?:\s*{D}\s*(\d{{1,2}})\.)?\s+(?=(?:{month_re}))", day_month)

        # S. 23 -> Seite, Nr. 5 -> Nummer
        # S. 206–217 -> Seite zweihundertsechs bis zweihundertsiebzehn (range kept together)
        t.sub(r"\bS\.\s?(\d+)\b(?![.,]\d)(?:\s?[–—-]\s?(\d+)\b)?",
              lambda m, b, a: "Seite " + cardinal(m.group(1), lang, False)
              + (" bis " + cardinal(m.group(2), lang, False) if m.group(2) else ""))
        t.sub(r"\bNr\.\s?(\d+)\b", lambda m, b, a: "Nummer " + cardinal(m.group(1), lang, False))
    else:
        t.sub(r"\b(\d+)(st|nd|rd|th)\s*(?:" + D + r"\s*(\d+)(st|nd|rd|th))?\s+(?:c\.|cent\.|century)",
              lambda m, b, a: ordinal_en(m.group(1)) + (" to " + ordinal_en(m.group(3)) if m.group(3) else "")
              + " century")
        t.sub(r"\b(" + "|".join(m.capitalize() for m in months) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
              lambda m, b, a: f"{m.group(1)} {ordinal_en(m.group(2))}, {cardinal(m.group(3), lang)}")
        t.sub(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(m.capitalize() for m in months) + r")\s+(\d{4})\b",
              lambda m, b, a: f"{m.group(2)} {ordinal_en(m.group(1))}, {cardinal(m.group(3), lang)}")
        t.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m, b, a: ordinal_en(m.group(1)))
        t.sub(r"\bc\.\s?(\d{3,4})\b", lambda m, b, a: "circa " + cardinal(m.group(1), lang))
        t.sub(r"\b(\d{4})s\b|’(\d{2})s\b|'(\d{2})s\b|\b([1-9]0)s\b", lambda m, b, a: decade_en(m))
        t.sub(r"\b(B\.?C\.?E?|A\.?D\.?|C\.?E\.?)(?=[\s,.;!?)]|$)",
              lambda m, b, a: " ".join(ch for ch in m.group(1) if ch.isalpha())
              + ("." if m.group(1).endswith(".") and not a.strip() else " ")
              if re.search(r"\d\s*$", b) or re.match(r"\s*\d", a) else None)
        t.sub(r"\bp\.\s?(\d+)\b", lambda m, b, a: "page " + cardinal(m.group(1), lang, False))
        t.sub(r"\bpp\.\s?(\d+)\s*" + D + r"\s*(\d+)\b",
              lambda m, b, a: f"pages {cardinal(m.group(1), lang, False)} to {cardinal(m.group(2), lang, False)}")
        t.sub(r"\b(?:No|no)\.\s?(\d+)\b", lambda m, b, a: "number " + cardinal(m.group(1), lang, False))
        t.sub(r"\b(?:vol|Vol)\.\s?(\d+)\b", lambda m, b, a: "volume " + cardinal(m.group(1), lang, False))
        t.sub(r"\b(?:ch|Ch)\.\s?(\d+)\b", lambda m, b, a: "chapter " + cardinal(m.group(1), lang, False))
        t.sub(r"\b(?:fig|Fig)\.\s?(\d+)\b", lambda m, b, a: "figure " + cardinal(m.group(1), lang, False))

    # units after a number (unambiguous ones written out; single letters are spelled)
    if de:
        keys = sorted(UNITS_DE, key=len, reverse=True)

        def unit_de(m, before, after):
            start, number, unit = m.group(1), m.group(2), m.group(3)
            word, gender = UNITS_DE[unit]
            if start:                                                  # 25–30 cm -> fünfundzwanzig bis dreißig Zentimeter
                return f"{number_text(start, lang)} bis {number_text(number, lang)} {PLURAL_DE.get(word, word)}"
            if number == "1":
                return ("eine " if gender == "f" else "ein ") + word
            return number_text(number, lang) + " " + PLURAL_DE.get(word, word)
        t.sub(rf"(?:(?<![\d.,])(\d+(?:[.,]\d+)?)\s*{D}\s*)?(\d+(?:[.,]\d+)?)\s?(" + "|".join(re.escape(k) for k in keys)
              + r")(?![\wäöü²³])", unit_de)
    else:
        keys = sorted(UNITS_EN, key=len, reverse=True)

        def unit_en(m, before, after):
            start, number, unit = m.group(1), m.group(2), m.group(3)
            word = UNITS_EN[unit]
            if start:                                                  # 25–30 cm -> twenty-five to thirty centimeters
                return f"{number_text(start, lang)} to {number_text(number, lang)} {word}"
            if number == "1":
                word = SINGULAR_EN.get(word, word[:-1] if word.endswith("s") and " " not in word else word)
            return number_text(number, lang) + " " + word
        t.sub(rf"(?:(?<![\d.,])(\d+(?:\.\d+)?)\s*{D}\s*)?(\d+(?:\.\d+)?)\s?(" + "|".join(re.escape(k) for k in keys)
              + r")(?![\w²³])", unit_en)
    t.sub(r"(\d+)\s?([a-zA-Z])(?![\w.])(?=\s|$|[,;:!?)])", lambda m, b, a: (
        number_text(m.group(1), lang) + " " + spell(m.group(2), lang, capital=False)) if
        not (lang != "de" and m.group(2) in "aI") else None)

    # powers: x^n, m^4, m⁴
    def power(m, before, after):
        base, exp = m.group(1), (m.group(2) or m.group(3)).translate(SUPERSCRIPT)
        base_spoken = number_text(base, lang) if base.isdigit() else spell(base, lang, capital=False)
        exp_spoken = number_text(exp, lang) if exp.isdigit() else spell(exp, lang, capital=False)
        return f"{base_spoken} {'hoch' if de else 'to the power of'} {exp_spoken}"
    t.sub(r"\b([A-Za-z]|\d+)\^([A-Za-z0-9]+)|\b([A-Za-z])([⁰¹²³⁴⁵⁶⁷⁸⁹]+)", lambda m, b, a: power(
        type("M", (), {"group": lambda self, i: [None, m.group(1) or m.group(3), m.group(2), m.group(4)][i]})(), b, a))

    # ranges and minus
    def dash_between(m, before, after):
        # "=" in the same sentence makes the dash a minus (not in the whole paragraph)
        start = re.split(r"[.!?]\s+(?=[A-ZÄÖÜ„»\"])", before)[-1]
        end = re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ„»\"])", after, maxsplit=1)[0]
        if "=" in start + m.group(0) + end:
            return f"{number_text(m.group(1), lang)} minus {number_text(m.group(2), lang)}"
        return f"{number_text(m.group(1), lang, True)} {'bis' if de else 'to'} {number_text(m.group(2), lang, True)}"
    t.sub(rf"(\d+(?:[.,]\d+)?)\s*{D}\s*(\d+(?:[.,]\d+)?)", dash_between)
    t.sub(rf"(?:(?<=^)|(?<=[\s(]))[{DASH}](\d+(?:[.,]\d+)?)", lambda m, b, a: "minus " + number_text(m.group(1), lang))
    t.sub(r"\s*=\s*", lambda m, b, a: " ist gleich " if de else " equals ")


    # remaining ordinals (German: 3. + lower case, months handled above)
    if de:
        def ordinal_rest(m, before, after):
            nxt = after.lstrip()
            first_word = re.match(r"[\wäöüÄÖÜß]+", nxt)
            first_word = first_word.group(0) if first_word else ""
            mid_sentence = before.strip() and not re.search(r"[.!?:]\s*$", before)
            noun_after = (nxt[:1].isupper() and mid_sentence and int(m.group(1)) <= 100
                          and first_word.lower() not in SENTENCE_STARTERS)
            if NO_ORDINAL_BEFORE.search(before):
                return None                      # "= 4. Draußen", "§ 5. Wählt": the dot ends the sentence
            if ARTICLE_EN.search(before) or ARTICLE_E.search(before) or nxt[:1].islower() or noun_after:
                end = ending_de(before, "er" if PREP_ER.search(before) else "e")
                return ordinal_de(m.group(1), end) + " "
            return None
        t.sub(r"\b(\d{1,3})\.\s+(?=\w)", ordinal_rest)


def money_en(m):
    symbol, whole, cents = m.group(1), m.group(2).replace(",", ""), m.group(3)   # $2,784 -> 2784
    name = {"$": ("dollar", "dollars"), "£": ("pound", "pounds"), "€": ("euro", "euros")}[symbol]
    out = f"{cardinal(whole, 'en', False)} {name[0] if whole == '1' else name[1]}"
    if cents and cents != "00":
        out += f" {cardinal(cents, 'en', False)}"
    return out


def decade_en(m):
    if m.group(1):
        value = int(m.group(1))
        if value % 1000 == 0:                                # 2000s -> two thousands
            return cardinal(value, "en", False) + "s"
        if value % 100 == 0:                                 # 1700s, 2500s -> seventeen / twenty-five hundreds
            return cardinal(value // 100, "en", False) + " hundreds"
        word = cardinal(value, "en")
        return word[:-1] + "ies" if word.endswith("y") else word + "s"
    two = int(m.group(2) or m.group(3) or m.group(4))
    word = cardinal(two, "en", False)
    return word[:-1] + "ies" if word.endswith("y") else word + "s"


def number_text(number, lang, year_ok=False):
    """3,5 -> drei Komma fünf; 1,80 -> eins Komma achtzig (two decimals: one number, German only);
    1.000 -> eintausend; 3.5 (en) -> three point five; 36.5 (de) -> sechsunddreißig Punkt fünf."""
    de = lang == "de"
    sep_dec, sep_th = ("," if de else "."), ("." if de else ",")
    if re.fullmatch(rf"\d{{1,3}}(?:{re.escape(sep_th)}\d{{3}})+", number):
        return cardinal(number.replace(sep_th, ""), lang, False)
    if de and "." in number:                          # German: a point is read as Punkt (5.1 -> fünf Punkt eins);
        whole, dec = number.split(".", 1)            # a decimal comma meant as 3.14 is fixed in the preparation
        return cardinal(whole, lang, False) + " Punkt " + cardinal(dec, lang, False)
    if sep_dec in number or sep_th in number:
        whole, dec = re.split(r"[.,]", number, maxsplit=1)
        if de and len(dec) == 2 and dec[0] != "0":
            return cardinal(whole, lang, False) + " Komma " + cardinal(dec, lang, False)
        return (cardinal(whole, lang, False) + (" Komma " if de else " point ")
                + " ".join(cardinal(d, lang, False) for d in dec))
    return cardinal(number, lang, year_ok)


SENTENCE_END_OK = {"usw.", "etc.", "u. a.", "u. v. m.", "ff.", "ebd.", "v. Chr.", "n. Chr.", "u. ä.", "o. ä.",
                   "Anm.", "e.g.", "i.e."}        # not "vs.": it never ends a sentence ("Myopia vs. Hyperopia")


def see_also(t):
    """German: s. Kap. 3 / s. S. 12 / s. Abb. 2 -> siehe ... (before the numbers turn S. 12 into Seite zwölf)."""
    if t.lang == "de":
        t.sub(r"(?<![\w.])s\.\s?(?=(?:Kap\.|Kapitel|Abschn\.|Abschnitt|Abb\.|Abbildung|Tab\.|Tabelle|S\.|Seite)(?!\w))",
              lambda m, b, a: "siehe ")


def abbreviations(t):
    rows = lists()["abbr_de" if t.lang == "de" else "abbr_en"]
    for abbr, spoken, _ in sorted(rows, key=lambda r: -len(r[0])):
        parts = [p for p in abbr.replace(" ", "").split(".") if p]
        pattern = r"(?<![\w.])" + r"\.\s?".join(re.escape(p) for p in parts) + (r"\." if abbr.endswith(".") else "")

        def expand(m, b, a, s=spoken, abbr=abbr):
            # the dot of the abbreviation also ends the sentence: keep a full stop for the pause
            ends = abbr in SENTENCE_END_OK and (not a.strip() or re.match(r"\s+[A-ZÄÖÜ„»\"]", a))
            return s + ("." if ends else "")
        t.sub(pattern + r"(?!\w)", expand)
    if t.lang == "de":
        t.sub(r"\b([A-ZÄÖÜ][a-zäöüß]*str|Str)\.", lambda m, b, a: m.group(1)[:-3] + ("straße" if m.group(1)[:-3]
                                                                                    else "Straße"))
        t.sub(r"\bFr\.\s(?=[A-ZÄÖÜ])", lambda m, b, a: "Frau ")
        t.sub(r"\bSt\.\s(?=[A-ZÄÖÜ])", lambda m, b, a: "Sankt ")
    else:
        t.sub(r"\bSt\.\s(?=[A-Z])", lambda m, b, a: "Saint ")
        t.sub(r"(?<=[A-Z][a-z])\sSt\.", lambda m, b, a: " Street")
        t.sub(r"(?<=\w)\sSt\.", lambda m, b, a: " Street")


def single_letters(t):
    de = t.lang == "de"

    def letter(m, before, after):
        ch = m.group(1)
        if not de:
            if ch in "aAI":
                return None
            return ch.upper() + (" " if m.group(2) else "")
        return LETTERS_DE[ch.lower()].capitalize() if ch.isupper() else LETTERS_DE[ch.lower()]
    # initial with dot followed by more text (S. Müller -> Ess Müller), or a lone letter
    t.sub(r"(?<![\w@.])([A-Za-zÄÖÜäöü])(\.(?=\s+\S))", letter)
    t.sub(r"(?<![\w@.'’])([A-Za-zÄÖÜäöü])()(?![\w'’@])", letter)


def special_characters(t):
    de = t.lang == "de"
    t.sub(r"(\w)\*(innen|in)\b", lambda m, b, a: f"{m.group(1)} {m.group(2)}")       # Lehrer*innen
    t.sub(r"\bund/oder\b", lambda m, b, a: "und oder")
    t.sub(r"\band/or\b", lambda m, b, a: "and or")
    t.sub(r"#\s?(\d+)", lambda m, b, a: ("Nummer " if de else "number ") + cardinal(m.group(1), t.lang, False))
    t.sub(r"~\s?(\d+)", lambda m, b, a: ("circa " if de else "about ") + cardinal(m.group(1), t.lang, False))
    t.sub(r"(?<=\w)\*(?=[\s,.;:!?)]|$)", lambda m, b, a: "")                            # footnote star
    t.sub(r"(?<![*\s])\s?\*\s?(?![*\s])|(?<=\s)\*(?=\s)(?!\s\*)",
          lambda m, b, a: None if re.search(r"\*\s*\*", b[-3:] + m.group(0) + a[:3]) else
          (" Stern " if de else " asterisk "))
    t.sub(r"\s?(?:->|=>|→)\s?", lambda m, b, a: " Pfeil " if de else " arrow ")
    t.sub(r"\s?(?:<-|<=)\s?(?!\d)", lambda m, b, a: " Pfeil zurück " if de else " arrow back ")
    names = {"/": ("Schrägstrich", "slash"), "\\": ("Bäcksläsch", "backslash"), "#": ("Raute", "hash"),
             "&": ("und", "and"), "+": ("plus", "plus"), "~": ("Tilde", "tilde"), "@": ("ät", "at"),
             "§": ("Paragraf", "section"), "×": ("mal", "times"), "÷": ("geteilt durch", "divided by"),
             "±": ("plus minus", "plus or minus"), "<": ("kleiner als", "less than"),
             ">": ("größer als", "greater than"), "≈": ("ungefähr", "approximately"), "→": ("Pfeil", "arrow"),
             "|": ("senkrechter Strich", "vertical bar")}
    t.sub(r"[/\\#&+~@§×÷±<>≈→|]", lambda m, b, a: " " + names[m.group(0)][0 if de else 1] + " ")
    t.sub(r":(?=\\)|(?<=[A-Za-z]):(?=[\\/])", lambda m, b, a: " Doppelpunkt " if de else " colon ")
    # dashes between words: a pause like a comma
    t.sub(rf"\s+[{DASH}]\s+|(?<=[^\W\d])[–—](?=[^\W\d])", lambda m, b, a: ", ")


UNIT_KEYS = "|".join(re.escape(k) for k in sorted(UNITS_DE, key=len, reverse=True))
SECTION_TRIGGER = re.compile(r"(?i)\b(Kapitel|Kap\.|Abschnitt|Abschn\.|Abbildung|Abb\.|Tabelle|Tab\.|Version|Teil|Punkt|"
                             r"Ziffer|Nr\.|Nummer|§)\s*$")


def dotted_numbers(t, para_start):
    """German: 5.1.2. -> fünf Punkt eins Punkt zwei, 192.168.0.1 -> ... Punkt ... (not dates, not 1.000.000);
    5.1 and 3.14 -> Punkt everywhere (not 12.30 Uhr, not a date like "am 3.5." unless after Kapitel ...)."""
    if t.lang != "de":
        return

    def convert(m, before, after):
        parts = m.group(1).split(".")
        if all(len(p) == 3 for p in parts[1:]):
            return None                                              # 1.000 / 1.000.000
        if len(parts) == 3 and len(parts[2]) in (2, 4) and 1 <= int(parts[0]) <= 31 and 1 <= int(parts[1]) <= 12:
            return None                                              # 3.5.1998 / 3.5.98: date rule
        if len(parts) == 2:
            start = para_start and not before.strip()
            if re.match(r"\s*(Uhr|h)\b", after) or re.match(r"\s*(?:%|‰|(?:" + UNIT_KEYS + r")\b)", after):
                return None                                          # 12.30 Uhr; 2.5 kg, 3.5 %: unit rules
            date = after.startswith(".") and 1 <= int(parts[0]) <= 31 and 1 <= int(parts[1]) <= 12
            if date and not (start or SECTION_TRIGGER.search(before)):
                return None                                          # am 3.5. (date without year)
        return " Punkt ".join(number_text(p, "de") for p in parts)
    t.sub(r"(?<![\d.,])(\d+(?:\.\d+)+)(?=\.?(?:\s|$|[,;:!?)]))", convert)


def enumeration(t, para_start):
    """1. / 1) at the start of a paragraph: Erstens. ... Zwölftens. / First. ... (from 13 on: the number)."""
    if not para_start:
        return
    de = t.lang == "de"
    months = "|".join(MONTHS_DE + MONTHS_EN)

    def enum(m, before, after):
        if before.strip():
            return None
        if re.match(rf"\s*(?:{months})\b", after, re.I) or re.match(rf"\s*{CENTURY}", after) or \
                re.match(r"\s*\d", after):
            return None
        n = int(m.group(1))
        if de:
            word = (n2w(n, "de", to="ordinal")[:-1] + "ens") if n <= 12 else n2w(n, "de")
        else:
            word = ordinal_en(n) if n <= 12 else n2w(n, "en")
        return word[:1].upper() + word[1:] + ". "
    t.sub(r"^\s*(\d{1,2})[.)]\s+(?=\S)", enum)


def caps_words(t):
    lang = t.lang
    # Roman numerals are not converted: they are spelled like other capitals (the preparation of the
    # book writes them out where they are meant as numbers, see prepare_ebook.readme)
    # a whole sentence in capitals (heading "LEKTÜRE FÜNF"): words, not letters; listed acronyms stay spelled
    raw = "".join(text for done, text in t.pieces if done is None)
    if len(re.findall(r"[A-ZÄÖÜ]{2,}", raw)) >= 2 and not re.search(r"[a-zäöüß]", raw):
        acronyms = lists()["acronyms"] if lang == "de" else {}
        t.sub(r"(?<![\w-])([A-ZÄÖÜ]{2,})(?![\wäöü])", lambda m, b, a: acronyms.get(m.group(1), m.group(1).capitalize()))
        return
    t.sub(r"(?<![\w-])([A-ZÄÖÜ]{2,})(s?)(?![\wäöü])", lambda m, b, a: capitals(m, b, a, lang))


def remaining_numbers(t):
    lang = t.lang
    if lang == "de":
        t.sub(r"\b\d{1,3}(?:\.\d{3})+\b(?![.,]\d)", lambda m, b, a: number_text(m.group(0), lang))
        t.sub(r"\b(\d+),(\d+)\b", lambda m, b, a: number_text(m.group(0), lang))
    else:
        t.sub(r"\b\d{1,3}(?:,\d{3})+\b(?![.,]\d)", lambda m, b, a: number_text(m.group(0), lang))
        t.sub(r"\b(\d+)\.(\d+)\b", lambda m, b, a: number_text(m.group(0), lang))
    t.sub(r"\d+", lambda m, b, a: cardinal(m.group(0), lang))


OTHER_LANGUAGES = ("fr", "es", "it", "pt", "nl")


def other_language(text, lang):
    """Tagged French, Spanish, Italian, Portuguese, Dutch: numbers as words, nothing else."""
    text = re.sub(r"\s*;", ".", text.replace("\u00ad", ""))
    from num2words import num2words
    spoken = re.sub(r"\d+", lambda m: num2words(int(m.group(0)), lang=lang), text)
    return [(lang, spoken)] if spoken.strip() else []


def split_glued(text):
    """A number glued to letters gets a space: x2 -> x 2, B2 -> B 2, MP3 -> MP 3, 3D -> 3 D, 2AM -> 2 AM.
    Not before lowercase endings (1990s, 5km, 3rd, 90er) and not inside e-mail or web addresses."""
    keep = [m.span() for pattern in (EMAIL, URL) for m in re.finditer(pattern, text)]

    def outside(m):
        return not any(a <= m.start() < b for a, b in keep)

    text = re.sub(r"(?<=[A-Za-zÄÖÜäöüß])(?=\d)", lambda m: " " if outside(m) else "", text)
    return re.sub(r"(?<=\d)(?=[A-ZÄÖÜ]|x(?![a-z]))", lambda m: " " if outside(m) else "", text)


def prepare(text, lang="de", para_start=False):
    """One sentence (or a piece of one) -> [(language, spoken text)]. lang: 'de' or 'en' (book or tagged part);
    French, Spanish, Italian, Portuguese, Dutch (tagged parts) only get their numbers written out."""
    if lang[:2] in OTHER_LANGUAGES:
        return other_language(text, lang[:2])
    lang = "de" if lang.startswith("de") else "en"
    text = text.replace("­", "")
    text = re.sub(r"\s*;", ".", text)                       # a semicolon is read like a full stop
    text = split_glued(text)
    t = Text(text, lang)
    t.sub(EMAIL, lambda m, b, a: address(m.group(0), lang))
    t.sub(URL, lambda m, b, a: address(m.group(0), lang) if ("." in m.group(0) and (
        "/" in m.group(0) or "www" in m.group(0).lower() or not re.match(r"\s*[A-ZÄÖÜ]", a))) else None)
    if lang == "de":                                        # before Sanskrit: Jalapeño, Señor
        word_list(t, lists()["foreign"], "de")
        word_list(t, lists()["tibetan_de"], "de")
    foreign_scripts(t)
    if lang == "en":
        word_list(t, lists()["hints_en"], "en")
    if lang == "de":
        t.sub(r"\bW-LAN\b", lambda m, b, a: lists()["acronyms"].get("W-LAN", "weh-lahn"))
    digit_strings(t)
    see_also(t)
    dotted_numbers(t, para_start)
    enumeration(t, para_start)
    numbers_and_dates(t)
    abbreviations(t)
    caps_words(t)
    single_letters(t)
    special_characters(t)
    if lang == "de" and DETECT_ENGLISH:
        english_in_german(t)
    remaining_numbers(t)
    return t.segments()


def scan(text, lang="de", para_start=False):
    """prepare() plus what the models do not know: (segments, [(kind, original, spoken)])."""
    global _found
    _found = []
    try:
        segments = prepare(text, lang, para_start)
        if lang.startswith("de"):
            for seg_lang, spoken in segments:
                if seg_lang == "en":
                    note("English (detected)", spoken, spoken)
        return segments, _found
    finally:
        _found = None


def show(segments, book_lang="de"):
    book = "de" if book_lang.startswith("de") else "en"
    out = " ".join(text if lang == book else f"⟨{lang}: {text}⟩" for lang, text in segments)
    return re.sub(r"\s+([,.!?;:])", r"\1", out)


# ---------------------------------------------------------------- self-test

TESTS_DE = [
    ("›Du hast ihn losgelassen!‹ ›Bitte,‹ sagte die Linke.", "\"Du hast ihn losgelassen!\" \"Bitte,\" sagte die Linke."),
    ("„So“ und ‚so‘ und »so« geht’s nicht.", "\"So\" und \"so\" und \"so\" gehts nicht."),
    ("Für's Klo hab'n S' g'sagt.", "Fürs Klo habn S' gsagt."),
    ("Er kam; sie ging.", "Er kam. sie ging."),
    ("Im Saal waren 1.000 Lampen.", "Im Saal waren eintausend Lampen."),
    ("Der Kurs beginnt um 14:30 Uhr.", "Der Kurs beginnt um vierzehn Uhr dreißig."),
    ("Er endet um 1 Uhr.", "Er endet um ein Uhr."),
    ("Das Buch kostet 3,50 €.", "Das Buch kostet drei Euro fünfzig."),
    ("Die Steuer beträgt 20 %.", "Die Steuer beträgt zwanzig Prozent."),
    ("Der Wert ist 3,75.", "Der Wert ist drei Komma fünfundsiebzig."),
    ("Du bist über 1,80 groß, er 1,05 und sie 1,5.", "Du bist über eins Komma achtzig groß, er eins Komma null fünf und sie eins Komma fünf."),
    ("Der Wert ist 3,141.", "Der Wert ist drei Komma eins vier eins."),
    ("Wir treffen uns am 3. Mai.", "Wir treffen uns am dritten Mai."),
    ("Das war 1998.", "Das war neunzehnhundertachtundneunzig."),
    ("1. Die Vorbereitung beginnt.", "Erstens. Die Vorbereitung beginnt.", True),
    ("12. Den Schüler prüfen.", "Zwölftens. Den Schüler prüfen.", True),
    ("13. Der Lehrer spricht.", "Dreizehn. Der Lehrer spricht.", True),
    ("1) Das Mandala vorbereiten.", "Erstens. Das Mandala vorbereiten.", True),
    ("Er lebte 1708 – 1757.", "Er lebte siebzehnhundertacht bis siebzehnhundertsiebenundfünfzig."),
    ("Lies Seite 3 – 5.", "Lies Seite drei bis fünf."),
    ("Es gilt 7 - 3 = 4.", "Es gilt sieben minus drei ist gleich vier."),
    ("Draußen hat es -5 °C.", "Draußen hat es minus fünf Grad Celsius."),
    ("Er kam – wie immer – zu spät.", "Er kam, wie immer, zu spät."),
    ("Das Treffen war am 3. 5. 1998.", "Das Treffen war am dritten fünften neunzehnhundertachtundneunzig."),
    ("Der Kurs läuft 3.-4. Mai.", "Der Kurs läuft dritter bis vierter Mai."),
    ("Wir kommen am 3.-4. Mai.", "Wir kommen am dritten bis vierten Mai."),
    ("Das Datum lautet 3/5/1998.", "Das Datum lautet drei Schrägstrich fünf Schrägstrich neunzehnhundertachtundneunzig."),
    ("Das Kloster stammt aus dem 3. Jh.", "Das Kloster stammt aus dem dritten Jahrhundert."),
    ("Er lebte im 3.-4. Jh.", "Er lebte im dritten bis vierten Jahrhundert."),
    ("Die Lehrer des 3. Jhdt. waren berühmt.", "Die Lehrer des dritten Jahrhunderts waren berühmt."),
    ("Das geschah 500 v. Chr.", "Das geschah fünfhundert vor Christus."),
    ("Heute hat es 20 °C.", "Heute hat es zwanzig Grad Celsius."),
    ("Das griechische Wort λόγος bedeutet Wort.", "Das griechische Wort logos bedeutet Wort."),
    ("Auch ψυχή und εὐαγγέλιον kommen vor.", "Auch psüchä und evangelion kommen vor."),
    ("Der Gott hieß Ζεύς.", "Der Gott hieß Zeus."),
    ("Die Musik ist von Чайковский.", "Die Musik ist von Tschaikowski."),
    ("Die Stadt heißt Москва.", "Die Stadt heißt Moskwa."),
    ("Sie blieb throughout ruhig.", "Sie blieb sru-aut ruhig."),
    ("Er nannte es the way of the bodhisattva.", "Er nannte es ⟨en: the way of the⟩ Bodhisattwa."),
    ("Wir üben mindfulness und awareness.", "Wir üben Meindfullness und Ahwährness."),
    ("Das Backlog ist voll.", "Das Bäcklog ist voll."),
    ("Die Reviews sind gut.", "Die Riefjuhs sind gut."),
    ("Mein iPhone klingelt.", "Mein Eifohn klingelt."),
    ("Die Feedback-Runde beginnt.", "Die Fiedbäck-Runde beginnt."),
    ("Die Teamarbeit läuft.", "Die Teamarbeit läuft."),
    ("Das ist OK.", "Das ist okey."),
    ("Das ist okay.", "Das ist okay."),
    ("Der User meldet sich.", "Der Juser meldet sich."),
    ("Well done!", "Welldann!"),
    ("Sie hat einen PhD.", "Sie hat einen Pi äidsch die."),
    ("Die IT hilft.", "Die Eihtieh hilft."),
    ("Das Mantra lautet ཨོཾ་མ་ཎི་པདྨེ་ཧཱུྃ.", "Das Mantra lautet om mani peme hung."),
    ("Die Buddhas heißen སངས་རྒྱས.", "Die Buddhas heißen sangje."),
    ("Auf Sanskrit sagt man Oṃ maṇi padme hūṃ.", "Auf Sanskrit sagt man Om mani padme huhm."),
    ("Der Name lautet Avalokiteśvara.", "Der Name lautet Awalokiteschwara."),
    ("Der Bodhisattva heißt auf Chinesisch 觀音.", "Der Bodhisattwa heißt auf Chinesisch guanjin."),
    ("Das Land 西藏.", "Das Land chitsang."),
    ("Das ist z. B. wichtig.", "Das ist zum Beispiel wichtig."),
    ("Das ist z.B. wichtig.", "Das ist zum Beispiel wichtig."),
    ("Lies S. 23.", "Lies Seite dreiundzwanzig."),
    ("Ruf +43676 1234567 an, ISBN 978-3-16-148410-0.",
     "Ruf plus vier drei sechs sieben sechs, eins zwei drei vier fünf sechs sieben an, Ih Ess Beh Enn neun sieben acht, drei, eins sechs, eins vier acht vier eins null, null."),
    ("Seit 9/11 ist alles anders.", "Seit nein ileven ist alles anders."),
    ("LEKTÜRE VIER UND FÜNF", "Lektüre Vier Und Fünf"),
    ("Lektüre FÜNF", "Lektüre Eff Üh Enn Eff"),
    ("Was beinhaltet das? Beinhalten sie es?", "Was be-inhaltet das? be-inhalten sie es?"),
    ("Format A4 und B2, ein 3D-Film, speed x2.", "Format Ah vier und Beh zwei, ein drei Deh-Film, speed iks zwei."),
    ("Lies S. 206–217 und S. 1-111.", "Lies Seite zweihundertsechs bis zweihundertsiebzehn und Seite eins bis einhundertelf."),
    ("Geshe Chekawa Yeshe Dorje und Gyalwa Yang Gunpa.", "Gesche Tschekawa Jesche Dordsche und Gjalwa Jang Gunpa."),
    ("Die Bodhisattvas und Je Tsongkapa.", "Die Bodhisattwas und Dsche Tsongkapa."),
    ("Der Mahayana-Buddhismus nach Shantideva.", "Der Mahajana-Buddhismus nach Schantidewa."),
    ("Das schrieb S. Müller.", "Das schrieb Ess Müller."),
    ("Frag Dr. Roach.", "Frag Doktor Roach."),
    ("Die EU und die USA verhandeln.", "Die Eh Uh und die Uh Ess Ah verhandeln."),
    ("Der ORF berichtet.", "Der Oh Er Eff berichtet."),
    ("Das WLAN ist schnell.", "Das weh-lahn ist schnell."),
    ("Das W-LAN ist schnell.", "Das weh-lahn ist schnell."),
    ("Nimm 9 g Salz.", "Nimm neun geh Salz."),
    ("Die Wand ist 3m hoch.", "Die Wand ist drei em hoch."),
    ("Das Buch ist von J. R. R. Tolkien.", "Das Buch ist von Jott Err Err Tolkien."),
    ("Er fährt einen BMW.", "Er fährt einen Beh Em Weh."),
    ("MDMA ist verboten.", "Em Deh Em Ah ist verboten."),
    ("ADAM und STEPS sind Programme.", "Adam und Steps sind Programme."),
    ("ARSCHLOCH!", "Arschloch!"),
    ("ICH FINDE ES NICHT!", "Ich Finde Es Nicht!"),
    ("Er hat zwei CDs.", "Er hat zwei Tseh Dehs."),
    ("Wir laufen 5 km.", "Wir laufen fünf Kilometer."),
    ("Das dauert 1 Std.", "Das dauert eine Stunde"),
    ("Das Paket wiegt 2,5 kg.", "Das Paket wiegt zwei Komma fünf Kilogramm."),
    ("Erlaubt sind 100 km/h.", "Erlaubt sind einhundert Kilometer pro Stunde."),
    ("Der Raum hat 20 m².", "Der Raum hat zwanzig Quadratmeter."),
    ("Die Formel lautet x^n.", "Die Formel lautet iks hoch enn."),
    ("Schreib an info@orf.at.", "Schreib an info ät Oh Er Eff Punkt ah teh."),
    ("Infos unter https://www.diamondmind.academy/kurse/lojong.",
     "Infos unter weh weh weh Punkt daiamond meind Punkt äkädemy Schrägstrich kurse Schrägstrich lo dschong."),
    ("Wähle A/B.", "Wähle Ah Schrägstrich Beh."),
    ("Lies Kapitel #3.", "Lies Kapitel Nummer drei."),
    ("Es gilt 2 + 2 = 4.", "Es gilt zwei plus zwei ist gleich vier."),
    ("Es kamen ~20 Personen.", "Es kamen circa zwanzig Personen."),
    ("Siehe § 5.", "Siehe Paragraf fünf."),
    ("Wählt und/oder.", "Wählt und oder."),
    ("Das war ein Déjà-vu.", "Das war ein Deschawü."),
    ("Das war ein Deja vu.", "Das war ein Deschawü."),
    ("Wieder so ein Dejavu.", "Wieder so ein Deschawü."),
    ("So ein Fauxpas!", "So ein Fopah!"),
    ("So ein Faux-pas!", "So ein Fopah!"),
    ("C'est la vie, sagte sie.", "Sä la wih, sagte sie."),
    ("Er meinte nur: C’est la vie.", "Er meinte nur: Sä la wih."),
    ("Voilà, fertig. Voila!", "Woila, fertig. Woila!"),
    ("Das Rendezvous war kurz.", "Das Rondewu war kurz."),
    ("Sie zeigt viel Engagement.", "Sie zeigt viel Angaschmo."),
    ("Zum Frühstück zwei Croissants.", "Zum Frühstück zwei Croissants."),     # no spelling that sounds right
    ("Der Grand Prix beginnt.", "Der Grand Prie beginnt."),
    ("Ein Hauch von Ressentiment.", "Ein Hauch von Resontimo."),
    ("Wir essen Gnocchi und Bruschetta.", "Wir essen Njokki und Brusketta."),
    ("Mit Jalapeño oder Jalapeno.", "Mit Chalapenjo oder Chalapenjo."),
    ("Bon appétit und Savoir-vivre.", "Bon appetit und Sawoar-wiw."),
    ("Das Restaurant und die Garage.", "Das Restaurant und die Garage."),
    ("Wir arbeiten mit Scrum und SAFe.", "Wir arbeiten mit Scram und Säv."),
    ("Das Framework passt, der Scrum Master auch.", "Das Främwörk passt, der Scram Master auch."),
    ("Das Daily Standup beginnt, das Stand-up auch.", "Das Daily Sdändab beginnt, das Sdändab auch."),
    ("Der Safe ist zu, das ist safe.", "Der Säv ist zu, das ist safe."),
    ("Das übernimmt der Verlag bzw. Autor.", "Das übernimmt der Verlag beziehungsweise Autor."),
    ("Das macht etwa 10 % - 15 % aus.", "Das macht etwa zehn bis fünfzehn Prozent aus."),
    ("Wir arbeiten an der Lösung XY.", "Wir arbeiten an der Lösung Iks Üpsilon."),
    ("Auch bei der 2. W-Frage ist es wichtig.", "Auch bei der zweiten Weh-Frage ist es wichtig."),
    ("Sie wohnt in der Gartenstr. 16 in Wien.", "Sie wohnt in der Gartenstraße sechzehn in Wien."),
    ("Die Str. ist gesperrt.", "Die Straße ist gesperrt."),
    ("5.1.2. Gefühlsfrage", "fünf Punkt eins Punkt zwei. Gefühlsfrage", True),
    ("5.1. Offene Fragearten", "fünf Punkt eins. Offene Fragearten", True),
    ("Siehe Kapitel 5.1 und Abschnitt 9.10.", "Siehe Kapitel fünf Punkt eins und Abschnitt neun Punkt zehn."),
    ("Abb. 5.1 zeigt den Wert 3.14.", "Abbildung fünf Punkt eins zeigt den Wert drei Punkt vierzehn."),
    ("Der Wert 3,4 steht in Tab. 2.3.", "Der Wert drei Komma vier steht in Tabelle zwei Punkt drei."),
    ("Mehr dazu s. Kap. 3 und s. S. 12.", "Mehr dazu siehe Kapitel drei und siehe Seite zwölf."),
    ("Ein griech. Wort, um 12.30 Uhr, 2.5 kg.", "Ein griechisch Wort, um zwölf Uhr dreißig, zwei Punkt fünf Kilogramm."),
    ("Die IP-Adresse ist 192.168.0.1.", "Die Ei Pih-Adresse ist einhundertzweiundneunzig Punkt einhundertachtundsechzig Punkt null Punkt eins."),
    ("Das war am 3.5.1998.", "Das war am dritten fünften neunzehnhundertachtundneunzig."),
    ("Es kamen 1.000.000 Menschen.", "Es kamen eine Million Menschen."),
    ("Ist es O.K., wenn wir das machen?", "Ist es okey, wenn wir das machen?"),
    ("Was bedeutet NLP? Eine NLP-Ausbildung.", "Was bedeutet en-el-peh? Eine en-el-peh-Ausbildung."),
    ("Sie coacht gern. Du coachst, er coachte, wir coachen.", "Sie Kohtscht gern. Du Kohtschst, er Kohtschte, wir Kohtschen."),
    ("Sie wurde gecoacht, wir coachten.", "Sie wurde gekohtscht, wir Kohtschten."),
    ("Ludwig M. Müller kam.", "Ludwig Em Müller kam."),
    ("Wir sind 24/7 erreichbar, das ist 50/50.", "Wir sind vierundzwanzig sieben erreichbar, das ist fünfzig fünfzig."),
    ("Etwa 1/3 und ½ Liter, dazu ¼ Stunde.", "Etwa ein Drittel und ein halb Liter, dazu ein Viertel Stunde."),
    ("Eine Rute von 1½ cm Stärke, 2¾ Stunden, 3⅓ Teile und ¾ Liter.",
     "Eine Rute von eineinhalb Zentimeter Stärke, zweidreiviertel Stunden, drei ein Drittel Teile und drei Viertel Liter."),
    ("Sie ist etwa 25–30 cm lang, 1–1½ cm dick und liegt 1,20-1,40 km entfernt.",
     "Sie ist etwa fünfundzwanzig bis dreißig Zentimeter lang, eins bis eineinhalb Zentimeter dick und liegt eins Komma zwanzig bis eins Komma vierzig Kilometer entfernt."),
    ("Am 1/2/2003 war es so.", "Am eins Schrägstrich zwei Schrägstrich zweitausenddrei war es so."),
    ("Im Konfliktmanagement und bei Businessterminen.", "Im Konflikt-Mänätschment und bei Bissness-terminen."),
    ("Das Kundenfeedback im Feedbackgespräch.", "Das Kunden-Fiedbäck im Fiedbäck-gespräch."),
    ("Im Einzelretreat, in Retreatzentren und Meditationsretreats.", "Im Einzel-Ritriet, in Ritriet-zentren und Meditations-Ritriets."),
    ("Ein Onlinekurs und ein Softwareupdate.", "Ein Onlein-kurs und ein Softwähr-Apdäit."),
    ("Mit Zeitmanagementmethoden und Teamworkshops.", "Mit Zeit-Mänätschment-methoden und Team-Wörkschops."),
    ("Ein Zeitschriftenabonnement.", "Ein Zeitschriften-Abonnmo."),
    ("Der Businesscoach hilft.", "Der Bissness-Kohtsch hilft."),
    ("Der Jobcenter und die Teamleitung.", "Der Jobcenter und die Teamleitung."),
    ("Das ist das K.O. des Gesprächs.", "Das ist das Kah Oh des Gesprächs."),
    ("Der gekonnte Small Talk und Smalltalk.", "Der gekonnte Smohltohk und Smohltohk."),
    ("Step by step und Coaches im Videochat mit dem Talkpartner.", "Stepp bai Stepp und Kohtsches im Videotschät mit dem Tohkpartner."),
    ("Telefon-Chats sind praktisch.", "Telefon-Tschäts sind praktisch."),
    ("Team-Building-Games sind ein Game.", "Tiem-Building-Gähms sind ein Gähm."),
    ("Das gilt v. a. für Kinder, zum Bsp. hier.", "Das gilt vor allem für Kinder, zum Beispiel hier."),
    ("Es dauert max. 10 Minuten.", "Es dauert maximal zehn Minuten."),
    ("Es dauert min. 5 Minuten.", "Es dauert min. fünf Minuten."),          # min. = Minimum or Minute: stays
    ("Das dauert 5 min. Danach geht es weiter.", "Das dauert fünf Minuten. Danach geht es weiter."),
    ("Wir sind live dabei beim Live-Konzert.", "Wir sind leif dabei beim leif-Konzert."),
    ("Die Work-Life-Balance stimmt.", "Die Work-leif-Balance stimmt."),
    ("Siehe § 5. Wählt und/oder.", "Siehe Paragraf fünf. Wählt und oder."),
    ("Es gilt 7 - 3 = 4. Draußen hat es -5 °C.", "Es gilt sieben minus drei ist gleich vier. Draußen hat es minus fünf Grad Celsius."),
    ("Lies Seite 3 – 5. Es gilt 7 - 3 = 4.", "Lies Seite drei bis fünf. Es gilt sieben minus drei ist gleich vier."),
    ("(-> Schüler einer Klasse)", "(Pfeil Schüler einer Klasse)"),
    ("Die Lehrer*innen sind da.", "Die Lehrer innen sind da."),
    ("Der Kurs XIV beginnt.", "Der Kurs Iks Ih Fau beginnt."),                 # Roman numerals are spelled
    ("Die Praxis heißt Lojong.", "Die Praxis heißt lo dschong."),
    ("Geshe Michael Roach lehrt.", "Gesche Meikl Rohtsch lehrt."),
    ("Er wurde 12. Den Rest kennt man.", "Er wurde zwölf. Den Rest kennt man."),
    ("Das schrieb er usw. Dann ging er.", "Das schrieb er und so weiter. Dann ging er."),
    ("Der Raum hat 20 m² und m⁴.", "Der Raum hat zwanzig Quadratmeter und em hoch vier."),
    ("Das ist der 3. Weg.", "Das ist der dritte Weg."),
    ("In 1. Linie gilt das.", "In erster Linie gilt das."),
]
TESTS_EN = [
    ("“my” and ‘my’ – don’t, the students’ books, rock ’n’ roll.", "\"my\" and \"my\", don’t, the students’ books, rock ’n’ roll."),
    ("He said 'stop' and didn't.", "He said \"stop\" and didn't."),
    ("The Black Rose in Washington DC attracts them.", "The Black Rose in Washington D C attracts them."),
    ("Joanna L. Krotz of Marketing Intelligence believes that.", "Joanna L Krotz of Marketing Intelligence believes that."),

    ("The January 9^th edition, the May 31^st edition, the 18^th Century, the 2^nd and 3^rd.",
     "The January ninth edition, the May thirty-first edition, the eighteenth Century, the second and third."),
    ("You are the 24/7 love of my life, a 50/50 relationship.", "You are the twenty-four seven love of my life, a fifty-fifty relationship."),
    ("He is with us about 1/3 of the time, ½ hour or ¼ mile.", "He is with us about one third of the time, one half hour or one quarter mile."),
    ("Tone evaluation (Myopia vs. Hyperopia): cats vs. dogs.", "Tone evaluation (Myopia versus Hyperopia): cats versus dogs."),
    ("It takes 1½ hours and 2¾ cups; the rod is 25–30 cm long.",
     "It takes one and a half hours and two and three quarters cups. the rod is twenty-five to thirty centimeters long."),
    ("1. Prepare the altar.", "First. Prepare the altar.", True),
    ("13. Light the candle.", "Thirteen. Light the candle.", True),
    ("It was the 21st day.", "It was the twenty-first day."),
    ("He was born in 1998.", "He was born in nineteen ninety-eight."),
    ("She left in 2005.", "She left in two thousand five."),
    ("Music from the 1990s.", "Music from the nineteen nineties."),
    ("It happened on March 3, 1998.", "It happened on March third, nineteen ninety-eight."),
    ("The date was 3/5/1998.", "The date was three slash five slash nineteen ninety-eight."),
    ("Monks lived there in the 3rd–4th c.", "Monks lived there in the third to fourth century"),
    ("It was built c. 1200.", "It was built circa twelve hundred."),
    ("That was 500 BC.", "That was five hundred B C."),
    ("We meet at 3:30 p.m.", "We meet at three thirty p m."),
    ("It costs $5.", "It costs five dollars."),
    ("Worth $2,784, then $12,000.", "Worth two thousand, seven hundred and eighty-four dollars, then twelve thousand dollars."),
    ("It grossed $150 million, a $533-million judgment, $1.5 billion.",
     "It grossed one hundred and fifty million dollars, a five hundred and thirty-three million dollars judgment, one point five billion dollars."),
    ("ePub edition ISBN 9780061754722.", "ePub edition I S B N nine seven eight zero zero six one seven five four seven two two."),
    ("Call +1 (555) 123-4567 after 9/11.", "Call plus one, five five five, one two three, four five six seven after nine eleven."),
    ("We need 1,000 bowls.", "We need one thousand bowls."),
    ("The value is 3.5.", "The value is three point five."),
    ("Note that 7 - 3 = 4.", "Note that seven minus three equals four."),
    ("He lived 1708–1757.", "He lived seventeen oh eight to seventeen fifty-seven."),
    ("At 8:02AM, 7:15 PM and 2AM sharp.", "At eight oh two A M, seven fifteen P M and two A M sharp."),
    ("We left at 8:02 a.m.", "We left at eight oh two a m."),
    ("We met at 8:30 and at 9:00, as John 3:16 says.", "We met at eight thirty and at nine o'clock, as John three sixteen says."),
    ("In the 2500s, the 1700s, the 2000s and the 90s.",
     "In the twenty-five hundreds, the seventeen hundreds, the two thousands and the nineties."),
    ("Set it to speed x2, use b2 and MP3, it is 3I.", "Set it to speed X two, use B two and M P three, it is three I."),
    ("Mail exurb1achannel@gmail.com now.", "Mail exurb1achannel at gmail dot com now."),
    ("It is in Genesis 3:16-17 and Ephesians 5:25–28.", "It is in Genesis three sixteen to seventeen and Ephesians five twenty-five to twenty-eight."),
    ("See e.g. page 2.", "See for example page two."),
    ("Ask Mr. Smith.", "Ask Mister Smith."),
    ("Read p. 23.", "Read page twenty-three."),
    ("Walk 5 mi.", "Walk five miles."),
    ("The FBI called.", "The F B I called."),
    ("Henry VIII was king.", "Henry V I I I was king."),                      # Roman numerals are spelled
    ("Write to info@orf.at.", "Write to info at orf dot A T."),
    ("The mantra ཨོཾ་མ་ཎི་པདྨེ་ཧཱུྃ is recited.", "The mantra ⟨de: om mani peme hung⟩ is recited."),
    ("The Greek word λόγος means word.", "The Greek word ⟨de: logos⟩ means word."),
    ("The Chinese name is 觀音.", "The Chinese name is ⟨de: guanjin⟩."),
]


OFF_TESTS = [
    ("Sie blieb throughout ruhig.", "Sie blieb throughout ruhig."),
    ("Er nannte es the way of the bodhisattva.", "Er nannte es the way of the Bodhisattwa."),
    ("Wir üben mindfulness.", "Wir üben Meindfullness."),       # the English list still applies
]
OTHER_TESTS = [("fr", "Il a 3 chats.", "Il a trois chats."), ("es", "Tengo 21 años.", "Tengo veintiuno años."),
               ("it", "Ho 2 gatti.", "Ho due gatti."), ("nl", "Ik heb 4 katten.", "Ik heb vier katten.")]


def selftest():
    global DETECT_ENGLISH
    failed = 0
    switched = DETECT_ENGLISH
    for text, expected in OFF_TESTS:              # detection off: English words stay as written
        DETECT_ENGLISH = False
        got = show(prepare(text, "de"), "de")
        if got != expected:
            failed += 1
            print(f"FAIL [de, no detection] {text}\n     expected: {expected}\n     got:      {got}")
    DETECT_ENGLISH = True
    for lang, tests in (("de", TESTS_DE), ("en", TESTS_EN)):
        for case in tests:
            text, expected = case[0], case[1]
            got = show(prepare(text, lang, para_start=len(case) > 2), lang)
            if got != expected:
                failed += 1
                print(f"FAIL [{lang}] {text}\n     expected: {expected}\n     got:      {got}")
    for lang, text, expected in OTHER_TESTS:
        got = " ".join(t for _, t in prepare(text, lang))
        if got != expected:
            failed += 1
            print(f"FAIL [{lang}] {text}\n     expected: {expected}\n     got:      {got}")
    DETECT_ENGLISH = switched
    total = len(TESTS_DE) + len(TESTS_EN) + len(OFF_TESTS) + len(OTHER_TESTS)
    print(f"{total - failed} of {total} tests passed")
    return failed == 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Show what the TTS will say")
    ap.add_argument("text", nargs="*")
    ap.add_argument("-l", "--lang", default="de")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--detect-english", action="store_true", help="automatic English detection in German text")
    a = ap.parse_args()
    DETECT_ENGLISH = a.detect_english
    if a.selftest:
        sys.exit(0 if selftest() else 1)
    print(show(prepare(" ".join(a.text), a.lang, para_start=True), a.lang))
