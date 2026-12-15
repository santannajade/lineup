import os
import spotipy
import argparse
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv
from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyPKCE


# Folder this script lives in. .env and relative cache paths resolve from here,
# not from the folder the script is run from.
SCRIPT_DIR = Path(__file__).resolve().parent

# Defaults for every setting. .env.example mirrors these values.
DEFAULT_CLIENT_ID = "SPOTIFY_CLIENT_ID"  # placeholder; must be replaced in .env
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888"
DEFAULT_CACHE_PATH = ".cache"
DEFAULT_TRACK_LIMIT_PER_ARTIST = 3
DEFAULT_REQUEST_INTERVAL_SECONDS = 30


@dataclass(frozen=True)
class Config:
    client_id: str
    redirect_uri: str
    cache_path: Path
    track_limit_per_artist: int
    request_interval_seconds: float


def client_id_is_set(client_id):
    return bool(client_id) and client_id != DEFAULT_CLIENT_ID


def load_config(require_client_id=True):
    """
    Read settings from festival-ocr/.env (if present) and the environment.
    Variables already set in the shell take precedence over .env.
    `require_client_id=False` (dry runs) allows the placeholder client ID.
    """

    load_dotenv(SCRIPT_DIR / ".env")

    client_id = os.getenv("SPOTIFY_CLIENT_ID", DEFAULT_CLIENT_ID).strip()
    if require_client_id and not client_id_is_set(client_id):
        print(
            "Error: SPOTIFY_CLIENT_ID is not set.\n"
            f"Add your Spotify app's client ID to {SCRIPT_DIR / '.env'}\n"
            "(create an app at https://developer.spotify.com/dashboard)."
        )
        sys.exit(1)

    redirect_uri = os.getenv("SPOTIFY_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()

    cache_path = Path(
        os.getenv("SPOTIFY_CACHE_PATH", DEFAULT_CACHE_PATH)
    ).expanduser()
    if not cache_path.is_absolute():
        cache_path = SCRIPT_DIR / cache_path

    raw_limit = os.getenv(
        "TRACK_LIMIT_PER_ARTIST", str(DEFAULT_TRACK_LIMIT_PER_ARTIST)
    )
    try:
        track_limit_per_artist = int(raw_limit)
    except ValueError:
        track_limit_per_artist = 0
    if track_limit_per_artist < 1:
        print(
            f"Error: TRACK_LIMIT_PER_ARTIST must be a positive whole number, "
            f"got '{raw_limit}'."
        )
        sys.exit(1)

    raw_interval = os.getenv(
        "SPOTIFY_REQUEST_INTERVAL_SECONDS", str(DEFAULT_REQUEST_INTERVAL_SECONDS)
    )
    try:
        request_interval_seconds = float(raw_interval)
    except ValueError:
        request_interval_seconds = -1
    if not 0 <= request_interval_seconds < float("inf"):
        print(
            "Error: SPOTIFY_REQUEST_INTERVAL_SECONDS must be a number of seconds, "
            f"0 or more, got '{raw_interval}'."
        )
        sys.exit(1)

    return Config(
        client_id=client_id,
        redirect_uri=redirect_uri,
        cache_path=cache_path,
        track_limit_per_artist=track_limit_per_artist,
        request_interval_seconds=request_interval_seconds,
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
        "--artists",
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

    return parser.parse_args()


class PacedSpotify(spotipy.Spotify):
    """
    A Spotify client that leaves at least `interval` seconds between Web API
    requests, to stay well under Spotify's rate limit.

    Every spotipy API call (including paging with next() and raw _post calls)
    goes through _internal_call, so pacing it there covers them all. Time spent
    elsewhere, such as choosing between artist matches, counts toward the wait.
    """

    def __init__(self, *args, interval=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.interval = interval
        self.request_count = 0
        self._last_request_end = None

    def _internal_call(self, method, url, payload, params):
        if self._last_request_end is not None:
            remaining = self.interval - (time.monotonic() - self._last_request_end)
            if remaining > 0:
                wait_with_countdown(remaining)
        try:
            return super()._internal_call(method, url, payload, params)
        finally:
            self.request_count += 1
            self._last_request_end = time.monotonic()


def wait_with_countdown(seconds):
    """
    Sleep for `seconds`. In a terminal, show a countdown on one line that's
    cleared afterwards; otherwise sleep silently.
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
            message = f"  (pacing: next Spotify request in {math.ceil(left)}s)"
            print(f"\r{message}", end="", flush=True)
            time.sleep(min(1, left))
    finally:
        print("\r" + " " * len(message) + "\r", end="", flush=True)


def initialize_spotify(config):
    SCOPE = "user-library-read playlist-modify-private playlist-read-private"

    # Initialize OAuth / PKCE authentication.
    # The login token is saved to config.cache_path and reused on later runs.
    auth_manager = SpotifyPKCE(
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
        scope=SCOPE,
        cache_handler=CacheFileHandler(cache_path=str(config.cache_path))
    )

    # Initialize Spotify client
    sp = PacedSpotify(
        auth_manager=auth_manager,
        interval=config.request_interval_seconds
    )

    # Verify authentication
    user = sp.current_user()

    print(f"Successfully authenticated as: {user['display_name']}")
    print(f"Spotify user ID: {user['id']}")

    return sp


# Market (country) used for search and release availability.
MARKET = "US"

# Spotify accepts at most 100 tracks per "add items to playlist" request.
ADD_BATCH_SIZE = 100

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


def paced_duration(request_count, interval):
    """Time for `request_count` requests sent `interval` seconds apart."""
    return max(0, request_count - 1) * interval


def request_estimate(artist_count, track_limit):
    """
    Rough (low, high) number of Spotify requests for a run, assuming every
    artist is found. Artists not found on Spotify cost only the search.
    """

    batches = max(1, math.ceil(artist_count * track_limit / ADD_BATCH_SIZE))
    # low: playlist already exists, one single covers each artist's limit
    low = 1 + 1 + artist_count * (1 + 1 + 1) + batches
    # high: profile, playlist page, create; search, singles list, a lookup per track
    high = 1 + 1 + 1 + artist_count * (1 + 1 + track_limit) + batches
    return low, high


def describe_time(request_count_low, request_count_high, interval):
    if interval <= 0:
        return "pacing is off (SPOTIFY_REQUEST_INTERVAL_SECONDS=0)"
    return (
        f"about {format_duration(paced_duration(request_count_low, interval))} to "
        f"{format_duration(paced_duration(request_count_high, interval))}"
    )


def exit_public_playlist(playlist):
    """
    Stop before any artist lookups: this script's login can only change
    private playlists (scope playlist-modify-private), so Spotify would refuse
    to add tracks to a public one at the very end of the run.
    """

    print(
        f'\nError: the playlist "{playlist["name"]}" is public.\n'
        "This script can only add tracks to private playlists, so Spotify would\n"
        "refuse the changes. Either:\n"
        "  - make the playlist private in Spotify (open it, then ... > Make private), or\n"
        "  - run again with a different --playlist name to create a new private one.\n"
        f"Playlist: {playlist['external_urls']['spotify']}\n"
        "Nothing was changed, and no artists were looked up."
    )
    sys.exit(1)


def get_or_create_playlist(sp, playlist_name, description=""):
    """
    Find an existing playlist by exact name.
    Create it if no matching playlist exists.

    Returns the playlist object.
    """

    print(f"Looking for playlist: {playlist_name}")

    # Retrieve all playlists belonging to or followed by the user.
    playlists = sp.current_user_playlists(limit=50)

    while playlists:
        for playlist in playlists["items"]:
            if playlist["name"].strip().casefold() == playlist_name.strip().casefold():
                print(f"Found existing playlist: {playlist['name']}")
                if playlist.get("public") is True:
                    exit_public_playlist(playlist)
                return playlist

        # Fetch the next page, if one exists.
        if playlists["next"]:
            playlists = sp.next(playlists)
        else:
            break

    # No matching playlist found. Create one.
    print(f"Playlist not found. Creating: {playlist_name}")

    playlist = sp.current_user_playlist_create(
        name=playlist_name,
        public=False,
        collaborative=False,
        description=description
    )

    print(f"Created playlist: {playlist_name}")

    return playlist


def find_artist(sp, artist_name):
    """
    Search Spotify for an artist by name.

    An exact (case-insensitive) match is accepted automatically. Otherwise the
    top candidates are listed and the operator picks one or skips.

    Returns the Spotify artist object, or None if skipped / not found.
    """

    print("  Searching Spotify...")

    results = sp.search(
        q=f"artist:{artist_name}",
        type="artist",
        limit=10,
        market=MARKET
    )

    candidates = results["artists"]["items"]

    if not candidates:
        print("  No Spotify results found. Skipping.")
        return None

    # Prefer an exact case-insensitive match
    for candidate in candidates:
        if candidate["name"].strip().casefold() == artist_name.strip().casefold():
            print(f"  Matched: {candidate['name']}")
            return candidate

    # Ask for confirmation when OCR/search results are ambiguous
    shown = candidates[:5]
    print(f"  No exact match for '{artist_name}'.")
    print("  Possible matches:")
    for index, candidate in enumerate(shown, start=1):
        print(f"    {index}. {candidate['name']}")
    print("    0. Skip artist")

    try:
        selection = int(input("  Select artist: "))
    except (ValueError, EOFError):
        selection = 0

    if not 1 <= selection <= len(shown):
        print("  Skipping artist.")
        return None

    selected = shown[selection - 1]
    print(f"  Matched: {selected['name']}")
    return selected


def release_date_key(album):
    """Sort key for Spotify release dates (year, month or day precision)."""
    parts = [int(part) for part in album["release_date"].split("-")]
    return tuple((parts + [1, 1])[:3])


def latest_single_tracks(sp, artist, track_limit):
    """
    Collect up to `track_limit` track URIs from an artist's newest singles.

    Goes through singles newest first and stops as soon as enough tracks are
    collected, so only the Spotify requests actually needed are made. Only
    tracks credited to this artist are included.
    """

    artist_id = artist["id"]
    track_uris = []

    page = sp.artist_albums(
        artist_id,
        include_groups="single",
        country=MARKET,
        limit=SINGLES_PAGE_SIZE
    )

    while page and len(track_uris) < track_limit:
        for single in sorted(page["items"], key=release_date_key, reverse=True):
            if len(track_uris) >= track_limit:
                break

            tracks = sp.album_tracks(single["id"], limit=50, market=MARKET)

            for track in tracks["items"]:
                credited_artist_ids = {a["id"] for a in track["artists"]}
                if artist_id not in credited_artist_ids:
                    continue
                if track["uri"] in track_uris:
                    continue

                track_uris.append(track["uri"])
                print(f"    + {track['name']} ({single['release_date']})")

                if len(track_uris) >= track_limit:
                    break

        if len(track_uris) < track_limit and page["next"]:
            page = sp.next(page)
        else:
            break

    return track_uris


def add_tracks_to_playlist(sp, playlist_id, track_uris):
    """Add tracks to a playlist in batches of up to ADD_BATCH_SIZE."""

    for i in range(0, len(track_uris), ADD_BATCH_SIZE):
        batch = track_uris[i:i + ADD_BATCH_SIZE]

        # Spotify's newer API uses /items rather than /tracks.
        # (Replacing this private call is plan step 5.)
        sp._post(
            f"playlists/{playlist_id}/items",
            payload={"uris": batch}
        )


def print_dry_run(args, config, artists):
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
        print("  Client ID:    set")
    else:
        print(f"  Client ID:    NOT SET. A real run needs it in {SCRIPT_DIR / '.env'}")
    print(f"  Redirect URI: {config.redirect_uri}")
    if config.cache_path.exists():
        print(f"  Login:        saved token found at {config.cache_path}")
    else:
        print(f"  Login:        no saved token; a browser sign-in will open "
              f"(token saved to {config.cache_path})")

    max_tracks = len(artists) * limit
    batches = max(1, math.ceil(max_tracks / ADD_BATCH_SIZE))
    plural = "s" if limit != 1 else ""

    # (description, request cost) rows; cost is shown in a right-hand column.
    operations = [
        ("1. Sign in and fetch your Spotify profile", "1 request"),
        (f'2. Look for a playlist named "{args.playlist}"', "1 request per 50 playlists"),
        ("   If not found, create it (private), with the description", "1 request"),
        (f'   "Generated from {args.artists.name}"', ""),
        (f"3. For each of the {len(artists)} artists below:", ""),
        (f'   a. Search "artist:<name>" (market {MARKET})', "1 request"),
        ("      exact match: used automatically", ""),
        ("      otherwise: you pick from the top 5, or skip", ""),
        ("   b. List the artist's newest singles", "1 request"),
        (f"   c. Look up singles, newest first, until {limit} track{plural}", f"1 request per single (usually 1-{limit})"),
        ("      credited to the artist are collected", ""),
        (f"4. Add up to {max_tracks} tracks, {ADD_BATCH_SIZE} per request", f"{batches} request{'s' if batches != 1 else ''}"),
    ]
    column = max(len(text) for text, _ in operations) + 3

    print("\nOperations:")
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

    low, estimate = request_estimate(len(artists), limit)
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


def main():
    args = parse_arguments()
    config = load_config(require_client_id=not args.dry_run)

    # Validate artist file
    if not args.artists.exists() or not args.artists.is_file():
        print(f"Error: Artist file not found: {args.artists}")
        sys.exit(1)

    # Read artist names (one per line)
    artists = [
        line.strip()
        for line in args.artists.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    if not artists:
        print("Error: No artist names found in file.")
        sys.exit(1)

    print(f"\nLoaded {len(artists)} artists from {args.artists}")
    print(f"Tracks per artist: up to {config.track_limit_per_artist}")

    if args.dry_run:
        print_dry_run(args, config, artists)
        return

    low, high = request_estimate(len(artists), config.track_limit_per_artist)
    if config.request_interval_seconds > 0:
        print(f"Pacing: 1 Spotify request every {config.request_interval_seconds:g}s, "
              f"so this takes {describe_time(low, high, config.request_interval_seconds)}.")
        print("Press Ctrl-C to cancel; nothing is added to the playlist until the end.")

    # Initialize Spotify
    sp = initialize_spotify(config)

    # Find or create playlist
    playlist = get_or_create_playlist(
        sp,
        args.playlist,
        description=f"Generated from {args.artists.name}"
    )
    playlist_url = playlist["external_urls"]["spotify"]
    print(f"Playlist URL: {playlist_url}")

    matched = []
    skipped = []
    track_uris = []

    try:
        for position, artist_name in enumerate(artists, start=1):
            print(f"\n[{position}/{len(artists)}] {artist_name}")
            try:
                artist = find_artist(sp, artist_name)
                if artist is None:
                    skipped.append(artist_name)
                    continue

                uris = latest_single_tracks(
                    sp, artist, config.track_limit_per_artist
                )
            except spotipy.SpotifyException as e:
                print(f"  Spotify error: {e}")
                skipped.append(artist_name)
                continue

            if not uris:
                print("  No singles found.")
            matched.append(artist["name"])
            track_uris.extend(uri for uri in uris if uri not in track_uris)

    except KeyboardInterrupt:
        print("\nCancelled. Nothing was added to the playlist.")
        sys.exit(1)

    # Add everything in as few requests as possible.
    if track_uris:
        print(f"\nAdding {len(track_uris)} tracks to the playlist...")
        try:
            add_tracks_to_playlist(sp, playlist["id"], track_uris)
        except spotipy.SpotifyException as e:
            if e.http_status != 403:
                raise
            # Spotify refuses changes to playlists that are public (this
            # script's login only covers private ones) or owned by someone else.
            print(
                f'\nError: Spotify refused to add tracks to "{playlist["name"]}" '
                "(403 Forbidden).\n"
                "This happens when the playlist is public, or isn't yours. Make it\n"
                "private in Spotify, or run again with a different --playlist name.\n"
                f"Playlist: {playlist_url}\n"
                f"Spotify said: {e.msg}"
            )
            sys.exit(1)

    print("\n" + "=" * 60)
    print("PLAYLIST POPULATION COMPLETE")
    print("=" * 60)
    print(f"Artists matched: {len(matched)}")
    print(f"Artists skipped: {len(skipped)}")
    print(f"Tracks added: {len(track_uris)}")
    print(f"Spotify requests sent: {sp.request_count}")

    if skipped:
        print("\nSkipped artists:")
        for artist_name in skipped:
            print(f"  - {artist_name}")

    print(f"\nPlaylist URL: {playlist_url}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
        sys.exit(130)
