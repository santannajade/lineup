"""
Shared test setup. pytest loads this file automatically (like a Jest setupFiles
entry), and fixtures defined here are available to every test by name.
"""

import os
from pathlib import Path

import pytest

from fake_spotify import LINEUP
from modules import review_flow, terminal
from modules.run_state import RunInputs
from ocr_fixture import SAMPLE_OCR, record_sample_ocr, tesseract_installed

# Every setting playlist.py reads, set explicitly for each test. Loading .env
# is also switched off (see isolated_env), so your real .env is never read.
TEST_ENV = {
    "SPOTIFY_CLIENT_ID": "test-client-id",
    "SPOTIFY_REDIRECT_URI": "http://127.0.0.1:8888",
    "TRACK_LIMIT": "3",
    "MARKET": "US",
    "SPOTIFY_REQUEST_INTERVAL_SECONDS": "0",  # no pacing: tests run instantly
    "KEEP_AWAKE": "0",  # never start caffeinate
    "SKIP_REMIXES": "0",
}


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """
    Runs for every test (autouse). Sets the test settings, switches off
    loading .env, and points the Spotify login cache at a temporary folder so
    your real login is never read or written. monkeypatch undoes all of this
    after each test.
    """
    monkeypatch.setattr("modules.config.load_dotenv", lambda *args, **kwargs: None)
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SPOTIFY_CACHE_PATH", str(tmp_path / "spotify-cache"))
    return tmp_path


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

        # The review's prompts and the overwrite question share the script.
        monkeypatch.setattr(review_flow, "toolkit_prompt", fake_prompt)
        monkeypatch.setattr(terminal, "toolkit_prompt", fake_prompt)
        return asked

    return script


@pytest.fixture
def run_inputs():
    """Saved inputs for a run of the test lineup, for tests that build a RunState."""
    return RunInputs(
        lineup_file="lineup.txt",
        lineup_file_resolved="/runs/lineup.txt",
        lineup=list(LINEUP),
        playlist_name="Test PL",
        description="Generated from lineup.txt",
        track_limit_per_artist=3,
        market="US",
    )


@pytest.fixture
def saved_before_run_inputs():
    """
    A state file saved by the code before RunInputs existed (an interrupted
    run of the test lineup, Ctrl-C at request 8). Saved runs like it must keep
    loading. Its lineup paths are placeholders.
    """
    return Path(__file__).parent / "fixtures" / "state_before_run_inputs.json"


def pytest_sessionstart(session):
    """
    `make test UPDATE_FIXTURES=1` (like `jest -u`): re-record the fixtures
    from the real tools before the tests run, so the run checks the new ones.
    Review the change with `git diff`.
    """
    if os.environ.get("UPDATE_FIXTURES") != "1":
        return
    if not tesseract_installed():
        pytest.exit(
            "UPDATE_FIXTURES=1 needs Tesseract to record the OCR fixture, and it "
            "isn't installed. Run `make install` first.",
            returncode=1,
        )
    record_sample_ocr()
    print(
        f"\nRe-recorded {SAMPLE_OCR.relative_to(SAMPLE_OCR.parents[2])}; review it with git diff."
    )
