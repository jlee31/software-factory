import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp

from factory.shell import run


@dataclass
class CheckResult:
    passed: bool
    report: str


def _sandbox(command: str, wt: Path) -> list[str]:
    """Post-implementation commands may execute arbitrary code from the diff."""
    root = str(wt.resolve())
    private = [Path.home() / name for name in (
        ".ssh", ".aws", ".gnupg", ".kube", ".docker", ".config", ".codex", ".claude",
        ".netrc", ".npmrc", ".pypirc", ".git-credentials", "Library/Keychains",
    )]
    if sys.platform == "darwin":
        deny_reads = " ".join(f"(subpath {json.dumps(str(path))})" for path in private)
        profile = f"""(version 1)
(allow default)
(deny network*)
(deny file-read* {deny_reads})
(deny mach-lookup (global-name "com.apple.securityd") (global-name "com.apple.trustd"))
(deny file-write*)
(allow file-write* (subpath {json.dumps(root)}) (literal "/dev/null"))
(deny file-write* (subpath {json.dumps(root + '/.git')}))
"""
        return ["sandbox-exec", "-p", profile, "/bin/sh", "-c", command]
    if sys.platform == "linux":
        args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session",
                "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                "--bind", root, root, "--chdir", root]
        for path in private:
            if path.is_dir():
                args.extend(["--tmpfs", str(path)])
            elif path.is_file():
                args.extend(["--ro-bind", "/dev/null", str(path)])
        if (wt / ".git").exists():
            args.extend(["--ro-bind", root + "/.git", root + "/.git"])
        return [*args, "/bin/sh", "-c", command]
    raise RuntimeError("unsupported check sandbox")


async def run_checks(wt: Path, commands: list[str], timeout: float, log: Path,
                     *, trusted_setup: bool = False) -> CheckResult:
    if commands and not trusted_setup:
        # Keep caches in an ignored, disposable directory, separate from reports.
        scratch = Path(mkdtemp(dir=wt, prefix=".factory-tmp-"))
        (scratch / ".gitignore").write_text("*\n")
        env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TZ", "VIRTUAL_ENV")
               if key in os.environ}
        env.update(dict.fromkeys(("HOME", "TMPDIR", "TMP", "TEMP"), str(scratch)))
    for command in commands:
        with log.open("a") as stream:
            print(f"$ {command}", file=stream)
        if trusted_setup:
            result = await run(command, wt, timeout, log)
        else:
            result = await run(_sandbox(command, wt), wt, timeout, log, env=env)
        if not result.ok:
            reason = "timed out\n" if result.timed_out else ""
            return CheckResult(False, f"$ {command}\n{reason}{result.output[-4000:]}")
    return CheckResult(True, "")
