from unittest.mock import AsyncMock

import pytest
from factory import shell
from factory.workers.agents import ClaudeAgent, CodexAgent, sandbox_available


@pytest.mark.parametrize("agent,output", [
    (ClaudeAgent, '{"session_id":"fake-id","result":"ok"}'),
    (CodexAgent, '{"type":"thread.started","thread_id":"fake-id"}\n{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n{"type":"turn.completed"}')
])
async def test_agent_argv(agent, output, monkeypatch, tmp_path):
    mock = AsyncMock(return_value=shell.CmdResult(0, output, False))
    monkeypatch.setattr(shell, "run", mock)
    log = tmp_path / "task.log"
    worker = agent()
    result = await worker.start("private prompt", tmp_path, 1, log)
    assert result.ok and result.output == "ok" and result.session_id == "fake-id"
    await worker.resume("fake-id", "private prompt", tmp_path, 1, log)
    assert "private prompt" not in log.read_text()
    for i, call in enumerate(mock.call_args_list):
        argv = call.args[0]
        assert "dangerously" not in str(argv)
        if agent is ClaudeAgent:
            assert "-p" in argv and "--output-format json" in " ".join(argv) and "--settings" in argv
            assert argv[argv.index("--setting-sources") + 1] == ""
            assert not i or "--resume fake-id" in " ".join(argv)
            assert "failIfUnavailable" in log.read_text()
        else:
            assert 'default_permissions="factory"' in argv
            assert "permissions.factory.network.enabled=false" in argv
            assert not i or "resume fake-id" in " ".join(argv)


@pytest.mark.parametrize("agent", [ClaudeAgent, CodexAgent])
async def test_unparseable_output_not_ok(agent, tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run", AsyncMock(return_value=shell.CmdResult(0, "bad", False)))
    result = await agent().start("prompt", tmp_path, 1, tmp_path / "log")
    assert not result.ok and result.output == "bad"


def test_sandbox_available_matrix():
    assert sandbox_available("darwin", lambda name: name)
    assert not sandbox_available("linux", lambda name: None)
    assert not sandbox_available("win32")


async def test_codex_rejects_partial_turn(tmp_path, monkeypatch):
    raw = '{"type":"thread.started","thread_id":"s"}\n{"type":"item.completed","item":{"type":"agent_message","text":"draft"}}\ncrash'
    monkeypatch.setattr(shell, "run", AsyncMock(return_value=shell.CmdResult(0, raw, False)))
    result = await CodexAgent().start("prompt", tmp_path, 1, tmp_path / "log")
    assert not result.ok and "crash" in result.output


def test_claude_denies_tool_edits_to_git_pointer(tmp_path):
    _, settings = ClaudeAgent().command(None, tmp_path, tmp_path / "task.log")
    assert {"Edit(.git)", "Edit(.git/**)"} <= set(settings["permissions"]["deny"])
    assert str(tmp_path / ".git") in settings["sandbox"]["filesystem"]["denyWrite"]


def test_claude_read_policy_in_settings_file(tmp_path):
    import json
    wt = tmp_path / ".factory/worktrees/factory-a"
    argv, _ = ClaudeAgent().command(None, wt, tmp_path / "agent.log")
    settings = json.loads((tmp_path / "agent.sandbox.json").read_text())
    fs = settings["sandbox"]["filesystem"]
    assert str(wt) in fs["allowRead"] and "/" in fs["denyRead"]
    assert str(tmp_path) not in fs["allowRead"]
    assert "Read(**/.env*)" in settings["permissions"]["deny"]
    assert "Read(**/*.pem)" in settings["permissions"]["deny"]
    assert "--restricted" in argv


def test_codex_read_policy_applies_to_start_and_resume(tmp_path):
    for session in (None, "session"):
        argv, _ = CodexAgent().command(session, tmp_path, tmp_path / "agent.log")
        assert 'default_permissions="factory"' in argv
        assert '"**/.env*"="deny"' in str(argv)
        assert '".git"="read"' in str(argv)
        assert "permissions.factory.network.enabled=false" in argv


def test_codex_includes_runtime_minimum(tmp_path):
    argv, _ = CodexAgent().command(None, tmp_path, tmp_path / "agent.log")
    assert '":minimal"="read"' in str(argv)
