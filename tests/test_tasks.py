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


def test_comments_and_code_fences():
    task = parse_task("a", """- Paths: src/  # scope
- Dependencies: none  # frozen
## Acceptance criteria
- first
```sh
# comment
```
- second""")
    assert task.paths == ["src/"] and task.no_new_deps
    assert task.acceptance_criteria == ["first", "second"]


@pytest.mark.parametrize("value", [
    "none", "None.", "none (stdlib only)", "no new", "NO NEW DEPS", "No new dependencies.",
])
def test_dependency_restrictions(value):
    task = parse_task("a", f"- Dependencies: {value}\n- Acceptance criteria: ok")
    assert task.no_new_deps


@pytest.mark.parametrize("value", [
    "no new dependencies", "No new deps.", "Keep the API. DO NOT ADD DEPENDENCIES.",
])
def test_constraints_can_forbid_dependencies(value):
    task = parse_task("a", f"## Constraints\n- {value}\n## Acceptance criteria\n- ok")
    assert task.no_new_deps


@pytest.mark.parametrize("value", ["requests", "pytest-asyncio, foo.bar, @scope/name", "\n  - a\n  - b"])
def test_dependency_package_names(value):
    task = parse_task("a", f"- Dependencies: {value}\n- Acceptance criteria: ok")
    assert not task.no_new_deps


@pytest.mark.parametrize("value", ["as needed", "one,,two", "???", "only if absolutely required"])
def test_reject_unknown_dependency_policy(value):
    with pytest.raises(TaskError, match="Dependencies"):
        parse_task("a", f"- Dependencies: {value}\n- Acceptance criteria: ok")
