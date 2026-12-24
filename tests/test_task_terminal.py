"""The Terminal window of a task: its events as text, until it's over."""
import json
import os
import subprocess
import sys

import task_terminal as tt


def said(*blocks):
    return {"type": "assistant", "message": {"content": list(blocks)}}


def test_shows_what_was_asked_said_and_done():
    assert "fix the badge" in tt.show({"type": "said", "text": "fix the badge"})
    assert "Looking." in tt.show(said({"type": "text", "text": "Looking."}))
    shown = tt.show(said({"type": "tool_use", "name": "Bash", "input": {"command": "ls -l\npwd"}}))
    assert "Bash" in shown and "ls -l" in shown and "pwd" not in shown
    assert "a.py" in tt.show(said({"type": "tool_use", "name": "Read", "input": {"file_path": "/x/a.py"}}))


def test_the_report_is_shown_as_text():
    report = {"summary": "Made it blue.", "choices": "Picked systemBlue.", "folder": "/x", "needs_check": True}
    shown = tt.show(said({"type": "tool_use", "name": "StructuredOutput", "input": report}))
    assert "Made it blue." in shown and "Picked systemBlue." in shown and "needs_check" not in shown


def test_other_events_show_nothing():
    for event in ({"type": "system"}, {"type": "user", "message": {"content": "x"}}, said({"type": "thinking"}), 3):
        assert tt.show(event) == ""


def test_control_characters_cant_reach_the_terminal():
    assert "\x1b]" not in tt.show(said({"type": "text", "text": "a\x1b]0;x\x07b"}))


def test_events_waits_for_whole_lines_and_ends_with_the_process(tmp_path):
    log = tmp_path / "log"
    first, second = json.dumps({"n": 1}), json.dumps({"n": 2})
    log.write_text(first + "\n" + second[:4])
    steps = iter([True, False])

    def alive(pid):
        still = next(steps)
        if still:  # the rest of the line comes while it works
            with open(log, "a") as f:
                f.write(second[4:] + "\n")
        return still
    assert list(tt.events(log, 1, alive=alive, wait=0)) == [{"n": 1}, {"n": 2}]


def test_the_command_runs_and_says_when_a_task_stopped_early(tmp_path):
    log = tmp_path / "a log"
    log.write_text(json.dumps({"type": "said", "text": "hello there"}) + "\n")
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    done = subprocess.run(["/bin/zsh", "-fc", tt.command(log, gone.pid, "claude", tmp_path)], capture_output=True,
                          text=True, timeout=20, stdin=subprocess.DEVNULL, env=dict(os.environ))
    assert done.returncode == 0, done.stderr
    assert "hello there" in done.stdout and "Stopped" in done.stdout


def test_carries_on_as_claude_in_the_tasks_folder(tmp_path, monkeypatch):
    log = tmp_path / "log"
    log.write_text(json.dumps({"type": "result", "session_id": "s1", "result": "ok"}) + "\n")
    ran = []
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    monkeypatch.setattr(tt.os, "chdir", lambda folder: ran.append(folder))
    monkeypatch.setattr(tt.os, "execvp", lambda name, args: ran.append(args))
    monkeypatch.setattr(tt.sys, "stdin", type("Tty", (), {"isatty": lambda self: True})())
    monkeypatch.setattr(tt.termios, "tcflush", lambda *args: None)
    tt.main(str(log), str(gone.pid), "claude", "/x", "carry-on")
    assert ran == ["/x", ["claude", "--resume", "s1"]]
