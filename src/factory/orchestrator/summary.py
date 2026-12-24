from collections import Counter

from factory.queue.state import RunState


def render_summary(state: RunState) -> str:
    rows = [("Task", "Branch", "Stage", "Attempts/repairs", "Notes")]
    lessons = []
    failures = Counter()
    for task in state.tasks.values():
        status = task.stage.value + (" (interrupted)" if task.interrupted else "")
        detail = task.reason or "; ".join(task.notes)
        rows.append((task.task_id, task.branch or "-", status, f"{task.attempts}/{task.repairs}",
                     " ".join(detail.splitlines())))
        lessons.extend(task.violations)
        if task.reason:
            failures[task.reason.split(":", 1)[0]] += 1
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = [f"Run {state.run_id}"]
    for row in rows:
        lines.append("  ".join(s.ljust(w) for s, w in zip(row, widths)).rstrip())
    if state.combined:
        lines.append(f"Combined: {state.combined}")
    lessons.extend(f"{reason} ({n} tasks)" for reason, n in failures.items() if n > 1)
    if lessons:
        lines.append("Lessons:")
        lines.extend(f"- {item}" for item in dict.fromkeys(lessons))
    return "\n".join(lines)
