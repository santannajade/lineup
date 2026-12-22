"""Lineup files: one artist per line, the format playlist.py reads."""

from pathlib import Path


def duplicate_groups(artists: list[str]) -> list[list[int]]:
    """Return lists of 1-based positions whose names match, ignoring case."""
    positions: dict[str, list[int]] = {}
    for index, name in enumerate(artists, start=1):
        positions.setdefault(name.casefold(), []).append(index)
    return [group for group in positions.values() if len(group) > 1]


def same_name(a: str, b: str) -> bool:
    """True when two names match, ignoring case and surrounding spaces."""
    return a.strip().casefold() == b.strip().casefold()


def read_lineup(path: Path) -> list[str]:
    """Read non-empty, trimmed lines from a lineup file."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def save_lineup(path: Path, artists: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(artists) + "\n", encoding="utf-8")


def print_saved(path: Path, count: int, noun: str = "artist", note: str = "") -> None:
    plural = "" if count == 1 else "s"
    print(f"\nSaved {count} {noun}{plural}{note} to: {path}")
    print(f'Next: make playlist NAME="..." LINEUP={path}')
