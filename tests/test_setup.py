"""Checks that the test setup itself works: the scripts import, and the
environment is isolated from your real .env."""

import importlib
import os

import pytest


@pytest.mark.parametrize(
    "module",
    [
        "ocr", "review", "playlist", "modules.config", "modules.cover", "modules.enums", "modules.errors",
        "modules.estimate", "modules.lineup_file", "modules.playlist_run", "modules.review_flow",
        "modules.run_state", "modules.spotify_client", "modules.split_guess", "modules.terminal",
    ],
)
def test_module_imports(module):
    importlib.import_module(module)


def test_settings_come_from_the_tests_not_dotenv():
    from modules.config import load_config

    config = load_config()

    assert config.client_id == "test-client-id"
    assert config.request_interval_seconds == 0
    assert config.track_limit_per_artist == 3
    assert "spotify-cache" in str(config.cache_path)
    assert config.keep_awake is False
