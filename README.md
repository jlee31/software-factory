# Software Factory

Run independent coding tasks in Git worktrees and review the resulting local branches before merging them yourself.

## Install

Use Python 3.10 or newer and Git on macOS or Linux. Install and authenticate Claude Code or Codex, plus GitHub CLI for issues. The runner checks for `sandbox-exec` on macOS or `bwrap` on Linux. Claude Code on Linux also needs its sandbox dependencies, including `socat`.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest -q
```

Keep the environment active when you change to the target repository root. Create `.factory/factory.toml` there and customize the commands.

```toml
base_branch = "main"
agent = "claude"
# review_agent = "codex"
workers = 2
task_timeout_minutes = 30
max_repairs = 2
max_diff_lines = 2000
agent_systems = "~/dev/agent-systems"
setup = ["npm ci"]
verify = ["npm run typecheck", "npm run lint", "npm test"]
```

The instructions directory must contain `modes/work/SKILL.md` and `skills/code-review/SKILL.md`. A reviewer starts a fresh session with the selected CLI. The timeout covers the entire task, including setup, verification, repairs and review. Resuming an interrupted task starts a new time budget. Attempts count commits, while repairs count repair calls even if they produce no changes.

**Use trusted repositories and tasks.** Initial setup runs as your user outside the sandbox. Verification runs on a fresh detached checkout of the committed changes. Each fresh checkout runs setup on the trusted base with normal network access before switching to the candidate commit or merging reviewed commits. Verification commands run under sandbox-exec or bubblewrap with restricted writes and networking. Checks receive a disposable home and temp directory, a limited environment, and read access limited to the worktree and approved system and toolchain paths. On Linux, bubblewrap masks matching secret files present in the worktree at command launch. It cannot enforce filename globs dynamically. Claude and Codex apply their own tool policies separately from the CLI processes, which need access to authentication and runtime state. Treat approved package caches as readable. If a task changes dependencies, the installed versions still reflect the base. Factory disables Git hooks for its Git operations. Check reports and patches for tracked files rewritten by checks are preserved under `.factory/artifacts/`. Inspect commands and dependency scripts before use. Check your organization's AI policy before sending code to a model provider. Logs and task snapshots may contain sensitive output. Keep `.factory/runs/` and `.factory/worktrees/` local. The first run creates `.factory/.gitignore` if missing.

## Write a task

Save a file such as `customers.md` or use the same format in a GitHub issue body. Acceptance criteria are required. Paths and dependency restrictions are optional.

```markdown
- Goal: Return a useful error for unknown customers.
- In scope: Customer lookup handler and tests.
- Out of scope: Schema changes.
- Constraints: Keep existing successful responses.
- Acceptance criteria:
  - An unknown customer returns HTTP 404.
  - A test covers the error response.
- Verification: Run the project test suite.
- Paths: src/customers/, tests/customers/
- Dependencies: none
```

## Run and inspect

```sh
factory run customers.md '#45' --workers 2 --agent codex
factory status
factory logs customers
factory resume
```

Quote issue references such as `'owner/repo#45'`. IDs are file stems or `gh-45`. To select an older run, use `factory status RUN_ID`, `factory logs TASK_ID --run RUN_ID`, or `factory resume RUN_ID`.

Tasks with overlapping paths run sequentially. Checks may trigger repairs in the original session. Guardrail violations, unreadable reviews, unmet criteria and high-severity findings require human attention. Two or more ready branches also get a detached combined merge and check. Read the combined result separately from individual verdicts.

Ctrl-C leaves worktrees and state for resume. Resume skips terminal tasks. To retry a `needs-you` task, edit the original and run it again. Existing branches are preserved using suffixes such as `factory/customers-2`. Inspect changes with `git diff main...factory/customers`. The runner keeps task worktrees and leaves pushing and merging to you.
