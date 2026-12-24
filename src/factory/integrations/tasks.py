import re
from collections import defaultdict
from dataclasses import dataclass


class TaskError(Exception):
    pass


@dataclass
class Task:
    id: str
    title: str
    text: str
    goal: str
    acceptance_criteria: list[str]
    paths: list[str]
    no_new_deps: bool


NO_NEW = re.compile(r"^\s*(?:none|no\s+new(?:\s+(?:dependencies|deps))?)\b", re.I)
CONSTRAINT = re.compile(r"\b(?:no\s+new\s+(?:dependencies|deps)|do\s+not\s+add\s+dependencies)\b", re.I)
PACKAGE = re.compile(r"(?:@[\w.-]+/)?[\w](?:[\w.-]*[\w])?", re.ASCII)


def _no_new_deps(dependencies: list[str], constraints: list[str]) -> bool:
    if NO_NEW.match(" ".join(dependencies)):
        return True
    for row in dependencies:
        if not all(PACKAGE.fullmatch(name.strip()) for name in row.split(",")):
            raise TaskError("Dependencies must specify 'none', 'no new deps', or a list of package names")
    return bool(CONSTRAINT.search(" ".join(constraints)))


def parse_task(task_id: str, text: str, title: str = "") -> Task:
    if not re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", task_id) or task_id.endswith(".lock"):
        raise TaskError(f"invalid task id {task_id!r}")
    fields = defaultdict(list)
    current = ""
    heading = False
    fence = ""
    for line in text.splitlines():
        if fence:
            if line.strip().startswith(fence):
                fence = ""
            continue
        if line.lstrip().startswith(("```", "~~~")):
            fence = line.lstrip()[:3]
            continue
        if match := re.match(r"^#+\s+(.+)", line):
            current = match[1].strip().rstrip(":").lower()
            heading = line.startswith("##")
            continue
        if not heading and (match := re.match(r"^[-*]\s+([^:]+):(.*)", line)):
            current = match[1].strip().lower()
            line = match[2]
        value = re.sub(r"^(?:[-*]|\d+\.)\s+(?:\[[xX ]\]\s*)?", "", line.strip())
        if current in ("paths", "dependencies"):
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        if value:
            fields[current].append(value.strip())
    criteria = fields["acceptance criteria"]
    if not criteria:
        raise TaskError("missing acceptance criteria")
    paths = [p.strip() for row in fields["paths"] for p in row.split(",") if p.strip()]
    goal = "\n".join(fields["goal"] or fields["objective"]) or title
    return Task(task_id, title, text, goal, criteria, paths,
                _no_new_deps(fields["dependencies"], fields["constraints"]))
