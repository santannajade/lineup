"""modules/review_flow.py: the interactive review steps and their helpers."""

import pytest

from modules.review_flow import (
    QuitReview,
    ask,
    parse_position,
    review_final,
    review_lines,
    run_review,
    split_names,
)
from modules.split_guess import Word

QUIT_PROMPT = "  Quit without saving? [y/N] "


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


# --- Step 1: each line ---------------------------------------------------------


def test_enter_keeps_each_line_as_one_artist(prompts):
    prompts("", "")
    assert review_lines(["Air", "Justice"]) == ["Air", "Justice"]


def test_s_prefills_a_guess_from_the_words_and_takes_your_edit(prompts):
    asked = prompts("s", "Daft Punk, Justice")
    assert review_lines(["DAFT PUNK JUSTICE"]) == ["Daft Punk", "Justice"]
    # Without positions every space could be a split, so the guess splits them all.
    assert asked[1] == ("  Names, separated by commas: ", "DAFT,PUNK,JUSTICE")


def test_s_guesses_from_word_positions_when_given(prompts):
    words = [Word("DAFT", 0, 40, 20), Word("PUNK", 45, 40, 20), Word("JUSTICE", 120, 60, 20)]
    asked = prompts("s", "DAFT PUNK,JUSTICE")
    assert review_lines(["DAFT PUNK JUSTICE"], [words]) == ["DAFT PUNK", "JUSTICE"]
    assert asked[1][1] == "DAFT PUNK,JUSTICE"


def test_s_with_nothing_entered_leaves_the_line_unchanged(prompts, capsys):
    asked = prompts("s", " , ", "")
    assert review_lines(["Air"]) == ["Air"]
    assert "Nothing entered; line unchanged." in capsys.readouterr().out
    assert [prompt for prompt, _ in asked].count("> ") == 2  # the same line asked again


def test_e_edits_the_line(prompts):
    asked = prompts("e", "Justice")
    assert review_lines(["Justise"]) == ["Justice"]
    assert asked[1] == ("  Edit: ", "Justise")


def test_e_refuses_an_empty_edit(prompts, capsys):
    prompts("e", "  ", "")
    assert review_lines(["Air"]) == ["Air"]
    assert "Empty name; line unchanged. Use d to delete it." in capsys.readouterr().out


def test_d_deletes_the_line(prompts, capsys):
    prompts("", "d")
    assert review_lines(["Air", "JUNK"]) == ["Air"]
    assert "deleted" in capsys.readouterr().out


def test_b_goes_back_and_shows_the_earlier_decision(prompts, capsys):
    prompts("", "b", "d", "")
    assert review_lines(["Air", "Justice"]) == ["Justice"]
    assert "currently: Air" in capsys.readouterr().out


def test_b_on_the_first_line_says_so(prompts, capsys):
    prompts("b", "")
    assert review_lines(["Air"]) == ["Air"]
    assert "Already at the first line." in capsys.readouterr().out


def test_f_keeps_this_and_every_remaining_line(prompts, capsys):
    prompts("d", "f")
    assert review_lines(["JUNK", "Air", "Justice"]) == ["Air", "Justice"]
    assert "Kept lines 2-3 as they are." in capsys.readouterr().out


def test_j_joins_the_line_with_the_next_for_a_split(prompts, capsys):
    # HANNAH stacked over LAING: join, then split into the names.
    asked = prompts("j", "s", "HANNAH LAING, LUUK VAN DIJK, BRUTALISMUS 3000", "")
    lines = ["HANNAH LUUK VAN DIJK", "LAING BRUTALISMUS 3000", "MAU P"]
    assert review_lines(lines) == ["HANNAH LAING", "LUUK VAN DIJK", "BRUTALISMUS 3000", "MAU P"]
    out = capsys.readouterr().out
    assert "[1/2] HANNAH LUUK VAN DIJK LAING BRUTALISMUS 3000" in out
    assert asked[2][1] == "HANNAH,LUUK,VAN,DIJK,LAING,BRUTALISMUS,3000"


def test_j_twice_joins_three_lines(prompts):
    prompts("j", "j", "e", "LIVE FROM EARTH STAGE TAKEOVER")
    assert review_lines(["LIVE FROM", "EARTH", "STAGE TAKEOVER"]) == [
        "LIVE FROM EARTH STAGE TAKEOVER"
    ]


def test_j_keeps_word_positions_and_the_guess_splits_at_the_line_break(prompts):
    # The next line starts back at the left, so LAING can't run into DIJK.
    first = [Word("HANNAH", 0, 60, 20), Word("LUUK", 100, 40, 20), Word("DIJK", 145, 40, 20)]
    second = [Word("LAING", 0, 50, 20), Word("BRUTALISMUS", 90, 110, 20)]
    asked = prompts("j", "s", "HANNAH LAING, LUUK DIJK, BRUTALISMUS")
    review_lines(["HANNAH LUUK DIJK", "LAING BRUTALISMUS"], [first, second])
    assert asked[2][1] == "HANNAH,LUUK DIJK,LAING,BRUTALISMUS"


def test_j_on_the_last_line_says_so(prompts, capsys):
    prompts("", "j", "")
    assert review_lines(["Air", "Justice"]) == ["Air", "Justice"]
    assert "This is the last line; there's nothing to join it with." in capsys.readouterr().out


def test_j_after_going_back_drops_both_lines_earlier_decisions(prompts, capsys):
    prompts("d", "", "b", "b", "j", "", "")
    assert review_lines(["HANNAH", "LAING", "MAU P"]) == ["HANNAH LAING", "MAU P"]
    after_join = capsys.readouterr().out.split("[1/2] HANNAH LAING")[1]
    assert "currently" not in after_join


def test_an_unknown_command_points_to_help(prompts, capsys):
    prompts("x", "?", "")
    assert review_lines(["Air"]) == ["Air"]
    out = capsys.readouterr().out
    assert "Unknown command 'x'. Type ? for help." in out
    assert out.count("keep line as one artist") == 2  # the help at the start, then for ?


# --- Step 2: the final list ----------------------------------------------------


def test_w_saves_the_list(prompts):
    prompts("", "w")  # an empty answer just asks again
    assert review_final(["Air"]) == ["Air"]


def test_a_adds_an_artist_and_notes_a_possible_duplicate(prompts, capsys):
    prompts("a", "air", "a", "  ", "w")
    assert review_final(["Air"]) == ["Air", "air"]  # the empty name adds nothing
    assert "Note: possible duplicate of 1. Air" in capsys.readouterr().out


def test_e_n_edits_artist_n(prompts):
    asked = prompts("e 2", "Justice", "w")
    assert review_final(["Air", "Justise"]) == ["Air", "Justice"]
    assert asked[1] == ("  Edit: ", "Justise")


def test_e_n_refuses_an_empty_edit(prompts, capsys):
    prompts("e 1", "", "w")
    assert review_final(["Air"]) == ["Air"]
    assert "Empty name; unchanged. Use r to remove an artist." in capsys.readouterr().out


def test_r_n_removes_artist_n(prompts, capsys):
    prompts("R 1", "w")  # commands ignore case
    assert review_final(["JUNK", "Air"]) == ["Air"]
    assert "  - JUNK" in capsys.readouterr().out


@pytest.mark.parametrize(
    "command, message",
    [
        ("r 3", "No artist number 3."),
        ("e 0", "No artist number 0."),
        ("r x", "Give the artist's number"),
        ("e", "Give the artist's number"),
    ],
)
def test_a_bad_artist_number_changes_nothing(prompts, capsys, command, message):
    prompts(command, "w")
    assert review_final(["Air", "Justice"]) == ["Air", "Justice"]
    assert message in capsys.readouterr().out


def test_w_refuses_an_empty_list(prompts, capsys):
    prompts("w", "a", "Air", "w")
    assert review_final([]) == ["Air"]
    assert "The list is empty. Add an artist, or q to quit." in capsys.readouterr().out


def test_q_then_n_keeps_reviewing(prompts):
    prompts("q", "n", "w")
    assert review_final(["Air"]) == ["Air"]


def test_q_then_y_quits_without_saving(prompts):
    prompts("q", "y")
    with pytest.raises(QuitReview):
        review_final(["Air"])


def test_an_unknown_final_command_points_to_help(prompts, capsys):
    prompts("z 1", "w")
    assert review_final(["Air"]) == ["Air"]
    assert "Unknown command 'z'. Type ? for help." in capsys.readouterr().out


# --- The whole review ----------------------------------------------------------


def test_run_review_goes_through_the_lines_then_the_final_list(prompts):
    prompts("d", "", "a", "Justice", "w")
    assert run_review(["JUNK", "Air"]) == ["Air", "Justice"]


def test_run_review_returns_none_when_you_quit(prompts):
    prompts("^C", "y")
    assert run_review(["Air"]) is None


def test_run_review_on_no_lines_starts_at_the_final_list(prompts):
    asked = prompts("a", "Air", "w")
    assert run_review([]) == ["Air"]
    assert asked[0] == ("> ", "")
