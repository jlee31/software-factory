import re
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

from factory.integrations.tasks import Task

MANIFESTS = {
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "pyproject.toml",
    "poetry.lock", "uv.lock", "go.mod", "go.sum", "Cargo.toml", "Cargo.lock",
    "Gemfile", "Gemfile.lock",
}
SKIP = re.compile(r"\.(skip|only)\s*\(|\bx(it|describe)\s*\(|@pytest\.mark\.skip|@unittest\.skip|t\.Skip\s*\(")


def _test_file(path: PurePosixPath) -> bool:
    patterns = ("test_*.py", "*_test.py", "*_test.go", "*.test.*", "*.spec.*")
    return bool({"tests", "test", "__tests__"}.intersection(path.parts[:-1])) or any(
        fnmatchcase(path.name, pattern) for pattern in patterns
    )


def check_guardrails(task: Task, changes: list[tuple[str, str]], diff_text: str,
                     max_lines: int) -> list[str]:
    violations = [] if changes else ["empty diff"]
    for status, name in changes:
        path = PurePosixPath(name)
        if status == "D" and _test_file(path):
            violations.append(f"deleted test file: {name}")
        if task.paths and not any(path.is_relative_to(prefix) for prefix in task.paths):
            violations.append(f"outside task paths: {name}")
        if task.no_new_deps and (path.name in MANIFESTS or fnmatchcase(path.name, "requirements*.txt")):
            violations.append(f"dependency file changed: {name}")

    size = 0
    for line in diff_text.splitlines():
        if line.startswith(("+++ ", "--- ")) or not line.startswith(("+", "-")):
            continue
        size += 1
        if line.startswith("+") and SKIP.search(line):
            violations.append(f"added skip/only marker: {line[1:160].strip()}")
    if size > max_lines:
        violations.append(f"diff exceeds {max_lines} lines ({size})")
    return violations
