"""Web fetching, HTML extraction, Office/EPUB readers, multi-source CLI. No internet needed:
web tests talk to a small HTTP server on 127.0.0.1, which the safety guard normally refuses."""

import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pdf2mcq import web
from pdf2mcq.cli import main
from pdf2mcq.errors import SourceError
from pdf2mcq.mcp_server import ToolError, make_mcqs_offline, read_source
from pdf2mcq.sources import chunk_text, html_to_text, load_source
from pdf2mcq.web import FetchError, check_url, fetch_url, robots_allows

pytest.importorskip("mcp")


# ---------------------------------------------------------------- fake website
def _article_html(sample_module) -> str:
    body = "".join(f"<p>{p}</p>" for page in sample_module.PAGES for p in page[1:])
    return f"""<!doctype html><html><head><title>Python &amp; Data Basics</title>
<script>console.log("TRACKER");</script><style>.x{{color:red}}</style></head>
<body><nav><a href="/">Home</a> Subscribe to our newsletter</nav>
<div class="cookie-banner">We use cookies everywhere.</div>
<article><h1>Programming Basics</h1>{body}<p>See [1] and [citation needed].</p></article>
<footer>Copyright footer text 2026</footer></body></html>"""


@pytest.fixture(scope="module")
def site(sample_pdf, sample_module):
    article = _article_html(sample_module).encode()
    pdf = sample_pdf.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body=b"", ctype="text/html; charset=utf-8", headers=()):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path
            if path == "/article":
                self._send(200, article)
            elif path == "/doc.pdf":
                self._send(200, pdf, "application/pdf")
            elif path == "/go":
                self._send(302, headers=[("Location", "/article")])
            elif path == "/private/page":
                self._send(200, article)
            elif path == "/robots.txt":
                self._send(200, b"User-agent: *\nDisallow: /private\n", "text/plain")
            elif path == "/big":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(50 * 1024 * 1024))
                self.end_headers()
            elif path == "/js":
                self._send(200, b"<html><body><div id=app></div><script>render()</script></body></html>")
            elif path == "/image":
                self._send(200, b"\x89PNG....", "image/png")
            else:
                self._send(404, b"nope")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


# ---------------------------------------------------------------- safety guard
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://10.0.0.5/x", "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
    "http://0.0.0.0/",
])
def test_private_addresses_are_refused(url):
    with pytest.raises(FetchError, match="private or local"):
        check_url(url)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "gopher://x", "javascript:alert(1)"])
def test_other_schemes_are_refused(url):
    with pytest.raises(FetchError, match="http and https"):
        check_url(url)


def test_public_ip_literal_passes_the_guard():
    check_url("http://93.184.216.34/page")  # no exception, no network used


def test_redirect_to_private_address_is_blocked():
    handler = web._SafeRedirect(allow_private=False)
    with pytest.raises(FetchError, match="private or local"):
        handler.redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1:8080/admin")


# ---------------------------------------------------------------- fetching
def test_fetch_refuses_localhost_by_default(site):
    with pytest.raises(FetchError, match="private or local"):
        fetch_url(site + "/article")


def test_fetch_follows_redirect_and_reports_final_url(site):
    got = fetch_url(site + "/go", allow_private=True)
    assert got.url.endswith("/article") and got.content_type == "text/html"


def test_fetch_errors_are_readable(site):
    with pytest.raises(FetchError, match="HTTP 404"):
        fetch_url(site + "/missing", allow_private=True)
    with pytest.raises(FetchError, match="larger than"):
        fetch_url(site + "/big", allow_private=True)
    with pytest.raises(FetchError, match="Could not reach"):
        fetch_url("http://127.0.0.1:1/", allow_private=True)


def test_robots_txt(site):
    assert robots_allows(site + "/article", allow_private=True)
    assert not robots_allows(site + "/private/page", allow_private=True)


# ---------------------------------------------------------------- web pages -> text
def test_web_page_extraction_drops_noise_and_keeps_content(site):
    src = load_source(site + "/article", allow_private=True)
    text = " ".join(t for _, t in src.pages)
    assert src.kind == "web" and src.title == "Python & Data Basics"
    assert "Guido van Rossum" in text and "Programming Basics" in text
    for noise in ("TRACKER", "newsletter", "cookies", "Copyright footer", "color:red", "[1]", "citation needed"):
        assert noise not in text, noise


def test_web_pdf_link_is_read_as_pdf(site):
    src = load_source(site + "/doc.pdf", allow_private=True)
    assert src.kind == "pdf" and [n for n, _ in src.pages] == [1, 2]


def test_web_page_respects_robots_unless_told_otherwise(site):
    with pytest.raises(SourceError, match="robots.txt"):
        load_source(site + "/private/page", allow_private=True)
    assert load_source(site + "/private/page", allow_private=True, ignore_robots=True).pages


def test_javascript_only_pages_and_odd_content_types_give_clear_errors(site):
    with pytest.raises(SourceError, match="almost no readable text"):
        load_source(site + "/js", allow_private=True)
    with pytest.raises(SourceError, match="Cannot read this kind of content"):
        load_source(site + "/image", allow_private=True)


def test_html_to_text_handles_messy_markup():
    html = "<div><p>One <b>bold</b> sentence here.<p>Second<br>line.<ul><li>Item</ul><script>x()"
    text = html_to_text(html)
    assert "One bold sentence here." in text and "Second line." in text and "x()" not in text


def test_html_prefers_main_content_over_page_chrome():
    filler = "Real content sentence number one is here. " * 20
    html = f"<body><div>Sidebar junk that is outside.</div><main>{filler}</main></body>"
    text = html_to_text(html)
    assert "Real content" in text and "Sidebar junk" not in text


# ---------------------------------------------------------------- documents
def _docx(path, paragraphs):
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {ns}><w:body>{body}</w:body></w:document>')


def _pptx(path, slides):
    ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    with zipfile.ZipFile(path, "w") as z:
        for i, paras in enumerate(slides, 1):
            body = "".join(f"<a:p><a:r><a:t>{p}</a:t></a:r></a:p>" for p in paras)
            z.writestr(f"ppt/slides/slide{i}.xml", f'<?xml version="1.0"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" {ns}>{body}</p:sld>')


def _epub(path, chapters):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml",
                   '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        items = "".join(f'<item id="c{i}" href="ch%20{i}.xhtml"/>' for i in range(len(chapters)))
        refs = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
        z.writestr("OEBPS/content.opf", f'<package xmlns="http://www.idpf.org/2007/opf"><manifest>{items}</manifest>'
                                        f"<spine>{refs}</spine></package>")
        for i, text in enumerate(chapters):
            z.writestr(f"OEBPS/ch {i}.xhtml", f"<html><body><p>{text}</p></body></html>")


SENT = "Python is a high-level programming language that is easy to read and write."


def test_docx_pptx_epub_txt_md_html(tmp_path):
    _docx(tmp_path / "a.docx", [SENT, "A variable is a named location in memory that stores a value."])
    _pptx(tmp_path / "a.pptx", [["Slide one", SENT], ["Slide two", "Debugging means finding and fixing errors."]])
    _epub(tmp_path / "a.epub", [SENT * 3, "Second chapter. " + SENT * 3])
    (tmp_path / "a.txt").write_text(SENT + "\n\nNext paragraph here.", encoding="utf-8")
    (tmp_path / "a.md").write_text("# Title\n\n**Python** is [great](http://x.y) for beginners and learners.", encoding="utf-8")
    (tmp_path / "a.html").write_text(f"<html><body><p>{SENT}</p></body></html>", encoding="utf-8")

    docx = load_source(str(tmp_path / "a.docx"))
    assert docx.kind == "docx" and "named location in memory" in docx.pages[0][1]
    pptx = load_source(str(tmp_path / "a.pptx"))
    assert [n for n, _ in pptx.pages] == [1, 2] and "Debugging means" in pptx.pages[1][1]
    assert [n for n, _ in load_source(str(tmp_path / "a.pptx"), "2").pages] == [2]
    epub = load_source(str(tmp_path / "a.epub"))
    assert epub.kind == "epub" and len(epub.pages) == 2
    assert "Python is great for beginners" in load_source(str(tmp_path / "a.md")).pages[0][1]
    assert SENT in load_source(str(tmp_path / "a.txt")).pages[0][1]
    assert SENT in load_source(str(tmp_path / "a.html")).pages[0][1]


def test_bad_local_files_give_clear_errors(tmp_path):
    (tmp_path / "x.docx").write_text("not a zip")
    (tmp_path / "y.xyz").write_text("data")
    (tmp_path / "empty.txt").write_text("   ")
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.4 garbage")
    with zipfile.ZipFile(tmp_path / "broken.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document><unclosed>")
    with zipfile.ZipFile(tmp_path / "empty.pptx", "w") as z:
        z.writestr("readme.txt", "no slides")
    for name, msg in [("x.docx", "not a valid DOCX"), ("y.xyz", "Unsupported"), ("empty.txt", "No readable text"),
                      ("bad.pdf", "Could not read"), ("missing.txt", "not found"),
                      ("broken.docx", "damaged"), ("empty.pptx", "No readable text")]:
        with pytest.raises(SourceError, match=msg):
            load_source(str(tmp_path / name))


def test_chunk_text_makes_sections():
    text = "\n\n".join(f"Paragraph {i}. " + "word " * 100 for i in range(20))
    sections = chunk_text(text, target=1500)
    assert len(sections) > 3 and [n for n, _ in sections] == list(range(1, len(sections) + 1))


def test_page_range_on_sections_is_validated(tmp_path):
    (tmp_path / "a.txt").write_text(SENT)
    with pytest.raises(SourceError, match="outside"):
        load_source(str(tmp_path / "a.txt"), "5")


# ---------------------------------------------------------------- CLI with many sources
def test_cli_combines_pdf_web_and_docx(sample_pdf, site, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _docx(tmp_path / "notes.docx", [
        "A compiler is a program that translates source code into machine code before it runs.",
        "A database is an organised collection of data that can be searched and updated quickly.",
        "A network is a group of computers that are connected so they can share data and devices.",
        "An operating system is the software that manages the hardware and programs of a computer.",
        "Encryption means changing data into a secret code so that other people cannot read it.",
    ])
    out = tmp_path / "out"
    code = main([str(sample_pdf), site + "/article", str(tmp_path / "notes.docx"), "-n", "9",
                 "--mode", "offline", "-o", str(out), "--allow-private-network", "--ignore-robots"])
    assert code == 0, capsys.readouterr().err
    data = json.loads((out / "combined_mcqs.json").read_text())
    origins = {q["origin"] for q in data["questions"]}
    assert origins == {"sample", "Python & Data Basics", "notes"}
    assert data["count"] == 9
    assert sum(q["origin"] == "notes" for q in data["questions"]) == 3  # 9 questions split 3 + 3 + 3
    assert "(notes, page 1)" in (out / "combined_mcqs.md").read_text()


def test_cli_web_guard_and_pages_rules(site, sample_pdf, tmp_path, capsys):
    assert main([site + "/article", "-o", str(tmp_path)]) == 1
    assert "private or local" in capsys.readouterr().err
    assert main([str(sample_pdf), str(sample_pdf), "--pages", "1", "-o", str(tmp_path)]) == 1
    assert "single source" in capsys.readouterr().err


# ---------------------------------------------------------------- MCP tools use the same loader
def test_mcp_tools_read_documents_and_refuse_private_urls(site, tmp_path):
    _docx(tmp_path / "n.docx", [SENT])
    assert "[Page 1]" in read_source(str(tmp_path / "n.docx"))
    with pytest.raises(ToolError, match="private or local"):
        read_source(site + "/article")
    with pytest.raises(ToolError, match="private or local"):
        make_mcqs_offline(site + "/article")
