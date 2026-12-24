from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.conftest import FakeAgent, REVIEW
from factory.orchestrator import cli
from factory.queue.state import RunState, Stage, TaskState, run_dir, save

runner = CliRunner()


@pytest.fixture
def project(git_repo, monkeypatch):
    monkeypatch.chdir(git_repo)
    for name in ["modes/work", "skills/code-review"]:
        path = git_repo / "systems" / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(name)
    Path(".factory/factory.toml").write_text('agent_systems="systems"\nverify=["echo checked"]')
    for name in ["a", "b"]:
        Path(f"{name}.md").write_text("- Acceptance criteria: works")

    def edit(wt):
        (wt / wt.name).write_text("ok")

    agents = iter([FakeAgent([edit] * 2), FakeAgent([lambda wt: REVIEW] * 2)])
    monkeypatch.setattr(cli, "agent_factory", lambda name: next(agents))
    monkeypatch.setattr(cli, "sandbox_available", lambda: True)
    return git_repo


def test_run_end_to_end_ready(project):
    result = runner.invoke(cli.app, ["run", "a.md", "b.md", "--workers", "2"])
    assert result.exit_code == 0, (result.output, result.exception)
    assert all(s in result.output for s in ["factory/a", "factory/b", "ready", "Combined: all 2"])
    assert runner.invoke(cli.app, ["status"]).output == result.output


def test_run_refuses_without_sandbox(project, monkeypatch):
    monkeypatch.setattr(cli, "sandbox_available", lambda: False)
    result = runner.invoke(cli.app, ["run", "a.md"])
    assert result.exit_code == 1 and "sandbox" in result.output
    assert not Path(".factory/worktrees").exists()


def test_run_not_git_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path(".factory").mkdir()
    Path(".factory/factory.toml").write_text("")
    result = runner.invoke(cli.app, ["run", "a.md"])
    assert result.exit_code == 1 and "git" in result.output
    assert not Path(".factory/worktrees").exists()


def test_run_bad_ref(project):
    result = runner.invoke(cli.app, ["run", "a.md", "bad.md"])
    assert result.exit_code == 1 and "bad.md" in result.output
    assert not Path(".factory/worktrees").exists()


def test_logs_prints_task_log(project):
    runner.invoke(cli.app, ["run", "a.md"])
    result = runner.invoke(cli.app, ["logs", "a"])
    assert result.exit_code == 0 and "checked" in result.output


def test_resume_finishes_interrupted(project):
    state = RunState("test", str(project), "codex", {"a": TaskState("a", Stage.WORKSPACE, interrupted=True)})
    save(state, project)
    path = run_dir(project, "test") / "tasks"
    path.mkdir()
    (path / "a.md").write_text(Path("a.md").read_text())
    result = runner.invoke(cli.app, ["resume", "test"])
    assert result.exit_code == 0 and "ready" in result.output


def test_lessons():
    tasks = {key: TaskState(key, Stage.NEEDS_YOU, reason="failed") for key in "ab"}
    tasks["a"].violations = ["deleted test"]
    summary = cli.render_summary(RunState("test", "repo", "claude", tasks))
    lessons = summary.split("Lessons:")[1]
    assert "failed" in lessons and "deleted test" in lessons
