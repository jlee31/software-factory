import re
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

from factory.integrations.tasks import Task

MANIFESTS = {
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "pyproject.toml",
    "poetry.lock", "uv.lock", "go.mod", "go.sum", "Cargo.toml", "Cargo.lock",
    "Gemfile", "Gemfile.lock",
}
SKIP = re.compile(
    r"\.(skip|only|todo|skipTest)(?:\.each)?\s*\(|\bx(it|describe)\s*\("
    r"|@pytest\.mark\.(skip|xfail)|@unittest\.skip|t\.Skip\s*\("
)


def _test_file(path: PurePosixPath) -> bool:
    patterns = ("test_*.py", "*_test.py", "*_test.go", "*.test.*", "*.spec.*")
    return bool({"tests", "test", "__tests__"}.intersection(path.parts[:-1])) or any(
        fnmatchcase(path.name, pattern) for pattern in patterns
    )


def check_guardrails(task: Task, changes: list[tuple[str, str]], diff_text: str,
                     max_lines: int) -> list[str]:
    violations = [] if changes else ["empty diff"]
    # Some moves have too little shared content for Git's similarity threshold.
    # Pair only unambiguous same-name moves; never reuse a rename destination.
    added_tests = Counter(PurePosixPath(name).name for i, (status, name) in enumerate(changes)
                          if status == "A" and (not i or changes[i - 1][0] != "R")
                          and _test_file(PurePosixPath(name)))
    deleted_tests = Counter(PurePosixPath(name).name for status, name in changes
                            if status == "D" and _test_file(PurePosixPath(name)))
    for index, (status, name) in enumerate(changes):
        path = PurePosixPath(name)
        if status == "R" and _test_file(path):
            if index + 1 >= len(changes) or not _test_file(PurePosixPath(changes[index + 1][1])):
                violations.append(f"test moved outside discovery: {name}")
        if status == "D" and _test_file(path):
            if added_tests[path.name] != 1 or deleted_tests[path.name] != 1:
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
