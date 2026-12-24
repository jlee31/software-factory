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


async def test_checks_do_not_inherit_sensitive_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SAMPLE_PRIVATE_VALUE", "sentinel")
    result = await run_checks(tmp_path, ['test -z "$SAMPLE_PRIVATE_VALUE"'], 5, tmp_path / "log")
    assert result.passed


async def test_checks_cannot_read_private_home_files(tmp_path, monkeypatch):
    home = tmp_path / "home"
    wt = tmp_path / "wt"
    wt.mkdir()
    (home / ".ssh").mkdir(parents=True)
    marker = home / ".ssh" / "example"
    marker.write_text("sentinel")
    monkeypatch.setenv("HOME", str(home))
    result = await run_checks(wt, [f"cat '{marker}'"], 5, tmp_path / "log")
    assert not result.passed and "sentinel" not in result.report
