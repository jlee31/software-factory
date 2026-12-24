import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile


class Stage(str, Enum):
    QUEUED = "queued"
    WORKSPACE = "workspace"
    IMPLEMENTING = "implementing"
    VERIFYING = "verifying"
    REPAIRING = "repairing"
    REVIEWING = "reviewing"
    READY = "ready"
    NEEDS_YOU = "needs-you"


TERMINAL = {Stage.READY, Stage.NEEDS_YOU}


@dataclass
class TaskState:
    task_id: str
    stage: Stage = Stage.QUEUED
    branch: str = ""
    worktree: str = ""
    session_id: str | None = None
    attempts: int = 0
    repairs: int = 0
    interrupted: bool = False
    reason: str = ""
    notes: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    failure: str = ""
    verified_head: str = ""
    title: str = ""


@dataclass
class RunState:
    run_id: str
    repo: str
    agent: str
    tasks: dict[str, TaskState]
    combined: str = ""
    combined_heads: dict[str, str] = field(default_factory=dict)


def new_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def run_dir(repo: Path, run_id: str) -> Path:
    if not re.fullmatch(r"[\w-]+", run_id):
        raise ValueError("invalid run id")
    return repo / ".factory/runs" / run_id


def save(state: RunState, repo: Path) -> None:
    root = run_dir(repo, state.run_id)
    root.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=root, delete=False) as temp:
        json.dump(asdict(state), temp, indent=2)
    try:
        os.replace(temp.name, root / "state.json")
    finally:
        Path(temp.name).unlink(missing_ok=True)


def load(repo: Path, run_id: str) -> RunState:
    data = json.loads((run_dir(repo, run_id) / "state.json").read_text())
    for key, values in data["tasks"].items():
        values["stage"] = Stage(values["stage"])
        data["tasks"][key] = TaskState(**values)
    return RunState(**data)


def latest_run_id(repo: Path) -> str | None:
    runs = repo / ".factory/runs"
    return max((p.parent.name for p in runs.glob("*/state.json")), default=None)
