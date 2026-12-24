import pytest
from factory.integrations.tasks import parse_task
from factory.verification.guardrails import check_guardrails


@pytest.mark.parametrize("changes,diff,expected", [
    ([], "", "empty"),
    ([("D", "src/test_a.py")], "-a", "deleted"),
    ([("M", "src/a")], "+it.only()", "skip"),
    ([("M", "src/a")], "+@pytest.mark.skip", "skip"),
    ([("M", "src2/a")], "+a", "outside"),
    ([("M", "src/package.json")], "+a", "dependency"),
    ([("M", "src/b")], "-a\n+b", "exceeds"),
])
def test_guardrails(changes, diff, expected):
    task = parse_task("a", "- Acceptance criteria: ok\n- Paths: src/\n- Dependencies: none")
    assert expected in " ".join(check_guardrails(task, changes, diff, 1))


def test_clean_change_no_violations():
    task = parse_task("a", "- Acceptance criteria: ok")
    assert not check_guardrails(task, [("A", "x")], "--- /dev/null\n+++ b/x\n+new", 1)


@pytest.mark.parametrize("marker", ["self.skipTest()", "@pytest.mark.xfail", "it.todo()", "test.skip.each([])"])
def test_more_skip_forms(marker):
    task = parse_task("a", "- Acceptance criteria: ok")
    assert check_guardrails(task, [("A", "x")], "+" + marker, 10)


def test_moving_test_out_of_discovery_fails():
    task = parse_task("a", "- Acceptance criteria: ok")
    assert check_guardrails(task, [("R", "tests/a.py"), ("A", "archive/a.py")], "+x", 10)


def test_one_new_test_path_cannot_cover_two_deleted_tests():
    task = parse_task("a", "- Acceptance criteria: ok")
    paths = [("D", "tests/a/test_x.py"), ("D", "tests/b/test_x.py"), ("A", "tests/c/test_x.py")]
    assert check_guardrails(task, paths, "+x", 20)


def test_unrelated_deletion_does_not_disable_move_detection():
    task = parse_task("a", "- Acceptance criteria: ok")
    paths = [("D", "old.txt"), ("D", "tests/test_x.py"), ("A", "tests/new/test_x.py")]
    patch = "deleted file mode 100644\n--- a/old.txt\n+++ /dev/null\n-old\n"
    assert not check_guardrails(task, paths, patch, 20)
