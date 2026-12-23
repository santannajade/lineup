"""
FakeSpotify against the installed spotipy: every method the fake offers exists on
spotipy.Spotify, with parameter names the real method accepts. Without a compiler,
this is what notices a spotipy upgrade renaming a parameter our code passes.
"""

import inspect

import pytest
import spotipy

from fake_spotify import FakeSpotify

FAKE_METHODS = [
    name
    for name, member in inspect.getmembers(FakeSpotify, inspect.isfunction)
    if not name.startswith("_")
]


def parameters(function):
    return set(inspect.signature(function).parameters) - {"self"}


def test_the_fake_has_methods_to_check():
    assert "search" in FAKE_METHODS and "playlist_add_items" in FAKE_METHODS


@pytest.mark.parametrize("name", FAKE_METHODS)
def test_each_fake_method_matches_spotipy(name):
    real = getattr(spotipy.Spotify, name, None)
    assert real is not None, f"spotipy.Spotify has no {name}()"
    unknown = parameters(getattr(FakeSpotify, name)) - parameters(real)
    assert not unknown, f"spotipy's {name}() has no parameter {', '.join(sorted(unknown))}"
