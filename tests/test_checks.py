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


async def test_checks_read_only_worktree_sources_and_toolchains(tmp_path, monkeypatch):
    from shlex import quote

    home = tmp_path / "home"
    repo = tmp_path / "repo"
    wt = repo / ".factory/worktrees/factory-one"
    wt.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    denied = [repo / ".env", repo / "main.py", wt.parent / "factory-two/other.py",
              home / ".ssh/example", home / ".aws/example", tmp_path / "unrelated"]
    denied += [wt / "src" / name for name in (
        ".env", ".env.local", "server.pem", "server.key", "id_rsa.pub", "id_ed25519",
        "service-credentials.json", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    )]
    denied.append(wt / ".env")
    allowed = [wt / "src/main.py", home / ".cache/sample"]
    for path in denied + allowed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture")
    (wt / "link").symlink_to(repo / "main.py")
    denied.append(wt / "link")
    for path in allowed:
        result = await run_checks(wt, [f"cat {quote(str(path))}"], 5, tmp_path / "log")
        assert result.passed, result.report
    readable = []
    for path in denied:
        result = await run_checks(wt, [f"cat {quote(str(path))}"], 5, tmp_path / "log")
        if result.passed:
            readable.append(str(path.relative_to(tmp_path)))
    assert not readable


def test_linux_policy_starts_empty_and_masks_secret_reads(tmp_path, monkeypatch):
    from pathlib import Path
    from factory.verification import checks

    monkeypatch.setattr(checks.sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    wt = tmp_path / "wt"
    wt.mkdir()
    secret = wt / "private.key"
    secret.touch()
    args = checks._sandbox("true", wt, tmp_path)
    assert ["--ro-bind", "/", "/"] not in [args[i:i+3] for i in range(len(args))]
    mask = Path(args[args.index(str(secret)) - 1])
    assert mask.is_file() and mask.stat().st_mode & 0o777 == 0


async def test_macos_xcode_shims_in_verification_sandbox(tmp_path):
    import sys
    import pytest

    if sys.platform != "darwin":
        pytest.skip("macOS Xcode shims")
    commands = [f"/usr/bin/{tool} --version" for tool in ("git", "make", "python3", "clang")]
    result = await run_checks(tmp_path, commands, 20, tmp_path / "log")
    assert result.passed, result.report
