import subprocess

import pytest


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


@pytest.fixture
def git_repo(tmp_path):
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / ".factory").mkdir()
    (tmp_path / ".factory/factory.toml").write_text('verify=["true"]')
    (tmp_path / "test_example.py").write_text("pass\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "initial")
    return tmp_path


class FakeAgent:
    def __init__(self, script):
        self.script = iter(script)
        self.prompts = []
        self.sessions = []

    async def start(self, prompt, wt, timeout, log):
        from factory.workers.agents import AgentResult
        self.prompts.append(prompt)
        result = next(self.script)(wt)
        return AgentResult("fake-session", result or "", True, False)

    async def resume(self, session_id, prompt, wt, timeout, log):
        self.sessions.append(session_id)
        return await self.start(prompt, wt, timeout, log)


REVIEW = '{"criteria":[{"criterion":"works","met":true,"evidence":"ok.txt exists"}],"findings":[]}'


def write_ok(wt):
    (wt / "ok.txt").write_text("ok")


@pytest.fixture
def context(git_repo):
    import asyncio
    from factory.config import Config
    from factory.orchestrator.pipeline import Ctx
    from factory.queue.state import RunState, TaskState

    return Ctx(git_repo, Config(verify=["test -f ok.txt"]),
               RunState("run", str(git_repo), "claude", {"t1": TaskState("t1")}),
               FakeAgent([write_ok]), FakeAgent([lambda wt: REVIEW]), "work", "review", asyncio.Lock())
