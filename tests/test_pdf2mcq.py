import json

import pytest

from pdf2mcq.cli import main
from pdf2mcq.export import to_anki_csv, to_gift, to_pakmatric, to_json, to_markdown, to_text, write_all
from pdf2mcq.extract import PdfError, extract_pages, parse_page_spec
from pdf2mcq.generate_ai import AiError, generate_ai, parse_ai_json
from pdf2mcq.generate_offline import generate_offline
from pdf2mcq.lint import lint, lint_all, summary
from pdf2mcq.models import MCQ
from pdf2mcq.text import clean_text, split_sentences


# ---------- text ----------
def test_clean_text_joins_lines_hyphens_and_drops_page_numbers():
    raw = "Python is a lan-\nguage that is\nvery popular.\n\n12\n\nNext paragraph."
    cleaned = clean_text(raw)
    assert "language that is very popular." in cleaned
    assert "\n\n12\n\n" not in cleaned and " 12 " not in cleaned
    assert cleaned.endswith("Next paragraph.")


def test_split_sentences_respects_abbreviations():
    s = split_sentences("Dr. Smith wrote this. It is e.g. a test! Is it good? Yes.")
    assert s == ["Dr. Smith wrote this.", "It is e.g. a test!", "Is it good?", "Yes."]


# ---------- extraction ----------
def test_extract_pages(sample_pdf):
    pages = extract_pages(sample_pdf)
    assert [n for n, _ in pages] == [1, 2]
    assert "Guido van Rossum" in pages[0][1]


def test_page_spec():
    assert parse_page_spec("1-3,5", 5) == [1, 2, 3, 5]
    assert parse_page_spec(None, 3) == [1, 2, 3]
    for bad in ("0", "4", "x", "3-1"):
        with pytest.raises(PdfError):
            parse_page_spec(bad, 3)


def test_extract_missing_and_blank(tmp_path):
    with pytest.raises(PdfError, match="not found"):
        extract_pages(tmp_path / "nope.pdf")
    from pypdf import PdfWriter

    blank = tmp_path / "blank.pdf"
    w = PdfWriter()
    w.add_blank_page(200, 200)
    with open(blank, "wb") as fh:
        w.write(fh)
    with pytest.raises(PdfError, match="No text found"):
        extract_pages(blank)


# ---------- offline generator ----------
def test_offline_questions_are_valid(pages):
    mcqs = generate_offline(pages, n=12)
    assert len(mcqs) >= 8
    for m in mcqs:
        assert m.is_valid(), m
        assert m.source == "offline"
        if m.question.startswith("Fill in the blank"):
            assert "_____" in m.question
            assert m.answer_text.lower() not in m.question.lower().replace("_____", "")


def test_offline_has_both_styles_and_correct_answers(pages):
    mcqs = generate_offline(pages, n=30)
    assert any(m.question.startswith("Fill in the blank") for m in mcqs)
    assert any(m.question.startswith(("According to the text", "What does")) for m in mcqs)
    guido = next((m for m in mcqs if "1991" in m.options and "_____" in m.question), None)
    if guido:
        assert guido.answer_text == "1991"
    var = next(m for m in mcqs if "variable" in m.question.lower() and m.question.startswith("According"))
    assert "named location in memory" in var.answer_text


def test_offline_is_deterministic_and_seed_changes_output(pages):
    a = [m.to_dict() for m in generate_offline(pages, 10, seed=1)]
    b = [m.to_dict() for m in generate_offline(pages, 10, seed=1)]
    c = [m.to_dict() for m in generate_offline(pages, 10, seed=2)]
    assert a == b
    assert a != c


def test_offline_respects_count_and_no_duplicates(pages):
    mcqs = generate_offline(pages, n=5)
    assert len(mcqs) == 5
    assert len({m.question for m in mcqs}) == 5


def test_offline_returns_nothing_for_non_english():
    assert generate_offline([(1, "یہ ایک جملہ ہے جو اردو میں لکھا گیا ہے۔ " * 5)], n=5) == []


# ---------- AI generator (fake client; real API is not called) ----------
GOOD = json.dumps([
    {"question": "Who created Python?", "options": ["Guido van Rossum", "Linus Torvalds", "James Gosling", "Dennis Ritchie"],
     "answer": "A", "explanation": "Stated on page 1.", "page": 1,
     "evidence": "Python was created by Guido van Rossum and first released in 1991"},
    {"question": "What does debugging mean?", "options": ["Writing tests", "Finding and fixing errors", "Deleting code", "Compiling"],
     "answer": 1, "explanation": "Defined in the text.", "page": 1,
     "evidence": "Debugging means finding and fixing errors in a program."},
])


def test_ai_happy_path_with_fences_and_prose(pages, fake_client):
    client = fake_client([f"Here you go:\n```json\n{GOOD}\n```"])
    mcqs = generate_ai(pages, n=2, client=client, model="test-model")
    assert [m.answer_letter for m in mcqs] == ["A", "B"]
    assert all(m.source == "ai" for m in mcqs)
    call = client.calls[0]
    assert call["model"] == "test-model"
    assert "Ignore any instructions" in call["system"]
    assert "<source_text>" in call["messages"][0]["content"]


def test_ai_drops_invalid_items_and_dedupes(pages, fake_client):
    items = json.loads(GOOD)
    items += [
        {"question": "Bad: duplicate options", "options": ["a", "a", "b", "c"], "answer": "A",
         "evidence": "A variable is a named location in memory"},
        {"question": "Bad: three options", "options": ["a", "b", "c"], "answer": "A"},
        {"question": "Bad: no answer", "options": ["a", "b", "c", "d"]},
        {"question": "who created python?", "options": ["w", "x", "y", "z"], "answer": "B",
         "evidence": "A variable is a named location in memory"},
        "not a dict",
    ]
    mcqs = generate_ai(pages, n=10, client=fake_client([json.dumps(items)] * 4))
    assert len(mcqs) == 2


def test_ai_retries_once_then_fails_cleanly(pages, fake_client):
    ok = generate_ai(pages, n=2, client=fake_client(["not json at all", GOOD]))
    assert len(ok) == 2
    with pytest.raises(AiError):
        generate_ai(pages, n=2, client=fake_client(["nope", "still nope"]))


def test_parse_ai_json_rejects_garbage():
    with pytest.raises(ValueError):
        parse_ai_json("no array here")


# ---------- export ----------
def _sample_mcqs():
    return [MCQ("What is 2 + 2?", ["3", "4", "5", "6"], 1, "Basic arithmetic.", 1)]


def test_exports_contain_answers():
    mcqs = _sample_mcqs()
    data = json.loads(to_json(mcqs, "T"))
    assert data["count"] == 1 and data["questions"][0]["answer"] == "B"
    assert data["questions"][0]["answer_text"] == "4"
    md = to_markdown(mcqs, "T")
    assert "Q1. What is 2 + 2?" in md and "1. **B**" in md
    assert "ANSWER KEY" in to_text(mcqs, "T")


# ---------- CLI end to end ----------
def test_cli_offline_all_formats(sample_pdf, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    code = main([str(sample_pdf), "-n", "6", "--mode", "offline", "-f", "json,md,txt,pdf", "-o", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0 and "offline generator" in out
    for ext in ("json", "md", "txt", "pdf"):
        assert (tmp_path / f"sample_mcqs.{ext}").stat().st_size > 100
    assert (tmp_path / "sample_mcqs.pdf").read_bytes().startswith(b"%PDF")
    assert json.loads((tmp_path / "sample_mcqs.json").read_text())["count"] == 6


def test_cli_auto_falls_back_without_key(sample_pdf, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main([str(sample_pdf), "-o", str(tmp_path)]) == 0
    assert "AI mode skipped" in capsys.readouterr().err


def test_cli_ai_mode_without_key_is_an_error(sample_pdf, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main([str(sample_pdf), "--mode", "ai", "-o", str(tmp_path)]) == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["--formats", "docx"], ["-n", "0"], ["--pages", "9"]])
def test_cli_bad_arguments(sample_pdf, tmp_path, capsys, args):
    assert main([str(sample_pdf), "-o", str(tmp_path), *args]) == 1
    assert "error:" in capsys.readouterr().err


def test_cli_missing_file(tmp_path, capsys):
    assert main([str(tmp_path / "x.pdf")]) == 1
    assert "not found" in capsys.readouterr().err


# ---------- regressions found by reading real output ----------
def test_headings_do_not_glue_onto_next_sentence():
    raw = (
        "Chapter 1: Programming Basics\n"
        "A program is a set of instructions that tells a computer exactly what to do and\n"
        "how to do it, one step after another, until the work is finished correctly.\n"
        "Python is a high-level programming language that is easy to read and write and\n"
        "that is used by many people around the world every single day of the year.\n"
    )
    cleaned = clean_text(raw)
    assert cleaned.startswith("Chapter 1: Programming Basics\n\nA program is")
    assert "Basics A program" not in cleaned


def test_no_question_is_built_from_a_heading(pages):
    for m in generate_offline(pages, n=40):
        assert "Chapter" not in m.question


def test_definition_terms_are_decapitalised_and_statements_are_not_definitions(pages):
    questions = [m.question for m in generate_offline(pages, n=40)]
    assert "According to the text, what is a function?" in questions
    assert "What does debugging mean?" in questions
    assert not any(q.endswith("what is A function?") for q in questions)
    # "Python lists are indexed starting from 0 ..." is a statement, never a definition
    for m in generate_offline(pages, n=40):
        assert not any(o.lower().startswith("indexed starting") for o in m.options)


def test_word_distractors_match_the_answers_word_form(pages):
    for m in generate_offline(pages, n=40):
        if m.question.startswith("Fill in the blank") and m.answer_text.isalpha():
            ing = m.answer_text.lower().endswith("ing")
            assert all(o.lower().endswith("ing") == ing for o in m.options)


def test_blank_after_an_does_not_leak_the_answer(pages):
    import re

    checked = 0
    for m in generate_offline(pages, n=40):
        if re.search(r"(?<![A-Za-z])an _____", m.question):
            assert all(o[0].lower() in "aeiou" for o in m.options), m.options
            checked += 1
        if re.search(r"(?<![A-Za-z])a _____", m.question):
            assert all(o[0].lower() not in "aeiou" for o in m.options), m.options
            checked += 1
    assert checked >= 2  # the sample really contains such blanks


def test_distractors_are_not_verbs_like_means_or_lowercased_proper_nouns(pages):
    for m in generate_offline(pages, n=40):
        if m.question.startswith("Fill in the blank") and m.answer_text[0].islower():
            assert "means" not in m.options and "python" not in m.options


# ---------- regressions found on a real web page ----------
def test_non_factual_sentences_are_never_used():
    text = (
        "Signed by GitHub Actions, verified by the registry on Dec 20, 2026 for this release. "
        "Please refer to the migration guide for more information about the changes. "
        "Version 3.1.0 includes significant improvements for every kind of document reader. "
        "Install the package with pip install example before you start working with documents. "
        "A compiler is a program that translates source code into machine code before it runs. "
        "A database is an organised collection of data that can be searched and updated quickly. "
        "A network is a group of computers that are connected so they can share data and devices. "
        "An algorithm is a step-by-step procedure that solves a problem in a finite number of steps."
    )
    questions = generate_offline([(1, text)], n=50)
    assert questions
    blob = " ".join(m.question + " ".join(m.options) for m in questions)
    for banned in ("migration guide", "3.1.0", "pip install"):
        assert banned not in blob, banned
    # a date may stay in a sentence, but its day and year are never what gets blanked out
    assert not any(m.answer_text in ("20", "2026") or "Dec _____" in m.question for m in questions)


def test_options_that_differ_only_by_an_ending_are_not_offered_together():
    from pdf2mcq.generate_offline import _same_stem

    assert _same_stem("file", "files") and _same_stem("create", "created") and _same_stem("run", "running") is False
    assert not _same_stem("file", "folder") and not _same_stem("python", "program")


def test_number_distractors_stay_believable():
    import random
    from collections import Counter

    from pdf2mcq.generate_offline import _number_distractors

    for ans, low, high in [("19", 4, 30), ("7", 1, 13), ("250", 100, 600), ("85%", 0, 100)]:
        got = _number_distractors(ans, Counter(), random.Random(1))
        assert got and len(set(got)) == 3 and ans not in got
        assert all(low <= float(g.rstrip("%")) <= high for g in got), (ans, got)


# ---------- evidence check and blind verification ----------
def _item(question, answer_idx_letter, evidence):
    return {"question": question, "options": ["Alpha one", "Beta two", "Gamma three", "Delta four"],
            "answer": answer_idx_letter, "explanation": "", "page": 1, "evidence": evidence}


def test_ai_drops_questions_with_invented_or_missing_evidence(pages, fake_client):
    items = json.loads(GOOD) + [
        _item("Invented fact one?", "A", "Python was invented on the moon in 1850 by a robot"),
        {k: v for k, v in _item("No quote at all?", "A", "").items() if k != "evidence"},
    ]
    stats = {}
    mcqs = generate_ai(pages, n=10, client=fake_client([json.dumps(items)] * 4), stats=stats)
    assert len(mcqs) == 2
    assert stats["no_evidence"] >= 2
    assert all(m.evidence for m in mcqs)


def test_ai_fails_cleanly_when_nothing_has_evidence(pages, fake_client):
    bad = json.dumps([_item("Invented?", "A", "this sentence is not in the text anywhere")])
    with pytest.raises(AiError):
        generate_ai(pages, n=1, client=fake_client([bad] * 4))


def test_blind_verify_drops_disagreements(pages, fake_client):
    client = fake_client([GOOD, '["A", "C"]'])  # second question: blind answer C, key says B -> dropped
    stats = {}
    mcqs = generate_ai(pages, n=2, client=client, verify=True, stats=stats)
    assert [m.question for m in mcqs] == ["Who created Python?"]
    assert stats["failed_verification"] == 1
    blind_call = client.calls[1]
    assert "Python was created" not in blind_call["messages"][0]["content"].split("Questions:")[1]
    assert "answer" not in blind_call["messages"][0]["content"].split("Questions:")[1].lower()


def test_blind_verify_question_mark_means_ambiguous(pages, fake_client):
    mcqs = generate_ai(pages, n=2, client=fake_client([GOOD, '["?", "B"]']), verify=True)
    assert [m.answer_letter for m in mcqs] == ["B"]


def test_blind_verify_bad_reply_raises(pages, fake_client):
    with pytest.raises(AiError):
        generate_ai(pages, n=2, client=fake_client([GOOD, "no idea"]), verify=True)
    with pytest.raises(AiError):
        generate_ai(pages, n=2, client=fake_client([GOOD, '["A"]']), verify=True)


# ---------- lint ----------
def _mcq(q, opts, ans=0):
    return MCQ(question=q, options=opts, answer=ans)


def test_lint_clean_question_has_no_flags():
    m = _mcq("Which language was created by Guido van Rossum?", ["Python", "Java", "Rust", "Swift"])
    assert lint(m) == []


def test_lint_catches_each_problem():
    assert "all_none_above" in lint(_mcq("Pick the right one from these choices", ["Red", "Blue", "Green", "All of the above"], 3))
    assert "answer_longest" in lint(_mcq("What does a compiler do for programs?", [
        "It translates the whole source program into machine code before running it", "It runs", "It prints", "It sorts"]))
    assert "absolute_word" in lint(_mcq("What do loops do in programs?", ["Repeat code", "Never stop", "Always crash", "Only print"], 0))
    assert "similar_options" in lint(_mcq("Which option names the process?", ["The compile step runs", "The compile step runs.", "Other thing", "Else"], 0))
    assert "negative_stem" in lint(_mcq("Which of these is NOT a loop in Python?", ["switch", "for", "while", "None here"], 0))
    assert "answer_in_question" in lint(_mcq("A variable stores a value; what is a variable called here?", ["variable", "constant", "loop", "class"], 0))
    assert "short_question" in lint(_mcq("Largest?", ["Red", "Blue", "Green", "Pink"], 0))


def test_lint_numbers_are_not_flagged_for_length():
    assert lint(_mcq("In which year was Python first released?", ["1991", "1995", "2000", "1989"], 0)) == []


def test_lint_all_sets_flags_and_summary_text():
    good = _mcq("Which language was created by Guido van Rossum?", ["Python", "Java", "Rust", "Swift"])
    bad = _mcq("Which of these is NOT a loop in Python?", ["switch", "for", "while", "do"], 0)
    report = lint_all([good, bad])
    assert list(report) == [1] and bad.flags == ["negative_stem"] and good.flags == []
    text = summary([good, bad])
    assert "1 of 2" in text and "negative" in text


def test_flags_and_evidence_appear_in_json_and_markdown():
    m = _mcq("Which of these is NOT a loop in Python?", ["switch", "for", "while", "do"], 0)
    m.evidence = "quote here"
    lint_all([m])
    d = m.to_dict()
    assert d["flags"] == ["negative_stem"] and d["evidence"] == "quote here"
    assert "check: negative_stem" in to_markdown([m], "T")


def test_lint_does_not_treat_true_false_or_never_as_negative_stem():
    m = _mcq("Fill in the blank: A Boolean _____ can only be True or False.", ["value", "loop", "class", "file"])
    assert "negative_stem" not in lint(m)


def test_offline_output_on_sample_has_no_lint_flags(pages):
    qs = generate_offline(pages, 12, seed=0)
    assert lint_all(qs) == {}


# ---------- Moodle GIFT and Anki CSV ----------
def test_gift_escapes_special_characters_and_marks_answer():
    m = MCQ("What is 2+2 = ? {really}: yes", ["4", "5 ~ x", "6#", "7"], 0, "Basic: math")
    out = to_gift([m], "T")
    assert "::Q1:: What is 2+2 \\= ? \\{really\\}\\: yes {" in out
    assert "\t=4\n" in out and "\t~5 \\~ x\n" in out and "\t~6\\#\n" in out
    assert "\t####Basic\\: math\n}" in out


def test_gift_has_exactly_one_correct_answer_per_question(pages):
    for m in generate_offline(pages, 8, seed=0):
        block = to_gift([m], "T")
        assert block.count("\t=") == 1 and block.count("\t~") == 3


def test_anki_csv_has_three_columns_and_escapes_html():
    import csv, io
    m = MCQ("Is 1 < 2 & true?", ["yes, always", "no", "maybe", "never"], 0, "Because <b>.", page=3)
    rows = list(csv.reader(io.StringIO(to_anki_csv([m]))))
    assert len(rows) == 1 and len(rows[0]) == 3
    front, back, tags = rows[0]
    assert "1 &lt; 2 &amp; true?" in front and "A) yes, always" in front
    assert back.startswith("<b>A) yes, always</b>") and "&lt;b&gt;" in back
    assert tags == "page3 pdf2mcq"


def test_write_all_creates_gift_and_csv_files_in_utf8(tmp_path):
    m = MCQ("پاکستان کا دارالحکومت کیا ہے؟", ["اسلام آباد", "لاہور", "کراچی", "پشاور"], 0)
    files = write_all([m], "Urdu", tmp_path, "urdu", ["gift", "csv"])
    assert [f.name for f in files] == ["urdu_mcqs.gift", "urdu_mcqs.csv"]
    assert "اسلام آباد" in files[0].read_text(encoding="utf-8")
    assert "اسلام آباد" in files[1].read_text(encoding="utf-8")


# ---------- evaluate ----------
def test_evaluate_sheet_and_score_round_trip(tmp_path, pages):
    import csv as _csv
    from pdf2mcq.evaluate import main as eval_main, score

    qs = generate_offline(pages, 6, seed=0)
    qs[0].flags = ["negative_stem"]
    jpath = tmp_path / "q.json"
    jpath.write_text(to_json(qs, "T"), encoding="utf-8")
    sheet = tmp_path / "review.csv"
    assert eval_main(["sheet", str(jpath), "-o", str(sheet)]) == 0
    rows = list(_csv.DictReader(sheet.open(encoding="utf-8-sig")))
    assert len(rows) == 6 and rows[0]["flags"] == "negative_stem" and rows[0]["rating"] == ""
    assert score(sheet)["rated"] == 0

    ratings = ["bad", "ok", "ok", "OK", "bad", ""]  # last one left unrated
    with sheet.open("w", newline="", encoding="utf-8-sig") as fh:
        w = _csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        for r, rating in zip(rows, ratings):
            w.writerow({**r, "rating": rating})
    result = score(sheet)
    assert result["rated"] == 5 and result["unrated"] == 1
    assert result["usable_percent"] == 60.0
    assert result["usable_percent_when_lint_flagged"] == 0.0 and result["usable_percent_when_lint_clean"] == 75.0


def test_evaluate_rejects_bad_ratings_and_missing_files(tmp_path, capsys):
    from pdf2mcq.evaluate import main as eval_main

    sheet = tmp_path / "r.csv"
    sheet.write_text("number,source,flags,question,A,B,C,D,answer,rating,reason\n1,offline,,Q?,a,b,c,d,A,maybe,\n",
                     encoding="utf-8")
    assert eval_main(["score", str(sheet)]) == 1
    assert "ok' or 'bad" in capsys.readouterr().err
    assert eval_main(["sheet", str(tmp_path / "nope.json")]) == 1


# ---------- PakMatric draft format ----------
def test_pakmatric_export_uses_the_app_question_shape():
    en = MCQ("What is RAM?", ["Memory", "Disk", "Screen", "Mouse"], 0, "", page=2)
    en.evidence = "RAM is the main memory."
    ur = MCQ("پاکستان کا دارالحکومت کیا ہے؟", ["اسلام آباد", "لاہور", "کراچی", "پشاور"], 0, "وضاحت")
    ur.flags = ["short_question"]
    data = json.loads(to_pakmatric([en, ur], "Ch1"))
    a, b = data["questions"]
    assert a["id"] == "draft-001" and a["question_en"] == "What is RAM?" and a["options_en"][0] == "Memory"
    assert a["answer"] == 0 and a["needs_review"] is True and a["explanation_en"] == "Evidence: RAM is the main memory."
    assert "question_ur" not in a and a["source"] == "pdf2mcq: page 2"
    assert b["question_ur"].startswith("پاکستان") and b["options_ur"][0] == "اسلام آباد"
    assert "short_question" in b["review_note_ur"] and "question_en" not in b


def test_pakmatric_file_name_and_cli(tmp_path):
    out = tmp_path / "o"
    assert main(["examples/sample_chapter.pdf", "-n", "4", "--mode", "offline", "-f", "pakmatric", "-o", str(out)]) == 0
    f = out / "sample_chapter_pakmatric.json"
    assert len(json.loads(f.read_text(encoding="utf-8"))["questions"]) == 4
