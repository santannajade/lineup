"""
Talking to the Spotify Web API: signing in, pacing requests, and the limits
Spotify sets.
"""

import math
import random
import sys
import time
from collections.abc import Callable
from typing import Any

import requests
import spotipy
from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyPKCE
from urllib3.util.retry import Retry

from modules.config import Config
from modules.enums import ArtistErrorKind

# What the login may do. Playlists are created public: Spotify ignores a request
# for a private one (see get_or_create_playlist), so the login can change both kinds.
SCOPE = (
    "playlist-read-private "
    "playlist-modify-public playlist-modify-private "
    "ugc-image-upload"  # the playlist cover (--photo)
)

# Retries for connection errors and server errors, the same counts spotipy's own
# session uses.
SPOTIFY_RETRIES = 3

# Client errors (4xx) about the login or the request rate rather than one artist's request.
NOT_ABOUT_THE_ARTIST = frozenset({401, 403, 429})

# Spotify accepts at most 100 tracks per "add items to playlist" request.
ADD_BATCH_SIZE = 100

# Playlists per page when looking for the playlist by name: Spotify's maximum.
PLAYLISTS_PAGE_SIZE = 50

# How many singles to request per page when looking for an artist's newest
# releases. Small, since only a few tracks per artist are needed.
SINGLES_PAGE_SIZE = 10

# The pacing countdown ends in a trail of these, redrawn at random every second,
# so a long wait looks alive.
SPARKLES = "*.+'"
SPARKLE_TRAIL_LENGTH = 6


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

    def __init__(
        self,
        interval: float = 0,
        wait: Callable[[float], None] = time.sleep,
        backoff_factor: float = 0.3,
    ) -> None:
        super().__init__()
        self.interval = interval
        self.wait = wait
        self.request_count = 0
        self._last_request_end: float | None = None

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

    def request(self, *args: Any, **kwargs: Any) -> requests.Response:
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


def wait_with_countdown(seconds: float, step: str) -> None:
    """
    Sleep for `seconds`. In a terminal, show a countdown on one line naming
    what the next request is for (`step`), cleared afterwards; otherwise
    sleep silently.
    """

    if not sys.stdout.isatty():
        time.sleep(seconds)
        return

    end = time.monotonic() + seconds
    # "\r" only moves the cursor back, so a shorter line (10s -> 9s) would leave the
    # end of the longer one on screen: every redraw and the final clear cover the
    # widest line shown so far.
    width = 0
    try:
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            trail = "".join(random.choices(SPARKLES, k=SPARKLE_TRAIL_LENGTH))
            message = f"  (pacing: {step} in {math.ceil(left)}s) {trail}"
            width = max(width, len(message))
            print(f"\r{message.ljust(width)}", end="", flush=True)
            time.sleep(min(1, left))
    finally:
        print("\r" + " " * width + "\r", end="", flush=True)


def initialize_spotify(
    config: Config, wait: Callable[[float], None] = time.sleep
) -> tuple[spotipy.Spotify, PacedSession, str]:
    """
    Sign in and return (client, its PacedSession, Spotify user ID). The
    session's request_count is the number of Web API requests sent.
    `wait(seconds)` does the pacing waits.
    """

    # The login token is saved to config.cache_path and reused on later runs.
    auth_manager = SpotifyPKCE(
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
        scope=SCOPE,
        cache_handler=CacheFileHandler(cache_path=str(config.cache_path)),
    )

    session = PacedSession(interval=config.request_interval_seconds, wait=wait)
    sp = spotipy.Spotify(auth_manager=auth_manager, requests_session=session)

    user = sp.current_user()

    print(f"Successfully authenticated as: {user['display_name']}")
    print(f"Spotify user ID: {user['id']}")

    return sp, session, user["id"]


def is_rate_limit(error: BaseException) -> bool:
    # A real 429 response keeps its headers. spotipy also reports running out
    # of retries on server errors as a 429, but without headers; that isn't a
    # rate limit.
    return (
        isinstance(error, spotipy.SpotifyException)
        and error.http_status == 429
        and bool(error.headers)
    )


def artist_error_kind(error: spotipy.SpotifyException) -> ArtistErrorKind:
    """
    Decide, by HTTP status class, what an error during an artist's lookups means.
    A 4xx (other than NOT_ABOUT_THE_ARTIST) is Spotify refusing this artist's
    request, so asking again won't help: SKIP. Anything else (a 5xx, spotipy's
    429 without headers for retries run out, a real rate limit, a login or
    permission problem) is about the service or the login: RETRY.
    """
    status = error.http_status
    if 400 <= status < 500 and status not in NOT_ABOUT_THE_ARTIST:
        return ArtistErrorKind.SKIP
    return ArtistErrorKind.RETRY
