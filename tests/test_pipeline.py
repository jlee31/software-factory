from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from tests.conftest import FakeAgent, git, write_ok
from factory.integrations.tasks import parse_task
from factory.orchestrator.pipeline import process_task
from factory.queue.state import Stage, load
from factory.workers.agents import AgentResult
from factory.workers.workspace import create_worktree, commit_all

TASK = parse_task("t1", "- Acceptance criteria: works")


async def process(ctx):
    await process_task(ctx, TASK)
    return load(ctx.repo, "run").tasks["t1"]


async def test_happy_path_ready(context):
    state = await process(context)
    assert state.stage == Stage.READY and state.attempts == 1
    assert git(context.repo, "log", "-1", "--format=%s", state.branch) == "factory: t1 attempt 1"


async def test_repair_then_pass(context):
    context.agent = FakeAgent([lambda wt: None, write_ok])
    state = await process(context)
    assert state.stage == Stage.READY and state.repairs == 1
    assert context.agent.sessions == ["fake-session"]
    assert "test -f ok.txt" in context.agent.prompts[1]


async def test_repairs_exhausted(context):
    context.agent = FakeAgent([lambda wt: None] * 3)
    state = await process(context)
    assert state.stage == Stage.NEEDS_YOU and state.repairs == 2
    assert "checks failed after 2 repairs" in state.reason


async def test_blocked(context):
    context.agent = FakeAgent([lambda wt: (wt / "FACTORY_BLOCKED.md").write_text("help")])
    state = await process(context)
    assert state.stage == Stage.NEEDS_YOU and "help" in state.reason
    assert not (Path(state.worktree) / "FACTORY_BLOCKED.md").exists()
    assert git(context.repo, "rev-parse", state.branch) == git(context.repo, "rev-parse", "main")


@pytest.mark.parametrize("timeout", [True, False])
async def test_agent_crash_needs_you(context, timeout):
    context.agent.start = AsyncMock(return_value=AgentResult(None, "cause", False, timeout))
    state = await process(context)
    assert state.stage == Stage.NEEDS_YOU and "cause" in state.reason


async def test_guardrail_violation_no_repair(context):
    context.cfg.verify = []
    context.agent = FakeAgent([lambda wt: (wt / "test_example.py").unlink()])
    state = await process(context)
    assert state.stage == Stage.NEEDS_YOU and state.violations and not state.repairs


async def test_resume_from_verifying(context):
    state = context.state.tasks["t1"]
    state.branch, wt = await create_worktree(context.repo, "t1", "main")
    state.worktree = str(wt)
    write_ok(wt)
    await commit_all(wt, "existing")
    state.stage = Stage.VERIFYING
    assert (await process(context)).stage == Stage.READY
    assert not context.agent.prompts


async def test_review_cannot_change_verified_code(context):
    from tests.conftest import REVIEW

    def edit(wt):
        (wt / "ok.txt").write_text("changed")
        return REVIEW

    context.reviewer = FakeAgent([edit])
    assert (await process(context)).stage == Stage.NEEDS_YOU


async def test_resume_wrong_worktree(context):
    state = context.state.tasks["t1"]
    state.branch, state.worktree, state.stage = "factory/t1", str(context.repo), Stage.IMPLEMENTING
    assert (await process(context)).stage == Stage.NEEDS_YOU
    assert not context.agent.prompts


async def test_checks_only_see_committed_files(context):
    (context.repo / ".gitignore").write_text("ignored.txt\n")
    git(context.repo, "add", ".gitignore")
    git(context.repo, "commit", "-m", "ignore")

    def produce(wt):
        write_ok(wt)
        (wt / "ignored.txt").write_text("extra")

    context.agent = FakeAgent([produce])
    context.cfg.max_repairs = 0
    context.cfg.verify = ["test -f ignored.txt"]
    assert (await process(context)).stage == Stage.NEEDS_YOU


async def test_check_outputs_preserved(context):
    context.cfg.verify = ["echo report > report.xml"]
    state = await process(context)
    assert state.stage == Stage.READY
    assert list((context.repo / ".factory/artifacts").glob("*/report.xml"))
    assert not (Path(state.worktree) / "report.xml").exists()


async def test_install_uses_trusted_base_before_checking_agent_revision(context):
    config = context.repo / "install.sh"
    config.write_text("mkdir deps && echo trusted > deps/version\n")
    (context.repo / ".gitignore").write_text("deps/\n")
    git(context.repo, "add", "install.sh", ".gitignore")
    git(context.repo, "commit", "-m", "trusted installer")

    def change_installer(wt):
        (wt / "install.sh").write_text("exit 1\n")
        (wt / "deps/version").write_text("tampered")

    context.agent = FakeAgent([change_installer])
    context.cfg.setup = ["sh install.sh"]
    context.cfg.verify = ["grep -q trusted deps/version && grep -q 'exit 1' install.sh"]
    context.cfg.max_repairs = 0
    state = await process(context)
    assert state.stage == Stage.READY, state.reason


async def test_total_task_deadline_includes_agent(context):
    import asyncio

    async def slow(*args):
        await asyncio.sleep(1)

    context.cfg.task_timeout_minutes = .01
    context.agent.start = slow
    item = await process(context)
    assert item.stage == Stage.NEEDS_YOU and "task timed out" in item.reason
    assert not item.interrupted


async def test_empty_attempt_is_not_a_commit(context):
    context.agent = FakeAgent([lambda wt: None])
    context.cfg.verify = []
    item = await process(context)
    assert item.stage == Stage.NEEDS_YOU and item.attempts == 0
    assert "empty diff" in item.reason


async def test_check_scratch_is_not_an_artifact(context):
    context.cfg.verify = ['touch "$TMPDIR/scratch-data" && touch output.xml']
    item = await process(context)
    assert item.stage == Stage.READY, item.reason
    artifacts = context.repo / ".factory/artifacts"
    assert list(artifacts.rglob("output.xml"))
    assert not list(artifacts.rglob("scratch-data"))


async def test_npm_ci_uses_base_lockfile_and_sandboxed_test(context, tmp_path_factory):
    import json
    import shlex
    import shutil

    if not shutil.which("npm"):
        pytest.skip("requires npm")
    cache = tmp_path_factory.mktemp("npm-cache")
    package = {"name": "sample", "version": "1.0.0", "scripts": {"test": "node test.js"}}
    lock = {"lockfileVersion": 3, "packages": {"": package}}
    (context.repo / "package.json").write_text(json.dumps(package))
    (context.repo / "package-lock.json").write_text(json.dumps(lock))
    git(context.repo, "add", "package.json", "package-lock.json")
    git(context.repo, "commit", "-m", "sample npm project")

    def edit(wt):
        (wt / "test.js").write_text("require('node:assert').ok(process.env.HOME.startsWith(process.cwd()))")

    context.cfg.setup = [f"npm ci --cache {shlex.quote(str(cache))} --offline --no-audit --no-fund"]
    context.cfg.verify = ["npm test"]
    context.cfg.max_repairs = 0
    context.agent = FakeAgent([edit])
    state = await process(context)
    assert state.stage == Stage.READY, state.reason


async def test_agent_replacing_git_pointer_needs_you(context):
    def replace_pointer(wt):
        (wt / ".git").write_text("gitdir: .fake\n")

    context.agent = FakeAgent([replace_pointer])
    item = await process(context)
    assert item.stage == Stage.NEEDS_YOU
    assert item.reason == "worktree .git pointer modified"
    assert item.attempts == 0
