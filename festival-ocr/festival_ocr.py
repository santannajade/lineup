
import argparse
import sys
from pathlib import Path

import pytesseract
from PIL import Image, UnidentifiedImageError


def parse_arguments():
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
        help="Optional path to save the extracted text."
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

    return parser.parse_args()


def main():
    args = parse_arguments()

    # Configure Tesseract executable if explicitly provided.
    if args.tesseract:
        pytesseract.pytesseract.tesseract_cmd = args.tesseract

    # Validate image path.
    if not args.image_path.exists():
        print(f"Error: Image not found: {args.image_path}")
        sys.exit(1)

    if not args.image_path.is_file():
        print(f"Error: Not a file: {args.image_path}")
        sys.exit(1)

    try:
        # Load image.
        image = Image.open(args.image_path)

        print(f"\nProcessing: {args.image_path}")
        print(f"Image dimensions: {image.size}")
        print(f"OCR language: {args.lang}")

        # Extract text.
        extracted_text = pytesseract.image_to_string(
            image,
            lang=args.lang,
            timeout=60
        )

        print(f"\nPost processing: {args.image_path}")

        # Split extracted text into individual lines
        lines = extracted_text.splitlines()
        # Remove empty lines and whitespace
        lines = [line.strip() for line in lines if line.strip()]
        # Display processed lines
        print("\n".join(lines))
        print(f"\nTotal lines extracted: {len(lines)}")

        print("\n" + "=" * 60)
        print("EXTRACTED TEXT")
        print("=" * 60)
        print(lines)

        # Optionally save extracted text.
        if args.output:
            processed_text = "\n".join(lines)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(processed_text, encoding="utf-8")
            print(f"\nOutput saved to: {args.output}")

        # Optionally display word-level confidence scores.
        if args.confidence:
            print("\n" + "=" * 60)
            print("WORD-LEVEL OCR CONFIDENCE")
            print("=" * 60)

            data = pytesseract.image_to_data(
                image,
                lang=args.lang,
                output_type=pytesseract.Output.DICT
            )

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
        sys.exit(1)

    except pytesseract.TesseractNotFoundError:
        print(
            "Error: Tesseract executable not found. "
            "Check your installation or provide --tesseract."
        )
        sys.exit(1)

    except RuntimeError as e:
        print(f"OCR processing error: {e}")
        sys.exit(1)

    except Exception as e:
        print(f"Unexpected error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
