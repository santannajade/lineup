"""modules/poster_ocr.py: the colour pass (brightest_channel, read_poster)."""

from PIL import Image

from modules import poster_ocr
from modules.poster_ocr import OcrSettings, brightest_channel, read_poster

NAVY = (20, 25, 60)
RED = (220, 40, 40)


def tesseract_data(*words):
    """image_to_data's dict-of-lists from (text, confidence) pairs."""
    return {"text": [w[0] for w in words], "conf": [w[1] for w in words]}


def test_red_on_navy_is_dark_in_grey_but_bright_in_the_brightest_channel():
    image = Image.new("RGB", (2, 1), NAVY)
    image.putpixel((1, 0), RED)

    grey = image.convert("L")
    bright = brightest_channel(image)

    # What Tesseract sees by default: the red comes out darker than mid-grey.
    assert grey.getpixel((1, 0)) < 128
    # Here the red is as bright as it gets and the background as dark.
    assert bright.getpixel((1, 0)) == 255
    assert bright.getpixel((0, 0)) == 0


def fake_reads(monkeypatch, original, colour):
    """read_words returns `original` for the image as it is, `colour` for the colour pass."""
    images = []

    def read_words(image, settings):
        images.append(image.mode)
        return original if image.mode == "RGB" else colour

    monkeypatch.setattr(poster_ocr, "read_words", read_words)
    return images


def test_the_read_with_more_confident_words_is_kept(monkeypatch):
    original = tesseract_data(("MUNA", 95), ("x7", 30))
    colour = tesseract_data(("MUNA", 92), ("DISCO", 88), ("LINES", 85))
    fake_reads(monkeypatch, original, colour)

    poster = read_poster(Image.new("RGB", (4, 4)), OcrSettings())

    assert poster.colour is True
    assert poster.data == colour


def test_a_tie_keeps_the_image_as_it_is(monkeypatch):
    original = tesseract_data(("MUNA", 95), ("", -1))
    colour = tesseract_data(("MUMA", 81), ("", 99))  # blank words don't count
    fake_reads(monkeypatch, original, colour)

    poster = read_poster(Image.new("RGB", (4, 4)), OcrSettings())

    assert poster.colour is False
    assert poster.data == original


def test_without_the_colour_pass_tesseract_runs_once(monkeypatch):
    original = tesseract_data(("MUNA", 95))
    images = fake_reads(monkeypatch, original, tesseract_data(("A", 99), ("B", 99)))

    poster = read_poster(Image.new("RGB", (4, 4)), OcrSettings(colour_pass=False))

    assert poster == poster_ocr.PosterRead(original, colour=False)
    assert images == ["RGB"]
