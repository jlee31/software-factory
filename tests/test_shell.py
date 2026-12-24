from factory.shell import run


async def test_run_captures_output_and_code(tmp_path):
    result = await run("echo hi; exit 3", tmp_path)
    assert result.code == 3 and "hi" in result.output


async def test_run_timeout(tmp_path):
    result = await run("echo starting; sleep 5", tmp_path, timeout=0.2)
    assert result.timed_out and not result.ok and "starting" in result.output


async def test_exec_log(tmp_path):
    log = tmp_path / "log"
    for _ in range(2):
        assert (await run(["echo", "$x"], tmp_path, log=log)).ok
    assert log.read_text() == "$x\n$x\n"


async def test_input(tmp_path):
    assert (await run(["cat"], tmp_path, input_text="task")).output == "task"


async def test_separate_diagnostics(tmp_path):
    result = await run("echo data; echo warning >&2", tmp_path, separate_stderr=True)
    assert result.output == "data\n"
    assert result.stderr == "warning\n"


async def test_timeout_does_not_wait_for_detached_child(tmp_path):
    import asyncio
    command = "python3 -c 'import os,time; os.setsid(); time.sleep(2)' & sleep 5"
    result = await asyncio.wait_for(run(command, tmp_path, timeout=.2), 1)
    assert result.timed_out


async def test_background_job_cannot_write_after_command_returns(tmp_path):
    import asyncio
    await run("(sleep .25; touch late) &", tmp_path)
    await asyncio.sleep(.4)
    assert not (tmp_path / "late").exists()
