import pytest
from factory.queue.state import RunState, Stage, TaskState, latest_run_id, load, save


def test_roundtrip(tmp_path):
    state = RunState("run", str(tmp_path), "claude", {"a": TaskState("a", Stage.REPAIRING, failure="oops")})
    save(state, tmp_path)
    restored = load(tmp_path, "run")
    assert restored == state
    assert restored.tasks["a"].stage is Stage.REPAIRING


def test_save_is_atomic(tmp_path, monkeypatch):
    state = RunState("run", str(tmp_path), "claude", {})
    save(state, tmp_path)
    state.combined = "updated"

    def fail(*args):
        raise OSError()

    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(OSError):
        save(state, tmp_path)
    assert not load(tmp_path, "run").combined


def test_latest_run_id(tmp_path):
    assert latest_run_id(tmp_path) is None
    for name in ["run2", "run1"]:
        save(RunState(name, str(tmp_path), "claude", {}), tmp_path)
    assert latest_run_id(tmp_path) == "run2"
