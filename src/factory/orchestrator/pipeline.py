import asyncio
from dataclasses import dataclass
from pathlib import Path

from factory.config import Config
from factory.integrations.tasks import Task
from factory.queue import state
from factory.queue.state import TERMINAL, RunState, Stage, run_dir
from factory.verification.checks import run_checks
from factory.verification.guardrails import check_guardrails
from factory.verification.review import parse_review, review_verdict
from factory.workers import prompts, workspace
from factory.workers.agents import Agent


@dataclass
class Ctx:
    repo: Path
    cfg: Config
    state: RunState
    agent: Agent
    reviewer: Agent
    work_mode: str
    review_skill: str
    lock: asyncio.Lock

    async def save(self) -> None:
        async with self.lock:
            state.save(self.state, self.repo)


async def process_task(ctx: Ctx, task: Task) -> None:
    item = ctx.state.tasks[task.id]
    if item.stage in TERMINAL:
        return
    try:
        await asyncio.wait_for(_process_task(ctx, task), ctx.cfg.task_timeout_minutes * 60)
    except asyncio.TimeoutError:
        item.stage = Stage.NEEDS_YOU
        item.reason = "task timed out"
        item.interrupted = False
        await ctx.save()
    except asyncio.CancelledError:
        item.interrupted = item.stage not in TERMINAL
        await ctx.save()
        raise


async def _process_task(ctx: Ctx, task: Task) -> None:
    item = ctx.state.tasks[task.id]
    item.interrupted = False
    cfg = ctx.cfg
    timeout = cfg.task_timeout_minutes * 60
    log = run_dir(ctx.repo, ctx.state.run_id) / "logs" / f"{task.id}.log"

    async def transition(stage: Stage, reason: str = "") -> None:
        item.stage, item.reason = stage, reason
        await ctx.save()

    async def head(clean=False):
        return await workspace.checked_head(ctx.repo, Path(item.worktree), item.branch, clean=clean)

    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.touch()
        if item.stage == Stage.QUEUED:
            await transition(Stage.WORKSPACE)
        if item.stage == Stage.WORKSPACE:
            if not item.worktree:
                item.branch, wt = await workspace.create_worktree(ctx.repo, task.id, cfg.base_branch)
                item.worktree = str(wt)
                await ctx.save()
            await head()
            setup = await run_checks(Path(item.worktree), cfg.setup, timeout, log, trusted_setup=True)
            if not setup.passed:
                return await transition(Stage.NEEDS_YOU, f"setup failed: {setup.report}")
            await transition(Stage.IMPLEMENTING)

        wt = Path(item.worktree)
        while item.stage not in TERMINAL:
            before = await head()
            if item.stage in (Stage.IMPLEMENTING, Stage.REPAIRING):
                repairing = item.stage == Stage.REPAIRING
                if repairing:
                    if not item.session_id:
                        return await transition(Stage.NEEDS_YOU, "missing repair session")
                    result = await ctx.agent.resume(item.session_id, prompts.repair_prompt(item.failure),
                                                    wt, timeout, log)
                else:
                    result = await ctx.agent.start(prompts.implement_prompt(task, ctx.work_mode),
                                                   wt, timeout, log)
                    item.session_id = result.session_id
                after = await head()
                if not result.ok:
                    message = "agent timed out" if result.timed_out else "agent failed"
                    return await transition(Stage.NEEDS_YOU, f"{message}: {result.output[-2000:]}")
                if after != before:
                    return await transition(Stage.NEEDS_YOU, "agent changed HEAD")
                blocked = await workspace.blocked_reason(wt)
                if blocked is not None:
                    return await transition(Stage.NEEDS_YOU, f"blocked: {blocked}")
                if await workspace.commit_all(wt, f"factory: {task.id} attempt {item.attempts + 1}"):
                    item.attempts += 1
                item.repairs += int(repairing)
                await transition(Stage.VERIFYING)

            elif item.stage == Stage.VERIFYING:
                # Never let ignored files left by the implementer satisfy verification.
                initial = f"refs/heads/{cfg.base_branch}" if cfg.setup else before
                async with workspace.verification_tree(ctx.repo, initial) as clean_wt:
                    if cfg.setup:
                        setup = await run_checks(clean_wt, cfg.setup, timeout, log, trusted_setup=True)
                        if not setup.passed:
                            return await transition(Stage.NEEDS_YOU, f"setup failed: {setup.report}")
                        await workspace.checkout_revision(clean_wt, before)
                    checks = await run_checks(clean_wt, cfg.verify, timeout, log)
                if not checks.passed:
                    item.failure = checks.report
                    if item.repairs >= cfg.max_repairs:
                        return await transition(Stage.NEEDS_YOU,
                                                f"checks failed after {item.repairs} repairs: {checks.report}")
                    await transition(Stage.REPAIRING)
                    continue
                if await head(clean=True) != before:
                    return await transition(Stage.NEEDS_YOU, "checks changed HEAD")
                item.violations = check_guardrails(
                    task, await workspace.changes(wt, cfg.base_branch),
                    await workspace.diff(wt, cfg.base_branch), cfg.max_diff_lines,
                )
                if item.violations:
                    return await transition(Stage.NEEDS_YOU, "; ".join(item.violations))
                item.verified_head = before
                await transition(Stage.REVIEWING)

            elif item.stage == Stage.REVIEWING:
                if before != item.verified_head:
                    await transition(Stage.VERIFYING)
                    continue
                patch = await workspace.diff(wt, cfg.base_branch)
                prompt = prompts.review_prompt(task, patch, ctx.review_skill)
                result = await ctx.reviewer.start(prompt, wt, timeout, log)
                after = await head(clean=True)
                if not result.ok:
                    message = "review timed out" if result.timed_out else "review failed"
                    return await transition(Stage.NEEDS_YOU, f"{message}: {result.output[-2000:]}")
                if after != before:
                    return await transition(Stage.NEEDS_YOU, "review changed HEAD")
                passed, item.notes = review_verdict(parse_review(result.output), task)
                if not passed:
                    return await transition(Stage.NEEDS_YOU, "; ".join(item.notes))
                await transition(Stage.READY)
    except workspace.PointerModified as exc:
        await transition(Stage.NEEDS_YOU, str(exc))
    except workspace.DirtyWorktree as exc:
        await transition(Stage.NEEDS_YOU, f"{item.stage.value}: {exc}")
    except Exception as exc:
        await transition(Stage.NEEDS_YOU, f"internal error: {exc}")
