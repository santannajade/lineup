"""modules/terminal.py: asking before overwriting a file."""

from modules import terminal


def test_a_new_path_needs_no_confirmation(tmp_path):
    assert terminal.confirm_overwrite(tmp_path / "new.txt")


def test_without_a_terminal_an_existing_file_is_never_overwritten(tmp_path, monkeypatch, capsys):
    path = tmp_path / "lineup.txt"
    path.write_text("Air\n")
    monkeypatch.setattr(terminal, "is_interactive", lambda: False)
    assert not terminal.confirm_overwrite(path)
    assert "already exists" in capsys.readouterr().out


def test_in_a_terminal_only_yes_overwrites(tmp_path, monkeypatch):
    path = tmp_path / "lineup.txt"
    path.write_text("Air\n")
    monkeypatch.setattr(terminal, "is_interactive", lambda: True)
    answers = iter(["y", "", "n"])
    monkeypatch.setattr(terminal, "toolkit_prompt", lambda prompt: next(answers))
    assert terminal.confirm_overwrite(path)
    assert not terminal.confirm_overwrite(path)
    assert not terminal.confirm_overwrite(path)
