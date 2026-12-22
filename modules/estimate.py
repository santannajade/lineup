"""
How many Spotify requests a run sends and how long that takes, and formatting
durations and times for the messages.
"""

import math
from datetime import datetime

from modules.run_state import RunState
from modules.spotify_client import ADD_BATCH_SIZE

# Spotify requests per operation. request_estimate, the dry-run table and its
# "per artist at most" line all use these, so they can't disagree.
PROFILE = 1  # signing in fetches your profile
PLAYLIST_PAGE = 1  # per page of your playlists
PLAYLIST_CREATE = 1  # only when no playlist has the name
SEARCH = 1  # per artist
SINGLES_LIST = 1  # per artist, for the first page of singles
SINGLE_LOOKUP = 1  # per single looked up: 1 to the track limit per artist
COVER_UPLOAD = 1  # only with PHOTO, and only for a new playlist


def format_duration(seconds: float) -> str:
    """Format seconds as e.g. '1h 4m', '38m 30s' or '45s'."""
    seconds = round(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s" if secs else f"{minutes}m"
    return f"{secs}s"


def describe_elapsed(state: RunState) -> str:
    """E.g. '2h 14m' or '2h 14m over 3 sessions' (the first run plus resumes)."""
    text = format_duration(state.elapsed())
    if state.sessions > 1:
        text += f" over {state.sessions} sessions"
    return text


def paced_duration(request_count: int, interval: float) -> float:
    """Time for `request_count` requests sent `interval` seconds apart."""
    return max(0, request_count - 1) * interval


def requests_text(count: int, suffix: str = "") -> str:
    """E.g. '1 request', '2 requests' or '1 request per 50 playlists'."""
    text = f"{count} request{'s' if count != 1 else ''}"
    return f"{text} {suffix}" if suffix else text


def per_artist(track_limit: int) -> tuple[int, int]:
    """(low, high) requests for one artist that's found."""
    found = SEARCH + SINGLES_LIST
    return found + SINGLE_LOOKUP, found + SINGLE_LOOKUP * track_limit


def add_batches(track_count: int) -> int:
    """Requests to add `track_count` tracks (one per batch, and at least one)."""
    return max(1, math.ceil(track_count / ADD_BATCH_SIZE))


def request_estimate(
    artist_count: int, track_limit: int, playlist_known: bool = False, cover: bool = False
) -> tuple[int, int]:
    """
    Rough (low, high) number of Spotify requests for a run, assuming every
    artist is found. Artists not found on Spotify cost only the search.
    `playlist_known` (a resumed run) leaves out finding the playlist; `cover`
    adds the cover upload (high only: an existing playlist skips it).
    """

    batches = add_batches(artist_count * track_limit)
    artist_low, artist_high = per_artist(track_limit)
    # low: one page of playlists has it; one single covers each artist's limit.
    # high: it's created; each track needs its own single.
    playlist_low = 0 if playlist_known else PLAYLIST_PAGE
    playlist_high = 0 if playlist_known else PLAYLIST_PAGE + PLAYLIST_CREATE
    low = PROFILE + playlist_low + artist_count * artist_low + batches
    high = PROFILE + playlist_high + artist_count * artist_high + batches
    if cover:
        high += COVER_UPLOAD
    return low, high


def describe_time(request_count_low: int, request_count_high: int, interval: float) -> str:
    if interval <= 0:
        return "pacing is off (SPOTIFY_REQUEST_INTERVAL_SECONDS=0)"
    return (
        f"about {format_duration(paced_duration(request_count_low, interval))} to "
        f"{format_duration(paced_duration(request_count_high, interval))}"
    )


def format_time(moment: datetime) -> str:
    """A datetime as HH:MM, with the date too when it isn't today."""
    if moment.date() == datetime.now().date():
        return moment.strftime("%H:%M")
    return moment.strftime("%Y-%m-%d %H:%M")
