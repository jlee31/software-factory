from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ImportError:
    import tomli as tomllib


class ConfigError(Exception):
    pass


@dataclass
class Config:
    base_branch: str = "main"
    agent: str = "claude"
    review_agent: str | None = None
    workers: int = 2
    task_timeout_minutes: int = 30
    max_repairs: int = 2
    verify: list[str] = field(default_factory=list)
    setup: list[str] = field(default_factory=list)
    agent_systems: Path = Path("~/dev/agent-systems").expanduser()
    max_diff_lines: int = 2000


def load_config(repo: Path, overrides: dict | None = None) -> Config:
    path = repo / ".factory/factory.toml"
    try:
        data = tomllib.loads(path.read_text())
        data.update({k: v for k, v in (overrides or {}).items() if v is not None})
        cfg = Config(**data)
        cfg.agent_systems = repo / Path(cfg.agent_systems).expanduser()
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    for key in ("workers", "task_timeout_minutes", "max_repairs", "max_diff_lines"):
        n = getattr(cfg, key)
        minimum = 0 if key == "max_repairs" else 1
        if type(n) is not int or n < minimum:
            raise ConfigError(f"{key} must be an integer >= {minimum}")
    for key in ("verify", "setup"):
        commands = getattr(cfg, key)
        if not isinstance(commands, list) or not all(isinstance(c, str) and c.strip() for c in commands):
            raise ConfigError(f"{key} must be a list of commands")
    for agent in (cfg.agent, cfg.review_agent if cfg.review_agent is not None else cfg.agent):
        if agent not in ("claude", "codex"):
            raise ConfigError("agent must be claude or codex")
    if not isinstance(cfg.base_branch, str) or not cfg.base_branch:
        raise ConfigError("invalid base_branch")
    return cfg


def ensure_factory_dir(repo: Path) -> Path:
    root = repo / ".factory"
    root.mkdir(exist_ok=True)
    ignore = root / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n!factory.toml\n!.gitignore\n")
    return root
