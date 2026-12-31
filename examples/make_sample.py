"""Build a small sample PDF (examples/sample_chapter.pdf) to try pdf2mcq on.

    python examples/make_sample.py
"""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

PAGES = [
    [
        "Chapter 1: Programming Basics",
        "A program is a set of instructions that tells a computer what to do. "
        "Python is a high-level programming language that is easy to read and write. "
        "Python was created by Guido van Rossum and first released in 1991. "
        "A variable is a named location in memory that stores a value. "
        "A function is a reusable block of code that performs one specific task. "
        "Every Python program is executed by an interpreter, which reads the code line by line. "
        "Comments begin with the hash symbol and are ignored by the interpreter.",
        "An algorithm is a step-by-step procedure for solving a problem. "
        "A good algorithm must be clear, finite and produce the correct result. "
        "Flowcharts show an algorithm using symbols such as ovals, rectangles and diamonds. "
        "Debugging means finding and fixing errors in a program. "
        "A syntax error occurs when the code breaks the rules of the language.",
    ],
    [
        "Chapter 2: Data and Decisions",
        "An integer is a whole number without a fractional part. "
        "A string is a sequence of characters written inside quotation marks. "
        "A list is an ordered collection of items that can be changed after it is created. "
        "A Boolean value can only be True or False. "
        "The if statement lets a program choose between different paths depending on a condition. "
        "A loop repeats a block of code until its condition becomes false. "
        "A typical classroom program might repeat a calculation 10 times and print 5 results each time. "
        "Python lists are indexed starting from 0, so the first item has index 0.",
        "Data science uses programming and statistics to find useful patterns in large collections of data. "
        "Machine learning allows computers to improve at a task by learning from examples instead of fixed rules. "
        "Artificial intelligence is the ability of a machine to perform tasks that normally need human intelligence. "
        "Digital entrepreneurship means starting a business that sells products or services online.",
    ],
]


def build(path: str | Path) -> Path:
    path = Path(path)
    styles = getSampleStyleSheet()
    story = []
    for page_no, blocks in enumerate(PAGES):
        for i, block in enumerate(blocks):
            style = styles["Heading1"] if (i == 0 and block.startswith("Chapter")) else styles["BodyText"]
            story += [Paragraph(block, style), Spacer(1, 10)]
        if page_no < len(PAGES) - 1:
            story.append(PageBreak())
    SimpleDocTemplate(str(path), pagesize=A4, title="Sample chapter").build(story)
    return path


if __name__ == "__main__":
    out = build(Path(__file__).with_name("sample_chapter.pdf"))
    print(f"Wrote {out}")
