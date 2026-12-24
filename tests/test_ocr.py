"""
ocr.py with Tesseract mocked: `pytesseract.image_to_data` is swapped for a fake
that returns the recorded output for the sample poster
(tests/fixtures/sample_ocr.json), so these run the same everywhere, with or
without Tesseract. They test our code around OCR, not OCR accuracy.
"""

import pytesseract
import pytest

import ocr
from modules.split_guess import guess_names
from ocr_fixture import SAMPLE_IMAGE, load_sample_ocr

SAMPLE_LINE_COUNT = len(ocr.group_lines(load_sample_ocr()))


@pytest.fixture
def fake_tesseract(monkeypatch):
    """Replace Tesseract with the recorded sample output. Returns the calls made."""
    calls = []

    def image_to_data(image, **kwargs):
        calls.append(kwargs)
        return load_sample_ocr()

    monkeypatch.setattr(ocr.pytesseract, "image_to_data", image_to_data)
    return calls


def tesseract_raises(monkeypatch, error):
    def image_to_data(image, **kwargs):
        raise error

    monkeypatch.setattr(ocr.pytesseract, "image_to_data", image_to_data)


@pytest.fixture
def run_ocr(capsys):
    """Run ocr.main() with the given arguments; return (exit code, printed output)."""

    def run(*argv):
        code = 0
        try:
            ocr.main([str(arg) for arg in argv])
        except SystemExit as exit_info:
            code = exit_info.code or 0
        return code, capsys.readouterr().out

    return run


@pytest.fixture
def output(tmp_path):
    return tmp_path / "lineup.txt"


# --- Saving the lines ---------------------------------------------------------


def test_no_review_saves_the_raw_lines(fake_tesseract, run_ocr, output):
    code, out = run_ocr(SAMPLE_IMAGE, "--no-review", "--output", output)

    assert code == 0, out
    lines = output.read_text().splitlines()
    assert len(lines) == SAMPLE_LINE_COUNT
    assert "KLOUD KRUELTY MADGRRL" in lines
    assert f"Saved {SAMPLE_LINE_COUNT} raw OCR lines (not reviewed)" in out
    assert f'Next: make playlist NAME="..." LINEUP={output}' in out


def test_without_a_terminal_the_review_is_skipped(fake_tesseract, run_ocr, output, monkeypatch):
    monkeypatch.setattr(ocr, "is_interactive", lambda: False)
    code, out = run_ocr(SAMPLE_IMAGE, "--output", output)

    assert code == 0, out
    assert "no interactive terminal, so the review was skipped" in out
    assert len(output.read_text().splitlines()) == SAMPLE_LINE_COUNT


def test_the_reviewed_artists_are_saved(fake_tesseract, run_ocr, output, monkeypatch):
    monkeypatch.setattr(ocr, "is_interactive", lambda: True)
    reviewed = {}

    def run_review(lines, line_words):
        reviewed["lines"] = lines
        return ["AIDEN", "EVISSIMAX"]

    monkeypatch.setattr(ocr, "run_review", run_review)
    code, out = run_ocr(SAMPLE_IMAGE, "--output", output)

    assert code == 0, out
    assert len(reviewed["lines"]) == SAMPLE_LINE_COUNT
    assert output.read_text() == "AIDEN\nEVISSIMAX\n"
    assert "Saved 2 artists" in out


def test_quitting_the_review_saves_nothing(fake_tesseract, run_ocr, output, monkeypatch):
    monkeypatch.setattr(ocr, "is_interactive", lambda: True)
    monkeypatch.setattr(ocr, "run_review", lambda lines, line_words: None)
    code, out = run_ocr(SAMPLE_IMAGE, "--output", output)

    assert code == 0, out
    assert "Nothing saved." in out
    assert not output.exists()


def test_default_output_is_next_to_the_image(fake_tesseract, run_ocr, tmp_path):
    image = tmp_path / "poster.jpg"
    image.write_bytes(SAMPLE_IMAGE.read_bytes())
    code, out = run_ocr(image, "--no-review")
    assert code == 0, out
    assert (tmp_path / "poster.txt").exists()


def test_existing_output_is_not_overwritten_without_a_terminal(fake_tesseract, run_ocr, output):
    output.write_text("keep me\n")
    code, out = run_ocr(SAMPLE_IMAGE, "--no-review", "--output", output)

    assert code == 1, out
    assert "already exists" in out
    assert output.read_text() == "keep me\n"
    assert fake_tesseract == []  # checked before any OCR work


# --- Options ------------------------------------------------------------------


def test_lang_is_passed_to_tesseract(fake_tesseract, run_ocr, output):
    run_ocr(SAMPLE_IMAGE, "--no-review", "--output", output, "--lang", "deu")
    assert fake_tesseract[0]["lang"] == "deu"


def test_confidence_prints_word_scores(fake_tesseract, run_ocr, output):
    code, out = run_ocr(SAMPLE_IMAGE, "--no-review", "--output", output, "--confidence")
    assert code == 0, out
    assert "WORD-LEVEL OCR CONFIDENCE" in out
    assert "EVISSIMAX" in out and "Confidence:" in out


def test_tesseract_path_option_sets_the_binary(fake_tesseract, run_ocr, output, monkeypatch):
    monkeypatch.setattr(pytesseract.pytesseract, "tesseract_cmd", "tesseract")
    run_ocr(SAMPLE_IMAGE, "--no-review", "--output", output, "--tesseract", "/opt/x/tesseract")
    assert pytesseract.pytesseract.tesseract_cmd == "/opt/x/tesseract"


# --- Errors -------------------------------------------------------------------


def test_missing_image(run_ocr, tmp_path):
    code, out = run_ocr(tmp_path / "nope.jpg")
    assert code == 1
    assert "Image not found" in out


def test_a_folder_is_not_an_image(run_ocr, tmp_path):
    code, out = run_ocr(tmp_path)
    assert code == 1
    assert "Not a file" in out


def test_a_file_that_isnt_an_image(run_ocr, tmp_path, output):
    text = tmp_path / "notes.jpg"
    text.write_text("not an image")
    code, out = run_ocr(text, "--output", output)
    assert code == 1
    assert "could not be identified as an image" in out


def test_tesseract_not_installed(run_ocr, monkeypatch, output):
    tesseract_raises(monkeypatch, pytesseract.TesseractNotFoundError())
    code, out = run_ocr(SAMPLE_IMAGE, "--output", output)
    assert code == 1
    assert "Tesseract executable not found" in out
    assert not output.exists()


def test_tesseract_timeout(run_ocr, monkeypatch, output):
    tesseract_raises(monkeypatch, RuntimeError("Tesseract process timeout"))
    code, out = run_ocr(SAMPLE_IMAGE, "--output", output)
    assert code == 1
    assert "OCR processing error: Tesseract process timeout" in out


def test_an_unexpected_error_propagates_with_its_traceback(run_ocr, monkeypatch, capsys, output):
    tesseract_raises(monkeypatch, ValueError("boom"))
    with pytest.raises(ValueError, match="boom"):
        run_ocr(SAMPLE_IMAGE, "--output", output)
    assert "Unexpected error" not in capsys.readouterr().out
    assert not output.exists()


# --- The split guess on real positions ----------------------------------------


@pytest.mark.parametrize(
    "line, names",
    [
        ("SAMUEL MORIERO SARA LANDRY", ["SAMUEL MORIERO", "SARA LANDRY"]),
        ("KLOUD KRUELTY MADGRRL", ["KLOUD", "KRUELTY", "MADGRRL"]),
        ("ONLYNUMBERS RESTRICTED", ["ONLYNUMBERS", "RESTRICTED"]),
    ],
)
def test_split_guess_on_recorded_lines(line, names):
    # Word gaps from the real poster decide where one name ends.
    by_text = {
        " ".join(w.text for w in words): words for words in ocr.group_lines(load_sample_ocr())
    }
    assert guess_names(by_text[line]) == names


def test_auto_crop_is_opt_in_and_prints_selected_view(fake_tesseract, run_ocr, output):
    code, out = run_ocr(SAMPLE_IMAGE, "--auto-crop", "--no-review", "--output", output)
    assert code == 0, out
    assert "(full poster)" in out
    assert len(fake_tesseract) > 2
    assert len(output.read_text().splitlines()) == SAMPLE_LINE_COUNT
