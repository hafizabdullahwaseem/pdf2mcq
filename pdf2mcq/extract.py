"""Read text from a PDF, page by page."""

from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .errors import SourceError
from .text import clean_text


class PdfError(SourceError):
    """A problem with the input PDF that the user can act on."""


def parse_page_spec(spec: str | None, total: int) -> list[int]:
    """'1-3,5' -> [1, 2, 3, 5] (1-based). None means every page."""
    if not spec:
        return list(range(1, total + 1))
    pages: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = part.split("-", 1)
                lo, hi = int(a), int(b)
            else:
                lo = hi = int(part)
        except ValueError:
            raise PdfError(f"Bad page range '{part}'. Use something like 1-5,8.") from None
        if lo < 1 or hi < lo or hi > total:
            raise PdfError(f"Page range '{part}' is outside this document (it has {total} pages or sections).")
        pages.extend(range(lo, hi + 1))
    return sorted(set(pages))


def extract_pages(path: str | Path, page_spec: str | None = None) -> list[tuple[int, str]]:
    """Return [(page_number, cleaned_text)] for pages that contain text."""
    path = Path(path)
    if not path.is_file():
        raise PdfError(f"File not found: {path}")
    return _extract(str(path), page_spec)


def extract_pdf_bytes(data: bytes, page_spec: str | None = None) -> list[tuple[int, str]]:
    """Same as extract_pages, for a PDF that is already in memory (for example downloaded)."""
    return _extract(io.BytesIO(data), page_spec)


def _extract(source, page_spec: str | None) -> list[tuple[int, str]]:
    try:
        reader = PdfReader(source)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfError("This PDF is password protected.")
        wanted = parse_page_spec(page_spec, len(reader.pages))
        pages = []
        for number in wanted:
            text = clean_text(reader.pages[number - 1].extract_text() or "")
            if text:
                pages.append((number, text))
    except PyPdfError as exc:
        raise PdfError(f"Could not read this PDF: {exc}") from exc
    if not pages:
        raise PdfError(
            "No text found. If this is a scanned PDF (photos of pages), run OCR on it first; "
            "pdf2mcq reads text only."
        )
    return pages
