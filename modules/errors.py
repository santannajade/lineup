"""
Errors that stop a script with a message for the person running it.

Helpers raise these instead of calling sys.exit; each script's main() prints the
message and exits with the error's code.
"""

# Exit codes: 0 done, 1 error, 75 rate limited (try again later), 130 Ctrl-C.
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_RATE_LIMITED = 75
EXIT_CANCELLED = 130


class LineupError(Exception):
    """Stop the script: `message` is printed as it is, then it exits with `exit_code`."""

    def __init__(self, message: str, exit_code: int = EXIT_ERROR) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


class RateLimited(LineupError):
    """Spotify asked us to wait: exit with 75 so the caller knows to try again later."""

    def __init__(self, message: str) -> None:
        super().__init__(message, EXIT_RATE_LIMITED)
