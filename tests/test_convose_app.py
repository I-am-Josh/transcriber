"""Asking the Convose Terminal app for a Claude chat, over its socket."""
import json
import socket
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

import convose_app


def app(reply):
    """A stand-in for the app: answers one request with `reply`."""
    path = Path(tempfile.mkdtemp(dir="/tmp")) / "s"  # a socket's path can't be long
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    server.listen()
    got = []

    def serve():
        connection, _ = server.accept()
        with connection:
            got.append(json.loads(connection.makefile().readline()))
            connection.sendall(reply)
    threading.Thread(target=serve, daemon=True).start()
    return path, got


def test_asks_for_a_chat_in_the_folder():
    path, got = app(b'{"ok": true}\n')
    assert convose_app.open_agent_chat("Fix it", "/x", "echo hi", path=path, start=lambda: None)
    assert got == [{"title": "Fix it", "cwd": "/x", "command": "echo hi"}]


def test_false_when_the_app_says_no_or_hangs_up_or_isnt_there(tmp_path):
    for reply in (b'{"ok": false}\n', b"", b"what?\n"):
        path, _ = app(reply)
        assert not convose_app.open_agent_chat("t", "/x", "c", path=path, start=lambda: None)
    assert not convose_app.open_agent_chat("t", "/x", "c", path=tmp_path / "none", start=lambda: None, wait=0.3)


def test_waits_for_the_app_to_start():
    folder = Path(tempfile.mkdtemp(dir="/tmp"))

    def start():
        def later():
            time.sleep(0.4)
            app(b'{"ok": true}\n')[0].rename(folder / "s")
        threading.Thread(target=later, daemon=True).start()
    assert convose_app.open_agent_chat("t", "/x", "c", path=folder / "s", start=start, wait=5)


def test_false_when_the_app_isnt_installed(tmp_path):
    def start():
        raise OSError
    assert not convose_app.open_agent_chat("t", "/x", "c", path=tmp_path / "s", start=start, wait=5)


def test_what_was_said_starts_claude_word_for_word(tmp_path, monkeypatch):
    monkeypatch.setattr(convose_app.tempfile, "tempdir", str(tmp_path / "it's here"))
    (tmp_path / "it's here").mkdir()
    said = "- say \"it's $HOME\" `date` $(date) \\n !! é\n*and* a second line; " + "very long " * 500 + "end"
    path, got = app(b'{"ok": true}\n')
    assert convose_app.ask_claude(said, path=path, start=lambda: None)
    [request] = got
    assert request["title"] == " ".join(said.split())[:200] and request["cwd"] == str(convose_app.DESKTOP)
    command = request["command"]
    # Typed into a shell: one short line, and nothing of what was said in it.
    assert command.startswith("claude ") and len(command) < 512 and "\n" not in command and "very" not in command
    [file] = (tmp_path / "it's here").iterdir()
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    # What claude gets from the shell Convose Terminal runs: after "--", so a
    # dash at the start is no option.
    ran = subprocess.run(["/bin/zsh", "-fc", "claude() { printf '%s\\0' \"$@\" }; " + command], capture_output=True)
    assert ran.stdout.decode().split("\0") == ["--", said, ""]


def test_false_when_what_was_said_cant_be_handed_over(monkeypatch):
    path, _ = app(b'{"ok": false}\n')  # its page is full
    assert not convose_app.ask_claude("fix the badge", path=path, start=lambda: None)

    def full(*args, **kwargs):
        raise OSError("no space left")
    monkeypatch.setattr(convose_app.tempfile, "mkstemp", full)
    assert not convose_app.ask_claude("fix the badge", path=path, start=lambda: None)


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
    ("In the Convose Terminal, make the arrow smaller", "convose-terminal"),
    ("in the Convo's terminal app, change the colours", "convose-terminal"),
    ("open a terminal in the web app", "convose-web-next"),  # any terminal
    ("in the web app and the mobile app, can we add a feature", None),  # two: from the Desktop
    ("Who can see my YouTube comments?", None),
])
def test_a_request_starts_in_the_folder_it_is_about(tmp_path, said, name):
    for folder in ("convose-web-next", "convose-web", "convose-mobile-latest", "convose-animations", "transcriber", "convose-terminal"):
        (tmp_path / folder).mkdir()
    assert convose_app.folder_for(said, tmp_path) == (tmp_path / name if name else tmp_path)


def test_a_project_that_isnt_there_means_the_desktop(tmp_path):
    assert convose_app.folder_for("in the transcriber", tmp_path) == tmp_path
