"""
Extract a festival lineup from a poster with Tesseract OCR.

Reads the poster's text line by line, then runs the interactive review
(modules/review_flow.py) so the operator can fix each line before it's saved.
With --no-review, or without a terminal to ask in, it saves the raw lines
instead. The saved file has one entry per line, the format playlist.py reads.
"""

import argparse
import sys
from pathlib import Path
from typing import Any

import pytesseract
from PIL import Image, UnidentifiedImageError

from modules.errors import EXIT_ERROR, EXIT_OK
from modules.lineup_file import print_saved, save_lineup
from modules.review_flow import run_review
from modules.split_guess import Word
from modules.terminal import confirm_overwrite, is_interactive


def group_lines(data: dict[str, list[Any]]) -> list[list[Word]]:
    """
    Group Tesseract's word-level output (image_to_data) into lines.
    Returns a list of lines, each a list of Words with their positions,
    in reading order.
    """

    lines: dict[tuple[int, int, int], list[Word]] = {}
    for i, text in enumerate(data["text"]):
        text = text.strip()
        if not text:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(
            Word(
                text=text,
                left=data["left"][i],
                width=data["width"][i],
                height=data["height"][i],
            )
        )
    return list(lines.values())


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract text from a music festival poster using Tesseract OCR."
    )

    parser.add_argument(
        "image_path",
        type=Path,
        help="Path to the image file to process."
    )

    parser.add_argument(
        "--tesseract",
        type=str,
        default=None,
        help="Optional full path to the Tesseract executable."
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=(
            "Where to save the lineup "
            "(default: the image's name with .txt, next to the image)."
        )
    )

    parser.add_argument(
        "--no-review",
        action="store_true",
        help="Skip the interactive review and save the raw OCR lines."
    )

    parser.add_argument(
        "--lang",
        type=str,
        default="eng",
        help="OCR language (default: eng)."
    )

    parser.add_argument(
        "--confidence",
        action="store_true",
        help="Display word-level OCR confidence scores."
    )

    return parser.parse_args(argv)  # None reads sys.argv


def main(argv: list[str] | None = None) -> None:
    args = parse_arguments(argv)

    if args.tesseract:
        pytesseract.pytesseract.tesseract_cmd = args.tesseract

    if not args.image_path.exists():
        print(f"Error: Image not found: {args.image_path}")
        sys.exit(EXIT_ERROR)

    if not args.image_path.is_file():
        print(f"Error: Not a file: {args.image_path}")
        sys.exit(EXIT_ERROR)

    # Decide where the lineup goes, and check for an existing file before
    # doing any work, so a declined overwrite doesn't waste a review.
    output = args.output or args.image_path.with_suffix(".txt")
    if not confirm_overwrite(output):
        print("Nothing saved.")
        # Declining is not an error; refusing to overwrite without a terminal is.
        sys.exit(EXIT_OK if is_interactive() else EXIT_ERROR)

    try:
        with Image.open(args.image_path) as image:
            print(f"\nProcessing: {args.image_path}")
            print(f"Image dimensions: {image.size}")
            print(f"OCR language: {args.lang}")

            # Extract text word by word, with positions. One OCR pass gives the
            # lines, the word gaps used to guess splits, and confidence scores.
            data = pytesseract.image_to_data(
                image,
                lang=args.lang,
                timeout=60,
                output_type=pytesseract.Output.DICT
            )

        line_words = group_lines(data)
        lines = [" ".join(word.text for word in words) for words in line_words]

        print()
        print("\n".join(lines))
        print(f"\nTotal lines extracted: {len(lines)}")

        # Optionally display word-level confidence scores (shown before the
        # review, since low scores help spot junk lines).
        if args.confidence:
            print("\n" + "=" * 60)
            print("WORD-LEVEL OCR CONFIDENCE")
            print("=" * 60)

            for i, word in enumerate(data["text"]):
                word = word.strip()

                if word:
                    confidence = float(data["conf"][i])

                    print(
                        f"{word:<25} "
                        f"Confidence: {confidence:>6.1f}% "
                        f"Position: ({data['left'][i]}, {data['top'][i]})"
                    )

    except UnidentifiedImageError:
        print("Error: The supplied file could not be identified as an image.")
        sys.exit(EXIT_ERROR)

    except pytesseract.TesseractNotFoundError:
        print(
            "Error: Tesseract executable not found. "
            "Check your installation or provide --tesseract."
        )
        sys.exit(EXIT_ERROR)

    except RuntimeError as e:
        print(f"OCR processing error: {e}")
        sys.exit(EXIT_ERROR)

    # Human-in-the-loop review, unless skipped or there's no terminal to ask in.
    if args.no_review:
        save_lineup(output, lines)
        print_saved(output, len(lines), "raw OCR line", " (not reviewed)")
        return

    if not is_interactive():
        print(
            "\nWarning: no interactive terminal, so the review was skipped. "
            "Run `make review` on the saved file to review it."
        )
        save_lineup(output, lines)
        print_saved(output, len(lines), "raw OCR line", " (not reviewed)")
        return

    artists = run_review(lines, line_words)
    if artists is None:
        print("Nothing saved.")
        return

    save_lineup(output, artists)
    print_saved(output, len(artists))


if __name__ == "__main__":
    main()
