"""Claude tasks: hold Fn, hold Control when you let go, and what you said goes
to Claude as a job instead of being typed.

Each task is a `claude -p` run in the project it names (or ~/Desktop), on its own thread, with full
access. It never stops to ask: it decides and says what it chose. A chat
in the Convose app or a Terminal window shows it at work (task_terminal.py). The cards
(not the conversations) are saved, so the Claude tasks window still lists them
after a restart. No AppKit here: `on_change` is called from the task's thread,
and the window hops to the main thread itself.
"""
import json
import os
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from bg_jobs import START
from meeting_claude import FOLDER, find_claude

TIMEOUT = 1800  # seconds
SAVE_FILE = Path.home() / "Library/Application Support/Transcriber/claude-tasks.json"

SCHEMA = {
    "type": "object",
    "properties": {
        "folder": {"type": "string", "description": "Absolute path of the folder or repo you worked in."},
        "summary": {"type": "string", "description": "What you did, 1-3 short lines."},
        "choices": {"type": "string", "description": "Choices you made where the request was unclear; empty if none."},
        "needs_check": {"type": "boolean", "description": "Whether Josh has anything to check: false when "
                        "you changed nothing (you only started something that is now running, like a dev server, "
                        "answered a question, or did nothing)."},
    },
    "required": ["folder", "summary", "choices", "needs_check"],
}

PROMPT = """\
Josh said this to you by voice, from anywhere on his Mac (machine transcription, \
words may be misheard):

{said}

Do it. You run in the background: nobody is watching and you can't ask questions. \
Where something is unclear, make the sensible choice yourself, carry on, and report \
the choice. Your projects are in ~/Desktop: convose-web-next, \
convose-web, convose-native, convose-mobile-latest, transcriber, meta-ads and \
others; work anywhere on the Mac the task needs. "The web app" (or "Convose web") \
means convose-web-next, the current one; convose-web is the old one: only use it \
when Josh names it ("the old web app", "convose-web").

In a git repo, work on the branch that is checked out and commit your work, one \
commit per change, with a message ending in the line \
"Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>". Push only if asked.

To start anything that keeps running after you finish (a dev server, a watcher), \
run it from the folder it belongs in with: {start} "<short name, with its URL or port>" -- <command>. \
It returns at once and Josh can stop it from his window. Never use nohup, & or \
run_in_background for those: they'd be killed when you finish, or he couldn't stop them. \
Check it's already running (lsof -iTCP -sTCP:LISTEN) before starting a second one.

Josh reads your report later on a small card to check your work: "summary" is what \
you did in 1-3 short plain lines, including where to look to see it; "choices" the \
choices you made, or empty; "folder" the absolute path you mainly worked in; \
"needs_check" false when there's nothing for him to check, such as when all you did \
was start a dev server (it shows as running in his window).
"""


UNDO_PROMPT = """\
Josh clicked Undo on this task. Undo everything you changed in it, leaving things \
as they were before he asked:
- Revert your commits with git revert on the branch they're on (newest first), one \
revert commit each, with a message ending in the line \
"Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>". Never reset or rewrite \
history. If you had pushed them, push the reverts too.
- Put back any change you made outside git, as it was.
- Stop anything you started that is still running.
Nobody is watching: don't ask, decide. In "summary" say in 1-3 short lines what you \
undid; in "choices" anything you couldn't undo or chose to leave; "folder" as before.
"""


# How Josh names his projects, as the transcription hears them. In this order: a
# name is taken out once found, so "convose web next" isn't also "convose web".
PROJECTS = [
    (r"(convo\W?s\w* )?web ?ne\w+", "convose-web-next"),
    (r"old (convose )?web( ?app)?", "convose-web"),
    (r"(convo\W?s\w* )?web ?app|convo\W?s\w* web", "convose-web-next"),
    (r"(convo\W?s\w* )?mobile( app| latest)", "convose-mobile-latest"),
    (r"convo\W?s\w* native", "convose-native"),
    (r"(convo\W?s\w* )?animations", "convose-animations"),
    (r"meta ads", "meta-ads"),
    (r"transcriber", "transcriber"),
]


def folder_for(said: str, desktop: Path = FOLDER) -> Path:
    """The project a request names, to start in; the Desktop if that's none,
    or more than one. Claude can still work anywhere."""
    text, found = said.lower(), set()
    for name, folder in PROJECTS:
        text, times = re.subn(rf"\b({name})\b", "|", text)
        if times:
            found.add(desktop / folder)
    if len(found) == 1 and (folder := found.pop()).is_dir():
        return folder
    return desktop


def only_a_server(said: str) -> bool:
    """Whether a request is only to start or stop a dev server: nothing to watch."""
    text = said.lower()
    return bool(re.search(r"\b(run|start|restart|stop|open|launch|kill|turn (on|off))\b.*\bserver\b", text)
                and not re.search(r"\b(add|fix|change|make|build|create|check|find|why|update|remove|push|commit|"
                                  r"test|write|button)\b", text))


def login_env() -> dict:
    """The environment with the PATH Josh's terminal has. Opened from Finder,
    Transcriber gets macOS's bare one, without nvm's node and npm, so a task's
    `npm start` would fail."""
    env = dict(os.environ)
    try:
        path = subprocess.run(["/bin/zsh", "-ilc", 'printf %s "$PATH"'], capture_output=True,
                              text=True, timeout=10, stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        path = ""
    if path:
        env["PATH"] = path
    return env


def resume_command(task: dict, claude: str = "claude") -> str:
    """Shell command that opens the task's conversation again."""
    return f"cd {shlex.quote(task.get('cwd') or str(FOLDER))} && {claude} --resume {shlex.quote(task['session_id'])}"


def run_process(args, input=None, timeout=None, on_start=None, capture_output=True, log: Path | None = None,
                **kwargs):
    """subprocess.run, but in its own process group, handed to `on_start` so
    Cancel can stop it (and whatever it started) while it works. Its output is
    added to the file `log`, if given, as it comes."""
    if log is not None:
        with open(log, "ab") as file:
            begin = file.seek(0, os.SEEK_END)
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=file,
                                       stderr=subprocess.PIPE, start_new_session=True, **kwargs)
    else:
        process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True, **kwargs)
    if on_start is not None:
        on_start(process)
    try:
        out, err = process.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(process)
        process.communicate()
        raise
    if log is not None:
        out = log.read_bytes()[begin:].decode("utf-8", "replace")
    return subprocess.CompletedProcess(args, process.returncode, out, err)


def kill(process) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def read_result(output: str) -> dict:
    """The result event, the last of claude's stream-json lines. ValueError if
    there is none. (Not splitlines: JSON may hold other line breaks as they are.)"""
    for line in reversed((output or "").strip().split("\n")):
        event = json.loads(line)
        if isinstance(event, dict) and event.get("type") == "result":
            return event
    raise ValueError("no result")


class Tasks:
    def __init__(self, on_change: Callable[[], None], path: Path = SAVE_FILE,
                 run=run_process, claude: str | None = None, env: dict | None = None,
                 on_running: Callable[[dict, Path, int], None] | None = None):
        """`on_running` gets a started task, the log of its events and the id of
        its process, to show it at work. Called from the task's thread."""
        self.on_change = on_change
        self.on_running = on_running
        self.env = env  # found on the first task, not at launch: an interactive zsh takes a moment
        self.path = path
        self.run = run
        self.claude = claude or find_claude()
        self.lock = threading.Lock()
        self.threads: dict[str, threading.Thread] = {}
        self.processes: dict[str, object] = {}  # task id -> its claude process, while it works
        self.cancelled: set[str] = set()
        self.tasks: list[dict] = self._load()  # oldest first

    def items(self) -> list[dict]:
        with self.lock:
            # A task with nothing to check (say it only started a dev server)
            # isn't listed once it's finished: what it started is under Running.
            return [dict(t) for t in reversed(self.tasks) if not t.get("quiet")]

    def start(self, said: str) -> dict | None:
        """None if Claude Code isn't installed."""
        if self.claude is None:
            return None
        task = {"id": uuid.uuid4().hex[:12], "said": said, "started": datetime.now().isoformat(timespec="seconds"),
                "state": "running", "folder": None, "branch": None, "summary": "", "choices": "",
                "session_id": None, "checked": False, "cwd": str(folder_for(said))}
        thread = threading.Thread(target=self._work, args=(dict(task),), daemon=True)
        with self.lock:
            self.tasks.append(task)
            self.threads[task["id"]] = thread
        self._changed()
        thread.start()
        return dict(task)

    # A task run somewhere else (ClaudeBot's, from a meeting: meeting_task.py)
    # shown on the same list. That runner does the work and reports here.

    def add(self, said: str, by: str) -> str:
        """List a task that `by` has started; returns its id for attach and finish."""
        task = {"id": uuid.uuid4().hex[:12], "said": said, "by": by,
                "started": datetime.now().isoformat(timespec="seconds"),
                "state": "running", "folder": None, "branch": None, "summary": "", "choices": "",
                "session_id": None, "checked": False}
        with self.lock:
            self.tasks.append(task)
        self._changed()
        return task["id"]

    def attach(self, task_id: str, process) -> None:
        """The process doing an added task, so Cancel can stop it."""
        self._started(task_id, process)

    def was_cancelled(self, task_id: str) -> bool:
        with self.lock:
            return task_id in self.cancelled

    def finish(self, task_id: str, summary: str, session_id: str | None = None, failed: bool = False) -> None:
        """An added task is over. Nothing happens if it was cancelled."""
        with self.lock:
            self.processes.pop(task_id, None)
            if task_id in self.cancelled:
                return
        fields = {"state": "failed" if failed else "done", "summary": summary}
        if session_id:
            fields["session_id"] = session_id  # so Open and Undo work on it too
        self._update(task_id, **fields)

    def check(self, task_id: str) -> None:
        self._update(task_id, checked=True)

    def cancel(self, task_id: str) -> None:
        """Stop a task that's still working and take it off the list."""
        with self.lock:
            task = next((t for t in self.tasks if t["id"] == task_id), None)
            if task is None or task.get("state") != "running":
                return
            self.cancelled.add(task_id)
            self.tasks.remove(task)
            process = self.processes.get(task_id)
        if process is not None:
            kill(process)
        self._changed()

    def undo(self, task_id: str) -> bool:
        """Continue the task's conversation, asking it to undo all it did.
        False if it can't be: not finished, or no conversation to continue."""
        with self.lock:
            task = next((t for t in self.tasks if t["id"] == task_id), None)
            if (task is None or self.claude is None or not task.get("session_id")
                    or task.get("state") not in ("done", "failed")):
                return False
            before = task["state"]
            task["state"] = "undoing"
            thread = threading.Thread(target=self._undo_work, args=(task_id, task["session_id"], before, task.get("cwd")),
                                      daemon=True)
            self.threads[task_id] = thread
        self._changed()
        thread.start()
        return True

    def join(self, task_id: str, timeout=None) -> None:
        thread = self.threads.get(task_id)
        if thread is not None:
            thread.join(timeout)

    # Its own thread
    def _work(self, task: dict):
        task_id, said = task["id"], task["said"]
        try:
            fields = self._run(PROMPT.format(said=said, start=START), "Task: " + said[:60],
                               task=task, log=self._new_log(said))
        except Exception as error:
            traceback.print_exc()
            fields = {"state": "failed", "summary": f"Something went wrong: {error!r}"}
        with self.lock:
            self.processes.pop(task_id, None)
        if task_id in self.cancelled:
            return  # already off the list
        self._update(task_id, **fields)

    # Its own thread
    def _undo_work(self, task_id: str, session_id: str, before: str, cwd: str | None):
        try:
            fields = self._run(UNDO_PROMPT, None, resume=session_id, cwd=cwd)
        except Exception as error:
            traceback.print_exc()
            fields = {"state": "failed", "summary": f"Something went wrong: {error!r}"}
        if fields["state"] == "done":
            update = {"state": "undone", "undo_summary": fields["summary"], "undo_choices": fields.get("choices", "")}
        else:  # the task's own card stays as it was
            update = {"state": before, "undo_summary": "Undo didn't finish: " + fields["summary"]}
        if fields.get("session_id"):
            update["session_id"] = fields["session_id"]  # so Open continues after the undo
        self._update(task_id, **update)

    def _new_log(self, said: str) -> Path | None:
        """The file a task's events go to, for its Terminal window. A temporary
        one: Claude Code keeps the conversation itself."""
        if self.on_running is None:
            return None
        handle, path = tempfile.mkstemp(prefix="claude-task-", suffix=".jsonl")
        with open(handle, "w", encoding="utf-8") as file:
            file.write(json.dumps({"type": "said", "text": said}) + "\n")
        return Path(path)

    def _started(self, task_id: str, process) -> bool:
        """False if it was cancelled before it started."""
        with self.lock:
            self.processes[task_id] = process
            cancelled = task_id in self.cancelled
        if cancelled:  # Cancel came before claude started
            kill(process)
        return not cancelled

    def _show(self, task: dict, log: Path | None, process) -> None:
        """Hand a started task over to be watched."""
        if self._started(task["id"], process) and log is not None:
            try:
                self.on_running(task, log, process.pid)
            except Exception:  # nowhere to watch: the task goes on, and has its card
                traceback.print_exc()

    def _run(self, prompt: str, name: str | None, resume: str | None = None,
             cwd: str | None = None, task: dict | None = None, log: Path | None = None) -> dict:
        cwd = task["cwd"] if task else cwd or str(FOLDER)
        print(f"[claude task] starting: {name or 'undo ' + str(resume)}", flush=True)
        command = [
            self.claude, "-p",
            "--output-format", "stream-json", "--verbose",  # each event as it happens
            "--json-schema", json.dumps(SCHEMA),
            "--permission-mode", "bypassPermissions",
            # No plugins, user hooks or MCP servers: a skill that wants a
            # conversation would stall a task nobody is watching.
            "--setting-sources", "project,local",
            "--strict-mcp-config",
        ]
        command += ["--name", name] if name else []
        command += ["--resume", resume] if resume else []
        try:
            done = self.run(command, input=prompt, capture_output=True,
                            text=True, timeout=TIMEOUT, cwd=cwd, env=self._env(), log=log,
                            on_start=(lambda process: self._show(task, log, process)) if task else None)
        except subprocess.TimeoutExpired:
            return {"state": "failed", "summary": "Ran past 30 minutes, so it was stopped. "
                                                  "Check git log for anything it committed."}
        try:
            answer = read_result(done.stdout)
        except ValueError:
            print(f"[claude task] unreadable output: {done.stdout[-2000:]!r} {done.stderr[-2000:]!r}", flush=True)
            return {"state": "failed", "summary": "Claude's answer couldn't be read; see "
                                                  "~/Library/Logs/Transcriber.log."}
        fields = {"session_id": answer.get("session_id")}
        result = (answer.get("result") or "").strip()
        if answer.get("is_error"):
            return {**fields, "state": "failed", "summary": "Didn't finish: " + (result or "no reason given")}
        card = answer.get("structured_output")
        if isinstance(card, dict):
            folder = card.get("folder") or None
            if card.get("needs_check") is False:
                fields.update(checked=True, quiet=True)  # nothing to check: not listed
            fields.update(folder=folder, branch=self._branch(folder),
                          summary=(card.get("summary") or "").strip(),
                          choices=(card.get("choices") or "").strip())
        else:
            fields["summary"] = result
        fields["summary"] = fields.get("summary") or "Finished, but didn't say what it did."
        print(f"[claude task] done: {fields['summary']}", flush=True)
        return {**fields, "state": "done"}

    def _env(self) -> dict:
        if self.env is None:
            self.env = login_env()
        return self.env

    def _branch(self, folder: str | None) -> str | None:
        if not folder or not Path(folder).is_dir():
            return None
        try:
            done = self.run(["git", "-C", folder, "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() or None if done.returncode == 0 else None

    def _update(self, task_id: str, **fields):
        with self.lock:
            for task in self.tasks:
                if task["id"] == task_id:
                    task.update(fields)
        self._changed()

    def _changed(self):
        self._save()
        try:
            self.on_change()
        except Exception:
            traceback.print_exc()

    def _load(self) -> list[dict]:
        try:
            tasks = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        if not isinstance(tasks, list) or not all(isinstance(t, dict) and "id" in t for t in tasks):
            return []
        for task in tasks:
            if task.get("state") == "running":  # Transcriber quit while it ran
                task["state"] = "stopped"
                task["summary"] = "Stopped when Transcriber quit. Check git log for anything it committed."
            elif task.get("state") == "undoing":
                task["state"] = "done"
                task["undo_summary"] = "Undo stopped when Transcriber quit. Check git log for what it reverted."
        return tasks

    def _save(self):
        # Under the lock: two tasks finishing at once mustn't share the temp file.
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.tasks, indent=1))
                tmp.replace(self.path)
            except OSError:
                traceback.print_exc()
