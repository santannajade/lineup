"""modules/poster_ocr.py: grouping Tesseract's word-level output into lines (group_lines)."""

from modules.poster_ocr import group_lines


def tesseract_data(words):
    """Build image_to_data's dict-of-lists from (text, block, par, line, left) tuples."""
    return {
        "text": [w[0] for w in words],
        "block_num": [w[1] for w in words],
        "par_num": [w[2] for w in words],
        "line_num": [w[3] for w in words],
        "left": [w[4] for w in words],
        "width": [40] * len(words),
        "height": [20] * len(words),
    }


def texts(lines):
    return [[word.text for word in line] for line in lines]


def test_words_on_the_same_line_are_grouped():
    data = tesseract_data(
        [
            ("DAFT", 1, 1, 1, 0),
            ("PUNK", 1, 1, 1, 50),
            ("JUSTICE", 1, 1, 2, 0),
        ]
    )
    assert texts(group_lines(data)) == [["DAFT", "PUNK"], ["JUSTICE"]]


def test_same_line_number_in_another_block_is_another_line():
    data = tesseract_data([("AIR", 1, 1, 1, 0), ("JUSTICE", 2, 1, 1, 0)])
    assert texts(group_lines(data)) == [["AIR"], ["JUSTICE"]]


def test_empty_and_blank_words_are_dropped():
    # Tesseract reports blocks and lines as entries with empty text.
    data = tesseract_data([("", 1, 0, 0, 0), ("  ", 1, 1, 0, 0), (" AIR ", 1, 1, 1, 0)])
    assert texts(group_lines(data)) == [["AIR"]]


def test_positions_are_kept_for_the_split_guess():
    data = tesseract_data([("AIR", 1, 1, 1, 12)])
    word = group_lines(data)[0][0]
    assert (word.left, word.width, word.height) == (12, 40, 20)


def test_no_words():
    assert group_lines(tesseract_data([])) == []
