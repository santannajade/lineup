"""Small helpers for estimates, durations, release dates, errors, pacing and the description."""

import argparse
from dataclasses import replace
from pathlib import Path

import pytest
import spotipy

import playlist
from modules import config, estimate, playlist_run, spotify_client
from modules.enums import ArtistErrorKind, ResumeChoice
from modules.run_state import COVER_KEY, PLAYLIST_KEY, RunState


@pytest.mark.parametrize(
    "seconds, text",
    [(0, "0s"), (45, "45s"), (59.6, "1m"), (60, "1m"), (90, "1m 30s"), (3840, "1h 4m")],
)
def test_format_duration(seconds, text):
    assert estimate.format_duration(seconds) == text


def test_describe_elapsed_mentions_sessions_after_a_resume(tmp_path, run_inputs):
    state = RunState(tmp_path / "s.json", run_inputs, elapsed_seconds=8040, sessions=3)
    assert estimate.describe_elapsed(state) == "2h 14m over 3 sessions"

    first = RunState(tmp_path / "s.json", run_inputs, elapsed_seconds=90, sessions=1)
    assert estimate.describe_elapsed(first) == "1m 30s"


def test_paced_duration_counts_the_gaps_between_requests():
    assert estimate.paced_duration(1, 30) == 0
    assert estimate.paced_duration(3, 30) == 60
    assert estimate.paced_duration(0, 30) == 0


def test_request_estimate():
    # 2 artists, 3 tracks each: one add batch.
    # low:  profile + playlist page + 2 * (search, singles, 1 lookup) + 1 batch = 9
    # high: profile + playlist page + create + 2 * (search, singles, 3 lookups) + 1 batch = 14
    assert estimate.request_estimate(2, 3) == (9, 14)


def saved_run(tmp_path, run_inputs, photo=None):
    """A saved run of the test lineup with the playlist found and no artist done yet."""
    state = RunState(tmp_path / "s.json", replace(run_inputs, photo=photo))
    state.record("playlist", PLAYLIST_KEY, id="pl1", name="Test PL", created=True)
    return state


def test_the_remaining_estimate_counts_a_cover_not_yet_uploaded(tmp_path, run_inputs):
    without = playlist_run.remaining_estimate(saved_run(tmp_path, run_inputs))
    with_photo = saved_run(tmp_path, run_inputs, photo="/posters/poster.jpg")
    low, high = playlist_run.remaining_estimate(with_photo)
    assert (low, high) == (without[0], without[1] + 1)
    lines = playlist.describe_saved_run(with_photo, 0, Path(run_inputs.lineup_file))
    assert f"  Remaining: about {low}-{high} requests." in lines

    with_photo.record("cover", COVER_KEY, uploaded=True)
    assert playlist_run.remaining_estimate(with_photo) == without


def test_request_estimate_for_a_resumed_run_skips_the_playlist():
    assert estimate.request_estimate(2, 3, playlist_known=True) == (8, 12)


def test_request_estimate_adds_a_batch_per_100_tracks():
    # 40 artists, 3 tracks each: 120 tracks, so 2 add batches.
    # low:  profile + playlist page + 40 * 3 + 2 batches = 124
    # high: profile + playlist page + create + 40 * 5 + 2 batches = 205
    assert estimate.request_estimate(40, 3) == (124, 205)


def test_request_estimate_counts_the_cover_as_one_more_at_most():
    # The same run as test_request_estimate (9-14), plus the cover upload at most.
    assert estimate.request_estimate(2, 3, cover=True) == (9, 15)


@pytest.mark.parametrize(
    "release_date, key",
    [("2024", (2024, 1, 1)), ("2024-05", (2024, 5, 1)), ("2024-05-17", (2024, 5, 17))],
)
def test_release_date_key_handles_each_precision(release_date, key):
    assert playlist_run.release_date_key({"release_date": release_date}) == key


@pytest.mark.parametrize(
    "error, expected",
    [
        (spotipy.SpotifyException(429, -1, "rate limited", headers={"Retry-After": "5"}), True),
        # spotipy reports running out of retries on server errors as a 429 without headers.
        (spotipy.SpotifyException(429, -1, "max retries"), False),
        (spotipy.SpotifyException(500, -1, "oops", headers={"a": "b"}), False),
        (ValueError("nope"), False),
    ],
    ids=["429 with headers", "429 without headers", "500", "not a Spotify error"],
)
def test_is_rate_limit(error, expected):
    assert spotify_client.is_rate_limit(error) is expected


@pytest.mark.parametrize(
    "status, headers, kind",
    [
        (400, None, ArtistErrorKind.SKIP),
        (404, None, ArtistErrorKind.SKIP),
        (500, None, ArtistErrorKind.RETRY),
        (502, None, ArtistErrorKind.RETRY),
        (401, None, ArtistErrorKind.RETRY),
        (403, None, ArtistErrorKind.RETRY),
        (429, None, ArtistErrorKind.RETRY),  # spotipy's "retries ran out"
        (429, {"Retry-After": "5"}, ArtistErrorKind.RETRY),  # a real rate limit
    ],
)
def test_artist_error_kind_sorts_by_status_class(status, headers, kind):
    error = spotipy.SpotifyException(status, -1, "oops", headers=headers)
    assert spotify_client.artist_error_kind(error) is kind


def test_the_pacing_countdown_names_the_next_step(monkeypatch, capsys):
    # In a terminal, the wait shows what the next request is for.
    clock = [0.0]
    monkeypatch.setattr(spotify_client.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        spotify_client.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    monkeypatch.setattr(spotify_client.sys.stdout, "isatty", lambda: True)

    spotify_client.wait_with_countdown(2, "searching for Post Malone")

    out = capsys.readouterr().out
    assert "(pacing: searching for Post Malone in 2s)" in out
    assert "(pacing: searching for Post Malone in 1s)" in out
    assert out.endswith("\r")  # the line is cleared afterwards


def test_the_pacing_countdown_leaves_nothing_behind_when_it_gets_shorter(monkeypatch, capsys):
    # "\r" doesn't erase, so going from 10s to 9s must cover the old line's last
    # character, and the final clear must cover the widest line, not the last one.
    clock = [0.0]
    monkeypatch.setattr(spotify_client.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        spotify_client.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    monkeypatch.setattr(spotify_client.sys.stdout, "isatty", lambda: True)

    spotify_client.wait_with_countdown(10, "searching for Post Malone")

    frames = capsys.readouterr().out.split("\r")[1:-1]  # each redraw, then the clear
    widest = (
        len("  (pacing: searching for Post Malone in 10s) ") + spotify_client.SPARKLE_TRAIL_LENGTH
    )
    assert all(len(frame) == widest for frame in frames)
    assert frames[-1] == " " * widest
    nine = next(frame for frame in frames if "in 9s)" in frame)
    trail = nine.rstrip().rsplit(" ", 1)[1]
    assert len(trail) == spotify_client.SPARKLE_TRAIL_LENGTH
    assert set(trail) <= set(spotify_client.SPARKLES)


def test_without_a_terminal_the_wait_is_silent(monkeypatch, capsys):
    waited = []
    monkeypatch.setattr(spotify_client.time, "sleep", waited.append)
    spotify_client.wait_with_countdown(5, "searching for Post Malone")
    assert waited == [5]
    assert capsys.readouterr().out == ""


def test_a_runs_pacing_wait_names_its_current_step(monkeypatch, capsys, tmp_path, run_inputs):
    clock = [0.0]
    monkeypatch.setattr(spotify_client.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        spotify_client.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    monkeypatch.setattr(spotify_client.sys.stdout, "isatty", lambda: True)
    run = playlist_run.PlaylistRun(RunState(tmp_path / "s.json", run_inputs), config.load_config())
    assert run.current_step == "starting"  # what errors name before the first step

    run.set_step("listing singles for Alpha")
    run.wait(1)

    assert "(pacing: listing singles for Alpha in 1s)" in capsys.readouterr().out


def test_a_saved_exact_result_still_counts_as_matched(saved_before_run_inputs):
    # The fixture's first artist was saved as "result": "exact" before ArtistResult existed.
    state = RunState.load(saved_before_run_inputs)
    assert playlist_run.run_progress(state) == (1, 0, "Beta")
    assert playlist_run.describe_result(state.get("done:0")) == "Alpha, 3 tracks"


@pytest.mark.parametrize(
    "resume, discard, choice",
    [
        (False, False, ResumeChoice.ASK),
        (True, False, ResumeChoice.RESUME),
        (False, True, ResumeChoice.DISCARD),
    ],
)
def test_resume_choice_from_the_flags(resume, discard, choice):
    args = argparse.Namespace(resume=resume, discard=discard)
    assert playlist.resume_choice(args) is choice


# --- check_description (DESCRIPTION) ---------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Fresh Start 2027",
        "Day 1 & 2: Beyoncé, Sigur Rós (live!) - fan's picks #1 / 2+3?",
        "a" * playlist.DESCRIPTION_MAX_LENGTH,
        playlist.DEFAULT_DESCRIPTION,
    ],
)
def test_allowed_descriptions(text):
    playlist.check_description(text)


def test_a_description_over_the_limit():
    with pytest.raises(ValueError, match="301 characters; the limit is 300"):
        playlist.check_description("a" * 301)


@pytest.mark.parametrize("char", ['"', "`", "$", "\\", "<", ";", "\n"])
def test_characters_that_arent_allowed(char):
    with pytest.raises(ValueError, match="aren't allowed"):
        playlist.check_description(f"Fresh {char} Start")


def test_song_key_matches_title_and_artists():
    song = {"uri": "spotify:track:1", "name": "Hold On", "artists": ["a1", "b1"]}
    reissue = {"uri": "spotify:track:2", "name": " hold on ", "artists": ["b1", "a1"]}
    other_artists = {"uri": "spotify:track:3", "name": "Hold On", "artists": ["a1"]}
    assert playlist_run.song_key(song) == playlist_run.song_key(reissue)
    assert playlist_run.song_key(song) != playlist_run.song_key(other_artists)


def test_song_key_for_a_track_saved_without_artists_uses_the_title():
    # Runs saved before tracks recorded their artists.
    saved = {"uri": "spotify:track:1", "name": "Hold On"}
    assert playlist_run.song_key(saved) == playlist_run.song_key(
        {**saved, "uri": "spotify:track:2"}
    )


@pytest.mark.parametrize(
    "title",
    [
        "When The Light Breaks - Koven Remix",
        "Feels Like You (Viperactive Remix)",
        "Song [ILLENIUM Remix]",
        "Close My Eyes (feat. SACHA) - Remix",
        "Song - Remixed",
        "song - koven REMIX",
    ],
)
def test_a_remix_is_spotted_in_the_version_part(title):
    assert playlist_run.is_remix(title)


@pytest.mark.parametrize(
    "title",
    [
        "When The Light Breaks",
        "When The Light Breaks - Lost Version",
        "Close My Eyes (feat. SACHA)",
        "Remix Me",
        "Song - Remastered 2026",
        "Song - Radio Edit",
    ],
)
def test_a_title_without_remix_in_its_version_part_is_kept(title):
    assert not playlist_run.is_remix(title)
