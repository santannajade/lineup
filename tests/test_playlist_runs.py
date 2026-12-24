"""
playlist.py end to end against a fake Spotify client: fresh runs, interruptions
and resuming, the resume prompt, rate limits, errors and playlist checks.
"""

import json
import sys
from datetime import datetime, timedelta

import pytest
import requests
import spotipy

import playlist
from fake_spotify import LINEUP, FakeSpotify
from modules import errors, estimate, playlist_run, run_state
from modules.run_state import RunState

# 4 matched artists (Alpha, Beta, Gamma, Delta) * TRACK_LIMIT 3.
EXPECTED_TRACK_COUNT = 12
# Requests in an uninterrupted run (checked by test_fresh_run).
REFERENCE_REQUESTS = 21


class FakeStdin:
    """Stands in for sys.stdin so the run believes it has a terminal (or not)."""

    def __init__(self):
        self.interactive = True

    def isatty(self):
        return self.interactive


class Harness:
    """Runs playlist.main() with a fake Spotify client and scripted answers."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.lineup = tmp_path / "lineup.txt"
        self.lineup.write_text("\n".join(LINEUP) + "\n")
        runs = tmp_path / ".runs"
        self.state_path = runs / "lineup.json"
        self.marker = runs / ".rate_limited_until"
        self.stdin = FakeStdin()

        # Both playlist.py and modules/playlist_run.py read the marker path.
        monkeypatch.setattr(playlist, "RUNS_DIR", runs)
        monkeypatch.setattr(playlist, "RATE_LIMIT_MARKER", self.marker)
        monkeypatch.setattr(playlist_run, "RATE_LIMIT_MARKER", self.marker)
        monkeypatch.setattr(playlist_run, "start_keep_awake", lambda: True)
        monkeypatch.setattr(sys, "stdin", self.stdin)

    def run(self, fake, argv=(), answers=(), lineup=None):
        """
        Run once and return (exit code, printed output). `answers` are typed
        at prompts in order; "^C" presses Ctrl-C; running out of answers is
        end of input (EOF).
        """
        self.monkeypatch.setattr(
            playlist_run,
            "initialize_spotify",
            # The fake counts its own requests, so it stands in for the session too.
            lambda config, wait: (fake, fake, fake.current_user()["id"]),
        )
        remaining = iter(answers)

        def fake_input(prompt=""):
            print(prompt, end="")
            try:
                answer = next(remaining)
            except StopIteration:
                raise EOFError
            if answer == "^C":
                raise KeyboardInterrupt
            print(answer)
            return answer

        self.monkeypatch.setattr("builtins.input", fake_input)
        code = 0
        try:
            playlist.main(["--playlist", "Test PL", "--lineup", str(lineup or self.lineup), *argv])
        except SystemExit as exit_info:
            code = exit_info.code or 0
        except KeyboardInterrupt:
            code = errors.EXIT_CANCELLED
        return code, self.capsys.readouterr().out

    def saved(self):
        return json.loads(self.state_path.read_text())

    def interrupt_on(self, name):
        """Start a run that's interrupted by Ctrl-C at the request named `name`."""
        fake = FakeSpotify(fail_on=name, fail_with=KeyboardInterrupt())
        code, out = self.run(fake, answers=["1"])
        assert code == errors.EXIT_CANCELLED, out


@pytest.fixture
def harness(tmp_path, monkeypatch, capsys):
    return Harness(tmp_path, monkeypatch, capsys)


@pytest.fixture
def expected_tracks(harness):
    """The tracks an uninterrupted run adds (and leaves no saved state)."""
    fake = FakeSpotify()
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    return list(fake.added)


def rate_limit_error(retry_after="3600"):
    headers = {"Retry-After": retry_after} if retry_after is not None else {"X": "1"}
    return spotipy.SpotifyException(429, -1, "too many", headers=headers)


def allow_requests_again(harness):
    run_state.write_rate_limit(harness.marker, datetime.now() - timedelta(seconds=1))


# --- Fresh runs ---------------------------------------------------------------


def test_fresh_run(harness):
    fake = FakeSpotify()
    code, out = harness.run(fake, answers=["1"])

    assert code == 0, out
    assert len(fake.added) == EXPECTED_TRACK_COUNT
    assert fake.request_count == REFERENCE_REQUESTS
    assert not harness.state_path.exists()  # deleted when the run finishes
    low, high = estimate.request_estimate(len(LINEUP), 3)
    assert f"Spotify requests sent: {REFERENCE_REQUESTS} (estimated {low}-{high})" in out
    assert "(page 2)" not in out  # every result fits on one page


def test_dry_run_notes_names_listed_more_than_once(harness, tmp_path):
    lineup = tmp_path / "dupes.txt"
    lineup.write_text("Alpha\nBeta\nalpha\n")
    code, out = harness.run(FakeSpotify(), ["--dry-run"], lineup=lineup)
    assert code == 0, out
    assert "listed more than once: Alpha (1, 3)" in out


def test_dry_run_shows_the_market(harness, monkeypatch):
    monkeypatch.setenv("MARKET", "gb")
    code, out = harness.run(FakeSpotify(), ["--dry-run"])
    assert code == 0, out
    assert "Market:                 GB (MARKET)" in out
    assert 'Search "artist:<name>" (market GB)' in out


def test_dry_run_without_duplicates_has_no_note(harness):
    code, out = harness.run(FakeSpotify(), ["--dry-run"])
    assert code == 0, out
    assert "listed more than once" not in out


@pytest.mark.parametrize("content", ["", "  \n\n\t\n"])
def test_an_empty_lineup_stops_before_any_request(harness, tmp_path, content):
    lineup = tmp_path / "empty.txt"
    lineup.write_text(content)
    fake = FakeSpotify()
    code, out = harness.run(fake, lineup=lineup)
    assert code == errors.EXIT_ERROR, out
    assert "No artist names found" in out
    assert fake.calls == []
    assert not harness.state_path.exists()


def test_dry_run_sends_nothing_and_saves_nothing(harness):
    fake = FakeSpotify()
    code, out = harness.run(fake, ["--dry-run"])
    assert code == 0, out
    assert fake.request_count == 0
    assert "DRY RUN" in out
    assert not harness.state_path.exists()


# --- Interrupt and resume -----------------------------------------------------


def test_ctrl_c_at_any_request_then_resume(tmp_path, monkeypatch, capsys, subtests):
    # One uninterrupted run gives the requests to interrupt at, so this follows the flow.
    reference = FakeSpotify()
    code, out = Harness(tmp_path / "reference", monkeypatch, capsys).run(reference, answers=["1"])
    assert code == 0, out

    for n in range(1, reference.request_count + 1):
        with subtests.test(n=n, request=reference.calls[n - 1]):
            check_ctrl_c_then_resume(Harness(tmp_path / str(n), monkeypatch, capsys), n, reference)


def check_ctrl_c_then_resume(harness, n, reference):
    first = FakeSpotify(fail_at=n, fail_with=KeyboardInterrupt())
    code, out = harness.run(first, answers=["1"])
    assert code == errors.EXIT_CANCELLED, out

    if not harness.state_path.exists():
        # Interrupted before anything was worth saving (signing in, finding the playlist).
        assert reference.calls[n - 1] in ("me", "playlists", "create"), out
        assert "nothing was saved" in out, out
        return
    assert "Progress saved to" in out

    second = FakeSpotify()
    code, out = harness.run(second, answers=["y", "1"])
    assert code == 0, out
    # Adding is the last request, so nothing was added before the interruption,
    # and the resumed run adds every track exactly once.
    assert first.added == []
    assert second.added == reference.added
    # No completed request is sent again (signing in always is).
    completed_before = set(first.calls[:-1]) - {"me"}
    assert not completed_before & set(second.calls)
    assert not harness.state_path.exists()


def test_ctrl_c_at_the_artist_choice_asks_again_on_resume(harness):
    code, out = harness.run(FakeSpotify(), answers=["^C"])
    assert code == errors.EXIT_CANCELLED, out
    assert not any(op["op"] == "pick" for op in harness.saved()["operations"])

    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y", "2"])
    assert code == 0, out
    assert "Select artist" in out
    assert "search:artist:Gamma" not in resumed.calls  # the search result was saved


def test_an_answered_artist_choice_is_not_asked_again(harness):
    harness.interrupt_on("albums:g1")  # after Gamma's choice
    assert any(op["op"] == "pick" for op in harness.saved()["operations"])

    code, out = harness.run(FakeSpotify(), answers=["y"])
    assert code == 0, out
    assert "Select artist" not in out
    assert "earlier choice" in out


def test_resume_uses_the_saved_inputs_even_if_the_lineup_changed(harness):
    harness.interrupt_on("albums:a1")
    harness.lineup.write_text("Alpha\nBeta\n")

    code, out = harness.run(FakeSpotify(), answers=["y", "1"])
    assert code == 0, out
    assert "[5/5]" in out


def test_the_timer_counts_running_time_across_sessions(harness, monkeypatch):
    # A fake clock: each request takes 10 seconds.
    clock = [0.0]
    monkeypatch.setattr(run_state.time, "monotonic", lambda: clock[0])

    def tick():
        clock[0] += 10

    code, out = harness.run(
        FakeSpotify(fail_on="search:artist:Beta", fail_with=KeyboardInterrupt(), on_request=tick),
        answers=["1"],
    )
    assert code == errors.EXIT_CANCELLED, out
    assert "Time so far:" in out
    first = harness.saved()
    assert first["elapsed_seconds"] == 80  # 8 requests
    assert first["sessions"] == 1

    clock[0] += 1000  # stopped: not counted

    code, out = harness.run(FakeSpotify(on_request=tick), answers=["y", "1"])
    assert code == 0, out
    assert "Ran for 1m 20s so far" in out
    assert "over 2 sessions" in out
    assert "Time since the first start" in out


# --- The resume prompt --------------------------------------------------------


def test_every_lookup_uses_the_market_setting(harness, monkeypatch):
    monkeypatch.setenv("MARKET", "GB")
    fake = FakeSpotify()
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert {kind for kind, _ in fake.markets} == {"search", "albums", "tracks"}
    assert {market for _, market in fake.markets} == {"GB"}


def test_a_resumed_run_keeps_its_market_and_says_so(harness, monkeypatch):
    monkeypatch.setenv("MARKET", "GB")
    harness.interrupt_on("albums:a1")

    monkeypatch.setenv("MARKET", "US")
    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert "(MARKET is now US, but resuming keeps the saved run's market, GB" in out
    assert resumed.markets and {market for _, market in resumed.markets} == {"GB"}


def test_the_resume_prompt_has_no_market_note_when_it_is_unchanged(harness):
    harness.interrupt_on("albums:a1")
    code, out = harness.run(FakeSpotify(), answers=["y", "1"])
    assert code == 0, out
    assert "MARKET is now" not in out


def test_prompt_asks_again_until_y_or_n_and_n_starts_fresh(harness):
    harness.interrupt_on("albums:a1")

    fresh = FakeSpotify()
    code, out = harness.run(fresh, ["--playlist", "Other PL"], answers=["", "maybe", "n", "1"])
    assert code == 0, out
    assert out.count("Please type y or n.") == 2
    assert 'existing playlist "Test PL"' in out and 'You asked for "Other PL"' in out
    assert "Discarded" in out
    assert fresh.calls[0] == "me" and "playlists" in fresh.calls


def test_y_resumes_the_saved_playlist_even_with_another_name(harness):
    harness.interrupt_on("albums:a1")

    resumed = FakeSpotify()
    code, out = harness.run(resumed, ["--playlist", "Other PL"], answers=["y", "1"])
    assert code == 0, out
    assert "playlists" not in resumed.calls
    assert 'Resuming the run for "Test PL"' in out


def test_end_of_input_at_the_prompt_changes_nothing(harness):
    harness.interrupt_on("albums:a1")
    before = harness.state_path.read_text()

    code, out = harness.run(FakeSpotify(), answers=[])
    assert code == errors.EXIT_ERROR, out
    assert harness.state_path.read_text() == before


def test_resume_flag_skips_the_prompt(harness):
    harness.interrupt_on("albums:a1")
    code, out = harness.run(FakeSpotify(), ["--resume"], answers=["1"])
    assert code == 0, out
    assert "Resuming (--resume)" in out


def test_discard_flag_skips_the_prompt(harness):
    harness.interrupt_on("albums:a1")
    code, out = harness.run(FakeSpotify(), ["--discard"], answers=["1"])
    assert code == 0, out
    assert "Discarding the saved run (--discard)" in out


def test_without_a_terminal_it_resumes(harness):
    harness.interrupt_on("albums:a1")
    harness.stdin.interactive = False
    code, out = harness.run(FakeSpotify(), answers=["1"])
    assert code == 0, out
    assert "No terminal to ask in" in out


def test_a_same_named_lineup_in_another_folder_shows_both_paths(harness, tmp_path):
    harness.interrupt_on("albums:a1")
    other = tmp_path / "other" / "lineup.txt"
    other.parent.mkdir()
    other.write_text("Delta\n")

    code, out = harness.run(FakeSpotify(), answers=["n"], lineup=other)
    assert code == 0, out
    assert "you passed" in out


# --- Rate limits --------------------------------------------------------------


def test_a_429_saves_progress_and_exits_75(harness):
    code, out = harness.run(
        FakeSpotify(fail_on="search:artist:Beta", fail_with=rate_limit_error()), answers=["1"]
    )
    assert code == errors.EXIT_RATE_LIMITED, out

    operations = harness.saved()["operations"]
    last = operations[-1]
    assert last["op"] == "rate_limited"
    assert last["retry_after_seconds"] == 3600 and last["not_before"]
    assert last["request"] == "searching for Beta"  # request 8, the step it stopped on
    assert sum(op["op"] == "search" for op in operations) == 1  # the failed request isn't logged
    assert harness.marker.exists()


def test_runs_before_the_wait_is_over_send_nothing(harness):
    harness.run(
        FakeSpotify(fail_on="search:artist:Beta", fail_with=rate_limit_error()), answers=["1"]
    )
    before = harness.state_path.read_text()

    fake = FakeSpotify()
    code, out = harness.run(fake, ["--resume"], answers=["1"])
    assert code == errors.EXIT_RATE_LIMITED, out
    assert fake.request_count == 0
    assert harness.state_path.read_text() == before

    code, out = harness.run(FakeSpotify(), ["--discard"], answers=["1"])
    assert code == errors.EXIT_RATE_LIMITED, out
    assert harness.state_path.exists()

    code, out = harness.run(FakeSpotify(), ["--dry-run"])
    assert code == 0, out
    assert "Rate limit: Spotify asked to wait" in out
    assert "Interrupted run" in out


def test_after_the_wait_the_run_resumes_with_the_429_request(harness):
    harness.run(
        FakeSpotify(fail_on="search:artist:Beta", fail_with=rate_limit_error()), answers=["1"]
    )
    allow_requests_again(harness)

    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert resumed.calls[1] == "search:artist:Beta"
    assert "rate limit (429)" in out
    assert not harness.marker.exists()


def test_a_429_without_retry_after_is_logged_but_not_blocking(harness):
    code, out = harness.run(
        FakeSpotify(fail_on="search:artist:Beta", fail_with=rate_limit_error(retry_after=None)),
        answers=["1"],
    )
    assert code == errors.EXIT_RATE_LIMITED, out
    assert harness.saved()["operations"][-1]["not_before"] is None
    assert not harness.marker.exists()

    code, out = harness.run(FakeSpotify(), answers=["y", "1"])
    assert code == 0, out


def test_a_429_on_the_first_request_saves_the_inputs(harness):
    code, out = harness.run(
        FakeSpotify(fail_on="me", fail_with=rate_limit_error(retry_after="5")), answers=["1"]
    )
    assert code == errors.EXIT_RATE_LIMITED, out
    assert [op["op"] for op in harness.saved()["operations"]] == ["rate_limited"]
    assert harness.saved()["operations"][0]["request"] == "signing in"
    assert "while signing in" in out


def test_a_429_at_the_add_step_resumes_with_only_the_add(harness, expected_tracks):
    code, out = harness.run(
        FakeSpotify(fail_on="add", fail_with=rate_limit_error(retry_after="0")),
        answers=["1"],
    )
    assert code == errors.EXIT_RATE_LIMITED, out

    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y"])
    assert code == 0, out
    assert resumed.calls == ["me", "add"]
    assert resumed.added == expected_tracks


def spotify_error(status):
    return spotipy.SpotifyException(status, -1, f"HTTP {status}")


def test_a_refused_artist_request_skips_the_artist(harness):
    code, out = harness.run(
        FakeSpotify(fail_on="search:artist:Beta", fail_with=spotify_error(404)), answers=["1"]
    )
    assert code == 0, out
    assert "  - Beta (Spotify error)" in out  # listed with the skipped artists


def test_a_server_error_stops_and_the_next_run_retries_the_artist(harness, expected_tracks):
    code, out = harness.run(
        FakeSpotify(fail_on="albums:b1", fail_with=spotify_error(500)), answers=["1"]
    )
    assert code == errors.EXIT_ERROR, out
    assert "The next run retries Beta." in out
    keys = [op.get("key") for op in harness.saved()["operations"]]
    assert run_state.done_key(0) in keys and run_state.done_key(1) not in keys

    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert resumed.calls[:2] == ["me", "albums:b1"]  # Beta's search was already logged
    assert resumed.added == expected_tracks


def test_a_skipped_artist_is_not_retried_on_resume(harness):
    first = FakeSpotify(fail_on="search:artist:Beta", fail_with=spotify_error(404))

    def interrupt_later():
        # Runs before each request is logged, so calls[-1] is the one before it.
        if first.calls[-1:] == ["search:artist:Beta"]:
            raise KeyboardInterrupt

    first.on_request = interrupt_later
    code, out = harness.run(first, answers=["1"])
    assert code == errors.EXIT_CANCELLED, out

    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert "search:artist:Beta" not in resumed.calls


# --- Request logs -------------------------------------------------------------


def your_playlist(name, number):
    return {
        "id": f"p{number}",
        "name": name,
        "external_urls": {"spotify": f"https://x/p{number}"},
        "owner": {"id": "me"},
        "public": True,
    }


OTHER_PLAYLISTS = [your_playlist(f"Other {n}", n) for n in range(100)]


def artist_section(out, number):
    """The output for the artist at 1-based `number` in LINEUP."""
    start = out.index(f"[{number}/{len(LINEUP)}]")
    end = out.find(f"[{number + 1}/{len(LINEUP)}]", start)
    return out[start : end if end != -1 else None]


def test_each_page_of_playlists_without_a_match_is_logged(harness):
    fake = FakeSpotify(playlist_pages=[OTHER_PLAYLISTS[:50], OTHER_PLAYLISTS[50:]])
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert "Checked your playlists 1-50: no match" in out
    assert "Checked your playlists 51-100: no match" in out
    assert "Created playlist: Test PL" in out


def test_a_match_on_the_second_page_logs_only_the_first(harness):
    fake = FakeSpotify(playlist_pages=[OTHER_PLAYLISTS[:50], [your_playlist("Test PL", 999)]])
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert out.count("Checked your playlists") == 1
    assert "Found existing playlist: Test PL" in out


ALPHA_TWO_PAGES = {
    "a1": [
        [{"id": "a1-p1", "name": "First", "release_date": "2026-02-01"}],
        [{"id": "a1-p2", "name": "Second", "release_date": "2026-01-01"}],
    ]
}


def test_each_page_of_singles_is_logged(harness):
    code, out = harness.run(FakeSpotify(album_pages=ALPHA_TWO_PAGES), answers=["1"])
    assert code == 0, out
    alpha = artist_section(out, 1)
    assert "Listing singles (page 1)..." in alpha
    assert "Listing singles (page 2)..." in alpha


def test_the_step_names_the_page_of_singles(harness):
    # Alpha's page 2 is the run's first "next" request.
    fake = FakeSpotify(album_pages=ALPHA_TWO_PAGES, fail_on="next", fail_with=rate_limit_error())
    code, out = harness.run(fake, answers=["1"])
    assert code == errors.EXIT_RATE_LIMITED, out
    assert harness.saved()["operations"][-1]["request"] == "listing singles for Alpha (page 2)"


def alpha_tracks(fake):
    return [uri for uri in fake.added if uri.startswith("spotify:track:a1-")]


def test_tracks_are_collected_across_pages_of_singles(harness):
    fake = FakeSpotify(album_pages=ALPHA_TWO_PAGES)
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    # Both tracks of the newest single on page 1, then one from page 2 for the limit of 3.
    assert alpha_tracks(fake) == [
        "spotify:track:a1-p1-0",
        "spotify:track:a1-p1-1",
        "spotify:track:a1-p2-0",
    ]


def test_ctrl_c_between_pages_resumes_without_fetching_page_1_again(harness):
    uninterrupted = FakeSpotify(album_pages=ALPHA_TWO_PAGES)
    harness.run(uninterrupted, answers=["1"])

    first = FakeSpotify(album_pages=ALPHA_TWO_PAGES, fail_on="next", fail_with=KeyboardInterrupt())
    code, out = harness.run(first, answers=["1"])
    assert code == errors.EXIT_CANCELLED, out

    resumed = FakeSpotify(album_pages=ALPHA_TWO_PAGES)
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert resumed.calls[:2] == ["me", "next"]  # straight to page 2
    assert "albums:a1" not in resumed.calls
    assert resumed.added == uninterrupted.added


def test_an_artist_whose_singles_run_out_gets_fewer_tracks(harness):
    one_single = {"a1": [[{"id": "a1-only", "name": "Only", "release_date": "2026"}]]}
    fake = FakeSpotify(album_pages=one_single)
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert alpha_tracks(fake) == ["spotify:track:a1-only-0", "spotify:track:a1-only-1"]


def test_tracks_by_other_artists_are_left_out(harness):
    fake = FakeSpotify(uncredited={"a1-new"})
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert alpha_tracks(fake) == ["spotify:track:a1-old-0", "spotify:track:a1-old-1"]


def test_an_artist_credited_on_none_of_its_singles_gets_no_tracks(harness):
    fake = FakeSpotify(uncredited={"a1-new", "a1-old"})
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert "No singles found." in artist_section(out, 1)
    assert alpha_tracks(fake) == []


def test_a_track_on_two_of_an_artists_singles_is_added_once(harness):
    fake = FakeSpotify(same_tracks_as={"a1-old": "a1-new"})
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert alpha_tracks(fake) == ["spotify:track:a1-new-0", "spotify:track:a1-new-1"]
    assert out.count("+ a1-new 0 (") == 1  # listed once, too


def test_a_song_reissued_on_another_single_is_skipped(harness):
    # Same titles and artists on a second single, with new track IDs: the repeats
    # don't count toward the limit, so the run goes on to a third single.
    pages = {
        "a1": [
            [
                {"id": "a1-new", "name": "New", "release_date": "2026-02"},
                {"id": "a1-pack", "name": "Pack", "release_date": "2026-01"},
                {"id": "a1-old", "name": "Old", "release_date": "2020"},
            ]
        ]
    }
    fake = FakeSpotify(album_pages=pages, same_songs_as={"a1-pack": "a1-new"})
    code, out = harness.run(fake, answers=["1"])  # TRACK_LIMIT is 3 in tests
    assert code == 0, out
    assert alpha_tracks(fake) == [
        "spotify:track:a1-new-0",
        "spotify:track:a1-new-1",
        "spotify:track:a1-old-0",
    ]
    assert "= a1-new 0 (repeat, skipped)" in artist_section(out, 1)


def test_skip_remixes_leaves_out_remixes(harness, monkeypatch):
    # The newest single is all remixes; they don't count toward the limit.
    monkeypatch.setenv("SKIP_REMIXES", "1")
    fake = FakeSpotify(same_songs_as={"a1-new": "Song - Koven Remix"})
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert alpha_tracks(fake) == ["spotify:track:a1-old-0", "spotify:track:a1-old-1"]
    assert "= Song - Koven Remix 0 (remix, skipped)" in artist_section(out, 1)
    assert "Remixes: skipped (SKIP_REMIXES=1)" in out


def test_remixes_are_kept_by_default(harness):
    fake = FakeSpotify(same_songs_as={"a1-new": "Song - Koven Remix"})
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert "spotify:track:a1-new-0" in alpha_tracks(fake)
    assert "remix, skipped" not in out


def test_a_resumed_run_keeps_its_skip_remixes_and_says_so(harness, monkeypatch):
    monkeypatch.setenv("SKIP_REMIXES", "1")
    harness.interrupt_on("albums:a1")

    monkeypatch.setenv("SKIP_REMIXES", "0")
    resumed = FakeSpotify(same_songs_as={"a1-new": "Song - Koven Remix"})
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert (
        "(SKIP_REMIXES is now 0, but resuming keeps the saved run's setting, remixes skipped" in out
    )
    assert "spotify:track:a1-new-0" not in alpha_tracks(resumed)


def test_a_track_found_for_two_artists_is_added_once(harness):
    fake = FakeSpotify(same_tracks_as={"b1-new": "a1-new"})
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert fake.added.count("spotify:track:a1-new-0") == 1
    assert len(fake.added) == len(set(fake.added))


def test_a_single_with_no_tracks_by_the_artist_is_logged(harness):
    code, out = harness.run(FakeSpotify(uncredited={"a1-new"}), answers=["1"])
    assert code == 0, out
    assert 'No tracks credited to Alpha on "New"' in out


def test_a_resume_logs_no_request_for_work_from_the_saved_run(harness):
    harness.interrupt_on("tracks:a1-new")  # Alpha's singles page is saved
    code, out = harness.run(FakeSpotify(), answers=["y", "1"])
    assert code == 0, out
    assert "Listing singles" not in artist_section(out, 1)


def test_each_add_batch_is_logged(tmp_path, capsys, run_inputs):
    run = playlist_run.PlaylistRun(RunState(tmp_path / "s.json", run_inputs), None)
    run.sp = FakeSpotify()
    run.add_tracks_to_playlist("pl1", [f"spotify:track:{n}" for n in range(120)])
    out = capsys.readouterr().out
    assert "Added tracks 1-100 of 120" in out
    assert "Added tracks 101-120 of 120" in out


def test_a_cost_constant_changes_the_dry_run_table_and_the_estimate(harness, monkeypatch):
    monkeypatch.setattr(estimate, "SEARCH", 2)
    low, high = estimate.request_estimate(len(LINEUP), 3)
    assert (low, high) == (23, 34)  # 5 more each than with SEARCH = 1: one per artist

    code, out = harness.run(FakeSpotify(), ["--dry-run"])
    assert code == 0, out
    search_row = next(line for line in out.splitlines() if 'a. Search "artist:' in line)
    assert search_row.endswith("2 requests")
    assert f"about {low}-{high} if every artist is found (6 requests per artist at most)" in out


# --- Other errors -------------------------------------------------------------


def test_a_network_error_exits_1_and_keeps_progress(harness):
    error = requests.exceptions.ConnectionError("boom")
    code, out = harness.run(FakeSpotify(fail_on="albums:a1", fail_with=error), answers=["1"])
    assert code == errors.EXIT_ERROR, out
    assert "Progress saved" in out
    assert harness.state_path.exists()


def test_an_unexpected_error_keeps_progress_and_shows_its_traceback(harness):
    with pytest.raises(ValueError, match="a bug"):
        harness.run(FakeSpotify(fail_on="albums:a1", fail_with=ValueError("a bug")), answers=["1"])
    out = harness.capsys.readouterr().out
    assert "Unexpected error while listing singles for Alpha" in out
    assert "Progress saved" in out
    assert harness.state_path.exists()


def test_an_error_at_the_add_step_exits_1_and_keeps_progress(harness):
    error = spotipy.SpotifyException(403, -1, "forbidden")
    code, out = harness.run(FakeSpotify(fail_on="add", fail_with=error), answers=["1"])
    assert code == errors.EXIT_ERROR, out
    assert harness.state_path.exists()
    assert "The next run retries" not in out  # every artist was done


def write_saved_before_run_inputs(harness, fixture, drop=None):
    """Save the pre-RunInputs fixture as this harness's interrupted run."""
    data = json.loads(fixture.read_text())
    data["inputs"]["lineup_file"] = str(harness.lineup)
    data["inputs"]["lineup_file_resolved"] = str(harness.lineup.resolve())
    if drop:
        del data["inputs"][drop]
    harness.state_path.parent.mkdir(parents=True, exist_ok=True)
    harness.state_path.write_text(json.dumps(data))


def test_a_run_saved_before_run_inputs_resumes(harness, expected_tracks, saved_before_run_inputs):
    write_saved_before_run_inputs(harness, saved_before_run_inputs)
    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert "search:artist:Alpha" not in resumed.calls  # done in the saved run
    assert resumed.added == expected_tracks
    assert {market for _, market in resumed.markets} == {"US"}  # the saved run's market


def test_a_saved_run_missing_an_input_stops_before_any_request(harness, saved_before_run_inputs):
    write_saved_before_run_inputs(harness, saved_before_run_inputs, drop="market")
    fake = FakeSpotify()
    code, out = harness.run(fake)
    assert code == errors.EXIT_ERROR, out
    assert "the saved inputs have no 'market'" in out
    assert "to start over" in out
    assert fake.calls == []
    assert harness.state_path.exists()


def test_a_corrupt_state_file_is_reported(harness):
    harness.state_path.parent.mkdir(parents=True)
    harness.state_path.write_text("{not json")
    code, out = harness.run(FakeSpotify())
    assert code == errors.EXIT_ERROR, out
    assert "Delete" in out


# --- Playlist checks ----------------------------------------------------------

SOMEONE_ELSES = {
    "id": "x",
    "name": "test pl",
    "external_urls": {"spotify": "u"},
    "owner": {"id": "someone", "display_name": "Someone"},
    "public": False,
}


def test_a_playlist_you_dont_own_is_refused_before_any_search(harness):
    fake = FakeSpotify(playlists=[SOMEONE_ELSES])
    code, out = harness.run(fake)
    assert code == errors.EXIT_ERROR, out
    assert "belongs to Someone" in out
    assert "Unexpected error" not in out  # a LineupError isn't caught by run()'s catch-all
    assert not any(call.startswith("search") for call in fake.calls)
    assert not harness.state_path.exists()


def test_a_new_playlist_is_created_public(harness):
    # Spotify ignores a request for a private playlist, so the script doesn't make one.
    fake = FakeSpotify()
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert fake.created == [
        {
            "name": "Test PL",
            "public": True,
            "collaborative": False,
            "description": "playlist generated from github.com/santannajade/lineup",
        }
    ]


@pytest.mark.parametrize("public", [True, False])
def test_your_own_playlist_is_added_to_public_or_private(harness, public):
    mine = dict(SOMEONE_ELSES, owner={"id": "me"}, public=public, id="mine")
    fake = FakeSpotify(playlists=[mine])
    code, out = harness.run(fake, answers=["1"])
    assert code == 0, out
    assert "create" not in fake.calls
    assert len(fake.added) == EXPECTED_TRACK_COUNT


# --- Photo and description (new playlists only) -------------------------------


@pytest.fixture
def photo(tmp_path):
    from PIL import Image

    path = tmp_path / "poster.jpg"
    Image.new("RGB", (300, 400), (200, 30, 60)).save(path)
    return path


def test_a_new_playlist_gets_the_description_and_cover(harness, photo):
    fake = FakeSpotify()
    code, out = harness.run(
        fake, ["--photo", str(photo), "--description", "Fresh Start 2027"], answers=["1"]
    )
    assert code == 0, out
    assert fake.created[0]["description"] == "Fresh Start 2027"
    assert [playlist_id for playlist_id, _ in fake.covers] == ["pl1"]
    assert fake.calls[-2:] == ["add", "cover"]  # the cover goes on after the tracks


def test_an_existing_playlist_skips_photo_and_description_with_a_note(harness, photo):
    mine = dict(SOMEONE_ELSES, owner={"id": "me"}, id="mine")
    fake = FakeSpotify(playlists=[mine])
    code, out = harness.run(
        fake, ["--photo", str(photo), "--description", "New text"], answers=["1"]
    )
    assert code == 0, out
    assert "create" not in fake.calls and "cover" not in fake.calls
    assert "PHOTO and DESCRIPTION only apply to a new playlist" in out
    assert len(fake.added) == EXPECTED_TRACK_COUNT


def test_the_default_description_on_an_existing_playlist_needs_no_note(harness):
    mine = dict(SOMEONE_ELSES, owner={"id": "me"}, id="mine")
    code, out = harness.run(FakeSpotify(playlists=[mine]), answers=["1"])
    assert code == 0, out
    assert "only apply to a new playlist" not in out


def test_a_missing_photo_stops_before_any_request(harness, tmp_path):
    fake = FakeSpotify()
    code, out = harness.run(fake, ["--photo", str(tmp_path / "nope.jpg")])
    assert code == errors.EXIT_ERROR, out
    assert "photo not found" in out
    assert fake.request_count == 0
    assert not harness.state_path.exists()


def test_a_refused_cover_warns_and_the_run_still_finishes(harness, photo):
    error = spotipy.SpotifyException(400, -1, "bad image")
    fake = FakeSpotify(fail_on="cover", fail_with=error)
    code, out = harness.run(fake, ["--photo", str(photo)], answers=["1"])
    assert code == 0, out
    assert "Spotify refused the cover image (400)" in out
    assert len(fake.added) == EXPECTED_TRACK_COUNT
    assert not harness.state_path.exists()


def test_a_429_at_the_cover_resumes_with_only_the_cover(harness, photo):
    code, out = harness.run(
        FakeSpotify(fail_on="cover", fail_with=rate_limit_error(retry_after="0")),
        ["--photo", str(photo)],
        answers=["1"],
    )
    assert code == errors.EXIT_RATE_LIMITED, out

    resumed = FakeSpotify()
    code, out = harness.run(resumed, ["--photo", str(photo)], answers=["y"])
    assert code == 0, out
    assert resumed.calls == ["me", "cover"]


def test_a_photo_removed_before_resuming_warns_and_finishes(harness, photo):
    harness.run(
        FakeSpotify(fail_on="search:artist:Beta", fail_with=KeyboardInterrupt()),
        ["--photo", str(photo)],
        answers=["1"],
    )
    photo.unlink()

    # Resuming uses the saved inputs, so the run doesn't need --photo again.
    resumed = FakeSpotify()
    code, out = harness.run(resumed, answers=["y", "1"])
    assert code == 0, out
    assert "the cover wasn't set: photo not found" in out
    assert "cover" not in resumed.calls


def test_a_bad_description_stops_before_any_request(harness):
    fake = FakeSpotify()
    code, out = harness.run(fake, ["--description", 'Fresh "Start"'])
    assert code == errors.EXIT_ERROR, out
    assert "aren't allowed" in out
    assert fake.request_count == 0
    assert not harness.state_path.exists()
