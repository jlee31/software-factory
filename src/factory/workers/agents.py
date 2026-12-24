"""CLI flags checked against Claude Code 2.1.325 and codex-cli 0.180.0."""

import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from factory import shell
from factory.config import ConfigError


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

    async def _call(self, session, prompt, wt, timeout, log):
        if not sandbox_available():
            raise ConfigError("sandbox unavailable; refusing to run")
        argv, settings = self.command(session, wt, log)
        with log.open("a") as stream:
            print(json.dumps({"argv": argv, "sandbox": settings}), file=stream)
        result = await shell.run(argv, wt, timeout=timeout, log=log, input_text=prompt, separate_stderr=True)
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

    def command(self, session, wt, log):
        settings = {"sandbox": {
            "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": True, "network": {"allowedDomains": []},
            "filesystem": {"allowWrite": [str(wt)], "denyWrite": [str(wt / ".git")]},
        }}
        # Claude Code 2.1.325 checks Write paths against Edit rules too.
        settings["permissions"] = {"deny": ["Edit(.git)", "Edit(.git/**)"]}
        path = log.with_suffix(".sandbox.json")
        path.write_text(json.dumps(settings))
        argv = [self.binary, "-p", "--output-format", "json", "--settings", str(path),
                "--restricted", "--setting-sources", "", "--strict-mcp-config", "--permission-mode", "acceptEdits",
                "--tools", "Read,Write,Edit,Glob,Grep,Bash"]
        if session:
            argv.extend(["--resume", session])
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
        argv = [self.binary, "exec", "--json", "--sandbox", "workspace-write",
                "--ignore-user-config", "--web-search", "disabled", "-C", str(wt),
                "-c", 'approval_policy="never"', "-c", "sandbox_workspace_write.network_access=false",
                "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
                "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true"]
        if session:
            argv.extend(["resume", session])
        return argv, "workspace-write"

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
