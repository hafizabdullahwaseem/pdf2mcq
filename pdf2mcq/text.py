"""Text cleaning and sentence splitting."""

from __future__ import annotations

import re

STOPWORDS = frozenset(
    """
    about above after again against also although always among another because been before being below
    between both cannot could does doing down during each either else every from further have having
    here hers herself himself into itself just like many might more most much must myself never next only
    other ought over same shall should since some such than that their theirs them themselves then there
    these they this those though through under until upon very want were what when where whether which
    while whom whose will with within without would your yours yourself yourselves
    means refers called known using used uses instead first second third often usually typically
    normally actually later earlier already still
    """.split()
)

_ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "prof", "vs", "etc", "fig", "no", "eg", "ie", "st", "sr", "jr"}
_BULLETS = "\u2022\u25aa\u25cf\u25e6\u2023\u25a0"


_END_PUNCT = re.compile(r"[.!?:;,\u06d4\u061f]$")


def _isolate_headings(lines: list[str]) -> list[str]:
    """Put heading-like lines in their own paragraph so they do not glue onto the next sentence.

    A heading is a short line (well under the page's typical line width) with no closing
    punctuation that starts a block (first line, or after a line that ended a sentence) and is
    followed by a line starting with a capital letter.
    """
    lengths = sorted(len(l) for l in lines if l)
    if not lengths:
        return lines
    typical = lengths[int(0.8 * (len(lengths) - 1))]
    out: list[str] = []
    prev = ""
    for i, line in enumerate(lines):
        if not line:
            out.append(line)
            continue
        nxt = next((l for l in lines[i + 1 :] if l), "")
        is_heading = (
            len(line) < 0.6 * typical
            and not _END_PUNCT.search(line)
            and line[0].isupper()
            and (not prev or bool(_END_PUNCT.search(prev)))
            and bool(nxt)
            and nxt[0].isupper()
        )
        out.extend(["", line, ""] if is_heading else [line])
        prev = line
    return out


def clean_text(raw: str) -> str:
    """Repair line breaks and noise that PDF extraction leaves behind."""
    text = raw.replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # re-join hyphenated words
    for b in _BULLETS:
        text = text.replace(b, "\n")
    lines = []
    for line in text.split("\n"):
        line = line.strip()
        if re.fullmatch(r"(page\s*)?\d{1,4}(\s*(of|/)\s*\d{1,4})?", line, flags=re.I):
            continue  # bare page numbers
        lines.append(line)
    text = "\n".join(_isolate_headings(lines))
    text = re.sub(r"\n{2,}", "\u2029", text)  # paragraph break marker
    text = text.replace("\n", " ")
    text = text.replace("\u2029", "\n\n")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    return text.strip()


def split_sentences(text: str) -> list[str]:
    """Split on . ! ? and the Urdu full stop / question mark, skipping common abbreviations."""
    sentences: list[str] = []
    for para in re.split(r"\n{2,}", text):
        para = para.strip()
        if not para:
            continue
        start = 0
        for m in re.finditer(r"[.!?\u06d4\u061f]+[\"'\u201d)]*\s+", para):
            before = para[start : m.start()]
            last_word = re.findall(r"[A-Za-z]+$", before)
            if last_word and last_word[0].lower() in _ABBREVIATIONS and para[m.start()] == ".":
                continue
            nxt = para[m.end() : m.end() + 1]
            if nxt and nxt.islower():
                continue  # "e.g. something" is not a boundary
            sentence = para[start : m.end()].strip()
            if sentence:
                sentences.append(sentence)
            start = m.end()
        tail = para[start:].strip()
        if tail:
            sentences.append(tail)
    return sentences
