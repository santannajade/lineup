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
    auto_crop: bool = False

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
    view: str = "full poster"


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


def read_view(image: Image.Image, settings: OcrSettings) -> PosterRead:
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


# A conservative rescue pass, not an artist detector: try a wide inset and a
# side-only inset so tall lineups are not always cut off at the top or bottom.
# Keep the unmodified read unless a crop improves the confidence proxy by 5%.
CROP_VIEWS = (
    ("border crop", (0.04, 0.10, 0.96, 0.90)),
    ("side crop", (0.12, 0.00, 0.88, 1.00)),
)
MIN_CROP_SIZE = 64
MIN_UPSCALE_WIDTH = 600
TARGET_WIDTH = 1200
MAX_UPSCALE_EDGE = 2400
CROP_GAIN = 1.05


def crop_score(data: dict[str, list[Any]]) -> float:
    """Reward both confident text coverage and its share of recognized text.

    Ignore punctuation-only noise. A tiny crop with one perfectly recognized
    word should not win over a longer, mostly readable block. This is a proxy
    for OCR quality, not artist-name accuracy; review is still necessary.
    """
    total = confident = 0
    for word, confidence in zip(data["text"], data["conf"], strict=True):
        count = sum(char.isalnum() for char in word)
        total += count
        if float(confidence) >= CONFIDENT_WORD:
            confident += count
    return confident * confident / total if total else 0.0


def remap_positions(
    data: dict[str, list[Any]], box: tuple[int, int, int, int], size: tuple[int, int]
) -> dict[str, list[Any]]:
    """Restore original-poster coordinates after cropping and resizing."""
    left, top, right, bottom = box
    sx, sy = (right - left) / size[0], (bottom - top) / size[1]
    result = data.copy()
    for key, scale, offset in (
        ("left", sx, left),
        ("top", sy, top),
        ("width", sx, 0),
        ("height", sy, 0),
    ):
        result[key] = [round(value * scale + offset) for value in data[key]]
    return result


def read_poster(image: Image.Image, settings: OcrSettings) -> PosterRead:
    """Read the full poster; optionally try bounded, confidence-scored crops."""
    original = read_view(image, settings)
    if not settings.auto_crop:
        return original

    baseline = crop_score(original.data)
    best = original
    best_score = baseline
    for name, (x1, y1, x2, y2) in CROP_VIEWS:
        box = (
            int(x1 * image.width),
            int(y1 * image.height),
            int(x2 * image.width),
            int(y2 * image.height),
        )
        with image.crop(box) as crop:
            if min(crop.size) < MIN_CROP_SIZE or crop.size == image.size:
                continue
            views = [(name, crop)]
            # Moderate-resolution posters can benefit from larger small text.
            # Do not oversample very tiny originals or allocate huge images.
            factor = min(TARGET_WIDTH / crop.width, MAX_UPSCALE_EDGE / crop.height)
            if name == "border crop" and crop.width >= MIN_UPSCALE_WIDTH and factor > 1.05:
                views.append(
                    (
                        "enlarged border crop",
                        crop.resize(
                            (round(crop.width * factor), round(crop.height * factor)),
                            Image.Resampling.LANCZOS,
                        ),
                    )
                )
            try:
                for label, view in views:
                    try:
                        read = read_view(view, settings)
                    except RuntimeError:
                        # A rescue view can time out; the full read is still usable.
                        continue
                    score = crop_score(read.data)
                    if score > best_score and score >= max(5, baseline * CROP_GAIN):
                        best_score = score
                        best = PosterRead(
                            remap_positions(read.data, box, view.size),
                            colour=read.colour,
                            view=label,
                        )
            finally:
                for _, view in views[1:]:
                    view.close()
    return best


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
