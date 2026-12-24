import os
import stat
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from uuid import uuid4

from factory.config import ConfigError
from factory.shell import run


# Disable repository hooks for every operation, including checkout and merge.
GIT = ("git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")


class PointerModified(Exception):
    def __init__(self):
        super().__init__("worktree .git pointer modified")


def _worktree_git(wt: Path) -> list[str]:
    # Derive both paths from the factory layout. The pointer is only evidence
    # of tampering, never an input to Git's repository selection.
    wt = wt.absolute()
    if wt.parent.parts[-2:] != (".factory", "worktrees") or wt.resolve() != wt:
        raise ValueError("unexpected worktree path")
    git_dir = wt.parents[2] / ".git/worktrees" / wt.name
    expected = os.fsencode(f"gitdir: {git_dir}\n")
    try:
        fd = os.open(wt / ".git", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode) or os.read(fd, len(expected) + 1) != expected:
                raise PointerModified()
        finally:
            os.close(fd)
    except OSError as exc:
        raise PointerModified() from exc
    return [*GIT, f"--git-dir={git_dir}", f"--work-tree={wt}"]


async def _git(cwd: Path, *args: str, repository: bool = False) -> str:
    command = GIT if repository else _worktree_git(cwd)
    result = await run([*command, *args], cwd)
    if not result.ok:
        raise RuntimeError(result.output.strip())
    return result.output


async def preflight(repo: Path, base: str) -> None:
    root = await run([*GIT, "rev-parse", "--show-toplevel"], repo)
    if not root.ok or Path(root.output.strip()).resolve() != repo.resolve():
        raise ConfigError("run from the root of a git repository")
    result = await run([*GIT, "show-ref", "--verify", "--quiet", f"refs/heads/{base}"], repo)
    if not result.ok:
        raise ConfigError(f"missing base branch {base}")


async def create_worktree(repo: Path, task_id: str, base: str) -> tuple[str, Path]:
    root = repo / ".factory/worktrees"
    for n in count(1):
        branch = f"factory/{task_id}" + (f"-{n}" if n > 1 else "")
        wt = root / branch.replace("/", "-")
        exists = await run([*GIT, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], repo)
        if exists.code == 1 and not wt.exists():
            await _git(repo, "worktree", "add", "-b", branch, str(wt), f"refs/heads/{base}", repository=True)
            return branch, wt
        if exists.code not in (0, 1):
            raise RuntimeError(exists.output)


async def blocked_reason(wt: Path) -> str | None:
    path = wt / "FACTORY_BLOCKED.md"
    if path.is_symlink():
        raise ValueError("invalid blocked marker")
    if path.exists():
        reason = path.read_text()
        path.unlink()
        return reason
    return None


async def commit_all(wt: Path, message: str) -> bool:
    await _git(wt, "add", "-A")
    if not await _git(wt, "diff", "--cached", "--name-only"):
        return False
    await _git(wt, "commit", "-m", message)
    return True


async def changes(wt: Path, base: str) -> list[tuple[str, str]]:
    raw = await _git(wt, "diff", "--find-renames=50%", "--name-status", "-z", f"refs/heads/{base}...HEAD")
    fields = iter(raw.split("\0")[:-1])
    result = []
    for status in fields:
        name = next(fields)
        if status.startswith("R"):
            # Scope and dependency rules must see both ends of a move.
            result.extend([("R", name), ("A", next(fields))])
        else:
            result.append((status, name))
    return result


async def diff(wt: Path, base: str) -> str:
    return await _git(wt, "diff", "--find-renames=50%", "--no-ext-diff", f"refs/heads/{base}...HEAD")


@dataclass
class MergeResult:
    ok: bool
    conflict_branches: list[str]
    conflict_files: list[str]
    wt: Path


@asynccontextmanager
async def verification_tree(repo: Path, revision: str):
    wt = repo / ".factory/worktrees" / f"_verify-{uuid4().hex}"
    await _git(repo, "worktree", "add", "--detach", str(wt), revision, repository=True)
    try:
        yield wt
    finally:
        await remove_worktree(repo, wt)


async def checkout_revision(wt: Path, revision: str) -> None:
    await _git(wt, "switch", "--detach", "--no-overwrite-ignore", revision)


async def remove_worktree(repo: Path, wt: Path) -> None:
    if wt.parent != repo / ".factory/worktrees" or not wt.name.startswith(("_combined-", "_verify-")):
        raise ValueError("expected temporary worktree")
    # Preserve untracked reports before asking Git to remove a clean checkout.
    files = await _git(wt, "ls-files", "--others", "--exclude-standard", "-z")
    artifacts = repo / ".factory/artifacts" / wt.name
    for name in files.split("\0")[:-1]:
        target = artifacts / name
        target.parent.mkdir(parents=True, exist_ok=True)
        (wt / name).rename(target)
    # Only factory-owned detached checkouts reach here. Save generated tracked
    # edits before restoring them so ordinary worktree removal stays safe.
    patch = await _git(wt, "diff", "--binary", "--no-ext-diff", "--no-textconv", "HEAD")
    if patch:
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / f"tracked-{uuid4().hex}.patch").write_text(patch)
        await _git(wt, "restore", "--source=HEAD", "--staged", "--worktree", "--", ".")
    await _git(repo, "worktree", "remove", str(wt), repository=True)


async def branch_tip(repo: Path, branch: str) -> str:
    return (await _git(repo, "rev-parse", "--verify", f"refs/heads/{branch}", repository=True)).strip()


async def combined_merge(repo: Path, base: str, branches: list[str],
                         verified: dict[str, str] | None = None,
                         prepare: Callable[[Path], Awaitable[None]] | None = None) -> MergeResult:
    revisions = {}
    for branch in branches:
        tip = await branch_tip(repo, branch)
        if verified is not None and verified.get(branch) != tip:
            raise RuntimeError(f"{branch} changed after review")
        revisions[branch] = tip
    wt = repo / ".factory/worktrees" / f"_combined-{uuid4().hex}"
    await _git(repo, "worktree", "add", "--detach", str(wt), f"refs/heads/{base}", repository=True)
    try:
        if prepare:
            await prepare(wt)
        for branch in branches:
            result = await run([*_worktree_git(wt), "merge", "--no-ff", "--no-edit", revisions[branch]], wt)
            if not result.ok:
                files = await _git(wt, "diff", "--name-only", "--diff-filter=U")
                if not files:
                    raise RuntimeError(result.output)
                await _git(wt, "merge", "--abort")
                return MergeResult(False, [branch], files.splitlines(), wt)
        return MergeResult(True, [], [], wt)
    except BaseException:
        await remove_worktree(repo, wt)
        raise


class DirtyWorktree(Exception):
    pass


async def checked_head(repo: Path, wt: Path, branch: str, *, clean: bool = False) -> str:
    expected = repo / ".factory/worktrees" / branch.replace("/", "-")
    if not branch.startswith("factory/") or wt != expected or wt.resolve() != expected.absolute():
        raise ValueError("unexpected task worktree")
    if (await _git(wt, "symbolic-ref", "HEAD")).strip() != f"refs/heads/{branch}":
        raise ValueError("unexpected task branch")
    if clean and await _git(wt, "status", "--porcelain"):
        raise DirtyWorktree("uncommitted changes in task worktree")
    return (await _git(wt, "rev-parse", "HEAD")).strip()
