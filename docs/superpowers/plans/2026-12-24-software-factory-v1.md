# Software Factory V1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `factory` CLI that runs user-written tasks (Markdown files, GitHub issues) in parallel through Claude Code or Codex, each in its own git worktree, verifies results independently (checks, guardrails, reviewer agent), and reports ready branches for human merge.

**Architecture:** A Python package `factory` with the user's folders as subpackages (`integrations`, `queue`, `workers`, `verification`, `orchestrator`). An asyncio orchestrator drives each task through a persisted state machine; agents are subprocesses behind a two-method `Agent` interface so tests use a fake.

**Tech Stack:** Python 3.10+, Typer, asyncio + subprocess, stdlib `tomllib`/`tomli`, pytest + pytest-asyncio. External: `git`, `gh`, `claude`, `codex`.

**Spec:** `docs/superpowers/specs/2026-12-24-software-factory-design.md`

## Global Constraints

- Python 3.10+ (`tomli` fallback for <3.11). Runtime deps: `typer`, `tomli; python_version<'3.11'`. Dev: `pytest`, `pytest-asyncio`.
- Folders live under the package (`src/factory/queue/…`) — a top-level `queue/` would shadow the stdlib `queue` module.
- Never `git push`, never merge into or modify any branch except `factory/<id>[-N]`, never reuse an existing `factory/*` branch.
- Never pass `--dangerously-skip-permissions` or any full-bypass flag. If the sandbox is unavailable, refuse to run.
- Per-project data in `<repo>/.factory/`; `.factory/.gitignore` ignores everything except `factory.toml` and itself.
- Config defaults: `base_branch="main"`, `agent="claude"`, `review_agent=None` (= agent), `workers=2`, `task_timeout_minutes=30`, `max_repairs=2`, `verify=[]`, `setup=[]`, `agent_systems="~/dev/agent-systems"`, `max_diff_lines=2000`.
- Non-interactive preamble text (verbatim): "This is an unattended run. Nobody can answer questions. Do not commit. If you are blocked, write the reason to `FACTORY_BLOCKED.md` and stop."
- Commit message: `factory: <task-id> attempt <n>`.
- State written atomically (temp file + `os.replace`) after every stage transition.

## Review Focus

1. Target dir isn't a git repo, has no `base_branch`, or `.factory/factory.toml` is missing → clear error before any worktree is created (Task 1, Task 10).
2. Agent exits non-zero / times out / prints unparseable output (crash, usage limit) → that task becomes `needs-you` with an output tail; other tasks continue (Task 8).
3. Reviewer output is not valid JSON → `needs-you` "review unreadable", never `ready` (Task 7).
4. Ctrl-C mid-run → in-flight tasks saved as interrupted; `resume` continues them and skips `ready`/`needs-you` (Task 9).
5. Task file missing, GitHub issue not found, or `gh` unauthenticated → error naming the ref, before any worktree exists (Task 2).

---

## File Structure

```
pyproject.toml
src/factory/
  shell.py                    # async subprocess helper
  config.py                   # factory.toml loading
  integrations/tasks.py       # Task model + parsing
  integrations/sources.py     # local + GitHub loaders
  queue/state.py              # RunState/TaskState + persistence
  workers/workspace.py        # git worktrees, commits, diffs, combined merge
  workers/prompts.py          # prompt text + agent-systems loading
  workers/agents.py           # Agent protocol, Claude/Codex adapters, sandbox check
  verification/checks.py      # verify commands
  verification/guardrails.py  # diff guardrails
  verification/review.py      # reviewer parse + pass rule
  orchestrator/pipeline.py    # per-task state machine
  orchestrator/scheduler.py   # concurrency, overlap serialization, combined check
  orchestrator/summary.py     # summary + lessons
  orchestrator/cli.py         # typer app
tests/  (one test file per module, plus tests/conftest.py with git-repo + FakeAgent fixtures)
```

---

### Task 1: Scaffold, shell helper, config

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/factory/__init__.py` (+ empty `__init__.py` in each subpackage), `src/factory/shell.py`, `src/factory/config.py`, `tests/conftest.py`, `tests/test_config.py`, `tests/test_shell.py`

**Interfaces:**
- Produces:
  - `@dataclass CmdResult(code: int, output: str, timed_out: bool)`; property `ok -> bool` (code == 0 and not timed_out).
  - `async def run(cmd: list[str] | str, cwd: Path, timeout: float | None = None, log: Path | None = None, env: dict | None = None) -> CmdResult` — str → shell; stdout+stderr merged; appends to `log` if given; kills process group on timeout.
  - `@dataclass Config(...)` with fields/defaults from Global Constraints; `agent_systems: Path` (expanded).
  - `class ConfigError(Exception)`; `def load_config(repo: Path, overrides: dict | None = None) -> Config` — reads `repo/.factory/factory.toml`; overrides with `None` values ignored.
  - `def ensure_factory_dir(repo: Path) -> Path` — creates `.factory/` and its `.gitignore`.
  - Fixture `git_repo(tmp_path) -> Path`: initialized repo on `main` with one commit and `.factory/factory.toml`.

- [ ] **Step 1:** `git init` in `/Users/josephlee/dev/software-factory`; write `pyproject.toml` (package `factory` in `src/`, script `factory = "factory.orchestrator.cli:app"`, `asyncio_mode = "auto"`), `.gitignore` (`.venv/`, `__pycache__/`, `.pytest_cache/`). Create venv, `pip install -e .[dev]`.
- [ ] **Step 2: Failing tests**
  - `test_defaults_when_keys_missing`: toml with only `verify=["true"]` → `cfg.workers == 2`, `cfg.max_repairs == 2`, `cfg.agent == "claude"`.
  - `test_overrides_win`: `load_config(repo, {"workers": 5, "agent": None}).workers == 5` and `.agent == "claude"`.
  - `test_missing_toml_raises`: `ConfigError` whose message contains `factory.toml`.
  - `test_ensure_factory_dir_gitignore`: `.factory/.gitignore` content == `"*\n!factory.toml\n!.gitignore\n"`.
  - `test_run_captures_output_and_code`: `run("echo hi; exit 3", cwd)` → `code == 3`, `"hi" in output`.
  - `test_run_timeout`: `run("sleep 5", cwd, timeout=0.2)` → `timed_out is True`, `ok is False`.
- [ ] **Step 3:** Run `pytest tests/test_config.py tests/test_shell.py -v` → FAIL (import errors).
- [ ] **Step 4:** Implement `shell.py` (`asyncio.create_subprocess_exec`/`_shell`, `start_new_session=True`, `os.killpg` on timeout) and `config.py`.
- [ ] **Step 5:** Run → PASS.
- [ ] **Step 6:** Commit `feat: scaffold, shell helper, config`.

### Task 2: Tasks and sources

**Files:**
- Create: `src/factory/integrations/tasks.py`, `src/factory/integrations/sources.py`, `tests/test_tasks.py`, `tests/test_sources.py`

**Interfaces:**
- Produces:
  - `@dataclass Task(id: str, title: str, text: str, goal: str, acceptance_criteria: list[str], paths: list[str], no_new_deps: bool)`
  - `class TaskError(Exception)`
  - `def parse_task(task_id: str, text: str, title: str = "") -> Task` — fields come from `- Field: value` bullets (sub-items indented under them) **or** `## Field` headings with bullet lists; field names case-insensitive; `Objective` = `Goal`; `Paths` comma-separated; `Dependencies: none` → `no_new_deps=True`. Raises `TaskError` if no acceptance criteria.
  - `def load_local(path: Path) -> Task` — id = file stem.
  - `def load_github(ref: str, gh=subprocess.run) -> Task` — `ref` is `#45` or `owner/repo#45`; calls `gh issue view <n> [--repo owner/repo] --json number,title,body`; id `gh-<n>`; goal falls back to title.
  - `def resolve(refs: list[str], cwd: Path) -> list[Task]` — `#`-containing refs → GitHub, else local path relative to `cwd`. Raises `TaskError("<ref>: <reason>")`; duplicate ids → `TaskError`.

- [ ] **Step 1: Failing tests**
  - `test_parse_bullet_fields`: template-style text with `- Acceptance criteria:` and two indented sub-items, `- Paths: src/a/, api/b.py`, `- Dependencies: none` → `acceptance_criteria == ["…", "…"]`, `paths == ["src/a/", "api/b.py"]`, `no_new_deps is True`.
  - `test_parse_heading_fields`: `## Objective` / `## Acceptance criteria` with bullets → goal and criteria parsed.
  - `test_no_criteria_rejected`: `TaskError` mentioning `acceptance criteria`.
  - `test_github_ref_builds_command`: fake `gh` records argv and returns JSON → argv == `["gh","issue","view","45","--repo","o/r","--json","number,title,body"]`, `task.id == "gh-45"`, goal == title when body lacks Goal.
  - `test_github_failure_names_ref` (Review Focus 5): fake `gh` returns code 1 with `"could not resolve"` → `TaskError` message starts with `o/r#45:`.
  - `test_missing_local_file_names_ref` (Review Focus 5).
  - `test_duplicate_ids_rejected`.
- [ ] **Step 2:** Run `pytest tests/test_tasks.py tests/test_sources.py -v` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: task parsing and sources`.

### Task 3: Run state persistence

**Files:**
- Create: `src/factory/queue/state.py`, `tests/test_state.py`

**Interfaces:**
- Consumes: `Task` (Task 2).
- Produces:
  - `class Stage(str, Enum)`: `QUEUED, WORKSPACE, IMPLEMENTING, VERIFYING, REPAIRING, REVIEWING, READY, NEEDS_YOU`; `TERMINAL = {READY, NEEDS_YOU}`.
  - `@dataclass TaskState(task_id: str, stage: Stage = QUEUED, branch: str = "", worktree: str = "", session_id: str | None = None, attempts: int = 0, repairs: int = 0, interrupted: bool = False, reason: str = "", notes: list[str] = [], violations: list[str] = [])`
  - `@dataclass RunState(run_id: str, repo: str, agent: str, tasks: dict[str, TaskState], combined: str = "")`
  - `def new_run_id() -> str` — `YYYYMMDD-HHMMSS`.
  - `def run_dir(repo: Path, run_id: str) -> Path` → `repo/.factory/runs/<run_id>`.
  - `def save(state: RunState, repo: Path) -> None` (atomic), `def load(repo: Path, run_id: str) -> RunState`, `def latest_run_id(repo: Path) -> str | None`.

- [ ] **Step 1: Failing tests:** `test_roundtrip` (save→load equal, stage is `Stage`), `test_save_is_atomic` (patch `os.replace` to raise → previous `state.json` content unchanged), `test_latest_run_id` (two runs → the later id).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement (JSON via `dataclasses.asdict`). **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: run state persistence`.

### Task 4: Workspace (git)

**Files:**
- Create: `src/factory/workers/workspace.py`, `tests/test_workspace.py`

**Interfaces:**
- Consumes: `shell.run`.
- Produces:
  - `async def create_worktree(repo: Path, task_id: str, base: str) -> tuple[str, Path]` — branch `factory/<id>`, or first free `factory/<id>-N` (N≥2) if any branch with that name exists; path `repo/.factory/worktrees/<branch-name-with-/-replaced-by-->`.
  - `async def blocked_reason(wt: Path) -> str | None` — returns contents of `FACTORY_BLOCKED.md` and deletes the file.
  - `async def commit_all(wt: Path, message: str) -> bool` — `git add -A` + commit; False if nothing to commit.
  - `async def changes(wt: Path, base: str) -> list[tuple[str, str]]` — `git diff --name-status <base>...HEAD` as `(status, path)`.
  - `async def diff(wt: Path, base: str) -> str`.
  - `@dataclass MergeResult(ok: bool, conflict_branches: list[str], conflict_files: list[str], wt: Path | None)`
  - `async def combined_merge(repo: Path, base: str, branches: list[str]) -> MergeResult` — temp worktree `factory/_combined-<run>` detached at `base`, merges each with `--no-ff --no-edit`; on conflict records branch + `git diff --name-only --diff-filter=U`, aborts, stops.
  - `async def remove_worktree(repo: Path, wt: Path) -> None`.
  - `async def preflight(repo: Path, base: str) -> None` — raises `ConfigError` if not a git repo or `base` missing.

- [ ] **Step 1: Failing tests** (use `git_repo`):
  - `test_new_branch_name`: → `factory/t1`, worktree dir exists.
  - `test_existing_branch_gets_suffix`: pre-create `factory/t1` and `factory/t1-2` → returns `factory/t1-3`; `factory/t1` tip unchanged.
  - `test_blocked_reason_read_and_removed`.
  - `test_commit_all_nothing_returns_false`, `test_commit_all_message`.
  - `test_changes_lists_deleted`: delete a file, commit → `("D", "path")` in result.
  - `test_combined_merge_conflict`: two branches editing the same line → `ok False`, the second branch in `conflict_branches`, file in `conflict_files`; `main` tip unchanged.
  - `test_preflight_not_git` (Review Focus 1), `test_preflight_missing_base`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: git workspace management`.

### Task 5: Prompts and agent adapters

**Files:**
- Create: `src/factory/workers/prompts.py`, `src/factory/workers/agents.py`, `tests/test_prompts.py`, `tests/test_agents.py`; add `FakeAgent` to `tests/conftest.py`

**Interfaces:**
- Consumes: `Task`, `shell.run`.
- Produces:
  - `PREAMBLE: str` (verbatim from Global Constraints).
  - `def load_agent_systems(root: Path) -> tuple[str, str]` — texts of `modes/work/SKILL.md` and `skills/code-review/SKILL.md`; `ConfigError` naming the missing path.
  - `def implement_prompt(task: Task, work_mode: str) -> str` — preamble + work mode + task text.
  - `def repair_prompt(failure: str) -> str` — preamble + "Verification failed. Fix the cause, not the check." + failure (truncated to last 8000 chars).
  - `def review_prompt(task: Task, diff: str, review_skill: str) -> str` — includes the JSON schema in Task 7.
  - `@dataclass AgentResult(session_id: str | None, output: str, ok: bool, timed_out: bool)`
  - `class Agent(Protocol)`: `async def start(self, prompt: str, wt: Path, timeout: float, log: Path) -> AgentResult`; `async def resume(self, session_id: str, prompt: str, wt: Path, timeout: float, log: Path) -> AgentResult`.
  - `class ClaudeAgent(binary="claude")`: `claude -p <prompt> --output-format json --settings <sandbox.json>` (+ `--resume <id>`); session id from JSON `session_id`, text from `result`. `sandbox.json` written into the run dir enables Claude Code's sandbox with no network allowance and writes limited to the worktree.
  - `class CodexAgent(binary="codex")`: `codex exec --json --sandbox workspace-write -c sandbox_workspace_write.network_access=false -C <wt> <prompt>`; resume `codex exec resume <id> <prompt>`; session id from the first JSON event that carries one.
  - Unparseable output or non-zero exit → `ok=False`, raw output kept (Review Focus 2).
  - Each call appends the full argv (prompt elided) and sandbox settings to `log` first, so the run log records the permissions used.
  - `def make_agent(name: str) -> Agent`; `def sandbox_available(platform: str = sys.platform, which=shutil.which) -> bool` — darwin: `sandbox-exec` on PATH; linux: `bwrap` on PATH; else False.
  - `FakeAgent(script: list[Callable[[Path], str | None]])` — each call runs the next callable on the worktree (to write files), returns `AgentResult("fake-session", text, True, False)`; records prompts.

- [ ] **Step 1:** Check the installed CLIs: `claude --help`, `codex exec --help`, and Claude Code sandbox settings docs. Adjust flag/settings names in the interface above if they differ; note the versions in a comment in `agents.py`.
- [ ] **Step 2: Failing tests**
  - `test_implement_prompt_has_preamble_and_task`.
  - `test_missing_agent_systems_file_errors`.
  - `test_claude_argv`: monkeypatch `shell.run` to capture → argv contains `-p`, `--output-format json`, `--settings`, never contains `--dangerously-skip-permissions`; resume argv contains `--resume fake-id`.
  - `test_codex_argv`: contains `--sandbox workspace-write` and `network_access=false`; no `--dangerously-bypass-approvals-and-sandbox`.
  - `test_unparseable_output_not_ok` (Review Focus 2).
  - `test_sandbox_available_matrix`: (`darwin`, which→path) True; (`linux`, which→None) False; (`win32`) False.
- [ ] **Step 3:** Run → FAIL. **Step 4:** Implement. **Step 5:** Run → PASS.
- [ ] **Step 6:** Commit `feat: prompts and sandboxed agent adapters`.

### Task 6: Checks and guardrails

**Files:**
- Create: `src/factory/verification/checks.py`, `src/factory/verification/guardrails.py`, `tests/test_checks.py`, `tests/test_guardrails.py`

**Interfaces:**
- Consumes: `shell.run`, `Task`.
- Produces:
  - `@dataclass CheckResult(passed: bool, report: str)`
  - `async def run_checks(wt: Path, commands: list[str], timeout: float, log: Path) -> CheckResult` — stops at first failure; report = `"$ <cmd>\n<output tail 4000 chars>"`.
  - `def check_guardrails(task: Task, changes: list[tuple[str, str]], diff_text: str, max_lines: int) -> list[str]` — human-readable violations:
    - deleted test file (path matches `test_*.py`, `*_test.py`, `*_test.go`, `*.test.*`, `*.spec.*`, or a `tests/`, `test/`, `__tests__/` segment);
    - added line (starts with `+`, not `+++`) matching `\.(skip|only)\(|\bx(it|describe)\(|@pytest\.mark\.skip|@unittest\.skip|t\.Skip\(`;
    - path outside `task.paths` (prefix match) when `task.paths` non-empty;
    - manifest/lockfile changed when `task.no_new_deps` (`package.json`, `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `pyproject.toml`, `requirements*.txt`, `poetry.lock`, `uv.lock`, `go.mod`, `go.sum`, `Cargo.toml`, `Cargo.lock`, `Gemfile`, `Gemfile.lock`; basename match);
    - empty `changes`; or added+removed lines > `max_lines`.

- [ ] **Step 1: Failing tests:** `test_checks_stop_at_first_failure` (`["true","false","echo never"]` → not passed, `"never"` not in report); `test_checks_all_pass`; one guardrail test per rule above plus `test_clean_change_no_violations`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: verification checks and guardrails`.

### Task 7: Reviewer

**Files:**
- Create: `src/factory/verification/review.py`, `tests/test_review.py`

**Interfaces:**
- Produces:
  - Reviewer JSON (last fenced or bare JSON object in output): `{"criteria":[{"criterion":str,"met":bool,"evidence":str}],"findings":[{"severity":"high"|"medium"|"low","text":str}]}`.
  - `@dataclass Review(criteria: list[dict], findings: list[dict])`
  - `def parse_review(output: str) -> Review | None`
  - `def review_verdict(review: Review | None, task: Task) -> tuple[bool, list[str]]` — passes iff review parsed, every criterion met, count of criteria ≥ len(task.acceptance_criteria), no `high` finding. Notes: unmet criteria, all findings with severity; `None` → `(False, ["review unreadable"])`.

- [ ] **Step 1: Failing tests:** `test_all_met_no_high_passes`; `test_unmet_criterion_fails`; `test_high_finding_fails`; `test_medium_finding_passes_with_note`; `test_fewer_criteria_than_task_fails`; `test_malformed_json_unreadable` (Review Focus 3); `test_json_inside_fence_parsed`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: reviewer verdict`.

### Task 8: Per-task pipeline

**Files:**
- Create: `src/factory/orchestrator/pipeline.py`, `tests/test_pipeline.py`

**Interfaces:**
- Consumes: Tasks 1–7.
- Produces:
  - `@dataclass Ctx(repo: Path, cfg: Config, state: RunState, agent: Agent, reviewer: Agent, work_mode: str, review_skill: str, lock: asyncio.Lock)` — `save()` method saves state under the lock.
  - `async def process_task(ctx: Ctx, task: Task) -> None` — starts from `ctx.state.tasks[task.id].stage`, sets `interrupted=False`, runs to a terminal stage, saving after every transition:
    - `QUEUED → WORKSPACE`: `create_worktree`, `setup` (failure → NEEDS_YOU "setup failed").
    - `IMPLEMENTING`: `agent.start`; not ok/timed out → NEEDS_YOU with reason + last 2000 chars; `blocked_reason` → NEEDS_YOU "blocked: …"; `commit_all` (`attempts += 1`).
    - `VERIFYING`: `run_checks`; fail and `repairs < max_repairs` → `REPAIRING` (`agent.resume` with `repair_prompt`, commit, `repairs += 1`, back to VERIFYING); fail otherwise → NEEDS_YOU "checks failed after N repairs". Pass → guardrails; violations → NEEDS_YOU (store `violations`).
    - `REVIEWING`: `reviewer.start(review_prompt(...))` in the worktree; `review_verdict` → READY or NEEDS_YOU; notes stored.
  - Unexpected exception inside a task → NEEDS_YOU "internal error: …" (never propagates; `CancelledError` re-raised after setting `interrupted=True` and saving).

- [ ] **Step 1: Failing tests** (`git_repo`, `FakeAgent`, `verify` uses a script checking for a file):
  - `test_happy_path_ready`: agent writes `ok.txt`; verify `test -f ok.txt`; reviewer returns all-met JSON → stage READY, `attempts == 1`, branch has a commit with message `factory: t1 attempt 1`.
  - `test_repair_then_pass`: first call writes nothing useful, repair writes `ok.txt` → READY, `repairs == 1`, `resume` was called with session `fake-session`.
  - `test_repairs_exhausted`: never fixes → NEEDS_YOU, `repairs == 2`.
  - `test_blocked`: agent writes `FACTORY_BLOCKED.md` → NEEDS_YOU, reason contains its text, file not committed.
  - `test_agent_crash_needs_you` (Review Focus 2): agent returns `ok=False` → NEEDS_YOU; reason contains output tail.
  - `test_guardrail_violation_no_repair`: agent deletes a test file → NEEDS_YOU, `repairs == 0`.
  - `test_resume_from_verifying`: state preset to VERIFYING with existing worktree → agent `start` never called.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: per-task pipeline`.

### Task 9: Scheduler, overlap serialization, combined check, interrupts

**Files:**
- Create: `src/factory/orchestrator/scheduler.py`, `tests/test_scheduler.py`

**Interfaces:**
- Consumes: `process_task`, `Ctx`, `combined_merge`, `run_checks`, `remove_worktree`.
- Produces:
  - `def overlap_groups(tasks: list[Task]) -> list[list[Task]]` — tasks whose `paths` overlap (one path equals or is a prefix of another, after stripping trailing `/`) share a group (transitively), in input order; tasks without paths are singletons.
  - `async def run_all(ctx: Ctx, tasks: list[Task]) -> None` — skips terminal tasks; each group runs sequentially as one coroutine, groups gated by `asyncio.Semaphore(cfg.workers)`; prints a line for each serialized group naming the overlapping tasks. Then, if ≥2 tasks READY, runs `combined_merge` + `run_checks` and sets `state.combined` to one of: `"all N merge and pass together"`, `"conflict: <branch> in <files>"`, `"merge clean, combined checks fail:\n<report>"`; removes the temp worktree; saves.
  - On `KeyboardInterrupt`/cancel: in-flight tasks marked `interrupted=True` and saved (Review Focus 4).

- [ ] **Step 1: Failing tests:**
  - `test_overlap_groups`: A `src/a/`, B `src/a/x.py`, C `src/b/`, D no paths → `[[A,B],[C],[D]]`.
  - `test_concurrency_cap`: 4 FakeAgents that record concurrent count with `workers=2` → max observed == 2.
  - `test_overlapping_tasks_not_concurrent`.
  - `test_combined_conflict_reported`: two READY tasks editing the same line → `state.combined.startswith("conflict:")`, `main` unchanged.
  - `test_combined_pass`.
  - `test_cancel_marks_interrupted_and_resume_skips_terminal` (Review Focus 4): cancel `run_all` mid-implement → saved state has that task `interrupted`; second `run_all` with a fresh FakeAgent finishes it and doesn't touch an already-READY task.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: scheduler, overlap serialization, combined merge check`.

### Task 10: CLI and summary

**Files:**
- Create: `src/factory/orchestrator/summary.py`, `src/factory/orchestrator/cli.py`, `tests/test_cli.py`, `README.md`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `def render_summary(state: RunState) -> str` — table: task, branch, stage, attempts/repairs, reason/notes (first note); then `Combined:` line; then `Lessons:` — each guardrail violation and each repeated failure reason (same reason on ≥2 tasks).
  - Typer `app` with:
    - `run REFS... [--workers N] [--agent claude|codex]` — order: `load_config` → `preflight` → `sandbox_available` (else exit 1 "sandbox unavailable; refusing to run") → `load_agent_systems` → `resolve` → `ensure_factory_dir` → new run state → `run_all` → print summary. Any error before `run_all` exits 1 with the message and creates no worktree (Review Focus 1, 5).
    - `status [RUN_ID]` — summary of given or latest run.
    - `logs TASK_ID [--run RUN_ID]` — prints `runs/<id>/logs/<task>.log`.
    - `resume [RUN_ID]` — reload state + task files from `runs/<id>/tasks/`, `run_all`.
  - `run` writes each task's text to `runs/<id>/tasks/<task-id>.md` and logs to `runs/<id>/logs/<task-id>.log`.
  - Implementer = `make_agent(--agent or cfg.agent)`; reviewer = `make_agent(cfg.review_agent or that agent)`.
  - Agent factory is injectable (`cli.agent_factory = make_agent`) so tests use FakeAgent; `sandbox_available` likewise patchable.

- [ ] **Step 1: Failing tests** (Typer `CliRunner`, `git_repo`, FakeAgent, fake agent-systems dir):
  - `test_run_end_to_end_ready`: two task files → exit 0; output contains both branch names, `ready`, and a `Combined:` line; `status` prints the same table.
  - `test_run_refuses_without_sandbox`: exit 1, message contains `sandbox`, no `.factory/worktrees`.
  - `test_run_not_git_repo` (Review Focus 1): exit 1, no worktrees.
  - `test_run_bad_ref` (Review Focus 5): exit 1, message names the ref, no worktrees.
  - `test_logs_prints_task_log`.
  - `test_resume_finishes_interrupted`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; write `README.md` (install, `.factory/factory.toml` example from the spec, task format, the four commands). **Step 4:** `pytest -v` (full suite) → all PASS.
- [ ] **Step 5:** Manual smoke test on a throwaway repo with real `claude`: one trivial task (e.g. "add a `hello()` function returning `\"hi\"` with a test"), `verify=["python -m pytest -q"]` → task reaches `ready`; confirm in the log that the sandbox settings were used and nothing was pushed.
- [ ] **Step 6:** Commit `feat: factory CLI and run summary`.
