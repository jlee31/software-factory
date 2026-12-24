import asyncio
import os
import signal
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CmdResult:
    code: int
    output: str
    timed_out: bool
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


async def run(cmd: list[str] | str, cwd: Path, timeout: float | None = None,
              log: Path | None = None, env: dict | None = None,
              input_text: str | None = None, separate_stderr: bool = False) -> CmdResult:
    options = dict(cwd=cwd, env=env, start_new_session=True,
                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE if separate_stderr else asyncio.subprocess.STDOUT,
                   stdin=asyncio.subprocess.PIPE if input_text is not None else asyncio.subprocess.DEVNULL)
    if isinstance(cmd, str):
        proc = await asyncio.create_subprocess_shell(cmd, **options)
    else:
        proc = await asyncio.create_subprocess_exec(*cmd, **options)
    reader = asyncio.create_task(proc.communicate(input_text.encode() if input_text is not None else None))
    timed_out = False
    try:
        data, diagnostics = await asyncio.wait_for(asyncio.shield(reader), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        data, diagnostics = await reader
        if isinstance(exc, asyncio.CancelledError):
            raise
        timed_out = True
    output = data.decode(errors="replace")
    stderr = (diagnostics or b"").decode(errors="replace")
    if log:
        with log.open("a") as stream:
            stream.write(output + stderr)
    return CmdResult(await proc.wait(), output, timed_out, stderr)
