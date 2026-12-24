from factory.verification.checks import run_checks


async def test_checks_stop_at_first_failure(tmp_path):
    result = await run_checks(tmp_path, ["true", "false", "echo never"], 1, tmp_path / "log")
    assert not result.passed and "never" not in result.report and "$ false" in result.report


async def test_checks_all_pass(tmp_path):
    assert (await run_checks(tmp_path, ["true"], 1, tmp_path / "log")).passed


async def test_checks_cannot_write_outside_worktree(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    result = await run_checks(wt, ["echo x > ../outside"], 5, tmp_path / "log")
    assert not result.passed and not (tmp_path / "outside").exists()
