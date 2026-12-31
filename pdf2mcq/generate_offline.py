"""Rule-based MCQ generator. Works offline, needs no API key, English text only.

Two question styles:
  * definition: "X is/are/means ..." sentences become "What is X?" with other definitions as distractors
  * fill-in-the-blank: a number or key term is blanked out of a sentence
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter

from .models import MCQ
from .text import STOPWORDS, split_sentences

WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]{3,}")
NUM_RE = re.compile(r"(?<![\w.])\d{1,4}(?:[.,]\d+)?%?(?![\w])")
DEF_RE = re.compile(
    r"^(?P<term>[A-Z][A-Za-z0-9\- ]{2,40}?)\s+(?P<verb>is|are|means|refers to)\s+(?P<defn>.{15,140}?)\.$"
)
_ARTICLE_START = re.compile(r"^(a|an|the|any|one|each|every)\b", re.I)
_BAD_TERM_STARTS = {"it", "this", "that", "these", "those", "there", "he", "she", "they", "we", "which", "what"}


_NOT_A_FACT = re.compile(
    r"https?://|www\.|\S+@\S+\.\w+|\b\d+\.\d+\.\d+\b|\bpip install\b|[{}<>=_\\]|\u00a9"
    r"|^(?:please|see|note|refer|click|visit|install|download|contact|run|use)\b|\bplease\b|\bclick\b",
    re.I,
)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_MONTH_BEFORE = re.compile(rf"\b{_MONTH}\s*\d{{0,2}},?\s*$", re.I)
_MONTH_AFTER = re.compile(rf"^\s*(?:st|nd|rd|th)?,?\s*(?:of\s+)?{_MONTH}\b", re.I)


def _is_date_part(s: str, start: int, end: int) -> bool:
    return bool(_MONTH_BEFORE.search(s[max(0, start - 16) : start]) or _MONTH_AFTER.match(s[end : end + 16]))


def _good_sentence(s: str) -> bool:
    if _NOT_A_FACT.search(s):
        return False
    words = len(s.split())
    if not 7 <= words <= 35 or len(s) > 230 or not s.endswith((".", "!")):
        return False
    letters = sum(c.isascii() and c.isalpha() for c in s)
    return letters / max(len(s), 1) >= 0.6


def _match_case(word: str, like: str) -> str:
    if len(like) > 1 and like.isupper():
        return word.upper()
    if like[:1].isupper():
        return word.capitalize()
    return word.lower()


def _same_stem(a: str, b: str) -> bool:
    """file/files, create/created: options that differ only by an ending would make the answer ambiguous."""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n >= max(4, min(len(a), len(b)) - 2)


def _suffix_class(word: str) -> str:
    low = word.lower()
    return next((suf for suf in ("ing", "ed", "ly") if low.endswith(suf)), "")


def _term_text(term: str, proper: set[str]) -> str:
    """Undo sentence-initial capitalisation: 'A function' -> 'a function', 'Python' stays."""
    words = term.split()
    first = words[0]
    if first.lower() in {"a", "an", "the"}:
        words[0] = first.lower()
    elif not (first.isupper() and len(first) > 1) and first not in proper:
        words[0] = first[0].lower() + first[1:]
    return " ".join(words)


def _number_distractors(ans: str, doc_numbers: Counter, rng: random.Random) -> list[str] | None:
    pct = ans.endswith("%")
    core = ans.rstrip("%")
    comma = "," in core and re.fullmatch(r"\d{1,3}(,\d{3})+", core) is not None
    decimals = len(core.split(".")[1]) if "." in core else 0
    try:
        value = float(core.replace(",", ""))
    except ValueError:
        return None

    def fmt(x: float) -> str:
        if decimals:
            out = f"{x:.{decimals}f}"
        elif comma:
            out = f"{int(round(x)):,}"
        else:
            out = str(int(round(x)))
        return out + ("%" if pct else "")

    is_year = not decimals and core.isdigit() and len(core) == 4 and 1800 <= value <= 2100
    if is_year:
        pool = [value + d for d in (-10, -5, -3, -2, -1, 1, 2, 3, 5, 10)]
    elif decimals:
        pool = [value * f for f in (0.5, 0.8, 0.9, 1.1, 1.2, 1.5, 2.0)]
    elif value < 20:
        pool = [value + d for d in (-5, -3, -2, -1, 1, 2, 3, 5)]
    elif value < 100:
        pool = [value + d for d in (-10, -5, -2, -1, 1, 2, 5, 10)]
    else:
        pool = [value * f for f in (0.5, 0.75, 0.9, 1.1, 1.25, 1.5, 2.0)]
    candidates = []
    for x in pool:
        if x < 0 or (pct and x > 100):
            continue
        text = fmt(x)
        if text != ans and text not in candidates:
            candidates.append(text)
    same_size = [n for n in doc_numbers if n != ans and len(n) == len(ans) and n.endswith("%") == pct]
    preferred = rng.sample(same_size, min(1, len(same_size)))
    rest = [c for c in candidates if c not in preferred]
    rng.shuffle(rest)
    picked = (preferred + rest)[:3]
    return picked if len(picked) == 3 else None


def _word_distractors(
    ans: str, sentence: str, before: str, tf: Counter, rng: random.Random, proper: set[str]
) -> list[str] | None:
    in_sentence = {w.lower() for w in WORD_RE.findall(sentence)}
    a = ans.lower()
    article = re.findall(r"[A-Za-z]+$", before.rstrip())
    article = article[0].lower() if article and article[0].lower() in {"a", "an"} else ""
    proper_lower = {p.lower() for p in proper}

    def fits_article(w: str) -> bool:
        if not article:
            return True
        return (w[0] in "aeiou") == (article == "an")

    pool = [
        w
        for w in tf
        if w not in in_sentence
        and fits_article(w)
        and (ans[:1].isupper() or w not in proper_lower)
        and not _same_stem(w, a)
        and abs(len(w) - len(a)) <= 3
        and _suffix_class(w) == _suffix_class(a)
    ]
    pool.sort(key=lambda w: (-tf[w], abs(len(w) - len(a)), w))
    top = pool[:10]
    if len(top) < 3:
        return None
    return [_match_case(w, ans) for w in rng.sample(top, 3)]


def _make_cloze(
    page: int, s: str, tf: Counter, nums: Counter, rng: random.Random, proper: set[str]
) -> MCQ | None:
    choices: list[tuple[int, int, str, str]] = []  # start, end, text, kind
    for m in NUM_RE.finditer(s):
        if not _is_date_part(s, m.start(), m.end()):
            choices.append((m.start(), m.end(), m.group(), "num"))
    if not choices:
        scored = []
        for m in WORD_RE.finditer(s):
            w = m.group()
            low = w.lower()
            if m.start() == 0 or low in STOPWORDS:
                continue
            score = (1 + math.log(tf[low] or 1)) * min(len(w), 10)
            scored.append((-score, m.start(), m.end(), w))
        scored.sort()
        choices = [(st, en, w, "word") for _, st, en, w in scored[:5]]
    for start, end, ans, kind in choices:
        if len(re.findall(rf"(?<!\w){re.escape(ans)}(?!\w)", s, flags=re.I)) != 1:
            continue
        distractors = (
            _number_distractors(ans, nums, rng) if kind == "num" else _word_distractors(ans, s, s[:start], tf, rng, proper)
        )
        if not distractors:
            continue
        options = [ans] + distractors
        rng.shuffle(options)
        question = "Fill in the blank: " + s[:start] + "_____" + s[end:]
        return MCQ(
            question=question,
            options=options,
            answer=options.index(ans),
            explanation=f'From the text: "{s}"',
            page=page,
        )
    return None


def _make_definitions(
    defs: list[tuple[int, str, str, str, str]], rng: random.Random, proper: set[str]
) -> dict[int, MCQ]:
    """defs: (index, page, term, verb, definition). Returns {index: MCQ}."""
    out: dict[int, MCQ] = {}
    if len(defs) < 4:
        return out
    for idx, page, term, verb, defn in defs:
        shown = _term_text(term, proper)
        others = [d for d in defs if d[2].lower() != term.lower() and d[4].lower() != defn.lower()]
        same_style = bool(_ARTICLE_START.match(defn))
        others.sort(
            key=lambda d: (bool(_ARTICLE_START.match(d[4])) != same_style, abs(len(d[4]) - len(defn)), d[0])
        )
        top = others[:8]
        if len(top) < 3:
            continue
        wrong = [_cap(d[4]) for d in rng.sample(top, 3)]
        right = _cap(defn)
        options = [right] + wrong
        rng.shuffle(options)
        if verb == "means":
            q = f"What does {shown} mean?"
        elif verb == "refers to":
            q = f"What does {shown} refer to?"
        else:
            q = f"According to the text, what {verb} {shown}?"
        out[idx] = MCQ(
            question=q,
            options=options,
            answer=options.index(right),
            explanation=f'From the text: "{term} {verb} {defn}."',
            page=page,
        )
    return out


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def generate_offline(pages: list[tuple[int, str]], n: int = 10, seed: int = 0) -> list[MCQ]:
    """Build up to n questions. Same input and seed always give the same output."""
    rng = random.Random(seed)
    sentences = [(p, s) for p, text in pages for s in split_sentences(text) if _good_sentence(s)]
    tf = Counter(
        w.lower() for _, s in sentences for w in WORD_RE.findall(s) if w.lower() not in STOPWORDS
    )
    nums = Counter(m for _, s in sentences for m in NUM_RE.findall(s))

    defs = []
    for i, (page, s) in enumerate(sentences):
        m = DEF_RE.match(s)
        if not m or m["term"].split()[0].lower() in _BAD_TERM_STARTS or len(m["term"].split()) > 4:
            continue
        if m["verb"] in ("is", "are") and not _ARTICLE_START.match(m["defn"]):
            continue  # "X are indexed from 0..." is a statement, not a definition
        defs.append((i, page, m["term"].strip(), m["verb"], m["defn"].strip()))
    proper = {
        m.group()
        for _, s in sentences
        for m in WORD_RE.finditer(s)
        if m.start() > 0 and m.group()[0].isupper()
    }
    definition_mcqs = _make_definitions(defs, rng, proper)

    candidates: list[MCQ] = []
    for i, (page, s) in enumerate(sentences):
        mcq = definition_mcqs.get(i) or _make_cloze(page, s, tf, nums, rng, proper)
        if mcq is not None and mcq.is_valid():
            candidates.append(mcq)

    seen: set[str] = set()
    unique = []
    for mcq in candidates:
        key = mcq.question.lower()
        if key not in seen:
            seen.add(key)
            unique.append(mcq)

    if len(unique) <= n:
        return unique
    picks = sorted({int(i * len(unique) / n) for i in range(n)})
    return [unique[i] for i in picks]
