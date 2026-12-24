from factory.integrations.tasks import parse_task
from factory.verification.guardrails import check_guardrails

TASK = parse_task("t", "- Acceptance criteria:\n  - works\n")


def test_gutted_test_replaced_under_same_name_is_flagged():
    # Real 40-assert test file deleted; a trivial file with the same basename added elsewhere.
    # Git cannot pair them as a rename (content differs), so it reports D + A.
    changes = [("D", "tests/test_auth.py"), ("A", "tests/legacy/test_auth.py"), ("M", "src/auth.py")]
    diff = "+def test_auth():\n+    pass\n" + "-    assert x\n" * 40
    assert check_guardrails(TASK, changes, diff, 2000), "deleting a test and adding a same-name stub passes guardrails"


def test_imperative_pytest_skip_is_flagged():
    diff = "+    pytest.skip('flaky')\n"
    assert check_guardrails(TASK, [("M", "tests/test_a.py")], diff, 2000)
