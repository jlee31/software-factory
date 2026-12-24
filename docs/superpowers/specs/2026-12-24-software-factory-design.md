# Software Factory — V1 Design

Date: 2026-12-24

## Intent

Run several AI coding agents (Claude Code, Codex) in parallel on real work — professional and personal projects — with an orchestrator that hands out tasks, verifies the results independently, and leaves reviewed-ready branches for a human to merge.

The user writes the tasks (scope, constraints, acceptance criteria) and chooses what to run. The factory does the execution and verification. Per-agent behavior (modes, skills, templates) already lives in the separate `~/dev/agent-systems` repo, which is synced into `~/.claude` and `~/.codex`; the factory reuses it rather than defining its own prompts.

Guiding idea (from Lauren Tan's practice): the agent that wrote the code never grades it, and agent mistakes get turned into environment rules (lint, skills, AGENTS.md) rather than fixed one-off.

## Goals

- Run N tasks concurrently, one agent per task, each in its own git worktree and branch.
- Accept tasks from local Markdown files and GitHub issues.
- Verify each result in three layers (checks, guardrails, reviewer agent) with a bounded repair loop.
- Survive crashes and Ctrl-C; resume from the last completed state.
- Produce a summary the user can act on: branch, status, attempts, reviewer notes, lessons.

## Non-goals (V1)

- Jira (later; integration interface leaves room).
- Splitting a goal into tasks (a planner step can be added in front later).
- Pushing, opening PRs, merging, deploying.
- Dashboard / web UI.
- Usage-limit detection, conflict detection between tasks, browser verification skill.

## Anti-goals (failure even if it "works")

- Anything reaching the remote or main branch without the user.
- Agents grading their own work, or passing by deleting/skipping tests.
- Agents running with unrestricted permissions on work machines.
- Becoming an elaborate framework; V1 should stay small enough to read in one sitting.

## Approaches considered

- **A. User writes tasks; orchestrator executes (chosen).** Predictable, user controls scope. Core of every other option.
- **B. User gives a goal; planner agent splits, user approves, then A.** More hands-off; a bad split wastes every run. Can be layered on A later.
- **C. Fully autonomous split-and-run.** Rejected: too risky for professional code.

## How it works

### Commands

```
factory run <task>... [--workers N] [--agent claude|codex]
factory status [run-id]
factory logs <task-id> [--run run-id]
factory resume [run-id]
```

`<task>` is a path to a Markdown task file or a GitHub issue (`#45` for the current repo's GitHub remote, or `owner/repo#45`). Commands run from inside the target project's repo. `cancel` is omitted: Ctrl-C marks the run interrupted and `resume` continues it.

### Per-project setup: `.factory/`

Lives in the target project (gitignored except `factory.toml`):

```
.factory/
  factory.toml        # project config (committed)
  runs/<run-id>/
    state.json        # all task states for the run
    tasks/<task-id>.md
    logs/<task-id>.log
  worktrees/<task-id>/ # git worktrees
```

```toml
# factory.toml
base_branch = "main"
agent = "claude"            # default; overridable per run
workers = 2
task_timeout_minutes = 30
max_repairs = 2
verify = ["npm run typecheck", "npm run lint", "npm test"]
setup = ["npm ci"]          # run in each new worktree before the agent starts
```

### Task format

Uses the agent-systems `templates/task.md` bullet fields (`- Goal:`, `- In scope:`, `- Out of scope:`, `- Constraints:`, `- Acceptance criteria:`, `- Verification:`), plus two optional machine-readable fields for guardrails:

```
- Paths: src/customers/, api/customers.py   # scope guardrail only runs if present
- Dependencies: none                         # "none" → fail if manifests/lockfiles change
```

Local files are used as-is; GitHub issues are parsed the same way from the issue body (title → Goal if Goal is missing). Task id: file stem, or `gh-<number>`.

*(Builder call)* A task with no acceptance criteria is rejected at load time with a clear message — the reviewer has nothing to check against, and the user writes the tasks.

### Folders (code)

| Folder | Responsibility |
|---|---|
| `integrations/` | Load local task files; fetch GitHub issues via `gh issue view --json` |
| `queue/` | Task model, run state, atomic `state.json` persistence |
| `orchestrator/` | CLI, run loop, concurrency, state machine, resume, summary |
| `workers/` | Worktree create/cleanup; Claude and Codex adapters |
| `verification/` | Checks, guardrails, reviewer agent |
| `tests/` | Tests |

### Orchestrator

1. Load `factory.toml` (CLI flags override).
2. Resolve tasks via `integrations/`, write them to `runs/<run-id>/tasks/`.
3. Schedule with an asyncio semaphore of size `workers`.
4. Drive each task through:

```
queued → workspace → implementing → verifying ⇄ repairing → reviewing → ready
                                        │                       │
                                        └──────► needs-you ◄────┘
```

   - **workspace:** `git worktree add .factory/worktrees/<id> -b factory/<id> <base_branch>`, then `setup` commands. If branch `factory/<id>` already exists (earlier run), never reuse or overwrite it: use `factory/<id>-2`, `-3`, … *(builder call)*
   - **implementing:** worker starts the agent with the WORK mode text, the task file, and a non-interactive preamble: "This is an unattended run. Nobody can answer questions. Do not commit. If you are blocked, write the reason to `FACTORY_BLOCKED.md` and stop." This preamble overrides the agent-systems "ask first" rules for factory runs only. Timeout enforced.
   - **after implementing:** if `FACTORY_BLOCKED.md` exists → needs-you with its contents. Otherwise the **orchestrator** commits the worktree changes (`factory: <task-id> attempt <n>`), so commits are deterministic and never depend on the agent. *(builder call)*
   - **verifying / repairing:** see Verification. Repairs resume the same agent session with failure output; at most `max_repairs`.
   - **reviewing:** fresh reviewer agent.
5. Persist `state.json` after every transition (write temp file, then rename).
6. Print a summary table: task, branch, status, attempts, reviewer notes; plus a "lessons" list (guardrail hits and repeated failure types) for the user to turn into rules.

Rules: one task failing never stops others; timeouts → needs-you; Ctrl-C → mark in-flight tasks interrupted, leave worktrees; `resume` reloads state and restarts each interrupted task from its last completed stage (an interrupted implementing stage restarts implementing in the existing worktree). `resume` does not retry `needs-you` tasks — to retry, edit the task and `factory run` it again, which gets a fresh suffixed branch. *(builder call)*

**Agent instructions source** *(builder call)*: `factory.toml` has `agent_systems = "~/dev/agent-systems"`. The factory reads `modes/work/SKILL.md` and `skills/code-review/SKILL.md` from there and puts their text into the prompts directly, so runs don't depend on whether agent-systems has been synced on that machine. Missing path → error before the run starts.

### Workers

Common interface so agents are swappable:

```
start(task, worktree) -> session_id, output
repair(session_id, worktree, failure_report) -> output
review(task, diff) -> per-criterion verdicts   # used by verification layer 3
```

- Claude: `claude -p ... --output-format json`, repair via `--resume <session_id>`.
- Codex: `codex exec ...`, repair via `codex exec resume <session_id>`.
- Permissions (decided: real sandbox): agents run inside an OS-level sandbox — Claude Code's sandbox, or Codex `workspace-write` with network off. Inside it the agent may run any shell command, but can write only within its worktree and has no network access (the agent CLI's own API connection excepted). `setup` runs before the agent, outside the sandbox, so dependencies are already installed. If the sandbox isn't available on the machine, the factory refuses to run rather than falling back. No `git push`; never `--dangerously-skip-permissions` / full-auto bypass. The sandbox settings used are recorded in the run log.
- Why: on work code the worst failure is leaking code or credentials (via mistakes, prompt injection from text the agent reads, or untrusted packages). A command allowlist doesn't stop network access from allowed commands; an OS sandbox does.

### Verification

The implementing agent never decides pass/fail.

1. **Checks** — orchestrator runs each `verify` command in the worktree. Failure output goes into a repair (up to `max_repairs`), then needs-you.
2. **Guardrails** — diff-based checks against `base_branch`, no retry on failure:
   - test files deleted, or new skip/only markers added
   - files changed outside the task's Scope paths (only if Scope lists paths)
   - dependency manifest/lockfile changed when Constraints forbid new dependencies
   - empty diff, or diff above a size threshold
3. **Reviewer agent** — fresh agent session (same CLI as the implementer by default; `review_agent` in `factory.toml` can set the other one) gets the task, the diff, and the code-review skill text. Returns JSON: met/not-met with evidence per acceptance criterion, plus findings with severity. Any criterion not met, or any high-severity finding (security, data loss, clear regression) → needs-you with notes. Lower-severity findings are included in the summary but don't block. No repair loop in V1. *(builder call on the high-severity rule)*

Final statuses: `ready` (all layers passed) or `needs-you` (with reason).

### Conflict handling between tasks

- **Before the run:** if two tasks in the same run have overlapping `- Paths:` (one path equal to or a prefix of another), the orchestrator runs them one after the other instead of in parallel, and says so in the output. Tasks without `Paths` are not checked.
- **After the run:** if 2+ tasks are `ready`, the orchestrator creates a temporary worktree from `base_branch`, merges all ready branches into it in task order, and runs `verify` on the result. It never touches the base branch or the task branches. The summary reports one of: all merge and pass together; merge conflict between specific branches (with files); merge clean but combined checks fail (with output). The temporary worktree is removed afterwards.
- **Not in V1:** automatic conflict resolution or rebasing.

## Known limits and how the user handles them

- **Weak or useless tests:** the factory is only as good as the project's checks. Plan: strengthen per-project verification over time (Playwright, per-app verification skills); any project can add these to `verify` today.
- **Vague tasks:** the user plans each task with Claude first and writes `task.md` together, so tasks arrive with clear scope and acceptance criteria.
- **Cost / usage limits:** start with small `--workers` (2–3) and scale up. A usage-limit hit shows up as a failed task; rerun later.
- **Review bottleneck:** keep runs small (2–3 tasks) so review keeps pace with output.
- **Shared local resources between worktrees** (ports, test databases, caches): set `workers = 1` for affected projects; per-worktree isolation later.
- **Worktree/branch buildup:** `factory clean` later.

## Constraints

- Python 3.10+, Typer CLI, asyncio + subprocess, JSON state files. No SQLite in V1.
- External tools: `git`, `gh` (for issues), `claude` and/or `codex` CLIs.
- Never push, merge, or modify branches other than `factory/<id>`.
- Check employer AI-tool policy before using on work repos.

## Decided

- Tasks from local Markdown and GitHub issues; Jira later.
- User writes tasks and starts runs manually.
- Human reviews and merges.
- Verification is independent of the implementing agent; repair loop capped at 2.
- Per-project config and data in `.factory/`.

## Left to the builder

- Exact prompt wording for implement/repair/review (should lean on agent-systems modes and skills).
- Guardrail thresholds and test-file/skip-marker detection patterns per language.
- Summary formatting, run-id format, log format.
- Worktree cleanup policy for `ready` tasks (suggest: keep until user deletes; add `factory clean` if needed).
- Exact allowlist flags per agent CLI version.
