import json
import subprocess
import threading
from pathlib import Path

import pytest

import meeting_task as mt
from meeting_claude import FOLDER


def answer(result, is_error=False):
    return json.dumps({"result": result, "is_error": is_error, "session_id": "t1"})


@pytest.fixture
def calls():
    return []


@pytest.fixture
def fake_run(calls):
    def run(args, input, **kwargs):
        settings = Path(args[args.index("--settings") + 1])
        calls.append({"args": args, "input": input, "kwargs": kwargs,
                      "settings": json.loads(settings.read_text())})
        return subprocess.CompletedProcess(args, 0, answer("Committed 1a2b3c in convose-web-next; see /chat"), "")
    return run


@pytest.fixture
def slow_run():
    release = threading.Event()

    def run(args, input, **kwargs):
        release.wait(5)
        return subprocess.CompletedProcess(args, 0, answer("Done."), "")
    run.release = release
    yield run
    release.set()


@pytest.fixture
def timeout_run():
    def run(args, input, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])
    return run


def runner(said, run):
    return mt.TaskRunner(said.append, run=run, claude="claude")


def test_second_task_while_running_is_refused(slow_run):  # Review Focus 1
    said = []
    r = runner(said, slow_run)
    assert r.start("a", "") and not r.start("b", "")
    assert r.busy()
    assert said == ["I'm still on the last task."]
    slow_run.release.set()
    r.join()
    assert not r.busy()
    assert said == ["I'm still on the last task.", "Done."]


def test_start_returns_at_once_while_the_task_runs(slow_run):  # Review Focus 1
    r = runner([], slow_run)
    finished = threading.Event()
    threading.Thread(target=lambda: (r.start("a", ""), finished.set())).start()
    assert finished.wait(1)
    slow_run.release.set()
    r.join()


def test_reports_result(fake_run):
    said = []
    r = runner(said, fake_run)
    r.start("x", "")
    r.join()
    assert said == ["Committed 1a2b3c in convose-web-next; see /chat"]


def test_a_new_task_can_start_after_the_last_one_ends(fake_run, calls):
    said = []
    r = runner(said, fake_run)
    r.start("x", "")
    r.join()
    assert r.start("y", "")
    r.join()
    assert len(calls) == 2 and len(said) == 2


def test_runs_in_desktop_with_a_15_minute_limit(fake_run, calls):
    r = runner([], fake_run)
    r.start("x", "")
    r.join()
    assert calls[0]["kwargs"]["cwd"] == FOLDER
    assert calls[0]["kwargs"]["timeout"] == 900


def test_runs_with_the_terminals_path_so_uv_and_npm_are_found(fake_run, calls, monkeypatch):
    """Opened from Finder the app has macOS's bare PATH, without uv or npm."""
    monkeypatch.setattr(mt, "login_env", lambda: {"PATH": "/opt/homebrew/bin:/usr/bin"})
    r = runner([], fake_run)
    r.start("x", "")
    r.join()
    assert calls[0]["kwargs"]["env"]["PATH"] == "/opt/homebrew/bin:/usr/bin"


def test_prompt_has_request_recent_transcript_and_rules(fake_run, calls):
    transcript = "\n".join(f"line {i}" for i in range(100))
    r = runner([], fake_run)
    r.start("make the send button blue", transcript)
    r.join()
    prompt = calls[0]["input"]
    assert "make the send button blue" in prompt
    assert "line 99" in prompt and "line 60" in prompt and "line 59" not in prompt
    assert "one commit per change" in prompt.lower()
    assert "git add -A" in prompt  # told never to use it
    assert "push" in prompt


def test_settings_file_registers_the_hook_and_is_removed_after(fake_run, calls):
    r = runner([], fake_run)
    r.start("x", "")
    r.join()
    args = calls[0]["args"]
    settings = calls[0]["settings"]
    [entry] = settings["hooks"]["PreToolUse"]
    assert entry["matcher"] == "Edit|Write|NotebookEdit|Bash"
    [hook] = entry["hooks"]
    assert hook["type"] == "command"
    assert hook["timeout"] == 120
    transcriber = Path(mt.__file__).resolve().parent
    assert str(transcriber / ".venv/bin/python") in hook["command"]
    assert str(transcriber / "claudebot_hook.py") in hook["command"]
    assert not Path(args[args.index("--settings") + 1]).exists()


def test_command_never_allows_push():
    cmd = mt.task_command("claude", Path("/s.json"))
    assert "sonnet" in cmd and "Bash(git push:*)" in cmd[cmd.index("--disallowedTools") + 1]
    allowed = cmd[cmd.index("--allowedTools") + 1]
    assert "push" not in allowed
    assert "Bash(git show:*)" in allowed


def test_command_skips_user_settings_and_uses_the_hook_settings():
    cmd = mt.task_command("claude", Path("/s.json"))
    assert cmd[:2] == ["claude", "-p"]
    assert cmd[cmd.index("--settings") + 1] == "/s.json"
    assert cmd[cmd.index("--setting-sources") + 1] == "project,local"
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"


def test_timeout_is_reported(timeout_run):
    said = []
    r = runner(said, timeout_run)
    r.start("x", "")
    r.join()
    assert len(said) == 1 and "15 minutes" in said[0]
    assert not r.busy()


def test_an_error_result_is_reported():
    said = []

    def run(args, input, **kwargs):
        return subprocess.CompletedProcess(args, 1, answer("rate limited", is_error=True), "")
    r = runner(said, run)
    r.start("x", "")
    r.join()
    assert len(said) == 1 and "couldn't finish" in said[0]


def test_unreadable_output_is_reported():
    said = []

    def run(args, input, **kwargs):
        return subprocess.CompletedProcess(args, 1, "not json", "boom")
    r = runner(said, run)
    r.start("x", "")
    r.join()
    assert len(said) == 1 and "couldn't" in said[0]


def test_a_failing_say_does_not_kill_the_runner(fake_run, capsys):
    def say(text):
        raise RuntimeError("tab gone")
    r = mt.TaskRunner(say, run=fake_run, claude="claude")
    r.start("x", "")
    r.join()
    assert not r.busy()
    assert "tab gone" in capsys.readouterr().out
    assert r.start("y", "")
    r.join()


def test_nothing_said_after_stop(slow_run):
    said = []
    r = runner(said, slow_run)
    r.start("x", "")
    r.stop()
    slow_run.release.set()
    r.join()
    assert said == []


def test_without_claude_code_it_says_so(monkeypatch):
    monkeypatch.setattr(mt, "find_claude", lambda: None)
    said = []
    r = mt.TaskRunner(said.append, run=lambda *a, **k: pytest.fail("ran"))
    assert not r.start("x", "")
    assert said and "isn't installed" in said[0]


def test_after_stop_the_report_goes_to_late_say_not_say(slow_run):
    said, late = [], []
    r = mt.TaskRunner(said.append, run=slow_run, claude="claude", late_say=late.append)
    r.start("a", "")
    r.stop()
    slow_run.release.set()
    r.join()
    assert said == [] and late == ["Done."]


def test_prompt_says_to_cd_into_the_repo_in_the_same_bash_call():
    prompt = mt.task_prompt("x", "")
    assert "cd convose-web-next && git add" in prompt and "git -C" in prompt


def test_command_disallows_shell_file_commands():
    cmd = mt.task_command("claude", Path("/s.json"))
    disallowed = cmd[cmd.index("--disallowedTools") + 1]
    for tool in ("rm", "mv", "cp", "sed", "touch", "mkdir", "rmdir", "ln", "tee", "npm run lint:fix"):
        assert f"Bash({tool}:*)" in disallowed


def test_prompt_says_to_change_files_with_edit_and_write_and_run_cra_tests_once():
    prompt = mt.task_prompt("x", "")
    assert "Edit or Write" in prompt and "never use shell" in prompt
    assert "CI=true npm test -- <path>" in prompt
    assert "npx tsc --noEmit" in prompt


def test_a_second_runner_waits_for_the_first_runners_task(slow_run, fake_run, calls):
    first_said, second_said = [], []
    first = mt.TaskRunner(first_said.append, run=slow_run, claude="claude", late_say=first_said.append)
    second = runner(second_said, fake_run)
    assert first.start("a", "")
    first.stop()  # dismissed: its task keeps running
    assert not second.start("b", "")
    assert second_said == ["I'm still on the last task."] and calls == []
    slow_run.release.set()
    first.join()
    assert first_said == ["Done."]
    assert second.start("b", "")
    second.join()
    assert len(calls) == 1


def test_prompt_says_python_changes_need_only_a_reopen_and_it_never_runs_a_rebuild():
    prompt = mt.task_prompt("x", "")
    assert "./build_app.sh" in prompt and "never run" in prompt.lower()
    assert "quits and reopens" in prompt and "no rebuild" in prompt
    assert "build_app" not in mt.ALLOWED


def board(tmp_path):
    import claude_tasks as ct
    return ct.Tasks(lambda: None, path=tmp_path / "tasks.json", run=lambda *a, **k: None, claude="claude")


def test_a_task_is_listed_while_it_works_and_with_its_report_after(tmp_path, slow_run):
    tasks, said = board(tmp_path), []
    r = mt.TaskRunner(said.append, run=slow_run, claude="claude", board=tasks)
    r.start("make the badge blue", "")
    for _ in range(100):
        if tasks.items():
            break
        threading.Event().wait(0.01)
    [row] = tasks.items()
    assert (row["said"], row["by"], row["state"]) == ("make the badge blue", "ClaudeBot", "running")
    slow_run.release.set()
    r.join(5)
    [row] = tasks.items()
    assert (row["state"], row["summary"], row["session_id"]) == ("done", "Done.", "t1")
    assert said == ["Done."]


def test_its_process_is_handed_to_the_list_so_cancel_can_stop_it(tmp_path, monkeypatch):
    import claude_tasks as ct
    killed = []
    monkeypatch.setattr(ct, "kill", killed.append)  # never signal a real process group
    tasks, said, started = board(tmp_path), [], threading.Event()

    class Process:
        pass

    def run(args, input, on_start=None, **kwargs):
        on_start(Process())
        started.set()
        threading.Event().wait(0.2)
        return subprocess.CompletedProcess(args, 0, "", "")  # killed: no answer

    r = mt.TaskRunner(said.append, run=run, claude="claude", board=tasks)
    r.start("rename it", "")
    assert started.wait(5)
    [row] = tasks.items()
    assert tasks.processes[row["id"]] is not None
    tasks.cancel(row["id"])
    assert len(killed) == 1
    r.join(5)
    assert tasks.items() == [] and said == []  # cancelled: off the list, nothing said


def test_a_failed_task_is_marked_failed_on_the_list(tmp_path, timeout_run):
    tasks, said = board(tmp_path), []
    r = mt.TaskRunner(said.append, run=timeout_run, claude="claude", board=tasks)
    r.start("rename it", "")
    r.join(5)
    [row] = tasks.items()
    assert row["state"] == "failed" and "15 minutes" in row["summary"]
