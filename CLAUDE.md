# lineup

See README.md for what this does, setup, the make commands and configuration.

- Run Python with `uv run`, not a bare `python`; no virtualenv activation.
- Run `make test` and `make lint` after changes. For what the tests don't cover, use a dry
  run and the sample poster (README, setup steps 5 and 6).
- When testing `make ocr` on the sample, pass a temporary `LINEUP=`: by default it saves next
  to the image and overwrites `samples/fresh_start_2027.txt`.
- Don't start a real playlist run as a check: it's slow (one Spotify request every 30s by
  default) and changes your Spotify account.
- Never print `.env` values or read `.cache` (the Spotify login token).

## Architecture and structure

- `ocr.py`, `review.py`, `playlist.py` and `score_ocr.py` at the repo root are the entry
  scripts that `make` runs. Code they share, and the logic behind them, lives in modules in `modules/`; those
  modules are imported, never run directly.
- No module-level mutable state. State that changes during a run lives on an object, such as
  `PlaylistRun`.
- No hidden shared state between scripts or modules: pass a function what it needs (or inject
  it, like `PacedSession`'s `wait`), rather than having it read another module's globals.
- A helper used by more than one script or module goes into a shared module in `modules/`,
  never into one of the scripts.
- Raise `LineupError` (from `modules/errors.py`) instead of calling `sys.exit`. Only a script's
  `main()` exits, using the exit codes in `modules/errors.py`.
- Structured data that's passed around or saved (settings, run inputs) is a dataclass, not a
  free-form dict.
- Modules are named for one domain (`lineup_file`, `terminal`, `spotify_client`). No catch-all
  utils module; shared enums live in `modules/enums.py`.
- A rule used in more than one place (name matching, what counts as a matched artist) is one
  named helper or enum, not repeated inline.
- No root script imports another root script; anything two scripts need lives in `modules/`.
  A test checks this (`tests/test_structure.py`).

## Python patterns

- Every function in the scripts and `modules/` has type hints. Run `make lint` (ruff and mypy)
  alongside `make test`; both must pass.
- Run `uv run ruff format .` before committing; `make lint` fails on unformatted code.
- Each script's `main()` takes `argv=None` and passes it to argparse, so tests call
  `main([...])` instead of patching `sys.argv`.
- Module constants go at the top of the module, after the imports.
- Open files and images with `with`, so they're closed (ruff catches plain `open()`, not
  `Image.open()`).
- Comments and docstrings state the rule or the reason itself. They never point at plans,
  decisions, reviews or earlier scripts. A date is fine when it records when outside
  behavior (like Spotify's API) was checked.
- A comment never repeats what the code beside it already says (a value, a step, a name),
  and never conflicts with it: a repeated fact drifts out of date when the code changes. Say
  why the code is the way it is, or leave the comment out.
- A new setting goes in `load_config` (with a default and a check), `.env.example` and the
  README's Configuration table; if `make` passes it, also the Makefile and `make help`. A
  setting a run depends on is saved in its inputs, and a resumed run uses the saved value.
- Declare every package the code imports directly in pyproject.toml, even when another
  dependency already installs it (like `requests` through spotipy). Its minimum version is the
  oldest one our code works with, usually the floor of the package that brings it in. Exact
  versions stay in uv.lock.

## Spotify API

Why the Spotify side works the way it does. Read this before changing a setting, a scope or a
Spotify call, and update it when you change one.

### Signing in
- PKCE login (`SpotifyPKCE`), with no client secret. This is a local script run by its owner; a
  secret in `.env` couldn't be kept secret, and PKCE is Spotify's flow for apps like that. So
  `SPOTIFY_CLIENT_ID` is the only credential.
- `SPOTIFY_REDIRECT_URI` defaults to `http://127.0.0.1:8888`, and must be registered in the
  app's dashboard. Spotify requires HTTPS, except on a loopback address, where plain HTTP is
  allowed with an explicit IP and a port (`http://127.0.0.1:8888` or `http://[::1]:8888`).
  `localhost` is not allowed, so never change the default to it. A local script has no HTTPS
  server to redirect to, which is why the default uses the loopback IP. The URI must match a
  registered one exactly, character for character (trailing slash included); for a PKCE login
  on a loopback address Spotify lets the port differ, but keep it the same anyway. (Source,
  checked 2026-12-22: https://developer.spotify.com/documentation/web-api/concepts/redirect_uri)
- `SPOTIFY_CACHE_PATH` (default `.cache`, relative to the repo root) is where spotipy saves the
  login token, so later runs don't open a browser. Never read or print it. `make clean`
  deletes it to sign out.
- Scopes (`SCOPE` in `modules/spotify_client.py`), each for one reason:
  - `playlist-read-private`: finding an existing playlist by name includes your private ones.
  - `playlist-modify-public` and `playlist-modify-private`: adding tracks to a playlist you
    own, whichever way it's set. New playlists are public (see below), but you may have made
    one private in the app.
  - `ugc-image-upload`: setting the cover from `PHOTO`.

### Pacing and rate limits
- `SPOTIFY_REQUEST_INTERVAL_SECONDS` (default 30) spaces requests out. Spotify doesn't publish
  its limits; an app in development mode gets a low one, and a 429 can ask for a wait of hours.
  A slow run that finishes beats a fast one that gets locked out. `0` turns pacing off, for
  tests.
- Pacing lives in `PacedSession`, the requests session spotipy is given (`requests_session`),
  so every API call, including paging with `next()`, is paced and counted, and the code only
  uses spotipy's public interface. Token refreshes use spotipy's own session and aren't paced.
- Retries: server errors 500, 502 and 504 are retried. 429 and 503 are never retried, and
  `Retry-After` is not obeyed by sleeping (`respect_retry_after_header=False`): the wait can
  be hours, so the script saves its progress, prints when to try again and exits with 75.
- The wait Spotify asks for is saved in `.runs/.rate_limited_until`. It applies to the whole
  app, not one run, so every run checks it first and exits without sending anything until it
  has passed.
- A 429 without headers isn't a rate limit: spotipy reports running out of retries on server
  errors that way.
- An error during an artist's lookups is sorted by HTTP status class in `artist_error_kind`
  (`modules/spotify_client.py`), the only place that decides. A 4xx other than 401, 403 and
  429 is Spotify refusing that artist's request, so the artist is skipped (recorded as
  "error") and the run carries on. Anything else (a 5xx, a 429 without headers, 401, 403) is
  about the service or the login, so the run stops with progress saved and the next run
  retries that artist. Run tests use plain HTTP classes (a 404, a 500); only the unit test of
  `artist_error_kind` knows spotipy's quirks.

### Playlists
- New playlists are created public: Spotify's API ignores `public: false` (checked
  2026-12-21). Asking for private would only mislead. They're not collaborative: only you
  add to them.
- An existing playlist is matched by name, ignoring case and surrounding spaces, and must be
  yours: Spotify only lets you add tracks to your own playlists, so a followed playlist with
  that name stops the run before any lookups.
- `DESCRIPTION` and `PHOTO` apply only to a playlist the run creates, so a run never
  overwrites what you set in the app.
- Tracks go in batches of 100, Spotify's maximum per "add items" request, and only after every
  artist is done, so an interrupted run never leaves a half-filled playlist.
- Covers: Spotify takes a Base64-encoded JPEG of at most 256 KB, so the photo is converted and
  shrunk to fit.
- Descriptions: at most 300 characters, an assumed limit not verified against the API, and only
  letters, digits, spaces and `.,-_'!?&():/+#`, because quotes, backticks, `$` and backslashes
  get changed by the shell or make on the way in.

### Finding artists and tracks
- `MARKET` (default `US`) is a two-letter country code passed to every search, singles list and
  track lookup. It decides which artists, singles and tracks Spotify returns, since releases
  differ by country. It's saved with the run, so a resumed run uses the market it started
  with, and the resume prompt says so when `MARKET` has changed since. Spotify's `from_token`
  (your account's country) isn't accepted.
- Search uses the `artist:<name>` filter, up to 10 results. An exact match, ignoring case and
  spaces, is used without asking; otherwise you pick from the top 5 or skip, and the answer is
  saved so a resumed run doesn't ask again.
- `TRACK_LIMIT` (default 3) tracks per artist come from the artist's newest singles, because a
  festival playlist is for hearing what an artist is putting out now. Only tracks that credit
  the artist count, since singles can belong to remixers and collaborators. A single's tracks
  come in one request of up to 50, far more than a single has.
- Artists reissue a song on several singles (a remix alone and again in a remix pack), each
  copy with its own track ID. Within an artist, a track whose title (ignoring case and spaces)
  and set of artist IDs match one already taken is skipped and doesn't count toward
  `TRACK_LIMIT` (`song_key` in `modules/playlist_run.py`). Across artists, only track IDs are
  compared: each artist's saved result holds only URIs.
- `SKIP_REMIXES=1` (default 0) leaves out remixes, for artists whose newest singles are mostly
  remix packs. Spotify has no remix field, so `is_remix` (`modules/playlist_run.py`) reads the
  title: "remix" in the version part, after " - " or in brackets, never the song name itself.
  Skipped remixes don't count toward `TRACK_LIMIT`. Saved with the run, like `MARKET`.
- Singles are listed 10 per page, because only a few tracks are needed per artist, and every
  request costs a paced wait. The API doesn't promise an order, but in practice it returns
  newest first, and we trust that: singles are sorted newest first within each page, and pages
  aren't merged and re-sorted, since fetching every page would cost more requests.
