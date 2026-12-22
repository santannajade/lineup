"""Asking the person at the terminal, when there is one."""

import sys
from pathlib import Path

# The same prompt the review steps use (see review_flow.py for why it isn't input()).
from prompt_toolkit import prompt as toolkit_prompt


def is_interactive() -> bool:
    """True when a person can answer prompts (stdin and stdout are a terminal)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def confirm_overwrite(path: Path) -> bool:
    """
    Return True if it's OK to write `path`: it doesn't exist yet, or the
    operator agrees to overwrite it. Without a terminal, refuses to overwrite.
    """

    if not path.exists():
        return True

    if not is_interactive():
        print(f"Error: {path} already exists. Choose a different output path.")
        return False

    try:
        answer = toolkit_prompt(f"{path} already exists. Overwrite it? [y/N] ")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() in ("y", "yes")
