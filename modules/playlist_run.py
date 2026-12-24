"""A real playlist run (PlaylistRun), and the helpers it shares with playlist.py."""

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

import requests
import spotipy
from spotipy.oauth2 import SpotifyOauthError

from modules.config import RATE_LIMIT_MARKER, Config
from modules.cover import prepare_cover
from modules.enums import ArtistErrorKind, ArtistResult
from modules.errors import EXIT_CANCELLED, LineupError, RateLimited
from modules.estimate import (
    describe_elapsed,
    describe_time,
    format_duration,
    format_time,
    request_estimate,
)
from modules.lineup_file import same_name
from modules.run_state import (
    COVER_KEY,
    PLAYLIST_KEY,
    Entry,
    RunState,
    add_key,
    done_key,
    pick_key,
    search_key,
    singles_key,
    tracks_key,
    write_rate_limit,
)
from modules.spotify_client import (
    ADD_BATCH_SIZE,
    PLAYLISTS_PAGE_SIZE,
    SINGLES_PAGE_SIZE,
    PacedSession,
    artist_error_kind,
    initialize_spotify,
    is_rate_limit,
    wait_with_countdown,
)


def start_keep_awake() -> bool:
    """
    Keep the computer from idle-sleeping while this process runs, using macOS's
    built-in caffeinate (other systems don't have it). `-w <pid>` makes caffeinate exit on its own when this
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


def display_path(path: str | Path) -> str:
    """A path relative to the current folder when it's inside it."""
    try:
        return str(Path(path).resolve().relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def playlist_refused(playlist: dict[str, Any]) -> LineupError:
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


def get_or_create_playlist(
    sp: spotipy.Spotify, user_id: str, playlist_name: str, description: str = ""
) -> tuple[dict[str, Any], bool]:
    """
    Find an existing playlist by name (case-insensitive) and check it's
    yours. Create one if there's no match.

    New playlists are public: Spotify's API ignores `public: false` when
    creating a playlist (checked 2026-12-21), so this doesn't ask for private.
    Make one private in the Spotify app if you want; the script works on both.

    Returns (playlist object, whether it was created).
    """

    print(f"Looking for playlist: {playlist_name}")

    # These include playlists you follow, hence the owner check on a match.
    playlists = sp.current_user_playlists(limit=PLAYLISTS_PAGE_SIZE)
    checked = 0

    while playlists:
        for playlist in playlists["items"]:
            if same_name(playlist["name"], playlist_name):
                print(f"Found existing playlist: {playlist['name']}")
                if playlist["owner"]["id"] != user_id:
                    raise playlist_refused(playlist)
                return playlist, False

        count = len(playlists["items"])
        if count:
            print(f"  Checked your playlists {checked + 1}-{checked + count}: no match")
        elif not checked:
            print("  Checked your playlists: you have none")
        checked += count

        if playlists["next"]:
            playlists = sp.next(playlists)
        else:
            break

    print(f"Playlist not found. Creating: {playlist_name}")

    playlist = sp.current_user_playlist_create(
        name=playlist_name, public=True, collaborative=False, description=description
    )

    print(f"Created playlist: {playlist_name}")

    return playlist, True


def release_date_key(album: dict[str, Any]) -> tuple[int, ...]:
    """Sort key for Spotify release dates (year, month or day precision)."""
    parts = [int(part) for part in album["release_date"].split("-")]
    return tuple((parts + [1, 1])[:3])


def describe_result(entry: Entry) -> str:
    result = ArtistResult(entry["result"])
    if result.is_matched:
        count = len(entry["tracks"])
        return f"{entry['match']['name']}, {count} track{'s' if count != 1 else ''}"
    return {
        ArtistResult.NOT_FOUND: "not found on Spotify",
        ArtistResult.SKIPPED: "skipped by you",
        ArtistResult.ERROR: "Spotify error",
    }[result]


def run_progress(state: RunState) -> tuple[int, int, str | None]:
    """A saved run's progress: (artists done, artists skipped, next artist)."""

    lineup = state.inputs.lineup
    done = [state.get(done_key(i)) for i in range(len(lineup))]
    finished = [entry for entry in done if entry is not None]
    skipped = [entry for entry in finished if not ArtistResult(entry["result"]).is_matched]
    next_name = next((lineup[i] for i, entry in enumerate(done) if entry is None), None)
    return len(finished), len(skipped), next_name


def remaining_estimate(state: RunState) -> tuple[int, int]:
    """(low, high) requests left in a run: the artists not done yet, the playlist
    lookup if it hasn't happened, and the cover if one was asked for and not uploaded."""

    done, _, _ = run_progress(state)
    return request_estimate(
        len(state.inputs.lineup) - done,
        state.inputs.track_limit_per_artist,
        playlist_known=state.get(PLAYLIST_KEY) is not None,
        cover=bool(state.inputs.photo) and state.get(COVER_KEY) is None,
    )


def progress_note(state: RunState) -> str:
    if state.exists():
        # Save again so the timer includes the time since the last logged step.
        state.save()
        return (
            f"Progress saved to {display_path(state.path)}. "
            "Run the same command again to resume.\n"
            f"Time so far: {describe_elapsed(state)}."
        )
    return "Nothing had been done yet, so nothing was saved."


@dataclass(frozen=True)
class RunOutcome:
    """What a finished run did, for its summary."""

    playlist: dict
    results: list[dict]
    track_uris: list[str]


# Spotify titles put a version after " - " or in brackets ("Song - Koven Remix",
# "Song (Koven Remix)"). Only that part is checked, so a song called "Remix Me"
# isn't a remix.
REMIX_VERSION = re.compile(r"(?: - |[(\[])[^)\]]*\bremix(?:es|ed)?\b", re.IGNORECASE)


def is_remix(title: str) -> bool:
    return REMIX_VERSION.search(title) is not None


def song_key(track: dict[str, Any]) -> tuple[str, frozenset[str]]:
    """
    What makes two tracks the same song: the title, ignoring case and surrounding
    spaces, and the same artists. Artists reissue a song on several singles (a
    remix alone and in a remix pack), each copy with its own track ID. Tracks
    saved by older runs have no artist IDs, so those match on the title alone.
    """

    return track["name"].strip().casefold(), frozenset(track.get("artists", ()))


class PlaylistRun:
    """
    One real run: everything that sends requests or changes the state file.
    It holds what changes while the run goes on: the Spotify client once
    signed in, and the step it's on (`current_step`), which the pacing
    countdown, the rate-limit log and the error messages name.
    """

    def __init__(self, state: RunState, config: Config) -> None:
        self.state = state
        self.config = config
        self.sp: Any = None  # the spotipy client, once execute() signs in
        self.session: PacedSession | None = None
        self.current_step = "starting"
        self.current_artist: str | None = None  # set while an artist is being looked up
        self.estimate: tuple[int, int] | None = None  # (low, high), as print_intro showed it

    def set_step(self, text: str) -> None:
        self.current_step = text

    def wait(self, seconds: float) -> None:
        """The pacing wait between requests, showing the step it's waiting to do."""
        wait_with_countdown(seconds, self.current_step)

    def playlist_step(self, user_id: str) -> Entry:
        """Find or create the playlist once per run; a resumed run reuses the log."""

        entry = self.state.get(PLAYLIST_KEY)
        if entry is None:
            self.set_step("finding the playlist")
            playlist, created = get_or_create_playlist(
                self.sp, user_id, self.state.inputs.playlist_name, self.state.inputs.description
            )
            entry = self.state.record(
                "playlist",
                PLAYLIST_KEY,
                id=playlist["id"],
                name=playlist["name"],
                url=playlist["external_urls"]["spotify"],
                created=created,
            )
        else:
            print(f"Playlist (from the saved run): {entry['name']}")
        return entry

    def search_artist(self, index: int, artist_name: str) -> list[dict[str, Any]]:
        """Search Spotify for an artist; returns the candidates as {id, name}."""

        key = search_key(index)
        entry = self.state.get(key)
        if entry is None:
            self.set_step(f"searching for {artist_name}")
            print("  Searching Spotify...")
            results = self.sp.search(
                q=f"artist:{artist_name}", type="artist", limit=10, market=self.state.inputs.market
            )
            candidates = [{"id": c["id"], "name": c["name"]} for c in results["artists"]["items"]]
            entry = self.state.record("search", key, artist=artist_name, candidates=candidates)
        return entry["candidates"]

    def choose_artist(
        self, index: int, artist_name: str, candidates: list[dict[str, Any]]
    ) -> tuple[dict[str, Any] | None, ArtistResult]:
        """
        An exact (case-insensitive) match is accepted automatically. Otherwise the
        top candidates are listed and the operator picks one or skips; that answer
        is logged, so a resumed run doesn't ask again.

        Returns (artist {id, name} or None, how), where how is an ArtistResult.
        """

        if not candidates:
            print("  No Spotify results found. Skipping.")
            return None, ArtistResult.NOT_FOUND

        for candidate in candidates:
            if same_name(candidate["name"], artist_name):
                print(f"  Matched: {candidate['name']}")
                return candidate, ArtistResult.EXACT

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
            return None, ArtistResult.SKIPPED

        print(f"  Matched: {entry['choice']['name']}")
        return entry["choice"], ArtistResult.PICKED

    def latest_single_tracks(
        self, index: int, artist: dict[str, Any], track_limit: int
    ) -> list[str]:
        """
        Collect up to `track_limit` track URIs from an artist's newest singles.

        Goes through singles newest first and stops as soon as enough tracks are
        collected, so only the Spotify requests actually needed are made. Only
        tracks credited to this artist are included. Every page of singles and
        every single's tracks is logged, so a resumed run picks up mid-artist.
        """

        artist_id = artist["id"]
        track_uris: dict[str, None] = {}  # used as an ordered set: each track once
        songs: set[tuple[str, frozenset[str]]] = set()  # song_key of each track taken
        page_number = 0
        next_url = None

        while len(track_uris) < track_limit:
            key = singles_key(index, page_number)
            page = self.state.get(key)
            if page is None:
                self.set_step(f"listing singles for {artist['name']} (page {page_number + 1})")
                print(f"  Listing singles (page {page_number + 1})...")
                if page_number == 0:
                    result = self.sp.artist_albums(
                        artist_id,
                        include_groups="single",
                        country=self.state.inputs.market,
                        limit=SINGLES_PAGE_SIZE,
                    )
                else:
                    result = self.sp.next({"next": next_url})
                page = self.state.record(
                    "singles",
                    key,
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
                    self.set_step(f'looking up the single "{single["name"]}" by {artist["name"]}')
                    result = self.sp.album_tracks(
                        single["id"], limit=50, market=self.state.inputs.market
                    )
                    credited = [
                        {
                            "uri": t["uri"],
                            "name": t["name"],
                            "artists": [a["id"] for a in t["artists"]],
                        }
                        for t in result["items"]
                        if artist_id in {a["id"] for a in t["artists"]}
                    ]
                    tracks = self.state.record(
                        "single_tracks",
                        single_key,
                        artist=artist["name"],
                        album_id=single["id"],
                        tracks=credited,
                    )
                    if not credited:
                        print(f'  No tracks credited to {artist["name"]} on "{single["name"]}"')

                for track in tracks["tracks"]:
                    if track["uri"] in track_uris:
                        continue
                    if self.state.inputs.skip_remixes and is_remix(track["name"]):
                        print(f"    = {track['name']} (remix, skipped)")
                        continue
                    if song_key(track) in songs:
                        print(f"    = {track['name']} (repeat, skipped)")
                        continue
                    track_uris[track["uri"]] = None
                    songs.add(song_key(track))
                    print(f"    + {track['name']} ({single['release_date']})")
                    if len(track_uris) >= track_limit:
                        break

            if len(track_uris) >= track_limit or not page["next"]:
                break
            next_url = page["next"]
            page_number += 1

        return list(track_uris)

    def process_artist(self, index: int, artist_name: str, track_limit: int) -> Entry:
        """
        Look up one artist and log it as done. While it runs, current_artist
        names it, so an error that stops the run can say which artist the next
        run retries.
        """

        self.current_artist = artist_name
        entry = self.look_up_artist(index, artist_name, track_limit)
        self.current_artist = None
        return entry

    def look_up_artist(self, index: int, artist_name: str, track_limit: int) -> Entry:
        """
        Look up one artist and collect its tracks, then log the artist as done.
        A Spotify error that artist_error_kind says to skip is logged as this
        artist's result, so a resume doesn't retry it. Any other error stops the
        run without logging the artist, so the next run retries it.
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
            if artist_error_kind(e) is ArtistErrorKind.RETRY:
                raise
            print(f"  Spotify error: {e}")
            return self.state.record(
                "artist_done",
                done_key(index),
                artist=artist_name,
                result=ArtistResult.ERROR,
                error=str(e),
                tracks=[],
            )

        if not uris:
            print("  No singles found.")
        return self.state.record(
            "artist_done",
            done_key(index),
            artist=artist_name,
            result=how,
            match=artist,
            tracks=uris,
        )

    def add_tracks_to_playlist(self, playlist_id: str, track_uris: list[str]) -> None:
        """
        Add tracks to a playlist in batches of up to ADD_BATCH_SIZE. Each batch is
        logged once Spotify accepts it, so a resumed run skips it.
        """

        for batch_number, start in enumerate(range(0, len(track_uris), ADD_BATCH_SIZE)):
            key = add_key(batch_number)
            if self.state.get(key) is not None:
                continue
            batch = track_uris[start : start + ADD_BATCH_SIZE]

            self.set_step("adding tracks to the playlist")
            # spotipy 2.26+ posts this to Spotify's playlists/{id}/items endpoint.
            self.sp.playlist_add_items(playlist_id, batch)
            self.state.record("add", key, batch=batch_number, count=len(batch))
            print(f"  Added tracks {start + 1}-{start + len(batch)} of {len(track_uris)}")

    def cover_step(self, playlist: Entry) -> None:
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
            print(
                f"Warning: Spotify refused the cover image ({e.http_status}): {e.msg}\n"
                "Set it in the Spotify app instead."
            )
            self.state.record("cover", COVER_KEY, ok=False, error=f"{e.http_status}")
            return
        self.state.record("cover", COVER_KEY, ok=True)

    def handle_rate_limit(self, error: spotipy.SpotifyException) -> NoReturn:
        """Log the 429 and the wait Spotify asked for, then stop (no waiting here)."""

        raw = error.headers.get("Retry-After")
        retry_after: int | None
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
        if not_before and retry_after is not None:
            lines.append(
                f"Spotify asked to wait {format_duration(retry_after)} "
                f"(until {format_time(not_before)}). Progress saved to {saved}."
            )
            lines.append(f"Run the same command again after {format_time(not_before)} to resume.")
        else:
            lines.append(f"Progress saved to {saved}. Run the same command again later to resume.")
        lines.append(f"Time so far: {describe_elapsed(self.state)}.")
        lines.append("If this keeps happening, raise SPOTIFY_REQUEST_INTERVAL_SECONDS in .env.")
        raise RateLimited("\n".join(lines))

    def run(self) -> None:
        """Run every step not done in the saved run, then print the summary."""

        self.state.start_timer()
        self.print_intro()
        with self.errors_stop_the_run():
            outcome = self.execute()
        # Finished: the state file has done its job.
        self.state.delete()
        self.print_summary(outcome)

    def print_intro(self) -> None:
        """How long the run should take, how to stop it, and keeping the computer awake."""

        low, high = self.estimate = remaining_estimate(self.state)
        interval = self.config.request_interval_seconds
        if interval > 0:
            print(
                f"Pacing: 1 Spotify request every {interval:g}s, "
                f"so this takes {describe_time(low, high, interval)}."
            )
        print(
            f"Progress is saved to {display_path(self.state.path)} after every step. "
            "Press Ctrl-C to stop; run the same command again to resume."
        )
        print("Nothing is added to the playlist until the end.")

        if self.config.keep_awake:
            if start_keep_awake():
                print(
                    "Keeping the computer awake while this runs (KEEP_AWAKE=1). "
                    "Closing the lid on battery still sleeps it."
                )
            else:
                print(
                    "KEEP_AWAKE=1, but keeping the computer awake only works on macOS "
                    "(caffeinate); it may sleep during the run."
                )

    def execute(self) -> RunOutcome:
        """The steps: sign in, the playlist, each artist, adding tracks, the cover."""

        self.set_step("signing in")
        self.sp, self.session, user_id = initialize_spotify(self.config, wait=self.wait)

        playlist = self.playlist_step(user_id)
        print(f"Playlist URL: {playlist['url']}")
        if not playlist["created"]:
            not_applied = [
                name
                for name, given in (
                    ("PHOTO", self.state.inputs.photo),
                    ("DESCRIPTION", self.state.inputs.custom_description),
                )
                if given
            ]
            if not_applied:
                print(
                    f"Note: {' and '.join(not_applied)} only apply to a new playlist, so "
                    "they're skipped for this existing one. Change them in the Spotify app."
                )

        lineup = self.state.inputs.lineup
        results = []
        for index, artist_name in enumerate(lineup):
            print(
                f"\n[{index + 1}/{len(lineup)}] {artist_name} "
                f"({format_duration(self.state.elapsed())} elapsed)"
            )
            entry = self.state.get(done_key(index))
            if entry is not None:
                print(f"  (done in the saved run: {describe_result(entry)})")
            else:
                entry = self.process_artist(
                    index, artist_name, self.state.inputs.track_limit_per_artist
                )
            results.append(entry)

        # Each track once, in the order the artists found them.
        track_uris = list(dict.fromkeys(uri for entry in results for uri in entry["tracks"]))

        if track_uris:
            print(f"\nAdding {len(track_uris)} tracks to the playlist...")
            self.add_tracks_to_playlist(playlist["id"], track_uris)

        self.cover_step(playlist)
        return RunOutcome(playlist=playlist, results=results, track_uris=track_uris)

    @contextmanager
    def errors_stop_the_run(self) -> Iterator[None]:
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
            retry = f"The next run retries {self.current_artist}.\n" if self.current_artist else ""
            raise LineupError(
                f"\n\nSpotify error while {self.current_step}: {e}\n"
                f"{retry}{progress_note(self.state)}"
            ) from e
        except (requests.exceptions.RequestException, SpotifyOauthError) as e:
            raise LineupError(
                f"\n\nError while {self.current_step}: {e}\n{progress_note(self.state)}"
            ) from e
        except Exception:
            print(f"\n\nUnexpected error while {self.current_step}. {progress_note(self.state)}\n")
            raise

    def print_summary(self, outcome: RunOutcome) -> None:
        results = outcome.results
        matched = [e for e in results if ArtistResult(e["result"]).is_matched]
        skipped = [e for e in results if not ArtistResult(e["result"]).is_matched]

        print("\n" + "=" * 60)
        print("PLAYLIST POPULATION COMPLETE")
        print("=" * 60)
        print(f"Artists matched: {len(matched)}")
        print(f"Artists skipped: {len(skipped)}")
        print(f"Tracks added: {len(outcome.track_uris)}")
        # Both are set by the time a run finishes: print_intro and execute come first.
        assert self.estimate is not None and self.session is not None
        low, high = self.estimate
        print(f"Spotify requests sent: {self.session.request_count} (estimated {low}-{high})")
        print(f"Time running: {describe_elapsed(self.state)}")
        if self.state.sessions > 1:
            since = (datetime.now() - datetime.fromisoformat(self.state.started_at)).total_seconds()
            print(f"Time since the first start: {format_duration(since)} (including time stopped)")

        if skipped:
            print("\nSkipped artists:")
            for entry in skipped:
                print(f"  - {entry['artist']} ({describe_result(entry)})")

        print(f"\nPlaylist URL: {outcome.playlist['url']}")
