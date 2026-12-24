"""modules/config.py: reading and checking settings (load_config)."""

import pytest

from modules.config import REPO_ROOT, client_id_is_set, load_config
from modules.errors import EXIT_ERROR, LineupError


def test_settings_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("TRACK_LIMIT", "5")
    monkeypatch.setenv("SPOTIFY_REQUEST_INTERVAL_SECONDS", "2.5")
    monkeypatch.setenv("KEEP_AWAKE", "1")
    monkeypatch.setenv("MARKET", " gb ")
    monkeypatch.setenv("SKIP_REMIXES", "1")

    config = load_config()

    assert config.track_limit_per_artist == 5
    assert config.request_interval_seconds == 2.5
    assert config.keep_awake is True
    assert config.market == "GB"
    assert config.skip_remixes is True


def test_defaults_when_settings_are_unset(monkeypatch):
    for key in (
        "SPOTIFY_REDIRECT_URI",
        "SPOTIFY_CACHE_PATH",
        "TRACK_LIMIT",
        "SPOTIFY_REQUEST_INTERVAL_SECONDS",
        "KEEP_AWAKE",
        "MARKET",
        "SKIP_REMIXES",
    ):
        monkeypatch.delenv(key)

    config = load_config()

    assert config.redirect_uri == "http://127.0.0.1:8888"
    assert config.cache_path == REPO_ROOT / ".cache"
    assert config.track_limit_per_artist == 3
    assert config.request_interval_seconds == 30
    assert config.keep_awake is True
    assert config.market == "US"
    assert config.skip_remixes is False


def test_the_tests_never_read_your_env_or_login(tmp_path):
    # conftest's settings replace .env, and the login cache is in the test's own folder.
    config = load_config()
    assert config.client_id == "test-client-id"
    assert config.cache_path == tmp_path / "spotify-cache"


def test_repo_root_is_the_folder_with_the_makefile():
    # modules/config.py is one level down; .env, .cache and .runs live at the root.
    assert (REPO_ROOT / "Makefile").exists()


def test_relative_cache_path_resolves_from_the_repo_root(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CACHE_PATH", "logins/spotify")
    assert load_config().cache_path == REPO_ROOT / "logins/spotify"


def config_error():
    """Run load_config, expect a LineupError with exit code 1, and return its message."""
    with pytest.raises(LineupError) as error_info:
        load_config()
    assert error_info.value.exit_code == EXIT_ERROR
    return error_info.value.message


@pytest.mark.parametrize("value", ["0", "-1", "abc", "2.5", ""])
def test_track_limit_must_be_a_positive_whole_number(monkeypatch, value):
    monkeypatch.setenv("TRACK_LIMIT", value)
    assert "TRACK_LIMIT must be a positive whole number" in config_error()


@pytest.mark.parametrize("value", ["-1", "abc", "inf", "nan"])
def test_request_interval_must_be_zero_or_more_seconds(monkeypatch, value):
    monkeypatch.setenv("SPOTIFY_REQUEST_INTERVAL_SECONDS", value)
    assert "SPOTIFY_REQUEST_INTERVAL_SECONDS must be" in config_error()


@pytest.mark.parametrize("value", ["2", "yes", "true"])
def test_keep_awake_must_be_0_or_1(monkeypatch, value):
    monkeypatch.setenv("KEEP_AWAKE", value)
    assert "KEEP_AWAKE must be 1 (on) or 0 (off)" in config_error()


@pytest.mark.parametrize("value", ["2", "yes", "true"])
def test_skip_remixes_must_be_0_or_1(monkeypatch, value):
    monkeypatch.setenv("SKIP_REMIXES", value)
    assert "SKIP_REMIXES must be 1 (skip remixes) or 0 (keep them)" in config_error()


@pytest.mark.parametrize("value", ["USA", "U", "1", "U$", "", " ", "ÜS"])
def test_market_must_be_a_two_letter_country_code(monkeypatch, value):
    monkeypatch.setenv("MARKET", value)
    assert "MARKET must be a two-letter country code" in config_error()


@pytest.mark.parametrize("value", ["SPOTIFY_CLIENT_ID", ""])
def test_client_id_is_required_for_a_real_run(monkeypatch, value):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", value)
    assert "SPOTIFY_CLIENT_ID is not set" in config_error()


def test_dry_run_allows_the_placeholder_client_id(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_ID")
    config = load_config(require_client_id=False)
    assert not client_id_is_set(config.client_id)
