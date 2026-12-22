"""modules/review_flow.py: the interactive review steps and their helpers."""

from modules.review_flow import parse_position, split_names


def test_split_names_trims_and_drops_empty_entries():
    assert split_names(" Daft Punk, Justice ,, ") == ["Daft Punk", "Justice"]


def test_parse_position_turns_a_number_into_an_index():
    assert parse_position("2", ["Air", "Justice"]) == 1


def test_parse_position_rejects_bad_input(capsys):
    artists = ["Air", "Justice"]
    assert parse_position("3", artists) is None
    assert "No artist number 3" in capsys.readouterr().out
    assert parse_position("x", artists) is None
    assert parse_position(None, artists) is None
