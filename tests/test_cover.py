"""modules/cover.py: turning --photo into a Spotify playlist cover (prepare_cover)."""

import base64
import io
import os

import pytest
from PIL import Image

from modules.cover import COVER_MAX_BYTES, COVER_START_SIZE, prepare_cover
from modules.estimate import request_estimate
from ocr_fixture import SAMPLE_IMAGE


def decode(cover):
    return Image.open(io.BytesIO(base64.b64decode(cover)))


def test_the_sample_poster_becomes_a_small_jpeg():
    cover = prepare_cover(SAMPLE_IMAGE)
    assert len(cover) <= COVER_MAX_BYTES
    image = decode(cover)
    assert image.format == "JPEG"
    assert max(image.size) <= COVER_START_SIZE


def test_a_large_detailed_image_is_shrunk_under_the_limit(tmp_path):
    # Random noise barely compresses, so a big noisy image needs shrinking.
    path = tmp_path / "noise.png"
    Image.frombytes("RGB", (1500, 1500), os.urandom(1500 * 1500 * 3)).save(path)

    cover = prepare_cover(path)

    assert len(cover) <= COVER_MAX_BYTES
    assert max(decode(cover).size) < COVER_START_SIZE


def test_a_transparent_png_is_converted(tmp_path):
    path = tmp_path / "logo.png"
    Image.new("RGBA", (200, 100), (255, 0, 0, 128)).save(path)
    image = decode(prepare_cover(path))
    assert image.mode == "RGB"
    assert image.size == (200, 100)  # small images aren't enlarged


def test_a_missing_photo(tmp_path):
    with pytest.raises(ValueError, match="photo not found"):
        prepare_cover(tmp_path / "nope.jpg")


def test_a_file_that_isnt_an_image(tmp_path):
    path = tmp_path / "notes.jpg"
    path.write_text("not an image")
    with pytest.raises(ValueError, match="could not be read as an image"):
        prepare_cover(path)


def test_request_estimate_counts_the_cover_as_one_more_at_most():
    assert request_estimate(2, 3, cover=True) == (9, 15)
