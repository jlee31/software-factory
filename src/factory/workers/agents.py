"""CLI flags checked against Claude Code 2.1.325 and codex-cli 0.180.0."""

import json
import os
import shutil
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from factory import shell
from factory.config import ConfigError
from factory.read_policy import GIT_ENV, SECRETS, developer_dir, main_repo, private_paths, read_roots


@dataclass
class AgentResult:
    session_id: str | None
    output: str
    ok: bool
    timed_out: bool


class Agent(Protocol):
    async def start(self, prompt: str, wt: Path, timeout: float, log: Path) -> AgentResult: ...
    async def resume(self, session_id: str, prompt: str, wt: Path, timeout: float, log: Path) -> AgentResult: ...


def sandbox_available(platform: str = sys.platform, which=shutil.which) -> bool:
    binary = {"darwin": "sandbox-exec", "linux": "bwrap"}.get(platform)
    return bool(binary and which(binary))


class _CLI:
    async def start(self, prompt, wt, timeout, log):
        return await self._call(None, prompt, wt, timeout, log)

    async def resume(self, session_id, prompt, wt, timeout, log):
        return await self._call(session_id, prompt, wt, timeout, log)

    def environment(self):
        return {**os.environ, **GIT_ENV}

    async def _call(self, session, prompt, wt, timeout, log):
        if not sandbox_available():
            raise ConfigError("sandbox unavailable; refusing to run")
        argv, settings = self.command(session, wt, log)
        with log.open("a") as stream:
            print(json.dumps({"argv": argv, "sandbox": settings}), file=stream)
        result = await shell.run(argv, wt, timeout=timeout, log=log, input_text=prompt,
                                 separate_stderr=True, env=self.environment())
        if result.ok:
            try:
                sid, output = self.parse(result.output)
                if isinstance(sid, str) and sid and isinstance(output, str):
                    return AgentResult(sid, output, True, False)
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        return AgentResult(None, result.output + result.stderr, False, result.timed_out)


@dataclass
class ClaudeAgent(_CLI):
    binary: str = "claude"

    def environment(self):
        env = super().environment()
        # Claude denies traversal of the /tmp and /var symlinks themselves.
        if sys.platform == "darwin":
            env["CLAUDE_CODE_TMPDIR"] = "/private/tmp"
            if developer := developer_dir():
                env["DEVELOPER_DIR"] = developer
        return env

    def command(self, session, wt, log):
        roots = read_roots(wt)
        blocked = private_paths()
        repo = main_repo(wt)
        if repo:
            blocked.append(str(repo))
        # --restricted confines the built-in file tools. Bash has separate
        # allowRead exceptions. Claude may implicitly grant linked Git metadata,
        # and Linux wildcard denies are snapshots, not a durable OS allowlist.
        git_paths = [str(wt / ".git")]
        if repo:
            git_paths.append(str(repo / ".git"))
        temp = f"/tmp/claude-{os.getuid()}"
        session_id = session or str(uuid.uuid4())
        if sys.platform == "darwin":
            # cat calls fstat on Claude's captured stdout before writing.
            # Only this session's output files need to be readable.
            if all(c.isalnum() or c == "-" for c in session_id):
                roots.append(f"/private{temp}/*/{session_id}/tasks/*.output")
        settings = {"sandbox": {
            "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": True, "network": {"allowedDomains": []},
            "filesystem": {
                "allowWrite": [str(wt), temp, "/private" + temp], "denyWrite": git_paths,
                "denyRead": ["/", *blocked, *git_paths,
                             *(f"{wt}/**/{pattern}" for pattern in SECRETS)],
                "allowRead": roots,
            },
        }}
        # Claude Code 2.1.325 checks Write paths against Edit rules too.
        settings["permissions"] = {"deny": [
            "Edit(.git)", "Edit(.git/**)", "Read(.git)", "Read(.git/**)",
            *(f"Read(**/{pattern})" for pattern in SECRETS),
            *(f"Read(/{path}/**)" for path in private_paths()),
        ]}
        path = log.with_suffix(".sandbox.json")
        path.write_text(json.dumps(settings))
        argv = [self.binary, "-p", "--output-format", "json", "--settings", str(path),
                "--restricted", "--setting-sources", "", "--strict-mcp-config", "--permission-mode", "acceptEdits",
                "--tools", "Read,Write,Edit,Glob,Grep,Bash"]
        if session:
            argv.extend(["--resume", session])
        else:
            argv.extend(["--session-id", session_id])
        return argv, settings

    @staticmethod
    def parse(raw):
        data = json.loads(raw)
        if data.get("is_error"):
            raise ValueError
        return data["session_id"], data["result"]


@dataclass
class CodexAgent(_CLI):
    binary: str = "codex"

    def command(self, session, wt, log):
        # Legacy workspace-write grants host reads. A named profile keeps the
        # workspace writable and .git read-only, with no host-wide read grant.
        # Glob matches may be snapshotted at command start on Linux.
        denies = ", ".join(f'{json.dumps("**/" + pattern)}="deny"' for pattern in SECRETS)
        workspace = '{ "."="write", ".git"="read", ' + denies + " }"
        # :minimal supplies the platform loader's mandatory startup paths.
        paths = ['":minimal"="read"']
        roots = read_roots(wt)[:-1]
        executable = shutil.which(self.binary)
        if executable:
            binary = Path(os.path.realpath(executable))
            packages = Path.home() / ".codex/packages"
            if binary.is_relative_to(packages):
                roots.append(str(packages))
                if binary.parent.name == "bin":
                    roots.append(str(binary.parent.parent))
        paths.extend(f'{json.dumps(path)}="read"' for path in dict.fromkeys(roots))
        paths.append(f'":workspace_roots"={workspace}')
        filesystem = "permissions.factory.filesystem={" + ", ".join(paths) + "}"
        argv = [self.binary, "exec", "--json", "--ignore-user-config",
                "--web-search", "disabled", "-C", str(wt),
                "-c", 'approval_policy="never"', "-c", 'default_permissions="factory"',
                "-c", filesystem, "-c", "permissions.factory.network.enabled=false"]
        if session:
            argv.extend(["resume", session])
        return argv, "factory"

    @staticmethod
    def parse(raw):
        sid = output = None
        last_event = None
        for line in raw.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            last_event = event["type"]
            sid = sid or event.get("thread_id") or event.get("session_id")
            if event.get("type") in ("turn.failed", "error"):
                raise ValueError
            item = event.get("item", {})
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                output = item["text"]
        if last_event != "turn.completed":
            raise ValueError
        return sid, output


def make_agent(name: str) -> Agent:
    if name == "claude":
        return ClaudeAgent()
    if name == "codex":
        return CodexAgent()
    raise ConfigError(f"unknown agent {name}")
