"""modules/lineup_file.py: reading and saving lineup files, and spotting duplicates."""

from modules.lineup_file import duplicate_groups, read_lineup, same_name, save_lineup


def test_duplicate_groups_ignore_case():
    artists = ["Justice", "Daft Punk", "JUSTICE", "Air", "justice"]
    assert duplicate_groups(artists) == [[1, 3, 5]]


def test_no_duplicates():
    assert duplicate_groups(["Air", "Justice"]) == []


def test_same_name_ignores_case_and_surrounding_spaces():
    assert same_name(" Gamma ", "gamma")
    assert not same_name("Gamma", "Gamma Ray")


def test_lineup_file_round_trip(tmp_path):
    path = tmp_path / "out" / "lineup.txt"
    save_lineup(path, ["Daft Punk", "Justice"])
    assert path.read_text() == "Daft Punk\nJustice\n"
    assert read_lineup(path) == ["Daft Punk", "Justice"]


def test_read_lineup_trims_and_skips_blank_lines(tmp_path):
    path = tmp_path / "lineup.txt"
    path.write_text("  Daft Punk \n\n   \nJustice\n")
    assert read_lineup(path) == ["Daft Punk", "Justice"]
