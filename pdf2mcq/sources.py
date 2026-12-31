"""Load text from many kinds of sources: PDF, web pages, Word, PowerPoint, EPUB, HTML, text.

Everything returns the same shape, a Source whose pages are [(number, text)]. For a PDF the number
is the page; for a slide deck it is the slide; for other sources it is a section of about 3000
characters (a web page or Word file has no real pages).

Standard library only for everything except PDF reading.
"""

from __future__ import annotations

import html as html_lib
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

from .errors import SourceError
from .extract import extract_pages, extract_pdf_bytes, parse_page_spec
from .text import clean_text
from .web import fetch_url, robots_allows

MAX_LOCAL_BYTES = 50 * 1024 * 1024
MAX_XML_BYTES = 30 * 1024 * 1024
SECTION_CHARS = 3000
MIN_WEB_CHARS = 200

SUPPORTED = ".pdf .docx .pptx .epub .html .htm .txt .md .markdown .text"


@dataclass
class Source:
    name: str  # short label, also used for output file names
    title: str
    kind: str  # pdf, web, docx, pptx, epub, html, text
    pages: list[tuple[int, str]]


# ---------------------------------------------------------------- HTML -> text
_VOID = {"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}
_SKIP_TAGS = {
    "script", "style", "noscript", "nav", "footer", "aside", "form", "svg", "iframe",
    "button", "template", "select", "head", "header",
}
_BLOCK = {
    "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "table",
    "section", "article", "main", "blockquote", "pre", "dd", "dt", "dl", "figcaption", "hr",
}
_SKIP_CLASS = re.compile(
    r"(?:^|[\s_-])(nav|navbar|navbox|menu|footer|sidebar|cookie|banner|advert|ads|comments?|share|social|"
    r"breadcrumbs?|toc|reflist|references?|editsection|noprint|infobox|hatnote|metadata)(?:$|[\s_-])",
    re.I,
)
_CITATION = re.compile(r"\[(?:\d{1,3}|citation needed|note \d+)\]", re.I)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool, bool]] = []  # (tag, skipped, is main content)
        self.skip_depth = 0
        self.main_depth = 0
        self.all: list[str] = []
        self.main: list[str] = []

    def _emit(self, text: str) -> None:
        self.all.append(text)
        if self.main_depth:
            self.main.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in _VOID:
            if tag in _BLOCK and not self.skip_depth:
                self._emit("\n\n" if tag == "hr" else "\n")
            return
        attr = {k: (v or "") for k, v in attrs}
        ident = f"{attr.get('id', '')} {attr.get('class', '')}"
        skip = (
            tag in _SKIP_TAGS
            or bool(_SKIP_CLASS.search(ident))
            or "hidden" in attr
            or attr.get("aria-hidden") == "true"
        )
        is_main = tag in ("article", "main")
        self.stack.append((tag, skip, is_main))
        self.skip_depth += skip
        self.main_depth += is_main
        if tag in _BLOCK and not self.skip_depth:
            self._emit("\n\n")

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        for i in range(len(self.stack) - 1, -1, -1):  # tolerate badly nested HTML
            if self.stack[i][0] == tag:
                for _, skip, is_main in self.stack[i:]:
                    self.skip_depth -= skip
                    self.main_depth -= is_main
                del self.stack[i:]
                break
        if tag in _BLOCK and not self.skip_depth:
            self._emit("\n\n")

    def handle_data(self, data):
        if not self.skip_depth:
            self._emit(data)


def _normalise_blocks(parts: list[str]) -> str:
    text = _CITATION.sub("", "".join(parts))
    paragraphs = (re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text))
    return "\n\n".join(p for p in paragraphs if p)


def html_to_text(html: str) -> str:
    """Readable text from an HTML page: drops menus, scripts, footers, ads; prefers <article>/<main>."""
    extractor = _TextExtractor()
    extractor.feed(html)
    extractor.close()
    main = _normalise_blocks(extractor.main)
    return main if len(main) >= 400 else _normalise_blocks(extractor.all)


def html_title(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.I | re.S)
    if not m:
        return ""
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1)))).strip()


def decode_html(data: bytes, charset: str | None = None) -> str:
    if not charset:
        m = re.search(rb"<meta[^>]+charset=[\"']?([A-Za-z0-9_-]+)", data[:4096], flags=re.I)
        charset = m.group(1).decode("ascii") if m else "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- chunking
def chunk_text(text: str, target: int = SECTION_CHARS) -> list[tuple[int, str]]:
    """Group paragraphs into numbered sections of roughly `target` characters."""
    sections: list[str] = []
    current: list[str] = []
    size = 0
    for para in (p for p in re.split(r"\n{2,}", text) if p.strip()):
        if current and size + len(para) > target:
            sections.append("\n\n".join(current))
            current, size = [], 0
        current.append(para)
        size += len(para)
    if current:
        sections.append("\n\n".join(current))
    return list(enumerate(sections, 1))


# ---------------------------------------------------------------- Office / EPUB readers
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_OPF = "{http://www.idpf.org/2007/opf}"
_CONTAINER = "{urn:oasis:names:tc:opendocument:xmlns:container}"


def _read_member(archive: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise SourceError(f"This file is missing '{name}', so it is not a valid document.") from None
    if info.file_size > MAX_XML_BYTES:
        raise SourceError("This file is too large to read safely.")
    return archive.read(info)


def _parse_xml(data: bytes, label: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise SourceError(f"This file is damaged: its {label} could not be read.") from None


def _open_zip(path: Path) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise SourceError(f"'{path.name}' is not a valid {path.suffix.lstrip('.').upper()} file.") from None


def read_docx(path: Path) -> str:
    with _open_zip(path) as z:
        root = _parse_xml(_read_member(z, "word/document.xml"), "text")
    paragraphs = []
    for p in root.iter(f"{_W}p"):
        parts = []
        for el in p.iter():
            if el.tag == f"{_W}t":
                parts.append(el.text or "")
            elif el.tag in (f"{_W}tab", f"{_W}br"):
                parts.append(" ")
        text = re.sub(r"\s+", " ", "".join(parts)).strip()
        if text:
            paragraphs.append(text)
    return "\n\n".join(paragraphs)


def read_pptx(path: Path) -> list[tuple[int, str]]:
    with _open_zip(path) as z:
        slides = sorted(
            (int(m.group(1)), name)
            for name in z.namelist()
            if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name))
        )
        out = []
        for number, name in slides:
            root = _parse_xml(_read_member(z, name), "slides")
            paras = []
            for p in root.iter(f"{_A}p"):
                text = re.sub(r"\s+", " ", "".join(t.text or "" for t in p.iter(f"{_A}t"))).strip()
                if text:
                    paras.append(text)
            if paras:
                out.append((number, "\n\n".join(paras)))
    return out


def read_epub(path: Path) -> list[tuple[int, str]]:
    with _open_zip(path) as z:
        container = _parse_xml(_read_member(z, "META-INF/container.xml"), "contents list")
        rootfile = container.find(f".//{_CONTAINER}rootfile")
        if rootfile is None or not rootfile.get("full-path"):
            raise SourceError("This EPUB has no content list.")
        opf_path = rootfile.get("full-path")
        opf = _parse_xml(_read_member(z, opf_path), "contents list")
        base = posixpath.dirname(opf_path)
        manifest = {i.get("id"): i.get("href") for i in opf.iter(f"{_OPF}item")}
        out = []
        for number, ref in enumerate(opf.iter(f"{_OPF}itemref"), 1):
            href = manifest.get(ref.get("idref"))
            if not href:
                continue
            name = posixpath.normpath(posixpath.join(base, unquote(href.split("#")[0])))
            try:
                html = decode_html(_read_member(z, name))
            except SourceError:
                continue
            text = html_to_text(html)
            if len(text) >= 100:
                out.append((number, text))
    return out


def _read_text_file(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _strip_markdown(text: str) -> str:
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"(\*\*|__|`)", "", text)
    return re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)


# ---------------------------------------------------------------- front door
def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")[:60] or "source"


def _select(pages: list[tuple[int, str]], spec: str | None, kind: str) -> list[tuple[int, str]]:
    if not spec:
        return pages
    wanted = set(parse_page_spec(spec, max((n for n, _ in pages), default=0)))
    chosen = [(n, t) for n, t in pages if n in wanted]
    if not chosen:
        raise SourceError(f"No text found in the {kind} sections you asked for.")
    return chosen


def load_source(
    source: str,
    page_spec: str | None = None,
    *,
    allow_private: bool = False,
    ignore_robots: bool = False,
) -> Source:
    """Load a file path or a web address. Raises SourceError with a message fit for the user."""
    source = source.strip()
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", source):
        return _load_url(source, page_spec, allow_private, ignore_robots)
    return _load_file(Path(source).expanduser(), page_spec)


def _load_url(url: str, page_spec, allow_private: bool, ignore_robots: bool) -> Source:
    if not ignore_robots and not robots_allows(url, allow_private):
        raise SourceError(
            "This website's robots.txt asks automated tools not to read that page. "
            "Download the page yourself and load the file instead."
        )
    fetched = fetch_url(url, allow_private)
    parsed = urlparse(fetched.url)
    name = _slug(parsed.netloc + parsed.path)
    is_pdf = fetched.content_type == "application/pdf" or fetched.data[:5] == b"%PDF-"
    if is_pdf:
        pages = extract_pdf_bytes(fetched.data, page_spec)
        return Source(name, Path(parsed.path).stem or parsed.netloc, "pdf", pages)
    if fetched.content_type not in ("text/html", "application/xhtml+xml", "text/plain", "text/markdown"):
        raise SourceError(
            f"Cannot read this kind of content ({fetched.content_type}). Supported: web pages, PDF and text."
        )
    html = decode_html(fetched.data, fetched.charset)
    if fetched.content_type == "text/plain":
        text, title = clean_text(html), parsed.netloc
    else:
        text, title = html_to_text(html), html_title(html) or parsed.netloc
    if len(text) < MIN_WEB_CHARS:
        raise SourceError(
            "This page has almost no readable text. It may need JavaScript, a login, or a cookie "
            "banner click. Save the page as a file or copy the text into a .txt file instead."
        )
    return Source(name, title, "web", _select(chunk_text(text), page_spec, "web page"))


def _load_file(path: Path, page_spec) -> Source:
    if not path.is_file():
        raise SourceError(f"File not found: {path}")
    if path.stat().st_size > MAX_LOCAL_BYTES:
        raise SourceError("That file is larger than 50 MB, which is the limit.")
    suffix = path.suffix.lower()
    name = _slug(path.stem)
    if suffix == ".pdf":
        return Source(name, path.stem, "pdf", extract_pages(path, page_spec))
    if suffix == ".docx":
        pages, kind = chunk_text(read_docx(path)), "docx"
    elif suffix == ".pptx":
        pages, kind = read_pptx(path), "pptx"
    elif suffix == ".epub":
        pages, kind = read_epub(path), "epub"
    elif suffix in (".html", ".htm"):
        html = decode_html(path.read_bytes())
        pages, kind = chunk_text(html_to_text(html)), "html"
    elif suffix in (".txt", ".md", ".markdown", ".text"):
        text = _read_text_file(path)
        if suffix != ".txt" and suffix != ".text":
            text = _strip_markdown(text)
        pages, kind = chunk_text(clean_text(text)), "text"
    else:
        raise SourceError(f"Unsupported file type '{suffix or path.name}'. Supported: {SUPPORTED}")
    if not pages:
        raise SourceError(f"No readable text found in '{path.name}'.")
    return Source(name, path.stem, kind, _select(pages, page_spec, kind))
