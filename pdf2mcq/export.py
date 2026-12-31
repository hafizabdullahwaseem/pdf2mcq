"""Write questions to JSON, Markdown, plain text or a boxed PDF."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from .models import LETTERS, MCQ

FORMATS = ("json", "md", "txt", "pdf", "gift", "csv", "pakmatric")


def to_json(mcqs: list[MCQ], title: str) -> str:
    payload = {
        "title": title,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(mcqs),
        "questions": [m.to_dict() for m in mcqs],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def to_markdown(mcqs: list[MCQ], title: str) -> str:
    lines = [f"# {title}", ""]
    for i, m in enumerate(mcqs, 1):
        lines.append(f"**Q{i}. {m.question}**")
        lines.append("")
        lines.extend(f"- {LETTERS[j]}) {opt}" for j, opt in enumerate(m.options))
        lines.append("")
    lines += ["---", "", "## Answer key", ""]
    for i, m in enumerate(mcqs, 1):
        where = ", ".join(x for x in (m.origin, f"page {m.page}" if m.page else "") if x)
        page = f" ({where})" if where else ""
        note = f" {m.explanation}" if m.explanation else ""
        warn = f" ⚠ check: {', '.join(m.flags)}" if m.flags else ""
        lines.append(f"{i}. **{m.answer_letter}**{page}.{note}{warn}")
    return "\n".join(lines) + "\n"


def to_text(mcqs: list[MCQ], title: str) -> str:
    lines = [title, "=" * len(title), ""]
    for i, m in enumerate(mcqs, 1):
        lines.append(f"Q{i}. {m.question}")
        lines.extend(f"   {LETTERS[j]}) {opt}" for j, opt in enumerate(m.options))
        lines.append("")
    lines += ["ANSWER KEY", "----------"]
    lines += [f"{i}. {m.answer_letter}" for i, m in enumerate(mcqs, 1)]
    return "\n".join(lines) + "\n"


def _gift_escape(text: str) -> str:
    """Escape the characters that have a meaning in Moodle GIFT: ~ = # { } : and backslash."""
    return re.sub(r"([\\~=#{}:])", r"\\\1", " ".join(text.split()))


def to_gift(mcqs: list[MCQ], title: str) -> str:
    """Moodle GIFT format (import in Moodle: Question bank > Import > GIFT). Save as UTF-8."""
    lines = [f"// {title}", ""]
    for i, m in enumerate(mcqs, 1):
        lines.append(f"::Q{i}:: {_gift_escape(m.question)} {{")
        lines.extend(f"\t{'=' if j == m.answer else '~'}{_gift_escape(o)}" for j, o in enumerate(m.options))
        if m.explanation:
            lines.append(f"\t####{_gift_escape(m.explanation)}")
        lines += ["}", ""]
    return "\n".join(lines)


def to_anki_csv(mcqs: list[MCQ]) -> str:
    """Front, Back, Tags columns for Anki's File > Import (tick "Allow HTML in fields")."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for m in mcqs:
        front = escape(m.question) + "<br><br>" + "<br>".join(
            f"{LETTERS[j]}) {escape(o)}" for j, o in enumerate(m.options))
        back = f"<b>{m.answer_letter}) {escape(m.answer_text)}</b>"
        if m.explanation:
            back += "<br><br>" + escape(m.explanation)
        tags = " ".join(t for t in (f"page{m.page}" if m.page else "", "pdf2mcq") if t)
        writer.writerow([front, back, tags])
    return buf.getvalue()


def _is_urdu(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF]", text))


def to_pakmatric(mcqs: list[MCQ], title: str) -> str:
    """Draft questions in the PakMatric / QuizMaster question shape, ready to merge into a chapter topic.

    Output: {"title", "note", "questions": [...]}. Each question has id, question_en or question_ur (by script),
    options, answer (index 0-3), explanation, tags, needs_review=true and a review note, and source.
    Ids are placeholders ("draft-001"): give them real ids when merging. Not a full data file: chapters and
    topics are chosen by the person merging.
    """
    questions = []
    for i, m in enumerate(mcqs, 1):
        lang = "ur" if _is_urdu(m.question) else "en"
        where = ", ".join(x for x in (m.origin, f"page {m.page}" if m.page else "") if x)
        note = "Draft from pdf2mcq: check the answer and wording against the textbook."
        if m.flags:
            note += " Lint: " + ", ".join(m.flags) + "."
        questions.append({
            "id": f"draft-{i:03d}",
            f"question_{lang}": m.question,
            f"options_{lang}": list(m.options),
            "answer": m.answer,
            f"explanation_{lang}": m.explanation or (f"Evidence: {m.evidence}" if m.evidence else ""),
            "tags": [],
            "needs_review": True,
            f"review_note_{lang}": note,
            "source": "pdf2mcq" + (f": {where}" if where else ""),
        })
    payload = {"title": title, "note": "pdf2mcq drafts. Assign real ids, chapter and topic, then validate_data.py.",
               "questions": questions}
    return json.dumps(payload, ensure_ascii=False, indent=1) + "\n"


def to_pdf(mcqs: list[MCQ], title: str, path: Path) -> None:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError:
        raise RuntimeError("PDF output needs reportlab (pip install reportlab).") from None

    styles = getSampleStyleSheet()
    q_style = ParagraphStyle("q", parent=styles["BodyText"], fontName="Helvetica-Bold", fontSize=11, leading=15)
    o_style = ParagraphStyle("o", parent=styles["BodyText"], fontSize=10.5, leading=14, leftIndent=10)
    doc = SimpleDocTemplate(str(path), pagesize=A4, title=title, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm)
    story = [Paragraph(escape(title), styles["Title"]), Spacer(1, 6)]
    for i, m in enumerate(mcqs, 1):
        cell = [Paragraph(f"Q{i}. {escape(m.question)}", q_style), Spacer(1, 4)]
        cell += [Paragraph(f"{LETTERS[j]}) {escape(opt)}", o_style) for j, opt in enumerate(m.options)]
        box = Table([[cell]], colWidths=[doc.width])
        box.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#444444")),
            ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story += [KeepTogether(box), Spacer(1, 7)]
    story += [PageBreak(), Paragraph("Answer key", styles["Heading1"])]
    story += [Paragraph(f"{i}. <b>{m.answer_letter}</b>", styles["BodyText"]) for i, m in enumerate(mcqs, 1)]
    doc.build(story)


def write_all(mcqs: list[MCQ], title: str, out_dir: Path, stem: str, formats: list[str]) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for fmt in formats:
        path = out_dir / f"{stem}_mcqs.{fmt}"
        if fmt == "json":
            path.write_text(to_json(mcqs, title), encoding="utf-8")
        elif fmt == "md":
            path.write_text(to_markdown(mcqs, title), encoding="utf-8")
        elif fmt == "txt":
            path.write_text(to_text(mcqs, title), encoding="utf-8")
        elif fmt == "gift":
            path.write_text(to_gift(mcqs, title), encoding="utf-8")
        elif fmt == "pakmatric":
            path = out_dir / f"{stem}_pakmatric.json"
            path.write_text(to_pakmatric(mcqs, title), encoding="utf-8")
        elif fmt == "csv":
            path.write_text(to_anki_csv(mcqs), encoding="utf-8")
        elif fmt == "pdf":
            to_pdf(mcqs, title, path)
        else:
            raise ValueError(f"Unknown format: {fmt}")
        written.append(path)
    return written
