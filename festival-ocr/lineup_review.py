"""
Interactive, human-in-the-loop review of a festival lineup.

Walks through lines (typically raw OCR output) one at a time so the operator can
keep, split, edit or delete each one, then shows the final artist list for a
last pass (add, edit, remove) before saving. The saved file has one artist per
line, the format headliner_playlist_create.py reads.

Used by festival_ocr.py after extraction, and runnable on its own to review an
existing lineup file.
"""

import argparse
import sys
from pathlib import Path

# prompt_toolkit instead of input(): uv's Python uses editline, which can't
# pre-fill a prompt with editable text. prompt_toolkit can (default=...).
from prompt_toolkit import prompt as toolkit_prompt

from split_guess import guess_names, words_from_text


RULE = "=" * 60

LINE_HELP = """\
  Enter  keep line as one artist     s  split (pre-filled with a guess)
  e      edit the line               d  delete the line
  b      go back one line            f  keep this and all remaining lines
  ?      show this help"""

FINAL_HELP = """\
  a        add an artist             e N   edit artist N
  r N      remove artist N           w     save and finish
  q        quit without saving       ?     show this help"""


class QuitReview(Exception):
    """Raised when the operator chooses to quit without saving."""


def is_interactive():
    """True when a person can answer prompts (stdin and stdout are a terminal)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def confirm_quit():
    try:
        answer = toolkit_prompt("  Quit without saving? [y/N] ")
    except (EOFError, KeyboardInterrupt):
        print()
        return True
    return answer.strip().lower() in ("y", "yes")


def ask(prompt, default=""):
    """
    Prompt for input. `default` pre-fills the line with editable text.
    Ctrl-C / Ctrl-D ask to confirm quitting instead of crashing; raises
    QuitReview if the operator confirms.
    """

    try:
        return toolkit_prompt(prompt, default=default)
    except (EOFError, KeyboardInterrupt):
        print()
        if confirm_quit():
            raise QuitReview
        return ask(prompt, default)


def confirm_overwrite(path):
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


def split_names(text):
    """Split comma-separated names, trimming spaces and dropping empty entries."""
    return [name.strip() for name in text.split(",") if name.strip()]


def review_lines(lines, line_words=None):
    """
    Step 1: decide what each line becomes (one artist, several, or nothing).
    `line_words` optionally gives each line's OCR words with positions, for a
    better split guess. Returns the resulting list of artist names.
    """

    total = len(lines)
    decisions = [None] * total  # each entry: list of names for that line

    print(f"\n{RULE}")
    print(f"REVIEW: {total} lines. Turn each line into artist names.")
    print(LINE_HELP)
    print(RULE)

    i = 0
    while i < total:
        line = lines[i]
        print(f"\n[{i + 1}/{total}] {line}")
        if decisions[i] is not None:
            current = ", ".join(decisions[i]) if decisions[i] else "(deleted)"
            print(f"  currently: {current}")

        command = ask("> ").strip()
        key = command.lower()

        if key == "":
            names = [line]

        elif key == "s":
            words = line_words[i] if line_words else words_from_text(line)
            guess = ",".join(guess_names(words))
            names = split_names(ask("  Names, separated by commas: ", default=guess))
            if not names:
                print("  Nothing entered; line unchanged.")
                continue

        elif key == "e":
            edited = ask("  Edit: ", default=line).strip()
            if not edited:
                print("  Empty name; line unchanged. Use d to delete it.")
                continue
            names = [edited]

        elif key == "d":
            names = []

        elif key == "b":
            if i == 0:
                print("  Already at the first line.")
            else:
                i -= 1
            continue

        elif key == "f":
            for j in range(i, total):
                decisions[j] = [lines[j]]
            print(f"  Kept lines {i + 1}-{total} as they are.")
            break

        elif key in ("?", "h", "help"):
            print(LINE_HELP)
            continue

        else:
            print(f"  Unknown command '{command}'. Type ? for help.")
            continue

        decisions[i] = names
        if names:
            for name in names:
                print(f"  + {name}")
        else:
            print("  deleted")
        i += 1

    return [name for names in decisions for name in names]


def duplicate_groups(artists):
    """Return lists of 1-based positions whose names match, ignoring case."""
    positions = {}
    for index, name in enumerate(artists, start=1):
        positions.setdefault(name.casefold(), []).append(index)
    return [group for group in positions.values() if len(group) > 1]


def parse_position(argument, artists):
    """Turn 'N' into a 0-based index, or print a message and return None."""
    try:
        position = int(argument)
    except (TypeError, ValueError):
        print("  Give the artist's number, e.g. 'r 3'.")
        return None
    if not 1 <= position <= len(artists):
        print(f"  No artist number {position}.")
        return None
    return position - 1


def print_final_list(artists):
    print(f"\n{RULE}")
    print(f"FINAL LIST: {len(artists)} artists")
    width = len(str(len(artists)))
    for index, name in enumerate(artists, start=1):
        print(f"  {index:>{width}}. {name}")
    for group in duplicate_groups(artists):
        numbers = ", ".join(str(n) for n in group)
        print(f"  Note: possible duplicate: {artists[group[0] - 1]} ({numbers})")
    print()
    print(FINAL_HELP)
    print(RULE)


def review_final(artists):
    """
    Step 2: last pass over the whole list. Returns the list to save.
    Raises QuitReview if the operator quits without saving.
    """

    artists = list(artists)
    print_final_list(artists)

    while True:
        parts = ask("> ").strip().split(maxsplit=1)
        if not parts:
            continue
        key = parts[0].lower()
        argument = parts[1] if len(parts) > 1 else None

        if key == "a":
            name = ask("  Artist name: ").strip()
            if name:
                for index, existing in enumerate(artists, start=1):
                    if existing.casefold() == name.casefold():
                        print(f"  Note: possible duplicate of {index}. {existing}")
                artists.append(name)
                print(f"  + {name} ({len(artists)})")

        elif key == "e":
            index = parse_position(argument, artists)
            if index is None:
                continue
            edited = ask("  Edit: ", default=artists[index]).strip()
            if not edited:
                print("  Empty name; unchanged. Use r to remove an artist.")
                continue
            artists[index] = edited
            print_final_list(artists)

        elif key == "r":
            index = parse_position(argument, artists)
            if index is None:
                continue
            removed = artists.pop(index)
            print(f"  - {removed}")
            print_final_list(artists)

        elif key == "w":
            if not artists:
                print("  The list is empty. Add an artist, or q to quit.")
                continue
            return artists

        elif key == "q":
            if confirm_quit():
                raise QuitReview

        elif key in ("?", "h", "help"):
            print_final_list(artists)

        else:
            print(f"  Unknown command '{parts[0]}'. Type ? for help.")


def run_review(lines, line_words=None):
    """
    Full review: line by line, then the final list.
    Returns the reviewed artist list, or None if the operator quit.
    """

    try:
        artists = review_lines(lines, line_words) if lines else []
        return review_final(artists)
    except QuitReview:
        return None


def read_lineup(path):
    """Read non-empty, trimmed lines from a lineup file."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def save_lineup(path, artists):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(artists) + "\n", encoding="utf-8")


def print_saved(path, count, noun="artist", note=""):
    plural = "" if count == 1 else "s"
    print(f"\nSaved {count} {noun}{plural}{note} to: {path}")
    print(f'Next: make playlist NAME="..." ARTISTS={path}')


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Review and correct a lineup file (one artist per line)."
    )

    parser.add_argument(
        "lineup_file",
        type=Path,
        help="Path to the lineup text file to review."
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Save to this path instead of overwriting the lineup file."
    )

    return parser.parse_args()


def main():
    args = parse_arguments()

    if not args.lineup_file.is_file():
        print(f"Error: Lineup file not found: {args.lineup_file}")
        sys.exit(1)

    if not is_interactive():
        print("Error: Reviewing a lineup needs an interactive terminal.")
        sys.exit(1)

    output = args.output or args.lineup_file
    if output != args.lineup_file and not confirm_overwrite(output):
        print("Nothing saved.")
        return

    artists = run_review(read_lineup(args.lineup_file))
    if artists is None:
        print("Nothing saved.")
        return

    save_lineup(output, artists)
    print_saved(output, len(artists))


if __name__ == "__main__":
    main()
