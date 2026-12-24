"""
Best-guess splitting of one OCR line into artist names.

The guess only pre-fills the review's split prompt; the operator edits it
before anything is saved.

Rules, in order:
1. Words separated by a wide gap on the poster belong to different names.
   A gap is "wide" when it's larger than GAP_RATIO times the line's median
   word height, so the rule works whatever the image size. Without position
   data (e.g. a line read back from a text file), every space is a split.
2. A "B2B" word (OCR often reads it as "528") separates names and is dropped.
3. An underscore separates names and is dropped (OCR tends to write "_"
   where there was a gap between names).
4. A word that starts left of the word before it is on the next line (the
   review joins lines when a poster stacks a name on two), so it starts a
   new name.
"""

from dataclasses import dataclass
from statistics import median

# Words within a name sit about 0.35x the text height apart on the sample
# poster; separate names about 1.25x. 0.7 splits comfortably between the two.
GAP_RATIO = 0.7

SEPARATOR_WORDS = frozenset({"b2b", "528"})


@dataclass(frozen=True)
class Word:
    text: str
    left: int | None = None  # x position of the word's left edge, in pixels
    width: int | None = None
    height: int | None = None


def words_from_text(line: str) -> list[Word]:
    """Words for a line with no position data (split on spaces)."""
    return [Word(text) for text in line.split()]


def gap(left: Word, right: Word) -> int:
    """Pixels between two words on a line; both must have positions."""
    assert left.left is not None and left.width is not None and right.left is not None
    return right.left - (left.left + left.width)


def wraps_back(left: Word, right: Word) -> bool:
    """True when `right` starts left of `left`: it's on the next line."""
    assert left.left is not None and right.left is not None
    return right.left < left.left


def guess_names(words: list[Word]) -> list[str]:
    """Return the best-guess list of names for one line of words."""

    has_layout = bool(words) and all(
        word.left is not None and word.width is not None and word.height for word in words
    )
    heights = [word.height for word in words if word.height]
    threshold = GAP_RATIO * median(heights) if has_layout else None

    names: list[str] = []
    current: list[str] = []

    def end_name() -> None:
        if current:
            names.append(" ".join(current))
            current.clear()

    previous = None
    for word in words:
        if previous is not None and (
            threshold is None or gap(previous, word) > threshold or wraps_back(previous, word)
        ):
            end_name()
        previous = word

        if word.text.casefold() in SEPARATOR_WORDS:
            end_name()
            continue

        for index, part in enumerate(word.text.split("_")):
            if index > 0:
                end_name()
            if part:
                current.append(part)

    end_name()
    return names
