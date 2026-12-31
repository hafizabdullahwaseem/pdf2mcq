"""Tests for the MCP server: the tool functions directly, then over a real stdio MCP connection."""

import asyncio
import json
import sys

import pytest

pytest.importorskip("mcp")

from pdf2mcq import mcp_server  # noqa: E402
from pdf2mcq.mcp_server import ToolError  # noqa: E402

GOOD_Q = {
    "question": "Who created Python?",
    "options": ["Guido van Rossum", "Linus Torvalds", "James Gosling", "Dennis Ritchie"],
    "answer": "A",
    "explanation": "Stated in the text.",
    "page": 1,
}


# ---------- tool functions ----------
def test_read_source_tags_pages(sample_pdf):
    text = mcp_server.read_source(str(sample_pdf))
    assert "[Page 1]" in text and "[Page 2]" in text
    assert "Guido van Rossum" in text


def test_read_source_page_range_and_errors(sample_pdf, tmp_path):
    only_two = mcp_server.read_source(str(sample_pdf), pages="2")
    assert "[Page 2]" in only_two and "[Page 1]" not in only_two
    with pytest.raises(ToolError, match="not found"):
        mcp_server.read_source(str(tmp_path / "missing.pdf"))
    with pytest.raises(ToolError, match="outside"):
        mcp_server.read_source(str(sample_pdf), pages="9")


def test_read_source_truncates_with_a_usable_hint(sample_pdf):
    text = mcp_server.read_source(str(sample_pdf), max_chars=900)
    assert "[Page 1]" in text and "[Page 2]" not in text
    assert 'pages="2-2"' in text
    # following the hint really returns the rest
    assert "[Page 2]" in mcp_server.read_source(str(sample_pdf), pages="2-2")


def test_make_mcqs_offline(sample_pdf):
    result = mcp_server.make_mcqs_offline(str(sample_pdf), count=5)
    assert result["count"] == 5 and len(result["questions"]) == 5
    assert all(len(q["options"]) == 4 and q["answer"] in "ABCD" for q in result["questions"])
    with pytest.raises(ToolError):
        mcp_server.make_mcqs_offline(str(sample_pdf), count=0)


def test_export_mcqs_writes_files(tmp_path):
    result = mcp_server.export_mcqs(
        [GOOD_Q], title="Python", filename="my quiz!", out_dir=str(tmp_path), formats=["json", "md", "pdf"]
    )
    assert result["count"] == 1
    names = sorted(p.rsplit("/", 1)[-1] for p in result["files"])
    assert names == ["my_quiz_mcqs.json", "my_quiz_mcqs.md", "my_quiz_mcqs.pdf"]
    data = json.loads((tmp_path / "my_quiz_mcqs.json").read_text())
    assert data["questions"][0]["answer_text"] == "Guido van Rossum"


def test_export_mcqs_accepts_answer_as_index_or_option_text(tmp_path):
    by_index = {**GOOD_Q, "question": "Q by index?", "answer": 0}
    by_text = {**GOOD_Q, "question": "Q by text?", "answer": "Guido van Rossum"}
    result = mcp_server.export_mcqs([by_index, by_text], out_dir=str(tmp_path), formats=["json"])
    assert result["count"] == 2


def test_export_mcqs_rejects_bad_input_and_writes_nothing(tmp_path):
    bad = {**GOOD_Q, "options": ["same", "same", "x", "y"]}
    with pytest.raises(ToolError, match=r"\[2\]"):
        mcp_server.export_mcqs([GOOD_Q, bad], out_dir=str(tmp_path))
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(ToolError, match="Unknown format"):
        mcp_server.export_mcqs([GOOD_Q], out_dir=str(tmp_path), formats=["docx"])
    with pytest.raises(ToolError, match="empty"):
        mcp_server.export_mcqs([], out_dir=str(tmp_path))


# ---------- real MCP protocol over stdio ----------
def _is_error(result) -> bool:
    """MCP SDK 2.x calls it is_error, 1.x calls it isError."""
    return bool(result.is_error if hasattr(result, "is_error") else result.isError)


def test_server_works_over_stdio(sample_pdf, tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "pdf2mcq.mcp_server"])

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                assert set(tools) == {"read_source", "make_mcqs_offline", "check_mcqs", "export_mcqs"}
                assert "[Page N]" in tools["read_source"].description

                read_result = await session.call_tool("read_source", {"source": str(sample_pdf), "pages": "1"})
                assert not _is_error(read_result)
                assert "Guido van Rossum" in read_result.content[0].text

                export = await session.call_tool(
                    "export_mcqs",
                    {"questions": [GOOD_Q], "out_dir": str(tmp_path), "formats": ["json"], "filename": "e2e"},
                )
                assert not _is_error(export), export.content
                bad = await session.call_tool("read_source", {"source": str(tmp_path / "nope.pdf")})
                assert _is_error(bad) and "not found" in bad.content[0].text

    asyncio.run(asyncio.wait_for(run(), timeout=60))
    assert (tmp_path / "e2e_mcqs.json").exists()


def test_check_mcqs_flags_problems_with_advice():
    weak = {**GOOD_Q, "question": "Which of these is NOT a Python creator?",
            "options": ["Linus Torvalds", "Guido van Rossum", "James Gosling", "All of the above"], "answer": "A"}
    result = mcp_server.check_mcqs([GOOD_Q, weak])
    assert result["count"] == 2 and result["flagged"] == 1
    problem = result["problems"][0]
    assert problem["number"] == 2
    assert {"negative_stem", "all_none_above"} <= set(problem["flags"])
    assert len(problem["advice"]) == len(problem["flags"])
    assert mcp_server.check_mcqs([GOOD_Q])["flagged"] == 0
    with pytest.raises(ToolError):
        mcp_server.check_mcqs([])
    with pytest.raises(ToolError, match=r"\[1\]"):
        mcp_server.check_mcqs([{"question": "x"}])


def test_export_reports_and_saves_lint_flags(tmp_path):
    weak = {**GOOD_Q, "question": "Which of these is NOT a Python creator?", "answer": "B",
            "options": ["Linus Torvalds", "Guido van Rossum", "James Gosling", "Dennis Ritchie"]}
    result = mcp_server.export_mcqs([weak], out_dir=str(tmp_path), formats=["json", "md"])
    assert result["flagged_by_lint"] == 1
    data = json.loads((tmp_path / "mcqs_mcqs.json").read_text())
    assert data["questions"][0]["flags"] == ["negative_stem"]
    assert "check: negative_stem" in (tmp_path / "mcqs_mcqs.md").read_text()
