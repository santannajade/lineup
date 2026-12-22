"""modules/run_state.py: saved progress of an interrupted run, and the rate-limit marker."""

import json
from dataclasses import MISSING, fields
from datetime import datetime

import pytest

from modules import run_state
from modules.run_state import (
    RunInputs,
    RunState,
    StateFileError,
    add_key,
    done_key,
    pick_key,
    read_rate_limit,
    search_key,
    singles_key,
    tracks_key,
    write_rate_limit,
)

REQUIRED_INPUTS = [f.name for f in fields(RunInputs) if f.default is MISSING]


@pytest.fixture
def state_path(tmp_path):
    return tmp_path / ".runs" / "lineup.json"


def test_record_saves_straight_away_and_reloads(state_path, run_inputs):
    state = RunState(state_path, run_inputs)
    state.record("search", key="search:1", artist="Daft Punk")

    loaded = RunState.load(state_path)
    assert loaded.inputs == run_inputs
    assert loaded.get("search:1")["artist"] == "Daft Punk"


def test_get_returns_none_for_operations_not_run_yet(state_path, run_inputs):
    state = RunState(state_path, run_inputs)
    assert state.get("search:1") is None


def test_latest_returns_the_most_recent_of_a_type(state_path, run_inputs):
    state = RunState(state_path, run_inputs)
    state.record("note", text="first")
    state.record("search", key="search:1")
    state.record("note", text="second")
    assert state.latest("note")["text"] == "second"
    assert state.latest("missing") is None


def test_save_leaves_no_temporary_files(state_path, run_inputs):
    state = RunState(state_path, run_inputs)
    state.record("search", key="search:1")
    state.record("search", key="search:2")
    assert [p.name for p in state_path.parent.iterdir()] == ["lineup.json"]


def test_delete_removes_the_file(state_path, run_inputs):
    state = RunState(state_path, run_inputs)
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


def test_older_files_without_the_timer_still_load(state_path, run_inputs):
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps(
        {"version": 1, "inputs": run_inputs.to_dict(), "operations": []}
    ))
    loaded = RunState.load(state_path)
    assert loaded.elapsed() == 0
    assert loaded.sessions == 0


def test_timer_counts_running_time_across_sessions(state_path, monkeypatch, run_inputs):
    clock = [100.0]
    monkeypatch.setattr(run_state.time, "monotonic", lambda: clock[0])

    # First session: runs for 30s, then is interrupted.
    state = RunState(state_path, run_inputs)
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


def test_a_file_saved_before_run_inputs_loads_and_saves_the_same_inputs(
    state_path, saved_before_run_inputs
):
    saved = json.loads(saved_before_run_inputs.read_text())
    state_path.parent.mkdir(parents=True)
    state_path.write_text(saved_before_run_inputs.read_text())

    loaded = RunState.load(state_path)
    assert loaded.inputs.lineup == ["Alpha", "Beta", "Gamma", "Nobody", "Delta"]
    assert loaded.get(done_key(0))["result"] == "exact"

    loaded.save()
    assert json.loads(state_path.read_text())["inputs"] == saved["inputs"]


def test_inputs_from_before_photo_and_description_get_defaults(run_inputs):
    data = run_inputs.to_dict()
    del data["custom_description"], data["photo"]
    inputs = RunInputs.from_dict(data)
    assert inputs.custom_description is False
    assert inputs.photo is None


@pytest.mark.parametrize("missing", REQUIRED_INPUTS)
def test_a_missing_required_input_is_a_state_file_error(
    state_path, saved_before_run_inputs, missing
):
    data = json.loads(saved_before_run_inputs.read_text())
    del data["inputs"][missing]
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps(data))

    with pytest.raises(StateFileError, match=f"no '{missing}'"):
        RunState.load(state_path)


@pytest.mark.parametrize(
    "key, text",
    [
        (run_state.PLAYLIST_KEY, "playlist"),
        (run_state.COVER_KEY, "cover"),
        (search_key(3), "search:3"),
        (pick_key(3), "pick:3"),
        (done_key(3), "done:3"),
        (singles_key(3, 1), "singles:3:1"),
        (tracks_key(3, "abc"), "tracks:3:abc"),
        (add_key(2), "add:2"),
    ],
)
def test_keys_match_the_saved_format(key, text):
    # Saved runs look operations up by these exact strings.
    assert key == text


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
