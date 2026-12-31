# pdf2mcq

[![tests](https://github.com/hafizabdullahwaseem/pdf2mcq/actions/workflows/tests.yml/badge.svg)](https://github.com/hafizabdullahwaseem/pdf2mcq/actions/workflows/tests.yml)

Turn **PDFs, web pages and documents** into multiple-choice questions with an answer key.

- **Many sources:** PDF, web page (or PDF link), Word `.docx`, PowerPoint `.pptx`, `.epub`, `.html`, `.txt`, `.md`. Mix several in one run.
- **Offline mode:** no internet and no API key. Rule-based Python builds definition and fill-in-the-blank questions (English text).
- **AI mode:** Claude writes better questions with explanations, in any language (needs an API key).
- **Use it from Claude:** an MCP server lets Claude Desktop or Claude Code read your sources and write the questions itself.
- **Output:** JSON, Markdown, plain text, or a PDF with a box around every question.

## Install

```bash
pip install -e ".[dev]"       # pypdf + reportlab (PDF export) + pytest + mcp
pip install -e ".[ai]"        # optional: the Claude API backend for the command line
pip install -e ".[mcp]"       # optional: just the MCP server
```

Python 3.10 or newer. Reading web pages, Word, PowerPoint and EPUB files needs nothing extra.

## Use

```bash
# a PDF, offline, 15 questions, all formats
python -m pdf2mcq chapter.pdf -n 15 --mode offline -f json,md,txt,pdf

# a web page (or a link to a PDF)
python -m pdf2mcq https://example.org/some-article -n 10

# several sources at once: questions are shared out between them
python -m pdf2mcq chapter.pdf https://example.org/article notes.docx slides.pptx -n 20

# only pages 3 to 8 (or slides 3 to 8, or sections 3 to 8). One source at a time.
python -m pdf2mcq chapter.pdf --pages 3-8

# Claude writes Urdu questions
export ANTHROPIC_API_KEY=your-key
python -m pdf2mcq chapter.pdf --mode ai --language Urdu -n 20
```

`--mode auto` (the default) uses Claude when `ANTHROPIC_API_KEY` is set and falls back to offline mode otherwise.
Files go to `./output/` as `<name>_mcqs.<format>` (`combined_mcqs.*` for several sources). With several sources,
every question records which one it came from (`origin` in JSON, shown in the Markdown answer key).

Try it: `python -m pdf2mcq examples/sample_chapter.pdf --mode offline`. Results are in [`examples/output`](examples/output).

### What counts as a "page"
A PDF page is a page and a slide is a slide. Web pages, Word files, text and HTML have no pages, so they are
split into numbered **sections** of about 3000 characters. `--pages 2-3` then means sections 2 to 3.

### Example question (offline mode)

```
Q3. According to the text, what is a variable?
   A) A whole number without a fractional part
   B) A set of instructions that tells a computer what to do
   C) The ability of a machine to perform tasks that normally need human intelligence
   D) A named location in memory that stores a value
```

## Moodle and Anki

```bash
pdf2mcq chapter.pdf -n 20 -f gift,csv
```

- **Moodle:** Question bank, Import, format **GIFT**, choose `*_mcqs.gift`. The file is UTF-8, so Urdu works.
- **Anki:** File, Import, choose `*_mcqs.csv`, tick **Allow HTML in fields**. Columns are Front (question and options),
  Back (answer and explanation) and Tags (page number). These two formats follow their public documentation, but I have
  not imported them into the real apps yet, so try a small file first.

## PakMatric / QuizMaster drafts

```bash
pdf2mcq chapter.pdf -n 20 -f pakmatric      # writes chapter_pakmatric.json
```

Questions come out in the PakMatric question shape (`question_en` / `question_ur`, `options_*`, `answer` as 0-3,
`explanation_*`, `tags`, `needs_review`, `source`). They are marked `needs_review` with a note, get placeholder ids
(`draft-001`) and are not a full data file: pick the chapter and topic, give real ids, then run the app's validator.

## Question quality checks

Every run ends with a **lint report** (rule-based, no AI, works offline). It flags questions that break common
item-writing rules (Haladyna and Downing): "all/none of the above", a correct answer that is much longer than the
others, absolute words (always, never, only) in wrong options, near-identical options, negative questions (NOT,
EXCEPT), an answer that already appears in the question, and very short questions. Flags are saved in the JSON
(`flags`) and shown next to the answer in the Markdown answer key. They are advice for a reviewer, not proof of an error.

```bash
pdf2mcq book.pdf -n 20 --drop-flagged        # remove flagged questions instead of only marking them
```

In AI mode there are two more checks against made-up facts:

- **Evidence quote (always on):** Claude must copy a sentence from the text that proves each answer. The code checks
  that the quote really appears in the source and drops the question if it does not. Saved as `evidence` in the JSON.
- **Blind check (`--verify`):** a second Claude call solves each question without seeing the answer key. Questions where
  it disagrees, or says the text does not give one clear answer, are dropped. This costs one extra API call per chunk.

```bash
pdf2mcq chapter.pdf --mode ai --verify -n 20
```

## Measure the quality yourself

Do not trust the generator blindly: rate its questions and get a real percentage.

```bash
pdf2mcq book.pdf -n 50 --mode offline -o out
python -m pdf2mcq.evaluate sheet out/book_mcqs.json -o review.csv   # open in Excel / Sheets
# write ok or bad in the "rating" column for each question, save, then:
python -m pdf2mcq.evaluate score review.csv
```

The score shows the share of usable questions per generator (offline vs AI) and whether the lint flags agree with
your judgement. Rate 30 to 50 questions per generator, then put the numbers in this README.

## Reading web pages safely

The page text is cleaned before use: menus, footers, cookie banners, scripts, ads and citation marks like `[1]` are
dropped, and the `<article>` / `<main>` part is preferred. Rules the fetcher follows:

- Only `http` and `https`.
- **Addresses on private or local networks are refused** (`localhost`, `192.168.x.x`, cloud metadata addresses...),
  also after redirects. This protects you when an AI assistant, not you, picks the address. For your own network use
  `--allow-private-network` on the command line (the MCP server never allows it).
- Limits: 10 MB, 20 seconds, 5 redirects.
- **`robots.txt` is obeyed.** `--ignore-robots` overrides it on the command line.
- Behind a proxy, host names are resolved by the proxy, which then enforces its own rules.
- Pages that need JavaScript or a login are not supported: you get a clear error. Save the page, or copy the text into a `.txt` file.

Respect each site's terms and copyright. Use this for your own study material and for content you may read and quote.

## Use it from Claude (MCP server)

pdf2mcq includes an [MCP](https://modelcontextprotocol.io) server, so Claude can call it as a tool. In this flow
**Claude writes the questions itself** (no API key needed): it reads the source, writes the questions, and the
server validates and saves them.

| Tool | What it does |
|---|---|
| `read_source` | Text of a PDF, web page, Word, PowerPoint, EPUB, HTML or text file, with `[Page N]` markers (in chunks for long sources) |
| `make_mcqs_offline` | Quick rule-based draft questions, no AI involved |
| `check_mcqs` | Rule-based quality check (no AI): flags giveaways such as "all of the above" or a much longer correct answer |
| `export_mcqs` | Validates Claude's questions and saves JSON / Markdown / text / boxed PDF / Moodle GIFT / Anki CSV (quality flags are saved too) |

**1. Install** (use a virtual environment and remember its Python path):

```bash
python -m venv .venv
.venv/bin/pip install -e ".[mcp]"        # Windows: .venv\Scripts\pip
```

**2. Connect it**

- **Claude Code:**
  ```bash
  claude mcp add pdf2mcq -- /FULL/PATH/TO/pdf2mcq/.venv/bin/python -m pdf2mcq.mcp_server
  ```
- **Claude Desktop:** Settings, Developer, Edit Config, then add the block from
  [`examples/claude_desktop_config.example.json`](examples/claude_desktop_config.example.json)
  with your real path, and restart the app.

Local MCP servers like this one work in Claude Desktop and Claude Code. They do not work in the Claude web app.

**3. Ask Claude**, for example:

> Read https://example.org/photosynthesis and `/home/me/books/biology_ch3.pdf`, then write 15 MCQs with explanations
> covering both. Save them as JSON and PDF.

Files are saved in `~/pdf2mcq_output` unless you name another folder. The server runs with your user's permissions,
so connect it only to clients you trust.

## How it works

1. **Load:** `sources.py` picks a reader for each source (`pypdf` for PDFs, the standard library for the rest) and returns numbered parts of text. PDF cleaning re-joins hyphenated words, drops bare page numbers and keeps headings out of sentences.
2. **Generate (offline):** sentences like "X is a ..." become definition questions, using other definitions from the same text as wrong answers. Other sentences get a number or key term blanked out. Wrong answers come from the same text, match the answer's word form and a/an, and never differ only by an ending (file / files). Sentences with links, code, version numbers, dates as the answer, or instructions ("Please refer to...") are skipped.
3. **Generate (AI):** the text is split into chunks, Claude writes questions as JSON, and every item is validated (exactly 4 distinct options, a valid answer, no duplicates, and an evidence quote that really exists in the text). The prompt tells Claude to use only the text and to ignore any instructions inside it. With `--verify` a second call solves the questions blind.
4. **Check:** the lint rules flag weak questions (see above).
5. **Export:** JSON, Markdown, text, boxed PDF, Moodle GIFT or Anki CSV.

## Limits (read these)

- **Offline questions are drafts.** They come straight from sentences, with no real understanding, so some wrong answers
  are odd (a verb among nouns, say) and messy web pages give weaker questions than clean textbook text. For quality, use
  the Claude route (`--mode ai` or the MCP server). Always read the questions before using them in a test.
- **Offline mode is English only.** For Urdu and other languages use AI mode or the MCP server.
- **Scanned PDFs** (photos of pages) contain no text. Run OCR first; pdf2mcq says so when it finds no text.
- **Right-to-left PDFs:** text extraction can come out in the wrong order, and the boxed PDF output uses a Latin font. Use JSON, Markdown or text output and check the result.
- **Slides** are often short phrases without full sentences, so the offline generator finds little in them. Use AI mode.
- **AI mode** sends your text to Anthropic's API and costs API credits. The evidence and blind checks catch many mistakes, but not all: review the questions.

## Tests

```bash
pytest
```

The tests cover text cleaning, every reader, the web fetcher (against a small local web server, including redirects,
robots.txt, size limits and the private-address guard), both generators (the Claude client is faked, so no key is
needed), the lint rules, the evidence and blind checks, all exporters, the CLI, and the MCP server (including a real stdio MCP session). The server is tested with
MCP SDK 1.x and 2.x.

## Ideas for next steps

- Import a quiz JSON into a web quiz app.
- Image-based PDFs through OCR (`pytesseract`).
- YouTube transcripts as a source.
- A small web page to upload a file and download the questions.
- Export to Kahoot, Google Forms and quiz-app JSON formats.
- Urdu PDF output (needs an Urdu font and right-to-left layout).

## License

MIT. Built by [Hafiz Abdullah Waseem](https://github.com/hafizabdullahwaseem), NextGen Tech Lab.
