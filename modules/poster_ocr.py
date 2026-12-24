"""
Reading a poster with Tesseract: the settings, the one OCR call, and grouping
its words into lines. `ocr.py` and `score_ocr.py` both read posters through
here, so the scores measure exactly what `make ocr` does.
"""

from dataclasses import dataclass
from typing import Any

import pytesseract
from PIL import Image, ImageChops, ImageOps

from modules.split_guess import Word

# A poster that takes longer than this is stuck, not slow.
TIMEOUT_SECONDS = 60

# Tesseract's confidence (0-100) at which a word counts as read. Junk from the
# artwork rarely gets this high, so the count compares two reads of a poster.
CONFIDENT_WORD = 80


@dataclass(frozen=True)
class OcrSettings:
    """
    How Tesseract reads a poster. `options` are Tesseract config variables
    ("name=value"), as listed by `tesseract --print-parameters`.

    The defaults scored best on the sample posters (`make ocr-score`). psm 6
    reads the poster as one block of text: Tesseract's automatic layout (3)
    gets lost in poster art. Tesseract ignores text with an x-height under
    10 pixels as noise; 5 lets it read small text on small images.

    `colour_pass` also reads the poster's brightest colour channel and keeps
    whichever read is more confident (see `read_poster`).
    """

    lang: str = "eng"
    psm: int = 6
    options: tuple[str, ...] = ("textord_min_xheight=5",)
    colour_pass: bool = True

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


@dataclass(frozen=True)
class PosterRead:
    """The read `read_poster` kept, and whether it came from the colour pass."""

    data: dict[str, list[Any]]
    colour: bool


def brightest_channel(image: Image.Image) -> Image.Image:
    """
    Each pixel's brightest colour channel, with the contrast stretched. Tesseract
    turns colour into grey by weighting red at 0.3, so red text on a dark
    background comes out dark and is lost; here it's as bright as white.
    """

    red, green, blue = image.convert("RGB").split()
    return ImageOps.autocontrast(ImageChops.lighter(ImageChops.lighter(red, green), blue))


def confident_words(data: dict[str, list[Any]]) -> int:
    return sum(
        1
        for text, confidence in zip(data["text"], data["conf"], strict=True)
        if text.strip() and float(confidence) >= CONFIDENT_WORD
    )


def read_poster(image: Image.Image, settings: OcrSettings) -> PosterRead:
    """
    Read the poster as it is and, with `colour_pass`, from its brightest
    channel too, keeping the read with more confident words. Neither read is
    best on every poster: the colour read rescues coloured text but can lose
    text the original reads well. A tie keeps the original.
    """

    original = read_words(image, settings)
    if not settings.colour_pass:
        return PosterRead(original, colour=False)
    colour = read_words(brightest_channel(image), settings)
    if confident_words(colour) > confident_words(original):
        return PosterRead(colour, colour=True)
    return PosterRead(original, colour=False)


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
