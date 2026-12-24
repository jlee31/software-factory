import json
import os
import re
import sys
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import mkdtemp

from factory.read_policy import SECRETS, main_repo, private_paths, read_roots
from factory.shell import run


@dataclass
class CheckResult:
    passed: bool
    report: str


def _sandbox(command: str, wt: Path, scratch: Path) -> list[str]:
    """Post-implementation commands may execute arbitrary code from the diff."""
    root = str(wt.resolve())
    roots = read_roots(wt)
    repo = main_repo(wt)
    if sys.platform == "darwin":
        def paths(items):
            return " ".join(f"(subpath {json.dumps(path)})" for path in items)

        # Seatbelt uses the last matching rule. Reopen only this worktree
        # inside the repository, then deny private locations and secret names.
        parents = {str(p) for path in roots for p in Path(path).parents}
        metadata = " ".join(f"(literal {json.dumps(p)})" for p in sorted(parents))
        deny_repo = f"(deny file-read* {paths([str(repo)])})" if repo else ""
        patterns = [re.escape(pattern).replace(r"\*", "[^/]*") for pattern in SECRETS]
        secrets = "|".join(patterns)
        profile = f"""(version 1)
(allow default)
(deny network*)
(deny file-read*)
; Darwin startup opens the root directory itself, never grant its subtree.
(allow file-read-data (require-all (literal "/") (vnode-type DIRECTORY)))
(allow file-read* (literal "/private/var/select/sh"))
(allow file-read* {paths(roots)})
{deny_repo}
(allow file-read-metadata {metadata})
(allow file-read* (subpath {json.dumps(root)}))
(deny file-read* {paths(private_paths())} (regex #"/({secrets})(/|$)"))
(deny mach-lookup (global-name "com.apple.securityd") (global-name "com.apple.trustd"))
(deny file-write*)
(allow file-write* (subpath {json.dumps(root)}) (literal "/dev/null"))
(deny file-write* (subpath {json.dumps(root + '/.git')}))
"""
        return ["sandbox-exec", "-p", profile, "/bin/sh", "-c", command]
    if sys.platform == "linux":
        # Start with bubblewrap's empty filesystem, never a bind of the host root.
        args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--dev", "/dev"]
        for path in roots[:-1]:
            if path != "/dev" and Path(path).exists():
                args.extend(["--ro-bind", path, path])
        if repo and any(repo.is_relative_to(p) for p in roots[:-1]):
            args.extend(["--tmpfs", str(repo)])
        args.extend(["--bind", root, root, "--chdir", root])
        # Bubblewrap cannot express globs. Mask existing matches on each launch.
        mask = scratch / "unreadable"
        if not mask.exists():
            mask.touch(mode=0o000, exist_ok=False)
        for directory, _, files in os.walk(root):
            for name in files:
                if any(fnmatchcase(name, pattern) for pattern in SECRETS):
                    path = Path(directory) / name
                    if not path.is_symlink():
                        args.extend(["--ro-bind", str(mask), str(path)])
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
            result = await run(_sandbox(command, wt, scratch), wt, timeout, log, env=env)
        if not result.ok:
            reason = "timed out\n" if result.timed_out else ""
            return CheckResult(False, f"$ {command}\n{reason}{result.output[-4000:]}")
    return CheckResult(True, "")
