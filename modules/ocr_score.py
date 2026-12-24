"""
Scoring OCR settings against posters whose lineup is known.

A poster's score is how many names from its expected list appear in the OCR
text as whole words, in order. Case, accents and punctuation are ignored,
because the review step fixes those and they don't decide whether a name was
read. Scores move by a name or two from noise alone, so compare totals, not
single names.
"""

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from modules.errors import LineupError
from modules.lineup_file import read_lineup
from modules.poster_ocr import OcrSettings, group_lines, read_poster

EXPECTED_SUFFIX = ".expected.txt"
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")

# "+" stays because it's part of names like OMAR+; everything else that isn't
# a letter or digit counts as a space.
NOT_NAME_CHARACTERS = re.compile(r"[^a-z0-9+]+")


@dataclass(frozen=True)
class PosterScore:
    poster: str
    found: tuple[str, ...]
    missed: tuple[str, ...]

    @property
    def total(self) -> int:
        return len(self.found) + len(self.missed)


def normalize(text: str) -> str:
    """Lowercase ASCII words separated by single spaces."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(NOT_NAME_CHARACTERS.sub(" ", ascii_text.casefold()).split())


def score_text(poster: str, ocr_text: str, expected: list[str]) -> PosterScore:
    padded = f" {normalize(ocr_text)} "
    found = [name for name in expected if f" {normalize(name)} " in padded]
    missed = [name for name in expected if name not in found]
    return PosterScore(poster, tuple(found), tuple(missed))


def find_posters(folder: Path) -> list[tuple[Path, Path]]:
    """Each `<name>.expected.txt` in the folder, with its poster image."""
    pairs = []
    for expected in sorted(folder.glob(f"*{EXPECTED_SUFFIX}")):
        stem = expected.name.removesuffix(EXPECTED_SUFFIX)
        images = [folder / f"{stem}{suffix}" for suffix in IMAGE_SUFFIXES]
        image = next((path for path in images if path.is_file()), None)
        if image is None:
            raise LineupError(f"No image for {expected}: expected {stem}.jpg, .jpeg or .png")
        pairs.append((image, expected))
    return pairs


def score_poster(image_path: Path, expected_path: Path, settings: OcrSettings) -> PosterScore:
    with Image.open(image_path) as image:
        data = read_poster(image, settings).data
    lines = [" ".join(word.text for word in words) for words in group_lines(data)]
    return score_text(image_path.stem, "\n".join(lines), read_lineup(expected_path))
