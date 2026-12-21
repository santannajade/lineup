"""Checks that the test setup itself works: the scripts import, and the
environment is isolated from your real .env."""

import importlib
import os

import pytest


@pytest.mark.parametrize(
    "module", ["ocr", "review", "playlist", "run_state", "split_guess"]
)
def test_module_imports(module):
    importlib.import_module(module)


def test_settings_come_from_the_tests_not_dotenv():
    import playlist

    config = playlist.load_config()

    assert config.client_id == "test-client-id"
    assert config.request_interval_seconds == 0
    assert config.track_limit_per_artist == 3
    assert "spotify-cache" in str(config.cache_path)
    assert config.keep_awake is False
