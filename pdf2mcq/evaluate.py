"""Measure how good the generated questions really are, by rating them by hand.

    python -m pdf2mcq.evaluate sheet output/book_mcqs.json -o review.csv   # make a rating sheet
    (open review.csv in Excel / Sheets, write ok or bad in the "rating" column, save)
    python -m pdf2mcq.evaluate score review.csv                            # percentages

The score also shows whether the lint flags agree with your own judgement.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from .models import LETTERS

COLUMNS = ["number", "source", "flags", "question", "A", "B", "C", "D", "answer", "rating", "reason"]
OK, BAD = "ok", "bad"


def make_sheet(json_path: Path, out_path: Path) -> int:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    questions = data["questions"] if isinstance(data, dict) else data
    with out_path.open("w", newline="", encoding="utf-8-sig") as fh:  # utf-8-sig: Excel opens Urdu correctly
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        for i, q in enumerate(questions, 1):
            opts = q["options"]
            writer.writerow([i, q.get("source", ""), " ".join(q.get("flags", [])), q["question"],
                             *opts, q["answer"], "", ""])
    return len(questions)


def score(csv_path: Path) -> dict:
    """Read a rated sheet. Unrated rows are ignored and counted separately."""
    rows = list(csv.DictReader(csv_path.open(newline="", encoding="utf-8-sig")))
    rated = [r for r in rows if r["rating"].strip().lower() in (OK, BAD)]
    unknown = [r for r in rows if r["rating"].strip() and r["rating"].strip().lower() not in (OK, BAD)]
    if unknown:
        raise ValueError(f"Row {unknown[0]['number']}: rating must be 'ok' or 'bad', not {unknown[0]['rating']!r}")

    def pct(sub):
        return round(100 * sum(r["rating"].strip().lower() == OK for r in sub) / len(sub), 1) if sub else None

    flagged = [r for r in rated if r["flags"].strip()]
    clean = [r for r in rated if not r["flags"].strip()]
    by_source = {}
    for r in rated:
        by_source.setdefault(r["source"] or "unknown", []).append(r)
    return {
        "total_rows": len(rows),
        "rated": len(rated),
        "unrated": len(rows) - len(rated),
        "usable_percent": pct(rated),
        "usable_percent_by_source": {k: pct(v) for k, v in by_source.items()},
        "usable_percent_when_lint_flagged": pct(flagged),
        "usable_percent_when_lint_clean": pct(clean),
        "flagged_count": len(flagged),
        "clean_count": len(clean),
    }


def format_score(result: dict) -> str:
    if not result["rated"]:
        return "No rows rated yet. Write ok or bad in the rating column."
    lines = [f"Rated {result['rated']} of {result['total_rows']} questions.",
             f"Usable (rated ok): {result['usable_percent']}%"]
    for src, p in result["usable_percent_by_source"].items():
        lines.append(f"  {src}: {p}%")
    if result["flagged_count"] and result["clean_count"]:
        lines.append(f"Lint-clean questions were usable {result['usable_percent_when_lint_clean']}% of the time; "
                     f"flagged ones {result['usable_percent_when_lint_flagged']}%.")
    elif result["rated"] < 30:
        lines.append("Tip: rate at least 30-50 questions for a number you can quote.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pdf2mcq.evaluate", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet", help="make a CSV rating sheet from a pdf2mcq JSON file")
    s.add_argument("json_file")
    s.add_argument("-o", "--out", default="review.csv")
    c = sub.add_parser("score", help="compute percentages from a rated sheet")
    c.add_argument("csv_file")
    args = p.parse_args(argv)
    try:
        if args.cmd == "sheet":
            n = make_sheet(Path(args.json_file), Path(args.out))
            print(f"Wrote {n} question(s) to {args.out}. Fill the rating column with ok or bad.")
        else:
            print(format_score(score(Path(args.csv_file))))
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
