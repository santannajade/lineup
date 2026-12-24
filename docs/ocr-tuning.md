# OCR tuning

How lineup's OCR settings were chosen, what was tried and didn't help, and what's left to try.
Read this before changing how `ocr.py` reads a poster, so the same experiments aren't run again.

Today's default: Tesseract with `--psm 6 -c textord_min_xheight=5`, and each poster is read
twice, once as it is and once from its brightest colour channel. The read with more confident
words is kept. That scores **116 of 155** names on the sample posters, up from 72 with
Tesseract's own defaults. All scores below were measured with Tesseract 5.5.5 and its "fast"
English model in December 2026.

## The measurement loop

Settings are compared by numbers, not by eye.

- **Expected lists.** Each scored poster in `samples/` has a `<poster>.expected.txt`: one name a
  line, the names a person reads on the poster.
- **The score.** `make ocr-score` runs real Tesseract on every poster with a list and counts how
  many names appear in the OCR text. A name counts when its words appear whole and in order;
  case, accents and punctuation are ignored (`score_text` in `modules/ocr_score.py`). Which
  names come first doesn't matter. Junk lines and extra names aren't counted, so a good score
  means "the names are in there", not "the output is clean".
- **Noise.** Scores move by about 2 names between similar settings, so compare totals.
- **Trying a setting.** `uv run score_ocr.py --psm N -c name=value --missed`. Any `-c` replaces
  the default options, so repeat `-c textord_min_xheight=5` to keep it. `--no-colour-pass`
  scores the first read alone, and `--auto-crop` scores the opt-in crop fallback.
- **Regression floors.** `tests/test_ocr_score.py` (`MINIMUM_SCORES`) checks each poster with
  the default settings, at its score less 2. A change that makes OCR worse fails `make test`;
  one that makes it better can raise the floors.
- **The fixture.** A change to the defaults changes what the sample reads, so re-record
  `tests/fixtures/sample_ocr.json` with `make test UPDATE_FIXTURES=1` and review its diff. The
  scores don't measure how lines split, but the diff shows it.

### When to adopt a setting

A new default is adopted when the total goes up by 3 names or more, no poster loses more than
2, and the two clean posters (Fresh Start, Parameter) don't drop. One option family is tried at
a time, and each adopted setting is one commit: the new default, the re-recorded fixture, the
floors and the README.

The rule is a guide, not a gate. `--psm 6` broke it (Fresh Start lost names whose spaces went
missing, like `ELIBROWN`) and was adopted anyway, because the review step fixes merged words
and the gain on the busy posters was large.

## The sample posters

| Poster | Names | What makes it hard | Today |
|---|---|---|---|
| `fresh_start_2027` | 25 | Clean; the README's sample | 25 |
| `parameter_2026` | 31 | Clean, small text (about 12px) | 30 |
| `chbp_2026` (Capitol Hill Block Party) | 34 | Display fonts, red names on a dark background | 19 |
| `hardla_2026` (HARD Summer) | 65 | Busy art, many fonts and sizes | 42 |

All four are small images, about 400 to 740 pixels on a side.

## What was adopted

| Step | Setting | Capitol Hill | Fresh Start | HARD | Parameter | Total |
|---|---|---|---|---|---|---|
| Baseline | Tesseract's defaults (`--psm 3`) | 2 | 24 | 22 | 24 | 72 |
| Page segmentation | `--psm 6` | 15 | 22 | 29 | 30 | 96 |
| Small text | `--psm 6 -c textord_min_xheight=5` | 18 | 21 | 31 | 30 | 100 |
| Colour pass | also read the brightest channel, keep the more confident read | 19 | 25 | 42 | 30 | 116 |

- **`--psm 6`** treats the image as one block of text. Automatic layout (`--psm 3`) breaks a
  poster's art and text into regions and loses most of the names on busy posters.
- **`textord_min_xheight=5`.** Tesseract ignores text with an x-height under 10 pixels, treating
  it as noise. Lowering that to 5 nearly doubles the score on shrunk copies of the clean posters
  (38 → 71 of 168 names) and slightly helps the real ones. Going down to 3 adds nothing.
- **The colour pass.** Red text on a dark background has little contrast once Tesseract makes
  the image grey, so Capitol Hill's red names (DISCO LINES, PARCELS, MPH) vanished. The
  brightest channel, max(R, G, B) per pixel with autocontrast, keeps them bright. Neither image
  wins on every poster: the colour read loses names the original reads well. So both are read,
  and the one with more words at confidence 80 or more is kept. A tie keeps the original. Each
  pass takes about 0.1 s. The colour read alone scores 115; picking per poster scores 116 and
  loses nothing.

## Opt-in: the crop fallback

`make ocr IMAGE=poster.jpg AUTO_CROP=1` (or `--auto-crop`) also reads a few crops of the poster
and keeps the best read. It's off by default. Measured in December 2026:

| Setting | Capitol Hill | Fresh Start | HARD | Parameter | Total |
|---|---|---|---|---|---|
| Default | 19 | 25 | 42 | 30 | 116 |
| `--auto-crop` | 22 | 25 | 42 | 30 | 119 |

- **The views** (`CROP_VIEWS` in `modules/poster_ocr.py`): a border crop (4% off each side, 10%
  off the top and bottom), a side crop (12% off each side, full height, so a tall lineup isn't
  cut off), and, for a border crop at least 600px wide, the same crop enlarged towards 1200px
  wide (at most 2400px tall). Each view goes through the same two reads as the full poster (as
  it is, and the brightest channel).
- **The pick** (`crop_score`): confident characters squared over all characters, so a long,
  mostly readable read beats a tiny perfect one, and punctuation-only noise doesn't count. A
  crop replaces the full read only if it scores at least 5% higher. Word positions are mapped
  back to the full poster, so the review's split guess still works.
- **Why it's opt-in:** it gains 3 names, on one poster, for up to six more OCR passes (three
  views, each read twice). That's the adoption rule's minimum, and a gain this small and this
  narrow could be noise. A crop can also cut off names at the poster's edges.

## What was tried and rejected

| Option | Result | Why it's not used |
|---|---|---|
| `--psm 4` (one column of varying sizes) | 72, same as `--psm 3` | No gain |
| `--psm 11` (sparse text) | 60 | Breaks multi-word names apart |
| `-c load_system_dawg=0`, `-c load_freq_dawg=0` (no dictionary) | Same scores, alone or together | The fast LSTM model doesn't lean on the dictionaries here |
| `-c thresholding_method=1` (adaptive Otsu) | 81 at `--psm 6` | Loses names on the clean posters |
| `-c thresholding_method=2` (Sauvola) | 83 at `--psm 6` | Same; its settings weren't tuned since it didn't win |
| `-c invert_threshold=0` (never retry a line inverted) | 29 at `--psm 6` | Every light-on-dark poster drops to 0: the inverted retry is what reads them |
| `-c invert_threshold=0.9` | No change | No gain |
| `--dpi` / `-c user_defined_dpi` (70 or 300) | No change or worse | No gain |
| Upscaling the image (1.5× to 4×) | Uneven: Capitol Hill 2, 9, 19, 14, 11, 14 across factors at `--psm 3` | Only helps text under about 10px, which these posters don't have; the rest is Tesseract laying out the page differently at each size |
| Upscaling only when the text measures under 12px | Never triggered on the real posters | Unreliable where it matters: on tiny images the confident "text" is often artwork, which measures large |
| Grey, inverted, or our own threshold before Tesseract | Trades names between posters | No clear win |
| A single colour channel instead of the colour pass | Grey 92, red 79, green 78, blue 94, min(R, G, B) 77, saturation 2 | Each loses names somewhere; only max(R, G, B) helped, and it's now the colour pass |
| Mean word confidence to pick between reads | Picked the same reads | Fragile on very short reads, so the count of confident words is used |

## Deferred

These could help but are out of scope for now.

- **Other Tesseract models.** The installed model is the 4 MB "fast" LSTM one. `tessdata_best`
  (about 15 MB) is more accurate on unusual fonts, and the legacy engine (`--oem 0` or `2`)
  needs the standard model. Both add a download step to setup on every OS. The README's
  "Tesseract model" section says how to try one with `TESSDATA_PREFIX`, and `make ocr-score`
  can compare it.
- **Apple Vision as a second engine** (through `ocrmac`). macOS only, and lineup runs on Linux
  too.
- **The split guess with `--psm 6`'s word boxes.** Since `--psm 6`, the review's pre-filled
  split is wrong on a few Fresh Start lines: "B2B" reads as `ws`, `os` or `2s`, which
  `SEPARATOR_WORDS` in `modules/split_guess.py` doesn't know, and an oversized box (MORENO at
  36px beside NICO at 16px) throws off the gap rule. The names are still read; the operator
  edits the split.
- **Dropping junk lines.** About half the lines on the busy posters come from the artwork. A
  filter on low average confidence, or on lines with no letters, could remove them, but only if
  it loses no expected name. Until then, the review's `d` removes them.
- **Trying several settings and keeping the best read.** The colour pass does this for two
  images, and the opt-in crop fallback for a few crops; more settings (another `--psm`, a
  threshold) could be added to the same pick.
- **More posters.** `samples/` has four scored posters. A poster that fails in a new way, with a
  checked expected list, is the most useful next addition.

## Known gaps

- **What OCR still gets wrong** is left to the review step: merged words (`JIMLEGKACY`), misread
  letters (`GEU HAMA` for GELLI HAHA), stray marks stuck to names, names stacked on two lines
  (the review's `j` joins them), and junk lines from the art.
