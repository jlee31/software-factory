import json

import pytest
from factory.integrations.tasks import parse_task
from factory.verification.review import parse_review, review_verdict

TASK = parse_task("t", "- Acceptance criteria: works")
MET = {"criterion": "works", "met": True, "evidence": "test passed"}


def verdict(criteria, findings=()):
    return review_verdict(parse_review(json.dumps({"criteria": criteria, "findings": findings})), TASK)


def test_all_met_no_high_passes():
    assert verdict([MET]) == (True, [])


def test_unmet_criterion_fails():
    assert not verdict([{**MET, "met": False}])[0]


@pytest.mark.parametrize("severity,passed", [("high", False), ("medium", True), ("low", True)])
def test_findings(severity, passed):
    ok, notes = verdict([MET], [{"severity": severity, "text": "finding"}])
    assert ok is passed and severity in notes[0]


def test_fewer_criteria_than_task_fails():
    assert not verdict([])[0]


def test_wrong_criterion_fails():
    assert not verdict([{**MET, "criterion": "other"}])[0]


def test_malformed_json_unreadable():
    assert review_verdict(parse_review("oops"), TASK) == (False, ["review unreadable"])
    assert not verdict([{**MET, "met": "false"}])[0]


def test_json_inside_fence_parsed():
    body = json.dumps({"criteria": [MET], "findings": []})
    assert review_verdict(parse_review(f"Example {{}}\n```json\n{body}\n```"), TASK)[0]


@pytest.mark.parametrize("template", ['{"draft": %s', '[%s]', '{"draft": %s}', '%s\n{bad'])
def test_rejects_nested_or_truncated_payload(template):
    payload = json.dumps({"criteria": [MET], "findings": []})
    assert parse_review(template % payload) is None


def test_brackets_in_prose_do_not_replace_final_verdict():
    payload = json.dumps({"criteria": [MET], "findings": []})
    review = parse_review(f"Checked [x] and {{customers}}\n{payload}\nReferences: [1, 2]")
    assert review_verdict(review, TASK)[0]
