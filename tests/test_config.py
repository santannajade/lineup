"""playlist.py: reading and checking settings (load_config)."""

import pytest

import playlist


def test_settings_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("TRACK_LIMIT", "5")
    monkeypatch.setenv("SPOTIFY_REQUEST_INTERVAL_SECONDS", "2.5")
    monkeypatch.setenv("KEEP_AWAKE", "1")

    config = playlist.load_config()

    assert config.track_limit_per_artist == 5
    assert config.request_interval_seconds == 2.5
    assert config.keep_awake is True


def test_defaults_when_settings_are_unset(monkeypatch):
    for key in ("SPOTIFY_REDIRECT_URI", "SPOTIFY_CACHE_PATH", "TRACK_LIMIT",
                "SPOTIFY_REQUEST_INTERVAL_SECONDS", "KEEP_AWAKE"):
        monkeypatch.delenv(key)

    config = playlist.load_config()

    assert config.redirect_uri == "http://127.0.0.1:8888"
    assert config.cache_path == playlist.SCRIPT_DIR / ".cache"
    assert config.track_limit_per_artist == 3
    assert config.request_interval_seconds == 30
    assert config.keep_awake is True


def test_relative_cache_path_resolves_from_the_repo_root(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CACHE_PATH", "logins/spotify")
    assert playlist.load_config().cache_path == playlist.SCRIPT_DIR / "logins/spotify"


def exits_with_error(capsys):
    """Run load_config, expect exit code 1, and return what it printed."""
    with pytest.raises(SystemExit) as exit_info:
        playlist.load_config()
    assert exit_info.value.code == playlist.EXIT_ERROR
    return capsys.readouterr().out


@pytest.mark.parametrize("value", ["0", "-1", "abc", "2.5", ""])
def test_track_limit_must_be_a_positive_whole_number(monkeypatch, capsys, value):
    monkeypatch.setenv("TRACK_LIMIT", value)
    assert "TRACK_LIMIT must be a positive whole number" in exits_with_error(capsys)


@pytest.mark.parametrize("value", ["-1", "abc", "inf", "nan"])
def test_request_interval_must_be_zero_or_more_seconds(monkeypatch, capsys, value):
    monkeypatch.setenv("SPOTIFY_REQUEST_INTERVAL_SECONDS", value)
    assert "SPOTIFY_REQUEST_INTERVAL_SECONDS must be" in exits_with_error(capsys)


@pytest.mark.parametrize("value", ["2", "yes", "true"])
def test_keep_awake_must_be_0_or_1(monkeypatch, capsys, value):
    monkeypatch.setenv("KEEP_AWAKE", value)
    assert "KEEP_AWAKE must be 1 (on) or 0 (off)" in exits_with_error(capsys)


@pytest.mark.parametrize("value", ["SPOTIFY_CLIENT_ID", ""])
def test_client_id_is_required_for_a_real_run(monkeypatch, capsys, value):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", value)
    assert "SPOTIFY_CLIENT_ID is not set" in exits_with_error(capsys)


def test_dry_run_allows_the_placeholder_client_id(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_ID")
    config = playlist.load_config(require_client_id=False)
    assert not playlist.client_id_is_set(config.client_id)
