import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from factory.shell import run


@dataclass
class CheckResult:
    passed: bool
    report: str


def _sandbox(command: str, wt: Path) -> list[str]:
    """Post-implementation commands may execute arbitrary code from the diff."""
    root = str(wt.resolve())
    if sys.platform == "darwin":
        profile = f"""(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath {json.dumps(root)}) (literal "/dev/null"))
(deny file-write* (subpath {json.dumps(root + '/.git')}))
"""
        return ["sandbox-exec", "-p", profile, "/bin/sh", "-c", command]
    if sys.platform == "linux":
        args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session",
                "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                "--bind", root, root, "--chdir", root]
        if (wt / ".git").exists():
            args.extend(["--ro-bind", root + "/.git", root + "/.git"])
        return [*args, "/bin/sh", "-c", command]
    raise RuntimeError("unsupported check sandbox")


async def run_checks(wt: Path, commands: list[str], timeout: float, log: Path,
                     *, trusted_setup: bool = False) -> CheckResult:
    for command in commands:
        with log.open("a") as stream:
            print(f"$ {command}", file=stream)
        if trusted_setup:
            result = await run(command, wt, timeout, log)
        else:
            env = {**os.environ, "TMPDIR": str(wt), "TMP": str(wt), "TEMP": str(wt)}
            result = await run(_sandbox(command, wt), wt, timeout, log, env=env)
        if not result.ok:
            reason = "timed out\n" if result.timed_out else ""
            return CheckResult(False, f"$ {command}\n{reason}{result.output[-4000:]}")
    return CheckResult(True, "")
