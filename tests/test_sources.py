import subprocess
from unittest.mock import Mock

import pytest
from factory.integrations.sources import TaskError, load_github, resolve


def test_github_ref_builds_command():
    gh = Mock(return_value=subprocess.CompletedProcess([], 0, '{"title":"Build","body":"- Acceptance criteria: ok"}'))
    task = load_github("o/r#45", gh)
    assert gh.call_args.args[0] == ["gh", "issue", "view", "45", "--repo", "o/r", "--json", "number,title,body"]
    assert task.id == "gh-45" and task.goal == "Build"


def test_github_failure_names_ref():
    with pytest.raises(TaskError, match="^o/r#45: could not resolve"):
        load_github("o/r#45", Mock(return_value=subprocess.CompletedProcess([], 1, "", "could not resolve")))


def test_missing_local_file_names_ref(tmp_path):
    with pytest.raises(TaskError, match="missing.md"):
        resolve(["missing.md"], tmp_path)


def test_duplicate_ids_rejected(tmp_path):
    (tmp_path / "a.md").write_text("- Acceptance criteria: ok")
    with pytest.raises(TaskError, match="duplicate"):
        resolve(["a.md", "a.md"], tmp_path)
