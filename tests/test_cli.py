"""
Command-line smoke tests: each script runs as a separate process, the way make
runs it. Includes the one test that uses the real Tesseract.
"""

import os
import shutil
import subprocess
import sys

import pytest

from ocr_fixture import REPO_ROOT, SAMPLE_IMAGE, tesseract_installed

SAMPLE_LINEUP = REPO_ROOT / "samples" / "fresh_start_2027.txt"


def run(*command):
    """Run a command from the repo root with the test settings (see conftest.py)."""
    return subprocess.run(
        command,
        cwd=REPO_ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def squeeze(text):
    """Collapse runs of spaces: options make leaves out still leave their spaces."""
    return " ".join(text.split())


# playlist.py's script mode is covered by the subprocess dry run below.
@pytest.mark.parametrize("script", ["ocr.py", "review.py"])
def test_help(script):
    result = run(sys.executable, script, "--help")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("usage:")


@pytest.mark.parametrize("script", ["ocr.py", "review.py", "playlist.py"])
def test_no_arguments_is_a_usage_error(script):
    # main(argv=None) still reads the real command line.
    result = run(sys.executable, script)
    assert result.returncode == 2
    assert result.stderr.startswith("usage:")
    assert "the following arguments are required" in result.stderr


def test_resume_and_discard_cant_be_used_together():
    result = run(
        sys.executable,
        "playlist.py",
        "--playlist",
        "Test",
        "--lineup",
        str(SAMPLE_LINEUP),
        "--resume",
        "--discard",
    )
    assert result.returncode == 2
    assert "not allowed with argument --resume" in result.stderr


def test_dry_run_on_the_sample():
    result = run(
        sys.executable,
        "playlist.py",
        "--playlist",
        "Test",
        "--lineup",
        str(SAMPLE_LINEUP),
        "--dry-run",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "DRY RUN: nothing will be sent to Spotify" in result.stdout
    assert "Loaded 25 artists" in result.stdout
    assert "Track limit per artist: 3 (TRACK_LIMIT)" in result.stdout


@pytest.mark.skipif(shutil.which("make") is None, reason="make isn't installed")
def test_make_playlist_passes_every_option_through():
    # make -n prints the command without running it (so --resume and --discard can
    # both appear). TRACK_LIMIT and MARKET on the command line beat .env's values.
    result = run(
        "make",
        "-n",
        "playlist",
        "NAME=Test",
        "LINEUP=x.txt",
        "TRACK_LIMIT=7",
        "MARKET=GB",
        "SKIP_REMIXES=1",
        "PHOTO=poster.jpg",
        "DESCRIPTION=Fresh Start 2027",
        "DRY_RUN=1",
        "RESUME=1",
        "DISCARD=1",
    )
    assert result.returncode == 0, result.stderr
    # The description goes through the environment, so the shell never re-reads it.
    assert (
        'TRACK_LIMIT="7" MARKET="GB" SKIP_REMIXES="1" uv run playlist.py --playlist "Test" --lineup "x.txt" '
        '--photo "poster.jpg" --description "$DESCRIPTION" --dry-run --resume --discard'
        in squeeze(result.stdout)
    )


@pytest.mark.skipif(shutil.which("make") is None, reason="make isn't installed")
@pytest.mark.parametrize(
    "description, expected",
    [
        (
            "Fresh Start 2027: Day 1 & 2 (Beyoncé)",
            '"Fresh Start 2027: Day 1 & 2 (Beyoncé)" (DESCRIPTION',
        ),
        ('Fresh "Start"', "characters that aren't allowed: '\"'"),
        ("Run `echo hi`", "characters that aren't allowed: '`'"),
    ],
)
def test_make_playlist_delivers_the_description_as_typed(description, expected):
    # A dry run: no Spotify requests. Quotes reach the script intact (and are
    # refused there) instead of being dropped or run by the shell.
    result = run(
        "make",
        "playlist",
        "NAME=Test",
        "LINEUP=samples/small_lineup.txt",
        f"DESCRIPTION={description}",
        "DRY_RUN=1",
    )
    assert expected in result.stdout, result.stdout + result.stderr


# Names Tesseract reads reliably from the sample poster today. If an upgrade
# changes how one reads, that's a signal for OCR tuning, not necessarily a bug:
# re-record the fixture (make test UPDATE_FIXTURES=1) and update this list.
KNOWN_NAMES = ["AIDEN", "EVISSIMAX", "NICO MORENO", "ONLYNUMBERS", "SARA LANDRY", "UEBERREST"]


@pytest.mark.skipif(not tesseract_installed(), reason="Tesseract isn't installed")
def test_real_ocr_on_the_sample(tmp_path):
    output = tmp_path / "lineup.txt"
    result = run(
        sys.executable, "ocr.py", str(SAMPLE_IMAGE), "--no-review", "--output", str(output)
    )

    assert result.returncode == 0, result.stdout + result.stderr
    text = output.read_text()
    for name in KNOWN_NAMES:
        assert name in text
