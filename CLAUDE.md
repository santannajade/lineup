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

- `ocr.py`, `review.py` and `playlist.py` at the repo root are the entry scripts that `make`
  runs. Code they share, and the logic behind them, lives in modules in `modules/`; those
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
- Declare every package the code imports directly in pyproject.toml, even when another
  dependency already installs it (like `requests` through spotipy). Its minimum version is the
  oldest one our code works with, usually the floor of the package that brings it in. Exact
  versions stay in uv.lock.
