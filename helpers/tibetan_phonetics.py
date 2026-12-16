"""Tibetan script (Unicode) -> German-style pronunciation (Lhasa), for ebook2audio's text preparation.

Unicode syllables are analysed into prefix / superscript / root / subscripts / vowel / suffixes,
written in the dotted Wylie form of the course tools ("b.dag"), then turned into German spelling
(sch, tsch, dsch, j, ä/ö/ü). Syllables are joined into words; tibetan.tsv overrides the rules.
"""
import os
import re

ROOTS = ["tsh", "ts", "dz", "kh", "ch", "th", "ph", "zh", "sh", "ng", "ny",
         "k", "g", "c", "j", "t", "d", "n", "p", "b", "m", "w", "z", "'", "y", "r", "l", "s", "h", "a"]
BASE = {"k": "k", "kh": "k", "g": "g", "ng": "ng", "c": "tsch", "ch": "tsch", "j": "dsch", "ny": "nj",
        "t": "t", "th": "t", "d": "d", "n": "n", "p": "p", "ph": "p", "b": "b", "m": "m",
        "ts": "ts", "tsh": "ts", "dz": "dz", "w": "w", "zh": "sch", "z": "s", "'": "", "y": "j",
        "r": "r", "l": "l", "sh": "sch", "s": "s", "h": "h", "a": ""}
SUB_Y = {"k": "kj", "kh": "kj", "g": "gj", "p": "tsch", "ph": "tsch", "b": "dsch", "m": "nj"}
SUB_R = {"k": "tr", "kh": "tr", "t": "tr", "th": "tr", "p": "tr", "ph": "tr",
         "g": "dr", "d": "dr", "b": "dr", "s": "s", "h": "hr", "m": "m", "n": "n", "sh": "sch"}
SUB_L = {"z": "d"}
VOWELS = "aeiou"
UMLAUT = {"a": "ä", "o": "ö", "u": "ü"}


def parse(syl):
    """EWTS syllable as written by tibetan_font ('b.sgrubs', "pa'i") -> parts."""
    s = syl.replace("+", "")
    prefix = ""
    if "." in s:
        prefix, s = s.split(".", 1)
        s = s.replace(".", "")
    particle = ""
    m = re.match(r"^(.*?[aeiou][^aeiou']*)'(i|o|u|ang|am)$", s)
    if m and m.group(1):
        s, particle = m.group(1), m.group(2)
    m = re.match(r"^([^aeiouAIU]*)([aeiouAIU]+)([^aeiou]*)$", s)
    if not m:
        return None
    onset, vowel, coda = m.groups()
    vowel = vowel.lower()[0]
    superscript = ""
    for sup in ("r", "l", "s"):
        rest = onset[1:]
        if any(onset.startswith(r) for r in ROOTS if len(r) > 1):
            break
        if onset.startswith(sup) and rest and any(rest.startswith(r) for r in ROOTS if r != "'"):
            superscript, onset = sup, rest
            break
    root = next((r for r in ROOTS if onset.startswith(r)), onset[:1])
    sub = onset[len(root):]
    return {"prefix": prefix, "super": superscript, "root": root, "sub": sub,
            "vowel": vowel, "coda": coda, "particle": particle}


def syllable(syl, inside_word=False):
    if "+" in syl:   # Sanskrit stack: read the letters as written
        pre, _, rest = syl.rpartition(".")
        flat = (pre + "a" if pre else "") + rest.replace("+", "").replace(".", "")
        return flat.replace("M", "m").replace("H", "h").lower()
    m = re.match(r"^(\w+)\.'(ang|am)$", syl)
    if m:
        return syllable(m.group(1) + "a", inside_word) + "-" + m.group(2)
    p = parse(syl)
    if p is None:
        return syl
    root, sub, v, coda = p["root"], p["sub"], p["vowel"], p["coda"]
    if sub == "y" and root in SUB_Y:
        onset = SUB_Y[root]
    elif sub == "r" and root in SUB_R:
        onset = SUB_R[root]
    elif sub == "l":
        onset = SUB_L.get(root, "l")
    elif sub == "w":
        onset = BASE[root]
    else:
        onset = BASE.get(root, root) + {"y": "j", "r": "r"}.get(sub, "")
    if root == "l" and p["super"] == "" and p["prefix"] == "" and syl.startswith("lh"):
        onset = "hl"
    if root == "h" and syl.startswith("lh"):
        onset = "hl"
    # d.b / '.b: w (silent before u/o)
    if root == "b" and not sub and p["prefix"] in ("d",):
        onset = "" if v in "uo" else "w"
    elif root == "b" and not sub and not p["prefix"] and not p["super"] and inside_word:
        onset = "w"
    c1 = coda[:1] if coda else ""
    if coda[:2] == "ng":
        c1 = "ng"
    if p["particle"] == "i":
        vowel = UMLAUT.get(v, v)
        tail = ""
    elif c1 in ("d", "s"):
        vowel = UMLAUT.get(v, v)
        tail = ""
    elif c1 == "n" and v == "a":
        vowel, tail = "e", "n"
    else:
        vowel = v
        tail = {"g": "g", "ng": "ng", "n": "n", "b": "b", "m": "m", "r": "r", "l": "l", "'": ""}.get(c1, "")
    if p["particle"] in ("o", "u"):
        tail += p["particle"]
    elif p["particle"] in ("ang", "am"):
        tail += p["particle"]
    return onset + vowel + tail


def syllables(ewts_line):
    """Syllables of a line, without punctuation."""
    text = ewts_line.replace("@#", " ").replace("/", " ").replace("_", " ")
    return [s for s in text.split() if re.search(r"[aeiouAIU]", s)]



def words(sylls):
    """Pairs of syllables, a last odd syllable alone."""
    return [sylls[i:i + 2] for i in range(0, len(sylls), 2)]


def norm(syl):
    return re.sub(r"\s+", " ", syl.replace(".", "").replace("+", "").replace("~M", "M")).strip()


LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "text_prep_lists", "tibetan.tsv")


def load_list(path=LIST):
    table = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if line.strip() and not line.startswith("#") and "\t" in line:
                key, value = line.rstrip("\n").split("\t", 1)
                table[norm(key.strip())] = value.strip()
    return table


MANUAL = {}


class Lexicon:
    def __init__(self):
        self.pairs = load_list()      # "sangs rgyas" -> "sangje" (1-3 syllables, or a whole phrase)
        self.single = {}   # "chos" -> "tschö"

    def learn(self, ewts_line, printed):
        """Align printed course phonetics with the syllables of one Tibetan line."""
        sylls = [norm(s) for s in syllables(ewts_line)]
        pwords = [w for w in re.split(r"[\s,.;:]+", printed.lower()) if w and not w.startswith("(")]
        pwords = [w.strip("()") for w in pwords]
        rule = [syllable(s) for s in syllables(ewts_line)]
        n, m = len(sylls), len(pwords)
        INF = 10 ** 9
        best = [[INF] * (m + 1) for _ in range(n + 1)]
        back = [[None] * (m + 1) for _ in range(n + 1)]
        best[0][0] = 0
        for i in range(n + 1):
            for j in range(m):
                if best[i][j] == INF:
                    continue
                for k in (1, 2, 3):
                    if i + k > n:
                        break
                    guess = "".join(rule[i:i + k])
                    cost = best[i][j] + _dist(guess, pwords[j].replace("-", ""))
                    if cost < best[i + k][j + 1]:
                        best[i + k][j + 1] = cost
                        back[i + k][j + 1] = (i, j)
        if best[n][m] == INF:
            return False
        i, j = n, m
        while j:
            pi, pj = back[i][j]
            group = sylls[pi:i]
            word = pwords[pj]
            guess = "".join(rule[pi:i])
            plain = word.replace("-", "")
            cost = _dist(guess, plain)
            shorter = _dist("".join(rule[pi:i - 1]), plain) if len(group) > 1 else 99
            if any("+" in g or "M" in g for g in group) or cost > 2 or shorter < cost:
                i, j = pi, pj
                continue
            if len(group) == 1:
                self.single.setdefault(group[0], word)
            elif len(group) in (2, 3):
                self.pairs.setdefault(" ".join(group), word)
            i, j = pi, pj
        return True

    def groups(self, sylls):
        keys = [norm(x) for x in sylls]
        out, i = [], 0
        while i < len(sylls):
            hit = next((k for k in (3, 2) if i + k <= len(sylls) and " ".join(keys[i:i + k]) in self.pairs), 0)
            nxt = keys[i + 1] if i + 1 < len(keys) else None
            nxt2 = keys[i + 2] if i + 2 < len(keys) else None
            if hit:
                out.append(sylls[i:i + hit]); i += hit
            elif keys[i] in ("ma", "mi") and nxt and nxt not in PARTICLES and nxt not in FINAL:
                out.append(sylls[i:i + 2]); i += 2
            elif keys[i] in FINAL:
                out.append([sylls[i]]); i += 1
            elif keys[i] in PARTICLES and out and len(out[-1]) == 1 and norm(out[-1][0]) not in PARTICLES:
                out[-1] = out[-1] + [sylls[i]]; i += 1
            elif keys[i] in PARTICLES:
                out.append([sylls[i]]); i += 1
            elif nxt in NOMINAL:
                out.append(sylls[i:i + 2]); i += 2
            elif nxt and nxt not in PARTICLES and nxt not in FINAL and nxt not in ("ma", "mi") and nxt2 not in NOMINAL:
                out.append(sylls[i:i + 2]); i += 2
            else:
                out.append([sylls[i]]); i += 1
        return out

    def line(self, ewts_line):
        out = []
        sylls = syllables(ewts_line)
        groups = self.groups(sylls)
        prev_end = prev_word = ""
        for w in groups:
            key = " ".join(norm(s) for s in w)
            if key in self.pairs:
                word = self.pairs[key]
            else:
                parts = []
                for k, s in enumerate(w):
                    end = parts[-1][-1:] if parts else prev_end
                    after_vowel = end != "" and (end in "aeiouäöül" or (parts[-1] if parts else prev_word).endswith("ng"))
                    sound = self.single.get(norm(s)) or self.pairs.get(norm(s)) or syllable(s, inside_word=after_vowel)
                    # superscript r of a word-internal syllable sounds after an open syllable: rdo rje -> dordsche
                    pr = parse(s) if "+" not in s else None
                    before = parse(w[k - 1]) if k and "+" not in w[k - 1] else None
                    if parts and pr and pr["super"] == "r" and before and not before["coda"] and not before["particle"]:
                        parts[-1] += "r"
                    parts.append(sound)
                word = "".join(parts)
            out.append(word)
            prev_end, prev_word = word[-1:], word
        return " ".join(out)


FINAL = {"shog", "so", "go", "ngo", "do", "no", "to"}
NOMINAL = {"pa", "ba", "po", "bo", "pa'i", "ba'i", "po'i", "bo'i",
           "par", "bar", "por", "bor", "mar", "pas", "bas", "pos", "bos", "mas", "pa'o", "ba'o"}
PARTICLES = {"la", "du", "tu", "su", "ru", "na", "ni", "kyi", "gyi", "gi", "yi", "kyis", "gyis", "gis", "yis",
             "dang", "las", "nas", "te", "de", "ste", "zhing", "cing", "shing", "kyang", "yang", "'ang",
             "nyid", "dag", "rnams", "cig", "zhig", "shig", "lta", "bzhin"}


def _dist(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# ---------------------------------------------------------------- Unicode -> dotted Wylie

U_BASE = dict(zip(
    "ཀཁགངཅཆཇཉཏཐདནཔཕབམཙཚཛཝཞཟའཡརལཤསཧཨཊཋཌཎཥ",
    ["k", "kh", "g", "ng", "c", "ch", "j", "ny", "t", "th", "d", "n", "p", "ph", "b", "m", "ts", "tsh", "dz",
     "w", "zh", "z", "'", "y", "r", "l", "sh", "s", "h", "a", "T", "Th", "D", "N", "Sh"]))
U_SUBJ = {chr(ord(k) + 0x50): v for k, v in U_BASE.items()}
U_SUBJ.update({"ྺ": "w", "ྻ": "y", "ྼ": "r", "ྭ": "w", "ྱ": "y", "ྲ": "r"})
U_VOWELS = {"ི": "i", "ུ": "u", "ེ": "e", "ོ": "o", "ཱ": "A", "ཱི": "I",
               "ཱུ": "U", "ཻ": "ai", "ཽ": "au", "ྀ": "-i", "ཱྀ": "-I"}
U_MARKS = {"ཾ": "M", "ྃ": "M", "ྂ": "M", "ཿ": "H"}
PREFIX_LETTERS = {"g", "d", "b", "m", "'"}
SUFFIX_LETTERS = {"g", "ng", "d", "n", "b", "m", "'", "r", "l", "s"}
SUBSCRIPTS = {"y", "r", "l", "w"}


def clusters_of(syl):
    """[{'letters': [...], 'vowel': str, 'mark': str}] for one Unicode syllable."""
    out = []
    for ch in syl:
        if ch in U_BASE:
            out.append({"letters": [U_BASE[ch]], "vowel": "", "mark": ""})
        elif ch in U_SUBJ and out:
            out[-1]["letters"].append(U_SUBJ[ch])
        elif ch in U_VOWELS and out:
            v = U_VOWELS[ch]
            out[-1]["vowel"] = ("A" + out[-1]["vowel"][1:] if v == "A" else
                                (v.upper() if out[-1]["vowel"] == "A" and v in "iu" else v))
        elif ch in U_MARKS and out:
            out[-1]["mark"] += U_MARKS[ch]
    return out


def dotted(syl):
    """One Unicode syllable -> dotted Wylie ('b.dag', "pa'i", 'p.d+me'); None if it is not Tibetan."""
    cl = clusters_of(syl)
    if not cl:
        return None
    particle = ""
    # pa'i, ba'o, na'ang: a-chung with vowel or with ng/m after a syllable
    if len(cl) >= 2 and cl[-1]["letters"] == ["'"] and cl[-1]["vowel"] in ("i", "o", "u"):
        particle, cl = "'" + cl[-1]["vowel"], cl[:-1]
    elif len(cl) >= 3 and cl[-2]["letters"] == ["'"] and cl[-1]["letters"] in (["ng"], ["m"]) and not cl[-2]["vowel"]:
        particle, cl = "'a" + cl[-1]["letters"][0], cl[:-2]
    stacked = [i for i, c in enumerate(cl) if len(c["letters"]) > 1 or c["vowel"] or c["mark"]]
    if stacked:
        root = stacked[0]
    elif len(cl) == 1 or len(cl) == 2:
        root = 0
    elif len(cl) == 3:
        last, mid = cl[2]["letters"][0], cl[1]["letters"][0]
        second = (last == "s" and mid in {"g", "ng", "b", "m"}) or (last == "d" and mid in {"n", "r", "l"})
        root = 0 if second else 1
    else:
        root = 1
    if root > 1:                        # Sanskrit or unusual: read letter by letter
        root = 0
    prefix = cl[0]["letters"][0] if root == 1 else ""
    rc = cl[root]
    letters = rc["letters"]
    sanskrit = len(letters) > 1 and not (
        (letters[0] in ("r", "l", "s") and len(letters) >= 2 and letters[1] not in ("y", "r", "w"))
        or all(x in SUBSCRIPTS for x in letters[1:])
        or (letters[0] in ("r", "l", "s") and all(x in SUBSCRIPTS for x in letters[2:])))
    if letters[0] == "l" and len(letters) == 2 and letters[1] == "h":
        sanskrit = False
    stack = "+".join(letters) if sanskrit else "".join(letters)
    vowel = rc["vowel"] or "a"
    if vowel.startswith("-"):
        vowel = "i"
    suffix = "".join(c["letters"][0] for c in cl[root + 1:]) if all(
        len(c["letters"]) == 1 and not c["vowel"] for c in cl[root + 1:]) else None
    if suffix is None or sanskrit:      # Sanskrit: letters of all clusters with their vowels
        parts = []
        for c in cl:
            parts.append("+".join(c["letters"]) + (c["vowel"] or "a").replace("-", "") + c["mark"])
        return ".".join(parts[:1]) + ("." + "+".join(parts[1:]) if len(parts) > 1 else "")
    if stack == "a":
        stack = ""                      # a-chen carries only the vowel
    word = stack + vowel + rc["mark"] + suffix
    if particle:
        word += particle if particle.startswith("'a") is False else particle
    return (prefix + "." if prefix else "") + word


TSHEG = re.compile(r"[་༌\s]+")
PUNCT = re.compile(r"[ༀ-༊།-༿]+")
_lexicon = None


def to_wylie_line(text):
    """Tibetan text -> dotted Wylie syllables separated by spaces (punctuation dropped)."""
    text = PUNCT.sub(" ", text)
    sylls = [dotted(s) for s in TSHEG.split(text) if s]
    return " ".join(s for s in sylls if s)


def pronounce(text):
    """Tibetan Unicode text -> German-style pronunciation."""
    global _lexicon
    if _lexicon is None:
        _lexicon = Lexicon()
    line = to_wylie_line(text)
    whole = norm(line)
    if whole in _lexicon.pairs:
        return _lexicon.pairs[whole]
    return _lexicon.line(line)
