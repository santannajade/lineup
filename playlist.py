"""
Create or update a Spotify playlist from a lineup file.

Finds each artist on Spotify, collects tracks from their newest singles, then
adds them all to the playlist. Requests are paced, and progress is saved as the
run goes, so it can resume after an interruption or a rate limit. --dry-run
shows what a run would do without sending anything to Spotify.

The run itself lives in modules/playlist_run.py; this script handles the command
line, the resume prompt and the dry run.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from modules import estimate
from modules.config import (
    RATE_LIMIT_MARKER,
    REPO_ROOT,
    RUNS_DIR,
    Config,
    client_id_is_set,
    load_config,
)
from modules.cover import prepare_cover
from modules.enums import ResumeChoice
from modules.errors import EXIT_CANCELLED, LineupError, RateLimited
from modules.estimate import (
    add_batches,
    describe_elapsed,
    describe_time,
    format_duration,
    format_time,
    per_artist,
    request_estimate,
    requests_text,
)
from modules.lineup_file import duplicate_groups, read_lineup, same_name
from modules.playlist_run import PlaylistRun, display_path, remaining_estimate, run_progress
from modules.run_state import (
    PLAYLIST_KEY,
    RunInputs,
    RunState,
    StateFileError,
    read_rate_limit,
)
from modules.spotify_client import ADD_BATCH_SIZE, PLAYLISTS_PAGE_SIZE

# DESCRIPTION: assumed Spotify limit (not verified against the API), and the
# characters allowed besides letters and digits (any language) and spaces.
# Quotes, backticks, $ and backslashes are left out: the shell or make change
# them on the way in.
DESCRIPTION_MAX_LENGTH = 300
DESCRIPTION_PUNCTUATION = ".,-_'!?&():/+#"
# Points people who find the playlist at the tool that made it.
DEFAULT_DESCRIPTION = "playlist generated from github.com/santannajade/lineup"


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create a Spotify playlist from a list of artists."
    )

    parser.add_argument("--playlist", type=str, required=True, help="Spotify playlist name.")

    parser.add_argument(
        "--lineup",
        type=Path,
        required=True,
        help="Path to a newline-delimited text file containing artist names.",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "List the operations that would run and estimate the number of "
            "Spotify requests, without signing in or sending any requests."
        ),
    )

    parser.add_argument(
        "--photo",
        type=Path,
        help=(
            "Image to use as the cover of a new playlist (e.g. the poster). "
            "Default: none, Spotify makes its own."
        ),
    )

    parser.add_argument(
        "--description",
        help=(
            "Description for a new playlist: up to 300 characters of letters, "
            "digits, spaces and .,-_'!?&():/+#. "
            f"Default: '{DEFAULT_DESCRIPTION}'."
        ),
    )

    answer = parser.add_mutually_exclusive_group()
    answer.add_argument(
        "--resume",
        action="store_true",
        help="If this lineup file has an interrupted run, resume it without asking.",
    )
    answer.add_argument(
        "--discard",
        action="store_true",
        help="If this lineup file has an interrupted run, discard it without asking.",
    )

    return parser.parse_args(argv)  # None reads sys.argv


def describe_saved_run(state: RunState, interval: float, artist_file: Path) -> list[str]:
    """Lines describing an interrupted run, for the resume prompt and dry runs."""

    lineup = state.inputs.lineup
    done, skipped, next_name = run_progress(state)
    saved_at = datetime.fromisoformat(state.last_saved())
    ago = format_duration((datetime.now() - saved_at).total_seconds())

    lines = [
        (
            f"Found an interrupted run from {state.inputs.lineup_file} "
            f"(last saved {format_time(saved_at)}, {ago} ago):"
        )
    ]
    if Path(state.inputs.lineup_file_resolved) != artist_file.resolve():
        lines.append(f"  (you passed {artist_file}, a different file with the same name)")

    where = f"stopped while looking up {next_name}" if next_name else "stopped while adding tracks"
    skipped_note = f" ({skipped} skipped)" if skipped else ""
    lines.append(f"{done} of {len(lineup)} artists done{skipped_note}, {where}.")
    lines.append(f"  Ran for {describe_elapsed(state)} so far.")

    if state.operations and state.operations[-1]["op"] == "rate_limited":
        lines.append("It stopped on a Spotify rate limit (429); that wait has passed.")

    low, high = remaining_estimate(state)
    if interval > 0:
        lines.append(
            f"  Remaining: about {low}-{high} requests, "
            f"{describe_time(low, high, interval)} at 1 request every {interval:g}s."
        )
    else:
        lines.append(f"  Remaining: about {low}-{high} requests.")
    return lines


def resume_choice(args: argparse.Namespace) -> ResumeChoice:
    """The answer --resume or --discard gave in advance, or ASK."""
    if args.resume:
        return ResumeChoice.RESUME
    if args.discard:
        return ResumeChoice.DISCARD
    return ResumeChoice.ASK


def ask_resume(
    state: RunState,
    choice: ResumeChoice,
    lineup_file: Path,
    playlist_name: str,
    market: str,
    skip_remixes: bool,
    interval: float,
) -> bool:
    """
    Ask whether to resume an interrupted run, unless `choice` already says.
    `lineup_file`, `playlist_name`, `market` and `skip_remixes` are what this run was given. Returns
    True to resume, False to discard it and start fresh. Only y or n is
    accepted (no default).
    """

    saved_name = state.inputs.playlist_name
    print()
    for line in describe_saved_run(state, interval, lineup_file):
        print(line)
    if state.get(PLAYLIST_KEY) is not None:
        print(f'Resuming keeps appending songs to the existing playlist "{saved_name}".')
    else:
        print(f'Resuming creates or appends to the playlist "{saved_name}".')
    if not same_name(playlist_name, saved_name):
        print(
            f'(You asked for "{playlist_name}": answer n to discard the saved run and start that.)'
        )
    if market != state.inputs.market:
        print(
            f"(MARKET is now {market}, but resuming keeps the saved run's market, "
            f"{state.inputs.market}: answer n to start fresh with {market}.)"
        )
    if skip_remixes != state.inputs.skip_remixes:
        saved = "skipped" if state.inputs.skip_remixes else "kept"
        print(
            f"(SKIP_REMIXES is now {int(skip_remixes)}, but resuming keeps the saved run's "
            f"setting, remixes {saved}: answer n to start fresh with the new one.)"
        )

    if choice == ResumeChoice.RESUME:
        print("Resuming (--resume).")
        return True
    if choice == ResumeChoice.DISCARD:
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


def check_rate_limit_wait(dry_run: bool) -> datetime | None:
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


def print_dry_run(
    playlist_name: str,
    lineup_file: Path,
    description: str | None,
    photo: Path | None,
    config: Config,
    artists: list[str],
    saved_state: RunState | None,
    rate_limit_until: datetime | None,
) -> None:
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
        print(f"  Client ID:              NOT SET. A real run needs it in {REPO_ROOT / '.env'}")
    print(f"  Redirect URI:           {config.redirect_uri}")
    if config.cache_path.exists():
        print(f"  Login:                  saved token found at {config.cache_path}")
    else:
        print(
            f"  Login:                  no saved token; a browser sign-in will open "
            f"(token saved to {config.cache_path})"
        )
    print(f"  Track limit per artist: {limit} (TRACK_LIMIT)")
    print(f"  Market:                 {config.market} (MARKET)")
    print(
        f"  Remixes:                {'skipped' if config.skip_remixes else 'kept'} (SKIP_REMIXES)"
    )
    print(f"  Keep awake:             {'on' if config.keep_awake else 'off'} (KEEP_AWAKE)")
    shown = description or DEFAULT_DESCRIPTION
    print(
        f'  Description:            "{shown}" '
        f"({'DESCRIPTION' if description else 'default'}; new playlist only)"
    )
    if photo:
        print(f"  Photo:                  {photo} (PHOTO; checked; new playlist only)")
    else:
        print("  Photo:                  none (Spotify makes its own cover)")

    if rate_limit_until:
        left = format_duration((rate_limit_until - datetime.now()).total_seconds())
        print(
            f"\nRate limit: Spotify asked to wait until {format_time(rate_limit_until)} "
            f"(another {left}). A real run would exit until then."
        )

    if saved_state is not None:
        print("\nInterrupted run:")
        for line in describe_saved_run(saved_state, config.request_interval_seconds, lineup_file):
            print(f"  {line}")
        print(
            f"  A real run would ask to resume it (playlist "
            f'"{saved_state.inputs.playlist_name}"), or discard it and do what follows.'
        )

    max_tracks = len(artists) * limit
    plural = "s" if limit != 1 else ""

    # (description, request cost) rows; cost is shown in a right-hand column.
    operations = [
        ("1. Sign in and fetch your Spotify profile", requests_text(estimate.PROFILE)),
        (
            f'2. Look for a playlist named "{playlist_name}"',
            requests_text(estimate.PLAYLIST_PAGE, f"per {PLAYLISTS_PAGE_SIZE} playlists"),
        ),
        (
            "   If not found, create it (public), with the description above",
            requests_text(estimate.PLAYLIST_CREATE),
        ),
        (f"3. For each of the {len(artists)} artists below:", ""),
        (f'   a. Search "artist:<name>" (market {config.market})', requests_text(estimate.SEARCH)),
        ("      exact match: used automatically", ""),
        ("      otherwise: you pick from the top 5, or skip", ""),
        ("   b. List the artist's newest singles", requests_text(estimate.SINGLES_LIST)),
        (
            f"   c. Look up singles, newest first, until {limit} track{plural}",
            requests_text(estimate.SINGLE_LOOKUP, f"per single (usually 1-{limit})"),
        ),
        ("      credited to the artist are collected", ""),
        (
            f"4. Add up to {max_tracks} tracks, {ADD_BATCH_SIZE} per request",
            requests_text(add_batches(max_tracks)),
        ),
    ]
    if photo:
        operations.append(
            (
                "5. Set the cover from the photo (new playlist only)",
                requests_text(estimate.COVER_UPLOAD),
            )
        )
    column = max(len(text) for text, _ in operations) + 3

    print("\nOperations (for a fresh run):")
    for text, cost in operations:
        print(f"  {text:<{column}}{cost}".rstrip())

    width = len(str(len(artists)))
    print(f"\nArtists ({len(artists)}):")
    for index, name in enumerate(artists, start=1):
        print(f"  {index:>{width}}. {name}")

    for group in duplicate_groups(artists):
        numbers = ", ".join(str(n) for n in group)
        print(
            f"  Note: listed more than once: {artists[group[0] - 1]} ({numbers}); "
            "each copy is searched separately"
        )

    low, high = request_estimate(len(artists), limit, cover=bool(photo))

    print("\nEstimated Spotify requests:")
    print(
        f"  about {low}-{high} if every artist is found "
        f"({requests_text(per_artist(limit)[1], 'per artist at most')})."
    )
    print("  More if you have over 50 playlists, or an artist's newest singles")
    print("  don't credit them; fewer for artists that aren't found.")

    interval = config.request_interval_seconds
    print(f"\nEstimated time at 1 request every {interval:g}s (SPOTIFY_REQUEST_INTERVAL_SECONDS):")
    if interval > 0:
        print(
            f"  {describe_time(low, high, interval)}, plus time spent "
            "choosing between ambiguous matches."
        )
    else:
        print("  Pacing is off: requests are sent as fast as Spotify answers.")
    print("\nNo requests were sent. Run again without --dry-run to do this for real.")


def check_description(text: str) -> None:
    """Raise ValueError with a readable message if --description can't be used."""

    if len(text) > DESCRIPTION_MAX_LENGTH:
        raise ValueError(
            f"the description is {len(text)} characters; the limit is {DESCRIPTION_MAX_LENGTH}"
        )
    bad = sorted({c for c in text if not (c.isalnum() or c == " " or c in DESCRIPTION_PUNCTUATION)})
    if bad:
        shown = " ".join(repr(c) for c in bad)
        raise ValueError(
            f"the description has characters that aren't allowed: {shown}. "
            f"Use letters, digits, spaces and {DESCRIPTION_PUNCTUATION}"
        )


def load_saved_state(path: Path) -> RunState | None:
    if not path.exists():
        return None
    try:
        return RunState.load(path)
    except StateFileError as e:
        raise LineupError(
            f"Error: {e}.\nDelete {display_path(path)} to start over, then run again."
        ) from e


def build_inputs(args: argparse.Namespace, config: Config, artists: list[str]) -> RunInputs:
    """The inputs a fresh run saves, from the arguments, settings and lineup."""

    return RunInputs(
        lineup_file=str(args.lineup),
        lineup_file_resolved=str(args.lineup.resolve()),
        lineup=artists,
        playlist_name=args.playlist,
        description=args.description or DEFAULT_DESCRIPTION,
        custom_description=bool(args.description),
        photo=str(args.photo.resolve()) if args.photo else None,
        track_limit_per_artist=config.track_limit_per_artist,
        market=config.market,
        skip_remixes=config.skip_remixes,
    )


def run_command(args: argparse.Namespace) -> None:
    """Everything main() does for the parsed arguments; raises LineupError to stop."""

    config = load_config(require_client_id=not args.dry_run)

    if not args.lineup.exists() or not args.lineup.is_file():
        raise LineupError(f"Error: Lineup file not found: {args.lineup}")

    artists = read_lineup(args.lineup)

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
    if config.skip_remixes:
        print("Remixes: skipped (SKIP_REMIXES=1)")

    # Before anything else: a rate-limit wait applies to every run.
    rate_limit_until = check_rate_limit_wait(args.dry_run)

    state_path = RUNS_DIR / f"{args.lineup.stem}.json"
    saved = load_saved_state(state_path)

    if args.dry_run:
        print_dry_run(
            args.playlist,
            args.lineup,
            args.description,
            args.photo,
            config,
            artists,
            saved,
            rate_limit_until,
        )
        return

    state = None
    if saved is not None:
        if ask_resume(
            saved,
            resume_choice(args),
            args.lineup,
            args.playlist,
            config.market,
            config.skip_remixes,
            config.request_interval_seconds,
        ):
            state = saved
            print(f'\nResuming the run for "{state.inputs.playlist_name}".')
        else:
            saved.delete()
            print(f"Discarded {display_path(state_path)}. Starting fresh.")

    if state is None:
        # Only a fresh run takes its inputs from the command line: a resumed run
        # always uses the inputs saved when it started.
        state = RunState(state_path, build_inputs(args, config, artists))

    PlaylistRun(state, config).run()


def main(argv: list[str] | None = None) -> None:
    """Run the command; a LineupError prints its message and exits with its code."""

    args = parse_arguments(argv)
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
