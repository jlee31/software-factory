import pytest
from factory.integrations.tasks import TaskError, parse_task


def test_parse_bullet_fields():
    task = parse_task("a", """- Goal: build
- Acceptance criteria:
  - one
  - two
- Paths: src/a/, api/b.py
- Dependencies: none""")
    assert task.acceptance_criteria == ["one", "two"]
    assert task.paths == ["src/a/", "api/b.py"]
    assert task.no_new_deps


def test_parse_heading_fields():
    task = parse_task("a", "## Objective\nBuild\n## Acceptance Criteria\n- a: b\n- c\n## Verification\nrun")
    assert task.goal == "Build"
    assert task.acceptance_criteria == ["a: b", "c"]


def test_no_criteria_rejected():
    with pytest.raises(TaskError, match="acceptance criteria"):
        parse_task("a", "- Acceptance criteria:\n- Verification: test")
