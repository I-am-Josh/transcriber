import json
import subprocess
import threading

import pytest

import claude_tasks as ct


def answer(structured=None, result="", is_error=False):
    out = {"type": "result", "result": result, "is_error": is_error, "session_id": "s1"}
    if structured is not None:
        out["structured_output"] = structured
    # As stream-json gives it: a line per event, the result last.
    return json.dumps({"type": "system", "subtype": "init", "session_id": "s1"}) + "\n" + json.dumps(out) + "\n"


def fake(stdout=None, raise_=None, branch="main"):
    calls = []

    def run(args, **kwargs):
        calls.append({"args": args, **kwargs})
        if args[0] == "git":
            if branch is None:
                return subprocess.CompletedProcess(args, 128, "", "not a git repository")
            return subprocess.CompletedProcess(args, 0, branch + "\n", "")
        if raise_ is not None:
            raise raise_
        return subprocess.CompletedProcess(args, 0, stdout, "")
    run.calls = calls
    return run


def make(tmp_path, run):
    changed = threading.Event()
    tasks = ct.Tasks(changed.set, path=tmp_path / "tasks.json", run=run, claude="claude",
                     env={"PATH": "/login/bin"})
    return tasks, changed


def finish(tasks, task):
    tasks.join(task["id"], 5)
    return next(t for t in tasks.items() if t["id"] == task["id"])


def test_start_runs_claude_in_desktop_with_full_access(tmp_path):
    run = fake(answer({"folder": str(tmp_path), "summary": "Did it.", "choices": ""}))
    tasks, _ = make(tmp_path, run)
    task = tasks.start("fix the badge")
    finish(tasks, task)
    call = run.calls[0]
    args = call["args"]
    assert args[0] == "claude" and "-p" in args
    assert args[args.index("--permission-mode") + 1] == "bypassPermissions"
    assert args[args.index("--setting-sources") + 1] == "project,local"
    assert "--strict-mcp-config" in args and "--json-schema" in args
    assert args[args.index("--output-format") + 1] == "stream-json" and "--verbose" in args
    assert call["cwd"] == str(ct.FOLDER) and call["timeout"] == ct.TIMEOUT == 1800
    assert "fix the badge" in call["input"]
    assert call["env"]["PATH"] == "/login/bin"


def test_running_card_shows_straight_away(tmp_path):
    release = threading.Event()

    def run(args, **kwargs):
        release.wait(5)
        return subprocess.CompletedProcess(args, 0, answer(result="ok"), "")
    tasks, _ = make(tmp_path, run)
    task = tasks.start("a")
    assert tasks.items()[0]["state"] == "running" and tasks.items()[0]["said"] == "a"
    release.set()
    finish(tasks, task)


def test_structured_output_fills_card(tmp_path):
    run = fake(answer({"folder": str(tmp_path), "summary": "Made the badge blue.",
                       "choices": "Picked systemBlue."}), branch="feat/x")
    tasks, changed = make(tmp_path, run)
    t = finish(tasks, tasks.start("badge"))
    assert t["state"] == "done" and t["summary"] == "Made the badge blue."
    assert t["choices"] == "Picked systemBlue." and t["folder"] == str(tmp_path)
    assert t["branch"] == "feat/x" and t["session_id"] == "s1"
    assert changed.is_set()
    saved = json.loads((tmp_path / "tasks.json").read_text())
    assert saved[0]["summary"] == "Made the badge blue."


def test_plain_text_result_becomes_summary(tmp_path):
    tasks, _ = make(tmp_path, fake(answer(result="Done, see main.py")))
    t = finish(tasks, tasks.start("x"))
    assert t["state"] == "done" and t["summary"] == "Done, see main.py"


def test_error_result_marks_failed(tmp_path):
    tasks, _ = make(tmp_path, fake(answer(result="boom", is_error=True)))
    t = finish(tasks, tasks.start("x"))
    assert t["state"] == "failed" and "boom" in t["summary"]


def test_timeout_marks_failed_with_message(tmp_path):
    tasks, _ = make(tmp_path, fake(raise_=subprocess.TimeoutExpired("claude", 1800)))
    t = finish(tasks, tasks.start("x"))
    assert t["state"] == "failed" and "30 minutes" in t["summary"]


def test_garbage_output_marks_failed(tmp_path):
    tasks, _ = make(tmp_path, fake("not json"))
    t = finish(tasks, tasks.start("x"))
    assert t["state"] == "failed" and t["summary"]


def test_non_repo_folder_has_no_branch(tmp_path):
    run = fake(answer({"folder": str(tmp_path), "summary": "s", "choices": ""}), branch=None)
    tasks, _ = make(tmp_path, run)
    t = finish(tasks, tasks.start("x"))
    assert t["branch"] is None and t["state"] == "done"


def test_missing_folder_has_no_branch(tmp_path):
    run = fake(answer({"folder": str(tmp_path / "nope"), "summary": "s", "choices": ""}))
    tasks, _ = make(tmp_path, run)
    t = finish(tasks, tasks.start("x"))
    assert t["branch"] is None


def test_running_tasks_become_stopped_on_load(tmp_path):
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps([{"id": "a", "said": "x", "started": "2026-12-16T10:00:00",
                                 "state": "running", "checked": False}]))
    tasks = ct.Tasks(lambda: None, path=path, run=fake(), claude="claude")
    assert tasks.items()[0]["state"] == "stopped"


@pytest.mark.parametrize("content", ["{not json", "{}", "[1, 2]"])
def test_corrupt_file_loads_empty(tmp_path, content):
    path = tmp_path / "tasks.json"
    path.write_text(content)
    tasks = ct.Tasks(lambda: None, path=path, run=fake(), claude="claude")
    assert tasks.items() == []


def test_items_newest_first_and_check_saves(tmp_path):
    tasks, _ = make(tmp_path, fake(answer(result="ok")))
    a = finish(tasks, tasks.start("a"))
    b = finish(tasks, tasks.start("b"))
    assert [t["said"] for t in tasks.items()] == ["b", "a"]
    tasks.check(a["id"])
    saved = {t["id"]: t for t in json.loads((tmp_path / "tasks.json").read_text())}
    assert saved[a["id"]]["checked"] and not saved[b["id"]]["checked"]


def test_no_claude_installed_says_so(tmp_path):
    tasks = ct.Tasks(lambda: None, path=tmp_path / "t.json", run=fake(), claude=None)
    tasks.claude = None
    assert tasks.start("x") is None


def test_resume_command_cds_and_resumes():
    cmd = ct.resume_command({"session_id": "abc-1"}, claude="/bin/claude")
    assert cmd == f"cd {ct.shlex.quote(str(ct.FOLDER))} && /bin/claude --resume abc-1"


def test_login_env_has_the_terminal_path():
    assert "/usr/bin" in ct.login_env()["PATH"]


def test_undo_continues_the_conversation_and_marks_undone(tmp_path):
    run = fake(answer({"folder": str(tmp_path), "summary": "Reverted abc.", "choices": ""}))
    tasks, _ = make(tmp_path, run)
    a = finish(tasks, tasks.start("a"))
    assert tasks.undo(a["id"])
    t = finish(tasks, a)
    claude_calls = [c for c in run.calls if c["args"][0] == "claude"]
    args = claude_calls[-1]["args"]
    assert args[args.index("--resume") + 1] == "s1" and "--name" not in args
    assert "Undo everything" in claude_calls[-1]["input"]
    assert t["state"] == "undone" and t["undo_summary"] == "Reverted abc."
    assert t["summary"] == "Reverted abc."  # the fake answers the same to both
    assert not tasks.undo(a["id"])  # once is enough


def test_failed_undo_keeps_the_task_as_it_was(tmp_path):
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        if "--resume" in args:
            return subprocess.CompletedProcess(args, 0, answer(result="conflict", is_error=True), "")
        return subprocess.CompletedProcess(args, 0, answer(result="did it"), "")
    tasks, _ = make(tmp_path, run)
    a = finish(tasks, tasks.start("a"))
    tasks.undo(a["id"])
    t = finish(tasks, a)
    assert t["state"] == "done" and t["summary"] == "did it"
    assert t["undo_summary"].startswith("Undo didn't finish") and "conflict" in t["undo_summary"]


def test_running_task_cant_be_undone(tmp_path):
    release = threading.Event()

    def run(args, **kwargs):
        release.wait(5)
        return subprocess.CompletedProcess(args, 0, answer(result="ok"), "")
    tasks, _ = make(tmp_path, run)
    a = tasks.start("a")
    assert not tasks.undo(a["id"])
    release.set()
    finish(tasks, a)


def test_undoing_becomes_done_on_load(tmp_path):
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps([{"id": "a", "said": "x", "started": "2026-12-16T10:00:00",
                                 "state": "undoing", "checked": False, "summary": "s"}]))
    t = ct.Tasks(lambda: None, path=path, run=fake(), claude="claude").items()[0]
    assert t["state"] == "done" and "Undo stopped" in t["undo_summary"]


def test_nothing_to_check_is_not_listed_once_finished(tmp_path):
    run = fake(answer({"folder": str(tmp_path), "summary": "Dev server on :3000.", "choices": "",
                       "needs_check": False}))
    tasks, _ = make(tmp_path, run)
    task = tasks.start("run the dev server")
    tasks.join(task["id"], 5)
    assert tasks.items() == []


def test_changes_wait_to_be_checked(tmp_path):
    run = fake(answer({"folder": str(tmp_path), "summary": "Made it red.", "choices": "", "needs_check": True}))
    tasks, _ = make(tmp_path, run)
    assert not finish(tasks, tasks.start("make it red"))["checked"]


def test_cancel_stops_a_working_task_and_takes_it_off_the_list(tmp_path, monkeypatch):
    started, release, killed = threading.Event(), threading.Event(), []

    class Process:
        pid = 4242

    def run(args, on_start=None, **kwargs):
        on_start(Process())
        started.set()
        release.wait(5)
        return subprocess.CompletedProcess(args, -15, "", "")

    monkeypatch.setattr(ct, "kill", lambda process: killed.append(process.pid))
    tasks, _ = make(tmp_path, run)
    task = tasks.start("oops, not meant for Claude")
    assert started.wait(5)
    tasks.cancel(task["id"])
    assert killed == [4242] and tasks.items() == []
    release.set()
    tasks.join(task["id"], 5)
    assert tasks.items() == []  # the killed run doesn't come back as Failed


def test_cancel_leaves_finished_tasks_alone(tmp_path):
    tasks, _ = make(tmp_path, fake(answer({"folder": str(tmp_path), "summary": "Did it.", "choices": ""})))
    task = finish(tasks, tasks.start("fix it"))
    tasks.cancel(task["id"])
    assert [t["id"] for t in tasks.items()] == [task["id"]]


def test_run_process_hands_over_a_process_cancel_can_kill():
    seen = []
    done = ct.run_process(["sh", "-c", "cat"], input="hi", timeout=5, on_start=seen.append, text=True)
    assert done.stdout == "hi" and seen[0].pid


def test_run_process_writes_its_output_to_the_log_as_it_comes(tmp_path):
    log = tmp_path / "log"
    log.write_text("before\n")
    done = ct.run_process(["sh", "-c", "cat; echo é"], input="hi ", timeout=5, text=True, log=log)
    assert done.stdout == "hi é\n" and log.read_text() == "before\nhi é\n"


class Process:
    pid = 4242


def watched(tmp_path, run):
    seen = []
    tasks = ct.Tasks(lambda: None, path=tmp_path / "tasks.json", run=run, claude="claude", env={},
                     on_running=lambda task, log, pid: seen.append((task, log, pid)))
    return tasks, seen


def starting(stdout):
    def run(args, on_start=None, **kwargs):
        if on_start is not None:
            on_start(Process())
        return subprocess.CompletedProcess(args, 0, stdout, "")
    return run


def test_a_started_task_is_handed_over_to_watch_and_still_gets_its_card(tmp_path):
    tasks, seen = watched(tmp_path, starting(answer(result="Did it.")))
    t = finish(tasks, tasks.start("fix the badge"))
    (task, log, pid), = seen
    assert pid == 4242 and task["said"] == "fix the badge" and task["cwd"] == str(ct.FOLDER)
    assert json.loads(log.read_text().split("\n")[0]) == {"type": "said", "text": "fix the badge"}
    assert t["state"] == "done" and t["summary"] == "Did it."


def test_undo_opens_nothing_to_watch(tmp_path):
    tasks, seen = watched(tmp_path, starting(answer(result="ok")))
    a = finish(tasks, tasks.start("a"))
    tasks.undo(a["id"])
    assert finish(tasks, a)["state"] == "undone" and len(seen) == 1


def test_a_task_goes_on_if_its_window_cant_open(tmp_path):
    def broken(task, log, pid):
        raise OSError("no Terminal")
    tasks = ct.Tasks(lambda: None, path=tmp_path / "tasks.json", run=starting(answer(result="ok")),
                     claude="claude", env={}, on_running=broken)
    assert finish(tasks, tasks.start("a"))["state"] == "done"


@pytest.mark.parametrize("said, name", [
    ("On the Convose Web Next project on the current branch, can you change it", "convose-web-next"),
    ("In the WebNext project, uh I can't see the smart messages", "convose-web-next"),
    ("Can you push any unpushed changes from Convo's web next?", "convose-web-next"),
    ("Start it for the Convose Web project. Oh no, the Convose Web Next project.", "convose-web-next"),
    ("why are they not there on this uh on the web app", "convose-web-next"),
    ("fix this in the old web app", "convose-web"),
    ("In the Convose mobile app I can see my name", "convose-mobile-latest"),
    ("Restart the Convose animations dev server", "convose-animations"),
    ("open the transcriber folder", "transcriber"),
    ("in the web app and the mobile app, can we add a feature", None),  # two: from the Desktop
    ("Who can see my YouTube comments?", None),
])
def test_a_task_starts_in_the_folder_it_is_about(tmp_path, said, name):
    for folder in ("convose-web-next", "convose-web", "convose-mobile-latest", "convose-animations", "transcriber"):
        (tmp_path / folder).mkdir()
    assert ct.folder_for(said, tmp_path) == (tmp_path / name if name else tmp_path)


def test_a_project_that_isnt_there_means_the_desktop(tmp_path):
    assert ct.folder_for("in the transcriber", tmp_path) == tmp_path


def test_the_task_its_undo_and_open_all_use_its_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(ct, "folder_for", lambda said: tmp_path)
    run = fake(answer(result="ok"))
    tasks, _ = make(tmp_path, run)
    a = finish(tasks, tasks.start("a"))
    tasks.undo(a["id"])
    finish(tasks, a)
    assert [c["cwd"] for c in run.calls if c["args"][0] == "claude"] == [str(tmp_path)] * 2
    assert ct.resume_command(a, "claude") == f"cd {tmp_path} && claude --resume s1"


@pytest.mark.parametrize("said, only", [
    ("Start the dev server for Convose Web next.", True),
    ("Uh run the dev server for the web app and open the tab.", True),
    ("I want you to open the Convose Web Next dev server and switch to that tab on my Open Chrome browser window.", True),
    ("Start the dev server for the Convose Web project. Oh no, the Convose Web Next project.", True),
    ("stop the dev server for the animations", True),
    ("Restart the Convose animations dev server", True),
    ("Can you add a button for me to see so the the dev server is running so that I can turn it off?", False),
    ("Start the dev server and fix the header", False),
    ("The dev server is slow, find out why", False),
    ("make the badge blue", False),
])
def test_only_a_dev_server(said, only):
    assert ct.only_a_server(said) is only
