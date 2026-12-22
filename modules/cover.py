"""Turning --photo into the image Spotify wants for a playlist cover."""

import base64
import io
from pathlib import Path

from PIL import Image, UnidentifiedImageError

# Spotify's limit for a playlist cover: a Base64-encoded JPEG of at most 256 KB.
COVER_MAX_BYTES = 256 * 1000

# Covers show at up to 640px; start a bit larger and shrink until it fits.
COVER_START_SIZE = 1000


def prepare_cover(path: str | Path) -> str:
    """
    Turn an image file into the Base64 JPEG text Spotify wants for a playlist
    cover, shrinking it until it's under COVER_MAX_BYTES. Raises ValueError
    with a readable message if the file can't be used.
    """

    try:
        with Image.open(path) as opened:
            image = opened.convert("RGB")
    except FileNotFoundError:
        raise ValueError(f"photo not found: {path}") from None
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError(f"{path} could not be read as an image ({e})") from None

    image.thumbnail((COVER_START_SIZE, COVER_START_SIZE))
    while True:
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=85)
        encoded = base64.b64encode(buffer.getvalue())
        if len(encoded) <= COVER_MAX_BYTES:
            return encoded.decode("ascii")
        if min(image.size) <= 64:
            raise ValueError(f"{path} can't be shrunk under Spotify's 256 KB cover limit")
        image = image.resize((int(image.width * 0.8), int(image.height * 0.8)))
