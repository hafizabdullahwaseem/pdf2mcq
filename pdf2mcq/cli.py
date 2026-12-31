"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .errors import SourceError
from .export import FORMATS, write_all
from .generate_ai import DEFAULT_MODEL, AiError, AiUnavailable, generate_ai, make_client
from .generate_offline import generate_offline
from .lint import lint_all, summary
from .sources import SUPPORTED, Source, load_source

KIND_NAMES = {"pdf": "PDF", "web": "web page", "docx": "Word file", "pptx": "PowerPoint", "epub": "EPUB",
              "html": "HTML file", "text": "text file"}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pdf2mcq",
        description="Turn PDFs, web pages and documents into multiple-choice questions.",
        epilog=f"Supported files: {SUPPORTED}. You can also pass http(s) web addresses.",
    )
    p.add_argument("sources", nargs="+", metavar="SOURCE", help="file path(s) or web address(es)")
    p.add_argument("-n", "--count", type=int, default=10, help="number of questions in total (default 10)")
    p.add_argument("--mode", choices=["auto", "offline", "ai"], default="auto",
                   help="auto uses Claude when ANTHROPIC_API_KEY is set, otherwise the offline generator")
    p.add_argument("--pages", help="page, slide or section range, e.g. 1-5,8 (one source only)")
    p.add_argument("-f", "--formats", default="json,md",
                   help=f"comma-separated output formats from: {', '.join(FORMATS)} (default json,md)")
    p.add_argument("-o", "--out", default="output", help="output folder (default ./output)")
    p.add_argument("--seed", type=int, default=0, help="random seed for the offline generator")
    p.add_argument("--model", default=DEFAULT_MODEL, help="Claude model for --mode ai")
    p.add_argument("--language", default="the same language as the source text",
                   help="language for AI-written questions, e.g. Urdu")
    p.add_argument("--difficulty", choices=["easy", "medium", "hard", "mixed"], default="mixed")
    p.add_argument("--verify", action="store_true",
                   help="AI mode: a second Claude call solves each question blind; disagreements are dropped")
    p.add_argument("--drop-flagged", action="store_true",
                   help="remove questions that the quality lint flags (default: keep and mark them)")
    p.add_argument("--ignore-robots", action="store_true", help="read web pages even if robots.txt says no")
    p.add_argument("--allow-private-network", action="store_true",
                   help="allow web addresses on your own network (localhost, 192.168.x.x)")
    p.add_argument("--version", action="version", version=f"pdf2mcq {__version__}")
    return p


def _split_counts(total: int, parts: int) -> list[int]:
    base, extra = divmod(total, parts)
    return [base + (1 if i < extra else 0) for i in range(parts)]


def _generate(source: Source, count: int, args, client_state: dict) -> tuple[list, str]:
    """Generate questions for one source. Returns (questions, generator_used)."""
    if args.mode in ("auto", "ai") and not client_state.get("failed"):
        try:
            if "client" not in client_state:
                client_state["client"] = make_client()
            stats: dict = {}
            mcqs = generate_ai(source.pages, count, args.model, args.language, args.difficulty,
                               client_state["client"], verify=args.verify, stats=stats)
            for key, label in (("no_evidence", "had no matching quote in the text"),
                               ("failed_verification", "failed the blind check")):
                if stats.get(key):
                    print(f"note: dropped {stats[key]} AI question(s) that {label}.", file=sys.stderr)
            return mcqs, "ai"
        except (AiUnavailable, AiError) as exc:
            if args.mode == "ai":
                raise SourceError(str(exc)) from exc
            client_state["failed"] = True
            print(f"note: AI mode skipped ({exc}) Using the offline generator.", file=sys.stderr)
        except Exception as exc:  # network or API failures from the SDK
            if args.mode == "ai":
                raise SourceError(f"Claude request failed: {exc}") from exc
            client_state["failed"] = True
            print(f"note: Claude request failed ({exc}). Using the offline generator.", file=sys.stderr)
    return generate_offline(source.pages, count, args.seed), "offline"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    bad = [f for f in formats if f not in FORMATS]
    if bad or not formats:
        print(f"error: unknown format {bad or ''}. Choose from: {', '.join(FORMATS)}", file=sys.stderr)
        return 1
    if args.count < 1:
        print("error: --count must be at least 1", file=sys.stderr)
        return 1
    if args.pages and len(args.sources) > 1:
        print("error: --pages works with a single source only", file=sys.stderr)
        return 1

    sources: list[Source] = []
    try:
        for raw in args.sources:
            src = load_source(raw, args.pages, allow_private=args.allow_private_network,
                              ignore_robots=args.ignore_robots)
            print(f"Read {KIND_NAMES.get(src.kind, src.kind)} '{src.title}': {len(src.pages)} part(s) with text.")
            sources.append(src)

        counts = _split_counts(args.count, len(sources))
        mcqs, used, state = [], set(), {}
        for src, n in zip(sources, counts):
            if n == 0:
                continue
            made, how = _generate(src, n, args, state)
            for m in made:
                m.origin = src.title if len(sources) > 1 else None
            mcqs.extend(made)
            used.add(how)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if not mcqs:
        print("error: no suitable sentences found. The offline generator needs English prose; "
              "for other languages use --mode ai.", file=sys.stderr)
        return 1

    print(summary(mcqs))
    if args.drop_flagged:
        kept = [m for m in mcqs if not m.flags]
        if len(kept) < len(mcqs):
            print(f"Dropped {len(mcqs) - len(kept)} flagged question(s).")
        mcqs = kept
        if not mcqs:
            print("error: every question was flagged; run again without --drop-flagged.", file=sys.stderr)
            return 1

    single = len(sources) == 1
    stem = sources[0].name if single else "combined"
    title = f"{sources[0].title}: MCQs" if single else "Combined sources: MCQs"
    try:
        files = write_all(mcqs, title, Path(args.out), stem, formats)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Created {len(mcqs)} question(s) with the {' + '.join(sorted(used))} generator.")
    if len(mcqs) < args.count:
        print(f"note: asked for {args.count} but the text supports only {len(mcqs)}.")
    for f in files:
        print(f"  {f}")
    return 0
