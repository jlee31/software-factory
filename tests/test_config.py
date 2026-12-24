import pytest
from factory.config import ConfigError, ensure_factory_dir, load_config


def test_defaults_when_keys_missing(git_repo):
    cfg = load_config(git_repo)
    assert (cfg.workers, cfg.max_repairs, cfg.agent) == (2, 2, "claude")


def test_overrides_win(git_repo):
    cfg = load_config(git_repo, {"workers": 5, "agent": None})
    assert (cfg.workers, cfg.agent) == (5, "claude")


def test_missing_toml_raises(tmp_path):
    with pytest.raises(ConfigError, match="factory.toml"):
        load_config(tmp_path)


def test_ensure_factory_dir_gitignore(tmp_path):
    assert (ensure_factory_dir(tmp_path) / ".gitignore").read_text() == "*\n!factory.toml\n!.gitignore\n"


def test_invalid_workers(git_repo):
    with pytest.raises(ConfigError, match="workers"):
        load_config(git_repo, {"workers": 0})
