"""run_state.py: saved progress of an interrupted run, and the rate-limit marker."""

import json
from datetime import datetime

import pytest

import run_state
from run_state import (
    RunState,
    StateFileError,
    read_rate_limit,
    write_rate_limit,
)


@pytest.fixture
def state_path(tmp_path):
    return tmp_path / ".runs" / "lineup.json"


def test_record_saves_straight_away_and_reloads(state_path):
    state = RunState(state_path, {"playlist": "Test"})
    state.record("search", key="search:1", artist="Daft Punk")

    loaded = RunState.load(state_path)
    assert loaded.inputs == {"playlist": "Test"}
    assert loaded.get("search:1")["artist"] == "Daft Punk"


def test_get_returns_none_for_operations_not_run_yet(state_path):
    state = RunState(state_path, {})
    assert state.get("search:1") is None


def test_latest_returns_the_most_recent_of_a_type(state_path):
    state = RunState(state_path, {})
    state.record("note", text="first")
    state.record("search", key="search:1")
    state.record("note", text="second")
    assert state.latest("note")["text"] == "second"
    assert state.latest("missing") is None


def test_save_leaves_no_temporary_files(state_path):
    state = RunState(state_path, {})
    state.record("search", key="search:1")
    state.record("search", key="search:2")
    assert [p.name for p in state_path.parent.iterdir()] == ["lineup.json"]


def test_delete_removes_the_file(state_path):
    state = RunState(state_path, {})
    state.save()
    assert state.exists()
    state.delete()
    assert not state.exists()
    state.delete()  # deleting twice is fine


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"version": 99, "inputs": {}, "operations": []}),
        json.dumps({"version": 1, "inputs": [], "operations": []}),
        json.dumps({"version": 1, "inputs": {}}),
        json.dumps(["a list"]),
    ],
)
def test_load_rejects_unknown_files(state_path, content):
    state_path.parent.mkdir(parents=True)
    state_path.write_text(content)
    with pytest.raises(StateFileError):
        RunState.load(state_path)


def test_load_missing_file_is_a_state_file_error(state_path):
    with pytest.raises(StateFileError):
        RunState.load(state_path)


def test_older_files_without_the_timer_still_load(state_path):
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({"version": 1, "inputs": {}, "operations": []}))
    loaded = RunState.load(state_path)
    assert loaded.elapsed() == 0
    assert loaded.sessions == 0


def test_timer_counts_running_time_across_sessions(state_path, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(run_state.time, "monotonic", lambda: clock[0])

    # First session: runs for 30s, then is interrupted.
    state = RunState(state_path, {})
    state.start_timer()
    clock[0] += 30
    state.save()

    # Time stopped between sessions isn't counted.
    clock[0] += 1000

    # Second session: resumes and runs for 15s.
    resumed = RunState.load(state_path)
    resumed.start_timer()
    clock[0] += 15

    assert resumed.elapsed() == pytest.approx(45)
    assert resumed.sessions == 2


def test_rate_limit_marker_round_trip(tmp_path):
    marker = tmp_path / ".rate_limited_until"
    until = datetime(2026, 12, 21, 18, 30, 0)
    write_rate_limit(marker, until)
    assert read_rate_limit(marker) == until


@pytest.mark.parametrize("content", [None, "not json", "{}", '{"not_before": "soon"}'])
def test_unreadable_rate_limit_marker_counts_as_none(tmp_path, content):
    marker = tmp_path / ".rate_limited_until"
    if content is not None:
        marker.write_text(content)
    assert read_rate_limit(marker) is None
