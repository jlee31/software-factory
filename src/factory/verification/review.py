import json
import re
from collections import Counter
from dataclasses import dataclass

from factory.integrations.tasks import Task


@dataclass
class Review:
    criteria: list[dict]
    findings: list[dict]


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_review(output: str) -> Review | None:
    # Only decode complete top-level values. Never search inside a broken wrapper.
    decoder = json.JSONDecoder()
    data = None
    pos = 0
    while match := re.search(r"[{\[]", output[pos:]):
        try:
            candidate, pos = decoder.raw_decode(output, pos + match.start())
            if isinstance(candidate, dict):
                data = candidate
        except ValueError:
            # Skip simple prose annotations without descending into JSON wrappers.
            start = pos + match.start()
            annotation = re.match(r'\[[^{}\[\]\n]*\]|\{[^{}\[\]"\n]*\}', output[start:])
            if annotation:
                pos = start + annotation.end()
                continue
            if data is not None and output[pos:pos + match.start()].strip().strip("`"):
                break
            return None
    if not isinstance(data, dict):
        return None
    criteria, findings = data.get("criteria"), data.get("findings")
    if not isinstance(criteria, list) or not isinstance(findings, list):
        return None
    for row in criteria:
        if not (isinstance(row, dict) and _text(row.get("criterion"))
                and isinstance(row.get("met"), bool) and _text(row.get("evidence"))):
            return None
    for row in findings:
        if not (isinstance(row, dict) and row.get("severity") in ("high", "medium", "low")
                and _text(row.get("text"))):
            return None
    return Review(criteria, findings)


def review_verdict(review: Review | None, task: Task) -> tuple[bool, list[str]]:
    if review is None:
        return False, ["review unreadable"]
    covered = Counter(row["criterion"].strip() for row in review.criteria)
    missing = Counter(task.acceptance_criteria) - covered
    notes = [f"missing criterion: {item}" for item in missing]
    for row in review.criteria:
        if not row["met"]:
            notes.append(f"unmet: {row['criterion']} — {row['evidence']}")
    passed = not notes
    for finding in review.findings:
        notes.append(f"{finding['severity']}: {finding['text']}")
        if finding["severity"] == "high":
            passed = False
    return passed, notes
