# lineup

See README.md for what this does, setup, the make commands and configuration.

- Run Python with `uv run`, not a bare `python`; no virtualenv activation.
- Run `make test` after changes (no linting or type checking yet). For what the tests don't
  cover, use a dry run and the sample poster (README, setup steps 5 and 6).
- When testing `make ocr` on the sample, pass a temporary `LINEUP=`: by default it saves next
  to the image and overwrites `samples/fresh_start_2027.txt`.
- Don't start a real playlist run as a check: it's slow (one Spotify request every 30s by
  default) and changes your Spotify account.
- Never print `.env` values or read `.cache` (the Spotify login token).

## Architecture and structure

- Raise `LineupError` (from `modules/errors.py`) instead of calling `sys.exit`. Only a script's
  `main()` exits, using the exit codes in `modules/errors.py`.
- Structured data that's passed around or saved (settings, run inputs) is a dataclass, not a
  free-form dict.
