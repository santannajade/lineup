"""modules/ocr_score.py and score_ocr.py: scoring OCR settings on posters with known lineups."""

import pytest

import score_ocr
from modules.config import REPO_ROOT
from modules.errors import LineupError
from modules.ocr_score import PosterScore, find_posters, normalize, score_poster, score_text
from modules.poster_ocr import OcrSettings
from ocr_fixture import tesseract_installed

# Names the default settings read from each sample poster (make ocr-score),
# less 2 for noise between Tesseract versions. A drop below this means a change
# made OCR worse; a rise means these can go up.
MINIMUM_SCORES = {
    "chbp_2026": 17,
    "fresh_start_2027": 23,
    "hardla_2026": 40,
    "parameter_2026": 28,
}


def test_normalize_ignores_case_accents_and_punctuation():
    assert normalize("Nick León") == "nick leon"
    assert normalize("HAUTE & FREDDY") == "haute freddy"
    assert normalize("DJ_DAVE") == "dj dave"
    assert normalize("OMAR+") == "omar+"


def test_a_name_counts_only_as_whole_words_in_order():
    score = score_text("poster", "DJ SNAKE\nMAU P | TIGA", ["DJ SNAKE", "MAU P", "TIG", "SNAKE DJ"])
    assert score.found == ("DJ SNAKE", "MAU P")
    assert score.missed == ("TIG", "SNAKE DJ")
    assert score.total == 4


def test_a_name_split_across_lines_still_counts():
    # Lines are joined in reading order, like a name that wraps on the poster.
    assert score_text("poster", "BETWEEN\nFRIENDS", ["BETWEEN FRIENDS"]).found == (
        "BETWEEN FRIENDS",
    )


def test_find_posters_pairs_each_list_with_its_image(tmp_path):
    (tmp_path / "a.expected.txt").write_text("X\n")
    (tmp_path / "a.png").write_bytes(b"")
    (tmp_path / "b.expected.txt").write_text("Y\n")
    (tmp_path / "b.jpeg").write_bytes(b"")
    (tmp_path / "unscored.jpg").write_bytes(b"")
    assert find_posters(tmp_path) == [
        (tmp_path / "a.png", tmp_path / "a.expected.txt"),
        (tmp_path / "b.jpeg", tmp_path / "b.expected.txt"),
    ]


def test_a_list_without_an_image_is_an_error(tmp_path):
    (tmp_path / "a.expected.txt").write_text("X\n")
    with pytest.raises(LineupError, match="No image for"):
        find_posters(tmp_path)


def test_settings_become_tesseract_options():
    settings = OcrSettings(psm=6, options=("load_system_dawg=0", "thresholding_method=2"))
    assert settings.config() == "--psm 6 -c load_system_dawg=0 -c thresholding_method=2"


def test_the_script_passes_its_options_and_prints_the_total(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.expected.txt").write_text("X\nY\n")
    (tmp_path / "a.png").write_bytes(b"")
    seen = []

    def fake_score(image, expected, settings):
        seen.append(settings)
        return PosterScore("a", found=("X",), missed=("Y",))

    monkeypatch.setattr(score_ocr, "score_poster", fake_score)
    score_ocr.main(["--folder", str(tmp_path), "--psm", "6", "-c", "load_freq_dawg=0"])

    assert seen == [OcrSettings(psm=6, options=("load_freq_dawg=0",))]
    out = capsys.readouterr().out
    assert "--psm 6 -c load_freq_dawg=0" in out
    assert "Total" in out and "1 / 2" in out


def test_the_script_can_turn_the_colour_pass_off(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.expected.txt").write_text("X\n")
    (tmp_path / "a.png").write_bytes(b"")
    seen = []

    def fake_score(image, expected, settings):
        seen.append(settings)
        return PosterScore("a", found=("X",), missed=())

    monkeypatch.setattr(score_ocr, "score_poster", fake_score)
    score_ocr.main(["--folder", str(tmp_path), "--no-colour-pass"])

    assert [settings.colour_pass for settings in seen] == [False]
    assert "Colour pass: off" in capsys.readouterr().out


def test_the_script_rejects_a_psm_tesseract_doesnt_have(capsys):
    with pytest.raises(SystemExit) as exit_info:
        score_ocr.main(["--psm", "14"])
    assert exit_info.value.code == 2
    assert "--psm" in capsys.readouterr().err


def settings_the_script_scores_with(monkeypatch, argv: list[str]) -> list[OcrSettings]:
    used: list[OcrSettings] = []

    def fake_score(image, expected, settings):
        used.append(settings)
        return PosterScore(poster="poster", found=(), missed=())

    monkeypatch.setattr(score_ocr, "score_poster", fake_score)
    score_ocr.main(argv)
    return used


def test_with_no_options_the_script_scores_the_default_settings(monkeypatch):
    used = settings_the_script_scores_with(monkeypatch, [])
    assert used and all(settings == OcrSettings() for settings in used)


def test_a_c_option_replaces_the_default_options(monkeypatch):
    used = settings_the_script_scores_with(monkeypatch, ["-c", "load_system_dawg=0"])
    assert used and all(settings.options == ("load_system_dawg=0",) for settings in used)


def test_a_folder_without_lists_is_an_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as exit_info:
        score_ocr.main(["--folder", str(tmp_path)])
    assert exit_info.value.code == 1
    assert "No *.expected.txt lists" in capsys.readouterr().out


@pytest.mark.skipif(not tesseract_installed(), reason="Tesseract isn't installed")
@pytest.mark.parametrize("image, expected", find_posters(REPO_ROOT / "samples"))
def test_the_default_settings_keep_their_scores(image, expected):
    score = score_poster(image, expected, OcrSettings())
    assert len(score.found) >= MINIMUM_SCORES[score.poster], score.missed
