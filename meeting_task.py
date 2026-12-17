"""ClaudeBot doing a task it was asked for in the meeting: a code change, in
its own `claude -p` session on its own thread, so the looks keep going.

Every Edit, Write and Bash call it makes goes through claudebot_hook.py
(a PreToolUse hook), which refuses when another Claude session is working in
the repo and checkpoints leftover changes before ClaudeBot's first one.

The hook fails closed when it crashes or can't load its guard (exit 2), but
Claude Code lets the call through when the hook can't run at all (the venv's
python is missing) or runs past HOOK_TIMEOUT (say a slow pre-commit hook
during the checkpoint commit). HOOK_TIMEOUT is generous to make the latter rare.
"""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path

from claude_tasks import login_env, run_process
from meeting_claude import FOLDER, MODEL, find_claude

TIMEOUT = 900  # seconds
HOOK_TIMEOUT = 120  # seconds for one guard check, checkpoint commit included
CONTEXT_LINES = 40  # of the transcript, sent with the request
TRANSCRIBER = Path(__file__).resolve().parent
HOOK = f"{shlex.quote(str(TRANSCRIBER / '.venv/bin/python'))} {shlex.quote(str(TRANSCRIBER / 'claudebot_hook.py'))}"
ALLOWED = (
    "Read Grep Glob Edit Write "
    "Bash(git status:*) Bash(git diff:*) Bash(git log:*) Bash(git show:*) Bash(git add:*) Bash(git commit:*) "
    "Bash(npm test:*) Bash(npm run lint:*) Bash(npx tsc:*) Bash(uv run pytest:*)"
)
DISALLOWED = (
    "Bash(git push:*) Bash(git checkout:*) Bash(git switch:*) Bash(git branch:*) "
    "Bash(git reset:*) Bash(npm install:*) "
    "Bash(rm:*) Bash(mv:*) Bash(cp:*) Bash(sed:*) Bash(touch:*) Bash(mkdir:*) Bash(rmdir:*) "
    "Bash(ln:*) Bash(tee:*) Bash(npm run lint:fix:*)"
)
STILL_BUSY = "I'm still on the last task."

PROMPT = """\
You are ClaudeBot, sitting in on a live voice meeting between Josh and Eapen about \
Convose. They asked you to do this:

{request}

The last part of the meeting transcript, for context (machine-made, words may be misheard):

{transcript}

The Convose code is in this folder: convose-web, convose-web-next, \
convose-mobile-latest and convose-native; transcriber is here too. "The web app" \
means convose-web-next, the current one; convose-web is the old one, only for when \
Josh names it. Make the change \
in the repo it belongs to, on the branch that is checked out, so it shows on Josh's \
running dev server.

Rules:
- One commit per change. Commit with git add listing the files you changed \
(git add -u is fine too), never git add -A or git add ., then git commit -m \
"$(cat <<'EOF' ... EOF)" with a message ending in the line \
"Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>". Run git add and git \
commit in their own Bash call, never in the same call as tests or anything else. \
Your Bash calls start in the folder above the repos, so cd into the repo in the same \
call as git, as in "cd convose-web-next && git add ...", never git -C.
- Never push, never switch, create or delete branches, never reset, never use \
--no-verify or --amend. If a commit hook fails, stop and say so; don't retry or skip it.
- Never edit or commit files that were already untracked; you may create new files.
- Leftover uncommitted changes are checkpointed for you before your first edit; \
don't commit them yourself.
- Make every file change with Edit or Write, deleting content too; never use shell \
file commands (rm, mv, cp, sed, touch, mkdir, tee, redirects into files).
- You may run the repo's tests, lint and type checks: npm test, npm run lint (never \
with --fix), npx tsc --noEmit, uv run pytest. Run CRA tests as `CI=true npm test -- <path>` \
so they don't start watch mode. Never start or stop dev servers and never install packages.
- If the ClaudeBot guard refuses an edit or commit (for example because another \
Claude session is working in that repo), stop there: don't work around it.
- transcriber is the Transcriber app you run in (meeting notes and ClaudeBot itself). \
The app runs the Python code in that folder, so a change to a .py file or words.txt \
takes effect once Josh quits and reopens the app; no rebuild. Only a change to \
build_app.sh, launcher.c or SystemAudioTap.swift needs a rebuild with ./build_app.sh \
(which also makes macOS ask for its permissions again). Never run ./build_app.sh \
yourself; just say which is needed.
- Before changing how ClaudeBot hears, speaks, takes turns or gives way in a call, \
read transcriber/docs/claudebot/voice-bot.md (the voice bot's core brief) and follow it; \
if the change alters a decision there, update that file in the same commit.

Your final reply is written in Josh's notes and his Claude tasks window, never \
spoken: one or two short plain sentences, no markdown. Say which commit(s) you made (short hash), in which repo, \
and where to look to see the change (for transcriber: that Josh needs to quit and \
reopen the app to get it, or rebuild it if you changed one of the files above); or, if you held off, why, and what you would have done.
"""


def task_command(claude: str, settings_path: Path) -> list[str]:
    return [
        claude, "-p",
        "--output-format", "json",
        "--model", MODEL,
        "--permission-mode", "acceptEdits",
        "--settings", str(settings_path),
        # No MCP servers, and none of the user's own hooks or plugins.
        "--strict-mcp-config",
        "--setting-sources", "project,local",
        "--allowedTools", ALLOWED,
        "--disallowedTools", DISALLOWED,
    ]


def hook_settings() -> dict:
    return {"hooks": {"PreToolUse": [{
        "matcher": "Edit|Write|NotebookEdit|Bash",
        "hooks": [{"type": "command", "command": HOOK, "timeout": HOOK_TIMEOUT}],
    }]}}


def task_prompt(request: str, transcript: str) -> str:
    recent = "\n".join(transcript.splitlines()[-CONTEXT_LINES:]) or "(nothing yet)"
    return PROMPT.format(request=request, transcript=recent)


class TaskRunner:
    """One task at a time, each on its own thread. `say(text)` is called from that
    thread. After `stop()` the report goes to `late_say(text)` instead (if given).

    One at a time across every runner too: a task left running by a dismissed
    ClaudeBot or an ended meeting holds off the next invitation's, so two never
    work (and checkpoint each other's changes) at once."""

    _all_lock = threading.Lock()
    _running: threading.Thread | None = None  # the newest task of any runner

    def __init__(self, say, run=run_process, claude=None, late_say=None, board=None):
        """`board` is the Claude tasks list (claude_tasks.Tasks): each task is
        listed there while it works and with its report after, and its Cancel
        button stops it."""
        self._say = say
        self.board = board
        self.outcome = {"session_id": None, "failed": False}  # of the task being run
        self._late_say = late_say
        self.run = run
        self.claude = claude or find_claude()
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.stopped = threading.Event()

    def busy(self) -> bool:
        with self.lock:
            return self.thread is not None and self.thread.is_alive()

    def start(self, request: str, transcript: str) -> bool:
        if self.claude is None:
            self.say("Claude Code isn't installed, so I can't do tasks.")
            return False
        with TaskRunner._all_lock, self.lock:
            last = TaskRunner._running
            running = last is not None and last.is_alive()
            if not running:
                settings = self._write_settings()
                self.thread = threading.Thread(
                    target=self._work, args=(request, transcript, settings), daemon=True)
                TaskRunner._running = self.thread
                self.thread.start()
        if running:
            self.say(STILL_BUSY)
        return not running

    def stop(self):
        """Nothing more is said. A running `claude` is left to finish or time out;
        its report then goes to `late_say`."""
        self.stopped.set()

    def join(self, timeout=None):
        thread = self.thread
        if thread is not None:
            thread.join(timeout)

    def say(self, text: str):
        try:
            self._say(text)
        except Exception:
            print("[task] say failed:", flush=True)
            traceback.print_exc(file=sys.stdout)

    @staticmethod
    def _write_settings() -> Path:
        fd, name = tempfile.mkstemp(prefix="claudebot-task-", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(hook_settings(), f)
        return Path(name)

    # Its own thread
    def _work(self, request: str, transcript: str, settings: Path):
        task_id = self._list(request)
        self.outcome = {"session_id": None, "failed": False}
        try:
            summary = self._run(request, transcript, settings, task_id)
        except Exception as error:
            print(f"[task] failed: {error!r}", flush=True)
            summary = "Something went wrong running that task; the details are in the log."
            self.outcome["failed"] = True
        finally:
            settings.unlink(missing_ok=True)
        if task_id is not None:
            if self.board.was_cancelled(task_id):
                print(f"[task] cancelled from the Claude tasks window: {request}", flush=True)
                return  # Josh stopped it himself: nothing to report
            self.board.finish(task_id, summary, self.outcome["session_id"], self.outcome["failed"])
        if not self.stopped.is_set():
            self.say(summary)
        elif self._late_say is not None:
            try:
                self._late_say(summary)
            except Exception:
                print("[task] late say failed:", flush=True)
                traceback.print_exc(file=sys.stdout)

    def _list(self, request: str) -> str | None:
        """Put the task on the Claude tasks list; its id there, or None."""
        if self.board is None:
            return None
        try:
            return self.board.add(request, by="ClaudeBot")
        except Exception:
            print("[task] couldn't list it in the Claude tasks window:", flush=True)
            traceback.print_exc(file=sys.stdout)
            return None

    def _run(self, request: str, transcript: str, settings: Path, task_id: str | None = None) -> str:
        print(f"[task] starting: {request}", flush=True)
        # Opened from Finder the app has macOS's bare PATH, without uv or npm for the tests.
        kwargs = {"env": login_env()}
        if task_id is not None:
            kwargs["on_start"] = lambda process: self.board.attach(task_id, process)
        try:
            done = self.run(
                task_command(self.claude, settings),
                input=task_prompt(request, transcript),
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
                cwd=FOLDER,
                **kwargs,
            )
            answer = json.loads(done.stdout)
        except subprocess.TimeoutExpired:
            print(f"[task] no answer within {TIMEOUT}s", flush=True)
            self.outcome["failed"] = True
            return ("That task ran past 15 minutes, so I stopped it. "
                    "Check git log for anything it committed.")
        except (OSError, ValueError) as error:
            print(f"[task] couldn't run: {error!r}", flush=True)
            self.outcome["failed"] = True
            return "I couldn't run that task; the details are in the log."
        if isinstance(answer, dict):
            self.outcome["session_id"] = answer.get("session_id")
        result = (answer.get("result") or "").strip() if isinstance(answer, dict) else ""
        print(f"[task] done: {result}", flush=True)
        if isinstance(answer, dict) and answer.get("is_error"):
            self.outcome["failed"] = True
            return "I couldn't finish that task; the details are in the log."
        return result or "I finished that task but didn't say what I did; check git log."
