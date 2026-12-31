"""The MCQ data model shared by every generator and exporter."""

from __future__ import annotations

from dataclasses import dataclass, field

LETTERS = "ABCD"


@dataclass
class MCQ:
    question: str
    options: list[str]
    answer: int  # index into options (0-3)
    explanation: str = ""
    page: int | None = None
    source: str = "offline"  # which generator made it: "offline" or "ai"
    origin: str | None = None  # which input it came from (file name or web page title)
    evidence: str = ""  # exact quote from the source that supports the answer (AI mode)
    flags: list[str] = field(default_factory=list)  # quality warnings from pdf2mcq.lint

    @property
    def answer_letter(self) -> str:
        return LETTERS[self.answer]

    @property
    def answer_text(self) -> str:
        return self.options[self.answer]

    def is_valid(self) -> bool:
        if not isinstance(self.question, str) or not self.question.strip():
            return False
        if not isinstance(self.options, list) or len(self.options) != 4:
            return False
        if not all(isinstance(o, str) and o.strip() for o in self.options):
            return False
        if len({o.strip().lower() for o in self.options}) != 4:
            return False
        return isinstance(self.answer, int) and 0 <= self.answer < 4

    def to_dict(self) -> dict:
        return {
            "question": self.question,
            "options": list(self.options),
            "answer": self.answer_letter,
            "answer_text": self.answer_text,
            "explanation": self.explanation,
            "page": self.page,
            "source": self.source,
            "origin": self.origin,
            "evidence": self.evidence,
            "flags": list(self.flags),
        }
