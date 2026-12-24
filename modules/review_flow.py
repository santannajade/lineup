"""
The interactive review of a lineup: walks through lines (typically raw OCR
output) one at a time so the operator can keep, split, edit, join or delete each one,
then shows the final artist list for a last pass (add, edit, remove) before
saving. Used by ocr.py after extraction and by review.py on a lineup file.
"""

# prompt_toolkit instead of input(): uv's Python uses editline, which can't
# pre-fill a prompt with editable text. prompt_toolkit can (default=...).
from prompt_toolkit import prompt as toolkit_prompt

from modules.lineup_file import duplicate_groups, same_name
from modules.split_guess import Word, guess_names, words_from_text

RULE = "=" * 60

LINE_HELP = """\
  Enter  keep line as one artist     s  split (pre-filled with a guess)
  e      edit the line               d  delete the line
  j      join with the next line     b  go back one line
  f      keep this and all remaining lines
  ?      show this help"""

FINAL_HELP = """\
  a        add an artist             e N   edit artist N
  r N      remove artist N           w     save and finish
  q        quit without saving       ?     show this help"""


class QuitReview(Exception):
    """Raised when the operator chooses to quit without saving."""


def confirm_quit() -> bool:
    try:
        answer = toolkit_prompt("  Quit without saving? [y/N] ")
    except (EOFError, KeyboardInterrupt):
        print()
        return True
    return answer.strip().lower() in ("y", "yes")


def ask(prompt: str, default: str = "") -> str:
    """
    Prompt for input. `default` pre-fills the line with editable text.
    Ctrl-C / Ctrl-D ask to confirm quitting instead of crashing; raises
    QuitReview if the operator confirms.
    """

    while True:
        try:
            return toolkit_prompt(prompt, default=default)
        except (EOFError, KeyboardInterrupt):
            print()
            if confirm_quit():
                raise QuitReview from None


def split_names(text: str) -> list[str]:
    """Split comma-separated names, trimming spaces and dropping empty entries."""
    return [name.strip() for name in text.split(",") if name.strip()]


def review_lines(lines: list[str], line_words: list[list[Word]] | None = None) -> list[str]:
    """
    Step 1: decide what each line becomes (one artist, several, or nothing).
    `line_words` optionally gives each line's OCR words with positions, for a
    better split guess. Returns the resulting list of artist names.
    """

    # Copies, since j joins lines.
    lines = list(lines)
    words_by_line = list(line_words) if line_words else None
    total = len(lines)
    decisions: list[list[str] | None] = [None] * total  # names for each line, once decided

    print(f"\n{RULE}")
    print(f"REVIEW: {total} lines. Turn each line into artist names.")
    print(LINE_HELP)
    print(RULE)

    i = 0
    while i < total:
        line = lines[i]
        print(f"\n[{i + 1}/{total}] {line}")
        decided = decisions[i]
        if decided is not None:
            current = ", ".join(decided) if decided else "(deleted)"
            print(f"  currently: {current}")

        command = ask("> ").strip()
        key = command.lower()

        if key == "":
            names = [line]

        elif key == "s":
            words = words_by_line[i] if words_by_line else words_from_text(line)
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

        elif key == "j":
            # A poster can stack one name on two lines (HANNAH over LAING), which OCR
            # reads as two lines. Joined, s or e can put the name back together.
            if i == total - 1:
                print("  This is the last line; there's nothing to join it with.")
                continue
            lines[i] = f"{line} {lines[i + 1]}"
            del lines[i + 1]
            if words_by_line:
                words_by_line[i] = words_by_line[i] + words_by_line[i + 1]
                del words_by_line[i + 1]
            del decisions[i + 1]
            decisions[i] = None  # the line changed, so an earlier decision no longer fits
            total -= 1
            continue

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

    return [name for names in decisions for name in names or []]


def parse_position(argument: str | None, artists: list[str]) -> int | None:
    """Turn 'N' into a 0-based index, or print a message and return None."""
    try:
        position = int(argument or "")
    except (TypeError, ValueError):
        print("  Give the artist's number, e.g. 'r 3'.")
        return None
    if not 1 <= position <= len(artists):
        print(f"  No artist number {position}.")
        return None
    return position - 1


def print_final_list(artists: list[str]) -> None:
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


def review_final(artists: list[str]) -> list[str]:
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
                for number, existing in enumerate(artists, start=1):
                    if same_name(existing, name):
                        print(f"  Note: possible duplicate of {number}. {existing}")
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


def run_review(lines: list[str], line_words: list[list[Word]] | None = None) -> list[str] | None:
    """
    Full review: line by line, then the final list.
    Returns the reviewed artist list, or None if the operator quit.
    """

    try:
        artists = review_lines(lines, line_words) if lines else []
        return review_final(artists)
    except QuitReview:
        return None
