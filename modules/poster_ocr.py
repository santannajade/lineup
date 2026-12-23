"""
Reading a poster with Tesseract: the settings, the one OCR call, and grouping
its words into lines. `ocr.py` and `score_ocr.py` both read posters through
here, so the scores measure exactly what `make ocr` does.
"""

from dataclasses import dataclass
from typing import Any

import pytesseract
from PIL import Image

from modules.split_guess import Word

# A poster that takes longer than this is stuck, not slow.
TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class OcrSettings:
    """
    How Tesseract reads a poster. `options` are Tesseract config variables
    ("name=value"), as listed by `tesseract --print-parameters`.

    The defaults scored best on the sample posters (`make ocr-score`). psm 6
    reads the poster as one block of text: Tesseract's automatic layout (3)
    gets lost in poster art. Tesseract ignores text with an x-height under
    10 pixels as noise; 5 lets it read small text on small images.
    """

    lang: str = "eng"
    psm: int = 6
    options: tuple[str, ...] = ("textord_min_xheight=5",)

    def config(self) -> str:
        """The settings as Tesseract command-line options."""
        return " ".join([f"--psm {self.psm}", *(f"-c {option}" for option in self.options)])


def read_words(image: Image.Image, settings: OcrSettings) -> dict[str, list[Any]]:
    """
    One OCR pass, word by word with positions: it gives the lines, the word
    gaps used to guess splits, and confidence scores.
    """

    data: dict[str, list[Any]] = pytesseract.image_to_data(
        image,
        lang=settings.lang,
        config=settings.config(),
        timeout=TIMEOUT_SECONDS,
        output_type=pytesseract.Output.DICT,
    )
    return data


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
