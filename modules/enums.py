"""Enums shared by the scripts and modules."""

from enum import StrEnum


class ArtistResult(StrEnum):
    """
    How an artist in the lineup ended up, as saved in the run's state file.
    A StrEnum saves as its plain string ("exact"), so saved runs stay readable.
    """

    EXACT = "exact"  # a search result had exactly the lineup's name
    PICKED = "picked"  # you chose one of the search results
    SKIPPED = "skipped"  # you chose to skip the artist
    NOT_FOUND = "not_found"  # the search found nothing
    ERROR = "error"  # Spotify refused a request for this artist

    @property
    def is_matched(self) -> bool:
        """True when the artist was found on Spotify, so its tracks were looked up."""
        return self in (ArtistResult.EXACT, ArtistResult.PICKED)


class ArtistErrorKind(StrEnum):
    """What a Spotify error during an artist's lookups means for that artist."""

    SKIP = "skip"  # Spotify refused this artist's request: record the artist as an error
    RETRY = "retry"  # the service or the login failed: stop, and the next run retries it


class ResumeChoice(StrEnum):
    """What to do with an interrupted run: ask, or the answer --resume or --discard gave."""

    ASK = "ask"
    RESUME = "resume"
    DISCARD = "discard"
