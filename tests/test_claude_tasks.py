import json
import subprocess
import threading

import pytest

import claude_tasks as ct


def answer(structured=None, result="", is_error=False):
    out = {"result": result, "is_error": is_error, "session_id": "s1"}
    if structured is not None:
        out["structured_output"] = structured
    return json.dumps(out)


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
    assert args[args.index("--output-format") + 1] == "json"
    assert call["cwd"] == ct.FOLDER and call["timeout"] == ct.TIMEOUT == 1800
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


def test_undo_moves_a_checked_task_back(tmp_path):
    tasks, _ = make(tmp_path, fake(answer(result="ok")))
    a = finish(tasks, tasks.start("a"))
    tasks.check(a["id"])
    tasks.uncheck(a["id"])
    assert not tasks.items()[0]["checked"]
    assert not json.loads((tmp_path / "tasks.json").read_text())[0]["checked"]
