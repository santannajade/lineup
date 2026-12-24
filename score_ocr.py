"""
Score OCR settings on the posters in samples/ whose lineup is known
(`<poster>.expected.txt`), to compare settings by numbers instead of by eye.

With no options it scores the settings `make ocr` uses. Tesseract options to
try go in as they would on Tesseract's command line, e.g.
`uv run score_ocr.py --psm 6 -c load_system_dawg=0`.
"""

import argparse
import sys
from pathlib import Path

import pytesseract

from modules.config import REPO_ROOT
from modules.errors import EXIT_ERROR, LineupError
from modules.ocr_score import find_posters, score_poster
from modules.poster_ocr import OcrSettings

DEFAULTS = OcrSettings()


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Score OCR settings on the sample posters whose lineup is known."
    )
    parser.add_argument(
        "--psm",
        type=int,
        choices=range(14),
        metavar="N",
        default=DEFAULTS.psm,
        help=f"Tesseract page segmentation mode, 0-13 (default: {DEFAULTS.psm}).",
    )
    parser.add_argument(
        "-c",
        dest="options",
        action="append",
        metavar="NAME=VALUE",
        help=(
            "A Tesseract config variable; repeat for more (see tesseract --print-parameters). "
            f"Replaces the default ones: {' '.join(DEFAULTS.options) or 'none'}."
        ),
    )
    parser.add_argument(
        "--no-colour-pass",
        dest="colour_pass",
        action="store_false",
        help="Read each poster as it is only, without also reading its brightest colour channel.",
    )
    parser.add_argument(
        "--folder",
        type=Path,
        default=REPO_ROOT / "samples",
        help="Folder with the posters and their .expected.txt lists (default: samples/).",
    )
    parser.add_argument(
        "--auto-crop", action="store_true", help="Score the optional crop rescue pass."
    )
    parser.add_argument("--missed", action="store_true", help="List the names each poster missed.")
    return parser.parse_args(argv)  # None reads sys.argv


def main(argv: list[str] | None = None) -> None:
    args = parse_arguments(argv)
    settings = OcrSettings(
        lang=DEFAULTS.lang,
        psm=args.psm,
        # append starts from None, not the default list, so a -c replaces the defaults
        options=DEFAULTS.options if args.options is None else tuple(args.options),
        colour_pass=args.colour_pass,
        auto_crop=args.auto_crop,
    )

    try:
        posters = find_posters(args.folder)
        if not posters:
            raise LineupError(f"No *.expected.txt lists in {args.folder}")
        print(f"Tesseract options: {settings.config()}")
        print(f"Colour pass: {'on' if settings.colour_pass else 'off'}\n")
        scores = [score_poster(image, expected, settings) for image, expected in posters]
    except LineupError as error:
        print(f"Error: {error.message}")
        sys.exit(error.exit_code)
    except pytesseract.TesseractNotFoundError:
        print("Error: Tesseract executable not found. Check your installation.")
        sys.exit(EXIT_ERROR)
    except pytesseract.TesseractError as error:
        print(f"Error: Tesseract refused the options: {error.message or error.status}")
        sys.exit(EXIT_ERROR)

    width = max(len(score.poster) for score in scores)
    for score in scores:
        print(f"  {score.poster:<{width}}  {len(score.found):>3} / {score.total}")
        if args.missed and score.missed:
            print(f"  {'':<{width}}  missed: {', '.join(score.missed)}")
    found = sum(len(score.found) for score in scores)
    total = sum(score.total for score in scores)
    print(f"  {'Total':<{width}}  {found:>3} / {total}")


if __name__ == "__main__":
    main()
