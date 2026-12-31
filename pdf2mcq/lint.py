"""Rule-based quality checks for multiple-choice questions (no AI, works offline).

Each check returns a short flag code. The rules come from well-known item-writing
guidelines (Haladyna & Downing): avoid "all of the above", avoid a correct answer
that is much longer than the others, avoid absolute words in wrong options,
avoid negative stems, and keep options clearly different from each other.
Flags are advice for a human reviewer, not proof that a question is wrong.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .models import MCQ

FLAG_HELP = {
    "all_none_above": "uses 'all of the above' / 'none of the above' style options",
    "answer_longest": "the correct answer is much longer than the other options (a giveaway)",
    "absolute_word": "a wrong option uses an absolute word (always, never, only...) that hints it is wrong",
    "similar_options": "two options are almost identical",
    "negative_stem": "the question is negative (NOT / EXCEPT), which often confuses students",
    "answer_in_question": "the correct answer already appears inside the question text",
    "short_question": "the question is extremely short and may lack context",
    "length_imbalance": "one option is far shorter or longer than the rest",
}

_ALL_NONE = re.compile(r"\b(all|none|both|neither)\s+of\s+(the\s+)?(above|these|them)\b|\bboth\s+[a-d]\s+and\s+[a-d]\b",
                       re.I)
_ABSOLUTE = re.compile(r"\b(always|never|only|all|none|every|completely|entirely|impossible|must)\b", re.I)
_NEGATIVE = re.compile(r"\b(not|except|least|incorrect)\b", re.I)


def _words(text: str) -> int:
    return len(text.split())


def _is_number(text: str) -> bool:
    return bool(re.fullmatch(r"[\d\s.,%$\-–+/]+", text.strip()))


def lint(mcq: MCQ) -> list[str]:
    """Return the list of flag codes for one question (empty list = looks fine)."""
    flags: list[str] = []
    options = [o.strip() for o in mcq.options]
    question = mcq.question.strip()
    answer = options[mcq.answer]
    others = [o for i, o in enumerate(options) if i != mcq.answer]

    if any(_ALL_NONE.search(o) for o in options):
        flags.append("all_none_above")

    numeric = all(_is_number(o) for o in options)
    if not numeric:
        longest_other = max(len(o) for o in others)
        if len(answer) >= 20 and len(answer) > 1.4 * longest_other:
            flags.append("answer_longest")
        lengths = [len(o) for o in options]
        if min(lengths) * 4 < max(lengths) and max(lengths) >= 24 and "answer_longest" not in flags:
            flags.append("length_imbalance")

    if _ABSOLUTE.search(" ".join(others)) and not _ABSOLUTE.search(answer):
        flags.append("absolute_word")

    for i in range(4):
        for j in range(i + 1, 4):
            a, b = options[i].lower(), options[j].lower()
            if len(a) > 8 and len(b) > 8 and SequenceMatcher(None, a, b).ratio() >= 0.9:
                if "similar_options" not in flags:
                    flags.append("similar_options")

    if _NEGATIVE.search(question):
        flags.append("negative_stem")

    plain_q = question.replace("_____", " ").lower()
    if len(answer) >= 5 and not numeric and re.search(r"\b" + re.escape(answer.lower()) + r"\b", plain_q):
        flags.append("answer_in_question")

    if _words(question.replace("_____", "")) < 3:
        flags.append("short_question")

    return flags


def lint_all(mcqs: list[MCQ]) -> dict[int, list[str]]:
    """Set `mcq.flags` on every question. Returns {index: flags} for the flagged ones only."""
    report: dict[int, list[str]] = {}
    for i, m in enumerate(mcqs):
        m.flags = lint(m)
        if m.flags:
            report[i] = m.flags
    return report


def summary(mcqs: list[MCQ]) -> str:
    """Human-readable lint report, one line per flagged question."""
    report = lint_all(mcqs)
    if not report:
        return f"Lint: all {len(mcqs)} question(s) look fine."
    lines = [f"Lint: {len(report)} of {len(mcqs)} question(s) need a look."]
    for i, flags in report.items():
        q = mcqs[i].question
        short = q if len(q) <= 60 else q[:57] + "..."
        lines.append(f"  Q{i + 1} ({short}): " + "; ".join(FLAG_HELP[f] for f in flags))
    return "\n".join(lines)
