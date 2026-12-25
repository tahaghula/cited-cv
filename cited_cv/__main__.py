"""python -m cited_cv cv.md --contact contact.json --evidence evidence.md"""
import argparse
import json
import sys
from pathlib import Path

from .check import check
from .render import DOCX_THEMES, PAPER_MM, render


def main() -> int:
    parser = argparse.ArgumentParser(prog="cited-cv", description="Build a CV as PDF and Word, then check it the way a screening system reads it.")
    parser.add_argument("cv", type=Path, help="the CV, in Markdown")
    parser.add_argument("--contact", type=Path, required=True, help="JSON file with name, email, phone and links")
    parser.add_argument("--evidence", type=Path, action="append", required=True, help="Markdown table of evidence; repeat for more files")
    parser.add_argument("--ad", type=Path, help="a job ad as text, to compare keywords")
    parser.add_argument("--keywords", type=Path, help="your own keyword list, one a line")
    parser.add_argument("--out", type=Path, default=Path("out"), help="folder for the results (default: out)")
    parser.add_argument("--theme", choices=DOCX_THEMES, default="tech")
    parser.add_argument("--paper", choices=PAPER_MM, default="a4")
    options = parser.parse_args()
    try:
        contact = json.loads(options.contact.read_text(encoding="utf-8"))
        word, pdf = render(options.cv, options.out, contact, options.theme, options.paper)
        report = check(options.cv, pdf, options.evidence, options.ad, vocab_path=options.keywords)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"cited-cv: {error}", file=sys.stderr)
        return 2
    print(f"{pdf}\n{word}\n{'PASS' if report.ok else 'FAIL'}")
    for problem in report.problems:
        print(f"  - {problem}")
    if options.ad:
        print(f"In the ad and the CV:     {', '.join(report.keywords_found) or 'none'}")
        print(f"In the ad, not in the CV: {', '.join(report.keywords_missing) or 'none'}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
