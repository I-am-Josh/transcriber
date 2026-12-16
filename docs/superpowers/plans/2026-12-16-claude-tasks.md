# Claude tasks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hold Fn with Control at release to send the dictated text to a background Claude task; review finished tasks in a window.

**Architecture:** `claude_tasks.py` (no AppKit) runs each task as `claude -p` on its own thread and keeps a saved list of task cards. `tasks_window.py` renders the cards as text with Done/Open links. `dictate.py` routes Ctrl+Fn text to it and shows the window.

**Tech Stack:** Python 3.12, PyObjC (AppKit/Quartz), Claude Code CLI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-claude-tasks-design.md`

## Global Constraints

- Tasks run in `~/Desktop` with `--permission-mode bypassPermissions`, `--setting-sources project,local`, `--strict-mcp-config`, `--output-format json`, `--json-schema`.
- Timeout 1800 s. Saved list: `~/Library/Application Support/Transcriber/claude-tasks.json`.
- Add complexity only when the need is seen: no task limit, no repo guard, no cancel step.

## Review Focus

1. Control held at Fn release but the key-up was swallowed (the worker's fallback `release`): Control must still be read from the live key state, not the event. → Task 3 reads `CGEventSourceFlagsState`.
2. Claude's answer isn't valid structured output (crash, timeout, plain text): the card still finishes, with a readable summary. → Task 1 tests.
3. Folder reported isn't a git repo or doesn't exist: no branch, no crash. → Task 1 test.
4. App quits with tasks running: on next launch they show as stopped, not "Working…" forever. → Task 1 test.
5. Corrupt or missing saved file: starts with an empty list. → Task 1 test.

---

### Task 1: `claude_tasks.py`: runner and saved list

**Files:** Create `claude_tasks.py`, `tests/test_claude_tasks.py`

**Interfaces:**
- Produces: `Tasks(on_change: Callable[[], None], path: Path = SAVE_FILE, run=subprocess.run, claude: str | None = None)` with `.start(said: str) -> dict | None`, `.check(task_id: str)`, `.items() -> list[dict]` (newest first), `resume_command(task: dict) -> str`.
- A task dict: `id, said, started (ISO), state ("running"|"done"|"failed"|"stopped"), folder, branch, summary, choices, session_id, checked (bool)`.

- [ ] Tests: `test_start_runs_claude_in_desktop_with_full_access` (args contain the flags above, `cwd == FOLDER`, `input` contains `said`); `test_structured_output_fills_card` (folder, summary, choices; branch read via a fake git); `test_plain_text_result_becomes_summary`; `test_timeout_marks_failed_with_message`; `test_non_repo_folder_has_no_branch`; `test_running_tasks_become_stopped_on_load`; `test_corrupt_file_loads_empty`; `test_check_moves_to_checked_and_saves`; `test_resume_command_cds_and_resumes`.
- [ ] Run `uv run pytest tests/test_claude_tasks.py`, expect failures.
- [ ] Implement. Branch: `git -C <folder> rev-parse --abbrev-ref HEAD`, None on failure. Saves happen under a lock after each change; `on_change` is called from the task's thread.
- [ ] Tests pass; commit.

### Task 2: `tasks_window.py`

**Files:** Create `tasks_window.py`

**Interfaces:** Consumes `Tasks`. Produces `TasksWindow(items: Callable[[], list[dict]], on_done: Callable[[str], None], on_open: Callable[[dict], None])` with `.show()` and `.refresh()` (main thread).

- [ ] Dark window like `MeetingWindow`, one read-only `NSTextView`. Sections: "To check" (running + unchecked), "Checked". Each card: header `✓/… folder-name · branch    HH:MM`, summary, "Chose: …", dim `You said: "…"`, then links `Done` (`task://done/<id>`) and `Open` (`task://open/<id>`) handled in `textView:clickedOnLink:atIndex:`.
- [ ] Demo with `uv run tasks_window.py` renders sample cards; commit.

### Task 3: wire into `dictate.py`

**Files:** Modify `dictate.py`, `README.md`

- [ ] `release()` records `self.to_claude = control_held()` (from `CGEventSourceFlagsState`, `kCGEventFlagMaskControl`) before queuing "stop". The worker, after transcribing, if `to_claude`, calls `self.ui(self.send_to_claude, text)` instead of pasting; that starts the task and shows "Sent to Claude".
- [ ] `Tasks` + `TasksWindow` made in `main()`; window shown at launch, on Dock reopen and from a menu bar item "Claude tasks". `Open` runs `osascript` to `do script` the resume command in Terminal.
- [ ] README section. Full test suite passes; commit.
