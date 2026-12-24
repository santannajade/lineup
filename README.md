# lineup

Turn a festival poster into a Spotify playlist of the lineup's newest singles.

1. **OCR:** read the artist names off a poster image with Tesseract.
2. **Review:** walk through the extracted lines and fix them up (split, edit, delete), producing
   a lineup file with one artist per line.
3. **Playlist:** look up each artist on Spotify and add tracks from their newest singles to a
   playlist.

## Before you start

- **A full lineup takes hours.** lineup sends one Spotify request every 30 seconds, so Spotify
  doesn't lock it out (see [Long runs](#long-runs)). Try `samples/small_lineup.txt` first: three
  artists, about 5 to 10 minutes.
- **You need your own Spotify app.** It's free, takes a few minutes in Spotify's Developer
  Dashboard (setup step 3), and needs no client secret.
- **New playlists are public.** Spotify ignores an app's request for a private one; you can
  make it private in the Spotify app afterwards.
- **What stays on your machine:** `.env` (your settings and client ID), `.cache` (your Spotify
  login; treat it like a password) and `.runs/` (the progress of interrupted runs). All three
  are gitignored. `make clean` deletes the login and the saved runs.

## Prerequisites

- macOS or Linux. On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/install)
  and follow the Linux steps.
- `make` and `git`:
  - macOS: Xcode Command Line Tools, `xcode-select --install`
  - Debian or Ubuntu: `sudo apt install make git`
- [Tesseract](https://github.com/tesseract-ocr/tesseract) and [uv](https://docs.astral.sh/uv/):
  - macOS: install [Homebrew](https://brew.sh), and `make install` installs both
  - Debian or Ubuntu: `sudo apt install tesseract-ocr`, then uv with
    `curl -LsSf https://astral.sh/uv/install.sh | sh`
  - Other systems: Tesseract from your package manager, and uv from its
    [install page](https://docs.astral.sh/uv/getting-started/installation/)
- A Spotify account

You don't need Python installed: uv downloads the version pinned in `.python-version`.

## Setup

1. Clone the repo and go into it:

   ```bash
   git clone https://github.com/santannajade/lineup.git
   cd lineup
   ```

2. Install the Python packages and create `.env` (on macOS this also installs Tesseract and
   uv with Homebrew; elsewhere it checks they're installed):

   ```bash
   make install
   ```

3. Create a Spotify app in the [Developer Dashboard](https://developer.spotify.com/dashboard).
   Under **Redirect URIs**, add the value of `SPOTIFY_REDIRECT_URI` from `.env` exactly as it
   appears there (default `http://127.0.0.1:8888`). Copy the app's **Client ID**.

4. Edit `.env` and set `SPOTIFY_CLIENT_ID` to that client ID.

5. Smoke test the OCR step on the sample poster:

   ```bash
   make ocr IMAGE=samples/fresh_start_2027.jpg LINEUP=test_lineup.txt
   ```

   Press `f` then `w` to accept the lines as they are and save, then delete `test_lineup.txt`.

6. Check the playlist step without signing in or sending anything to Spotify:

   ```bash
   make playlist NAME="Test" LINEUP=samples/fresh_start_2027.txt DRY_RUN=1
   ```

Run `make` targets from the repo root, or from anywhere with `make -C path/to/lineup ...`.
`make help` lists them all.

## Usage

### 1. Read a poster

```bash
make ocr IMAGE=poster.jpg [LINEUP=lineup.txt]
```

Saves the lineup next to the image as `poster.txt` unless you pass `LINEUP`. The review step starts
right after the OCR.

For posters with busy borders or very small artist text, try `make ocr IMAGE=poster.jpg AUTO_CROP=1`.
This opt-in local rescue pass compares the full poster, two inset views, and a
bounded enlarged inset when useful. It selects a crop only when its confidence
score improves meaningfully. It does not know which words are artist names or
guarantee full coverage, so review the output against the poster. The original
image is never changed. The extra OCR calls take longer.

Run the script directly for more options (`uv run ocr.py --help`):

| Argument | What it does |
|---|---|
| `image_path` | The poster image. |
| `--output PATH` | Where to save the lineup (default: the image's name with `.txt`). |
| `--auto-crop` | Try extra crop views to recover text from busy artwork. |
| `--no-review` | Skip the review and save the raw OCR lines. |
| `--lang LANG` | OCR language (default `eng`). |
| `--confidence` | Show Tesseract's confidence score for each word. |
| `--tesseract PATH` | Full path to the `tesseract` binary, if it isn't on your `PATH`. |

### 2. Review the lineup

OCR output is messy: names run together on one line, get cut off, or pick up junk from the
artwork. The review step fixes that by hand. It runs after `make ocr`, or on any lineup file:

```bash
make review LINEUP=lineup.txt
```

First it goes through the lines one at a time:

```
  Enter  keep line as one artist     s  split (pre-filled with a guess)
  e      edit the line               d  delete the line
  j      join with the next line     b  go back one line
  f      keep this and all remaining lines
  ?      show this help
```

`s` pre-fills a comma-separated guess at where the names split, based on the gaps between words
on the poster. Edit it and press Enter.

Posters sometimes stack one name on two lines, so OCR puts its halves on separate lines. `j`
joins the line with the next one (press it again for a third), then `s` or `e` puts the name
back together: `HANNAH LAING, LUUK VAN DIJK, BRUTALISMUS 3000`.

Then it shows the final list for a last pass:

```
  a        add an artist             e N   edit artist N
  r N      remove artist N           w     save and finish
  q        quit without saving       ?     show this help
```

`uv run review.py lineup.txt --output other.txt` saves to a new file instead of
overwriting.

### 3. Build the playlist

```bash
make playlist NAME="Festival 2027" LINEUP=lineup.txt
```

- The first run opens a browser to sign in to Spotify. The login is saved (`SPOTIFY_CACHE_PATH`)
  and reused.
- The playlist is created public: Spotify's API currently ignores an app's request for a
  private one. To make it private, open it in Spotify and choose ... > Make private. If you
  already have a playlist with that name, public or private, tracks are added to it. One you
  don't own is refused.
- A new playlist gets the description "playlist generated from github.com/santannajade/lineup" unless you pass
  `DESCRIPTION`, and a cover image if you pass `PHOTO` (e.g. the poster; it's shrunk to fit
  Spotify's 256 KB limit). Both apply only to a playlist the run creates: on an existing one
  they're skipped with a note, and you can change them in the Spotify app.
- Each artist is searched on Spotify. An exact name match is used automatically; otherwise you
  pick from the top 5 results or skip the artist.
- Up to `TRACK_LIMIT` tracks are collected per artist from their newest singles. A song the
  artist put out again on another single (same title and artists) is skipped, and doesn't count
  toward the limit. Nothing is added to the playlist until every artist is done.

Options:

| make | Script flag | What it does |
|---|---|---|
| `DRY_RUN=1` | `--dry-run` | List what a run would do and estimate how long it takes. Doesn't sign in or send anything. |
| `TRACK_LIMIT=N` | (env var) | Tracks per artist for this run, overriding `TRACK_LIMIT` in `.env`. |
| `SKIP_REMIXES=1` | (env var) | Leave out remixes for this run (`0` keeps them), overriding `SKIP_REMIXES` in `.env`. |
| `MARKET=GB` | (env var) | Country whose catalog to search for this run, overriding `MARKET` in `.env`. |
| `PHOTO=path` | `--photo PATH` | Cover image for a new playlist. Default: none (Spotify makes one). |
| `DESCRIPTION="..."` | `--description TEXT` | Description for a new playlist: up to 300 characters of letters, digits, spaces and `.,-_'!?&():/+#`. Default: "playlist generated from github.com/santannajade/lineup". |
| `RESUME=1` | `--resume` | Resume an interrupted run without asking. |
| `DISCARD=1` | `--discard` | Discard an interrupted run without asking and start fresh. |

### Long runs

Requests are paced (one every 30 seconds by default) to stay under Spotify's rate limit, so a
full lineup can take hours. The run prints an estimate at the start, and the elapsed time as it
goes.
[docs/spotify-api.md](docs/spotify-api.md) explains why, and the rest of how lineup uses Spotify.

- **Interruptions:** progress is saved to `.runs/` after every step. If a run stops (Ctrl-C, an
  error, a rate limit), run the same command again: it asks whether to resume (y/n) and picks up
  where it left off without repeating requests. A resumed run keeps the settings it started
  with: the lineup, `TRACK_LIMIT`, `MARKET` and `SKIP_REMIXES`.
- **Spotify errors:** if Spotify refuses the request for one artist, that artist is skipped
  and listed at the end. If Spotify itself fails (a server error) or refuses your login, the
  run stops with progress saved, and the next run retries that artist.
- **Rate limits:** if Spotify answers 429, the run saves its progress, prints when you can try
  again, and exits. Runs started before then exit without sending anything.
- **Sleep:** on macOS, the computer is kept from idle-sleeping while a run is going
  (`KEEP_AWAKE`). Closing the lid on battery still sleeps it, so stay plugged in. On other
  systems, turn off sleep yourself for long runs.
- **Exit codes:** `0` done, `1` error, `75` rate limited, `130` cancelled with Ctrl-C. Under
  `make` these show as `Error N`.

## Tests

```bash
make test
```

Runs the test suite with pytest (installed by `make install`). The tests send nothing to
Spotify and ignore your `.env` and saved login: they use their own settings and temporary
folders.

```bash
make lint
```

Checks the code with ruff (lint rules, import order and formatting) and mypy (type hints).
Every function in the scripts and `modules/` has type hints; the tests don't need them. To fix
the formatting, run `uv run ruff format .`.

The OCR tests replace Tesseract with its recorded output for the sample poster
(`tests/fixtures/sample_ocr.json`), so they run the same everywhere. One test also runs the
real Tesseract on the sample, and is skipped if Tesseract isn't installed. After upgrading
Tesseract, re-record the fixture and review the change:

```bash
make test UPDATE_FIXTURES=1
git diff tests/fixtures
```

### OCR scores

```bash
make ocr-score
```

Runs real Tesseract on each poster in `samples/` that has a known lineup
(`<poster>.expected.txt`), and prints how many of its names were read, and which were missed.
A name counts when its words come out in order; case, accents and punctuation are ignored.
Use it to compare OCR settings by numbers (or run `uv run score_ocr.py --auto-crop` for the optional crop pass): try Tesseract options with, for example,
`uv run score_ocr.py --psm 6 -c load_system_dawg=0` (see `uv run score_ocr.py --help`).
Any `-c` replaces the default Tesseract options, so repeat a default one to keep it.
Each poster is read twice, as it is and from its brightest colour channel (so red text on
a dark background isn't lost), and the read with more confident words is kept;
`--no-colour-pass` scores the first read alone.
Scores move by a name or two from noise alone.
[docs/ocr-tuning.md](docs/ocr-tuning.md) has the scores behind today's settings, what was
tried and rejected, and what's left to try.

## Files

| Path | What it is |
|---|---|
| `ocr.py`, `review.py`, `playlist.py` | One script per step (`make ocr`, `make review`, `make playlist`). |
| `score_ocr.py` | Scores OCR settings on the sample posters (`make ocr-score`). |
| `modules/` | Code the scripts share, imported by them and never run directly. |
| `modules/config.py` | Reads the settings from `.env` and the environment. |
| `modules/spotify_client.py` | Signs in to Spotify and paces the requests. |
| `modules/playlist_run.py` | The steps of a real playlist run. |
| `modules/run_state.py` | Saves the progress of a playlist run to `.runs/`, so it can resume. |
| `modules/estimate.py` | Estimates how many requests a run sends and how long it takes. |
| `modules/cover.py` | Turns `PHOTO` into a playlist cover. |
| `modules/review_flow.py` | The interactive review steps, used by `make ocr` and `make review`. |
| `modules/lineup_file.py` | Reads and saves lineup files (one artist per line). |
| `modules/terminal.py` | Asks before overwriting a file, when there's a terminal to ask in. |
| `modules/poster_ocr.py` | Reads a poster with Tesseract (twice: as it is and from its brightest colour channel), and the settings it uses. |
| `modules/ocr_score.py` | Scores OCR text against a poster's known lineup. |
| `modules/split_guess.py` | Guesses where names split on an OCR line, for the review step. |
| `modules/errors.py` | The errors that stop a script, and its exit codes. |
| `modules/enums.py` | Enums the modules share, like how each artist in a run ended up. |
| `docs/spotify-api.md` | Why the Spotify side works as it does: sign-in, pacing, public playlists, how tracks are picked. |
| `docs/ocr-tuning.md` | How the OCR settings were chosen, with the scores, what was rejected and what's deferred. |
| `samples/` | The sample poster and its reviewed lineup (`fresh_start_2027`), a 3-artist lineup for quick real playlist runs (`small_lineup.txt`), three harder posters kept for OCR tuning, and each scored poster's known lineup (`<poster>.expected.txt`, for `make ocr-score`). |
| `tests/` | The test suite (`make test`) and the recorded OCR output it uses (`tests/fixtures/`). |

## Configuration

Settings live in `.env` (created from `.env.example` by `make install`, and gitignored). A
variable set in your shell overrides `.env`. Every setting has a default, so only
`SPOTIFY_CLIENT_ID` is required.

| Variable | Default | What it does |
|---|---|---|
| `SPOTIFY_CLIENT_ID` | none | Your Spotify app's client ID. |
| `SPOTIFY_REDIRECT_URI` | `http://127.0.0.1:8888` | Must match a redirect URI in your app's dashboard exactly. |
| `SPOTIFY_CACHE_PATH` | `.cache` | Where the Spotify login is saved. Relative paths are from the repo root. |
| `TRACK_LIMIT` | `3` | Max tracks per artist, from their newest singles. |
| `MARKET` | `US` | Two-letter country code whose Spotify catalog is searched (artists, singles, tracks). A resumed run keeps the market it started with. |
| `SPOTIFY_REQUEST_INTERVAL_SECONDS` | `30` | Seconds between Spotify requests. `0` turns pacing off. |
| `KEEP_AWAKE` | `1` | `1` keeps the computer awake during a playlist run (macOS only), `0` doesn't. |
| `SKIP_REMIXES` | `0` | `1` leaves out remixes: tracks whose title says remix after ` - ` or in brackets ("Song - Koven Remix"). They don't count toward `TRACK_LIMIT`. A resumed run keeps the setting it started with. |

### Tesseract model

lineup uses whichever English model your Tesseract install came with. Homebrew and apt
install the "fast" one: small and quick, and the one lineup's OCR settings were tuned on. To try
another model, such as the larger, slower
[`tessdata_best`](https://github.com/tesseract-ocr/tessdata_best), download its
`eng.traineddata` into a folder of its own and point Tesseract at that folder:

```bash
TESSDATA_PREFIX=~/tessdata_best make ocr IMAGE=poster.jpg
```

`TESSDATA_PREFIX` is Tesseract's own setting, not lineup's, so set it in your shell, not in
`.env`. If the folder has no `eng.traineddata`, Tesseract stops with "Error opening data file".
Run `TESSDATA_PREFIX=~/tessdata_best make ocr-score` to compare how a model does on the sample
posters. Other models haven't been tested with lineup.

## Troubleshooting

- **"Tesseract executable not found":** Tesseract isn't installed or isn't on your `PATH`.
  Run `make install`, or pass `--tesseract /path/to/tesseract`.
- **`INVALID_CLIENT: Invalid redirect URI`:** the redirect URI in `.env` doesn't exactly match
  one in your Spotify app's dashboard (watch for `localhost` vs `127.0.0.1`, the port, and a
  trailing slash).
- **Sign out or switch Spotify accounts:** `make clean` deletes the saved login (along with
  `.venv`, Python caches and interrupted runs). Run `make install` again afterwards.
- **Rate limited (exit 75):** wait until the time it printed, then run the same command. If it
  keeps happening, raise `SPOTIFY_REQUEST_INTERVAL_SECONDS`.
- **"belongs to …, not you":** a playlist you follow has the name you passed as `NAME`, and
  Spotify only lets you add tracks to your own playlists. Pick another `NAME`.
- **A saved run can't be read:** the error names the file in `.runs/`; delete it and start
  again.

## License

MIT, see [LICENSE](LICENSE).

## References

- Spotify Web API: https://developer.spotify.com/documentation/web-api
- Spotify Developer Dashboard: https://developer.spotify.com/dashboard
- Spotify authorization (PKCE): https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow
- spotipy: https://github.com/spotipy-dev/spotipy (docs: https://spotipy.readthedocs.io)
- pytesseract: https://github.com/madmaze/pytesseract
- Tesseract: https://github.com/tesseract-ocr/tesseract
- Pillow: https://github.com/python-pillow/Pillow
- prompt_toolkit: https://github.com/prompt-toolkit/python-prompt-toolkit
- python-dotenv: https://github.com/theskumar/python-dotenv
- uv: https://github.com/astral-sh/uv
