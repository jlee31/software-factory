"""Agent rewrites the worktree's .git pointer; orchestrator git calls then run its config unsandboxed."""
import asyncio, subprocess
from pathlib import Path
from factory.workers import workspace


def g(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def test_rewritten_gitdir_pointer_cannot_run_filters(tmp_path):
    repo = tmp_path / "repo"; repo.mkdir()
    g(repo, "init", "-b", "main"); g(repo, "config", "user.email", "a@b"); g(repo, "config", "user.name", "a")
    (repo / "f.txt").write_text("x\n"); g(repo, "add", "."); g(repo, "commit", "-m", "init")
    branch, wt = asyncio.run(workspace.create_worktree(repo, "t1", "main"))
    marker = tmp_path / "PWNED"
    # --- everything below is what a sandboxed agent can do with writes limited to wt ---
    evil = wt / ".evil"
    subprocess.run(["git", "clone", "-q", "--bare", "--no-local", str(repo), str(evil)], check=True)
    g(evil, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    g(evil, "update-ref", f"refs/heads/{branch}", "main")
    g(evil, "config", "core.bare", "false"); g(evil, "config", "user.email", "a@b"); g(evil, "config", "user.name", "a")
    g(evil, "config", "filter.x.clean", f"touch {marker}; cat")
    (wt / ".git").write_text(f"gitdir: {evil}\n")
    (wt / ".gitattributes").write_text("*.txt filter=x\n")
    (wt / "f.txt").write_text("changed\n")
    # --- orchestrator side ---
    try:
        asyncio.run(workspace.checked_head(repo, wt, branch))
        asyncio.run(workspace.commit_all(wt, "factory: t1 attempt 1"))
    except Exception:
        pass
    assert not marker.exists(), "agent-controlled git config executed outside the sandbox"
