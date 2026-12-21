"""
The recorded Tesseract output for the sample poster, used by the mocked OCR
tests in place of running Tesseract (like a committed Jest snapshot).

Re-record it with `make test UPDATE_FIXTURES=1` (needs Tesseract installed),
then review the change with `git diff`.
"""

import json
import shutil
from pathlib import Path

import pytesseract
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_IMAGE = REPO_ROOT / "samples" / "fresh_start_2027.jpg"
SAMPLE_OCR = Path(__file__).resolve().parent / "fixtures" / "sample_ocr.json"


def tesseract_installed():
    return shutil.which("tesseract") is not None


def record_sample_ocr():
    """Run Tesseract on the sample poster the way ocr.py does, and save the result."""
    data = pytesseract.image_to_data(
        Image.open(SAMPLE_IMAGE),
        lang="eng",
        timeout=60,
        output_type=pytesseract.Output.DICT,
    )
    SAMPLE_OCR.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def load_sample_ocr():
    return json.loads(SAMPLE_OCR.read_text(encoding="utf-8"))
