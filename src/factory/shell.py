import asyncio
import os
import signal
import subprocess
from collections import defaultdict
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile


@dataclass
class CmdResult:
    code: int
    output: str
    timed_out: bool
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


def _stop_descendants(pid: int) -> None:
    # Capture ancestry before terminating the group. setsid() changes the
    # process group but leaves the parent-child relationship intact.
    try:
        rows = subprocess.check_output(
            ["/bin/ps", "-axo", "pid=,ppid="], text=True, stderr=subprocess.DEVNULL, timeout=1
        )
    except (OSError, subprocess.SubprocessError):
        return
    children = defaultdict(list)
    for row in rows.splitlines():
        child, parent = map(int, row.split())
        children[parent].append(child)
    descendants = list(children[pid])
    for child in descendants:
        descendants.extend(children[child])
    for child in reversed(descendants):
        with suppress(ProcessLookupError):
            if os.getpgid(child) != pid:
                os.kill(child, signal.SIGKILL)


async def run(cmd: list[str] | str, cwd: Path, timeout: float | None = None,
              log: Path | None = None, env: dict | None = None,
              input_text: str | None = None, separate_stderr: bool = False) -> CmdResult:
    # Descendants can start new sessions and outlive the parent. A pipe would
    # keep communicate() waiting for their EOF even after the timeout.
    with ExitStack() as files:
        stdout = files.enter_context(TemporaryFile())
        stderr = files.enter_context(TemporaryFile()) if separate_stderr else None
        stdin = asyncio.subprocess.DEVNULL
        if input_text is not None:
            stdin = files.enter_context(TemporaryFile())
            stdin.write(input_text.encode())
            stdin.seek(0)
        options = dict(cwd=cwd, env=env, start_new_session=True, stdout=stdout,
                       stderr=stderr or asyncio.subprocess.STDOUT, stdin=stdin)
        if isinstance(cmd, str):
            proc = await asyncio.create_subprocess_shell(cmd, **options)
        else:
            proc = await asyncio.create_subprocess_exec(*cmd, **options)
        timed_out = False
        try:
            await asyncio.wait_for(proc.wait(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            if proc.returncode is None:
                _stop_descendants(proc.pid)
            if isinstance(exc, asyncio.CancelledError):
                raise
            timed_out = True
        finally:
            # Also stop background jobs when their parent exited successfully.
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()
        stdout.seek(0)
        output = stdout.read().decode(errors="replace")
        diagnostics = ""
        if stderr:
            stderr.seek(0)
            diagnostics = stderr.read().decode(errors="replace")
    if log:
        with log.open("a") as stream:
            stream.write(output + diagnostics)
    return CmdResult(proc.returncode, output, timed_out, diagnostics)
