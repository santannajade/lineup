"""
Settings for playlist.py, read from .env and the environment, with a default
for each, and the paths everything resolves from.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from modules.errors import LineupError

# The repo root (this file is in modules/). .env, relative cache paths and .runs
# resolve from here, not from the folder a script is run from.
REPO_ROOT = Path(__file__).resolve().parent.parent

# Saved progress of unfinished runs, one file per lineup file (see modules/run_state.py).
RUNS_DIR = REPO_ROOT / ".runs"

# The wait Spotify asked for after a 429. It applies to every run, so it's kept
# apart from the per-lineup-file state.
RATE_LIMIT_MARKER = RUNS_DIR / ".rate_limited_until"

# Defaults for every setting. .env.example mirrors these values.
DEFAULT_CLIENT_ID = "SPOTIFY_CLIENT_ID"  # placeholder; must be replaced in .env

DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888"

DEFAULT_CACHE_PATH = ".cache"

DEFAULT_TRACK_LIMIT = 3

DEFAULT_REQUEST_INTERVAL_SECONDS = 30

DEFAULT_KEEP_AWAKE = "1"

# Two-letter country code (ISO 3166-1) for search and release availability.
DEFAULT_MARKET = "US"

DEFAULT_SKIP_REMIXES = "0"


@dataclass(frozen=True)
class Config:
    client_id: str
    redirect_uri: str
    cache_path: Path
    track_limit_per_artist: int
    request_interval_seconds: float
    keep_awake: bool
    market: str
    skip_remixes: bool


def client_id_is_set(client_id: str) -> bool:
    return bool(client_id) and client_id != DEFAULT_CLIENT_ID


def load_config(require_client_id: bool = True) -> Config:
    """
    Read settings from .env (if present) and the environment.
    Variables already set in the shell take precedence over .env.
    `require_client_id=False` (dry runs) allows the placeholder client ID.
    """

    load_dotenv(REPO_ROOT / ".env")

    client_id = os.getenv("SPOTIFY_CLIENT_ID", DEFAULT_CLIENT_ID).strip()
    if require_client_id and not client_id_is_set(client_id):
        raise LineupError(
            "Error: SPOTIFY_CLIENT_ID is not set.\n"
            f"Add your Spotify app's client ID to {REPO_ROOT / '.env'}\n"
            "(create an app at https://developer.spotify.com/dashboard)."
        )

    redirect_uri = os.getenv("SPOTIFY_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()

    cache_path = Path(os.getenv("SPOTIFY_CACHE_PATH", DEFAULT_CACHE_PATH)).expanduser()
    if not cache_path.is_absolute():
        cache_path = REPO_ROOT / cache_path

    raw_limit = os.getenv("TRACK_LIMIT", str(DEFAULT_TRACK_LIMIT))
    try:
        track_limit_per_artist = int(raw_limit)
    except ValueError:
        track_limit_per_artist = 0
    if track_limit_per_artist < 1:
        raise LineupError(f"Error: TRACK_LIMIT must be a positive whole number, got '{raw_limit}'.")

    raw_interval = os.getenv(
        "SPOTIFY_REQUEST_INTERVAL_SECONDS", str(DEFAULT_REQUEST_INTERVAL_SECONDS)
    )
    try:
        request_interval_seconds = float(raw_interval)
    except ValueError:
        request_interval_seconds = -1
    if not 0 <= request_interval_seconds < float("inf"):
        raise LineupError(
            "Error: SPOTIFY_REQUEST_INTERVAL_SECONDS must be a number of seconds, "
            f"0 or more, got '{raw_interval}'."
        )

    raw_keep_awake = os.getenv("KEEP_AWAKE", DEFAULT_KEEP_AWAKE).strip()
    if raw_keep_awake not in ("0", "1"):
        raise LineupError(f"Error: KEEP_AWAKE must be 1 (on) or 0 (off), got '{raw_keep_awake}'.")

    raw_market = os.getenv("MARKET", DEFAULT_MARKET)
    market = raw_market.strip().upper()
    if not (len(market) == 2 and market.isascii() and market.isalpha()):
        raise LineupError(
            f"Error: MARKET must be a two-letter country code, like US or GB, got '{raw_market}'."
        )

    raw_skip_remixes = os.getenv("SKIP_REMIXES", DEFAULT_SKIP_REMIXES).strip()
    if raw_skip_remixes not in ("0", "1"):
        raise LineupError(
            f"Error: SKIP_REMIXES must be 1 (skip remixes) or 0 (keep them), got '{raw_skip_remixes}'."
        )

    return Config(
        client_id=client_id,
        redirect_uri=redirect_uri,
        cache_path=cache_path,
        track_limit_per_artist=track_limit_per_artist,
        request_interval_seconds=request_interval_seconds,
        keep_awake=raw_keep_awake == "1",
        market=market,
        skip_remixes=raw_skip_remixes == "1",
    )
