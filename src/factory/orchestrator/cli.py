import asyncio
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import typer

from factory.config import ConfigError, ensure_factory_dir, load_config
from factory.integrations.sources import resolve
from factory.integrations.tasks import TaskError, parse_task
from factory.queue.state import RunState, TaskState, latest_run_id, load, new_run_id, run_dir, save
from factory.workers.agents import make_agent, sandbox_available
from factory.workers.prompts import load_agent_systems
from factory.workers.workspace import preflight
from .pipeline import Ctx
from .scheduler import run_all
from .summary import render_summary

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
agent_factory = make_agent


@contextmanager
def _errors():
    try:
        yield
    except (ConfigError, TaskError, OSError, ValueError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    except KeyboardInterrupt:
        typer.echo("Interrupted. Use factory resume to continue.", err=True)
        raise typer.Exit(130)


def _read(repo, run_id):
    name = run_id or latest_run_id(repo)
    if not name:
        raise ConfigError("no saved runs")
    state = load(repo, name)
    if state.run_id != name or state.repo != str(repo):
        raise ConfigError("run does not belong to this repository")
    return state


async def _execute(repo, cfg, refs=None, state=None):
    await preflight(repo, cfg.base_branch)
    if not sandbox_available():
        raise ConfigError("sandbox unavailable; refusing to run")
    work_mode, review_skill = load_agent_systems(cfg.agent_systems)
    if state is None:
        tasks = resolve(refs, repo)
        ensure_factory_dir(repo)
        name = new_run_id()
        root = run_dir(repo, name)
        root.mkdir(parents=True, exist_ok=False)
        (root / "tasks").mkdir()
        state = RunState(name, str(repo), cfg.agent,
                         {t.id: TaskState(t.id, title=t.title) for t in tasks})
        for task in tasks:
            (root / "tasks" / f"{task.id}.md").write_text(task.text)
        save(state, repo)
    else:
        root = run_dir(repo, state.run_id)
        tasks = [parse_task(key, (root / "tasks" / f"{key}.md").read_text(), item.title)
                 for key, item in state.tasks.items()]
    ctx = Ctx(repo, cfg, state, agent_factory(state.agent), agent_factory(cfg.review_agent or state.agent),
              work_mode, review_skill, asyncio.Lock())
    await run_all(ctx, tasks)
    typer.echo(render_summary(state))


@app.command()
def run(refs: list[str], workers: Optional[int] = typer.Option(None),
        agent: Optional[str] = typer.Option(None)):
    """Run Markdown tasks or GitHub issues from the repository root."""
    with _errors():
        repo = Path.cwd()
        cfg = load_config(repo, {"workers": workers, "agent": agent})
        asyncio.run(_execute(repo, cfg, refs=refs))


@app.command()
def status(run_id: Optional[str] = typer.Argument(None)):
    """Show a saved run, defaulting to the latest."""
    with _errors():
        typer.echo(render_summary(_read(Path.cwd(), run_id)))


@app.command()
def logs(task_id: str, run_id: Optional[str] = typer.Option(None, "--run")):
    """Print a task's log."""
    with _errors():
        repo = Path.cwd()
        state = _read(repo, run_id)
        if task_id not in state.tasks:
            raise ConfigError(f"unknown task {task_id}")
        typer.echo((run_dir(repo, state.run_id) / "logs" / f"{task_id}.log").read_text(), nl=False)


@app.command()
def resume(run_id: Optional[str] = typer.Argument(None)):
    """Continue unfinished tasks using saved task files."""
    with _errors():
        repo = Path.cwd()
        state = _read(repo, run_id)
        asyncio.run(_execute(repo, load_config(repo, {"agent": state.agent}), state=state))
