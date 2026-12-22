"""
Saved progress for an interrupted playlist run.

A run's state lives in .runs/<lineup-file-name>.json while the run is
unfinished, and is deleted when it finishes. It holds the run's inputs plus
an append-only log of operations already completed: each Spotify request that
succeeded, and each answer the operator gave. It's a record, not a queue:
nothing is written for operations that haven't happened yet.

Resuming replays the log. Every operation has a `key` (e.g. "search:3"); when
the run reaches an operation whose key is already logged, it reuses the logged
result instead of sending the request or asking again.

It also keeps a run timer: `elapsed_seconds` is the time the script spent
running, summed over every session (the first run plus each resume). Time
spent stopped between an interruption and a resume isn't counted.
"""

import json
import os
import tempfile
import time
from dataclasses import MISSING, asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

STATE_VERSION = 1

# Keys of the operations a run logs. Build them only with these, so a resume
# looks up exactly the key the earlier session wrote.
PLAYLIST_KEY = "playlist"
COVER_KEY = "cover"


def search_key(index):
    return f"search:{index}"


def pick_key(index):
    return f"pick:{index}"


def done_key(index):
    return f"done:{index}"


def singles_key(index, page):
    return f"singles:{index}:{page}"


def tracks_key(index, album_id):
    return f"tracks:{index}:{album_id}"


def add_key(batch):
    return f"add:{batch}"


class StateFileError(Exception):
    """The state file exists but can't be read or isn't in a known format."""


@dataclass(kw_only=True)
class RunInputs:
    """
    What a run was started with, saved in its state file. A resumed run
    always uses these, not the arguments it was resumed with.

    The fields are in the order they're saved. `custom_description` and
    `photo` have defaults because runs saved before PHOTO and DESCRIPTION
    existed don't have them.
    """

    lineup_file: str
    lineup_file_resolved: str
    lineup: list[str]
    playlist_name: str
    description: str
    custom_description: bool = False
    photo: str | None = None
    track_limit_per_artist: int
    market: str

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        """Raises StateFileError naming the first required input that's missing."""

        for field in fields(cls):
            if field.default is MISSING and field.name not in data:
                raise StateFileError(f"the saved inputs have no '{field.name}'")
        return cls(**{field.name: data[field.name] for field in fields(cls) if field.name in data})


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def write_json_atomically(path, data):
    """
    Write `data` to a temporary file next to `path`, then rename it over
    `path`. A crash or Ctrl-C mid-write leaves the old file intact.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class RunState:
    def __init__(self, path, inputs, started_at=None, operations=None,
                 elapsed_seconds=0.0, sessions=0):
        self.path = Path(path)
        self.inputs = inputs
        self.started_at = started_at or now_iso()
        self.operations = operations if operations is not None else []
        # Timer: time from earlier sessions, plus the current session's start
        # (a monotonic clock, so a system clock change can't skew it).
        self.elapsed_before = float(elapsed_seconds)
        self.sessions = sessions
        self._session_start = None
        self._by_key = {
            entry["key"]: entry for entry in self.operations if "key" in entry
        }

    @classmethod
    def load(cls, path):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise StateFileError(f"can't read {path}: {e}") from e

        if (
            not isinstance(data, dict)
            or data.get("version") != STATE_VERSION
            or not isinstance(data.get("inputs"), dict)
            or not isinstance(data.get("operations"), list)
        ):
            raise StateFileError(
                f"{path} isn't a run state file this version of the script understands"
            )
        try:
            inputs = RunInputs.from_dict(data["inputs"])
        except StateFileError as e:
            raise StateFileError(f"can't resume from {path}: {e}") from None
        return cls(
            path, inputs, data.get("started_at"), data["operations"],
            data.get("elapsed_seconds", 0.0), data.get("sessions", 0),
        )

    def start_timer(self):
        """Start timing this session (a fresh run or a resume)."""
        self._session_start = time.monotonic()
        self.sessions += 1

    def elapsed(self):
        """Seconds spent running so far, over every session."""
        if self._session_start is None:
            return self.elapsed_before
        return self.elapsed_before + (time.monotonic() - self._session_start)

    def exists(self):
        return self.path.exists()

    def get(self, key):
        """The logged entry for `key`, or None if that operation hasn't run yet."""
        return self._by_key.get(key)

    def latest(self, op):
        """The most recent entry of type `op`, or None."""
        for entry in reversed(self.operations):
            if entry["op"] == op:
                return entry
        return None

    def record(self, op, key=None, **fields):
        """Append a completed operation to the log and save straight away."""

        entry = {"at": now_iso(), "op": op}
        if key is not None:
            entry["key"] = key
        entry.update(fields)
        self.operations.append(entry)
        if key is not None:
            self._by_key[key] = entry
        self.save()
        return entry

    def save(self):
        write_json_atomically(self.path, {
            "version": STATE_VERSION,
            "inputs": self.inputs.to_dict(),
            "started_at": self.started_at,
            "elapsed_seconds": round(self.elapsed(), 1),
            "sessions": self.sessions,
            "operations": self.operations,
        })

    def delete(self):
        self.path.unlink(missing_ok=True)

    def last_saved(self):
        return self.operations[-1]["at"] if self.operations else self.started_at


# A rate limit applies to the whole Spotify app, not to one run, so the wait
# Spotify asked for is also kept in a small marker file that every run checks,
# whichever lineup file it's for.

def read_rate_limit(marker):
    """The `not_before` time in the marker file, or None if there's none."""
    try:
        data = json.loads(Path(marker).read_text(encoding="utf-8"))
        return datetime.fromisoformat(data["not_before"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_rate_limit(marker, not_before):
    write_json_atomically(Path(marker), {
        "not_before": not_before.isoformat(timespec="seconds"),
    })
