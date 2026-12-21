"""review.py: the non-interactive helpers behind the review step."""

from review import duplicate_groups, parse_position, read_lineup, save_lineup, split_names


def test_split_names_trims_and_drops_empty_entries():
    assert split_names(" Daft Punk, Justice ,, ") == ["Daft Punk", "Justice"]


def test_duplicate_groups_ignore_case():
    artists = ["Justice", "Daft Punk", "JUSTICE", "Air", "justice"]
    assert duplicate_groups(artists) == [[1, 3, 5]]


def test_no_duplicates():
    assert duplicate_groups(["Air", "Justice"]) == []


def test_parse_position_turns_a_number_into_an_index():
    assert parse_position("2", ["Air", "Justice"]) == 1


def test_parse_position_rejects_bad_input(capsys):
    artists = ["Air", "Justice"]
    assert parse_position("3", artists) is None
    assert "No artist number 3" in capsys.readouterr().out
    assert parse_position("x", artists) is None
    assert parse_position(None, artists) is None


def test_lineup_file_round_trip(tmp_path):
    path = tmp_path / "out" / "lineup.txt"
    save_lineup(path, ["Daft Punk", "Justice"])
    assert path.read_text() == "Daft Punk\nJustice\n"
    assert read_lineup(path) == ["Daft Punk", "Justice"]


def test_read_lineup_trims_and_skips_blank_lines(tmp_path):
    path = tmp_path / "lineup.txt"
    path.write_text("  Daft Punk \n\n   \nJustice\n")
    assert read_lineup(path) == ["Daft Punk", "Justice"]
