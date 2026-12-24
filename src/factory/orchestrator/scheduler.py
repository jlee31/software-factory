import asyncio
from pathlib import PurePosixPath

from factory.integrations.tasks import Task
from factory.queue.state import TERMINAL, Stage, run_dir
from factory.verification.checks import run_checks
from factory.workers.workspace import branch_tip, combined_merge, remove_worktree
from .pipeline import Ctx, process_task


def overlap_groups(tasks: list[Task]) -> list[list[Task]]:
    paths = [[PurePosixPath(p) for p in task.paths] for task in tasks]
    groups: list[list[int]] = []
    for i, current in enumerate(paths):
        joined = [i]
        remaining = []
        for group in groups:
            if any(a.is_relative_to(b) or b.is_relative_to(a)
                   for j in group for a in current for b in paths[j]):
                joined.extend(group)
            else:
                remaining.append(group)
        groups = remaining + [sorted(joined)]
    return [[tasks[i] for i in group] for group in sorted(groups)]


async def _combined(ctx: Ctx, branches: list[str]) -> str:
    verified = {item.branch: item.verified_head for item in ctx.state.tasks.values()}
    log = run_dir(ctx.repo, ctx.state.run_id) / "combined.log"

    async def prepare(wt):
        setup = await run_checks(wt, ctx.cfg.setup, ctx.cfg.task_timeout_minutes * 60,
                                 log, trusted_setup=True)
        if not setup.passed:
            raise RuntimeError(f"setup failed: {setup.report}")

    result = await combined_merge(ctx.repo, ctx.cfg.base_branch, branches, verified, prepare)
    try:
        if not result.ok:
            return f"conflict: {', '.join(result.conflict_branches)} in {', '.join(result.conflict_files)}"
        checks = await run_checks(result.wt, ctx.cfg.verify,
                                  ctx.cfg.task_timeout_minutes * 60, log)
        if not checks.passed:
            return f"merge clean, combined checks fail:\n{checks.report}"
        return f"all {len(branches)} merge and pass together"
    finally:
        await remove_worktree(ctx.repo, result.wt)


async def run_all(ctx: Ctx, tasks: list[Task]) -> None:
    limit = asyncio.Semaphore(ctx.cfg.workers)

    async def process_group(group):
        if len(group) > 1:
            print("Serializing overlapping tasks:", ", ".join(task.id for task in group))
        async with limit:
            for task in group:
                await process_task(ctx, task)

    pending = [task for task in tasks if ctx.state.tasks[task.id].stage not in TERMINAL]
    groups = [asyncio.create_task(process_group(group)) for group in overlap_groups(pending)]
    try:
        await asyncio.gather(*groups)
        ready = [ctx.state.tasks[t.id].branch for t in tasks if ctx.state.tasks[t.id].stage == Stage.READY]
        if len(ready) < 2:
            ctx.state.combined = ""
            ctx.state.combined_heads = {}
        else:
            try:
                heads = {b: await branch_tip(ctx.repo, b) for b in [ctx.cfg.base_branch, *ready]}
                if not ctx.state.combined or list(heads.items()) != list(ctx.state.combined_heads.items()):
                    ctx.state.combined = await _combined(ctx, ready)
                    ctx.state.combined_heads = heads
            except (OSError, RuntimeError) as exc:
                ctx.state.combined = f"combined check failed: {exc}"
                ctx.state.combined_heads = {}
        await ctx.save()
    except (asyncio.CancelledError, KeyboardInterrupt):
        for group in groups:
            if not group.done():
                group.cancel()
        await asyncio.gather(*groups, return_exceptions=True)
        await ctx.save()
        raise
