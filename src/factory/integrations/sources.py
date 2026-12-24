import json
import re
import subprocess
from pathlib import Path

from .tasks import Task, TaskError, parse_task


def load_local(path: Path) -> Task:
    try:
        return parse_task(path.stem, path.read_text())
    except (OSError, ValueError, TaskError) as exc:
        raise TaskError(f"{path}: {exc}") from exc


def load_github(ref: str, gh=subprocess.run) -> Task:
    match = re.fullmatch(r"([\w.-]+/[\w.-]+)?#([0-9]+)", ref)
    if not match:
        raise TaskError(f"{ref}: invalid issue reference")
    repo, number = match.groups()
    cmd = ["gh", "issue", "view", number]
    if repo:
        cmd.extend(["--repo", repo])
    try:
        result = gh(cmd + ["--json", "number,title,body"], capture_output=True, text=True)
        if result.returncode:
            raise TaskError(result.stderr.strip())
        issue = json.loads(result.stdout)
        return parse_task(f"gh-{number}", issue["body"] or "", issue["title"])
    except (OSError, ValueError, KeyError, TypeError, TaskError) as exc:
        raise TaskError(f"{ref}: {exc}") from exc


def resolve(refs: list[str], cwd: Path) -> list[Task]:
    tasks = {}
    for ref in refs:
        if "#" in ref:
            task = load_github(ref)
        else:
            try:
                task = load_local(cwd / ref)
            except TaskError as exc:
                raise TaskError(f"{ref}: {exc}") from exc
        if task.id in tasks:
            raise TaskError(f"{ref}: duplicate task id {task.id}")
        tasks[task.id] = task
    return list(tasks.values())
