"""modules/split_guess.py: the best-guess split of one OCR line into artist names."""

from modules.split_guess import Word, guess_names, words_from_text

# Words 20px tall: the split threshold is 0.7 * 20 = 14px.
H = 20


def word(text, left, width=40):
    return Word(text=text, left=left, width=width, height=H)


def test_narrow_gaps_stay_one_name():
    # 7px gaps, under the threshold.
    words = [word("DAFT", 0), word("PUNK", 47)]
    assert guess_names(words) == ["DAFT PUNK"]


def test_wide_gap_splits_names():
    # 7px inside the first name, 30px between names.
    words = [word("DAFT", 0), word("PUNK", 47), word("JUSTICE", 117)]
    assert guess_names(words) == ["DAFT PUNK", "JUSTICE"]


def test_without_positions_every_space_splits():
    assert guess_names(words_from_text("DAFT PUNK JUSTICE")) == ["DAFT", "PUNK", "JUSTICE"]


def test_b2b_separates_and_is_dropped():
    words = [word("AIDEN", 0), word("B2B", 47), word("MAX", 94)]
    assert guess_names(words) == ["AIDEN", "MAX"]


def test_528_is_read_as_b2b():
    # OCR often reads "B2B" as "528".
    assert guess_names(words_from_text("AIDEN 528 MAX")) == ["AIDEN", "MAX"]


def test_b2b_matches_any_case():
    words = [word("AIDEN", 0), word("b2b", 47), word("MAX", 94)]
    assert guess_names(words) == ["AIDEN", "MAX"]


def test_underscore_separates_and_is_dropped():
    words = [word("DAFT", 0), word("PUNK_JUSTICE", 47, width=120)]
    assert guess_names(words) == ["DAFT PUNK", "JUSTICE"]


def test_empty_line():
    assert guess_names([]) == []


def test_a_word_back_at_the_left_starts_a_new_name():
    # Two joined lines: LAING starts left of DIJK, though the "gap" is negative.
    words = [word("LUUK", 100), word("DIJK", 147), word("LAING", 0), word("BRUTAL", 47)]
    assert guess_names(words) == ["LUUK DIJK", "LAING BRUTAL"]
