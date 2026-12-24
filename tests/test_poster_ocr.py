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


def positioned_data(*words):
    data = tesseract_data(*words)
    count = len(words)
    data.update(left=[10] * count, top=[20] * count, width=[40] * count, height=[20] * count)
    return data


def test_crop_score_rewards_coverage_and_ignores_artwork_noise():
    assert poster_ocr.crop_score(tesseract_data(("!!!", 99))) == 0
    assert poster_ocr.crop_score(tesseract_data(("ALPHA", 99), ("BRAVO", 90))) == 10
    assert poster_ocr.crop_score(tesseract_data(("ALPHA", 99), ("noise", 10))) == 2.5


def test_auto_crop_keeps_full_read_on_tie(monkeypatch):
    calls = []
    original = positioned_data(("ALPHA", 99), ("BRAVO", 99))

    def read(image, settings):
        calls.append(image.size)
        return original

    monkeypatch.setattr(poster_ocr, "read_words", read)
    poster = read_poster(
        Image.new("RGB", (400, 500)), OcrSettings(auto_crop=True, colour_pass=False)
    )

    assert poster.view == "full poster"
    assert poster.data == original
    assert calls == [(400, 500), (368, 400), (304, 500)]


def test_auto_crop_recovers_text_and_remaps_coordinates(monkeypatch):
    image = Image.new("RGB", (400, 500))
    original = positioned_data(("noise", 10))
    crop_read = positioned_data(("ALPHA", 99), ("BRAVO", 99))

    def read(view, settings):
        return crop_read if view.size == (368, 400) else original

    monkeypatch.setattr(poster_ocr, "read_words", read)
    poster = read_poster(image, OcrSettings(auto_crop=True, colour_pass=False))

    assert poster.view == "border crop"
    assert poster.data["text"] == ["ALPHA", "BRAVO"]
    assert poster.data["left"] == [26, 26]
    assert poster.data["top"] == [70, 70]
    assert crop_read["left"] == [10, 10]  # original result was not mutated
    assert image.size == (400, 500)


def test_auto_crop_can_enlarge_moderate_resolutions(monkeypatch):
    calls = []
    original = positioned_data(("noise", 10))
    enlarged = positioned_data(("ALPHA", 99), ("BRAVO", 99))

    def read(view, settings):
        calls.append(view.size)
        return enlarged if view.width == 1200 else original

    monkeypatch.setattr(poster_ocr, "read_words", read)
    poster = read_poster(
        Image.new("RGB", (800, 1000)), OcrSettings(auto_crop=True, colour_pass=False)
    )

    assert poster.view == "enlarged border crop"
    assert len(calls) == 4
    assert poster.data["left"] == [38, 38]
    assert poster.data["top"] == [112, 112]
    assert poster.data["width"] == [25, 25]


def test_auto_crop_keeps_full_read_when_optional_views_time_out(monkeypatch):
    original = positioned_data(("ALPHA", 99))

    def read(view, settings):
        if view.size != (400, 500):
            raise RuntimeError("OCR timeout")
        return original

    monkeypatch.setattr(poster_ocr, "read_words", read)
    poster = read_poster(
        Image.new("RGB", (400, 500)), OcrSettings(auto_crop=True, colour_pass=False)
    )
    assert poster.data == original
    assert poster.view == "full poster"


def test_tiny_image_is_not_cropped(monkeypatch):
    calls = []

    def read(view, settings):
        calls.append(view.size)
        return positioned_data(("ALPHA", 99))

    monkeypatch.setattr(poster_ocr, "read_words", read)
    read_poster(Image.new("RGB", (30, 40)), OcrSettings(auto_crop=True, colour_pass=False))
    assert calls == [(30, 40)]
