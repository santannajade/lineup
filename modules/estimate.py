"""
How many Spotify requests a run sends and how long that takes, and formatting
durations and times for the messages.
"""

import math
from datetime import datetime

from modules.spotify_client import ADD_BATCH_SIZE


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
