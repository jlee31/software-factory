import pytest
from tests.conftest import git
from factory.config import ConfigError
from factory.workers import workspace as ws


async def test_new_branch_name(git_repo):
    branch, wt = await ws.create_worktree(git_repo, "t1", "main")
    assert branch == "factory/t1" and wt.is_dir()


async def test_existing_branch_gets_suffix(git_repo):
    tip = git(git_repo, "rev-parse", "HEAD")
    for name in ["factory/t1", "factory/t1-2"]:
        git(git_repo, "branch", name)
    assert (await ws.create_worktree(git_repo, "t1", "main"))[0] == "factory/t1-3"
    assert git(git_repo, "rev-parse", "factory/t1") == tip


async def test_blocked_reason_read_and_removed(tmp_path):
    path = tmp_path / "FACTORY_BLOCKED.md"
    path.write_text("help")
    assert await ws.blocked_reason(tmp_path) == "help"
    assert not path.exists()


async def test_commit_all_nothing_returns_false(git_repo):
    _, wt = await ws.create_worktree(git_repo, "a", "main")
    assert not await ws.commit_all(wt, "empty")


async def test_commit_all_message_and_changes_lists_deleted(git_repo):
    _, wt = await ws.create_worktree(git_repo, "a", "main")
    (wt / "test_example.py").unlink()
    assert await ws.commit_all(wt, "message")
    assert git(wt, "log", "-1", "--format=%s") == "message"
    assert ("D", "test_example.py") in await ws.changes(wt, "main")


async def test_combined_merge_conflict(git_repo):
    tip = git(git_repo, "rev-parse", "main")
    for name in ["a", "b"]:
        _, wt = await ws.create_worktree(git_repo, name, "main")
        (wt / "test_example.py").write_text(name)
        await ws.commit_all(wt, name)
    result = await ws.combined_merge(git_repo, "main", ["factory/a", "factory/b"])
    assert not result.ok and "factory/b" in result.conflict_branches
    assert result.conflict_files == ["test_example.py"]
    assert git(git_repo, "rev-parse", "main") == tip
    await ws.remove_worktree(git_repo, result.wt)


async def test_preflight_not_git(tmp_path):
    with pytest.raises(ConfigError, match="git"):
        await ws.preflight(tmp_path, "main")


async def test_preflight_missing_base(git_repo):
    with pytest.raises(ConfigError, match="missing"):
        await ws.preflight(git_repo, "missing")


async def test_commit_and_checkout_ignore_repository_hooks(git_repo):
    git(git_repo, "config", "core.hooksPath", ".hooks")
    _, wt = await ws.create_worktree(git_repo, "hooks", "main")
    (wt / ".hooks").mkdir()
    for event in ("pre-commit", "prepare-commit-msg", "post-commit", "post-checkout"):
        hook = wt / ".hooks" / event
        hook.write_text(f"#!/bin/sh\necho {event} >> '{git_repo / 'hook-ran'}'\n")
        hook.chmod(0o755)
    await ws.commit_all(wt, "hooks")
    async with ws.verification_tree(git_repo, git(wt, "rev-parse", "HEAD")):
        pass
    assert not (git_repo / "hook-ran").exists()


async def test_rename_with_edit_and_unrelated_deletion(git_repo):
    (git_repo / "test_math.py").write_text("def test_one():\n    assert True\n" * 4)
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-m", "tests")
    _, wt = await ws.create_worktree(git_repo, "move", "main")
    old = wt / "test_math.py"
    (wt / "test_arithmetic.py").write_text(old.read_text() + "# renamed\n")
    old.unlink()
    (wt / "test_example.py").unlink()
    await ws.commit_all(wt, "move and delete")
    names = await ws.changes(wt, "main")
    assert ("R", "test_math.py") in names
    assert ("D", "test_example.py") in names


async def test_worktree_git_commands_explicitly_pin_metadata(git_repo, monkeypatch):
    branch, wt = await ws.create_worktree(git_repo, "pin", "main")
    original = ws.run
    commands = []

    async def record(cmd, cwd):
        commands.append(cmd)
        return await original(cmd, cwd)

    monkeypatch.setattr(ws, "run", record)
    await ws.checked_head(git_repo, wt, branch, clean=True)
    await ws.commit_all(wt, "empty")
    await ws.changes(wt, "main")
    await ws.diff(wt, "main")
    for cmd in commands:
        assert f"--git-dir={git_repo}/.git/worktrees/{wt.name}" in cmd
        assert f"--work-tree={wt}" in cmd
