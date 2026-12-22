"""Lineup files: one artist per line, the format playlist.py reads."""


def duplicate_groups(artists):
    """Return lists of 1-based positions whose names match, ignoring case."""
    positions = {}
    for index, name in enumerate(artists, start=1):
        positions.setdefault(name.casefold(), []).append(index)
    return [group for group in positions.values() if len(group) > 1]


def same_name(a, b):
    """True when two names match, ignoring case and surrounding spaces."""
    return a.strip().casefold() == b.strip().casefold()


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
    print(f'Next: make playlist NAME="..." LINEUP={path}')
