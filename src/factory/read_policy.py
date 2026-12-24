"""Filesystem policy for model tools and post-agent verification."""

import os
import subprocess
import sys
from pathlib import Path

SYSTEM = ("/usr", "/bin", "/System", "/Library", "/opt/homebrew", "/private/etc", "/dev")
TOOLCHAINS = (".nvm", ".pyenv", ".cargo", ".rustup", ".npm", ".cache", ".local", "go")
PRIVATE = (".ssh", ".aws", ".gnupg", ".kube", ".docker", ".config", "Library/Keychains",
           ".claude", ".codex", ".netrc", ".npmrc", ".pypirc", ".git-credentials")
SECRETS = (".env*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "*credentials*",
           ".netrc", ".npmrc", ".pypirc", ".git-credentials")


def developer_dir() -> str | None:
    if sys.platform != "darwin":
        return None
    try:
        path = subprocess.check_output(
            ["/usr/bin/xcode-select", "-p"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if Path(path).is_absolute() and Path(path).resolve() != Path("/"):
        return path
    return None


# Git probes these files even for --version and treats sandbox denials as fatal.
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def read_roots(wt: Path) -> list[str]:
    roots = list(SYSTEM)
    if sys.platform == "darwin":
        roots.extend(("/var/select/developer_dir", "/private/var/select",
                      "/private/var/db/xcode_select_link"))
        if developer := developer_dir():
            roots.append(developer)
    elif sys.platform == "linux":
        roots.extend(("/lib", "/lib64", "/etc"))
    roots.extend(str(Path.home() / name) for name in TOOLCHAINS)
    return [*roots, str(wt.resolve())]


def private_paths() -> list[str]:
    return [str(Path.home() / name) for name in PRIVATE]


def main_repo(wt: Path) -> Path | None:
    root = wt.resolve()
    if root.parent.parts[-2:] == (".factory", "worktrees"):
        return root.parents[2]
    return None
