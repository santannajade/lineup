"""review.py: reviewing an existing lineup file (main), with scripted answers."""

import pytest

import review
from modules import errors, terminal


@pytest.fixture
def lineup(tmp_path):
    path = tmp_path / "lineup.txt"
    path.write_text("Air\nJUSTISE\n")
    return path


@pytest.fixture
def terminal_attached(monkeypatch):
    """Make the review believe a person is at the terminal."""
    monkeypatch.setattr(review, "is_interactive", lambda: True)
    monkeypatch.setattr(terminal, "is_interactive", lambda: True)


def run_review_main(*argv):
    """Run review.main(); return its exit code (0 when it returns normally)."""
    try:
        review.main([str(arg) for arg in argv])
    except SystemExit as exit_info:
        return exit_info.code or 0
    return 0


# Fix the second line in the line step, then save the final list.
FIX_JUSTISE = ("", "e", "Justice", "w")


def test_a_missing_file_exits_1(tmp_path, capsys):
    assert run_review_main(tmp_path / "missing.txt") == errors.EXIT_ERROR
    assert "Lineup file not found" in capsys.readouterr().out


def test_without_a_terminal_it_exits_1_and_changes_nothing(lineup, capsys):
    assert run_review_main(lineup) == errors.EXIT_ERROR
    assert "needs an interactive terminal" in capsys.readouterr().out
    assert lineup.read_text() == "Air\nJUSTISE\n"


@pytest.mark.usefixtures("terminal_attached")
def test_the_reviewed_list_overwrites_the_file_without_asking(lineup, prompts):
    asked = prompts(*FIX_JUSTISE)
    assert run_review_main(lineup) == 0
    assert lineup.read_text() == "Air\nJustice\n"
    assert not any("Overwrite" in prompt for prompt, _ in asked)


@pytest.mark.usefixtures("terminal_attached")
def test_output_to_a_new_path_saves_there(lineup, prompts, tmp_path):
    prompts(*FIX_JUSTISE)
    output = tmp_path / "fixed.txt"
    assert run_review_main(lineup, "--output", output) == 0
    assert output.read_text() == "Air\nJustice\n"
    assert lineup.read_text() == "Air\nJUSTISE\n"


@pytest.mark.usefixtures("terminal_attached")
def test_declining_to_overwrite_the_output_saves_nothing(lineup, prompts, tmp_path, capsys):
    output = tmp_path / "taken.txt"
    output.write_text("Keep me\n")
    asked = prompts("n")
    assert run_review_main(lineup, "--output", output) == 0
    assert "Nothing saved." in capsys.readouterr().out
    assert output.read_text() == "Keep me\n"
    assert len(asked) == 1  # declined before the review started


@pytest.mark.usefixtures("terminal_attached")
def test_quitting_the_review_saves_nothing(lineup, prompts, capsys):
    prompts("^C", "y")  # Ctrl-C at the first line, then confirm quitting
    assert run_review_main(lineup) == 0
    assert "Nothing saved." in capsys.readouterr().out
    assert lineup.read_text() == "Air\nJUSTISE\n"
