"""
Interactive, human-in-the-loop review of a festival lineup.

Walks through lines (typically raw OCR output) one at a time so the operator can
keep, split, edit or delete each one, then shows the final artist list for a
last pass (add, edit, remove) before saving. The saved file has one artist per
line, the format playlist.py reads.

The review steps live in modules/review_flow.py, which ocr.py also uses after
extraction. This script runs them on an existing lineup file.
"""

import argparse
import sys
from pathlib import Path

from modules.errors import EXIT_ERROR
from modules.lineup_file import print_saved, read_lineup, save_lineup
from modules.review_flow import run_review
from modules.terminal import confirm_overwrite, is_interactive


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Review and correct a lineup file (one artist per line)."
    )

    parser.add_argument(
        "lineup_file",
        type=Path,
        help="Path to the lineup text file to review."
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Save to this path instead of overwriting the lineup file."
    )

    return parser.parse_args(argv)  # None reads sys.argv


def main(argv: list[str] | None = None) -> None:
    args = parse_arguments(argv)

    if not args.lineup_file.is_file():
        print(f"Error: Lineup file not found: {args.lineup_file}")
        sys.exit(EXIT_ERROR)

    if not is_interactive():
        print("Error: Reviewing a lineup needs an interactive terminal.")
        sys.exit(EXIT_ERROR)

    output = args.output or args.lineup_file
    if output != args.lineup_file and not confirm_overwrite(output):
        print("Nothing saved.")
        return

    artists = run_review(read_lineup(args.lineup_file))
    if artists is None:
        print("Nothing saved.")
        return

    save_lineup(output, artists)
    print_saved(output, len(artists))


if __name__ == "__main__":
    main()
