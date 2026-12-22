import os
import spotipy
import argparse
import base64
import io
import math
import requests
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from dotenv import load_dotenv
from PIL import Image, UnidentifiedImageError
from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyOauthError, SpotifyPKCE
from urllib3.util.retry import Retry

from modules.errors import EXIT_CANCELLED, LineupError, RateLimited
from run_state import (
    COVER_KEY,
    PLAYLIST_KEY,
    RunInputs,
    RunState,
    StateFileError,
    add_key,
    done_key,
    pick_key,
    read_rate_limit,
    search_key,
    singles_key,
    tracks_key,
    write_rate_limit,
)


# Folder this script lives in. .env and relative cache paths resolve from here,
# not from the folder the script is run from.
SCRIPT_DIR = Path(__file__).resolve().parent

# Saved progress of unfinished runs, one file per lineup file (see run_state.py).
RUNS_DIR = SCRIPT_DIR / ".runs"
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

# Retries for connection errors and server errors, the same counts spotipy's own
# session uses.
SPOTIFY_RETRIES = 3


@dataclass(frozen=True)
class Config:
    client_id: str
    redirect_uri: str
    cache_path: Path
    track_limit_per_artist: int
    request_interval_seconds: float
    keep_awake: bool


def client_id_is_set(client_id):
    return bool(client_id) and client_id != DEFAULT_CLIENT_ID


def load_config(require_client_id=True):
    """
    Read settings from .env (if present) and the environment.
    Variables already set in the shell take precedence over .env.
    `require_client_id=False` (dry runs) allows the placeholder client ID.
    """

    load_dotenv(SCRIPT_DIR / ".env")

    client_id = os.getenv("SPOTIFY_CLIENT_ID", DEFAULT_CLIENT_ID).strip()
    if require_client_id and not client_id_is_set(client_id):
        raise LineupError(
            "Error: SPOTIFY_CLIENT_ID is not set.\n"
            f"Add your Spotify app's client ID to {SCRIPT_DIR / '.env'}\n"
            "(create an app at https://developer.spotify.com/dashboard)."
        )

    redirect_uri = os.getenv("SPOTIFY_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()

    cache_path = Path(
        os.getenv("SPOTIFY_CACHE_PATH", DEFAULT_CACHE_PATH)
    ).expanduser()
    if not cache_path.is_absolute():
        cache_path = SCRIPT_DIR / cache_path

    raw_limit = os.getenv(
        "TRACK_LIMIT", str(DEFAULT_TRACK_LIMIT)
    )
    try:
        track_limit_per_artist = int(raw_limit)
    except ValueError:
        track_limit_per_artist = 0
    if track_limit_per_artist < 1:
        raise LineupError(
            f"Error: TRACK_LIMIT must be a positive whole number, "
            f"got '{raw_limit}'."
        )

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

    return Config(
        client_id=client_id,
        redirect_uri=redirect_uri,
        cache_path=cache_path,
        track_limit_per_artist=track_limit_per_artist,
        request_interval_seconds=request_interval_seconds,
        keep_awake=raw_keep_awake == "1",
    )


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Create a Spotify playlist from a list of artists."
    )

    parser.add_argument(
        "--playlist",
        type=str,
        required=True,
        help="Spotify playlist name."
    )

    parser.add_argument(
        "--lineup",
        type=Path,
        required=True,
        help="Path to a newline-delimited text file containing artist names."
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "List the operations that would run and estimate the number of "
            "Spotify requests, without signing in or sending any requests."
        )
    )

    parser.add_argument(
        "--photo",
        type=Path,
        help=(
            "Image to use as the cover of a new playlist (e.g. the poster). "
            "Default: none, Spotify makes its own."
        )
    )

    parser.add_argument(
        "--description",
        help=(
            "Description for a new playlist: up to 300 characters of letters, "
            "digits, spaces and .,-_'!?&():/+#. "
            "Default: 'Generated from <lineup file name>'."
        )
    )

    answer = parser.add_mutually_exclusive_group()
    answer.add_argument(
        "--resume",
        action="store_true",
        help="If this lineup file has an interrupted run, resume it without asking."
    )
    answer.add_argument(
        "--discard",
        action="store_true",
        help="If this lineup file has an interrupted run, discard it without asking."
    )

    return parser.parse_args()


class PacedSession(requests.Session):
    """
    The HTTP session spotipy sends every Web API request through (passed as
    `requests_session`). It leaves at least `interval` seconds between
    requests, to stay well under Spotify's rate limit, and counts them.

    Every spotipy API call (including paging with next()) is one call to
    request(), and urllib3's retries happen inside it, so pacing here covers
    them all. Time spent elsewhere, such as choosing between artist matches,
    counts toward the wait. `wait(seconds)` does the waiting.
    """

    def __init__(self, interval=0, wait=time.sleep, backoff_factor=0.3):
        super().__init__()
        self.interval = interval
        self.wait = wait
        self.request_count = 0
        self._last_request_end = None

        # Server errors are retried, but 429 (rate limited) and 503 are not:
        # those can carry a Retry-After of minutes or hours, and this script
        # logs the wait and exits instead of sleeping on it. urllib3 would
        # also retry any 429 or 503 that has a Retry-After header, sleeping
        # for the full wait, even outside status_forcelist, so that's off too.
        retry = Retry(
            total=SPOTIFY_RETRIES,
            connect=None,
            read=False,
            allowed_methods=frozenset(["GET", "POST", "PUT", "DELETE"]),
            status=SPOTIFY_RETRIES,
            backoff_factor=backoff_factor,
            status_forcelist=(500, 502, 504),
            respect_retry_after_header=False,
        )
        adapter = requests.adapters.HTTPAdapter(max_retries=retry)
        self.mount("http://", adapter)
        self.mount("https://", adapter)

    def request(self, *args, **kwargs):
        if self._last_request_end is not None:
            remaining = self.interval - (time.monotonic() - self._last_request_end)
            if remaining > 0:
                self.wait(remaining)
        try:
            return super().request(*args, **kwargs)
        finally:
            # A failed request counts too, and starts the wait for the next one.
            self.request_count += 1
            self._last_request_end = time.monotonic()


def wait_with_countdown(seconds, step):
    """
    Sleep for `seconds`. In a terminal, show a countdown on one line naming
    what the next request is for (`step`), cleared afterwards; otherwise
    sleep silently.
    """

    if not sys.stdout.isatty():
        time.sleep(seconds)
        return

    end = time.monotonic() + seconds
    message = ""
    try:
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            message = f"  (pacing: {step} in {math.ceil(left)}s)"
            print(f"\r{message}", end="", flush=True)
            time.sleep(min(1, left))
    finally:
        print("\r" + " " * len(message) + "\r", end="", flush=True)


def initialize_spotify(config, wait=time.sleep):
    """
    Sign in and return (client, its PacedSession, Spotify user ID). The
    session's request_count is the number of Web API requests sent.
    `wait(seconds)` does the pacing waits.
    """

    # Playlists are created public: Spotify ignores a request for a private one
    # (see get_or_create_playlist), so the login can change both kinds.
    SCOPE = (
        "user-library-read playlist-read-private "
        "playlist-modify-public playlist-modify-private "
        "ugc-image-upload"  # the playlist cover (--photo)
    )

    # Initialize OAuth / PKCE authentication.
    # The login token is saved to config.cache_path and reused on later runs.
    auth_manager = SpotifyPKCE(
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
        scope=SCOPE,
        cache_handler=CacheFileHandler(cache_path=str(config.cache_path))
    )

    # Initialize Spotify client
    session = PacedSession(interval=config.request_interval_seconds, wait=wait)
    sp = spotipy.Spotify(auth_manager=auth_manager, requests_session=session)

    # Verify authentication
    user = sp.current_user()

    print(f"Successfully authenticated as: {user['display_name']}")
    print(f"Spotify user ID: {user['id']}")

    return sp, session, user["id"]


def start_keep_awake():
    """
    Keep the Mac from idle-sleeping while this process runs, using macOS's
    built-in caffeinate. `-w <pid>` makes caffeinate exit on its own when this
    process exits, even after a crash. Returns False if caffeinate isn't there.
    """

    caffeinate = shutil.which("caffeinate")
    if caffeinate is None:
        return False
    subprocess.Popen(
        [caffeinate, "-i", "-w", str(os.getpid())],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True


# Market (country) used for search and release availability.
MARKET = "US"

# Spotify accepts at most 100 tracks per "add items to playlist" request.
ADD_BATCH_SIZE = 100

# DESCRIPTION: assumed Spotify limit (not verified against the API), and the
# characters allowed besides letters and digits (any language) and spaces.
# Quotes, backticks, $ and backslashes are left out: the shell or make change
# them on the way in.
DESCRIPTION_MAX_LENGTH = 300
DESCRIPTION_PUNCTUATION = ".,-_'!?&():/+#"

# Spotify's limit for a playlist cover: a Base64-encoded JPEG of at most 256 KB.
COVER_MAX_BYTES = 256 * 1000
# Covers show at up to 640px; start a bit larger and shrink until it fits.
COVER_START_SIZE = 1000

# How many singles to request per page when looking for an artist's newest
# releases. Small, since only a few tracks per artist are needed.
SINGLES_PAGE_SIZE = 10

def format_duration(seconds):
    """Format seconds as e.g. '1h 4m', '38m 30s' or '45s'."""
    seconds = int(round(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s" if secs else f"{minutes}m"
    return f"{secs}s"


def describe_elapsed(state):
    """E.g. '2h 14m' or '2h 14m over 3 sessions' (the first run plus resumes)."""
    text = format_duration(state.elapsed())
    if state.sessions > 1:
        text += f" over {state.sessions} sessions"
    return text


def paced_duration(request_count, interval):
    """Time for `request_count` requests sent `interval` seconds apart."""
    return max(0, request_count - 1) * interval


def request_estimate(artist_count, track_limit, playlist_known=False, cover=False):
    """
    Rough (low, high) number of Spotify requests for a run, assuming every
    artist is found. Artists not found on Spotify cost only the search.
    `playlist_known` (a resumed run) leaves out finding the playlist; `cover`
    adds the cover upload (high only: an existing playlist skips it).
    """

    batches = max(1, math.ceil(artist_count * track_limit / ADD_BATCH_SIZE))
    playlist_low, playlist_high = (0, 0) if playlist_known else (1, 2)
    # low: playlist already exists, one single covers each artist's limit
    low = 1 + playlist_low + artist_count * (1 + 1 + 1) + batches
    # high: profile, playlist page, create; search, singles list, a lookup per track
    high = 1 + playlist_high + artist_count * (1 + 1 + track_limit) + batches
    if cover:
        high += 1
    return low, high


def describe_time(request_count_low, request_count_high, interval):
    if interval <= 0:
        return "pacing is off (SPOTIFY_REQUEST_INTERVAL_SECONDS=0)"
    return (
        f"about {format_duration(paced_duration(request_count_low, interval))} to "
        f"{format_duration(paced_duration(request_count_high, interval))}"
    )


def format_time(moment):
    """A datetime as HH:MM, with the date too when it isn't today."""
    if moment.date() == datetime.now().date():
        return moment.strftime("%H:%M")
    return moment.strftime("%Y-%m-%d %H:%M")


def display_path(path):
    """A path relative to the current folder when it's inside it."""
    try:
        return str(Path(path).resolve().relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def playlist_refused(playlist):
    """
    The error that stops a run before any artist lookups: the playlist with
    this name belongs to someone else, and Spotify only lets you add tracks to
    your own playlists, so it would refuse at the very end of the run.
    """

    owner = playlist["owner"].get("display_name") or playlist["owner"]["id"]
    return LineupError(
        f'\nError: the playlist "{playlist["name"]}" belongs to {owner}, not you '
        "(you follow it).\n"
        "Spotify only lets you add tracks to your own playlists. Instead, run again\n"
        "with a different --playlist name to create a new one.\n"
        f"Playlist: {playlist['external_urls']['spotify']}\n"
        "Nothing was changed, and no artists were looked up."
    )


def get_or_create_playlist(sp, user_id, playlist_name, description=""):
    """
    Find an existing playlist by name (case-insensitive) and check it's
    yours. Create one if there's no match.

    New playlists are public: Spotify's API ignores `public: false` when
    creating a playlist (checked 2026-12-21), so this doesn't ask for private.
    Make one private in the Spotify app if you want; the script works on both.

    Returns (playlist object, whether it was created).
    """

    print(f"Looking for playlist: {playlist_name}")

    # Retrieve all playlists belonging to or followed by the user.
    playlists = sp.current_user_playlists(limit=50)

    while playlists:
        for playlist in playlists["items"]:
            if playlist["name"].strip().casefold() == playlist_name.strip().casefold():
                print(f"Found existing playlist: {playlist['name']}")
                if playlist["owner"]["id"] != user_id:
                    raise playlist_refused(playlist)
                return playlist, False

        # Fetch the next page, if one exists.
        if playlists["next"]:
            playlists = sp.next(playlists)
        else:
            break

    # No matching playlist found. Create one.
    print(f"Playlist not found. Creating: {playlist_name}")

    playlist = sp.current_user_playlist_create(
        name=playlist_name,
        public=True,
        collaborative=False,
        description=description
    )

    print(f"Created playlist: {playlist_name}")

    return playlist, True


def release_date_key(album):
    """Sort key for Spotify release dates (year, month or day precision)."""
    parts = [int(part) for part in album["release_date"].split("-")]
    return tuple((parts + [1, 1])[:3])


def is_rate_limit(error):
    # A real 429 response keeps its headers. spotipy also reports running out
    # of retries on server errors as a 429, but without headers; that isn't a
    # rate limit.
    return (
        isinstance(error, spotipy.SpotifyException)
        and error.http_status == 429
        and bool(error.headers)
    )


def prepare_cover(path):
    """
    Turn an image file into the Base64 JPEG text Spotify wants for a playlist
    cover, shrinking it until it's under COVER_MAX_BYTES. Raises ValueError
    with a readable message if the file can't be used.
    """

    try:
        with Image.open(path) as image:
            image = image.convert("RGB")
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


def describe_result(entry):
    result = entry["result"]
    if result in ("exact", "picked"):
        count = len(entry["tracks"])
        return f"{entry['match']['name']}, {count} track{'s' if count != 1 else ''}"
    return {
        "not_found": "not found on Spotify",
        "skipped": "skipped by you",
        "error": "Spotify error",
    }.get(result, result)


def run_progress(state):
    """A saved run's progress: (artists done, artists skipped, next artist)."""

    lineup = state.inputs.lineup
    done = [state.get(done_key(i)) for i in range(len(lineup))]
    finished = [entry for entry in done if entry is not None]
    skipped = [entry for entry in finished if entry["result"] not in ("exact", "picked")]
    next_name = next((lineup[i] for i, entry in enumerate(done) if entry is None), None)
    return len(finished), len(skipped), next_name


def describe_saved_run(state, interval, artist_file):
    """Lines describing an interrupted run, for the resume prompt and dry runs."""

    lineup = state.inputs.lineup
    done, skipped, next_name = run_progress(state)
    saved_at = datetime.fromisoformat(state.last_saved())
    ago = format_duration((datetime.now() - saved_at).total_seconds())

    lines = [
        f"Found an interrupted run from {state.inputs.lineup_file} "
        f"(last saved {format_time(saved_at)}, {ago} ago):"
    ]
    if Path(state.inputs.lineup_file_resolved) != artist_file.resolve():
        lines.append(f"  (you passed {artist_file}, a different file with the same name)")

    where = f"stopped while looking up {next_name}" if next_name else "stopped while adding tracks"
    skipped_note = f" ({skipped} skipped)" if skipped else ""
    lines.append(f"{done} of {len(lineup)} artists done{skipped_note}, {where}.")
    lines.append(f"  Ran for {describe_elapsed(state)} so far.")

    if state.operations and state.operations[-1]["op"] == "rate_limited":
        lines.append("It stopped on a Spotify rate limit (429); that wait has passed.")

    playlist_known = state.get(PLAYLIST_KEY) is not None
    low, high = request_estimate(
        len(lineup) - done, state.inputs.track_limit_per_artist, playlist_known
    )
    if interval > 0:
        lines.append(
            f"  Remaining: about {low}-{high} requests, "
            f"{describe_time(low, high, interval)} at 1 request every {interval:g}s."
        )
    else:
        lines.append(f"  Remaining: about {low}-{high} requests.")
    return lines


def ask_resume(state, args, config):
    """
    Ask whether to resume an interrupted run. Returns True to resume, False to
    discard it and start fresh. Only y or n is accepted (no default).
    """

    playlist_name = state.inputs.playlist_name
    print()
    for line in describe_saved_run(state, config.request_interval_seconds, args.lineup):
        print(line)
    if state.get(PLAYLIST_KEY) is not None:
        print(f'Resuming keeps appending songs to the existing playlist "{playlist_name}".')
    else:
        print(f'Resuming creates or appends to the playlist "{playlist_name}".')
    if args.playlist.strip().casefold() != playlist_name.strip().casefold():
        print(f'(You asked for "{args.playlist}": answer n to discard the saved run and start that.)')

    if args.resume:
        print("Resuming (--resume).")
        return True
    if args.discard:
        print("Discarding the saved run (--discard).")
        return False
    if not sys.stdin.isatty():
        print("No terminal to ask in, so resuming (it never repeats completed work).")
        return True

    while True:
        try:
            answer = input("Resume? (y/n) ").strip().casefold()
        except EOFError:
            raise LineupError("\nNo answer. Nothing was changed.") from None
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        print("Please type y or n.")


def check_rate_limit_wait(dry_run):
    """
    If Spotify asked this app to wait and that time hasn't passed, a real run
    says so and exits without sending anything. Returns the wait's end time if
    it's still ahead (for dry runs), else None.
    """

    not_before = read_rate_limit(RATE_LIMIT_MARKER)
    if not_before is None:
        return None
    if not_before <= datetime.now():
        RATE_LIMIT_MARKER.unlink(missing_ok=True)
        return None
    if dry_run:
        return not_before

    left = format_duration((not_before - datetime.now()).total_seconds())
    raise RateLimited(
        f"\nSpotify asked to wait until {format_time(not_before)} (another {left}).\n"
        "Run again after that. Nothing was sent."
    )


def progress_note(state):
    if state.exists():
        # Save again so the timer includes the time since the last logged step.
        state.save()
        return (f"Progress saved to {display_path(state.path)}. "
                "Run the same command again to resume.\n"
                f"Time so far: {describe_elapsed(state)}.")
    return "Nothing had been done yet, so nothing was saved."


def print_dry_run(args, config, artists, saved_state, rate_limit_until):
    """
    Describe every operation a real run would perform, with a request
    estimate. Sends nothing to Spotify (it doesn't even sign in), so search
    results, ambiguous matches and track counts can't be known: the estimate
    is an upper bound for the case where every artist is found.
    """

    limit = config.track_limit_per_artist
    rule = "=" * 60

    print(f"\n{rule}")
    print("DRY RUN: nothing will be sent to Spotify")
    print(rule)

    print("\nSetup (checked locally):")
    if client_id_is_set(config.client_id):
        print("  Client ID:              set")
    else:
        print(f"  Client ID:              NOT SET. A real run needs it in {SCRIPT_DIR / '.env'}")
    print(f"  Redirect URI:           {config.redirect_uri}")
    if config.cache_path.exists():
        print(f"  Login:                  saved token found at {config.cache_path}")
    else:
        print(f"  Login:                  no saved token; a browser sign-in will open "
              f"(token saved to {config.cache_path})")
    print(f"  Track limit per artist: {limit} (TRACK_LIMIT)")
    print(f"  Keep awake:             {'on' if config.keep_awake else 'off'} (KEEP_AWAKE)")
    description = args.description or default_description(args.lineup)
    print(f'  Description:            "{description}" '
          f"({'DESCRIPTION' if args.description else 'default'}; new playlist only)")
    if args.photo:
        print(f"  Photo:                  {args.photo} (PHOTO; checked; new playlist only)")
    else:
        print("  Photo:                  none (Spotify makes its own cover)")

    if rate_limit_until:
        left = format_duration((rate_limit_until - datetime.now()).total_seconds())
        print(f"\nRate limit: Spotify asked to wait until {format_time(rate_limit_until)} "
              f"(another {left}). A real run would exit until then.")

    if saved_state is not None:
        print("\nInterrupted run:")
        for line in describe_saved_run(saved_state, config.request_interval_seconds, args.lineup):
            print(f"  {line}")
        print(f'  A real run would ask to resume it (playlist '
              f'"{saved_state.inputs.playlist_name}"), or discard it and do what follows.')

    max_tracks = len(artists) * limit
    batches = max(1, math.ceil(max_tracks / ADD_BATCH_SIZE))
    plural = "s" if limit != 1 else ""

    # (description, request cost) rows; cost is shown in a right-hand column.
    operations = [
        ("1. Sign in and fetch your Spotify profile", "1 request"),
        (f'2. Look for a playlist named "{args.playlist}"', "1 request per 50 playlists"),
        ("   If not found, create it (public), with the description above", "1 request"),
        (f"3. For each of the {len(artists)} artists below:", ""),
        (f'   a. Search "artist:<name>" (market {MARKET})', "1 request"),
        ("      exact match: used automatically", ""),
        ("      otherwise: you pick from the top 5, or skip", ""),
        ("   b. List the artist's newest singles", "1 request"),
        (f"   c. Look up singles, newest first, until {limit} track{plural}", f"1 request per single (usually 1-{limit})"),
        ("      credited to the artist are collected", ""),
        (f"4. Add up to {max_tracks} tracks, {ADD_BATCH_SIZE} per request", f"{batches} request{'s' if batches != 1 else ''}"),
    ]
    if args.photo:
        operations.append(("5. Set the cover from the photo (new playlist only)", "1 request"))
    column = max(len(text) for text, _ in operations) + 3

    print("\nOperations (for a fresh run):")
    for text, cost in operations:
        print(f"  {text:<{column}}{cost}".rstrip())

    width = len(str(len(artists)))
    print(f"\nArtists ({len(artists)}):")
    for index, name in enumerate(artists, start=1):
        print(f"  {index:>{width}}. {name}")

    seen = {}
    for index, name in enumerate(artists, start=1):
        seen.setdefault(name.casefold(), []).append(index)
    duplicates = [group for group in seen.values() if len(group) > 1]
    for group in duplicates:
        numbers = ", ".join(str(n) for n in group)
        print(f"  Note: listed more than once: {artists[group[0] - 1]} ({numbers}); "
              "each copy is searched separately")

    low, estimate = request_estimate(len(artists), limit, cover=bool(args.photo))
    per_artist = 1 + 1 + limit

    print("\nEstimated Spotify requests:")
    print(f"  about {low}-{estimate} if every artist is found "
          f"({per_artist} requests per artist at most).")
    print("  More if you have over 50 playlists, or an artist's newest singles")
    print("  don't credit them; fewer for artists that aren't found.")

    interval = config.request_interval_seconds
    print(f"\nEstimated time at 1 request every {interval:g}s "
          "(SPOTIFY_REQUEST_INTERVAL_SECONDS):")
    if interval > 0:
        print(f"  {describe_time(low, estimate, interval)}, plus time spent "
              "choosing between ambiguous matches.")
    else:
        print("  Pacing is off: requests are sent as fast as Spotify answers.")
    print("\nNo requests were sent. Run again without --dry-run to do this for real.")


def check_description(text):
    """Raise ValueError with a readable message if --description can't be used."""

    if len(text) > DESCRIPTION_MAX_LENGTH:
        raise ValueError(
            f"the description is {len(text)} characters; the limit is {DESCRIPTION_MAX_LENGTH}"
        )
    bad = sorted({c for c in text
                  if not (c.isalnum() or c == " " or c in DESCRIPTION_PUNCTUATION)})
    if bad:
        shown = " ".join(repr(c) for c in bad)
        raise ValueError(
            f"the description has characters that aren't allowed: {shown}. "
            f"Use letters, digits, spaces and {DESCRIPTION_PUNCTUATION}"
        )


def default_description(lineup_file):
    return f"Generated from {lineup_file.name}"


def load_saved_state(path):
    if not path.exists():
        return None
    try:
        return RunState.load(path)
    except StateFileError as e:
        raise LineupError(
            f"Error: {e}.\nDelete {display_path(path)} to start over, then run again."
        ) from e


@dataclass(frozen=True)
class RunOutcome:
    """What a finished run did, for its summary."""

    playlist: dict
    results: list[dict]
    track_uris: list[str]


class PlaylistRun:
    """
    One real run: everything that sends requests or changes the state file.
    It holds what changes while the run goes on: the Spotify client once
    signed in, and the step it's on (`current_step`), which the pacing
    countdown, the rate-limit log and the error messages name.
    """

    def __init__(self, state, config):
        self.state = state
        self.config = config
        self.sp = None
        self.session = None
        self.current_step = "starting"

    def set_step(self, text):
        self.current_step = text

    def wait(self, seconds):
        """The pacing wait between requests, showing the step it's waiting to do."""
        wait_with_countdown(seconds, self.current_step)

    def playlist_step(self, user_id):
        """Find or create the playlist once per run; a resumed run reuses the log."""

        entry = self.state.get(PLAYLIST_KEY)
        if entry is None:
            self.set_step("finding the playlist")
            playlist, created = get_or_create_playlist(
                self.sp, user_id, self.state.inputs.playlist_name, self.state.inputs.description
            )
            entry = self.state.record(
                "playlist", PLAYLIST_KEY,
                id=playlist["id"],
                name=playlist["name"],
                url=playlist["external_urls"]["spotify"],
                created=created,
            )
        else:
            print(f"Playlist (from the saved run): {entry['name']}")
        return entry

    def search_artist(self, index, artist_name):
        """Search Spotify for an artist; returns the candidates as {id, name}."""

        key = search_key(index)
        entry = self.state.get(key)
        if entry is None:
            self.set_step(f"searching for {artist_name}")
            print("  Searching Spotify...")
            results = self.sp.search(
                q=f"artist:{artist_name}",
                type="artist",
                limit=10,
                market=MARKET
            )
            candidates = [
                {"id": c["id"], "name": c["name"]} for c in results["artists"]["items"]
            ]
            entry = self.state.record("search", key, artist=artist_name, candidates=candidates)
        return entry["candidates"]

    def choose_artist(self, index, artist_name, candidates):
        """
        An exact (case-insensitive) match is accepted automatically. Otherwise the
        top candidates are listed and the operator picks one or skips; that answer
        is logged, so a resumed run doesn't ask again.

        Returns (artist {id, name} or None, how): how is exact, picked, skipped
        or not_found.
        """

        if not candidates:
            print("  No Spotify results found. Skipping.")
            return None, "not_found"

        for candidate in candidates:
            if candidate["name"].strip().casefold() == artist_name.strip().casefold():
                print(f"  Matched: {candidate['name']}")
                return candidate, "exact"

        key = pick_key(index)
        entry = self.state.get(key)
        if entry is None:
            shown = candidates[:5]
            print(f"  No exact match for '{artist_name}'.")
            print("  Possible matches:")
            for number, candidate in enumerate(shown, start=1):
                print(f"    {number}. {candidate['name']}")
            print("    0. Skip artist")

            self.set_step(f"waiting for your choice for {artist_name}")
            try:
                selection = int(input("  Select artist: "))
            except (ValueError, EOFError):
                selection = 0

            choice = shown[selection - 1] if 1 <= selection <= len(shown) else None
            entry = self.state.record("pick", key, artist=artist_name, choice=choice)
        elif entry["choice"]:
            print(f"  (your earlier choice: {entry['choice']['name']})")

        if entry["choice"] is None:
            print("  Skipping artist.")
            return None, "skipped"

        print(f"  Matched: {entry['choice']['name']}")
        return entry["choice"], "picked"

    def latest_single_tracks(self, index, artist, track_limit):
        """
        Collect up to `track_limit` track URIs from an artist's newest singles.

        Goes through singles newest first and stops as soon as enough tracks are
        collected, so only the Spotify requests actually needed are made. Only
        tracks credited to this artist are included. Every page of singles and
        every single's tracks is logged, so a resumed run picks up mid-artist.
        """

        artist_id = artist["id"]
        track_uris = []
        page_number = 0
        next_url = None

        while len(track_uris) < track_limit:
            key = singles_key(index, page_number)
            page = self.state.get(key)
            if page is None:
                self.set_step(f"listing singles for {artist['name']}")
                if page_number == 0:
                    result = self.sp.artist_albums(
                        artist_id,
                        include_groups="single",
                        country=MARKET,
                        limit=SINGLES_PAGE_SIZE
                    )
                else:
                    result = self.sp.next({"next": next_url})
                page = self.state.record(
                    "singles", key,
                    artist=artist["name"],
                    page=page_number,
                    singles=[
                        {"id": s["id"], "name": s["name"], "release_date": s["release_date"]}
                        for s in result["items"]
                    ],
                    next=result["next"],
                )

            for single in sorted(page["singles"], key=release_date_key, reverse=True):
                if len(track_uris) >= track_limit:
                    break

                single_key = tracks_key(index, single["id"])
                tracks = self.state.get(single_key)
                if tracks is None:
                    self.set_step(f"looking up the single \"{single['name']}\" by {artist['name']}")
                    result = self.sp.album_tracks(single["id"], limit=50, market=MARKET)
                    credited = [
                        {"uri": t["uri"], "name": t["name"]}
                        for t in result["items"]
                        if artist_id in {a["id"] for a in t["artists"]}
                    ]
                    tracks = self.state.record(
                        "single_tracks", single_key,
                        artist=artist["name"], album_id=single["id"], tracks=credited,
                    )

                for track in tracks["tracks"]:
                    if track["uri"] in track_uris:
                        continue
                    track_uris.append(track["uri"])
                    print(f"    + {track['name']} ({single['release_date']})")
                    if len(track_uris) >= track_limit:
                        break

            if len(track_uris) >= track_limit or not page["next"]:
                break
            next_url = page["next"]
            page_number += 1

        return track_uris

    def process_artist(self, index, artist_name, track_limit):
        """
        Look up one artist and collect its tracks, then log the artist as done.
        A per-artist Spotify error skips the artist (logged, so a resume doesn't
        retry it). Rate limits and other errors stop the run.
        """

        try:
            candidates = self.search_artist(index, artist_name)
            artist, how = self.choose_artist(index, artist_name, candidates)
            if artist is None:
                return self.state.record(
                    "artist_done", done_key(index), artist=artist_name, result=how, tracks=[]
                )
            uris = self.latest_single_tracks(index, artist, track_limit)
        except spotipy.SpotifyException as e:
            if is_rate_limit(e):
                raise
            print(f"  Spotify error: {e}")
            return self.state.record(
                "artist_done", done_key(index),
                artist=artist_name, result="error", error=str(e), tracks=[],
            )

        if not uris:
            print("  No singles found.")
        return self.state.record(
            "artist_done", done_key(index),
            artist=artist_name, result=how, match=artist, tracks=uris,
        )

    def add_tracks_to_playlist(self, playlist_id, track_uris):
        """
        Add tracks to a playlist in batches of up to ADD_BATCH_SIZE. Each batch is
        logged once Spotify accepts it, so a resumed run skips it.
        """

        for batch_number, start in enumerate(range(0, len(track_uris), ADD_BATCH_SIZE)):
            key = add_key(batch_number)
            if self.state.get(key) is not None:
                continue
            batch = track_uris[start:start + ADD_BATCH_SIZE]

            self.set_step("adding tracks to the playlist")
            # spotipy 2.26+ posts this to Spotify's playlists/{id}/items endpoint.
            self.sp.playlist_add_items(playlist_id, batch)
            self.state.record("add", key, batch=batch_number, count=len(batch))

    def cover_step(self, playlist):
        """
        Upload --photo as the cover of a playlist this run created, once. A cover
        Spotify refuses (or a photo that's gone missing since the run started)
        gets a warning; the tracks are already in, so the run still finishes. A
        rate limit or network error stops the run as usual, and resuming retries.
        """

        photo = self.state.inputs.photo
        if not photo or not playlist["created"] or self.state.get(COVER_KEY) is not None:
            return

        self.set_step("setting the playlist cover")
        print(f"\nSetting the cover image from {photo}...")
        try:
            self.sp.playlist_upload_cover_image(playlist["id"], prepare_cover(photo))
        except ValueError as e:
            print(f"Warning: the cover wasn't set: {e}. Set it in the Spotify app instead.")
            self.state.record("cover", COVER_KEY, ok=False, error=str(e))
            return
        except spotipy.SpotifyException as e:
            if is_rate_limit(e):
                raise
            print(f"Warning: Spotify refused the cover image ({e.http_status}): {e.msg}\n"
                  "Set it in the Spotify app instead.")
            self.state.record("cover", COVER_KEY, ok=False, error=f"{e.http_status}")
            return
        self.state.record("cover", COVER_KEY, ok=True)

    def handle_rate_limit(self, error):
        """Log the 429 and the wait Spotify asked for, then stop (no waiting here)."""

        raw = error.headers.get("Retry-After")
        try:
            retry_after = int(float(raw))
            if retry_after < 0:
                retry_after = None
        except (TypeError, ValueError):
            retry_after = None

        not_before = None
        if retry_after is not None:
            not_before = datetime.now() + timedelta(seconds=retry_after)
        self.state.record(
            "rate_limited",
            request=self.current_step,
            retry_after_seconds=retry_after,
            not_before=not_before.isoformat(timespec="seconds") if not_before else None,
            reason=error.reason,
        )
        if not_before:
            write_rate_limit(RATE_LIMIT_MARKER, not_before)

        saved = display_path(self.state.path)
        lines = [f"\n\nSpotify rate limit reached (429) while {self.current_step}."]
        if not_before:
            lines.append(f"Spotify asked to wait {format_duration(retry_after)} "
                         f"(until {format_time(not_before)}). Progress saved to {saved}.")
            lines.append(f"Run the same command again after {format_time(not_before)} to resume.")
        else:
            lines.append(f"Progress saved to {saved}. Run the same command again later to resume.")
        lines.append(f"Time so far: {describe_elapsed(self.state)}.")
        lines.append("If this keeps happening, raise SPOTIFY_REQUEST_INTERVAL_SECONDS in .env.")
        raise RateLimited("\n".join(lines))

    def run(self):
        """Run every step not done in the saved run, then print the summary."""

        self.state.start_timer()
        self.print_intro()
        with self.errors_stop_the_run():
            outcome = self.execute()
        # Finished: the state file has done its job.
        self.state.delete()
        self.print_summary(outcome)

    def print_intro(self):
        """How long the run should take, how to stop it, and keeping the Mac awake."""

        lineup = self.state.inputs.lineup
        done, _, _ = run_progress(self.state)
        low, high = request_estimate(
            len(lineup) - done, self.state.inputs.track_limit_per_artist,
            self.state.get(PLAYLIST_KEY) is not None,
            cover=bool(self.state.inputs.photo) and self.state.get(COVER_KEY) is None,
        )
        interval = self.config.request_interval_seconds
        if interval > 0:
            print(f"Pacing: 1 Spotify request every {interval:g}s, "
                  f"so this takes {describe_time(low, high, interval)}.")
        print(f"Progress is saved to {display_path(self.state.path)} after every step. "
              "Press Ctrl-C to stop; run the same command again to resume.")
        print("Nothing is added to the playlist until the end.")

        if self.config.keep_awake:
            if start_keep_awake():
                print("Keeping the Mac awake while this runs (KEEP_AWAKE=1). "
                      "Closing the lid on battery still sleeps it.")
            else:
                print("KEEP_AWAKE=1, but caffeinate isn't available; the Mac may sleep.")

    def execute(self):
        """The steps: sign in, the playlist, each artist, adding tracks, the cover."""

        self.set_step("signing in")
        self.sp, self.session, user_id = initialize_spotify(self.config, wait=self.wait)

        playlist = self.playlist_step(user_id)
        print(f"Playlist URL: {playlist['url']}")
        if not playlist["created"]:
            not_applied = [name for name, given in (
                ("PHOTO", self.state.inputs.photo),
                ("DESCRIPTION", self.state.inputs.custom_description),
            ) if given]
            if not_applied:
                print(f"Note: {' and '.join(not_applied)} only apply to a new playlist, so "
                      "they're skipped for this existing one. Change them in the Spotify app.")

        lineup = self.state.inputs.lineup
        results = []
        for index, artist_name in enumerate(lineup):
            print(f"\n[{index + 1}/{len(lineup)}] {artist_name} "
                  f"({format_duration(self.state.elapsed())} elapsed)")
            entry = self.state.get(done_key(index))
            if entry is not None:
                print(f"  (done in the saved run: {describe_result(entry)})")
            else:
                entry = self.process_artist(
                    index, artist_name, self.state.inputs.track_limit_per_artist
                )
            results.append(entry)

        track_uris = []
        for entry in results:
            track_uris.extend(uri for uri in entry["tracks"] if uri not in track_uris)

        if track_uris:
            print(f"\nAdding {len(track_uris)} tracks to the playlist...")
            self.add_tracks_to_playlist(playlist["id"], track_uris)

        self.cover_step(playlist)
        return RunOutcome(playlist=playlist, results=results, track_uris=track_uris)

    @contextmanager
    def errors_stop_the_run(self):
        """
        Turn what stops the steps into a LineupError naming the step it
        stopped on, with progress saved. A rate limit records Spotify's wait;
        an unexpected error is re-raised with its traceback.
        """

        try:
            yield
        except LineupError:
            raise
        except KeyboardInterrupt:
            raise LineupError(
                f"\n\nCancelled. {progress_note(self.state)}", EXIT_CANCELLED
            ) from None
        except spotipy.SpotifyException as e:
            if is_rate_limit(e):
                self.handle_rate_limit(e)
            raise LineupError(
                f"\n\nSpotify error while {self.current_step}: {e}\n{progress_note(self.state)}"
            ) from e
        except (requests.exceptions.RequestException, SpotifyOauthError) as e:
            raise LineupError(
                f"\n\nError while {self.current_step}: {e}\n{progress_note(self.state)}"
            ) from e
        except Exception:
            print(f"\n\nUnexpected error while {self.current_step}. {progress_note(self.state)}\n")
            raise

    def print_summary(self, outcome):
        results = outcome.results
        matched = [e for e in results if e["result"] in ("exact", "picked")]
        skipped = [e for e in results if e["result"] not in ("exact", "picked")]

        print("\n" + "=" * 60)
        print("PLAYLIST POPULATION COMPLETE")
        print("=" * 60)
        print(f"Artists matched: {len(matched)}")
        print(f"Artists skipped: {len(skipped)}")
        print(f"Tracks added: {len(outcome.track_uris)}")
        print(f"Spotify requests sent: {self.session.request_count}")
        print(f"Time running: {describe_elapsed(self.state)}")
        if self.state.sessions > 1:
            since = (datetime.now() - datetime.fromisoformat(self.state.started_at)).total_seconds()
            print(f"Time since the first start: {format_duration(since)} (including time stopped)")

        if skipped:
            print("\nSkipped artists:")
            for entry in skipped:
                print(f"  - {entry['artist']} ({describe_result(entry)})")

        print(f"\nPlaylist URL: {outcome.playlist['url']}")


def build_inputs(args, config, artists):
    """The inputs a fresh run saves, from the arguments, settings and lineup."""

    return RunInputs(
        lineup_file=str(args.lineup),
        lineup_file_resolved=str(args.lineup.resolve()),
        lineup=artists,
        playlist_name=args.playlist,
        description=args.description or default_description(args.lineup),
        custom_description=bool(args.description),
        photo=str(args.photo.resolve()) if args.photo else None,
        track_limit_per_artist=config.track_limit_per_artist,
        market=MARKET,
    )


def run_command(args):
    """Everything main() does for the parsed arguments; raises LineupError to stop."""

    config = load_config(require_client_id=not args.dry_run)

    # Validate lineup file
    if not args.lineup.exists() or not args.lineup.is_file():
        raise LineupError(f"Error: Lineup file not found: {args.lineup}")

    # Read artist names (one per line)
    artists = [
        line.strip()
        for line in args.lineup.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    if not artists:
        raise LineupError("Error: No artist names found in file.")

    # Check the description and photo now, before any request.
    if args.description is not None:
        try:
            check_description(args.description)
        except ValueError as e:
            raise LineupError(f"Error: {e}.") from e

    if args.photo is not None:
        try:
            prepare_cover(args.photo)
        except ValueError as e:
            raise LineupError(f"Error: {e}.") from e

    print(f"\nLoaded {len(artists)} artists from {args.lineup}")
    print(f"Tracks per artist: up to {config.track_limit_per_artist}")

    # Before anything else: a rate-limit wait applies to every run.
    rate_limit_until = check_rate_limit_wait(args.dry_run)

    state_path = RUNS_DIR / f"{args.lineup.stem}.json"
    saved = load_saved_state(state_path)

    if args.dry_run:
        print_dry_run(args, config, artists, saved, rate_limit_until)
        return

    state = None
    if saved is not None:
        if ask_resume(saved, args, config):
            state = saved
            print(f'\nResuming the run for "{state.inputs.playlist_name}".')
        else:
            saved.delete()
            print(f"Discarded {display_path(state_path)}. Starting fresh.")

    if state is None:
        # A resumed run always uses the inputs saved when it started (Decision D).
        state = RunState(state_path, build_inputs(args, config, artists))

    PlaylistRun(state, config).run()


def main():
    """Run the command; a LineupError prints its message and exits with its code."""

    args = parse_arguments()
    try:
        run_command(args)
    except LineupError as e:
        print(e.message)
        sys.exit(e.exit_code)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
        sys.exit(EXIT_CANCELLED)
