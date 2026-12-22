"""modules/review_flow.py: the interactive review steps and their helpers."""

import pytest

from modules import review_flow
from modules.review_flow import QuitReview, ask, parse_position, split_names

QUIT_PROMPT = "  Quit without saving? [y/N] "


@pytest.fixture
def prompts(monkeypatch):
    """
    Script the answers to the review's prompts. Call it with the answers in order;
    "^C" presses Ctrl-C and "^D" presses Ctrl-D. Running out of answers is Ctrl-D.
    Returns the list of (prompt, pre-filled text) the review asked, filled in as
    it runs.
    """

    asked = []

    def script(*answers):
        remaining = iter(answers)

        def fake_prompt(prompt, default=""):
            asked.append((prompt, default))
            answer = next(remaining, "^D")
            if answer == "^C":
                raise KeyboardInterrupt
            if answer == "^D":
                raise EOFError
            return answer

        monkeypatch.setattr(review_flow, "toolkit_prompt", fake_prompt)
        return asked

    return script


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


@pytest.mark.parametrize("key", ["^C", "^D"])
def test_ask_asks_again_when_you_decline_to_quit(prompts, key):
    asked = prompts(key, "n", "Justice")
    assert ask("  Edit: ", default="Justise") == "Justice"
    # The question comes back with the same pre-filled text.
    assert asked == [("  Edit: ", "Justise"), (QUIT_PROMPT, ""), ("  Edit: ", "Justise")]


def test_ask_keeps_asking_after_each_declined_quit(prompts):
    asked = prompts("^C", "n", "^C", "", "^C", "no", "Air")
    assert ask("  Artist name: ") == "Air"
    assert [prompt for prompt, _ in asked].count("  Artist name: ") == 4


@pytest.mark.parametrize("answer", ["y", "yes", "^C", "^D"])
def test_ask_quits_when_you_confirm(prompts, answer):
    prompts("^C", answer, "never asked")
    with pytest.raises(QuitReview):
        ask("  Edit: ")
