import asyncio
from pathlib import Path

import pytest
from tests.conftest import FakeAgent, REVIEW, git, write_ok
from factory.integrations.tasks import parse_task
from factory.orchestrator import scheduler
from factory.queue.state import Stage, TaskState, load


def tasks_for(ctx, *paths):
    tasks = [parse_task(f"t{i}", f"- Acceptance criteria: works\n- Paths: {path}")
             for i, path in enumerate(paths, 1)]
    ctx.state.tasks = {task.id: TaskState(task.id) for task in tasks}
    return tasks


def test_overlap_groups(context):
    a, b, c, d = tasks_for(context, "src/a/", "src/a/x.py", "src/b/", "")
    assert scheduler.overlap_groups([a, b, c, d]) == [[a, b], [c], [d]]
    d.paths = ["src/a/y", "src/b/y"]
    assert scheduler.overlap_groups([a, c, b, d]) == [[a, c, b, d]]


@pytest.mark.parametrize("path,expected", [("", 2), ("shared", 1)])
async def test_concurrency_cap_and_overlap(context, monkeypatch, path, expected):
    active = peak = 0

    async def record(ctx, task):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(.02)
        active -= 1

    monkeypatch.setattr(scheduler, "process_task", record)
    await scheduler.run_all(context, tasks_for(context, *([path] * 4)))
    assert peak == expected


@pytest.mark.parametrize("mode", ["pass", "conflict", "fail"])
async def test_combined(context, mode):
    tip = git(context.repo, "rev-parse", "main")
    tasks = tasks_for(context, "", "")
    context.cfg.verify = ["! (test -e a && test -e b)"] if mode == "fail" else []

    def write(name):
        def action(wt):
            (wt / ("same" if mode == "conflict" else name)).write_text(name)
        return action

    context.agent = FakeAgent([write("a"), write("b")])
    context.reviewer = FakeAgent([lambda wt: REVIEW] * 2)
    await scheduler.run_all(context, tasks)
    result = context.state.combined
    if mode == "conflict":
        assert result.startswith("conflict:") and "factory/t2" in result and "same" in result
    elif mode == "pass":
        assert result == "all 2 merge and pass together"
    else:
        assert result.startswith("merge clean, combined checks fail:")
    assert git(context.repo, "rev-parse", "main") == tip
    assert "_combined-" not in git(context.repo, "worktree", "list")


async def test_cancel_marks_interrupted_and_resume_skips_terminal(context):
    tasks = tasks_for(context, "", "", "")
    started = asyncio.Event()

    async def wait(*args):
        started.set()
        await asyncio.Event().wait()

    context.state.tasks["t2"].stage = Stage.NEEDS_YOU
    context.state.tasks["t3"].stage = Stage.READY
    context.state.tasks["t3"].branch = "factory/previous"
    git(context.repo, "branch", "factory/previous")
    context.agent.start = wait
    job = asyncio.create_task(scheduler.run_all(context, tasks))
    await asyncio.wait_for(started.wait(), 5)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    context.state = load(context.repo, "run")
    first = context.state.tasks["t1"]
    assert first.interrupted and first.stage == Stage.IMPLEMENTING
    old_path = Path(first.worktree)
    context.agent = FakeAgent([write_ok])
    await scheduler.run_all(context, tasks)
    assert first.stage == Stage.READY and not first.interrupted and Path(first.worktree) == old_path
    assert context.state.tasks["t2"].stage == Stage.NEEDS_YOU
    assert context.state.tasks["t3"].branch == "factory/previous"
    assert len(context.agent.prompts) == 1


async def test_resume_preserves_completed_combined(context, monkeypatch):
    tasks = tasks_for(context, "", "")
    context.cfg.verify = []
    context.agent = FakeAgent([lambda wt: (wt / "a").touch(), write_ok])
    context.reviewer = FakeAgent([lambda wt: REVIEW] * 2)
    await scheduler.run_all(context, tasks)
    assert context.state.combined == "all 2 merge and pass together"
    context.state = load(context.repo, "run")

    async def unexpected(*args):
        pytest.fail("duplicate combined checks")

    monkeypatch.setattr(scheduler, "_combined", unexpected)
    await scheduler.run_all(context, tasks)


async def test_combined_rejects_branch_drift(context):
    tasks = tasks_for(context, "", "")
    for item in context.state.tasks.values():
        item.stage = Stage.READY
        item.branch = f"factory/{item.task_id}"
        item.verified_head = git(context.repo, "rev-parse", "main")
        git(context.repo, "branch", item.branch)
    git(context.repo, "switch", "factory/t1")
    git(context.repo, "commit", "--allow-empty", "-m", "unreviewed")
    git(context.repo, "switch", "main")
    await scheduler.run_all(context, tasks)
    assert "changed after review" in context.state.combined


async def test_combined_setup_only_runs_on_base(context):
    tasks = tasks_for(context, "", "")
    context.cfg.setup = ["test ! -e feature && mkdir -p deps && touch deps/installed"]
    context.cfg.verify = ["test -e deps/installed"]
    (context.repo / ".gitignore").write_text("deps/\n")
    git(context.repo, "add", ".gitignore")
    git(context.repo, "commit", "-m", "ignore installed packages")
    context.agent = FakeAgent([lambda wt: (wt / "feature").touch(), write_ok])
    context.reviewer = FakeAgent([lambda wt: REVIEW] * 2)
    await scheduler.run_all(context, tasks)
    assert context.state.combined == "all 2 merge and pass together"


async def test_cached_combined_result_checks_current_tips(context):
    tasks = tasks_for(context, "", "")
    context.cfg.verify = []
    context.agent = FakeAgent([lambda wt: (wt / "a").touch(), write_ok])
    context.reviewer = FakeAgent([lambda wt: REVIEW] * 2)
    await scheduler.run_all(context, tasks)
    assert context.state.combined.startswith("all 2")
    git(Path(context.state.tasks["t1"].worktree), "commit", "--allow-empty", "-m", "changed")
    await scheduler.run_all(context, tasks)
    assert "changed after review" in context.state.combined
