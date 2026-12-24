from dataclasses import dataclass
from pathlib import Path

from factory.shell import run


@dataclass
class CheckResult:
    passed: bool
    report: str


async def run_checks(wt: Path, commands: list[str], timeout: float, log: Path) -> CheckResult:
    for command in commands:
        with log.open("a") as stream:
            print(f"$ {command}", file=stream)
        result = await run(command, wt, timeout, log)
        if not result.ok:
            reason = "timed out\n" if result.timed_out else ""
            return CheckResult(False, f"$ {command}\n{reason}{result.output[-4000:]}")
    return CheckResult(True, "")
