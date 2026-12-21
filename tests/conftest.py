"""
Shared test setup. pytest loads this file automatically (like a Jest setupFiles
entry), and fixtures defined here are available to every test by name.
"""

import pytest

# Every setting playlist.py reads, set explicitly for each test. Loading .env
# is also switched off (see isolated_env), so your real .env is never read.
TEST_ENV = {
    "SPOTIFY_CLIENT_ID": "test-client-id",
    "SPOTIFY_REDIRECT_URI": "http://127.0.0.1:8888",
    "TRACK_LIMIT": "3",
    "SPOTIFY_REQUEST_INTERVAL_SECONDS": "0",  # no pacing: tests run instantly
    "KEEP_AWAKE": "0",  # never start caffeinate
}


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """
    Runs for every test (autouse). Sets the test settings, switches off
    loading .env, and points the Spotify login cache at a temporary folder so
    your real login is never read or written. monkeypatch undoes all of this
    after each test.
    """
    monkeypatch.setattr("playlist.load_dotenv", lambda *args, **kwargs: None)
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SPOTIFY_CACHE_PATH", str(tmp_path / "spotify-cache"))
    return tmp_path
