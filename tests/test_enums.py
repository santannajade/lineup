"""modules/enums.py: the enums shared across modules."""

import json

import pytest

from modules.enums import ArtistResult


@pytest.mark.parametrize(
    "result, matched",
    [
        (ArtistResult.EXACT, True),
        (ArtistResult.PICKED, True),
        (ArtistResult.SKIPPED, False),
        (ArtistResult.NOT_FOUND, False),
        (ArtistResult.ERROR, False),
    ],
)
def test_only_exact_and_picked_count_as_matched(result, matched):
    assert result.is_matched is matched


def test_a_result_saves_as_its_plain_string():
    assert json.dumps({"result": ArtistResult.EXACT}) == '{"result": "exact"}'
    assert ArtistResult("exact") is ArtistResult.EXACT
